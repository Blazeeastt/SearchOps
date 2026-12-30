"""Breaks the running system on purpose, one root cause at a time.

Every failure is real: rows are deleted, containers are frozen, aliases are moved. Nothing here
fakes a tool's output. Each cause has two mechanisms. The agents and the rule-based baseline were
developed against mechanism A only. Mechanism B is held out, and half of the scored cases use it.
"""

from __future__ import annotations

import json
import random
from collections.abc import Callable
from dataclasses import dataclass, field

from searchops.data.vocabulary import SUPPLIERS, TYPES
from searchops.evaluation.environment import Environment

OPERATORS = ("deploy-bot", "ops-oncall", "search-team", "nightly-job")


@dataclass(frozen=True)
class Case:
    id: str
    cause: str
    mechanism: str  # "A", "B", or "-" for a healthy control
    seed: int
    symptom: str
    details: dict = field(default_factory=dict)


SYMPTOMS = {
    "indexing": (
        "Merchants say that changes they made today do not show up in search.",
        "Spot checks found search results that disagree with the catalogue.",
    ),
    "data_quality": (
        "Shoppers complain that some listings in search look wrong.",
        "Customer support reports odd product information in search results.",
    ),
    "relevance": (
        "Click-through on search results fell this morning.",
        "Shoppers say that search no longer finds what they type.",
    ),
}
VAGUE = "The daily search health check was marked for review. No further detail."


# --- Normal life, present in every case ----------------------------------------------------------


def background(env: Environment, rng: random.Random) -> None:
    """Ordinary traffic plus harmless oddities, so that not every anomaly is the cause."""
    chosen = env.pick_products(rng, 60)
    for product in chosen:
        product["price"] = round(product["price"] * rng.uniform(0.96, 1.04), 2)
        product["in_stock"] = rng.random() < 0.9
    env.write(upserts=chosen, deletes=[p["sku"] for p in env.pick_products(rng, 4)])
    if rng.random() < 0.6:
        key, name, value = rng.choice(
            [
                ("relay", "batch_size", rng.choice([300, 400, 800])),
                ("search", "title_boost", rng.choice([2.8, 3.2, 3.4])),
                ("search", "category_boost", rng.choice([1.3, 1.6])),
                ("search", "lexical_weight", rng.choice([0.45, 0.55])),
            ]
        )
        env.change_config(key, {name: value}, rng.choice(OPERATORS))
    if rng.random() < 0.35:
        env.publish_raw([b'{"test": true}'] * rng.randint(1, 3))
    if rng.random() < 0.35:
        env.republish_old_events(rng, rng.randint(5, 20))
    if rng.random() < 0.3:
        sale = env.pick_products(rng, 30, supplier=rng.choice(SUPPLIERS))
        discount = rng.uniform(0.7, 0.9)
        env.write(upserts=[p | {"price": round(p["price"] * discount, 2)} for p in sale])
    if rng.random() < 0.3:
        env.write(upserts=env.new_products(rng, 20, supplier=rng.choice(SUPPLIERS)))


def _ordinary_edits(env: Environment, rng: random.Random, count: int) -> None:
    edited = env.pick_products(rng, count)
    env.write(upserts=[p | {"price": round(p["price"] * rng.uniform(0.9, 1.1), 2)} for p in edited])


def _feed(env: Environment, rng: random.Random, low: int = 40, high: int = 150) -> list[dict]:
    return env.pick_products(rng, rng.randint(low, high), supplier=rng.choice(SUPPLIERS))


# --- Indexing -----------------------------------------------------------------------------------


def relay_stopped_a(env, rng):
    env.change_config("relay", {"enabled": False}, rng.choice(OPERATORS))
    env.let_config_settle()
    _ordinary_edits(env, rng, rng.randint(40, 150))


def relay_stopped_b(env, rng):
    """One product is too large for Kafka. The relay retries it forever and blocks the rows behind it."""
    product = env.pick_products(rng, 1)[0]
    env.import_with_outbox(product | {"description": "very long " * rng.randint(120_000, 200_000)})
    _ordinary_edits(env, rng, rng.randint(40, 150))


def indexer_stopped_a(env, rng):
    env.change_config("indexer", {"paused": True}, rng.choice(OPERATORS))
    env.let_config_settle()
    _ordinary_edits(env, rng, rng.randint(40, 150))


def indexer_stopped_b(env, rng):
    """The process hangs. No setting changed and nothing was logged."""
    env.freeze("indexer")
    _ordinary_edits(env, rng, rng.randint(40, 150))


def malformed_events_a(env, rng):
    """An importer writes to the database itself and publishes events that are cut off."""
    events = env.edit_without_outbox(_feed(env, rng, 30, 100))
    env.publish_raw([json.dumps(e).encode()[: rng.randint(60, 140)] for e in events])


def malformed_events_b(env, rng):
    events = env.edit_without_outbox(_feed(env, rng, 30, 100))
    if rng.random() < 0.5:
        events = [{k: v for k, v in e.items() if k != "version"} for e in events]
    else:
        events = [e | {"op": "update"} for e in events]
    env.publish_raw([json.dumps(e).encode() for e in events])


def field_type_conflict_a(env, rng):
    feed = _feed(env, rng, 30, 100)
    env.write(upserts=[p | {"price": f"{p['price']:.2f}".replace(".", ",") + " EUR"} for p in feed])


def field_type_conflict_b(env, rng):
    feed = _feed(env, rng, 30, 100)
    if rng.random() < 0.5:
        env.write(upserts=[p | {"rating": {"average": p["rating"], "votes": p["rating_count"]}} for p in feed])
    else:
        env.write(upserts=[p | {"in_stock": "on request"} for p in feed])


def version_regression_a(env, rng):
    """Part of the catalogue came back from an old backup, with its old version numbers."""
    products = env.pick_products(rng, rng.randint(60, 150))
    env.set_source_versions([p["sku"] for p in products], 1)
    env.write(upserts=[p | {"price": round(p["price"] * rng.uniform(0.8, 1.2), 2)} for p in products])


def version_regression_b(env, rng):
    """A past backfill stamped the index with timestamps in place of versions."""
    products = env.pick_products(rng, rng.randint(60, 150))
    env.raise_index_versions([p["sku"] for p in products], 1_700_000_000)
    env.write(upserts=[p | {"price": round(p["price"] * rng.uniform(0.8, 1.2), 2)} for p in products])


def index_write_block_a(env, rng):
    env.block_index("read_only_allow_delete")
    _ordinary_edits(env, rng, rng.randint(40, 150))


def index_write_block_b(env, rng):
    env.block_index("write")
    _ordinary_edits(env, rng, rng.randint(40, 150))


def lost_deletes_a(env, rng):
    if rng.random() < 0.5:
        env.change_config("relay", {"publish_deletes": False}, rng.choice(OPERATORS))
    else:
        env.change_config("indexer", {"apply_deletes": False}, rng.choice(OPERATORS))
    env.let_config_settle()
    env.write(deletes=[p["sku"] for p in env.pick_products(rng, rng.randint(25, 80))])


def lost_deletes_b(env, rng):
    """Someone deleted rows in the database by hand, so no event was ever written."""
    env.delete_rows([p["sku"] for p in env.pick_products(rng, rng.randint(60, 200))])


def stale_read_alias_a(env, rng):
    env.serve_reads_from("yesterday")
    _ordinary_edits(env, rng, rng.randint(40, 150))


def stale_read_alias_b(env, rng):
    env.serve_reads_from("half_built", rng)
    _ordinary_edits(env, rng, rng.randint(40, 150))


# --- Data quality -------------------------------------------------------------------------------


def _scaled(products, factor):
    return [p | {"price": round(p["price"] * factor, 2)} for p in products]


def wrong_price_scale_a(env, rng):
    env.write(upserts=_scaled(_feed(env, rng), 100))


def wrong_price_scale_b(env, rng):
    env.write(upserts=_scaled(_feed(env, rng), rng.choice([0.01, 1000, 83])))


def wrong_category_a(env, rng):
    categories = sorted({t.category for t in TYPES})
    target = rng.choice(categories)
    env.write(upserts=[p | {"category": target} for p in _feed(env, rng)])


def wrong_category_b(env, rng):
    """The mapping table shifted by one row, so every category turned into its neighbour."""
    categories = sorted({t.category for t in TYPES})
    shift = rng.randint(1, len(categories) - 1)
    env.write(
        upserts=[
            p | {"category": categories[(categories.index(p["category"]) + shift) % len(categories)]}
            for p in _feed(env, rng)
        ]
    )


def duplicate_listings_a(env, rng):
    env.write(upserts=env.copies(_feed(env, rng)))


def duplicate_listings_b(env, rng):
    env.write(
        upserts=[
            p
            | {
                "price": round(p["price"] * rng.uniform(0.95, 1.05), 2),
                "description": "New listing. " + p["description"],
            }
            for p in env.copies(_feed(env, rng))
        ]
    )


def missing_attributes_a(env, rng):
    env.write(upserts=[p | {"brand": rng.choice(["", None])} for p in _feed(env, rng)])


def missing_attributes_b(env, rng):
    gone = rng.choice([("description",), ("color", "material"), ("category",)])
    env.write(upserts=[{k: v for k, v in p.items() if k not in gone} for p in _feed(env, rng)])


def garbled_text_a(env, rng):
    env.write(upserts=[p | {"title": p["title"].replace("e", "Ã©").replace("o", "Ã³")} for p in _feed(env, rng)])


def garbled_text_b(env, rng):
    env.write(
        upserts=[
            p | {"title": "&lt;b&gt;" + p["title"].replace(",", "&amp;#44;") + "&lt;/b&gt;"} for p in _feed(env, rng)
        ]
    )


# --- Relevance ----------------------------------------------------------------------------------


def synonyms_missing_a(env, rng):
    env.change_analysis(
        {"filter": {"product_synonyms": {"type": "synonym_graph", "synonyms": ["placeholder, sample"]}}}
    )


def synonyms_missing_b(env, rng):
    env.change_analysis(
        {
            "analyzer": {
                "product_search": {
                    "type": "custom",
                    "tokenizer": "standard",
                    "filter": ["lowercase", "product_stemmer"],
                }
            }
        }
    )


def wrong_field_boosts_a(env, rng):
    env.change_config("search", {"title_boost": rng.choice([0.01, 0.02, 0.05])}, rng.choice(OPERATORS))


def wrong_field_boosts_b(env, rng):
    changed = {"description_boost": rng.choice([25, 40, 60])}
    env.change_config("search", changed, rng.choice(OPERATORS))


def embedding_mismatch_a(env, rng):
    env.change_config("search", {"embedding_version": "v2"}, rng.choice(OPERATORS))


def embedding_mismatch_b(env, rng):
    """A migration to new vectors stopped halfway. Queries still use the old ones."""
    env.reembed_part("v2", rng.uniform(0.4, 0.7), rng)


def wrong_hybrid_weights_a(env, rng):
    env.change_config("search", {"lexical_weight": 0.0, "vector_weight": 1.0}, rng.choice(OPERATORS))


def wrong_hybrid_weights_b(env, rng):
    env.change_config("search", rng.choice([{"vector_weight": 12.0}, {"lexical_weight": 0.03}]), rng.choice(OPERATORS))


def overly_strict_filter_a(env, rng):
    env.change_config(
        "search", {"filters": [{"range": {"rating": {"gte": rng.choice([4.8, 4.9])}}}]}, rng.choice(OPERATORS)
    )


def overly_strict_filter_b(env, rng):
    chosen = rng.choice(
        [
            {"term": {"supplier": rng.choice(SUPPLIERS)}},
            {"range": {"price": {"lte": 20}}},
            {"range": {"rating_count": {"gte": 300}}},
        ]
    )
    env.change_config("search", {"filters": [chosen]}, rng.choice(OPERATORS))


def inject(env: Environment, case: Case) -> None:
    rng = random.Random(case.seed)
    background(env, rng)
    if case.cause != "no_fault":
        failure: Callable = globals()[f"{case.cause}_{case.mechanism.lower()}"]
        failure(env, rng)
    env.settle()
