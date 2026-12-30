"""Offline relevance evaluation: NDCG@10 over a fixed set of judged queries.

Judgements come from product attributes, not from clicks. A query names a product type and usually
one attribute. A result scores 3 when both match, 1 when only the type matches, and 0 otherwise.

For every kind of query but one the catalogue holds at least ten perfect answers, so the ideal list
is all 3s. A brand makes only a handful of products of one type, so for those queries the ideal is
one perfect answer followed by products of the right type, and the score is capped at 1.
"""

from __future__ import annotations

import math
import random
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import httpx

from searchops.data.vocabulary import BRANDS, COLORS, TYPES
from searchops.settings import settings

CLASSES = ("exact", "attribute", "brand", "synonym", "semantic")
DEPTH = 10


@dataclass(frozen=True)
class JudgedQuery:
    text: str
    kind: str
    product_type: str
    attribute: str | None = None  # "color", "material" or "brand"
    value: str | None = None

    def grade(self, product: dict) -> int:
        if product.get("product_type") != self.product_type:
            return 0
        if self.attribute is None or product.get(self.attribute) == self.value:
            return 3
        return 1


def judged_queries(seed: int = 11) -> list[JudgedQuery]:
    rng = random.Random(seed)
    queries = []
    for kind in TYPES:
        color, other = rng.sample(COLORS, 2)
        material = rng.choice(kind.materials)
        queries.append(JudgedQuery(kind.name, "exact", kind.name))
        queries.append(JudgedQuery(f"{color} {kind.name}", "attribute", kind.name, "color", color))
        queries.append(JudgedQuery(f"{material} {kind.name}", "attribute", kind.name, "material", material))
        brand = rng.choice(BRANDS)
        queries.append(JudgedQuery(f"{brand} {kind.name}", "brand", kind.name, "brand", brand))
        for name in kind.listed:
            queries.append(JudgedQuery(f"{other} {name}", "synonym", kind.name, "color", other))
        for name in kind.unlisted:
            queries.append(JudgedQuery(f"{other} {name}", "semantic", kind.name, "color", other))
    return queries


def _gain(grades: list[int]) -> float:
    return sum((2**g - 1) / math.log2(rank + 2) for rank, g in enumerate(grades[:DEPTH]))


def ndcg(grades: list[int], kind: str = "exact") -> float:
    ideal = [3] + [1] * (DEPTH - 1) if kind == "brand" else [3] * DEPTH
    return min(1.0, _gain(grades) / _gain(ideal))


def evaluate(
    mode: str = "hybrid",
    url: str | None = None,
    queries: list[JudgedQuery] | None = None,
    candidate: dict | None = None,
) -> dict:
    """Returns the mean NDCG@10 overall and per query class, and the ten worst queries.

    With `candidate`, the queries run with those search settings while live traffic keeps its own.
    """
    url = url or settings().search_url
    queries = queries or judged_queries()
    errors: list[str] = []
    with httpx.Client(timeout=30) as http:

        def score(query: JudgedQuery) -> float:
            request = {"q": query.text, "mode": mode, "size": DEPTH}
            if candidate is None:
                response = http.get(f"{url}/search", params=request)
            else:
                response = http.post(
                    f"{url}/admin/search-with-settings",
                    json=request | {"settings": candidate},
                    headers={"X-Admin-Token": settings().admin_token},
                )
            if response.status_code != 200:
                errors.append(response.text[:200])
                return 0.0
            return ndcg([query.grade(hit) for hit in response.json()["hits"]], query.kind)

        with ThreadPoolExecutor(4) as pool:
            scores = list(pool.map(score, queries))
    result = {"overall": round(sum(scores) / len(scores), 3)}
    for kind in CLASSES:
        of_kind = [s for s, q in zip(scores, queries, strict=True) if q.kind == kind]
        if of_kind:
            result[kind] = round(sum(of_kind) / len(of_kind), 3)
    worst = sorted(zip(scores, queries, strict=True), key=lambda pair: pair[0])[:10]
    result["worst"] = [{"query": q.text, "class": q.kind, "ndcg": round(s, 2)} for s, q in worst]
    result["queries"] = len(queries)
    if errors:
        # A query that fails scores zero, and the report says so instead of hiding it.
        result["failed_queries"], result["first_error"] = len(errors), errors[0]
    return result
