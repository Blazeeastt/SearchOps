"""Four MCP servers in one process: pipeline, catalogue, relevance and remediation.

    python -m searchops.mcp_servers.app

Each server lists and runs only the tools the calling agent is allowed to use, and writes every call
to the audit trail, refused ones included. No server has a tool that changes the platform. The
nearest thing is `propose_fix`, which adds a row for a person to decide on.
"""

from __future__ import annotations

import contextlib
import json
import os
import time
from typing import Annotated, Any

import uvicorn
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.shared.exceptions import MCPError
from pydantic import Field
from starlette.applications import Starlette
from starlette.routing import Mount

from searchops import audit, database, observe
from searchops.control import fixes
from searchops.control.runbook import RUNBOOK
from searchops.mcp_servers import policy, text

HOST, PORT = os.environ.get("MCP_HOST", "127.0.0.1"), int(os.environ.get("MCP_PORT", "8090"))
BASE = os.environ.get("MCP_URL", f"http://localhost:{PORT}")
REFUSED = -32001


class SignedTokens:
    async def verify_token(self, token: str) -> AccessToken | None:
        agent = policy.agent_of(token)
        return AccessToken(token=token, client_id=agent, scopes=[]) if agent else None


def _server(name: str, tools: list) -> MCPServer:
    async def guard(ctx: Any, call_next: Any) -> Any:
        if ctx.method == "tools/list":
            result = await call_next(ctx)
            agent = get_access_token().client_id
            allowed = [t for t in _tools_of(result) if policy.may_call(agent, name, _name_of(t))]
            return _with_tools(result, allowed)
        if ctx.method != "tools/call":
            return await call_next(ctx)
        agent, tool = get_access_token().client_id, ctx.params.get("name")
        detail = {"server": name, "tool": tool, "arguments": ctx.params.get("arguments") or {}}
        if not policy.may_call(agent, name, tool):
            audit.record(agent, "tool_refused", detail)
            raise MCPError(REFUSED, f"{agent} may not call {tool}")
        started = time.perf_counter()
        try:
            return await call_next(ctx)
        finally:
            audit.record(agent, "tool_called", detail | {"ms": round((time.perf_counter() - started) * 1000)})

    server = MCPServer(
        f"searchops-{name}",
        token_verifier=SignedTokens(),
        auth=AuthSettings(issuer_url=BASE, resource_server_url=f"{BASE}/{name}/mcp", validate_token_resource=False),
        middleware=[guard],
        log_level="WARNING",
    )
    for tool in tools:
        server.add_tool(tool, structured_output=False)
    return server


def _tools_of(result: Any) -> list:
    return result["tools"] if isinstance(result, dict) else result.tools


def _name_of(tool: Any) -> str:
    return tool["name"] if isinstance(tool, dict) else tool.name


def _with_tools(result: Any, tools: list) -> Any:
    if isinstance(result, dict):
        return result | {"tools": tools}
    return result.model_copy(update={"tools": tools})


# --- pipeline -----------------------------------------------------------------------------------


def health_overview() -> str:
    """The dashboard: how many recent changes are visible in search, what is waiting, and search quality now against usual."""
    return text.overview(observe.health_overview())


def pipeline_status() -> str:
    """Counters for every step a change goes through: catalogue, outbox, relay, queue, indexer. Shows where changes stop."""
    return text.pipeline(observe.pipeline_status())


def index_status() -> str:
    """Which index search reads from, which one the indexer writes to, their product counts and any write block."""
    return text.index(observe.index_status())


def compare_source_and_index() -> str:
    """Looks up recently changed products in both the catalogue and search, and counts which side is behind. Also compares totals."""
    return text.comparison(observe.compare_source_and_index())


def dead_letters() -> str:
    """Events the indexer refused for good, grouped by reason, with sample errors."""
    return text.dead_letters(observe.dead_letters(2))


def config_changes(component: Annotated[str, Field(description="relay, indexer, search, or all")] = "all") -> str:
    """Recent changes to runtime settings, with the old and new values and who made them. Small tuning changes are normal."""
    return text.changes(observe.config_changes(None if component == "all" else component))


# --- catalogue ----------------------------------------------------------------------------------


def supplier_changes() -> str:
    """The suppliers with the most recent changes: prices before and now, empty fields, category moves, odd characters, copies."""
    return text.suppliers(observe.supplier_changes(3))


def sample_changes(supplier: Annotated[str, Field(max_length=20, description="for example SUP-001")]) -> str:
    """A few recently changed products from one supplier, with old and new values of the fields that changed."""
    return text.samples(supplier, observe.sample_changes(supplier, 3))


# --- relevance ----------------------------------------------------------------------------------


def relevance_scores() -> str:
    """Search quality (NDCG@10, 0 to 1) now and usual, per kind of query, for combined, word-only and vector-only search."""
    return text.relevance(observe.relevance_scores())


def search_settings() -> str:
    """The live search settings next to the usual ones: field boosts, word and vector weights, embedding version for queries, default filters."""
    return text.settings(observe.search_settings_report())


def analyze_query(query: Annotated[str, Field(max_length=80, description="for example: red couch")]) -> str:
    """The words the index really matches for a query, after synonyms and stemming."""
    return text.analysis(observe.analyze_query(query))


def vector_versions() -> str:
    """The embedding version queries use, and how many products have vectors of each version."""
    return text.vectors(observe.vector_versions())


def compare_rankings(query: Annotated[str, Field(max_length=80, description="for example: red couch")]) -> str:
    """The top three results for one query from words only, vectors only, and both combined."""
    return text.rankings(query, observe.compare_rankings(query))


# --- remediation --------------------------------------------------------------------------------


def list_fixes() -> str:
    """Every fix that exists, with its parameters."""
    return observe.as_text([{"action": f.name, "does": f.does, "params": f.params} for f in fixes.FIXES.values()])


def runbook(root_cause: str) -> str:
    """Which fixes usually help for a root cause."""
    return observe.as_text(RUNBOOK.get(root_cause, f"no entry; known causes: {sorted(RUNBOOK)}"))


Params = Annotated[dict[str, str], Field(description="the fix's parameters, or {} when it has none")]


def preview_fix(action: str, params: Params) -> str:
    """Shows what a fix would change, without changing anything."""
    try:
        step = fixes.validate([{"action": action, "params": params}])[0]
        return observe.as_text(fixes.FIXES[step["action"]].preview(step["params"]))
    except fixes.FixError as error:
        return f"cannot run: {error}"


def propose_fix(
    incident_id: int,
    steps: Annotated[
        list[dict[str, Any]],
        Field(description='in order, for example [{"action": "restart_service", "params": {"service": "indexer"}}]'),
    ],
    rationale: Annotated[str, Field(max_length=400, description="one or two sentences for the person who decides")],
) -> str:
    """Hands a fix to a person for approval. Nothing changes until they approve it."""
    try:
        checked = fixes.validate(steps)
        previews = [{"action": s["action"], "preview": fixes.FIXES[s["action"]].preview(s["params"])} for s in checked]
    except fixes.FixError as error:
        return f"not proposed: {error}"
    with database.connect("proposer") as db:
        db.execute(
            "INSERT INTO proposals (incident_id, steps, rationale, proposed_by, preview) VALUES (%s, %s, %s, %s, %s)",
            (
                incident_id,
                json.dumps(checked),
                rationale[:1000],
                get_access_token().client_id,
                json.dumps(previews, default=str),
            ),
        )
    return "proposed. A person will decide."


SERVERS = {
    "pipeline": _server(
        "pipeline",
        [health_overview, pipeline_status, index_status, compare_source_and_index, dead_letters, config_changes],
    ),
    "catalogue": _server("catalogue", [supplier_changes, sample_changes]),
    "relevance": _server(
        "relevance", [relevance_scores, search_settings, analyze_query, vector_versions, compare_rankings]
    ),
    "remediation": _server("remediation", [list_fixes, runbook, preview_fix, propose_fix]),
}


def create_app() -> Starlette:
    apps = {
        name: server.streamable_http_app(json_response=True, stateless_http=True, host=HOST)
        for name, server in SERVERS.items()
    }

    @contextlib.asynccontextmanager
    async def lifespan(_: Starlette):
        async with contextlib.AsyncExitStack() as stack:
            for server in SERVERS.values():
                await stack.enter_async_context(server.session_manager.run())
            yield

    return Starlette(routes=[Mount(f"/{name}", app=app) for name, app in apps.items()], lifespan=lifespan)


def main() -> None:
    uvicorn.run(create_app(), host=HOST, port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
