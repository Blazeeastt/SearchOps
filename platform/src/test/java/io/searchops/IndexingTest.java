package io.searchops;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.fasterxml.jackson.databind.JsonNode;
import io.searchops.core.CatalogEvent;
import io.searchops.core.Json;
import io.searchops.indexer.BulkOutcome;
import io.searchops.indexer.DocumentWriter;
import java.io.ByteArrayOutputStream;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;

class IndexingTest {
    private static JsonNode[] write(CatalogEvent event) throws Exception {
        var out = new ByteArrayOutputStream();
        new DocumentWriter("products-write", "v1", "2026-12-30T00:00:00Z").write(event, out);
        String[] lines = out.toString("UTF-8").split("\n");
        assertEquals(2, lines.length);
        return new JsonNode[] {Json.MAPPER.readTree(lines[0]).path("index"), Json.MAPPER.readTree(lines[1])};
    }

    @Test
    void theCatalogueVersionBecomesTheDocumentVersion() throws Exception {
        var doc = Json.MAPPER.readTree("{\"sku\":\"P1\",\"title\":\"Delano red sofa\",\"brand\":\"Delano\",\"price\":10.5}");
        var lines = write(new CatalogEvent("P1", 42, CatalogEvent.Op.UPSERT, doc));
        assertEquals("P1", lines[0].path("_id").asText());
        assertEquals(42, lines[0].path("version").asLong());
        assertEquals("external", lines[0].path("version_type").asText());
        assertEquals(10.5, lines[1].path("price").asDouble());
        assertEquals("v1", lines[1].path("embedding_version").asText());
        assertEquals(64, lines[1].path("embedding").size());
    }

    @Test
    void aDeleteLeavesATombstoneThatKeepsTheVersion() throws Exception {
        var lines = write(new CatalogEvent("P1", 43, CatalogEvent.Op.DELETE, null));
        assertEquals(43, lines[0].path("version").asLong());
        assertTrue(lines[1].path("deleted").asBoolean());
        assertFalse(lines[1].has("title"));
        assertFalse(lines[1].has("embedding"));
    }

    @Test
    void theBrandStaysOutOfTheVector() throws Exception {
        var doc = Json.MAPPER.readTree("{\"title\":\"Delano red sofa\",\"brand\":\"Delano\",\"category\":\"furniture\"}");
        assertEquals(" red sofa furniture", DocumentWriter.textToEmbed(doc));
    }

    @ParameterizedTest
    @CsvSource({"200,INDEXED", "201,INDEXED", "409,STALE", "400,REJECTED", "403,RETRY", "404,RETRY", "429,RETRY", "503,RETRY"})
    void sortsBulkResults(int status, BulkOutcome expected) {
        assertEquals(expected, BulkOutcome.of(status, ""));
    }

    @Test
    void aClosedIndexIsRetriedAndNotADeadLetter() {
        assertEquals(BulkOutcome.RETRY, BulkOutcome.of(400, "index_closed_exception"));
    }
}
