"""Who may call which tool. The servers enforce this, not the agents.

An agent's token names the agent and is signed with a secret that only the servers hold. In a cloud
deployment the same check would sit behind an identity provider.
"""

from __future__ import annotations

import hashlib
import hmac
import os

ALLOWED: dict[str, dict[str, set[str]]] = {
    "supervisor": {"pipeline": {"health_overview"}},
    "indexing": {
        "pipeline": {"pipeline_status", "index_status", "compare_source_and_index", "dead_letters", "config_changes"}
    },
    "data_quality": {"catalogue": {"supplier_changes", "sample_changes"}},
    "relevance": {
        "relevance": {"relevance_scores", "search_settings", "analyze_query", "vector_versions", "compare_rankings"},
        "pipeline": {"config_changes"},
    },
    "remediation": {
        "remediation": {"list_fixes", "runbook", "preview_fix", "propose_fix"},
        "pipeline": {"pipeline_status", "config_changes"},
        "catalogue": {"supplier_changes"},
    },
    # One agent with every read-only tool, used only as a comparison in the evaluation.
    "solo": {
        "pipeline": {
            "health_overview",
            "pipeline_status",
            "index_status",
            "compare_source_and_index",
            "dead_letters",
            "config_changes",
        },
        "catalogue": {"supplier_changes", "sample_changes"},
        "relevance": {"relevance_scores", "search_settings", "analyze_query", "vector_versions", "compare_rankings"},
    },
}


def _secret() -> bytes:
    return os.environ.get("MCP_SECRET", "dev-secret").encode()


def token_for(agent: str) -> str:
    return f"{agent}.{hmac.new(_secret(), agent.encode(), hashlib.sha256).hexdigest()}"


def agent_of(token: str) -> str | None:
    agent, _, signature = token.partition(".")
    if agent in ALLOWED and hmac.compare_digest(token.encode(), token_for(agent).encode()):
        return agent
    return None


def may_call(agent: str, server: str, tool: str) -> bool:
    return tool in ALLOWED.get(agent, {}).get(server, set())
