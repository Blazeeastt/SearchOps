package io.searchops.indexer;

import com.fasterxml.jackson.databind.JsonNode;

/** What to do about one item of a bulk response. */
public enum BulkOutcome {
    /** The document was written. */
    INDEXED,
    /** OpenSearch already holds this version or a newer one. Expected after a redelivery. */
    STALE,
    /** Nothing is wrong with the document. The cluster could not take it now. */
    RETRY,
    /** The document can never be indexed as it is. */
    REJECTED;

    public static BulkOutcome of(int status, String errorType) {
        if (status >= 200 && status < 300) return INDEXED;
        if (status == 409) return STALE;
        // The index closes for a moment while its analyzers change. That comes back as a plain 400.
        if (errorType.equals("index_closed_exception")) return RETRY;
        // A write block (403) and a missing index (404) are the cluster's problem, not the document's.
        if (status == 403 || status == 404 || status == 429 || status >= 500) return RETRY;
        return REJECTED;
    }

    /** The error type and reason, with the nested cause that names the field. */
    public static String describe(JsonNode error) {
        String reason = error.path("type").asText("unknown") + ": " + error.path("reason").asText("");
        String cause = error.path("caused_by").path("reason").asText("");
        return cause.isEmpty() ? reason : reason + " (" + cause + ")";
    }
}
