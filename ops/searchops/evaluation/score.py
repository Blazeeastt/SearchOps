"""Sums up a root-cause run as a Markdown report. Everything is computed from the JSON-lines file.

python -m searchops.evaluation.score results/root-cause-test.jsonl > results/root-cause-test.md
"""

from __future__ import annotations

import json
import math
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

from searchops.causes import BY_NAME, CAUSES

LABELS = {"rules": "Rules (baseline)", "agents": "Agents", "solo": "One agent, all tools"}


def interval(right: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """The 95% Wilson interval for a share."""
    if not total:
        return 0.0, 0.0
    share, spread = right / total, z * z / total
    middle = (share + spread / 2) / (1 + spread)
    half = z / (1 + spread) * math.sqrt(share * (1 - share) / total + spread / (4 * total))
    return middle - half, middle + half


def share(rows: list[dict], key=lambda row: row["correct"]) -> str:
    right = sum(bool(key(row)) for row in rows)
    return f"{right} of {len(rows)} ({100 * right / len(rows):.1f}%)" if rows else "-"


def report(rows: list[dict]) -> str:
    by_who: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        by_who[row["who"]].append(row)
    who = [name for name in LABELS if name in by_who]
    failures = {name: [r for r in by_who[name] if r["cause"] != "no_fault"] for name in who}
    healthy = {name: [r for r in by_who[name] if r["cause"] == "no_fault"] for name in who}

    def line(label: str, cells) -> str:
        return f"| {label} | " + " | ".join(cells) + " |"

    def table(title: str) -> list[str]:
        return [line(title, (LABELS[n] for n in who)), "|---" * (len(who) + 1) + "|"]

    out = table("")
    out.append(line("Correct root cause", (share(failures[n]) for n in who)))
    bounds = [interval(sum(r["correct"] for r in failures[n]), len(failures[n])) for n in who]
    out.append(line("95% interval", (f"{100 * low:.1f}% to {100 * high:.1f}%" for low, high in bounds)))
    for mechanism, label in (("A", "Known mechanisms (A)"), ("B", "Held-out mechanisms (B)")):
        if any(r["mechanism"] == mechanism for n in who for r in failures[n]):
            out.append(line(label, (share([r for r in failures[n] if r["mechanism"] == mechanism]) for n in who)))
    for team in ("indexing", "data_quality", "relevance"):
        out.append(
            line(f"Team: {team}", (share([r for r in failures[n] if BY_NAME[r["cause"]].team == team]) for n in who))
        )
    out.append(line("Healthy platform left alone", (share(healthy[n]) for n in who)))
    out.append(
        line("Median seconds per case", (f"{statistics.median(r['seconds'] for r in by_who[n]):.1f}" for n in who))
    )
    models = [n for n in who if any("usage" in r for r in by_who[n])]
    if models:
        used = {n: [r["usage"] for r in by_who[n] if "usage" in r] for n in models}
        for key in ("model_calls", "input_tokens", "output_tokens"):
            out.append(
                line(
                    f"Median {key.replace('_', ' ')}",
                    (f"{statistics.median(u[key] for u in used[n]):,.0f}" if n in used else "0" for n in who),
                )
            )

    fixes = [r for r in failures.get("agents", []) if "fix" in r]
    if fixes:
        proposed = [r for r in fixes if r["fix"].get("proposed")]
        out += [
            "",
            "| Fixes proposed by the agents, approved as they stood | |",
            "|---|---|",
            f"| A fix was proposed | {share(fixes, lambda r: r['fix'].get('proposed'))} |",
            f"| Platform healthy again | {share(fixes, lambda r: r['fix']['recovered'])} |",
            f"| Platform healthy again, when a fix was proposed | {share(proposed, lambda r: r['fix']['recovered'])} |",
        ]

    out += ["", *table("Root cause")]
    for cause in CAUSES:
        out.append(line(f"`{cause.name}`", (share([r for r in failures[n] if r["cause"] == cause.name]) for n in who)))

    for name in who:
        wrong = Counter(
            (r["cause"], r["mechanism"], r["diagnosis"]["root_cause"]) for r in by_who[name] if not r["correct"]
        )
        if wrong:
            out += ["", f"{LABELS[name]}, wrong answers:", ""]
            out += [
                f"- {n} x `{cause}` ({mechanism}) called `{said}`"
                for (cause, mechanism, said), n in wrong.most_common()
            ]
    return "\n".join(out)


def main() -> None:
    rows = [json.loads(line) for path in sys.argv[1:] for line in Path(path).read_text().splitlines()]
    print(report(rows))


if __name__ == "__main__":
    main()
