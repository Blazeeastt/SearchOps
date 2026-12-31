"""Turns measurements into short lines that a language model reads well.

Raw JSON made small models mix numbers up. Every line here names one thing, gives its value and says
what is normal. A "!" marks a value outside its normal range, the way a dashboard turns a tile red.
What is normal is summed up in a few words, so that the unusual lines stand out.
The marks say that something is unusual and never which root cause explains it.
"""

from __future__ import annotations

FEW = 25  # retries of old events, stray test events and the like stay below this


def _flag(unusual: bool) -> str:
    return "! " if unusual else ""


def _join(lines: list[str]) -> str:
    """The lines, and a word at the end when nothing in them is unusual."""
    if not any("! " in line for line in lines):
        lines = [*lines, "Nothing is marked here: all of this is normal."]
    return "\n".join(lines)


def overview(o: dict) -> str:
    shown, checked = (int(n) for n in o["recent_changes_visible_in_search"].split(" of "))
    catalogue, search = o["products_in_catalogue"], o["products_in_search"]
    now, usual = o["search_quality"]["now"], o["search_quality"]["usual"] or 0
    dead = o["dead_letters"]
    suppliers = o["products_changed_recently_by_supplier"]
    counts = [*suppliers.values(), 0, 0]
    return "\n".join(
        [
            f"{_flag(checked - shown > FEW)}recent changes visible in search: {shown} of {checked}",
            f"{_flag(catalogue != search)}products: {catalogue} in the catalogue, {search} in search",
            f"{_flag(o['outbox_rows_waiting'] > 0)}outbox rows waiting: {o['outbox_rows_waiting']} (normal 0)",
            f"{_flag(o['queue_events_waiting'] > 0)}queue events waiting: {o['queue_events_waiting']} (normal 0)",
            f"{_flag(not isinstance(dead, int) or dead > FEW)}dead letters: {dead} (normal up to {FEW})",
            f"{_flag(now < usual - 0.005)}search quality: {now:.3f} (usual {usual:.3f})",
            f"{_flag(counts[0] > FEW and counts[0] > 2 * counts[1])}products changed per supplier, most active first: "
            + ", ".join(f"{name} {n}" for name, n in suppliers.items()),
        ]
    )


def pipeline(p: dict) -> str:
    c, o, r, q, i = (p[k] for k in ("1_catalogue", "2_outbox", "3_relay", "4_queue", "5_indexer"))
    lines = [
        f"1. catalogue: {c['products_changed_recently']} products changed recently, {c['products_deleted_recently']} deleted",
        f"2. {_flag(o['rows_waiting'] > 0)}outbox: {o['rows_waiting']} rows waiting to be published (normal 0)",
    ]
    if r["responding"]:
        lines.append(
            f"3. {_flag(r['errors'] > 0)}relay: published {r['published_upserts']} changes and {r['published_deletes']} deletes, {r['errors']} errors"
        )
        if "last_error" in r:
            lines.append(f"   last relay error: {r['last_error']} ({r['stuck_on']})")
    else:
        lines.append("3. ! relay: does not respond")
    lines.append(
        f"4. {_flag(q['events_waiting'] > 0)}queue: {q['events_waiting']} events waiting for the indexer (normal 0)"
    )
    if not i["responding"]:
        return "\n".join([*lines, "5. ! indexer: does not respond"])
    refused, skipped = i["sent_to_dead_letters"], i["skipped_because_index_has_newer_version"]
    lines += [
        f"5. indexer: received {i['received_upserts']} changes and {i['received_deletes']} deletes, "
        f"wrote {i['written_upserts']} changes and {i['written_deletes']} deletes"
    ]
    unusual = [
        (i["retries"] > 0, f"{i['retries']} retries because the index refused a write (normal 0)"),
        (refused > FEW, f"{refused} events sent to dead letters (normal up to {FEW})"),
        (skipped > FEW, f"{skipped} events skipped because search holds a higher version number (normal up to {FEW})"),
    ]
    lines += [f"   ! {text}" for marked, text in unusual if marked]
    if not any(marked for marked, _ in unusual):
        lines.append("   retries, dead letters and skipped events: normal")
    elif "last_error" in i:
        lines.append(f"   last indexer error: {i['last_error']}")
    return _join(lines)


def index(s: dict) -> str:
    read, write = s["search_reads_from"], s["indexer_writes_to"]
    lines = [
        f"{_flag(read != write)}search reads from {read}, the indexer writes to {write} ({'the same index, normal' if read == write else 'two different indexes'})"
    ]
    for name, info in s["indexes"].items():
        blocks = ", ".join(info["blocks"])
        lines.append(
            f"{_flag(bool(blocks))}{name}: {info['products']} products, {'write block: ' + blocks if blocks else 'no write block'}"
        )
    return _join(lines)


STATES = {
    "search_has_older_version": "still show their old data in search, the change has not arrived",
    "search_has_newer_version": "have a higher version number in search than in the catalogue",
    "missing_from_search": "are missing from search",
    "removed_from_catalogue_but_still_in_search": "were deleted from the catalogue and are still in search",
}


def comparison(c: dict) -> str:
    more = c["products_in_search"] - c["products_in_catalogue"]
    totals = f"{_flag(more != 0)}totals: {c['products_in_catalogue']} products in the catalogue, {c['products_in_search']} in search"
    lines = [totals + (f" ({abs(more)} {'more' if more > 0 else 'fewer'} in search)" if more else "")]
    for key, label in (("recently_changed", "recently changed"), ("not_changed_recently", "not changed recently")):
        group = c[key]
        lines.append(f"{label}: {group['checked']} checked, {group['in_step']} match")
        lines += [f"  {_flag(group[s] > 1)}{group[s]} {text}" for s, text in STATES.items() if s in group]
    return _join(lines)


def dead_letters(d: dict) -> str:
    if not d["total"]:
        return "no dead letters"
    lines = [f"{_flag(d['total'] > FEW)}{d['total']} dead letters (normal up to {FEW})"]
    for reason, group in d["by_reason"].items():
        what = (
            "events the indexer could not read"
            if reason == "malformed_event"
            else "readable events whose product the index refused because of a value"
        )
        lines.append(f"{group['events']} {what}, for example: {group['samples'][0]['error']}")
    return _join(lines)


def changes(entries: list[dict]) -> str:
    if not entries:
        return "no recent changes to settings"
    return "\n".join(
        f"{e['minutes_ago']} minutes ago, by {e['by']}: "
        + "; ".join(f"{e['component']}.{name} from {v['from']} to {v['to']}" for name, v in e["changed"].items())
        for e in entries
    )


def suppliers(s: dict) -> str:
    busiest = s["busiest"]
    if not busiest:
        return "no supplier changed anything recently"
    lines = []
    for position, feed in enumerate(busiest):
        size, following = (
            feed["products_changed"],
            busiest[position + 1]["products_changed"] if position + 1 < len(busiest) else 0,
        )
        most = size / 2
        lines.append(
            f"{_flag(size > FEW and size > 2 * following)}{feed['supplier']}: {size} products changed, {feed['of_which_new']} of them new"
        )
        if size <= FEW:
            lines.append("  a normal amount of changes")
            continue
        if price := feed.get("median_price"):
            ratio = price["now"] / price["before"] if price["before"] else 1
            lines.append(
                f"  {_flag(not 0.4 < ratio < 2.5)}median price: {price['before']} before, {price['now']} now ({ratio:.4g} times)"
            )
        for field, bad in feed.get("fields_with_unusual_type", {}).items():
            lines.append(
                f"  ! {field} has an unusual type in {bad['products']} products, for example {bad['sample']!r}"
            )
        normal = []
        empty = {} if feed["products_with_empty_field"] == "none" else feed["products_with_empty_field"]
        if empty and max(empty.values()) > most:
            lines.append("  ! empty fields: " + ", ".join(f"{f} in {n} products" for f, n in empty.items()))
        else:
            normal.append("empty fields")
        moved = feed["products_that_changed_category"]
        if moved > most:
            example = feed.get("category_change_example")
            lines.append(
                f"  ! {moved} products changed category"
                + (f", for example from {example['from']} to {example['to']}" if example else "")
            )
        else:
            normal.append("categories")
        odd = feed["titles_with_odd_characters"]
        if odd > most:
            lines.append(f"  ! {odd} titles with odd characters, for example: {feed['odd_title_example']}")
        else:
            normal.append("title characters")
        copies = feed.get("new_products_with_title_of_an_existing_one", 0)
        if copies > most:
            lines.append(f"  ! {copies} new products have the title of an existing product")
        else:
            normal.append("copied titles")
        if normal:
            lines.append(f"  {', '.join(normal)}: normal")
    return _join(lines)


def samples(supplier: str, entries: list[dict]) -> str:
    if not entries:
        return f"{supplier} has no recent changes"
    lines = []
    for entry in entries:
        if "new_product" in entry:
            lines.append(f"{entry['sku']} is new: {entry['new_product']}")
        else:
            lines.append(
                f"{entry['sku']}: "
                + "; ".join(f"{f} from {_short(v['from'])} to {_short(v['to'])}" for f, v in entry["changed"].items())
            )
    return "\n".join(lines)


def _short(value) -> str:
    text = repr(value)
    return text if len(text) <= 80 else text[:77] + "..."


def relevance(report: dict) -> str:
    names = {"word_only": "word-only search", "vector_only": "vector-only search", "combined": "combined search"}
    kinds = {
        "exact": "exact names",
        "attribute": "names with a color or material",
        "brand": "brand names",
        "synonym": "synonyms",
        "semantic": "related words",
    }
    lines = []
    for part, label in names.items():
        scores = report[part]
        now, usual = scores["overall"]["now"], scores["overall"]["usual"] or 0
        if "failed_queries" in scores:
            lines.append(f"! {label}: {scores['failed_queries']} queries failed: {scores['error']}")
        if now >= usual - 0.005:
            lines.append(f"{label}: as usual, {now:.2f}")
            continue
        lines.append(f"! {label}: worse than usual, {now:.2f} (usual {usual:.2f})")
        if part == "word_only":  # the other two mix word and meaning, so a split by kind says little there
            fell, same = [], []
            for kind, text in kinds.items():
                now, usual = scores[kind]["now"], scores[kind]["usual"] or 0
                (fell if now < usual - 0.02 else same).append(text)
            lines.append(
                f"  kinds of query that fell: {', '.join(fell) or 'all, a little'}"
                + (f"; as usual: {', '.join(same)}" if same and fell else "")
            )
    return _join(lines)


def settings(report: dict) -> str:
    unusual, normal = [], []
    for name, value in report.items():
        now, usual = value["now"], value.get("usual")
        if isinstance(now, (int, float)) and isinstance(usual, (int, float)) and usual:
            marked = not 0.5 <= now / usual <= 2
        else:
            marked = now != usual
        (unusual if marked else normal).append((name, now, usual))
    lines = [f"! {name} is {now}, usually {usual}" for name, now, usual in unusual]
    lines.append(
        ("the other settings are normal: " if unusual else "") + ", ".join(f"{name} {now}" for name, now, _ in normal)
    )
    return _join(lines)


def analysis(result: dict) -> str:
    typed = result["query"].lower().split()
    added = [t for t in result["tokens"] if t not in typed]
    return f'"{result["query"]}" is matched as: {", ".join(result["tokens"])}\nadded as synonyms: {", ".join(added) or "none"}'


def vectors(v: dict) -> str:
    wanted, found = v["queries_use"], v["products_by_vector_version"]
    other = sum(n for version, n in found.items() if version not in (wanted, "no vector"))
    return _join(
        [
            f"queries use embedding version {wanted}",
            f"{_flag(other > 0)}products by embedding version: "
            + ", ".join(f"{n} have {version}" for version, n in found.items()),
        ]
    )


def rankings(query: str, result: dict) -> str:
    lines = [f'top results for "{query}"']
    for mode, label in (("lexical", "words only"), ("vector", "vectors only"), ("hybrid", "combined")):
        hits = result[mode]
        lines.append(f"{label}: " + (" | ".join(hits) if isinstance(hits, list) else hits))
    return "\n".join(lines)
