"""Checks against the running evaluation stack. Every one of them changes real state and puts it back.

docker compose up -d --wait postgres kafka opensearch
python -m searchops.evaluation.environment
pytest -m live
"""

import json
import os
import random
import subprocess
import time

import psycopg
import pytest

pytestmark = pytest.mark.live
if not os.environ.get("SEARCHOPS_LIVE"):
    pytest.skip("set SEARCHOPS_LIVE=1 with the evaluation stack running", allow_module_level=True)

from searchops import audit, database, observe  # noqa: E402
from searchops.causes import CAUSES  # noqa: E402
from searchops.control import workflow  # noqa: E402
from searchops.control.fixes import validate  # noqa: E402
from searchops.evaluation import recovery  # noqa: E402
from searchops.evaluation.environment import Environment  # noqa: E402
from searchops.evaluation.failures import Case, inject  # noqa: E402


@pytest.fixture(scope="module")
def shared() -> Environment:
    return Environment()


@pytest.fixture
def env(shared) -> Environment:
    shared.reset()
    return shared


def propose(steps: list[dict]) -> int:
    incident = workflow.open_incident("a test")
    with database.connect("proposer") as db:
        db.execute(
            "INSERT INTO proposals (incident_id, steps, rationale, proposed_by) VALUES (%s, %s, 'a test', 'remediation')",
            (incident, json.dumps(validate(steps))),
        )
    return database.row("SELECT max(id) AS id FROM proposals")["id"]


def in_search(env: Environment, sku: str) -> dict:
    env.settle()
    return env.search.call("GET", f"/{env.index}/_doc/{sku}", missing_ok=True)


# --- Version-safe indexing ----------------------------------------------------------------------


def test_a_late_old_event_does_not_overwrite_newer_data(env):
    product = env.pick_products(random.Random(1), 1)[0]
    old = database.row("SELECT version, doc FROM products WHERE sku = %s", product["sku"])
    env.write(upserts=[product | {"price": 12345.0}])
    assert in_search(env, product["sku"])["_source"]["price"] == 12345.0
    late = {"sku": product["sku"], "version": old["version"], "op": "upsert", "doc": old["doc"]}
    env.publish_raw([json.dumps(late).encode()] * 3)
    assert in_search(env, product["sku"])["_source"]["price"] == 12345.0


def test_a_late_old_event_does_not_bring_a_deleted_product_back(env):
    product = env.pick_products(random.Random(2), 1)[0]
    old = database.row("SELECT version, doc FROM products WHERE sku = %s", product["sku"])
    env.write(deletes=[product["sku"]])
    assert in_search(env, product["sku"])["_source"]["deleted"] is True
    env.publish_raw(
        [json.dumps({"sku": product["sku"], "version": old["version"], "op": "upsert", "doc": old["doc"]}).encode()]
    )
    found = in_search(env, product["sku"])
    assert found["_source"]["deleted"] is True and "title" not in found["_source"]


def test_nothing_is_lost_when_the_indexer_is_killed_in_the_middle(env):
    products = env.pick_products(random.Random(3), 3000)
    for start in range(0, len(products), 500):
        env.write(upserts=[p | {"price": round(p["price"] + 1, 2)} for p in products[start : start + 500]])
    subprocess.run(["docker", "kill", "searchops-eval-indexer-1"], check=True, capture_output=True)
    subprocess.run(["docker", "start", "searchops-eval-indexer-1"], check=True, capture_output=True)
    deadline = time.time() + 90
    while time.time() < deadline:
        time.sleep(1)
        if observe.pipeline_status()["4_queue"]["events_waiting"] == 0:
            break
    env.search.call("POST", f"/{env.index}/_refresh")
    compared = observe.compare_source_and_index(500)
    assert compared["recently_changed"]["in_step"] == compared["recently_changed"]["checked"] == 500


def test_a_change_that_commits_late_is_still_published(env):
    """Its outbox row has a lower id than rows the relay has published and removed already."""
    slow, *quick = env.pick_products(random.Random(4), 40)
    with database.connect("admin") as db:
        db.execute(
            """WITH saved AS (UPDATE products SET doc = %s, version = version + 1, updated_at = now()
                   WHERE sku = %s RETURNING sku, version, doc)
               INSERT INTO outbox (sku, version, op, doc) SELECT sku, version, 'upsert', doc FROM saved""",
            (json.dumps(slow | {"price": 54321.0}), slow["sku"]),
        )
        for product in quick:
            env.write(upserts=[product | {"price": 1.5}])
    assert in_search(env, slow["sku"])["_source"]["price"] == 54321.0


# --- Every failure can be repaired with the fixes on the list --------------------------------------


def right_fix(case: Case) -> list[dict]:
    """The fix a careful person would choose from the runbook. It reads the platform, not the label's mechanism."""
    settings_changed = {c["component"] for c in observe.config_changes()}
    supplier = {"supplier": observe.supplier_changes(1)["busiest"][0]["supplier"]}
    if case.cause == "relay_stopped":
        blocked = observe.pipeline_status()["3_relay"]["errors"] > 0
        return [
            {"action": "park_blocking_row"}
            if blocked
            else {"action": "restore_settings", "params": {"component": "relay"}}
        ]
    if case.cause == "indexer_stopped":
        responds = observe.pipeline_status()["5_indexer"]["responding"]
        return [
            {"action": "restore_settings", "params": {"component": "indexer"}}
            if responds
            else {"action": "restart_service", "params": {"service": "indexer"}}
        ]
    if case.cause == "lost_deletes":
        first = [
            {"action": "restore_settings", "params": {"component": c}}
            for c in ("relay", "indexer")
            if c in settings_changed
        ]
        return [*first, {"action": "resync_products"}]
    if case.cause == "embedding_mismatch":
        partly = len(observe.vector_versions()["products_by_vector_version"]) > 1
        return [
            {"action": "reembed_products"}
            if partly
            else {"action": "restore_settings", "params": {"component": "search"}}
        ]
    if case.cause in ("malformed_events", "version_regression"):
        return [{"action": "resync_products"}]
    if case.cause in ("wrong_field_boosts", "wrong_hybrid_weights", "overly_strict_filter"):
        return [{"action": "restore_settings", "params": {"component": "search"}}]
    single = {
        "index_write_block": "lift_write_block",
        "stale_read_alias": "switch_read_alias",
        "synonyms_missing": "restore_query_analysis",
    }
    if case.cause in single:
        return [{"action": single[case.cause]}]
    return [{"action": "undo_supplier_feed", "params": supplier}]


@pytest.mark.parametrize("mechanism", ["A", "B"])
@pytest.mark.parametrize("cause", [c.name for c in CAUSES])
def test_the_right_fix_brings_the_platform_back(env, cause, mechanism):
    case = Case("live", cause, mechanism, 9_000 + len(cause) * 7 + ord(mechanism), "a test")
    inject(env, case)
    assert not recovery.recovered(case, patience=0), "the failure has no effect that the check can see"
    outcome = workflow.approve(propose(right_fix(case)), "test")
    assert outcome["status"] == "applied", outcome
    assert recovery.recovered(case), outcome


# --- Guard rails --------------------------------------------------------------------------------


def test_an_applied_fix_can_be_rolled_back(env):
    env.change_config("search", {"title_boost": 0.02}, "test")
    env.let_config_settle()
    proposal = propose([{"action": "restore_settings", "params": {"component": "search"}}])
    workflow.approve(proposal, "Asha")
    assert observe.search_settings()["title_boost"] == 3.0
    workflow.roll_back(proposal, "Asha")
    assert observe.search_settings()["title_boost"] == 0.02


def test_a_proposal_is_decided_once(env):
    env.change_config("search", {"title_boost": 0.02}, "test")
    proposal = propose([{"action": "restore_settings", "params": {"component": "search"}}])
    workflow.reject(proposal, "Asha", "not now")
    with pytest.raises(workflow.DecisionError):
        workflow.approve(proposal, "Ben")


def test_steps_already_done_are_undone_when_a_later_one_fails(env):
    env.change_config("search", {"title_boost": 0.02}, "test")
    env.let_config_settle()
    steps = [{"action": "restore_settings", "params": {"component": "search"}}, {"action": "lift_write_block"}]
    outcome = workflow.approve(propose(steps), "Asha")
    assert outcome["status"] == "failed" and "no write block" in outcome["error"]
    assert observe.search_settings()["title_boost"] == 0.02


def test_a_fix_that_hurts_ranking_is_rolled_back_by_itself(env):
    """The known good settings are made bad here, so restoring them makes search worse."""
    with database.connect("admin") as db:
        db.execute(
            """UPDATE config_history SET value = value || '{"filters": [{"range": {"rating": {"gte": 4.9}}}]}'
               WHERE key = 'search' AND known_good"""
        )
    env.change_config("search", {"title_boost": 3.1}, "test")
    env.let_config_settle()
    outcome = workflow.approve(propose([{"action": "restore_settings", "params": {"component": "search"}}]), "Asha")
    assert outcome["status"] == "rolled_back", outcome
    assert observe.search_settings()["filters"] == [] and observe.search_settings()["title_boost"] == 3.1


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE products SET version = 1",
        "UPDATE runtime_config SET value = '{}'",
        "UPDATE proposals SET status = 'applied'",
        "INSERT INTO audit_log (actor, event, detail, prev_hash, hash) VALUES ('x', 'x', '{}', '', '')",
    ],
)
@pytest.mark.parametrize("role", ["reader", "proposer"])
def test_the_tools_database_roles_cannot_change_the_platform(role, statement):
    with pytest.raises(psycopg.errors.InsufficientPrivilege), database.connect(role) as db:
        db.execute(statement)


def test_tampering_with_the_audit_trail_shows():
    audit.record("test", "one", {"n": 1})
    audit.record("test", "two", {"n": 2})
    assert audit.first_broken_row() is None
    with pytest.raises(psycopg.errors.RaiseException), database.connect("admin") as db:
        db.execute("UPDATE audit_log SET actor = 'someone else'")
    with database.connect("admin") as db:  # a superuser can switch the trigger off, and the chain still tells
        db.execute("ALTER TABLE audit_log DISABLE TRIGGER audit_is_append_only")
        changed = db.execute("SELECT max(id) - 1 AS id FROM audit_log").fetchone()["id"]
        db.execute("UPDATE audit_log SET actor = 'someone else' WHERE id = %s", (changed,))
        assert db.execute("SELECT first_broken_audit_row() AS id").fetchone()["id"] == changed
        db.rollback()
    assert audit.first_broken_row() is None
