"""Which fixes usually help for which cause. The remediation agent reads this through a tool.

An entry is a starting point. The agent still has to find the parameters, such as the supplier, and
look at the preview before it proposes anything.
"""

RUNBOOK: dict[str, list[str]] = {
    "relay_stopped": [
        "If the relay settings changed: restore_settings with component relay.",
        "If the relay reports errors about one row: park_blocking_row.",
    ],
    "indexer_stopped": [
        "If the indexer settings changed: restore_settings with component indexer.",
        "If the indexer does not respond: restart_service with service indexer.",
    ],
    "malformed_events": ["resync_products sends the affected products again through the healthy path."],
    "field_type_conflict": ["undo_supplier_feed for the supplier that sent the wrong type."],
    "version_regression": ["resync_products gives the affected products a version above both sides."],
    "index_write_block": ["lift_write_block. The indexer then catches up by itself."],
    "lost_deletes": [
        "If a setting that handles deletes changed: restore_settings for that component first.",
        "Then resync_products removes what should be gone.",
    ],
    "stale_read_alias": ["switch_read_alias."],
    "wrong_price_scale": ["undo_supplier_feed for the supplier."],
    "wrong_category": ["undo_supplier_feed for the supplier."],
    "duplicate_listings": ["undo_supplier_feed for the supplier."],
    "missing_attributes": ["undo_supplier_feed for the supplier."],
    "garbled_text": ["undo_supplier_feed for the supplier."],
    "synonyms_missing": ["restore_query_analysis."],
    "wrong_field_boosts": ["restore_settings with component search."],
    "embedding_mismatch": [
        "If the search settings changed: restore_settings with component search.",
        "If only part of the products have other vectors: reembed_products.",
    ],
    "wrong_hybrid_weights": ["restore_settings with component search."],
    "overly_strict_filter": ["restore_settings with component search."],
    "no_fault": ["Propose nothing."],
}
