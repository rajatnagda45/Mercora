"""Task 10 — variant dedup and brand variety.

Tests:
- _group_key: uses variant_group_id when available, falls back to display key
- _dedup_by_title: collapses exact title duplicates AND same-group variants before ranking
- _dedup_for_display: collapses colour/group duplicates from ranked results
- _brand_diverse: top 3 from different brands when no brand was requested
- format_recommendations uses brand diversity
- ensure_product_variant_group_column is idempotent
- assign_variant_groups script: same type + colour-stripped title → same group_id
"""

import app.agents.product_rank as pr
from app.agents.product_rank import (
    _brand_diverse,
    _dedup_by_title,
    _dedup_for_display,
    _group_key,
)
from app.db.migrate_schema import ensure_product_variant_group_column

# ── _group_key ────────────────────────────────────────────────────────────────


class TestGroupKey:
    def test_uses_variant_group_id_when_set(self):
        p = {"title": "Fire-Boltt Ninja Black", "variant_group_id": "smartwatch_fire boltt ninja"}
        assert _group_key(p) == "smartwatch_fire boltt ninja"

    def test_falls_back_to_display_key_when_not_set(self):
        p = {"title": "Fire-Boltt Ninja 3 Black", "variant_group_id": None}
        p2 = {"title": "Fire-Boltt Ninja 3 Silver", "variant_group_id": None}
        assert _group_key(p) == _group_key(p2)

    def test_falls_back_to_display_key_when_missing(self):
        p = {"title": "Fire-Boltt Ninja 3 Black"}  # no variant_group_id key at all
        p2 = {"title": "Fire-Boltt Ninja 3 Silver"}
        assert _group_key(p) == _group_key(p2)


# ── _dedup_by_title ───────────────────────────────────────────────────────────


def _p(product_id, name, brand="Acme", gid=None):
    return {"product_id": product_id, "name": name, "title": name, "brand": brand, "variant_group_id": gid}


class TestDedupByTitle:
    def test_keeps_first_of_exact_title_duplicates(self):
        products = [_p("P1", "boAt Wave"), _p("P2", "boAt Wave"), _p("P3", "boAt Storm")]
        result = _dedup_by_title(products)
        assert [p["product_id"] for p in result] == ["P1", "P3"]

    def test_keeps_first_of_same_variant_group(self):
        products = [
            _p("P1", "Fire-Boltt Ninja Black", gid="smartwatch_fire boltt ninja"),
            _p("P2", "Fire-Boltt Ninja Silver", gid="smartwatch_fire boltt ninja"),
            _p("P3", "boAt Storm", gid="smartwatch_boat storm"),
        ]
        result = _dedup_by_title(products)
        assert [p["product_id"] for p in result] == ["P1", "P3"]

    def test_colour_variant_fallback_when_no_group_id(self):
        products = [
            _p("P1", "Fire-Boltt Ninja Black"),
            _p("P2", "Fire-Boltt Ninja Silver"),
            _p("P3", "boAt Wave"),
        ]
        result = _dedup_by_title(products)
        # Colour-stripped keys are the same for P1 and P2
        assert [p["product_id"] for p in result] == ["P1", "P3"]

    def test_preserves_all_distinct_products(self):
        products = [_p(f"P{i}", f"Product {i}") for i in range(5)]
        assert len(_dedup_by_title(products)) == 5


# ── _dedup_for_display ────────────────────────────────────────────────────────


class TestDedupForDisplay:
    def test_collapses_colour_variants_by_group_id(self):
        products = [
            _p("P1", "Fire-Boltt Ninja Black", gid="g1"),
            _p("P2", "Fire-Boltt Ninja Silver", gid="g1"),
            _p("P3", "boAt Watch", gid="g2"),
        ]
        result = _dedup_for_display(products)
        assert [p["product_id"] for p in result] == ["P1", "P3"]

    def test_collapses_colour_variants_by_display_key(self):
        products = [
            _p("P1", "Fire-Boltt Ninja Black"),
            _p("P2", "Fire-Boltt Ninja Silver"),
            _p("P3", "boAt Watch"),
        ]
        result = _dedup_for_display(products)
        assert [p["product_id"] for p in result] == ["P1", "P3"]

    def test_exact_title_duplicate_is_collapsed(self):
        products = [_p("P1", "boAt Wave Call"), _p("P2", "boAt Wave Call"), _p("P3", "Noise Pro")]
        result = _dedup_for_display(products)
        assert [p["product_id"] for p in result] == ["P1", "P3"]


# ── _brand_diverse ────────────────────────────────────────────────────────────


def _pb(product_id, brand, name=None, llm_tier=1, score=0.5):
    return {
        "product_id": product_id,
        "name": name or f"{brand} Watch",
        "title": name or f"{brand} Watch",
        "brand": brand,
        "price": 999,
        "rating": 4.0,
        "llm_tier": llm_tier,
        "score": score,
    }


class TestBrandDiverse:
    def test_picks_different_brands_in_top_3(self):
        products = [
            _pb("P1", "Fire-Boltt"),
            _pb("P2", "Fire-Boltt"),
            _pb("P3", "Noise"),
            _pb("P4", "boAt"),
        ]
        result = _brand_diverse(products, prefs={})[:3]
        brands = [p["brand"] for p in result]
        assert brands == ["Fire-Boltt", "Noise", "boAt"]

    def test_respects_brand_request(self):
        products = [
            _pb("P1", "Fire-Boltt"),
            _pb("P2", "Fire-Boltt"),
            _pb("P3", "Noise"),
        ]
        result = _brand_diverse(products, prefs={"brand": "Fire-Boltt"})
        # With a brand requested, no reordering
        assert [p["product_id"] for p in result] == ["P1", "P2", "P3"]

    def test_no_change_when_already_three_or_fewer(self):
        products = [_pb("P1", "Fire-Boltt"), _pb("P2", "Noise")]
        assert _brand_diverse(products, prefs={}) == products

    def test_fills_top_3_with_repeats_when_only_two_brands(self):
        products = [
            _pb("P1", "Fire-Boltt"),
            _pb("P2", "Noise"),
            _pb("P3", "Noise"),
            _pb("P4", "Fire-Boltt"),
        ]
        result = _brand_diverse(products, prefs={})[:3]
        brands = [p["brand"] for p in result]
        assert brands[:2] == ["Fire-Boltt", "Noise"]  # first two are diverse
        assert len(brands) == 3  # a third product is included


# ── format_recommendations uses brand diversity ───────────────────────────────


class TestFormatRecommendations:
    def _format(self, ranked, prefs=None):
        from unittest.mock import patch

        with patch.object(pr, "search_products", return_value=[]):
            return pr.format_recommendations(
                {"preferences": prefs or {}, "ranked_products": ranked, "relaxed_filters": []}
            )

    def test_no_duplicate_shown_products_when_all_same_brand(self):
        ranked = [
            _pb("P1", "Fire-Boltt"),
            _pb("P2", "Fire-Boltt"),
            _pb("P3", "Noise"),
            _pb("P4", "boAt"),
        ]
        result = self._format(ranked)
        shown = result["shown_products"]
        brands = [p["brand"] for p in shown]
        assert len(brands) == 3
        # Brand diversity: at most one Fire-Boltt in top 3
        assert brands.count("Fire-Boltt") == 1

    def test_brand_diversity_not_applied_when_brand_requested(self):
        ranked = [_pb("P1", "Fire-Boltt"), _pb("P2", "Fire-Boltt"), _pb("P3", "Fire-Boltt")]
        result = self._format(ranked, prefs={"brand": "Fire-Boltt"})
        shown = result["shown_products"]
        assert all(p["brand"] == "Fire-Boltt" for p in shown)


# ── ensure_product_variant_group_column idempotency ──────────────────────────


class TestEnsureVariantGroupColumn:
    def test_runs_twice_without_error(self):
        ensure_product_variant_group_column()
        ensure_product_variant_group_column()


# ── assign_variant_groups script logic ───────────────────────────────────────


class TestVariantKeyLogic:
    """Test the _variant_key function from the script without running the DB."""

    def _variant_key(self, product_type: str, title: str) -> str:
        from scripts.assign_variant_groups import _variant_key

        return _variant_key(product_type, title)

    def test_colour_variants_get_same_key(self):
        k1 = self._variant_key("smartwatch", "Fire-Boltt Ninja 3 Black")
        k2 = self._variant_key("smartwatch", "Fire-Boltt Ninja 3 Silver")
        assert k1 == k2

    def test_different_models_get_different_keys(self):
        k1 = self._variant_key("smartwatch", "Fire-Boltt Ninja 3")
        k2 = self._variant_key("smartwatch", "Noise ColorFit Pro 4")
        assert k1 != k2

    def test_different_types_get_different_keys(self):
        k1 = self._variant_key("headphones", "boAt Rockerz 255")
        k2 = self._variant_key("smartwatch", "boAt Rockerz 255")
        assert k1 != k2

    def test_exact_duplicates_get_same_key(self):
        k1 = self._variant_key("smartwatch", 'Fire-Boltt Ninja 3 Smartwatch Full Touch 1.69 " & 60 Sports')
        k2 = self._variant_key("smartwatch", 'Fire-Boltt Ninja 3 Smartwatch Full Touch 1.69 " & 60 Sports')
        assert k1 == k2
