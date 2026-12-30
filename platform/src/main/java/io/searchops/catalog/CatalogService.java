package io.searchops.catalog;

import com.fasterxml.jackson.databind.JsonNode;
import io.javalin.Javalin;
import io.searchops.core.Database;
import io.searchops.core.Env;
import io.searchops.core.Http;
import io.searchops.core.Json;
import io.searchops.core.RuntimeConfig;
import io.searchops.core.Stats;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicBoolean;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

/** REST front of the catalogue, plus the relay that turns its writes into events. */
public final class CatalogService {
    private static final Logger LOG = LoggerFactory.getLogger(CatalogService.class);

    private CatalogService() {}

    public static void start() {
        var db = Database.connect("catalog", 8);
        var stats = new Stats();
        var store = new CatalogStore(db);
        var publisher = new EventPublisher();
        var backfill = new Backfill(db, publisher, stats);
        var backfilling = new AtomicBoolean();
        var relay = new OutboxRelay(db, publisher, new RuntimeConfig(db, "relay"), stats);
        Thread.ofPlatform().name("outbox-relay").start(relay);

        Javalin.create(config -> {
            Http.common(config, stats);
            config.routes.get("/products/{sku}", ctx -> {
                var product = store.find(ctx.pathParam("sku"));
                if (product.isEmpty()) ctx.status(404).json(Map.of("error", "unknown sku"));
                else ctx.json(product.get());
            });
            config.routes.put("/products/{sku}", ctx -> {
                JsonNode doc = Json.MAPPER.readTree(ctx.bodyAsBytes());
                if (!ctx.pathParam("sku").equals(doc.path("sku").asText())) {
                    ctx.status(400).json(Map.of("error", "sku in the path and the body must match"));
                    return;
                }
                store.apply(List.of(doc), List.of());
                ctx.status(202);
            });
            config.routes.delete("/products/{sku}", ctx -> {
                store.apply(List.of(), List.of(ctx.pathParam("sku")));
                ctx.status(202);
            });
            config.routes.post("/products/bulk", ctx -> {
                JsonNode body = Json.MAPPER.readTree(ctx.bodyAsBytes());
                List<JsonNode> upserts = new ArrayList<>();
                for (JsonNode doc : body.path("upserts")) {
                    if (doc.path("sku").asText("").isBlank()) {
                        ctx.status(400).json(Map.of("error", "every upsert needs a sku"));
                        return;
                    }
                    upserts.add(doc);
                }
                List<String> deletes = new ArrayList<>();
                body.path("deletes").forEach(sku -> deletes.add(sku.asText()));
                store.apply(upserts, deletes);
                ctx.status(202).json(Map.of("upserts", upserts.size(), "deletes", deletes.size()));
            });
            config.routes.post("/admin/backfill", ctx -> {
                if (!backfilling.compareAndSet(false, true)) {
                    ctx.status(409).json(Map.of("error", "a backfill is already running"));
                    return;
                }
                int readers = Integer.parseInt(ctx.queryParam("readers") == null ? "3" : ctx.queryParam("readers"));
                Thread.ofPlatform().name("backfill").start(() -> {
                    try {
                        stats.mark("backfill_started_at");
                        long count = backfill.run(readers);
                        stats.mark("backfill_finished_at");
                        LOG.info("backfill published {} products", count);
                    } catch (Exception e) {
                        LOG.error("backfill failed", e);
                        stats.note("backfill_error", String.valueOf(e.getMessage()));
                    } finally {
                        backfilling.set(false);
                    }
                });
                ctx.status(202);
            });
        }).start(Env.getInt("PORT", 8081));
    }
}
