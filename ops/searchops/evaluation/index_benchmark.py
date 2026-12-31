"""Times a full load: catalogue database -> Kafka -> indexer -> searchable in OpenSearch.

The clock starts when the backfill is requested and stops when a refresh has made every product
searchable, both by word and by vector. Generating the data and filling the database are not part
of it. The script prints the settings and the machine next to the result, and writes the lot as JSON.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
import psycopg

from searchops.opensearch import OpenSearch
from searchops.settings import settings


def machine() -> dict:
    model = "unknown"
    cpuinfo = Path("/proc/cpuinfo")
    if cpuinfo.exists():
        model = next(
            (
                line.split(":", 1)[1].strip()
                for line in cpuinfo.read_text().splitlines()
                if line.startswith("model name")
            ),
            model,
        )
    memory = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2**30
    return {"cpu": model, "cores": os.cpu_count(), "memory_gb": round(memory, 1), "os": platform.platform()}


def run(shards: int, readers: int, timeout: int) -> dict:
    config = settings()
    search = OpenSearch()
    admin = {"X-Admin-Token": config.admin_token}
    with psycopg.connect(config.database_url) as db:
        expected = db.execute("SELECT count(*) FROM products WHERE NOT deleted").fetchone()[0]

    index = f"{config.read_alias}-bench-{int(time.time())}"
    # Usual bulk-load settings: no periodic refresh, and fsync in the background.
    load_settings = {
        "number_of_shards": shards,
        "refresh_interval": "-1",
        "translog.durability": "async",
        "translog.flush_threshold_size": "2gb",
    }
    search.create_index(index, load_settings)
    search.point_alias(config.write_alias, index, write=True)
    httpx.post(f"{config.indexer_url}/admin/reset-stats", headers=admin).raise_for_status()

    started_at = datetime.now(UTC)
    started = time.perf_counter()
    httpx.post(f"{config.catalog_url}/admin/backfill", params={"readers": readers}, headers=admin).raise_for_status()
    progress = []
    while True:
        time.sleep(1)
        elapsed = time.perf_counter() - started
        counters = httpx.get(f"{config.indexer_url}/stats", timeout=30).json()["counters"]
        done = counters.get("indexed_upserts", 0)
        if not progress or elapsed - progress[-1]["seconds"] >= 10:
            progress.append({"seconds": round(elapsed, 1), "indexed": done})
            print(f"{elapsed:6.1f}s  {done:>9,}", flush=True)
        if done >= expected:
            break
        if elapsed > timeout:
            raise TimeoutError(f"only {done:,} of {expected:,} after {timeout}s: {counters}")
    acknowledged = time.perf_counter() - started
    search.call("POST", f"/{index}/_refresh")
    searchable = time.perf_counter() - started
    count = search.count(index)
    if count != expected:
        raise AssertionError(f"index holds {count:,} products, expected {expected:,}")

    # Back to normal settings. The flush matters: without it, a restart would replay the whole load.
    normal = {"refresh_interval": "1s", "translog.durability": "request", "translog.flush_threshold_size": None}
    search.call("PUT", f"/{index}/_settings", {"index": normal})
    search.call("POST", f"/{index}/_flush")
    search.point_alias(config.read_alias, index)
    while search.call("GET", f"/{index}/_stats/merge")["_all"]["total"]["merges"]["current"] > 0:
        time.sleep(1)
    settled = time.perf_counter() - started
    stats = search.call("GET", f"/{index}/_stats/store,segments")["_all"]["total"]
    return {
        "started_at": started_at.isoformat(timespec="seconds"),
        "products": count,
        "seconds_until_acknowledged": round(acknowledged, 1),
        "seconds_until_searchable": round(searchable, 1),
        "seconds_until_merges_settled": round(settled, 1),
        "products_per_second": round(count / searchable),
        "index": {
            "name": index,
            "shards": shards,
            "load_settings": load_settings,
            "size_gb": round(stats["store"]["size_in_bytes"] / 2**30, 2),
            "segments": stats["segments"]["count"],
        },
        "indexer_counters": counters,
        "progress": progress,
        "machine": machine(),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shards", type=int, default=2)
    parser.add_argument("--readers", type=int, default=3)
    parser.add_argument("--timeout", type=int, default=1800)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    result = run(args.shards, args.readers, args.timeout)
    print(json.dumps(result, indent=2))
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
