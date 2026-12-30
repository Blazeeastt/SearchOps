package io.searchops;

import static org.junit.jupiter.api.Assertions.assertArrayEquals;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import io.searchops.core.Embedder;
import org.junit.jupiter.api.Test;

class EmbedderTest {
    private final Embedder v1 = Embedder.version("v1");

    private static double cosine(byte[] a, byte[] b) {
        double dot = 0;
        double na = 0;
        double nb = 0;
        for (int i = 0; i < a.length; i++) {
            dot += a[i] * b[i];
            na += a[i] * a[i];
            nb += b[i] * b[i];
        }
        return dot / Math.sqrt(na * nb);
    }

    @Test
    void relatedWordsAreCloserThanUnrelatedOnes() {
        assertTrue(cosine(v1.embed("purse"), v1.embed("handbag")) > cosine(v1.embed("purse"), v1.embed("keyboard")));
        assertTrue(cosine(v1.embed("journal"), v1.embed("notebook")) > cosine(v1.embed("journal"), v1.embed("shampoo")));
    }

    @Test
    void caseAndPunctuationDoNotMatter() {
        assertArrayEquals(v1.embed("Red Sofa"), v1.embed("red, sofa!"));
    }

    @Test
    void textWithNoKnownTokenHasNoVector() {
        assertNull(v1.embed("  --  "));
    }

    @Test
    void theTwoVersionsAreDifferentSpaces() {
        assertEquals(64, v1.dimension());
        double same = cosine(v1.embed("red sofa"), Embedder.version("v2").embed("red sofa"));
        assertTrue(Math.abs(same) < 0.5, "vectors of the same text should not agree across versions, got " + same);
    }
}
