package io.searchops.core;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.UncheckedIOException;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.zip.GZIPInputStream;

/**
 * Turns text into a vector by looking tokens up in a static table and taking a weighted mean.
 *
 * <p>The tables are distilled from sentence-transformers by ml/distill_embeddings.py. Each version is
 * a different vector space: vectors from v1 and v2 must never be compared with each other.
 */
public final class Embedder {
    private static final char WORD_START = '▁';
    private static final Map<String, Embedder> CACHE = new ConcurrentHashMap<>();
    private static volatile Map<String, Integer> vocabulary;

    private final int dim;
    private final float[] scale;
    private final byte[] table;

    private Embedder(int dim, float[] scale, byte[] table) {
        this.dim = dim;
        this.scale = scale;
        this.table = table;
    }

    public static Embedder version(String version) {
        return CACHE.computeIfAbsent(version, Embedder::load);
    }

    public int dimension() { return dim; }

    /** Returns null when no token is known, so that callers can fall back to lexical search. */
    public byte[] embed(String text) {
        Map<String, Integer> vocab = vocabulary();
        float[] sum = new float[dim];
        int known = 0;
        int length = text.length();
        int i = 0;
        while (i < length) {
            while (i < length && !Character.isLetterOrDigit(text.charAt(i))) i++;
            int start = i;
            while (i < length && Character.isLetterOrDigit(text.charAt(i))) i++;
            if (i > start) known += addWord(vocab, text.substring(start, i).toLowerCase(Locale.ROOT), sum);
        }
        return known == 0 ? null : quantize(sum);
    }

    /** Greedy longest-match WordPiece, the same rule the teacher's tokenizer uses. */
    private int addWord(Map<String, Integer> vocab, String word, float[] sum) {
        int position = 0;
        int added = 0;
        while (position < word.length()) {
            int end = word.length();
            Integer row = null;
            while (end > position) {
                String piece = word.substring(position, end);
                row = vocab.get(position == 0 ? WORD_START + piece : piece);
                if (row != null) break;
                end--;
            }
            if (row == null) return added;
            float s = scale[row];
            int offset = row * dim;
            for (int d = 0; d < dim; d++) sum[d] += s * table[offset + d];
            added++;
            position = end;
        }
        return added;
    }

    /** Int8 keeps the index about four times smaller than floats. Cosine similarity ignores the scale. */
    private static byte[] quantize(float[] vector) {
        float max = 1e-9f;
        for (float v : vector) max = Math.max(max, Math.abs(v));
        byte[] out = new byte[vector.length];
        for (int i = 0; i < vector.length; i++) out[i] = (byte) Math.round(vector[i] / max * 127);
        return out;
    }

    private static Embedder load(String version) {
        try (InputStream in = resource("/embeddings/" + version + ".bin")) {
            ByteBuffer buffer = ByteBuffer.wrap(in.readAllBytes()).order(ByteOrder.LITTLE_ENDIAN);
            int rows = buffer.getInt();
            int dim = buffer.getInt();
            float[] scale = new float[rows];
            byte[] table = new byte[rows * dim];
            for (int row = 0; row < rows; row++) {
                scale[row] = buffer.getFloat();
                buffer.get(table, row * dim, dim);
            }
            return new Embedder(dim, scale, table);
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        }
    }

    private static Map<String, Integer> vocabulary() {
        if (vocabulary == null) {
            synchronized (Embedder.class) {
                if (vocabulary == null) vocabulary = loadVocabulary();
            }
        }
        return vocabulary;
    }

    private static Map<String, Integer> loadVocabulary() {
        try (BufferedReader reader = new BufferedReader(new InputStreamReader(
                new GZIPInputStream(resource("/embeddings/vocab.txt.gz")), StandardCharsets.UTF_8))) {
            Map<String, Integer> vocab = new HashMap<>(65536);
            String line;
            int row = 0;
            while ((line = reader.readLine()) != null) vocab.put(line, row++);
            return vocab;
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        }
    }

    private static InputStream resource(String path) {
        InputStream in = Embedder.class.getResourceAsStream(path);
        if (in == null) throw new IllegalArgumentException("no embedding resource " + path);
        return in;
    }
}
