"""The control plane's HTTP API, used by the console. People decide here; agents have no token for it.

uvicorn searchops.control.api:app --port 8084
"""

from __future__ import annotations

import os
from typing import Annotated

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from searchops import audit, database, observe
from searchops.agents import team
from searchops.causes import BY_NAME
from searchops.control import workflow

app = FastAPI(title="SearchOps control plane")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[os.environ.get("CONSOLE_ORIGIN", "http://localhost:5173")],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


def person(authorization: Annotated[str, Header()] = "", x_operator: Annotated[str, Header()] = "") -> str:
    """One shared operator token locally. Put a real identity provider in front of this anywhere else."""
    if authorization != f"Bearer {os.environ.get('OPERATOR_TOKEN', 'dev-operator')}":
        raise HTTPException(401, "an operator token is required")
    if not x_operator.strip():
        raise HTTPException(400, "say who you are in the X-Operator header")
    return x_operator.strip()


Person = Annotated[str, Depends(person)]


class NewIncident(BaseModel):
    symptom: str = Field(min_length=5, max_length=500)


class Rejection(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/overview")
def overview() -> dict:
    return observe.health_overview()


@app.get("/pipeline")
def pipeline() -> dict:
    return {
        "steps": observe.pipeline_status(),
        "index": observe.index_status(),
        "settings_changes": observe.config_changes(),
    }


@app.get("/causes")
def causes() -> dict:
    return {name: cause.meaning for name, cause in BY_NAME.items()}


@app.get("/incidents")
def incidents() -> list[dict]:
    return database.rows(
        """SELECT i.id, i.symptom, i.status, i.root_cause, i.created_at, i.closed_at,
                  count(p.id) FILTER (WHERE p.status = 'pending') AS waiting_for_you
           FROM incidents i LEFT JOIN proposals p ON p.incident_id = i.id GROUP BY i.id ORDER BY i.id DESC LIMIT 100"""
    )


@app.get("/incidents/{incident}")
def incident(incident: int) -> dict:
    found = database.row("SELECT * FROM incidents WHERE id = %s", incident)
    if found is None:
        raise HTTPException(404, "unknown incident")
    return found | {"proposals": database.rows("SELECT * FROM proposals WHERE incident_id = %s ORDER BY id", incident)}


@app.post("/incidents", status_code=202)
def report(body: NewIncident, who: Person, background: BackgroundTasks) -> dict:
    number = workflow.open_incident(body.symptom)
    audit.record(who, "incident_reported", {"incident": number})
    background.add_task(_investigate, number, body.symptom)
    return {"incident": number}


def _investigate(incident: int, symptom: str) -> None:
    try:
        team.handle(incident, symptom)
    except Exception as error:
        with database.connect("admin") as db:
            db.execute("UPDATE incidents SET status = 'failed' WHERE id = %s", (incident,))
        audit.record("system", "investigation_failed", {"incident": incident, "error": str(error)[:500]})
        raise


@app.post("/proposals/{proposal}/approve")
def approve(proposal: int, who: Person) -> dict:
    return _decide(lambda: workflow.approve(proposal, who))


@app.post("/proposals/{proposal}/reject")
def reject(proposal: int, body: Rejection, who: Person) -> dict:
    _decide(lambda: workflow.reject(proposal, who, body.reason))
    return {"status": "rejected"}


@app.post("/proposals/{proposal}/rollback")
def roll_back(proposal: int, who: Person) -> dict:
    return _decide(lambda: workflow.roll_back(proposal, who))


def _decide(action):
    try:
        return action()
    except workflow.DecisionError as error:
        raise HTTPException(409, str(error)) from error


@app.get("/audit")
def trail(limit: int = 200) -> dict:
    return {
        "first_broken_row": audit.first_broken_row(),
        "rows": database.rows(
            "SELECT id, at, actor, event, detail, hash FROM audit_log ORDER BY id DESC LIMIT %s", min(limit, 1000)
        ),
    }
