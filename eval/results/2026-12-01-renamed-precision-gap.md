# Renamed-catalog precision gap diagnosis — 2026-12-01

**git SHA:** 136212a  
**Command:** replay from `eval/retrieval_runs/robust-v4b-renamed-*.json`

## Numbers

| Catalog | Recall@5 | Precision@3 | Scored |
|---|---|---|---|
| Baseline (original names) | 1.000 | 0.951 | 68 |
| Renamed categories | 0.971 | 0.843 | 25 (gpt-oss-20b only) |

Recall drop: **2.9 pp** (passes the ≤5 pp gate).  
Precision drop: **10.8 pp** — above the 5 pp informal target.

## Root cause

Queries that use a named product type as the type-anchor take a 10 pp precision hit when
that type name is renamed. The vector list (semantic similarity) is unaffected by the
naming change, so recall stays close to 1.0. The type list in RRF is affected because
`get_catalog().resolve_type()` can no longer match the shopper's phrase to the renamed
database row.

**Worst queries on renamed catalog (gpt-oss-20b, 25 scored):**

| Query | Precision@3 |
|---|---|
| "ok, under 2000 then" (follow-up to room heater) | 0.00 |
| "only Bajaj" (brand on renamed type) | 0.33 |
| "room heater" | 0.67 |
| "headphones" | 0.67 |
| "bajaj room heater" | 0.67 |
| "smart tv under 15000" | 0.67 |

## Fix options

1. **Type synonym map** (catalog): add `aliases` to each `ProductType` YAML entry; `resolve_type()` checks aliases before failing. Low risk, fixes the root cause, testable.
2. **LLM-based type resolution** (router): ask the model for the type name each turn rather than relying on catalog.resolve_type(). Higher token cost per turn, adds latency.
3. **Accept current gap**: recall is within spec (≤5 pp drop); precision gap is a known limitation of the type-anchor and not visible to the user unless they rename the catalog in production.

**Recommendation:** Option 3 for now (catalog rename is an operator action, not a user action). Track Option 1 as a future improvement; it requires a catalog schema change and updated YAML for all 47 product types.
