"""The few OpenSearch calls the Python side needs."""

from __future__ import annotations

import json
from typing import Any

import httpx

from searchops.settings import settings


class OpenSearchError(RuntimeError):
    pass


class OpenSearch:
    def __init__(self, url: str | None = None):
        self._http = httpx.Client(
            base_url=url or settings().opensearch_url, auth=settings().opensearch_auth, timeout=120
        )

    def call(self, method: str, path: str, body: Any = None, *, missing_ok: bool = False) -> dict:
        response = self._http.request(method, path, json=body)
        if response.status_code == 404 and missing_ok:
            return {}
        if response.is_error:
            raise OpenSearchError(f"{method} {path} returned {response.status_code}: {response.text[:400]}")
        return response.json() if response.content else {}

    def alias_target(self, alias: str) -> str | None:
        found = list(self.call("GET", f"/_alias/{alias}", missing_ok=True))
        return found[0] if found and "error" not in found else None

    def count(self, index: str) -> int:
        return self.call("GET", f"/{index}/_count")["count"]

    def create_index(self, name: str, overrides: dict | None = None) -> None:
        definition = json.loads(settings().index_definition.read_text())
        definition["settings"]["index"].update(overrides or {})
        self.call("PUT", f"/{name}", definition)

    def point_alias(self, alias: str, index: str, *, write: bool = False) -> None:
        """Moves an alias in one step, so that no search ever sees it missing."""
        actions = [{"remove": {"index": "*", "alias": alias, "must_exist": False}}]
        add: dict[str, Any] = {"index": index, "alias": alias}
        if write:
            add["is_write_index"] = True
        self.call("POST", "/_aliases", {"actions": [*actions, {"add": add}]})
