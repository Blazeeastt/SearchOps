"""Checks whether an approved fix really brings the platform back.

The evaluation approves the first proposal as it stands, in place of a person. Then it measures the
platform against what healthy means for that kind of failure, without asking the agents.
"""

from __future__ import annotations

import os
import time

from searchops import database, observe
from searchops.causes import BY_NAME
from searchops.control import workflow
from searchops.evaluation.environment import Environment
from searchops.evaluation.failures import Case
from searchops.evaluation.relevance import evaluate
from searchops.settings import REPO

os.environ.setdefault("RESTART_COMMAND", str(REPO / "ops/restart-eval-service.sh"))


def try_fix(environment: Environment, team, case: Case, diagnosis: dict) -> dict:
    incident = workflow.open_incident(case.symptom)
    if diagnosis["root_cause"] in ("no_fault", "error"):
        return {"proposed": None, "recovered": False}
    try:
        work = team.prepare_fix(incident, diagnosis)
    except Exception as error:
        return {"proposed": None, "error": str(error)[:300], "recovered": False}
    proposal = database.row("SELECT id, steps FROM proposals WHERE incident_id = %s ORDER BY id LIMIT 1", incident)
    if proposal is None:
        return {
            "proposed": None,
            "recovered": False,
            "steps": work["steps"],
            "seconds": work["seconds"],
            "usage": work["usage"],
        }
    outcome = workflow.approve(proposal["id"], "evaluation")
    return {
        "proposed": proposal["steps"],
        "outcome": outcome,
        "recovered": outcome["status"] == "applied" and recovered(case),
        "steps": work["steps"],
        "seconds": work["seconds"],
        "usage": work["usage"],
    }


def recovered(case: Case, patience: float = 20) -> bool:
    deadline = time.time() + patience
    while True:
        if _in_step() and _data_restored(case) and _ranking_usual():
            return True
        if time.time() > deadline:
            return False
        time.sleep(1)


def _in_step() -> bool:
    """Every recent change is in search and the totals agree. One parked product is allowed to differ."""
    status, compared = observe.pipeline_status(), observe.compare_source_and_index(500)
    recent = compared["recently_changed"]
    return (
        status["2_outbox"]["rows_waiting"] == 0
        and status["4_queue"]["events_waiting"] == 0
        and recent["checked"] - recent["in_step"] <= 1
        and compared["products_in_catalogue"] == compared["products_in_search"]
    )


def _data_restored(case: Case) -> bool:
    """For a bad supplier feed: the damage is gone from the catalogue."""
    if BY_NAME[case.cause].team != "data_quality" and case.cause != "field_type_conflict":
        return True
    if case.cause == "field_type_conflict":
        return all("fields_with_unusual_type" not in feed for feed in observe.supplier_changes(5)["busiest"])
    # After the undo the feed's products have their old values again, so "before" and "now" swap
    # places in the change report. Compare with the untouched copy of the catalogue instead.
    wrong = database.row(
        """SELECT count(*) AS n FROM products p LEFT JOIN products_golden g USING (sku)
           WHERE NOT p.deleted AND p.updated_at > now() - interval '1 day' AND (
               (g.sku IS NOT NULL AND ((p.doc->>'category') IS DISTINCT FROM (g.doc->>'category')
                 OR (p.doc->>'title') IS DISTINCT FROM (g.doc->>'title') OR (p.doc->>'brand') IS DISTINCT FROM (g.doc->>'brand')
                 OR (p.doc->>'description') IS DISTINCT FROM (g.doc->>'description') OR (p.doc->>'color') IS DISTINCT FROM (g.doc->>'color')
                 OR (p.doc->>'price')::numeric NOT BETWEEN (g.doc->>'price')::numeric / 3 AND (g.doc->>'price')::numeric * 3))
               OR (g.sku IS NULL AND EXISTS (SELECT 1 FROM products_golden o WHERE o.doc->>'title' = p.doc->>'title')))""",
        role="admin",
    )["n"]
    return wrong == 0


def _ranking_usual() -> bool:
    """Every part of the ranking is back in place, and the quality score agrees.

    The score alone is not enough. The harmless setting changes in every case move it by up to 0.02, and
    some failures cost no more than that.
    """
    report = observe.search_settings_report()
    for value in report.values():
        now, usual = value["now"], value["usual"]
        if isinstance(usual, (int, float)):
            if not usual / 2 <= now <= usual * 2:
                return False
        elif now != usual:
            return False
    vectors = observe.vector_versions()
    if set(vectors["products_by_vector_version"]) - {vectors["queries_use"], "no vector"}:
        return False
    if "sofa" not in observe.analyze_query("couch")["tokens"]:
        return False
    usual = database.row("SELECT scores FROM relevance_baseline WHERE name = 'hybrid'")["scores"]["overall"]
    return evaluate("hybrid")["overall"] >= usual - 0.03
