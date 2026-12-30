"""Measures the read side on whatever index the read alias points to.

Four numbers: ranking quality for words, vectors and both together (NDCG@10), vector recall against
an exact scan, latency through the search API, and how long a catalogue change takes to show up.
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

from searchops.evaluation.index_benchmark import machine
from searchops.evaluation.relevance import evaluate, judged_queries
from searchops.opensearch import OpenSearch
from searchops.settings import settings


def recall(search: OpenSearch, index: str, samples: int = 50) -> float:
    """Share of the true ten nearest neighbours that the graph search finds, comparing by score."""
    random_docs = {
        "function_score": {"query": {"exists": {"field": "embedding"}}, "random_score": {"seed": 5, "field": "_seq_no"}}
    }
    hits = search.call("POST", f"/{index}/_search", {"size": samples, "query": random_docs, "_source": ["embedding"]})
    found = []
    for hit in hits["hits"]["hits"]:
        vector = hit["_source"]["embedding"]
        body = {"size": 10, "_source": False}
        graph = search.call(
            "POST", f"/{index}/_search", body | {"query": {"knn": {"embedding": {"vector": vector, "k": 100}}}}
        )
        script = {
            "source": "knn_score",
            "lang": "knn",
            "params": {"field": "embedding", "query_value": vector, "space_type": "cosinesimil"},
        }
        exact = search.call(
            "POST",
            f"/{index}/_search",
            body | {"query": {"script_score": {"query": {"exists": {"field": "embedding"}}, "script": script}}},
        )
        # The scan scores 1 + cosine and the graph scores half of that.
        cutoff = exact["hits"]["hits"][-1]["_score"] / 2 - 1e-5
        found.append(sum(h["_score"] >= cutoff for h in graph["hits"]["hits"]) / 10)
    return round(statistics.mean(found), 4)


def latency(clients: int, repeats: int = 4) -> dict:
    texts = [q.text for q in judged_queries()] * repeats
    with httpx.Client(timeout=30) as http:

        def once(text: str) -> float:
            started = time.perf_counter()
            http.get(f"{settings().search_url}/search", params={"q": text}).raise_for_status()
            return (time.perf_counter() - started) * 1000

        for text in texts[:200]:
            once(text)  # warm up
        started = time.perf_counter()
        with ThreadPoolExecutor(clients) as pool:
            times = sorted(pool.map(once, texts))
        elapsed = time.perf_counter() - started

    def pick(quantile: float) -> float:
        return round(times[int(len(times) * quantile)], 1)

    return {
        "clients": clients,
        "queries": len(times),
        "p50_ms": pick(0.5),
        "p95_ms": pick(0.95),
        "p99_ms": pick(0.99),
        "queries_per_second": round(len(times) / elapsed),
    }


def sync_delay(samples: int = 30) -> dict:
    """Changes a product through the catalogue API and waits until search returns the new value."""
    config = settings()
    search = OpenSearch()
    delays = []
    with httpx.Client(timeout=30) as http:
        for n in range(samples):
            sku = f"P{n * 61:08d}"
            product = http.get(f"{config.catalog_url}/products/{sku}").json()["doc"]
            marker = f"SYNC{time.time_ns()}"
            started = time.perf_counter()
            http.put(f"{config.catalog_url}/products/{sku}", json=product | {"supplier": marker}).raise_for_status()
            query = {"query": {"term": {"supplier": marker}}}
            while search.call("POST", f"/{config.read_alias}/_count", query)["count"] == 0:
                if time.perf_counter() - started > 30:
                    raise TimeoutError(f"{sku} did not show up")
                time.sleep(0.02)
            delays.append(time.perf_counter() - started)
            http.put(f"{config.catalog_url}/products/{sku}", json=product).raise_for_status()
    delays.sort()
    return {"changes": samples, "median_s": round(statistics.median(delays), 2), "max_s": round(delays[-1], 2)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    search = OpenSearch()
    index = search.alias_target(settings().read_alias)
    quality = {}
    for mode in ("lexical", "vector", "hybrid"):
        quality[mode] = evaluate(mode)
        quality[mode].pop("worst")
    result = {
        "products": search.count(index),
        "ndcg_at_10": quality,
        "vector_recall_at_10": recall(search, index),
        "latency": [latency(1), latency(4)],
        "sync_delay": sync_delay(),
        "machine": machine(),
    }
    print(json.dumps(result, indent=2))
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
