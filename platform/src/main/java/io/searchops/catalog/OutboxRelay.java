package io.searchops.catalog;

import io.searchops.core.CatalogEvent;
import io.searchops.core.Json;
import io.searchops.core.RuntimeConfig;
import io.searchops.core.Stats;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.Future;
import javax.sql.DataSource;
import org.apache.kafka.clients.producer.RecordMetadata;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * Moves committed outbox rows to Kafka in order, and deletes a row only after Kafka has it.
 *
 * <p>A crash between the two steps publishes a row twice. That is safe, because the indexer ignores a
 * version it has already seen. A row that cannot be published blocks the rows behind it on purpose:
 * skipping it silently would lose a change, so an operator has to park it.
 */
public final class OutboxRelay implements Runnable {
    private static final Logger LOG = LoggerFactory.getLogger(OutboxRelay.class);
    private static final long LEADER_LOCK = 7_301_001L;

    private record Row(long id, String sku, byte[] event, boolean delete) {}

    private final DataSource db;
    private final EventPublisher publisher;
    private final RuntimeConfig config;
    private final Stats stats;
    private volatile boolean running = true;

    public OutboxRelay(DataSource db, EventPublisher publisher, RuntimeConfig config, Stats stats) {
        this.db = db;
        this.publisher = publisher;
        this.config = config;
        this.stats = stats;
    }

    @Override
    public void run() {
        while (running) {
            try (Connection connection = db.getConnection()) {
                if (!tryLead(connection)) {
                    Thread.sleep(2000);
                    continue;
                }
                while (running) {
                    int moved = config.flag("enabled", true) ? relayBatch(connection) : 0;
                    if (moved == 0) Thread.sleep(100);
                }
            } catch (InterruptedException e) {
                return;
            } catch (Exception e) {
                LOG.warn("relay failed, retrying: {}", e.getMessage());
                stats.add("relay_errors", 1);
                stats.note("relay_last_error", String.valueOf(e.getMessage()));
                try {
                    Thread.sleep(1000);
                } catch (InterruptedException interrupted) {
                    return;
                }
            }
        }
    }

    /** Only one catalogue instance relays at a time. The lock ends with the database session. */
    private static boolean tryLead(Connection connection) throws SQLException {
        try (PreparedStatement query = connection.prepareStatement("SELECT pg_try_advisory_lock(?)")) {
            query.setLong(1, LEADER_LOCK);
            try (ResultSet row = query.executeQuery()) {
                return row.next() && row.getBoolean(1);
            }
        }
    }

    private int relayBatch(Connection connection) throws Exception {
        List<Row> rows = read(connection, (int) config.number("batch_size", 500));
        if (rows.isEmpty()) return 0;
        boolean publishDeletes = config.flag("publish_deletes", true);

        List<Future<RecordMetadata>> sends = new ArrayList<>(rows.size());
        for (Row row : rows) {
            var send = row.delete() && !publishDeletes ? null : publisher.publish(row.sku(), row.event());
            sends.add(send);
            // A row Kafka refuses outright, such as one that is too large, stops the batch here.
            if (send != null && send.isDone() && send.state() == Future.State.FAILED) break;
        }
        publisher.flush();

        List<Long> done = new ArrayList<>(rows.size());
        Exception failure = null;
        for (int i = 0; i < sends.size(); i++) {
            try {
                if (sends.get(i) != null) {
                    sends.get(i).get();
                    stats.add(rows.get(i).delete() ? "relay_published_deletes" : "relay_published_upserts", 1);
                }
                done.add(rows.get(i).id());
            } catch (Exception e) {
                failure = e;
                stats.note("relay_stuck_on", "outbox id " + rows.get(i).id() + ", sku " + rows.get(i).sku());
                break;
            }
        }
        if (!done.isEmpty()) {
            // By id, not "everything up to the last id": a slower transaction can commit a lower id after
            // this batch was read, and its row has not been published yet.
            try (PreparedStatement delete = connection.prepareStatement("DELETE FROM outbox WHERE id = ANY (?)")) {
                delete.setArray(1, connection.createArrayOf("bigint", done.toArray()));
                delete.executeUpdate();
            }
            stats.mark("relay_last_publish_at");
        }
        if (failure != null) throw failure;
        return done.size();
    }

    private static List<Row> read(Connection connection, int limit) throws Exception {
        List<Row> rows = new ArrayList<>();
        try (PreparedStatement query = connection.prepareStatement(
                "SELECT id, sku, version, op, doc FROM outbox ORDER BY id LIMIT ?")) {
            query.setInt(1, limit);
            try (ResultSet row = query.executeQuery()) {
                while (row.next()) {
                    boolean delete = "delete".equals(row.getString(4));
                    var event = CatalogEvent.toJson(row.getString(2), row.getLong(3),
                            delete ? CatalogEvent.Op.DELETE : CatalogEvent.Op.UPSERT,
                            delete ? null : Json.MAPPER.readTree(row.getString(5)));
                    rows.add(new Row(row.getLong(1), row.getString(2), Json.MAPPER.writeValueAsBytes(event), delete));
                }
            }
        }
        return rows;
    }

    public void stop() { running = false; }
}
