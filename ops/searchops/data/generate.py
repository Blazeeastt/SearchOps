"""Generates the synthetic catalogue. The same seed always gives the same products.

Products are made in blocks of 10,000, and each block has its own random stream derived from the
seed and the block number. The output is therefore the same however many processes write it.
"""

from __future__ import annotations

import argparse
import json
import multiprocessing
import random
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import psycopg

from searchops.data.vocabulary import ADJECTIVES, BRANDS, COLORS, FEATURES, SUPPLIERS, TYPES
from searchops.settings import settings

BLOCK = 10_000


def sku_of(number: int) -> str:
    return f"P{number:08d}"


def make_product(number: int, rng: random.Random) -> dict:
    kind = TYPES[int(rng.random() * len(TYPES))]
    color = COLORS[int(rng.random() * len(COLORS))]
    material = kind.materials[int(rng.random() * len(kind.materials))]
    adjective = ADJECTIVES[int(rng.random() * len(ADJECTIVES))]
    brand = BRANDS[int(rng.random() * len(BRANDS))]
    use = kind.uses[int(rng.random() * len(kind.uses))]
    model = f"{chr(65 + int(rng.random() * 26))}{int(rng.random() * 900) + 100}"
    return {
        "sku": sku_of(number),
        "title": f"{brand} {model} {adjective} {material} {kind.name}, {color}",
        "description": f"A {adjective} {color} {kind.name} in {material}, {use}. "
        f"{FEATURES[int(rng.random() * len(FEATURES))]}",
        "brand": brand,
        "category": kind.category,
        "product_type": kind.name,
        "color": color,
        "material": material,
        "supplier": SUPPLIERS[int(rng.random() * len(SUPPLIERS))],
        "price": round(kind.price * rng.lognormvariate(0, 0.35), 2),
        "rating": round(min(5.0, max(1.0, rng.gauss(4.1, 0.6))), 1),
        "rating_count": int(rng.expovariate(1 / 80)),
        "in_stock": rng.random() < 0.9,
    }


def products(count: int, seed: int, block: int) -> Iterator[dict]:
    rng = random.Random(f"{seed}:{block}")
    first = block * BLOCK
    for number in range(first, min(first + BLOCK, count)):
        yield make_product(number, rng)


def _load_blocks(job: tuple[str, int, int, list[int]]) -> int:
    url, count, seed, blocks = job
    rows = 0
    # An established catalogue: nothing in it counts as a recent change.
    written = datetime.now(UTC) - timedelta(days=3)
    with (
        psycopg.connect(url) as db,
        db.cursor() as cursor,
        cursor.copy("COPY products (sku, version, doc, updated_at) FROM STDIN") as copy,
    ):
        for block in blocks:
            for product in products(count, seed, block):
                copy.write_row((product["sku"], 1, json.dumps(product), written))
                rows += 1
    return rows


def load(count: int, seed: int, workers: int, url: str | None = None) -> int:
    """Replaces everything in the products table with `count` generated rows."""
    url = url or settings().database_url
    with psycopg.connect(url, autocommit=True) as db:
        db.execute("TRUNCATE products, products_history, outbox RESTART IDENTITY")
    blocks = list(range((count + BLOCK - 1) // BLOCK))
    jobs = [(url, count, seed, blocks[i::workers]) for i in range(workers)]
    if workers == 1:
        rows = _load_blocks(jobs[0])
    else:
        with multiprocessing.Pool(workers) as pool:
            rows = sum(pool.map(_load_blocks, jobs))
    with psycopg.connect(url, autocommit=True) as db:
        db.execute("ANALYZE products")
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description="Fill the catalogue database with synthetic products.")
    parser.add_argument("--count", type=int, default=2_000_000)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()
    started = time.time()
    rows = load(args.count, args.seed, args.workers)
    print(f"loaded {rows:,} products in {time.time() - started:.1f}s (seed {args.seed})")


if __name__ == "__main__":
    main()
