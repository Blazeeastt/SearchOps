package io.searchops.indexer;

import io.javalin.Javalin;
import io.searchops.core.Database;
import io.searchops.core.Env;
import io.searchops.core.Http;
import io.searchops.core.OpenSearch;
import io.searchops.core.RuntimeConfig;
import io.searchops.core.Stats;
import java.util.ArrayList;
import java.util.List;
import java.util.Properties;
import org.apache.kafka.clients.CommonClientConfigs;
import org.apache.kafka.clients.consumer.ConsumerConfig;
import org.apache.kafka.clients.consumer.KafkaConsumer;
import org.apache.kafka.clients.producer.KafkaProducer;
import org.apache.kafka.clients.producer.ProducerConfig;
import org.apache.kafka.common.serialization.ByteArrayDeserializer;
import org.apache.kafka.common.serialization.ByteArraySerializer;
import org.apache.kafka.common.serialization.StringDeserializer;
import org.apache.kafka.common.serialization.StringSerializer;

/** Starts the worker threads. Each has its own consumer, and Kafka splits the partitions among them. */
public final class IndexerService {
    private IndexerService() {}

    public static void start() throws Exception {
        var stats = new Stats();
        var search = new OpenSearch(Env.openSearch());
        IndexSetup.ensure(search);
        var config = new RuntimeConfig(Database.connect("indexer", 2), "indexer");
        var deadLetters = new KafkaProducer<>(producerConfig(), new StringSerializer(), new ByteArraySerializer());

        List<IndexWorker> workers = new ArrayList<>();
        List<Thread> threads = new ArrayList<>();
        for (int i = 0; i < Env.getInt("INDEXER_THREADS", 4); i++) {
            var consumer = new KafkaConsumer<>(consumerConfig(), new StringDeserializer(), new ByteArrayDeserializer());
            var worker = new IndexWorker(consumer, deadLetters, search, config, stats);
            workers.add(worker);
            threads.add(Thread.ofPlatform().name("indexer-" + i).start(worker));
        }
        Runtime.getRuntime().addShutdownHook(new Thread(() -> {
            workers.forEach(IndexWorker::stop);
            for (Thread thread : threads) {
                try {
                    thread.join(10_000);
                } catch (InterruptedException e) {
                    return;
                }
            }
        }));

        Javalin.create(server -> Http.common(server, stats)).start(Env.getInt("PORT", 8082));
    }

    public static String groupId() { return Env.namespace() + "indexer"; }

    private static Properties consumerConfig() {
        Properties config = new Properties();
        config.put(ConsumerConfig.BOOTSTRAP_SERVERS_CONFIG, Env.kafka());
        config.put(CommonClientConfigs.SECURITY_PROTOCOL_CONFIG, Env.kafkaSecurity());
        config.put(ConsumerConfig.GROUP_ID_CONFIG, groupId());
        config.put(ConsumerConfig.AUTO_OFFSET_RESET_CONFIG, "earliest");
        config.put(ConsumerConfig.ENABLE_AUTO_COMMIT_CONFIG, false);
        config.put(ConsumerConfig.MAX_POLL_RECORDS_CONFIG, Env.getInt("INDEXER_BATCH", 2000));
        config.put(ConsumerConfig.FETCH_MIN_BYTES_CONFIG, 1);
        config.put(ConsumerConfig.MAX_PARTITION_FETCH_BYTES_CONFIG, 4 * 1024 * 1024);
        return config;
    }

    private static Properties producerConfig() {
        Properties config = new Properties();
        config.put(ProducerConfig.BOOTSTRAP_SERVERS_CONFIG, Env.kafka());
        config.put(CommonClientConfigs.SECURITY_PROTOCOL_CONFIG, Env.kafkaSecurity());
        config.put(ProducerConfig.ACKS_CONFIG, "all");
        config.put(ProducerConfig.MAX_REQUEST_SIZE_CONFIG, 4 * 1024 * 1024);
        return config;
    }
}
