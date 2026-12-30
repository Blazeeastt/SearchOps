"""The root causes this project knows about.

A diagnosis has to be one of these names, so that it can be scored. The descriptions say what is
wrong and never how to spot it from a particular tool's output: finding that out is the agents' job.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Cause:
    name: str
    team: str  # which specialist owns it
    meaning: str


CAUSES = (
    # Changes do not reach the index, or reach it wrongly.
    Cause("relay_stopped", "indexing", "The relay is not moving rows from the outbox to the queue."),
    Cause("indexer_stopped", "indexing", "The indexer is not consuming events from the queue."),
    Cause(
        "malformed_events",
        "indexing",
        "A producer sends events that cannot be read, such as broken JSON or a missing field.",
    ),
    Cause(
        "field_type_conflict",
        "indexing",
        "Products carry a value of the wrong type for a field, so the index refuses them.",
    ),
    Cause(
        "version_regression",
        "indexing",
        "The catalogue's version numbers are lower than the ones the index holds, so new changes are skipped as old.",
    ),
    Cause("index_write_block", "indexing", "The index has a write block, so the indexer keeps retrying."),
    Cause(
        "lost_deletes",
        "indexing",
        "Products removed from the catalogue are still in search, because the removals never reached the index.",
    ),
    Cause("stale_read_alias", "indexing", "Search reads from a different index than the one the indexer writes to."),
    # The pipeline works and the data it carries is wrong.
    Cause("wrong_price_scale", "data_quality", "A supplier sent prices in the wrong unit, off by a constant factor."),
    Cause("wrong_category", "data_quality", "A supplier's products moved to a category that does not fit them."),
    Cause("duplicate_listings", "data_quality", "A supplier sent products again under new SKUs."),
    Cause("missing_attributes", "data_quality", "A supplier's products lost the value of a field."),
    Cause("garbled_text", "data_quality", "A supplier's text is damaged by an encoding or escaping mistake."),
    # The data is right and the ranking is wrong.
    Cause("synonyms_missing", "relevance", "The index no longer expands synonyms in queries."),
    Cause("wrong_field_boosts", "relevance", "A field's boost in the search settings is far from its normal value."),
    Cause("embedding_mismatch", "relevance", "Queries and products use vectors from different embedding versions."),
    Cause("wrong_hybrid_weights", "relevance", "The weights that merge word and vector scores are out of balance."),
    Cause("overly_strict_filter", "relevance", "A default search filter hides products that should be found."),
)

NO_FAULT = Cause("no_fault", "none", "Everything measured is within its normal range.")

BY_NAME = {cause.name: cause for cause in (*CAUSES, NO_FAULT)}
TEAMS = ("indexing", "data_quality", "relevance")


def describe(team: str) -> str:
    return "\n".join(f"- {c.name}: {c.meaning}" for c in CAUSES if c.team == team)
