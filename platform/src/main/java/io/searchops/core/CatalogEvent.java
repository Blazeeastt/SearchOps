package io.searchops.core;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.io.IOException;

/**
 * One change to one product. The version is assigned by the catalogue database inside the same
 * transaction as the change, so it orders all events for a SKU no matter how they arrive.
 */
public record CatalogEvent(String sku, long version, Op op, JsonNode doc) {

    public enum Op { UPSERT, DELETE }

    public static class MalformedEventException extends Exception {
        public MalformedEventException(String message) { super(message); }
    }

    public static CatalogEvent parse(byte[] payload) throws MalformedEventException {
        JsonNode node;
        try {
            node = Json.MAPPER.readTree(payload);
        } catch (IOException e) {
            throw new MalformedEventException("invalid JSON: " + firstLine(e.getMessage()));
        }
        if (node == null || !node.isObject()) throw new MalformedEventException("event is not a JSON object");
        String sku = node.path("sku").asText("");
        if (sku.isBlank()) throw new MalformedEventException("missing field: sku");
        if (!node.path("version").canConvertToLong() || node.path("version").asLong() <= 0) {
            throw new MalformedEventException("missing or non-positive field: version");
        }
        Op op = switch (node.path("op").asText("")) {
            case "upsert" -> Op.UPSERT;
            case "delete" -> Op.DELETE;
            default -> throw new MalformedEventException("unknown op: '" + node.path("op").asText("") + "'");
        };
        JsonNode doc = node.path("doc");
        if (op == Op.UPSERT && !doc.isObject()) throw new MalformedEventException("upsert without a doc object");
        return new CatalogEvent(sku, node.path("version").asLong(), op, doc);
    }

    public static ObjectNode toJson(String sku, long version, Op op, JsonNode doc) {
        ObjectNode node = Json.MAPPER.createObjectNode();
        node.put("sku", sku);
        node.put("version", version);
        node.put("op", op.name().toLowerCase());
        if (op == Op.UPSERT) node.set("doc", doc);
        return node;
    }

    private static String firstLine(String message) {
        if (message == null) return "unreadable";
        int newline = message.indexOf('\n');
        return newline < 0 ? message : message.substring(0, newline);
    }
}
