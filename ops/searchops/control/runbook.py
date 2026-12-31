"""Which fixes usually help for which cause. The remediation agent reads this through a tool.

An entry is a starting point. The agent still has to choose between alternatives, find the supplier, and look at
the preview before it proposes anything. A fix that names no parameter takes params {}.
"""

RUNBOOK: dict[str, list[str]] = {
    "relay_stopped": [
        "Call config_changes. If the relay was turned off: restore_settings with component relay.",
        "Otherwise, if pipeline_status shows relay errors about one row: park_blocking_row (params {}).",
    ],
    "indexer_stopped": [
        "Call pipeline_status. If the indexer does not respond: restart_service with service indexer.",
        "Otherwise, if config_changes shows that the indexer was paused: restore_settings with component indexer.",
    ],
    "malformed_events": ["resync_products (params {}) sends the affected products again through the healthy path."],
    "field_type_conflict": ["undo_supplier_feed for the supplier that sent the wrong type."],
    "version_regression": ["resync_products (params {}) gives the affected products a version above both sides."],
    "index_write_block": ["lift_write_block (params {}). The indexer then catches up by itself."],
    "lost_deletes": [
        "Call config_changes. If deletes were turned off in the relay or the indexer, it takes two steps in one proposal: "
        "first restore_settings with that component, so that new deletes arrive, and then resync_products (params {}), "
        "which removes the products that are still in search.",
        "Otherwise propose one step: resync_products (params {}). It removes what should be gone.",
    ],
    "stale_read_alias": ["switch_read_alias (params {})."],
    "wrong_price_scale": ["undo_supplier_feed for the supplier."],
    "wrong_category": ["undo_supplier_feed for the supplier."],
    "duplicate_listings": ["undo_supplier_feed for the supplier."],
    "missing_attributes": ["undo_supplier_feed for the supplier."],
    "garbled_text": ["undo_supplier_feed for the supplier."],
    "synonyms_missing": ["restore_query_analysis (params {})."],
    "wrong_field_boosts": ["restore_settings with component search."],
    "embedding_mismatch": [
        "Call config_changes. If embedding_version changed in search: restore_settings with component search.",
        "Otherwise only part of the products have other vectors: reembed_products (params {}).",
    ],
    "wrong_hybrid_weights": ["restore_settings with component search."],
    "overly_strict_filter": ["restore_settings with component search."],
    "no_fault": ["Propose nothing."],
}
