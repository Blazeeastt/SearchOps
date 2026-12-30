package io.searchops.catalog;

import io.searchops.core.Json;
import io.searchops.core.Stats;
import java.nio.charset.StandardCharsets;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import javax.sql.DataSource;

/**
 * Publishes the whole catalogue at its current versions. It is safe to run next to live traffic,
 * because a live update always carries a higher version than the row the backfill read.
 */
public final class Backfill {
    private static final int PAGE_BYTES = 8192;

    private final DataSource db;
    private final EventPublisher publisher;
    private final Stats stats;

    public Backfill(DataSource db, EventPublisher publisher, Stats stats) {
        this.db = db;
        this.publisher = publisher;
        this.stats = stats;
    }

    public long run(int readers) throws Exception {
        long pages = pageCount();
        long step = Math.max(1, (pages + readers) / readers);
        try (ExecutorService pool = Executors.newFixedThreadPool(readers)) {
            List<Callable<Long>> tasks = new ArrayList<>();
            for (long first = 0; first < Math.max(pages, 1); first += step) {
                long from = first;
                tasks.add(() -> publishPages(from, from + step));
            }
            long total = 0;
            for (Future<Long> task : pool.invokeAll(tasks)) total += task.get();
            publisher.flush();
            return total;
        }
    }

    private long pageCount() throws Exception {
        try (Connection connection = db.getConnection();
             PreparedStatement query = connection.prepareStatement("SELECT pg_relation_size('products') / " + PAGE_BYTES);
             ResultSet row = query.executeQuery()) {
            row.next();
            return row.getLong(1);
        }
    }

    /** Physical page ranges let several readers share one table scan without sorting it. */
    private long publishPages(long from, long to) throws Exception {
        try (Connection connection = db.getConnection()) {
            connection.setAutoCommit(false);
            try (PreparedStatement query = connection.prepareStatement(
                    "SELECT sku, version, deleted, doc::text FROM products WHERE ctid >= ?::tid AND ctid < ?::tid")) {
                query.setString(1, "(" + from + ",0)");
                query.setString(2, "(" + to + ",0)");
                query.setFetchSize(5000);
                long count = 0;
                try (ResultSet row = query.executeQuery()) {
                    while (row.next()) {
                        String sku = row.getString(1);
                        boolean deleted = row.getBoolean(3);
                        // The document is valid JSON already, so it is copied through without parsing it.
                        String event = "{\"sku\":" + Json.MAPPER.writeValueAsString(sku)
                                + ",\"version\":" + row.getLong(2)
                                + (deleted ? ",\"op\":\"delete\"}" : ",\"op\":\"upsert\",\"doc\":" + row.getString(4) + "}");
                        publisher.publish(sku, event.getBytes(StandardCharsets.UTF_8));
                        if (++count % 10_000 == 0) stats.add("backfill_published", 10_000);
                    }
                }
                stats.add("backfill_published", count % 10_000);
                return count;
            } finally {
                connection.setAutoCommit(true);
            }
        }
    }
}
