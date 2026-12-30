"""Distil a sentence-transformer into a static token table that Java can use at indexing speed.

This follows the Model2Vec recipe: run every vocabulary token through the teacher model once,
reduce with PCA, and weight tokens by smooth inverse frequency. A document vector is then a
weighted mean of table rows, which costs microseconds instead of milliseconds.

The teacher runs behind any OpenAI-compatible embeddings endpoint, for example llama.cpp:

    llama-server -m mxbai-embed-large.gguf --embeddings --pooling mean --port 8101 -np 64 -c 16384
    python ml/distill_embeddings.py --gguf mxbai-embed-large.gguf --url http://127.0.0.1:8101 \
        --out platform/src/main/resources/embeddings/v1.bin

Output layout (little endian): int32 rows, int32 dim, then per row float32 scale + dim int8.
The vocabulary goes to vocab.txt.gz next to it, one token per line, "▁" marking a word start.
"""

from __future__ import annotations

import argparse
import gzip
import json
import struct
import time
import urllib.request
from pathlib import Path

import numpy as np
from gguf import GGUFReader


def read_vocab(path: str) -> list[str]:
    field = GGUFReader(path).fields["tokenizer.ggml.tokens"]
    return [bytes(field.parts[i]).decode("utf-8") for i in field.data]


def teacher_vectors(url: str, ids: list[int], cls: int, sep: int, batch: int = 512) -> np.ndarray:
    rows: list[list[float]] = []
    started = time.time()
    for start in range(0, len(ids), batch):
        body = json.dumps({"input": [[cls, i, sep] for i in ids[start : start + batch]]}).encode()
        request = urllib.request.Request(
            f"{url}/v1/embeddings", body, {"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(request) as response:
            data = sorted(json.load(response)["data"], key=lambda d: d["index"])
        rows.extend(d["embedding"] for d in data)
        print(f"{len(rows)}/{len(ids)} tokens, {time.time() - started:.0f}s", flush=True)
    return np.asarray(rows, dtype=np.float32)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gguf", required=True)
    parser.add_argument("--url", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--dim", type=int, default=64)
    args = parser.parse_args()

    vocab = read_vocab(args.gguf)
    usable = [i for i, t in enumerate(vocab) if t and not t.startswith("[")]
    raw = teacher_vectors(args.url, usable, vocab.index("[CLS]"), vocab.index("[SEP]"))

    centred = raw - raw.mean(axis=0)
    # PCA through the covariance matrix: 1024x1024 is cheap, a 30k-row SVD is not.
    values, vectors = np.linalg.eigh(np.cov(centred, rowvar=False))
    basis = vectors[:, ::-1][:, : args.dim]
    kept = values[::-1][: args.dim].sum() / values.sum()
    reduced = centred @ basis
    reduced /= np.linalg.norm(reduced, axis=1, keepdims=True) + 1e-9

    # BERT vocabularies are roughly ordered by frequency, so rank gives a Zipf estimate.
    rank = np.arange(2, len(usable) + 2)
    probability = (1 / rank) / (1 / rank).sum()
    weight = 1e-3 / (1e-3 + probability)

    table = np.zeros((len(vocab), args.dim), dtype=np.int8)
    scale = np.zeros(len(vocab), dtype=np.float32)
    table[usable] = np.clip(np.round(reduced * 127), -127, 127).astype(np.int8)
    scale[usable] = weight / 127

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("wb") as handle:
        handle.write(struct.pack("<ii", len(vocab), args.dim))
        for row_scale, row in zip(scale, table):
            handle.write(struct.pack("<f", row_scale))
            handle.write(row.tobytes())
    with gzip.GzipFile(out.with_name("vocab.txt.gz"), "wb", mtime=0) as handle:
        handle.write("\n".join(vocab).encode("utf-8"))
    print(f"wrote {out} ({out.stat().st_size / 1e6:.1f} MB), PCA keeps {kept:.1%} of the variance")


if __name__ == "__main__":
    main()
