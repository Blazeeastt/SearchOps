package io.searchops.core;

import com.fasterxml.jackson.databind.JsonNode;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.time.Duration;
import javax.sql.DataSource;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/**
 * Settings that operators change while the system runs. They live in the runtime_config table, which
 * keeps every earlier value, so that a change can be diffed and rolled back. Services poll it.
 */
public final class RuntimeConfig implements AutoCloseable {
    private static final Logger LOG = LoggerFactory.getLogger(RuntimeConfig.class);

    private final DataSource db;
    private final String key;
    private volatile JsonNode value = Json.MAPPER.createObjectNode();
    private volatile boolean running = true;

    public RuntimeConfig(DataSource db, String key) {
        this.db = db;
        this.key = key;
        refresh();
        Thread.ofVirtual().name("config-" + key).start(() -> {
            while (running) {
                try {
                    Thread.sleep(Duration.ofMillis(500));
                } catch (InterruptedException e) {
                    return;
                }
                refresh();
            }
        });
    }

    public JsonNode get() { return value; }
    public boolean flag(String name, boolean fallback) { return value.path(name).asBoolean(fallback); }
    public String text(String name, String fallback) { return value.path(name).asText(fallback); }
    public double number(String name, double fallback) { return value.path(name).asDouble(fallback); }

    private void refresh() {
        try (var connection = db.getConnection();
             PreparedStatement query = connection.prepareStatement("SELECT value FROM runtime_config WHERE key = ?")) {
            query.setString(1, key);
            try (ResultSet rows = query.executeQuery()) {
                if (rows.next()) value = Json.MAPPER.readTree(rows.getString(1));
            }
        } catch (Exception e) {
            // Keep the last good value: losing the config store must not stop indexing or search.
            LOG.warn("could not refresh config '{}': {}", key, e.getMessage());
        }
    }

    @Override
    public void close() { running = false; }
}
