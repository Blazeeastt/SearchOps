"""Read-only measurements of the running system.

These functions return numbers and samples. They never name a cause: that is the job of whoever
reads them, whether that is an agent, the rule-based baseline or a person at the console.
"""

from __future__ import annotations

import json
import statistics
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

import httpx
from kafka import KafkaAdminClient, KafkaConsumer, TopicPartition

from searchops import database
from searchops.evaluation.relevance import CLASSES, evaluate
from searchops.opensearch import OpenSearch
from searchops.settings import settings

RECENT = "24 hours"


@lru_cache
def _search() -> OpenSearch:
    return OpenSearch()


@lru_cache
def _kafka_admin() -> KafkaAdminClient:
    return KafkaAdminClient(**settings().kafka_client)


def _seconds_since(timestamp: str | datetime | None) -> float | None:
    if timestamp is None:
        return None
    if isinstance(timestamp, str):
        timestamp = datetime.fromisoformat(timestamp)
    return round((datetime.now(UTC) - timestamp).total_seconds(), 1)


def _service_stats(url: str) -> dict | None:
    try:
        return httpx.get(f"{url}/stats", timeout=2).raise_for_status().json()
    except httpx.HTTPError:
        return None


# --- The path from the catalogue to the index ---------------------------------------------------


def _consumer_lag() -> dict:
    topic = settings().changes_topic
    consumer = KafkaConsumer(**settings().kafka_client)
    try:
        partitions = [TopicPartition(topic, p) for p in consumer.partitions_for_topic(topic) or []]
        ends = consumer.end_offsets(partitions)
        starts = consumer.beginning_offsets(partitions)
    finally:
        consumer.close()
    group = settings().consumer_group
    committed = _kafka_admin().list_group_offsets({group: None}).get(group, {})
    lag = {}
    for partition, end in ends.items():
        offset = committed.get(partition)
        position = offset.offset if offset is not None and offset.offset >= 0 else starts[partition]
        lag[partition.partition] = max(0, end - position)
    return {"events_waiting": sum(lag.values()), "partitions_with_events_waiting": sum(1 for v in lag.values() if v)}


def pipeline_status() -> dict:
    """Every step a change goes through, in order."""
    outbox = database.row(
        """SELECT count(*) AS waiting, min(created_at) AS oldest,
                  count(*) FILTER (WHERE op = 'delete') AS deletes FROM outbox"""
    )
    changed = database.row(
        f"""SELECT count(*) FILTER (WHERE NOT deleted) AS upserts, count(*) FILTER (WHERE deleted) AS deletes
            FROM products WHERE updated_at > now() - interval '{RECENT}'"""
    )
    relay = _service_stats(settings().catalog_url)
    indexer = _service_stats(settings().indexer_url)
    result: dict[str, Any] = {
        "1_catalogue": {
            "products_changed_recently": changed["upserts"],
            "products_deleted_recently": changed["deletes"],
        },
        "2_outbox": {"rows_waiting": outbox["waiting"], "oldest_waiting_seconds": _seconds_since(outbox["oldest"])},
    }
    if relay is None:
        result["3_relay"] = {"responding": False}
    else:
        counters, notes = relay["counters"], relay["notes"]
        result["3_relay"] = {
            "responding": True,
            "published_upserts": counters.get("relay_published_upserts", 0),
            "published_deletes": counters.get("relay_published_deletes", 0),
            "last_publish_seconds_ago": _seconds_since(notes.get("relay_last_publish_at")),
            "errors": counters.get("relay_errors", 0),
        }
        if notes.get("relay_last_error"):
            result["3_relay"]["last_error"] = notes["relay_last_error"][:200]
            result["3_relay"]["stuck_on"] = notes.get("relay_stuck_on")
    result["4_queue"] = _consumer_lag()
    if indexer is None:
        result["5_indexer"] = {"responding": False}
    else:
        counters, notes = indexer["counters"], indexer["notes"]
        result["5_indexer"] = {
            "responding": True,
            "received_upserts": counters.get("received_upserts", 0),
            "received_deletes": counters.get("received_deletes", 0),
            "written_upserts": counters.get("indexed_upserts", 0),
            "written_deletes": counters.get("indexed_deletes", 0),
            "skipped_because_index_has_newer_version": counters.get("skipped_stale", 0),
            "sent_to_dead_letters": sum(v for k, v in counters.items() if k.startswith("dead_lettered.")),
            "retries": sum(v for k, v in counters.items() if k.startswith("retries.")),
            "last_write_seconds_ago": _seconds_since(notes.get("last_indexed_at")),
        }
        if notes.get("indexer_last_error"):
            result["5_indexer"]["last_error"] = notes["indexer_last_error"][:300]
    return result


def index_status() -> dict:
    """Which index serves reads, which one takes writes, and any write block."""
    config = settings()
    read, write = _search().alias_target(config.read_alias), _search().alias_target(config.write_alias)
    result = {"search_reads_from": read, "indexer_writes_to": write}
    indexes = {}
    for name in {read, write} - {None}:
        flat = _search().call("GET", f"/{name}/_settings?flat_settings=true")[name]["settings"]
        live = _search().call("POST", f"/{name}/_count", {"query": {"bool": {"must_not": {"term": {"deleted": True}}}}})
        indexes[name] = {
            "products": live["count"],
            "created": datetime.fromtimestamp(int(flat["index.creation_date"]) / 1000, UTC).isoformat(
                timespec="seconds"
            ),
            "blocks": [
                key.removeprefix("index.blocks.")
                for key, value in flat.items()
                if key.startswith("index.blocks.") and value == "true"
            ],
        }
    result["indexes"] = indexes
    return result


def compare_source_and_index(sample: int = 200) -> dict:
    """Looks up recently changed products, and some untouched ones, through the read alias."""
    sample = max(10, min(sample, 500))
    recent = database.rows(
        f"""SELECT sku, version, deleted FROM products WHERE updated_at > now() - interval '{RECENT}'
            ORDER BY updated_at DESC LIMIT %s""",
        sample,
    )
    live = database.row("SELECT count(*) AS n FROM products WHERE NOT deleted")["n"]
    percent = min(100.0, 400.0 * sample / max(live, 1))
    untouched = database.rows(
        f"""SELECT sku, version, deleted FROM products TABLESAMPLE SYSTEM (%s)
            WHERE updated_at <= now() - interval '{RECENT}' LIMIT %s""",
        percent,
        sample,
    )
    visible = _search().call(
        "POST", f"/{settings().read_alias}/_count", {"query": {"bool": {"must_not": {"term": {"deleted": True}}}}}
    )["count"]
    return {
        "products_in_catalogue": live,
        "products_in_search": visible,
        "recently_changed": _compare(recent),
        "not_changed_recently": _compare(untouched),
    }


def _compare(products: list[dict]) -> dict:
    names = (
        "in_step",
        "search_has_older_version",
        "search_has_newer_version",
        "missing_from_search",
        "removed_from_catalogue_but_still_in_search",
    )
    counts = dict.fromkeys(names, 0)
    example = None
    if products:
        body = {"docs": [{"_id": p["sku"], "_source": ["deleted"]} for p in products]}
        found = _search().call("POST", f"/{settings().read_alias}/_mget", body)["docs"]
        for product, doc in zip(products, found, strict=True):
            gone = doc.get("found") and doc["_source"].get("deleted", False)
            if product["deleted"]:
                state = "in_step" if not doc.get("found") or gone else names[4]
            elif not doc.get("found") or gone:
                state = names[3]
            elif doc["_version"] < product["version"]:
                state = names[1]
            elif doc["_version"] > product["version"]:
                state = names[2]
            else:
                state = "in_step"
            counts[state] += 1
            if state != "in_step" and example is None:
                example = {
                    "sku": product["sku"],
                    "catalogue_version": product["version"],
                    "search_version": doc.get("_version"),
                }
    result = {"checked": len(products)} | {k: v for k, v in counts.items() if v or k == "in_step"}
    if example:
        result["example"] = example
    return result


def dead_letters(limit: int = 3) -> dict:
    """Events the indexer refused for good, grouped by reason, with a few samples."""
    partition = TopicPartition(settings().dead_letter_topic, 0)
    consumer = KafkaConsumer(**settings().kafka_client, consumer_timeout_ms=1000, max_poll_records=500)
    groups: dict[str, dict] = {}
    total = 0
    try:
        consumer.assign([partition])
        start, end = consumer.beginning_offsets([partition])[partition], consumer.end_offsets([partition])[partition]
        consumer.seek(partition, max(start, end - 2000))
        while consumer.position(partition) < end:
            batch = consumer.poll(timeout_ms=1000)
            if not batch:
                break
            for record in batch.get(partition, []):
                total += 1
                headers = {k: v.decode("utf-8", "replace") for k, v in record.headers}
                group = groups.setdefault(headers.get("reason", "unknown"), {"events": 0, "samples": []})
                group["events"] += 1
                if len(group["samples"]) < max(1, min(limit, 5)):
                    group["samples"].append(
                        {
                            "error": headers.get("detail", "")[:220],
                            "event": record.value.decode("utf-8", "replace")[:160],
                        }
                    )
    finally:
        consumer.close()
    return {"total": total, "by_reason": groups}


def config_changes(component: str | None = None) -> list[dict]:
    """Recent changes to the runtime settings of the relay, the indexer or search, newest first."""
    history = database.rows(
        """SELECT key, version, value, changed_by, changed_at,
                   lag(value) OVER (PARTITION BY key ORDER BY id) AS before FROM config_history ORDER BY id DESC"""
    )
    changes = []
    for entry in history:
        if entry["before"] is None or (component and entry["key"] != component):
            continue
        fields = entry["value"].keys() | entry["before"].keys()
        changed = {
            f: {"from": entry["before"].get(f), "to": entry["value"].get(f)}
            for f in sorted(fields)
            if entry["before"].get(f) != entry["value"].get(f)
        }
        if changed:
            changes.append(
                {
                    "component": entry["key"],
                    "minutes_ago": round(_seconds_since(entry["changed_at"]) / 60, 1),
                    "by": entry["changed_by"],
                    "changed": changed,
                }
            )
    return changes[:10]


# --- The data itself -----------------------------------------------------------------------------

FIELDS = ("title", "description", "brand", "category", "color", "material")


def supplier_changes(limit: int = 5) -> dict:
    """What each supplier changed recently, next to what the same products looked like before."""
    changed = database.rows(
        f"""SELECT p.sku, p.doc, before.doc AS before FROM products p
            LEFT JOIN LATERAL (SELECT doc FROM products_history h WHERE h.sku = p.sku ORDER BY id DESC LIMIT 1) before ON true
            WHERE p.updated_at > now() - interval '{RECENT}' AND NOT p.deleted"""
    )
    suppliers: dict[str, list[dict]] = {}
    for product in changed:
        suppliers.setdefault(product["doc"].get("supplier") or "unknown", []).append(product)
    busiest = sorted(suppliers.items(), key=lambda item: -len(item[1]))[: max(1, min(limit, 10))]
    return {
        "suppliers_with_changes": len(suppliers),
        "busiest": [{"supplier": name, **_describe(products)} for name, products in busiest],
    }


def _describe(products: list[dict]) -> dict:
    count = len(products)
    new = [p for p in products if p["before"] is None]
    updated = [p for p in products if p["before"] is not None]
    result: dict[str, Any] = {"products_changed": count, "of_which_new": len(new)}

    prices = [(p["before"].get("price"), p["doc"].get("price")) for p in updated]
    numeric = [(a, b) for a, b in prices if isinstance(a, (int, float)) and isinstance(b, (int, float))]
    if numeric:
        result["median_price"] = {
            "before": round(statistics.median(a for a, _ in numeric), 2),
            "now": round(statistics.median(b for _, b in numeric), 2),
        }
    wrong_type = {}
    for field, kind in (("price", (int, float)), ("rating", (int, float)), ("in_stock", bool)):
        bad = [p["doc"][field] for p in products if field in p["doc"] and not isinstance(p["doc"][field], kind)]
        if bad:
            wrong_type[field] = {"products": len(bad), "sample": bad[0]}
    if wrong_type:
        result["fields_with_unusual_type"] = wrong_type
    empty = {f: sum(1 for p in products if not p["doc"].get(f)) for f in FIELDS}
    result["products_with_empty_field"] = {f: n for f, n in empty.items() if n} or "none"
    moved = [
        (p["before"].get("category"), p["doc"].get("category"))
        for p in updated
        if p["doc"].get("category") and p["before"].get("category") != p["doc"].get("category")
    ]
    result["products_that_changed_category"] = len(moved)
    if moved:
        result["category_change_example"] = {"from": moved[0][0], "to": moved[0][1]}
    odd = [p["doc"]["title"] for p in products if _odd_text(p["doc"].get("title"))]
    result["titles_with_odd_characters"] = len(odd)
    if odd:
        result["odd_title_example"] = odd[0][:90]
    if new:
        titles = [p["doc"].get("title") for p in new]
        same = database.row(
            """SELECT count(DISTINCT n.t) AS copies FROM unnest(%s::text[]) AS n(t)
               JOIN products p ON md5(p.doc->>'title') = md5(n.t) AND p.sku <> ALL(%s::text[])""",
            titles,
            [p["sku"] for p in new],
        )
        result["new_products_with_title_of_an_existing_one"] = same["copies"]
    return result


def _odd_text(title: Any) -> bool:
    return isinstance(title, str) and any(ord(c) > 127 or c in "&<>;\\" for c in title)


def sample_changes(supplier: str, limit: int = 3) -> list[dict]:
    """A few recently changed products from one supplier, showing only the fields that differ."""
    found = database.rows(
        f"""SELECT p.sku, p.doc, before.doc AS before FROM products p
            LEFT JOIN LATERAL (SELECT doc FROM products_history h WHERE h.sku = p.sku ORDER BY id DESC LIMIT 1) before ON true
            WHERE p.updated_at > now() - interval '{RECENT}' AND p.doc->>'supplier' = %s AND NOT p.deleted
            ORDER BY p.updated_at DESC LIMIT %s""",
        supplier,
        max(1, min(limit, 5)),
    )
    samples = []
    for product in found:
        if product["before"] is None:
            samples.append({"sku": product["sku"], "new_product": product["doc"].get("title")})
            continue
        fields = sorted(product["doc"].keys() | product["before"].keys())
        samples.append(
            {
                "sku": product["sku"],
                "changed": {
                    f: {"from": product["before"].get(f), "to": product["doc"].get(f)}
                    for f in fields
                    if product["before"].get(f) != product["doc"].get(f)
                },
            }
        )
    return samples


# --- Ranking ------------------------------------------------------------------------------------


def relevance_scores() -> dict:
    """NDCG@10 per query class, now and at the last healthy measurement, for each half of search."""
    usual = {r["name"]: r["scores"] for r in database.rows("SELECT name, scores FROM relevance_baseline")}
    report: dict[str, Any] = {}
    for label, mode in (("combined", "hybrid"), ("word_only", "lexical"), ("vector_only", "vector")):
        now = evaluate(mode)
        report[label] = {
            kind: {"now": now[kind], "usual": usual.get(mode, {}).get(kind)} for kind in ("overall", *CLASSES)
        }
        if "failed_queries" in now:
            report[label]["failed_queries"], report[label]["error"] = now["failed_queries"], now["first_error"]
    return report


def search_settings() -> dict:
    return database.row("SELECT value FROM runtime_config WHERE key = 'search'")["value"]


def search_settings_report() -> dict:
    """The live search settings next to the last known good ones."""
    now = search_settings()
    good = database.row("SELECT value FROM config_history WHERE key = 'search' AND known_good ORDER BY id DESC LIMIT 1")
    if good is None:
        return {name: {"now": value} for name, value in now.items()}
    return {
        name: {"now": now.get(name), "usual": good["value"].get(name)}
        for name in sorted(now.keys() | good["value"].keys())
    }


def analyze_query(text: str) -> dict:
    """How the index splits and expands a query before matching it."""
    tokens = _search().call(
        "POST", f"/{settings().read_alias}/_analyze", {"field": "title", "text": text, "analyzer": "product_search"}
    )
    return {"query": text, "tokens": [t["token"] for t in tokens["tokens"]]}


def vector_versions() -> dict:
    """Which embedding version the indexed vectors came from, and which one queries use."""
    found = _search().call(
        "POST",
        f"/{settings().read_alias}/_search",
        {
            "size": 0,
            "aggs": {"versions": {"terms": {"field": "embedding_version", "missing": "no vector"}}},
            "query": {"bool": {"must_not": {"term": {"deleted": True}}}},
        },
    )
    return {
        "queries_use": search_settings().get("embedding_version"),
        "products_by_vector_version": {b["key"]: b["doc_count"] for b in found["aggregations"]["versions"]["buckets"]},
    }


def compare_rankings(query: str) -> dict:
    """The top results for one query from words alone, vectors alone, and both together."""
    result = {}
    for mode in ("lexical", "vector", "hybrid"):
        response = httpx.get(
            f"{settings().search_url}/search", params={"q": query, "mode": mode, "size": 3}, timeout=30
        )
        result[mode] = (
            [hit["title"] for hit in response.json().get("hits", [])] if response.is_success else response.text[:200]
        )
    return result


# --- Everything at a glance ---------------------------------------------------------------------


def health_overview() -> dict:
    """The dashboard an on-call person would open first."""
    compared = compare_source_and_index(200)
    recent = compared["recently_changed"]
    status = pipeline_status()
    now = evaluate("hybrid")
    usual = database.row("SELECT scores FROM relevance_baseline WHERE name = 'hybrid'")
    suppliers = supplier_changes(3)["busiest"]
    return {
        "recent_changes_visible_in_search": f"{recent['in_step']} of {recent['checked']}",
        "products_in_catalogue": compared["products_in_catalogue"],
        "products_in_search": compared["products_in_search"],
        "outbox_rows_waiting": status["2_outbox"]["rows_waiting"],
        "queue_events_waiting": status["4_queue"]["events_waiting"],
        "dead_letters": status["5_indexer"].get("sent_to_dead_letters", "indexer not responding"),
        "search_quality": {"now": now["overall"], "usual": usual["scores"]["overall"] if usual else None},
        "products_changed_recently_by_supplier": {s["supplier"]: s["products_changed"] for s in suppliers},
    }


def as_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str, separators=(", ", ": "))
