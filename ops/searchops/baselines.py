"""Records what healthy looks like, so that later measurements have something to compare with.

It stores the relevance scores and marks the current settings as known good. The fix that restores
settings goes back to the newest version with that mark.

    python -m searchops.baselines
"""

from __future__ import annotations

import json

from searchops import database
from searchops.evaluation.relevance import evaluate


def record() -> None:
    for mode in ("hybrid", "lexical", "vector"):
        scores = evaluate(mode)
        if "failed_queries" in scores:
            raise RuntimeError(f"search is not healthy, so there is no baseline to take: {scores['first_error']}")
        scores.pop("worst")
        with database.connect("admin") as db:
            db.execute(
                """INSERT INTO relevance_baseline (name, scores) VALUES (%s, %s)
                          ON CONFLICT (name) DO UPDATE SET scores = EXCLUDED.scores, taken_at = now()""",
                (mode, json.dumps(scores)),
            )
    with database.connect("admin") as db:
        db.execute("""UPDATE config_history h SET known_good = true FROM runtime_config c
                      WHERE h.key = c.key AND h.value = c.value AND h.version = c.version""")


if __name__ == "__main__":
    record()
    print("recorded the baseline")
