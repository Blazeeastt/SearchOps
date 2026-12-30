package io.searchops.indexer;

import com.fasterxml.jackson.databind.JsonNode;
import io.searchops.core.CatalogEvent;
import io.searchops.core.Env;
import io.searchops.core.OpenSearch;
import io.searchops.core.RuntimeConfig;
import io.searchops.core.Stats;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import org.apache.kafka.clients.consumer.CommitFailedException;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.clients.consumer.KafkaConsumer;
import org.apache.kafka.clients.producer.KafkaProducer;
import org.apache.kafka.clients.producer.ProducerRecord;
import org.apache.kafka.common.errors.RebalanceInProgressException;
import org.apache.kafka.common.errors.WakeupException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * Reads catalogue events and writes them to OpenSearch in bulk.
 *
 * <p>Offsets are committed only after every event in the batch is written, known to be stale, or
 * parked in the dead letter topic. A crash therefore repeats work but never loses it, and repeats are
 * harmless because of the version check.
 */
public final class IndexWorker implements Runnable {
    private static final Logger LOG = LoggerFactory.getLogger(IndexWorker.class);

    /** One event's slice of the bulk body, so that a retry can resend only what failed. */
    private record Item(ConsumerRecord<String, byte[]> record, CatalogEvent event, int start, int end) {}

    private final KafkaConsumer<String, byte[]> consumer;
    private final KafkaProducer<String, byte[]> deadLetters;
    private final OpenSearch search;
    private final RuntimeConfig config;
    private final Stats stats;
    private volatile boolean running = true;
    private boolean paused;

    public IndexWorker(KafkaConsumer<String, byte[]> consumer, KafkaProducer<String, byte[]> deadLetters,
                       OpenSearch search, RuntimeConfig config, Stats stats) {
        this.consumer = consumer;
        this.deadLetters = deadLetters;
        this.search = search;
        this.config = config;
        this.stats = stats;
    }

    @Override
    public void run() {
        try (consumer) {
            consumer.subscribe(List.of(Env.changesTopic()));
            while (running) {
                applyPause();
                var records = consumer.poll(Duration.ofMillis(200));
                if (records.isEmpty()) continue;
                List<ConsumerRecord<String, byte[]>> batch = new ArrayList<>(records.count());
                records.forEach(batch::add);
                process(batch);
                try {
                    consumer.commitSync();
                } catch (CommitFailedException | RebalanceInProgressException e) {
                    // The group moved on without this worker, for example after a long pause. Whoever
                    // owns the partitions now will read the batch again, and the versions make that safe.
                    LOG.warn("could not commit, the batch will be read again: {}", e.getMessage());
                }
            }
        } catch (WakeupException e) {
            LOG.info("worker stopping");
        } catch (Exception e) {
            stats.note("indexer_last_error", String.valueOf(e.getMessage()));
            LOG.error("worker died", e);
        }
    }

    public void stop() {
        running = false;
        consumer.wakeup();
    }

    private void applyPause() {
        paused = config.flag("paused", false);
        if (paused) consumer.pause(consumer.assignment());
        else consumer.resume(consumer.paused());
    }

    private void process(List<ConsumerRecord<String, byte[]>> batch) throws Exception {
        boolean applyDeletes = config.flag("apply_deletes", true);
        var writer = new DocumentWriter(Env.writeAlias(), config.text("embedding_version", "v1"), Instant.now().toString());
        var body = new ByteArrayOutputStream(batch.size() * 1024);
        List<Item> items = new ArrayList<>(batch.size());
        for (var record : batch) {
            CatalogEvent event;
            try {
                event = CatalogEvent.parse(record.value());
            } catch (CatalogEvent.MalformedEventException e) {
                deadLetter(record, "malformed_event", e.getMessage());
                continue;
            }
            boolean delete = event.op() == CatalogEvent.Op.DELETE;
            stats.add(delete ? "received_deletes" : "received_upserts", 1);
            if (delete && !applyDeletes) continue;
            int start = body.size();
            writer.write(event, body);
            items.add(new Item(record, event, start, body.size()));
        }
        byte[] buffer = body.toByteArray();
        for (int attempt = 0; !items.isEmpty() && running; attempt++) {
            if (attempt > 0) backOff(attempt);
            items = send(items, buffer, attempt == 0);
        }
        if (!running && !items.isEmpty()) throw new WakeupException();
    }

    /** Sends the items and returns those worth another try. */
    private List<Item> send(List<Item> items, byte[] buffer, boolean whole) throws InterruptedException {
        OpenSearch.Response response;
        try {
            byte[] body = whole ? buffer : slice(items, buffer);
            response = search.bulk(body, body.length);
        } catch (IOException e) {
            stats.add("retries.unreachable", items.size());
            stats.note("indexer_last_error", "OpenSearch unreachable: " + e);
            return items;
        }
        if (!response.ok()) {
            stats.add("retries.http_" + response.status(), items.size());
            stats.note("indexer_last_error", "bulk returned " + response.status() + ": "
                    + BulkOutcome.describe(response.body().path("error")));
            return items;
        }

        List<Item> again = new ArrayList<>();
        JsonNode results = response.body().path("items");
        long upserts = 0;
        long deletes = 0;
        long stale = 0;
        for (int i = 0; i < items.size(); i++) {
            Item item = items.get(i);
            JsonNode result = results.path(i).path("index");
            JsonNode error = result.path("error");
            switch (BulkOutcome.of(result.path("status").asInt(), error.path("type").asText())) {
                case INDEXED -> {
                    if (item.event().op() == CatalogEvent.Op.DELETE) deletes++;
                    else upserts++;
                }
                case STALE -> {
                    stale++;
                    stats.note("last_stale", "sku " + item.event().sku() + ": " + error.path("reason").asText());
                }
                case RETRY -> {
                    again.add(item);
                    stats.add("retries." + error.path("type").asText("unknown"), 1);
                    stats.note("indexer_last_error", BulkOutcome.describe(error));
                }
                case REJECTED -> deadLetter(item.record(), error.path("type").asText("rejected"), BulkOutcome.describe(error));
            }
        }
        stats.add("indexed_upserts", upserts);
        stats.add("indexed_deletes", deletes);
        stats.add("skipped_stale", stale);
        if (upserts + deletes > 0) stats.mark("last_indexed_at");
        return again;
    }

    private static byte[] slice(List<Item> items, byte[] buffer) {
        var out = new ByteArrayOutputStream();
        for (Item item : items) out.write(buffer, item.start(), item.end() - item.start());
        return out.toByteArray();
    }

    /** Waits up to 10 seconds. The empty polls tell Kafka that this consumer is still alive. */
    private void backOff(int attempt) throws InterruptedException {
        long wait = Math.min(10_000, 100L << Math.min(attempt, 7));
        var assignment = consumer.assignment();
        consumer.pause(assignment);
        long until = System.currentTimeMillis() + wait;
        while (running && System.currentTimeMillis() < until) {
            Thread.sleep(Math.min(100, wait));
            consumer.poll(Duration.ZERO);
        }
        if (!paused) consumer.resume(consumer.paused());
    }

    private void deadLetter(ConsumerRecord<String, byte[]> record, String reason, String detail) {
        var out = new ProducerRecord<>(Env.deadLetterTopic(), record.key(), record.value());
        out.headers().add("reason", reason.getBytes(StandardCharsets.UTF_8));
        out.headers().add("detail", detail.getBytes(StandardCharsets.UTF_8));
        out.headers().add("source", (record.topic() + "/" + record.partition() + "/" + record.offset())
                .getBytes(StandardCharsets.UTF_8));
        try {
            deadLetters.send(out).get();
        } catch (Exception e) {
            // Without a parked copy the event would be lost, so the batch must not be committed.
            throw new IllegalStateException("could not write to the dead letter topic", e);
        }
        stats.add("dead_lettered." + reason, 1);
    }

}
