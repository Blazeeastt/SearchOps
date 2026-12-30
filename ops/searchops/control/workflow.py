"""The path of a fix: proposed by an agent, decided by a person, applied, checked, and undone if it hurt.

Only this module applies fixes, and only for a proposal that a person approved. The agents' tools
cannot reach it: they write proposals through a database role that may do nothing else.
"""

from __future__ import annotations

import json
import time
from typing import Any

from searchops import audit, database, observe
from searchops.control.fixes import FIXES, validate
from searchops.evaluation.relevance import evaluate

MAX_QUALITY_LOSS = 0.01


class DecisionError(ValueError):
    pass


def open_incident(symptom: str) -> int:
    with database.connect("admin") as db:
        incident = db.execute("INSERT INTO incidents (symptom) VALUES (%s) RETURNING id", (symptom,)).fetchone()["id"]
    audit.record("system", "incident_opened", {"incident": incident, "symptom": symptom})
    return incident


def save_diagnosis(incident: int, diagnosis: dict, trace: list[dict]) -> None:
    with database.connect("admin") as db:
        db.execute(
            "UPDATE incidents SET status = 'diagnosed', root_cause = %s, diagnosis = %s, trace = %s WHERE id = %s",
            (diagnosis["root_cause"], json.dumps(diagnosis), json.dumps(trace, default=str), incident),
        )
    audit.record("supervisor", "diagnosis", {"incident": incident, "root_cause": diagnosis["root_cause"]})


def reject(proposal: int, person: str, reason: str) -> None:
    _take(proposal, person, "rejected")
    audit.record(person, "proposal_rejected", {"proposal": proposal, "reason": reason})


def approve(proposal: int, person: str) -> dict:
    """Applies the proposal and returns what happened. The person's name goes in the audit trail."""
    steps = _take(proposal, person, "applying")
    audit.record(person, "proposal_approved", {"proposal": proposal, "steps": steps})
    before = _quality() if any(FIXES[s["action"]].changes_ranking for s in steps) else None

    done: list[dict] = []
    try:
        for step in validate(steps):
            record = FIXES[step["action"]].apply(step["params"])
            done.append({"action": step["action"], "record": record})
            _save(proposal, undo=done)
            audit.record("control-plane", "step_applied", {"proposal": proposal, **step})
            time.sleep(1.2)  # services poll their settings twice a second
    except Exception as error:
        _undo(proposal, done, "control-plane")
        return _finish(proposal, "failed", {"error": str(error), "steps_undone": len(done)})

    result: dict[str, Any] = {"steps_applied": len(done), "caught_up": wait_until_quiet()}
    if before is not None:
        after = _quality()
        result["search_quality"] = {"before": before, "after": after}
        if after < before - MAX_QUALITY_LOSS:
            _undo(proposal, done, "control-plane")
            return _finish(proposal, "rolled_back", result | {"reason": "search quality fell after the fix"})
    return _finish(proposal, "applied", result)


def roll_back(proposal: int, person: str) -> dict:
    found = database.row("SELECT status, undo FROM proposals WHERE id = %s", proposal)
    if found is None or found["status"] != "applied":
        raise DecisionError("only an applied proposal can be rolled back")
    _undo(proposal, found["undo"] or [], person)
    wait_until_quiet()
    return _finish(proposal, "rolled_back", {"reason": f"rolled back by {person}"})


def wait_until_quiet(limit: float = 60) -> bool:
    """True once the outbox and the queue are empty and their writes are searchable."""
    deadline = time.time() + limit
    while time.time() < deadline:
        waiting = database.row("SELECT count(*) AS n FROM outbox")["n"]
        if waiting == 0 and observe._consumer_lag()["events_waiting"] == 0:
            time.sleep(1.1)  # one refresh interval
            return True
        time.sleep(0.5)
    return False


def _quality() -> float:
    return evaluate("hybrid")["overall"]


def _take(proposal: int, person: str, status: str) -> list[dict]:
    """Claims a pending proposal. Two people pressing at once cannot both succeed."""
    if not person.strip():
        raise DecisionError("a decision needs the name of the person who makes it")
    with database.connect("admin") as db:
        taken = db.execute(
            """UPDATE proposals SET status = %s, decided_by = %s, decided_at = now()
                              WHERE id = %s AND status = 'pending' RETURNING steps""",
            (status, person, proposal),
        ).fetchone()
    if taken is None:
        raise DecisionError("this proposal does not exist or has been decided already")
    return taken["steps"]


def _undo(proposal: int, done: list[dict], actor: str) -> None:
    for step in reversed(done):
        FIXES[step["action"]].undo(step["record"])
        audit.record(actor, "step_undone", {"proposal": proposal, "action": step["action"]})


def _save(proposal: int, **columns: Any) -> None:
    with database.connect("admin") as db:
        for name, value in columns.items():
            db.execute(f"UPDATE proposals SET {name} = %s WHERE id = %s", (json.dumps(value, default=str), proposal))


def _finish(proposal: int, status: str, result: dict) -> dict:
    with database.connect("admin") as db:
        db.execute(
            "UPDATE proposals SET status = %s, result = %s WHERE id = %s", (status, json.dumps(result), proposal)
        )
        if status == "applied":
            db.execute(
                """UPDATE incidents SET status = 'fixed', closed_at = now()
                          WHERE id = (SELECT incident_id FROM proposals WHERE id = %s)""",
                (proposal,),
            )
    audit.record("control-plane", f"proposal_{status}", {"proposal": proposal, **result})
    return {"status": status, **result}
