package io.searchops.indexer;

import com.fasterxml.jackson.core.JsonFactory;
import com.fasterxml.jackson.core.JsonGenerator;
import com.fasterxml.jackson.databind.JsonNode;
import io.searchops.core.CatalogEvent;
import io.searchops.core.Embedder;
import io.searchops.core.Json;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;

/**
 * Writes one event as the two lines OpenSearch's bulk API expects.
 *
 * <p>The catalogue version goes in as an external version, so OpenSearch itself refuses anything
 * older than what it holds. A delete is written as a tombstone document rather than as a delete
 * operation: OpenSearch forgets the version of a deleted document after index.gc_deletes (60 seconds
 * by default), and an old event replayed after that would bring the product back.
 */
public final class DocumentWriter {
    private static final JsonFactory FACTORY = Json.MAPPER.getFactory();

    private final String index;
    private final Embedder embedder;
    private final String embeddingVersion;
    private final String indexedAt;

    public DocumentWriter(String index, String embeddingVersion, String indexedAt) {
        this.index = index;
        this.embedder = Embedder.version(embeddingVersion);
        this.embeddingVersion = embeddingVersion;
        this.indexedAt = indexedAt;
    }

    public void write(CatalogEvent event, ByteArrayOutputStream out) throws IOException {
        String id = Json.MAPPER.writeValueAsString(event.sku());
        out.writeBytes(("{\"index\":{\"_index\":\"" + index + "\",\"_id\":" + id + ",\"version\":" + event.version()
                + ",\"version_type\":\"external\"}}\n").getBytes(StandardCharsets.UTF_8));
        try (JsonGenerator json = FACTORY.createGenerator(out).disable(JsonGenerator.Feature.AUTO_CLOSE_TARGET)) {
            json.writeStartObject();
            json.writeStringField("sku", event.sku());
            json.writeStringField("indexed_at", indexedAt);
            if (event.op() == CatalogEvent.Op.DELETE) {
                json.writeBooleanField("deleted", true);
            } else {
                writeProduct(event.doc(), json);
            }
            json.writeEndObject();
        }
        out.write('\n');
    }

    private void writeProduct(JsonNode doc, JsonGenerator json) throws IOException {
        var fields = doc.fields();
        while (fields.hasNext()) {
            var field = fields.next();
            if ("sku".equals(field.getKey())) continue;
            json.writeFieldName(field.getKey());
            json.writeTree(field.getValue());
        }
        byte[] vector = embedder.embed(textToEmbed(doc));
        if (vector != null) {
            json.writeStringField("embedding_version", embeddingVersion);
            json.writeArrayFieldStart("embedding");
            for (byte v : vector) json.writeNumber(v);
            json.writeEndArray();
        }
    }

    /** Brand names are invented words with no meaning to the model, so they stay out of the vector. */
    public static String textToEmbed(JsonNode doc) {
        String title = doc.path("title").asText("");
        String brand = doc.path("brand").asText("");
        if (!brand.isEmpty() && title.startsWith(brand)) title = title.substring(brand.length());
        return title + " " + doc.path("category").asText("");
    }
}
