"""Runs the root-cause evaluation: break the platform, let someone diagnose it, reset, repeat.

    python -m searchops.evaluation.run --set dev  --who rules agents
    python -m searchops.evaluation.run --set test --who rules agents --fix

The development set uses mechanism A only, with its own seeds. The test set has 200 failures, half
of them with the held-out mechanism B, and 20 healthy controls. Nobody who diagnoses sees the label:
the injector keeps it, and the tools only measure the platform.

Results go to a JSON-lines file, one line per case and diagnoser. Running again continues where the
last run stopped.
"""

from __future__ import annotations

import argparse
import json
import random
import time
from pathlib import Path

from searchops.causes import BY_NAME, CAUSES
from searchops.evaluation.environment import Environment  # sets the evaluation defaults first
from searchops.evaluation.failures import SYMPTOMS, VAGUE, Case, inject

VAGUE_SHARE = 0.25


def _case(prefix: str, number: int, cause: str, mechanism: str, seed: int) -> Case:
    rng = random.Random(f"symptom:{seed}")
    team = BY_NAME[cause].team
    if team == "none":
        team = rng.choice(list(SYMPTOMS))
    symptom = VAGUE if rng.random() < VAGUE_SHARE else rng.choice(SYMPTOMS[team])
    return Case(f"{prefix}-{number:03d}", cause, mechanism, seed, symptom)


def dev_cases() -> list[Case]:
    names = [c.name for c in CAUSES] * 2 + ["no_fault"] * 4
    return [_case("dev", n, name, "-" if name == "no_fault" else "A", 1_000 + n) for n, name in enumerate(names)]


def test_cases() -> list[Case]:
    """200 failures spread evenly over 18 causes and both mechanisms, and 20 healthy controls, shuffled."""
    slots = [(CAUSES[n % len(CAUSES)].name, "AB"[(n // len(CAUSES)) % 2]) for n in range(200)] + [
        ("no_fault", "-")
    ] * 20
    random.Random(2027).shuffle(slots)
    return [_case("test", n, cause, mechanism, 50_000 + n) for n, (cause, mechanism) in enumerate(slots)]


def finished(path: Path) -> set[tuple[str, str]]:
    if not path.exists():
        return set()
    return {(r["case"], r["who"]) for r in map(json.loads, path.read_text().splitlines())}


def run(cases: list[Case], who: list[str], out: Path, fix: bool, minutes: float | None = None) -> None:
    from searchops.agents.team import Team
    from searchops.evaluation import recovery, rules

    done = finished(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    environment = Environment()
    deadline = time.time() + minutes * 60 if minutes else float("inf")
    needs_agents = bool({"agents", "solo"} & set(who))
    team = Team().__enter__() if needs_agents else None
    try:
        for case in cases:
            for name in who:
                if (case.id, name) in done:
                    continue
                if time.time() > deadline:
                    return
                environment.reset()
                inject(environment, case)
                result: dict = {
                    "case": case.id,
                    "who": name,
                    "cause": case.cause,
                    "mechanism": case.mechanism,
                    "symptom": case.symptom,
                }
                started = time.time()
                try:
                    if name == "rules":
                        result["diagnosis"] = rules.diagnose()
                    elif name == "agents":
                        result |= team.investigate(case.symptom)
                    else:
                        result |= team.investigate_alone(case.symptom)
                except Exception as error:  # a crash is a wrong answer, and it stays in the file
                    result["diagnosis"] = {"root_cause": "error", "evidence": f"{type(error).__name__}: {error}"[:400]}
                result["seconds"] = round(time.time() - started, 1)
                result["correct"] = result["diagnosis"]["root_cause"] == case.cause
                if fix and name == "agents" and case.cause != "no_fault":
                    result["fix"] = recovery.try_fix(environment, team, case, result["diagnosis"])
                with out.open("a") as handle:
                    handle.write(json.dumps(result, ensure_ascii=False, default=str) + "\n")
                mark = "ok   " if result["correct"] else "WRONG"
                fixed = "" if "fix" not in result else f" fixed={result['fix']['recovered']}"
                print(
                    f"{case.id} {name:7} {mark} {case.cause}/{case.mechanism} -> {result['diagnosis']['root_cause']} {result['seconds']}s{fixed}",
                    flush=True,
                )
    finally:
        if team:
            team.__exit__(None, None, None)
        environment.reset()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--set", choices=["dev", "test"], required=True)
    parser.add_argument("--who", nargs="+", choices=["rules", "agents", "solo"], default=["rules", "agents"])
    parser.add_argument(
        "--fix",
        action="store_true",
        help="also let the agents propose a fix, approve it, and check that the platform recovers",
    )
    parser.add_argument("--out", type=Path)
    parser.add_argument("--first", type=int, help="only the first N cases")
    parser.add_argument("--minutes", type=float, help="stop after this long; run again to continue")
    args = parser.parse_args()
    cases = (dev_cases() if args.set == "dev" else test_cases())[: args.first]
    run(cases, args.who, args.out or Path(f"results/root-cause-{args.set}.jsonl"), args.fix, args.minutes)


if __name__ == "__main__":
    main()
