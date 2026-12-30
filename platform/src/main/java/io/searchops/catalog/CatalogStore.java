package io.searchops.catalog;

import com.fasterxml.jackson.databind.JsonNode;
import io.searchops.core.Json;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.List;
import java.util.Optional;
import javax.sql.DataSource;

/** Writes a product and its outbox event in one transaction. */
public final class CatalogStore {
    public record Product(String sku, long version, boolean deleted, JsonNode doc) {}

    // The version is bumped by the database under the row lock, so two writers can never share one.
    private static final String UPSERT = """
            WITH saved AS (
                INSERT INTO products (sku, version, doc) VALUES (?, 1, ?::jsonb)
                ON CONFLICT (sku) DO UPDATE
                    SET version = products.version + 1, deleted = false, doc = EXCLUDED.doc, updated_at = now()
                RETURNING sku, version, doc)
            INSERT INTO outbox (sku, version, op, doc) SELECT sku, version, 'upsert', doc FROM saved
            """;
    private static final String DELETE = """
            WITH saved AS (
                UPDATE products SET version = version + 1, deleted = true, updated_at = now()
                WHERE sku = ? AND NOT deleted
                RETURNING sku, version)
            INSERT INTO outbox (sku, version, op) SELECT sku, version, 'delete' FROM saved
            """;

    private final DataSource db;

    public CatalogStore(DataSource db) { this.db = db; }

    public void apply(List<JsonNode> upserts, List<String> deletes) throws SQLException {
        try (Connection connection = db.getConnection()) {
            connection.setAutoCommit(false);
            try (PreparedStatement upsert = connection.prepareStatement(UPSERT);
                 PreparedStatement delete = connection.prepareStatement(DELETE)) {
                for (JsonNode doc : upserts) {
                    upsert.setString(1, doc.path("sku").asText());
                    upsert.setString(2, doc.toString());
                    upsert.addBatch();
                }
                if (!upserts.isEmpty()) upsert.executeBatch();
                for (String sku : deletes) {
                    delete.setString(1, sku);
                    delete.addBatch();
                }
                if (!deletes.isEmpty()) delete.executeBatch();
                connection.commit();
            } catch (SQLException e) {
                connection.rollback();
                throw e;
            } finally {
                connection.setAutoCommit(true);
            }
        }
    }

    public Optional<Product> find(String sku) throws Exception {
        try (Connection connection = db.getConnection();
             PreparedStatement query = connection.prepareStatement(
                     "SELECT version, deleted, doc FROM products WHERE sku = ?")) {
            query.setString(1, sku);
            try (ResultSet row = query.executeQuery()) {
                if (!row.next()) return Optional.empty();
                return Optional.of(new Product(sku, row.getLong(1), row.getBoolean(2),
                        Json.MAPPER.readTree(row.getString(3))));
            }
        }
    }
}
