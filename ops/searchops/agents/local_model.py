"""Lets small local models call tools reliably.

Models of a few billion parameters often write prose around a tool call, forget the closing tag, or carry
on writing after it. So this adapter does not use the chat template's own tool syntax. It lists the tools in
plain text and has the server constrain every answer to a JSON schema that fits exactly one tool call.
The schema also leaves out tools that were used already and, once the budget is spent, everything except the report.
It works with any OpenAI-compatible server that supports `response_format: json_schema`.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncGenerator, Callable
from typing import Any

from strands.models.openai import OpenAIModel


class OneCallModel(OpenAIModel):
    def __init__(
        self,
        report: str | None = None,
        at_least: int = 0,
        at_most: int = 8,
        closing: str = "",
        repeatable: tuple[str, ...] = (),
        choices: Callable[[], dict[str, list[str]]] = dict,
        **options: Any,
    ):
        """report: the tool that ends the work. It is offered after `at_least` other calls and is the only one after
        `at_most`. closing: a reminder at the end of the conversation once the report is on offer.
        repeatable: tools that make sense more than once, with other arguments.
        choices: the values that the report's fields may take right now, for fields where that is known."""
        super().__init__(**options)
        self.repeatable, self.choices = repeatable, choices
        self.report, self.at_least, self.at_most, self.closing = report, at_least, at_most, closing

    def format_request(self, messages, tool_specs=None, system_prompt=None, tool_choice=None, **_: Any) -> dict:
        specs = self._open_tools(messages, tool_specs or [], tool_choice)
        plain = plain_messages(messages)
        if self.closing and any(s["name"] == self.report for s in specs):
            plain[-1]["content"] += f"\n\n{self.closing}"
        request = {
            "model": self.config["model_id"],
            "messages": [{"role": "system", "content": f"{system_prompt or ''}\n\n{_describe(tool_specs or [])}"}]
            + plain,
            "stream": True,
            "stream_options": {"include_usage": True},
            **self.config.get("params", {}),
        }
        if specs:
            request["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "tool_call", "schema": {"anyOf": [self._call_schema(s) for s in specs]}},
            }
        return request

    def _open_tools(self, messages: list[dict], specs: list[dict], tool_choice: dict | None) -> list[dict]:
        forced = ((tool_choice or {}).get("tool") or {}).get("name")
        if forced:
            return [s for s in specs if s["name"] == forced]
        used = [b["toolUse"]["name"] for m in messages for b in m["content"] if "toolUse" in b]
        closed = {self.report, *(name for name in used if name not in self.repeatable)}
        others = [s for s in specs if s["name"] not in closed] if len(used) < self.at_most else []
        report = [s for s in specs if s["name"] == self.report] if len(used) >= self.at_least or not others else []
        return others + report or specs

    def _call_schema(self, spec: dict) -> dict:
        given = spec["inputSchema"]["json"]
        fields = dict(given.get("properties", {}))
        if spec["name"] == self.report:
            fields |= {name: fields[name] | {"enum": values} for name, values in self.choices().items()}
        arguments = {"type": "object", "properties": fields, "additionalProperties": False}
        arguments["required"] = list(given.get("required", []))
        if "$defs" in given:
            arguments["$defs"] = given["$defs"]
        return {
            "type": "object",
            "properties": {"tool": {"const": spec["name"]}, "input": arguments},
            "required": ["tool", "input"],
            "additionalProperties": False,
        }

    async def stream(self, messages, tool_specs=None, system_prompt=None, **options: Any) -> AsyncGenerator[Any, None]:
        if not tool_specs:
            async for event in super().stream(messages, tool_specs, system_prompt, **options):
                yield event
            return
        answer = ""
        async for event in super().stream(messages, tool_specs, system_prompt, **options):
            if "messageStart" in event or "metadata" in event:
                yield event
            elif delta := event.get("contentBlockDelta"):
                answer += delta["delta"].get("text", "")
            elif stop := event.get("messageStop"):
                try:
                    call = json.loads(answer)
                except ValueError:  # cut off at the token limit
                    yield {
                        "messageStop": {
                            "stopReason": "max_tokens",
                            **{k: v for k, v in stop.items() if k != "stopReason"},
                        }
                    }
                    continue
                yield {
                    "contentBlockStart": {
                        "start": {"toolUse": {"name": call["tool"], "toolUseId": f"call_{uuid.uuid4().hex[:12]}"}}
                    }
                }
                yield {"contentBlockDelta": {"delta": {"toolUse": {"input": json.dumps(call["input"])}}}}
                yield {"contentBlockStop": {}}
                yield {"messageStop": {"stopReason": "tool_use"}}


def plain_messages(messages: list[dict]) -> list[dict]:
    """Writes earlier tool calls and their results as ordinary text, in the same JSON the model must answer with."""
    plain: list[dict] = []
    names: dict[str, str] = {}
    for message in messages:
        parts = []
        for block in message["content"]:
            if "text" in block:
                parts.append(block["text"])
            elif "toolUse" in block:
                use = block["toolUse"]
                names[use["toolUseId"]] = use["name"]
                parts.append(json.dumps({"tool": use["name"], "input": use["input"]}, ensure_ascii=False))
            elif "toolResult" in block:
                result = block["toolResult"]
                text = "\n".join(c.get("text") or json.dumps(c.get("json")) for c in result["content"])
                parts.append(f"Result of {names.get(result['toolUseId'], 'the tool')}:\n{text}")
        if not parts:
            continue
        if plain and plain[-1]["role"] == message["role"]:
            plain[-1]["content"] += "\n\n" + "\n\n".join(parts)
        else:
            plain.append({"role": message["role"], "content": "\n\n".join(parts)})
    return plain


def _describe(specs: list[dict]) -> str:
    lines = ['Answer with one tool call as JSON: {"tool": name, "input": {...}}. The tools:']
    for spec in specs:
        fields = spec["inputSchema"]["json"].get("properties", {})
        lines.append(f"- {spec['name']}: {spec['description'].strip()}")
        lines += [f"    {name}: {field['description']}" for name, field in fields.items() if "description" in field]
    return "\n".join(lines)
