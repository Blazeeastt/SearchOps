|  | Rules (baseline) | Agents |
|---|---|---|
| Correct root cause | 200 of 200 (100.0%) | 185 of 200 (92.5%) |
| 95% interval | 98.1% to 100.0% | 88.0% to 95.4% |
| Known mechanisms (A) | 108 of 108 (100.0%) | 101 of 108 (93.5%) |
| Held-out mechanisms (B) | 92 of 92 (100.0%) | 84 of 92 (91.3%) |
| Team: indexing | 90 of 90 (100.0%) | 84 of 90 (93.3%) |
| Team: data_quality | 55 of 55 (100.0%) | 50 of 55 (90.9%) |
| Team: relevance | 55 of 55 (100.0%) | 51 of 55 (92.7%) |
| Healthy platform left alone | 20 of 20 (100.0%) | 13 of 20 (65.0%) |
| Median seconds per case | 0.2 | 49.2 |
| Median model calls | 0 | 7 |
| Median input tokens | 0 | 6,723 |
| Median output tokens | 0 | 198 |

| Fixes proposed by the agents, approved as they stood | |
|---|---|
| A fix was proposed | 32 of 33 (97.0%) |
| Platform healthy again | 29 of 33 (87.9%) |
| Platform healthy again, when a fix was proposed | 29 of 32 (90.6%) |

| Root cause | Rules (baseline) | Agents |
|---|---|---|
| `relay_stopped` | 12 of 12 (100.0%) | 11 of 12 (91.7%) |
| `indexer_stopped` | 12 of 12 (100.0%) | 11 of 12 (91.7%) |
| `malformed_events` | 11 of 11 (100.0%) | 10 of 11 (90.9%) |
| `field_type_conflict` | 11 of 11 (100.0%) | 11 of 11 (100.0%) |
| `version_regression` | 11 of 11 (100.0%) | 10 of 11 (90.9%) |
| `index_write_block` | 11 of 11 (100.0%) | 11 of 11 (100.0%) |
| `lost_deletes` | 11 of 11 (100.0%) | 9 of 11 (81.8%) |
| `stale_read_alias` | 11 of 11 (100.0%) | 11 of 11 (100.0%) |
| `wrong_price_scale` | 11 of 11 (100.0%) | 10 of 11 (90.9%) |
| `wrong_category` | 11 of 11 (100.0%) | 8 of 11 (72.7%) |
| `duplicate_listings` | 11 of 11 (100.0%) | 11 of 11 (100.0%) |
| `missing_attributes` | 11 of 11 (100.0%) | 10 of 11 (90.9%) |
| `garbled_text` | 11 of 11 (100.0%) | 11 of 11 (100.0%) |
| `synonyms_missing` | 11 of 11 (100.0%) | 11 of 11 (100.0%) |
| `wrong_field_boosts` | 11 of 11 (100.0%) | 11 of 11 (100.0%) |
| `embedding_mismatch` | 11 of 11 (100.0%) | 10 of 11 (90.9%) |
| `wrong_hybrid_weights` | 11 of 11 (100.0%) | 11 of 11 (100.0%) |
| `overly_strict_filter` | 11 of 11 (100.0%) | 8 of 11 (72.7%) |

Agents, wrong answers:

- 5 x `no_fault` (-) called `wrong_price_scale`
- 2 x `overly_strict_filter` (A) called `synonyms_missing`
- 2 x `wrong_category` (A) called `synonyms_missing`
- 1 x `overly_strict_filter` (B) called `synonyms_missing`
- 1 x `lost_deletes` (B) called `wrong_price_scale`
- 1 x `indexer_stopped` (A) called `index_write_block`
- 1 x `relay_stopped` (A) called `index_write_block`
- 1 x `no_fault` (-) called `wrong_hybrid_weights`
- 1 x `lost_deletes` (B) called `no_fault`
- 1 x `wrong_category` (A) called `wrong_price_scale`
- 1 x `no_fault` (-) called `synonyms_missing`
- 1 x `wrong_price_scale` (B) called `synonyms_missing`
- 1 x `embedding_mismatch` (B) called `wrong_price_scale`
- 1 x `missing_attributes` (B) called `synonyms_missing`
- 1 x `version_regression` (B) called `wrong_price_scale`
- 1 x `malformed_events` (B) called `no_fault`
