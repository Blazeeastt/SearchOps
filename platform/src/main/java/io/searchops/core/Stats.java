package io.searchops.core;

import com.fasterxml.jackson.databind.node.ObjectNode;
import java.time.Instant;
import java.util.Map;
import java.util.TreeMap;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.LongAdder;

/** Counters and timestamps that a service exposes on /stats. */
public final class Stats {
    private final Map<String, LongAdder> counters = new ConcurrentHashMap<>();
    private final Map<String, String> notes = new ConcurrentHashMap<>();
    private volatile Instant since = Instant.now();

    public void add(String name, long amount) {
        if (amount != 0) counters.computeIfAbsent(name, key -> new LongAdder()).add(amount);
    }

    public long count(String name) {
        LongAdder adder = counters.get(name);
        return adder == null ? 0 : adder.sum();
    }

    public void note(String name, String value) { notes.put(name, value); }
    public void mark(String name) { notes.put(name, Instant.now().toString()); }

    public void reset() {
        counters.clear();
        notes.clear();
        since = Instant.now();
    }

    public ObjectNode toJson() {
        ObjectNode node = Json.MAPPER.createObjectNode();
        node.put("since", since.toString());
        ObjectNode counts = node.putObject("counters");
        new TreeMap<>(counters).forEach((name, adder) -> counts.put(name, adder.sum()));
        ObjectNode details = node.putObject("notes");
        new TreeMap<>(notes).forEach(details::put);
        return node;
    }
}
