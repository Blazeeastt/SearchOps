"""The audit trail. Rows are hash-chained by the database and cannot be updated or deleted."""

from __future__ import annotations

import json
from typing import Any

from searchops import database


def record(actor: str, event: str, detail: dict[str, Any], *, role: str = "reader") -> None:
    with database.connect(role) as db:
        db.execute("SELECT append_audit(%s, %s, %s)", (actor, event, json.dumps(detail, default=str)))


def first_broken_row() -> int | None:
    return database.row("SELECT first_broken_audit_row() AS id")["id"]
