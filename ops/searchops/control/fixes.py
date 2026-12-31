"""Every change the control plane can make. Agents choose from this list and cannot add to it.

Each fix knows how to preview itself without touching anything, how to apply itself, and how to
undo what it did. `apply` returns whatever `undo` will need.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from searchops import database, observe
from searchops.evaluation.relevance import evaluate
from searchops.opensearch import OpenSearch
from searchops.settings import settings

COMPONENTS = ("relay", "indexer", "search")
SERVICES = ("catalog", "indexer")


class FixError(ValueError):
    """The fix cannot run with these parameters, or there is nothing for it to do."""


@dataclass(frozen=True)
class Fix:
    name: str
    does: str
    params: dict[str, str]
    changes_ranking: bool = False

    def preview(self, params: dict) -> dict:
        return globals()[f"_preview_{self.name}"](**self._checked(params))

    def apply(self, params: dict) -> dict:
        return globals()[f"_apply_{self.name}"](**self._checked(params))

    def undo(self, record: dict) -> None:
        globals()[f"_undo_{self.name}"](record)

    def _checked(self, params: dict) -> dict:
        if set(params) != set(self.params):
            wanted = f"the parameters {sorted(self.params)}" if self.params else "no parameters, so params must be {}"
            raise FixError(f"{self.name} takes {wanted}; got {sorted(params)}")
        return params


FIXES = {
    fix.name: fix
    for fix in (
        Fix(
            "restore_settings",
            "Puts the settings of one component back to the last known good version.",
            {"component": "relay, indexer or search"},
            changes_ranking=True,
        ),
        Fix("restart_service", "Restarts a service that hangs.", {"service": "catalog or indexer"}),
        Fix("park_blocking_row", "Moves the outbox row that the relay cannot publish out of the way.", {}),
        Fix("lift_write_block", "Removes the write block from the index that the indexer writes to.", {}),
        Fix(
            "resync_products",
            "Sends products whose search copy differs from the catalogue through the pipeline again.",
            {},
        ),
        Fix(
            "switch_read_alias",
            "Makes search read from the index that the indexer writes to.",
            {},
            changes_ranking=True,
        ),
        Fix(
            "undo_supplier_feed",
            "Puts back a supplier's products as they were before their recent changes.",
            {"supplier": "a supplier id such as SUP-001"},
        ),
        Fix(
            "restore_query_analysis",
            "Restores the synonyms and analyzers from the index definition. Search pauses for a moment.",
            {},
            changes_ranking=True,
        ),
        Fix(
            "reembed_products",
            "Rebuilds the vectors that do not match the version queries use.",
            {},
            changes_ranking=True,
        ),
    )
}


def validate(steps: Any) -> list[dict]:
    """Checks a proposal's steps. Anything that is not on the list is refused here."""
    if not isinstance(steps, list) or not 1 <= len(steps) <= 3:
        raise FixError("a proposal needs one to three steps")
    checked = []
    for step in steps:
        fix = FIXES.get(step.get("action")) if isinstance(step, dict) else None
        if fix is None:
            raise FixError(f"unknown action in {step!r}; choose from {sorted(FIXES)}")
        checked.append({"action": fix.name, "params": fix._checked(step.get("params") or {})})
    return checked


# --- Settings -----------------------------------------------------------------------------------


def _known_good(component: str) -> tuple[dict, dict]:
    if component not in COMPONENTS:
        raise FixError(f"component must be one of {COMPONENTS}")
    current = database.row("SELECT value FROM runtime_config WHERE key = %s", component)["value"]
    good = database.row(
        "SELECT value FROM config_history WHERE key = %s AND known_good ORDER BY id DESC LIMIT 1", component
    )
    if good is None:
        raise FixError(f"no known good settings recorded for {component}")
    return current, good["value"]


def _set_config(component: str, value: dict, who: str) -> None:
    with database.connect("admin") as db:
        db.execute(
            "UPDATE runtime_config SET value = %s, version = version + 1, changed_by = %s, changed_at = now() WHERE key = %s",
            (json.dumps(value), who, component),
        )


def _preview_restore_settings(component: str) -> dict:
    current, good = _known_good(component)
    changes = {
        f: {"from": current.get(f), "to": good.get(f)}
        for f in sorted(current.keys() | good.keys())
        if current.get(f) != good.get(f)
    }
    if not changes:
        raise FixError(f"{component} already has its known good settings")
    result: dict[str, Any] = {"changes": changes}
    if component == "search":
        # Offline evaluation: score the candidate settings while shoppers keep the current ones.
        result["search_quality"] = {
            "now": evaluate("hybrid")["overall"],
            "with_this_fix": evaluate("hybrid", candidate=good)["overall"],
        }
    return result


def _apply_restore_settings(component: str) -> dict:
    current, good = _known_good(component)
    if current == good:
        raise FixError(f"{component} already has its known good settings")
    _set_config(component, good, "searchops")
    return {"component": component, "previous": current}


def _undo_restore_settings(record: dict) -> None:
    _set_config(record["component"], record["previous"], "searchops")


# --- Services -----------------------------------------------------------------------------------


def _preview_restart_service(service: str) -> dict:
    if service not in SERVICES:
        raise FixError(f"service must be one of {SERVICES}")
    url = settings().catalog_url if service == "catalog" else settings().indexer_url
    return {"service": service, "responding_now": observe._service_stats(url) is not None}


def _apply_restart_service(service: str) -> dict:
    _preview_restart_service(service)
    if cluster := os.environ.get("ECS_CLUSTER"):
        import boto3

        boto3.client("ecs").update_service(cluster=cluster, service=service, forceNewDeployment=True)
        return {}
    command = os.environ.get("RESTART_COMMAND")
    if not command:
        raise FixError("neither ECS_CLUSTER nor RESTART_COMMAND is set, so a person has to restart the service")
    done = subprocess.run([*command.split(), service], capture_output=True, text=True, timeout=120, check=False)
    if done.returncode:
        raise FixError(f"restart failed: {done.stderr.strip()[:300]}")
    return {}


def _undo_restart_service(record: dict) -> None:
    """A restart has nothing to put back."""


# --- Outbox -------------------------------------------------------------------------------------


def _blocking_row() -> dict:
    found = database.row("SELECT id, sku, op, length(doc::text) AS bytes FROM outbox ORDER BY id LIMIT 1")
    if found is None:
        raise FixError("the outbox is empty")
    stats = observe._service_stats(settings().catalog_url)
    if not stats or not stats["counters"].get("relay_errors"):
        raise FixError("the relay reports no failed row, so nothing is blocking the outbox")
    return found


def _preview_park_blocking_row() -> dict:
    return {
        "row": _blocking_row(),
        "note": "The product keeps its catalogue data. Its search copy stays old until someone corrects it.",
    }


def _apply_park_blocking_row() -> dict:
    row = _blocking_row()
    with database.connect("admin") as db:
        db.execute(
            """WITH moved AS (DELETE FROM outbox WHERE id = %s RETURNING id, sku, version, op, doc, created_at)
                      INSERT INTO outbox_parked (id, sku, version, op, doc, created_at) SELECT * FROM moved""",
            (row["id"],),
        )
    return {"id": row["id"]}


def _undo_park_blocking_row(record: dict) -> None:
    with database.connect("admin") as db:
        db.execute(
            """WITH moved AS (DELETE FROM outbox_parked WHERE id = %s RETURNING id, sku, version, op, doc, created_at)
                      INSERT INTO outbox (id, sku, version, op, doc, created_at) SELECT * FROM moved""",
            (record["id"],),
        )


# --- Index --------------------------------------------------------------------------------------


def _write_index() -> str:
    name = OpenSearch().alias_target(settings().write_alias)
    if name is None:
        raise FixError("there is no write index")
    return name


def _blocks(index: str) -> list[str]:
    return observe.index_status()["indexes"][index]["blocks"]


def _preview_lift_write_block() -> dict:
    index = _write_index()
    blocks = _blocks(index)
    if not blocks:
        raise FixError(f"{index} has no write block")
    return {"index": index, "blocks": blocks}


def _apply_lift_write_block() -> dict:
    found = _preview_lift_write_block()
    for block in found["blocks"]:
        OpenSearch().call("PUT", f"/{found['index']}/_settings", {f"index.blocks.{block}": None})
    return found


def _undo_lift_write_block(record: dict) -> None:
    for block in record["blocks"]:
        OpenSearch().call("PUT", f"/{record['index']}/_settings", {f"index.blocks.{block}": True})


def _preview_switch_read_alias() -> dict:
    status = observe.index_status()
    if status["search_reads_from"] == status["indexer_writes_to"]:
        raise FixError("search already reads from the write index")
    return {
        "search_reads_from": status["search_reads_from"],
        "will_read_from": status["indexer_writes_to"],
        "products": {name: info["products"] for name, info in status["indexes"].items()},
    }


def _apply_switch_read_alias() -> dict:
    search = OpenSearch()
    previous, target = search.alias_target(settings().read_alias), _write_index()
    if previous == target:
        raise FixError("search already reads from the write index")
    search.point_alias(settings().read_alias, target)
    return {"previous": previous}


def _undo_switch_read_alias(record: dict) -> None:
    OpenSearch().point_alias(settings().read_alias, record["previous"])


def _analysis(index: str) -> dict:
    return OpenSearch().call("GET", f"/{index}/_settings")[index]["settings"]["index"]["analysis"]


def _set_analysis(index: str, analysis: dict) -> None:
    search = OpenSearch()
    search.call("POST", f"/{index}/_close")
    try:
        search.call("PUT", f"/{index}/_settings", {"analysis": analysis})
    finally:
        search.call("POST", f"/{index}/_open")
        search.call("GET", f"/_cluster/health/{index}?wait_for_status=yellow&timeout=60s")


def _defined_analysis() -> dict:
    return json.loads(settings().index_definition.read_text())["settings"]["analysis"]


def _same_query_analysis(a: dict, b: dict) -> bool:
    return (
        a["filter"].get("product_synonyms") == b["filter"].get("product_synonyms")
        and a["analyzer"]["product_search"] == b["analyzer"]["product_search"]
    )


def _preview_restore_query_analysis() -> dict:
    now, wanted = _analysis(_write_index()), _defined_analysis()
    if _same_query_analysis(now, wanted):
        raise FixError("the query analysis already matches the index definition")

    def synonyms(analysis: dict) -> int:
        return len(analysis["filter"].get("product_synonyms", {}).get("synonyms", []))

    return {
        "synonym_rules": {"now": synonyms(now), "after": synonyms(wanted)},
        "query_filters": {
            "now": now["analyzer"]["product_search"]["filter"],
            "after": wanted["analyzer"]["product_search"]["filter"],
        },
    }


def _apply_restore_query_analysis() -> dict:
    index = _write_index()
    previous, wanted = _analysis(index), _defined_analysis()
    if _same_query_analysis(previous, wanted):
        raise FixError("the query analysis already matches the index definition")
    _set_analysis(index, wanted)
    return {"index": index, "previous": previous}


def _undo_restore_query_analysis(record: dict) -> None:
    _set_analysis(record["index"], record["previous"])


# --- Products -----------------------------------------------------------------------------------


def _indexed_versions() -> Iterator[list[dict]]:
    """Every live product in the write index with its version, a page at a time."""
    search = OpenSearch()
    index = _write_index()
    search.call("POST", f"/{index}/_refresh")
    page = search.call(
        "POST",
        f"/{index}/_search?scroll=2m",
        {
            "size": 5000,
            "version": True,
            "_source": ["embedding_version"],
            "sort": ["_doc"],
            "query": {"bool": {"must_not": {"term": {"deleted": True}}}},
        },
    )
    try:
        while hits := page["hits"]["hits"]:
            yield [
                {"sku": h["_id"], "version": h["_version"], "embedding": h["_source"].get("embedding_version")}
                for h in hits
            ]
            page = search.call("POST", "/_search/scroll", {"scroll": "2m", "scroll_id": page["_scroll_id"]})
    finally:
        search.call("DELETE", "/_search/scroll", {"scroll_id": page["_scroll_id"]})


def _out_of_step(db) -> dict[str, int]:
    """Fills a temporary table with what the index holds and finds every product that differs."""
    db.execute("DROP TABLE IF EXISTS indexed")
    db.execute("CREATE TEMP TABLE indexed (sku text PRIMARY KEY, version bigint)")
    with db.cursor().copy("COPY indexed FROM STDIN") as copy:
        for page in _indexed_versions():
            for item in page:
                copy.write_row((item["sku"], item["version"]))
    return db.execute("""
        SELECT count(*) FILTER (WHERE i.sku IS NULL AND NOT p.deleted) AS missing,
               count(*) FILTER (WHERE i.sku IS NOT NULL AND p.sku IS NOT NULL AND NOT p.deleted AND i.version <> p.version) AS different_version,
               count(*) FILTER (WHERE i.sku IS NOT NULL AND (p.sku IS NULL OR p.deleted)) AS should_be_gone
        FROM products p FULL JOIN indexed i USING (sku)""").fetchone()


def _preview_resync_products() -> dict:
    with database.connect("reader") as db:  # the reader role may create temporary tables and nothing else
        found = _out_of_step(db)
        db.rollback()
    if not any(found.values()):
        raise FixError("search already matches the catalogue")
    return {"products_to_send_again": found}


def _apply_resync_products() -> dict:
    with database.connect("admin") as db:
        found = _out_of_step(db)
        if not any(found.values()):
            raise FixError("search already matches the catalogue")
        # The new version is above both sides, whichever of them ran ahead.
        db.execute("""
            WITH bumped AS (
                UPDATE products p SET version = greatest(p.version, coalesce(i.version, 0)) + 1
                FROM products q LEFT JOIN indexed i ON i.sku = q.sku
                WHERE p.sku = q.sku AND ((NOT q.deleted AND (i.sku IS NULL OR i.version <> q.version)) OR (q.deleted AND i.sku IS NOT NULL))
                RETURNING p.sku, p.version, p.deleted, p.doc)
            INSERT INTO outbox (sku, version, op, doc)
            SELECT sku, version, CASE WHEN deleted THEN 'delete' ELSE 'upsert' END, CASE WHEN deleted THEN NULL ELSE doc END FROM bumped""")
        db.execute("""INSERT INTO outbox (sku, version, op)
                      SELECT i.sku, i.version + 1, 'delete' FROM indexed i LEFT JOIN products p USING (sku) WHERE p.sku IS NULL""")
    return {"sent": found}


def _undo_resync_products(record: dict) -> None:
    """The catalogue is the truth, so a search copy that matches it is not something to take back."""


def _recent_feed(supplier: str) -> dict:
    found = database.row(
        f"""SELECT count(*) FILTER (WHERE before.doc IS NOT NULL) AS changed, count(*) FILTER (WHERE before.doc IS NULL) AS added
            FROM products p LEFT JOIN LATERAL
                (SELECT doc FROM products_history h WHERE h.sku = p.sku ORDER BY id DESC LIMIT 1) before ON true
            WHERE p.updated_at > now() - interval '{observe.RECENT}' AND NOT p.deleted AND p.doc->>'supplier' = %s""",
        supplier,
    )
    if not found["changed"] and not found["added"]:
        raise FixError(f"{supplier} has no recent changes")
    return found


def _preview_undo_supplier_feed(supplier: str) -> dict:
    found = _recent_feed(supplier)
    return {
        "products_to_put_back": found["changed"],
        "new_products_to_remove": found["added"],
        "examples": observe.sample_changes(supplier, 2),
    }


def _apply_undo_supplier_feed(supplier: str) -> dict:
    _recent_feed(supplier)
    with database.connect("admin") as db:
        restored = db.execute(
            f"""
            WITH target AS (
                SELECT p.sku, p.doc AS current, before.doc AS before FROM products p LEFT JOIN LATERAL
                    (SELECT doc FROM products_history h WHERE h.sku = p.sku ORDER BY id DESC LIMIT 1) before ON true
                WHERE p.updated_at > now() - interval '{observe.RECENT}' AND NOT p.deleted AND p.doc->>'supplier' = %s),
            changed AS (
                UPDATE products p SET doc = coalesce(t.before, p.doc), deleted = (t.before IS NULL), version = p.version + 1, updated_at = now()
                FROM target t WHERE p.sku = t.sku RETURNING p.sku, p.version, p.deleted, p.doc),
            queued AS (
                INSERT INTO outbox (sku, version, op, doc)
                SELECT sku, version, CASE WHEN deleted THEN 'delete' ELSE 'upsert' END, CASE WHEN deleted THEN NULL ELSE doc END FROM changed)
            SELECT sku, current, before IS NULL AS was_new FROM target""",
            (supplier,),
        ).fetchall()
    return {"products": [{"sku": r["sku"], "doc": r["current"]} for r in restored]}


def _undo_undo_supplier_feed(record: dict) -> None:
    with database.connect("admin") as db:
        for product in record["products"]:
            db.execute(
                """WITH saved AS (UPDATE products SET doc = %s, deleted = false, version = version + 1, updated_at = now()
                              WHERE sku = %s RETURNING sku, version, doc)
                          INSERT INTO outbox (sku, version, op, doc) SELECT sku, version, 'upsert', doc FROM saved""",
                (json.dumps(product["doc"]), product["sku"]),
            )


def _wrong_vectors() -> tuple[str, list[str]]:
    wanted = observe.search_settings().get("embedding_version", "v1")
    return wanted, [p["sku"] for page in _indexed_versions() for p in page if p["embedding"] not in (wanted, None)]


def _preview_reembed_products() -> dict:
    wanted, skus = _wrong_vectors()
    if not skus:
        raise FixError("every vector already matches the version queries use")
    return {"queries_use": wanted, "products_to_rebuild": len(skus)}


def _apply_reembed_products() -> dict:
    wanted, skus = _wrong_vectors()
    current = database.row("SELECT value FROM runtime_config WHERE key = 'indexer'")["value"]
    if not skus:
        raise FixError("every vector already matches the version queries use")
    if current.get("embedding_version") != wanted:
        _set_config("indexer", current | {"embedding_version": wanted}, "searchops")
        # Events queued before the indexer sees the change would get the old vectors again.
        _wait_for_config()
    with database.connect("admin") as db:
        db.execute(
            """WITH bumped AS (UPDATE products SET version = version + 1 WHERE sku = ANY(%s) AND NOT deleted RETURNING sku, version, doc)
                      INSERT INTO outbox (sku, version, op, doc) SELECT sku, version, 'upsert', doc FROM bumped""",
            (skus,),
        )
    return {"previous_indexer_settings": current}


def _undo_reembed_products(record: dict) -> None:
    _set_config("indexer", record["previous_indexer_settings"], "searchops")


def _wait_for_config() -> None:
    time.sleep(1.2)  # services poll their settings twice a second
