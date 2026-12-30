package io.searchops;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.fasterxml.jackson.databind.JsonNode;
import io.searchops.core.Json;
import io.searchops.search.QueryBuilder;
import io.searchops.search.QueryBuilder.Mode;
import org.junit.jupiter.api.Test;

class QueryBuilderTest {
    private static final byte[] VECTOR = {1, -2, 3};

    private static JsonNode config(String json) throws Exception { return Json.MAPPER.readTree(json); }

    @Test
    void hybridUsesTheConfiguredWeights() throws Exception {
        var body = QueryBuilder.build("sofa", VECTOR, Mode.HYBRID, 10,
                config("{\"lexical_weight\":0.7,\"vector_weight\":0.3}"), null);
        assertEquals(2, body.at("/query/hybrid/queries").size());
        var weights = body.at("/search_pipeline/phase_results_processors/0/normalization-processor/combination/parameters/weights");
        assertEquals("[0.7,0.3]", weights.toString());
    }

    @Test
    void weightsAreARatioAndAlwaysAddUpToOne() throws Exception {
        var body = QueryBuilder.build("sofa", VECTOR, Mode.HYBRID, 10,
                config("{\"lexical_weight\":0.45,\"vector_weight\":0.5}"), null);
        var weights = body.at("/search_pipeline/phase_results_processors/0/normalization-processor/combination/parameters/weights");
        assertEquals("[0.474,0.526]", weights.toString());
    }

    @Test
    void aQueryWithoutAVectorFallsBackToWords() throws Exception {
        var body = QueryBuilder.build("zzz", null, Mode.HYBRID, 10, config("{}"), null);
        assertTrue(body.at("/query/hybrid").isMissingNode());
        assertEquals("zzz", body.at("/query/bool/must/multi_match/query").asText());
    }

    @Test
    void filtersReachBothSides() throws Exception {
        var body = QueryBuilder.build("sofa", VECTOR, Mode.HYBRID, 10,
                config("{\"filters\":[{\"term\":{\"in_stock\":true}}]}"), "furniture");
        assertEquals(2, body.at("/query/hybrid/queries/0/bool/filter").size());
        assertEquals(2, body.at("/query/hybrid/queries/1/knn/embedding/filter/bool/filter").size());
    }

    @Test
    void noFilterClauseWhenThereIsNothingToFilter() throws Exception {
        var body = QueryBuilder.build("sofa", VECTOR, Mode.VECTOR, 10, config("{}"), null);
        assertFalse(body.at("/query/knn/embedding").has("filter"));
    }
}
