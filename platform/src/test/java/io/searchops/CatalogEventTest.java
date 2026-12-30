package io.searchops;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import io.searchops.core.CatalogEvent;
import io.searchops.core.CatalogEvent.MalformedEventException;
import java.nio.charset.StandardCharsets;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;

class CatalogEventTest {
    private static CatalogEvent parse(String json) throws MalformedEventException {
        return CatalogEvent.parse(json.getBytes(StandardCharsets.UTF_8));
    }

    @Test
    void readsAnUpsert() throws Exception {
        var event = parse("{\"sku\":\"P1\",\"version\":4,\"op\":\"upsert\",\"doc\":{\"title\":\"sofa\"}}");
        assertEquals("P1", event.sku());
        assertEquals(4, event.version());
        assertEquals(CatalogEvent.Op.UPSERT, event.op());
        assertEquals("sofa", event.doc().path("title").asText());
    }

    @Test
    void aDeleteNeedsNoDocument() throws Exception {
        assertEquals(CatalogEvent.Op.DELETE, parse("{\"sku\":\"P1\",\"version\":4,\"op\":\"delete\"}").op());
    }

    @ParameterizedTest
    @CsvSource(delimiter = '|', quoteCharacter = '`', value = {
        "{\"sku\":\"P1\",\"version\":4,\"op\":\"ups | invalid JSON",
        "[]                                      | not a JSON object",
        "{\"version\":4,\"op\":\"delete\"}       | sku",
        "{\"sku\":\"P1\",\"op\":\"delete\"}      | version",
        "{\"sku\":\"P1\",\"version\":0,\"op\":\"delete\"} | version",
        "{\"sku\":\"P1\",\"version\":4,\"op\":\"patch\"}  | unknown op",
        "{\"sku\":\"P1\",\"version\":4,\"op\":\"upsert\"} | without a doc",
    })
    void namesWhatIsWrong(String json, String expected) {
        var error = assertThrows(MalformedEventException.class, () -> parse(json));
        assertTrue(error.getMessage().contains(expected), error.getMessage());
    }
}
