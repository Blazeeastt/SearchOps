package io.searchops.core;

import com.fasterxml.jackson.databind.JsonNode;
import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpRequest.BodyPublishers;
import java.net.http.HttpResponse;
import java.net.http.HttpResponse.BodyHandlers;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.Base64;

/**
 * A thin HTTP client for OpenSearch. The indexer writes bulk bodies straight to bytes, so a typed
 * client would only add another copy of every document.
 */
public final class OpenSearch {
    public record Response(int status, JsonNode body) {
        public boolean ok() { return status >= 200 && status < 300; }
    }

    private final HttpClient http = HttpClient.newBuilder()
            .version(HttpClient.Version.HTTP_1_1)
            .connectTimeout(Duration.ofSeconds(5))
            .build();
    private final String base;
    private final String authorization;

    public OpenSearch(String base) {
        this.base = base.replaceAll("/+$", "");
        String user = Env.get("OPENSEARCH_USER", "");
        this.authorization = user.isEmpty() ? null : "Basic " + Base64.getEncoder().encodeToString(
                (user + ":" + Env.get("OPENSEARCH_PASSWORD", "")).getBytes(StandardCharsets.UTF_8));
    }

    public Response request(String method, String path, JsonNode body) throws IOException, InterruptedException {
        byte[] bytes = body == null ? new byte[0] : Json.MAPPER.writeValueAsBytes(body);
        return send(method, path, bytes, bytes.length, "application/json");
    }

    public Response bulk(byte[] buffer, int length) throws IOException, InterruptedException {
        // filter_path drops the parts of each item that the indexer never reads.
        return send("POST", "/_bulk?filter_path=errors,items.*.status,items.*.error,items.*._id",
                buffer, length, "application/x-ndjson");
    }

    private Response send(String method, String path, byte[] body, int length, String contentType)
            throws IOException, InterruptedException {
        HttpRequest.Builder request = HttpRequest.newBuilder(URI.create(base + path))
                .timeout(Duration.ofSeconds(60))
                .header("Content-Type", contentType)
                .method(method, length == 0 ? BodyPublishers.noBody() : BodyPublishers.ofByteArray(body, 0, length));
        if (authorization != null) request.header("Authorization", authorization);
        HttpResponse<byte[]> response = http.send(request.build(), BodyHandlers.ofByteArray());
        byte[] payload = response.body();
        return new Response(response.statusCode(),
                payload.length == 0 ? Json.MAPPER.createObjectNode() : Json.MAPPER.readTree(payload));
    }
}
