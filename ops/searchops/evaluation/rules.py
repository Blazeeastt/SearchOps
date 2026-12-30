"""The baseline: a decision tree over the same measurements the agents see. No language model.

It was written by hand with the list of causes in view, and developed against mechanism A only. It is
a strong baseline on purpose: if a page of if-statements does better than the agents, readers of the
results should know.
"""

from __future__ import annotations

from searchops import observe

FEW = 25  # background noise stays below this many events


def diagnose() -> dict:
    cause, evidence = (
        _pipeline() or _suppliers() or _ranking() or ("no_fault", "everything measured is close to normal")
    )
    return {"root_cause": cause, "evidence": evidence}


def _pipeline() -> tuple[str, str] | None:
    status, index, compared = observe.pipeline_status(), observe.index_status(), observe.compare_source_and_index()
    outbox, queue = status["2_outbox"]["rows_waiting"], status["4_queue"]["events_waiting"]
    indexer, recent = status["5_indexer"], compared["recently_changed"]

    if outbox > 0:
        return "relay_stopped", f"{outbox} rows wait in the outbox"
    if queue > 0:
        write_index = index["indexes"][index["indexer_writes_to"]]
        if write_index["blocks"]:
            return "index_write_block", f"{queue} events wait and the index has blocks {write_index['blocks']}"
        return "indexer_stopped", f"{queue} events wait in the queue"
    if index["search_reads_from"] != index["indexer_writes_to"]:
        return "stale_read_alias", f"reads {index['search_reads_from']}, writes {index['indexer_writes_to']}"

    if indexer.get("sent_to_dead_letters", 0) > FEW:
        reasons = {name: group["events"] for name, group in observe.dead_letters(1)["by_reason"].items()}
        main = max(reasons, key=reasons.get)
        return (
            "malformed_events" if main == "malformed_event" else "field_type_conflict"
        ), f"dead letters by reason: {reasons}"
    if recent.get("search_has_newer_version", 0) > FEW:
        return (
            "version_regression",
            f"{recent['search_has_newer_version']} products are newer in search than in the catalogue",
        )
    if (
        recent.get("removed_from_catalogue_but_still_in_search", 0) > 0
        or compared["products_in_search"] > compared["products_in_catalogue"]
    ):
        return (
            "lost_deletes",
            f"catalogue has {compared['products_in_catalogue']} products, search has {compared['products_in_search']}",
        )
    return None


def _suppliers() -> tuple[str, str] | None:
    for feed in observe.supplier_changes(3)["busiest"]:
        size, name = feed["products_changed"], feed["supplier"]
        if size < FEW:
            continue
        price = feed.get("median_price")
        if price and price["before"] and not 0.1 < price["now"] / price["before"] < 10:
            return "wrong_price_scale", f"{name}: median price {price['before']} is now {price['now']}"
        if feed["products_that_changed_category"] > size / 2:
            return "wrong_category", f"{name}: {feed['products_that_changed_category']} of {size} changed category"
        if feed["titles_with_odd_characters"] > size / 2:
            return "garbled_text", f"{name}: {feed['titles_with_odd_characters']} of {size} titles have odd characters"
        empty = feed["products_with_empty_field"]
        if empty != "none" and max(empty.values()) > size / 2:
            return "missing_attributes", f"{name}: empty fields {empty}"
        if feed.get("new_products_with_title_of_an_existing_one", 0) > size / 2:
            return (
                "duplicate_listings",
                f"{name}: {feed['new_products_with_title_of_an_existing_one']} new products copy an existing title",
            )
    return None


def _ranking() -> tuple[str, str] | None:
    settings = observe.search_settings_report()
    if settings["filters"]["now"]:
        return "overly_strict_filter", f"default filters: {settings['filters']['now']}"
    versions = observe.vector_versions()
    other = {
        v: n
        for v, n in versions["products_by_vector_version"].items()
        if v not in (versions["queries_use"], "no vector")
    }
    if other:
        return "embedding_mismatch", f"queries use {versions['queries_use']}, products also have {other}"
    for name in ("title_boost", "brand_boost", "category_boost", "description_boost"):
        now, usual = settings[name]["now"], settings[name]["usual"]
        if not usual / 3 < now < usual * 3:
            return "wrong_field_boosts", f"{name} is {now}, usually {usual}"
    words, vectors = settings["lexical_weight"]["now"], settings["vector_weight"]["now"]
    if not 0.2 < words / ((words + vectors) or 1) < 0.8:
        return "wrong_hybrid_weights", f"word weight {words}, vector weight {vectors}"
    if (
        "couch" not in observe.analyze_query("couch")["tokens"]
        or "sofa" not in observe.analyze_query("couch")["tokens"]
    ):
        return "synonyms_missing", "a query for couch no longer matches sofa"
    return None
