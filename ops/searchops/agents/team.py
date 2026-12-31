"""The agents: a supervisor, three specialists that investigate, and one that prepares fixes.

Every agent opens its own MCP connections with its own token, so the servers decide what it can do.
The specialists are tools of the supervisor. None of them can apply a fix.
"""

from __future__ import annotations

import os
import time
from contextlib import ExitStack
from typing import Any, Literal

from pydantic import BaseModel, Field, create_model, field_validator
from strands import Agent, tool
from strands.hooks import AfterToolCallEvent, BeforeToolCallEvent, HookProvider, HookRegistry
from strands.tools.mcp import MCPClient

from searchops.agents import prompts
from searchops.agents.model import create_model as create_language_model
from searchops.causes import BY_NAME, CAUSES, TEAMS
from searchops.control import workflow
from searchops.mcp_servers import policy

MCP_URL = os.environ.get("MCP_URL", "http://localhost:8090")
TOOL_BUDGET = 4

NONE = "none_of_mine"
QUESTION = {
    "type": "object",
    "required": ["question"],
    "properties": {"question": {"type": "string", "maxLength": 100, "description": "one short question"}},
}


def _finding_model(team: str) -> type[BaseModel]:
    names = tuple(c.name for c in CAUSES if c.team == team)
    return create_model(
        "Finding",
        __doc__="Your report to the supervisor.",
        evidence=(
            str,
            Field(
                max_length=240, description="at most 20 words: the marked line that decides it, or 'nothing unusual'"
            ),
        ),
        root_cause=(Literal[(*names, NONE)], Field(description="one cause from your list, or none_of_mine")),
        where=(str, Field(max_length=40, description="the supplier, setting or step concerned, or an empty string")),
    )


class Diagnosis(BaseModel):
    """The final diagnosis of the incident."""

    evidence: str = Field(max_length=240, description="at most 15 words: the unusual value that decides it")
    root_cause: Literal[tuple(BY_NAME)] = Field(description="exactly one root cause")  # type: ignore[valid-type]
    where: str = Field(max_length=40, description="the supplier, setting or step concerned, or an empty string")


def _diagnosis_from(findings: list[str]) -> type[Diagnosis]:
    """A diagnosis that has to be a cause some specialist found. Anything else goes back to the supervisor."""

    class Checked(Diagnosis):
        __doc__ = Diagnosis.__doc__

        @field_validator("root_cause")
        @classmethod
        def found_by_a_specialist(cls, cause: str) -> str:
            if cause != "no_fault" and cause not in findings:
                named = ", ".join(sorted(set(findings) - {NONE})) or "nothing, so the root cause is no_fault"
                raise ValueError(f"no specialist found {cause}. They found: {named}")
            return cause

    Checked.__name__ = "Diagnosis"
    return Checked


class ToolBudget(HookProvider):
    """Stops an agent that keeps calling tools. Repeating the same call is refused as well."""

    def __init__(self, limit: int, exempt: tuple[str, ...] = ()):
        self.limit, self.exempt = limit, exempt
        self.used = 0
        self.seen: set[str] = set()

    def register_hooks(self, registry: HookRegistry, **_: Any) -> None:
        registry.add_callback(BeforeToolCallEvent, self._check)

    def _check(self, event: BeforeToolCallEvent) -> None:
        name = event.tool_use["name"]
        if name in self.exempt:
            return
        call = f"{name}{event.tool_use.get('input')}"
        if call in self.seen:
            event.cancel_tool = "You have this answer already. Use it, or call a different tool."
        elif self.used >= self.limit:
            event.cancel_tool = "No more tool calls. Report now with what you have."
        else:
            self.used += 1
            self.seen.add(call)


class StopAfterProposal(HookProvider):
    """The remediation agent's work ends with its first accepted proposal, or after `limit` calls without one."""

    def __init__(self, limit: int):
        self.limit, self.calls = limit, 0

    def register_hooks(self, registry: HookRegistry, **_: Any) -> None:
        registry.add_callback(AfterToolCallEvent, self._check)

    def _check(self, event: AfterToolCallEvent) -> None:
        self.calls += 1
        text = " ".join(c.get("text", "") for c in event.result.get("content", []))
        proposed = event.tool_use["name"] == "propose_fix" and text.startswith("proposed")
        if proposed or self.calls >= self.limit:
            event.invocation_state.setdefault("request_state", {})["stop_event_loop"] = True


class Team:
    """Holds the MCP connections open, so that many incidents can be investigated in a row."""

    def __init__(self) -> None:
        self._stack = ExitStack()
        self._tools: dict[str, list] = {}

    def __enter__(self) -> Team:
        self._stack.__enter__()
        for agent, servers in policy.ALLOWED.items():
            self._tools[agent] = []
            for server in servers:
                client = MCPClient(
                    url=f"{MCP_URL}/{server}/mcp", headers={"Authorization": f"Bearer {policy.token_for(agent)}"}
                )
                self._stack.enter_context(client)
                self._tools[agent] += client.list_tools_sync()
        return self

    def __exit__(self, *error: object) -> None:
        self._stack.__exit__(*error)

    def _agent(self, name: str, prompt: str, tools: list, *hooks: HookProvider, **budget: Any) -> Agent:
        return Agent(
            name=name,
            model=create_language_model(**budget),
            system_prompt=prompt,
            tools=tools,
            hooks=list(hooks),
            callback_handler=None,
            load_tools_from_directory=False,
        )

    def _call(self, agent: str, name: str) -> str:
        """Runs one tool on an agent's behalf, with that agent's permissions."""
        wanted = next(t for t in self._tools[agent] if t.tool_name == name)
        result = wanted.mcp_client.call_tool_sync(tool_use_id=name, name=name, arguments={})
        return result["content"][0]["text"]

    # --- Diagnosis ----------------------------------------------------------------------------------

    def investigate(self, symptom: str) -> dict:
        """Returns the diagnosis, the trace of every step, and what it cost."""
        started = time.time()
        trace: list[dict] = []
        findings: list[str] = []
        usage = {"input_tokens": 0, "output_tokens": 0, "model_calls": 0}

        def ask(team: str, question: str) -> str:
            agent = self._agent(
                team,
                prompts.specialist(team),
                self._tools[team],
                ToolBudget(TOOL_BUDGET, ("Finding",)),
                report="Finding",
                at_least=2,
                at_most=TOOL_BUDGET,
                closing=prompts.CLOSING[team],
            )
            finding = agent(
                f"Incident: {symptom}\nQuestion from the supervisor: {question}",
                structured_output_model=_finding_model(team),
            ).structured_output
            _add_usage(usage, agent)
            trace.append({"agent": team, "steps": _steps(agent), "finding": finding.model_dump()})
            findings.append(finding.root_cause)
            return finding.model_dump_json()

        asks = [
            tool(
                name=f"ask_{team}",
                description=f"Ask the {prompts.ROLES[team]} specialist to investigate.",
                inputSchema=QUESTION,
            )(lambda question, team=team: ask(team, question))
            for team in TEAMS
        ]
        overview = self._call("supervisor", "health_overview")
        supervisor = self._agent(
            "supervisor",
            prompts.supervisor(),
            asks,
            ToolBudget(len(TEAMS), ("Diagnosis",)),
            report="Diagnosis",
            at_least=1,
            at_most=len(TEAMS),
            closing=prompts.CLOSING["supervisor"],
            choices=lambda: {"root_cause": [*dict.fromkeys(f for f in findings if f != NONE), "no_fault"]},
        )
        diagnosis = supervisor(
            f"Incident: {symptom}\nDashboard: {overview}", structured_output_model=_diagnosis_from(findings)
        ).structured_output
        _add_usage(usage, supervisor)
        trace.insert(0, {"agent": "supervisor", "dashboard": overview, "steps": _steps(supervisor)})
        return {
            "diagnosis": diagnosis.model_dump(),
            "trace": trace,
            "usage": usage,
            "seconds": round(time.time() - started, 1),
        }

    def investigate_alone(self, symptom: str) -> dict:
        """The comparison: one agent with every read-only tool and all three guides, and no specialists."""
        started = time.time()
        usage = {"input_tokens": 0, "output_tokens": 0, "model_calls": 0}
        agent = self._agent(
            "solo",
            prompts.solo(),
            self._tools["solo"],
            ToolBudget(3 * TOOL_BUDGET, ("Diagnosis",)),
            report="Diagnosis",
            at_least=3,
            at_most=3 * TOOL_BUDGET,
        )
        diagnosis = agent(f"Incident: {symptom}", structured_output_model=Diagnosis).structured_output
        _add_usage(usage, agent)
        return {
            "diagnosis": diagnosis.model_dump(),
            "trace": [{"agent": "solo", "steps": _steps(agent)}],
            "usage": usage,
            "seconds": round(time.time() - started, 1),
        }

    # --- Remediation --------------------------------------------------------------------------------

    def prepare_fix(self, incident: int, diagnosis: dict) -> dict:
        """Lets the remediation agent put a proposal in front of a person."""
        started = time.time()
        usage = {"input_tokens": 0, "output_tokens": 0, "model_calls": 0}
        agent = self._agent(
            "remediation",
            prompts.REMEDIATION,
            self._tools["remediation"],
            ToolBudget(8),
            StopAfterProposal(10),
            report="propose_fix",
            at_least=2,
            at_most=7,
            repeatable=("preview_fix",),
        )
        agent(
            f"Incident id: {incident}\nRoot cause: {diagnosis['root_cause']}\nWhere: {diagnosis['where']}\nEvidence: {diagnosis['evidence']}"
        )
        _add_usage(usage, agent)
        return {"steps": _steps(agent), "usage": usage, "seconds": round(time.time() - started, 1)}


def handle(incident: int, symptom: str) -> dict:
    """Investigates an open incident and prepares a fix for a person to decide on."""
    with Team() as team:
        result = team.investigate(symptom)
        workflow.save_diagnosis(incident, result["diagnosis"], result["trace"])
        if result["diagnosis"]["root_cause"] != "no_fault":
            team.prepare_fix(incident, result["diagnosis"])
    return result["diagnosis"]


def _steps(agent: Agent) -> list[dict]:
    """The agent's tool calls and remarks, short enough to store and show."""
    steps: list[dict] = []
    calls: dict[str, dict] = {}
    for message in agent.messages:
        for block in message["content"]:
            if "toolUse" in block:
                step = {"tool": block["toolUse"]["name"], "input": block["toolUse"]["input"]}
                calls[block["toolUse"]["toolUseId"]] = step
                steps.append(step)
            elif "toolResult" in block:
                text = " ".join(c.get("text", "") for c in block["toolResult"]["content"])
                calls.get(block["toolResult"]["toolUseId"], {})["output"] = text[:1500]
            elif "text" in block and message["role"] == "assistant" and block["text"].strip():
                steps.append({"says": block["text"].strip()[:600]})
    return steps


def _add_usage(total: dict, agent: Agent) -> None:
    metrics = agent.event_loop_metrics
    total["input_tokens"] += metrics.accumulated_usage["inputTokens"]
    total["output_tokens"] += metrics.accumulated_usage["outputTokens"]
    total["model_calls"] += metrics.cycle_count
