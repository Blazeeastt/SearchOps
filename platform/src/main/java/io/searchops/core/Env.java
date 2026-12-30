package io.searchops.core;

/** Settings that come from the environment. Defaults match docker-compose.yml. */
public final class Env {
    private Env() {}

    public static String get(String name, String fallback) {
        String value = System.getenv(name);
        return value == null || value.isBlank() ? fallback : value;
    }

    public static int getInt(String name, int fallback) {
        return Integer.parseInt(get(name, Integer.toString(fallback)));
    }

    public static String kafka() { return get("KAFKA_BOOTSTRAP", "localhost:9092"); }
    /** PLAINTEXT on a laptop, SSL against a managed broker. */
    public static String kafkaSecurity() { return get("KAFKA_SECURITY_PROTOCOL", "PLAINTEXT"); }
    public static String openSearch() { return get("OPENSEARCH_URL", "http://localhost:9200"); }
    public static String jdbcUrl() { return get("DATABASE_JDBC_URL", "jdbc:postgresql://localhost:5432/searchops"); }
    public static String dbUser() { return get("DATABASE_USER", "searchops"); }
    public static String dbPassword() { return get("DATABASE_PASSWORD", "searchops"); }

    /** Prefix that keeps the evaluation environment apart from the main one on shared infrastructure. */
    public static String namespace() { return get("SEARCHOPS_NAMESPACE", ""); }

    public static String changesTopic() { return namespace() + "catalog.changes"; }
    public static String deadLetterTopic() { return namespace() + "catalog.dlq"; }
    public static String readAlias() { return namespace() + "products"; }
    public static String writeAlias() { return namespace() + "products-write"; }
}
