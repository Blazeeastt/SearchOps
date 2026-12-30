package io.searchops.search;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.searchops.core.Json;

/**
 * Builds the OpenSearch request for one search.
 *
 * <p>Hybrid mode runs BM25 and vector search side by side. BM25 scores have no upper bound and cosine
 * scores do, so OpenSearch first rescales each list to 0..1 and then adds them with the configured
 * weights.
 */
public final class QueryBuilder {
    public enum Mode { HYBRID, LEXICAL, VECTOR }

    /** How many candidates each side brings before the lists are merged. */
    static final int CANDIDATES = 100;

    private QueryBuilder() {}

    public static ObjectNode build(String text, byte[] vector, Mode mode, int size, JsonNode config, String category) {
        ObjectNode body = Json.MAPPER.createObjectNode();
        body.put("size", size);
        body.putArray("_source").add("sku").add("title").add("brand").add("category").add("product_type")
                .add("color").add("material").add("supplier").add("price").add("rating").add("in_stock");
        ArrayNode filters = filters(config, category);

        // With no known word in the query there is no vector to search with.
        Mode effective = vector == null ? Mode.LEXICAL : mode;
        switch (effective) {
            case LEXICAL -> body.set("query", lexical(text, config, filters));
            case VECTOR -> body.set("query", vector(vector, filters));
            case HYBRID -> {
                ObjectNode hybrid = body.putObject("query").putObject("hybrid");
                hybrid.putArray("queries").add(lexical(text, config, filters)).add(vector(vector, filters));
                hybrid.put("pagination_depth", CANDIDATES);
                body.set("search_pipeline", normalization(config));
            }
        }
        return body;
    }

    private static ObjectNode lexical(String text, JsonNode config, ArrayNode filters) {
        ObjectNode query = Json.MAPPER.createObjectNode();
        ObjectNode bool = query.putObject("bool");
        ObjectNode match = bool.putObject("must").putObject("multi_match");
        match.put("query", text);
        match.put("type", "cross_fields");
        match.put("operator", "or");
        match.put("minimum_should_match", "2<70%");
        match.putArray("fields")
                .add("title^" + config.path("title_boost").asDouble(3))
                .add("brand^" + config.path("brand_boost").asDouble(2))
                .add("category^" + config.path("category_boost").asDouble(1.5))
                .add("description^" + config.path("description_boost").asDouble(1));
        if (!filters.isEmpty()) bool.set("filter", filters.deepCopy());
        return query;
    }

    private static ObjectNode vector(byte[] vector, ArrayNode filters) {
        ObjectNode query = Json.MAPPER.createObjectNode();
        ObjectNode field = query.putObject("knn").putObject("embedding");
        ArrayNode values = field.putArray("vector");
        for (byte v : vector) values.add(v);
        field.put("k", CANDIDATES);
        if (!filters.isEmpty()) field.putObject("filter").putObject("bool").set("filter", filters.deepCopy());
        return query;
    }

    private static ArrayNode filters(JsonNode config, String category) {
        ArrayNode filters = Json.MAPPER.createArrayNode();
        config.path("filters").forEach(filters::add);
        if (category != null && !category.isBlank()) {
            filters.addObject().putObject("term").put("category.raw", category);
        }
        return filters;
    }

    private static ObjectNode normalization(JsonNode config) {
        ObjectNode pipeline = Json.MAPPER.createObjectNode();
        ObjectNode processor = pipeline.putArray("phase_results_processors").addObject().putObject("normalization-processor");
        processor.putObject("normalization").put("technique", "min_max");
        ObjectNode combination = processor.putObject("combination");
        combination.put("technique", "arithmetic_mean");
        // OpenSearch refuses weights that do not add up to 1, so the settings are treated as a ratio.
        double lexical = Math.max(0, config.path("lexical_weight").asDouble(0.5));
        double vector = Math.max(0, config.path("vector_weight").asDouble(0.5));
        double sum = lexical + vector;
        double share = sum == 0 ? 0.5 : Math.round(lexical / sum * 1000) / 1000.0;
        combination.putObject("parameters").putArray("weights").add(share).add(Math.round((1 - share) * 1000) / 1000.0);
        return pipeline;
    }
}
