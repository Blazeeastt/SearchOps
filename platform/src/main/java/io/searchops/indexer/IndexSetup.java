package io.searchops.indexer;

import com.fasterxml.jackson.databind.node.ObjectNode;
import io.searchops.core.Env;
import io.searchops.core.Json;
import io.searchops.core.OpenSearch;
import java.io.IOException;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ExecutionException;
import org.apache.kafka.clients.admin.Admin;
import org.apache.kafka.clients.admin.AdminClientConfig;
import org.apache.kafka.clients.admin.NewTopic;
import org.apache.kafka.common.errors.TopicExistsException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/** Creates the topics and the first index when they are missing. */
public final class IndexSetup {
    private static final Logger LOG = LoggerFactory.getLogger(IndexSetup.class);

    private IndexSetup() {}

    public static void ensure(OpenSearch search) throws Exception {
        ensureTopics();
        waitForCluster(search);
        if (search.request("GET", "/_alias/" + Env.writeAlias(), null).status() == 200) return;

        ObjectNode definition;
        try (var in = IndexSetup.class.getResourceAsStream("/index/products.json")) {
            definition = (ObjectNode) Json.MAPPER.readTree(in);
        }
        ((ObjectNode) definition.path("settings").path("index")).put("number_of_shards", Env.getInt("INDEX_SHARDS", 2));
        // Reads and writes have separate aliases, so a rebuilt index can be filled before it serves.
        ObjectNode aliases = definition.putObject("aliases");
        aliases.putObject(Env.readAlias());
        aliases.putObject(Env.writeAlias()).put("is_write_index", true);
        String index = Env.readAlias() + "-v1";
        var response = search.request("PUT", "/" + index, definition);
        if (!response.ok() && !response.body().toString().contains("resource_already_exists")) {
            throw new IOException("could not create index " + index + ": " + response.body());
        }
        LOG.info("created index {}", index);
    }

    private static void ensureTopics() throws Exception {
        try (Admin admin = Admin.create(Map.of(AdminClientConfig.BOOTSTRAP_SERVERS_CONFIG, Env.kafka(),
                AdminClientConfig.SECURITY_PROTOCOL_CONFIG, Env.kafkaSecurity()))) {
            int partitions = Env.getInt("KAFKA_PARTITIONS", 8);
            short replicas = (short) Env.getInt("KAFKA_REPLICATION", 1);
            for (var topic : List.of(new NewTopic(Env.changesTopic(), partitions, replicas),
                    new NewTopic(Env.deadLetterTopic(), 1, replicas))) {
                try {
                    admin.createTopics(List.of(topic)).all().get();
                } catch (ExecutionException e) {
                    if (!(e.getCause() instanceof TopicExistsException)) throw e;
                }
            }
        }
    }

    private static void waitForCluster(OpenSearch search) throws InterruptedException {
        for (int i = 0; i < 60; i++) {
            try {
                if (search.request("GET", "/_cluster/health", null).ok()) return;
            } catch (IOException e) {
                LOG.info("waiting for OpenSearch");
            }
            Thread.sleep(1000);
        }
        throw new IllegalStateException("OpenSearch did not answer within a minute");
    }
}
