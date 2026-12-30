package io.searchops.search;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.javalin.Javalin;
import io.searchops.core.Database;
import io.searchops.core.Embedder;
import io.searchops.core.Env;
import io.searchops.core.Http;
import io.searchops.core.Json;
import io.searchops.core.OpenSearch;
import io.searchops.core.RuntimeConfig;
import io.searchops.core.Stats;
import java.util.Locale;
import java.util.Map;

/** The read side: text in, ranked products out. */
public final class SearchService {
    private SearchService() {}

    public static void start() {
        var stats = new Stats();
        var search = new OpenSearch(Env.openSearch());
        var config = new RuntimeConfig(Database.connect("search", 2), "search");

        Javalin.create(server -> {
            Http.common(server, stats);
            server.bundledPlugins.enableCors(cors -> cors.addRule(rule ->
                    rule.allowHost(Env.get("CONSOLE_ORIGIN", "http://localhost:5173"))));
            server.routes.get("/search", ctx -> {
                String text = ctx.queryParam("q");
                if (text == null || text.isBlank()) {
                    ctx.status(400).json(Map.of("error", "q is required"));
                    return;
                }
                var mode = QueryBuilder.Mode.valueOf(orElse(ctx.queryParam("mode"), "hybrid").toUpperCase(Locale.ROOT));
                int size = Math.clamp(Integer.parseInt(orElse(ctx.queryParam("size"), "10")), 1, 50);
                JsonNode settings = config.get();
                byte[] vector = Embedder.version(settings.path("embedding_version").asText("v1")).embed(text);
                ObjectNode body = QueryBuilder.build(text, vector, mode, size, settings, ctx.queryParam("category"));

                long started = System.nanoTime();
                var response = search.request("POST", "/" + Env.readAlias() + "/_search", body);
                long millis = (System.nanoTime() - started) / 1_000_000;
                stats.add("searches", 1);
                if (!response.ok()) {
                    stats.add("search_errors", 1);
                    ctx.status(502).json(Map.of("error", response.body().path("error").path("reason").asText("search failed")));
                    return;
                }
                ctx.contentType("application/json").result(render(response.body(), mode, millis).toString());
            });
        }).start(Env.getInt("PORT", 8083));
    }

    private static ObjectNode render(JsonNode response, QueryBuilder.Mode mode, long millis) {
        ObjectNode out = Json.MAPPER.createObjectNode();
        out.put("mode", mode.name().toLowerCase(Locale.ROOT));
        out.put("took_ms", millis);
        ArrayNode hits = out.putArray("hits");
        for (JsonNode hit : response.path("hits").path("hits")) {
            ObjectNode item = hits.addObject();
            item.put("score", hit.path("_score").asDouble());
            item.setAll((ObjectNode) hit.path("_source"));
        }
        return out;
    }

    private static String orElse(String value, String fallback) {
        return value == null || value.isBlank() ? fallback : value;
    }
}
