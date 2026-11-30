"""Regression tests for the three search/catalog quality bugs fixed on fix/search-quality.

Bug 1 — category browse: searching by a category name (e.g. "Electronics") must return
         only products from that category, not results from every served type.
Bug 2 — wrong brand: product_dict must not fall back to the raw p.brand column when
         brand_id is NULL; raw brands are often ingestion artefacts parsed from the title.
Bug 3 — broken images: WEBP proxy URLs must be rewritten to the canonical images/I/ path
         that Amazon CDN serves without an Amazon Referrer header.
"""

from unittest.mock import patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.catalog.runtime import build_catalog
from app.db.database import Base
from app.models.product import Brand, Product, ProductType
from app.tools.product_tools import _fix_image_url, product_dict, search_products
from scripts import enrich_catalog as ec


# ── fixtures ─────────────────────────────────────────────────────────────────

PRODUCTS = [
    # (product_id, name, brand, price, rating, enrichment)
    (
        "TV1",
        "Sony 43 FHD TV",
        "Sony",
        30000,
        4.6,
        {
            "type": "tv",
            "brand": "Sony",
            "title": "Sony 43 FHD TV",
            "attributes": {"screen_inches": 43, "resolution": "fhd", "smart": True},
        },
    ),
    (
        "M1",
        "Logitech M235 Wireless Mouse",
        "Logitech",
        700,
        4.3,
        {"type": "mouse", "brand": "Logitech", "title": "Logitech M235", "attributes": {"connectivity": "wireless"}},
    ),
    (
        "C1",
        "Wayona USB C to Lightning Cable 1m",
        "Wayona",
        300,
        4.0,
        {
            "type": "cable",
            "brand": "Wayona",
            "title": "Wayona C to Lightning",
            "attributes": {"connectors": ["lightning", "usb-c"], "length_m": 1.0},
        },
    ),
]


@pytest.fixture(scope="module")
def session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add_all(Product(product_id=i, name=n, brand=b, price=p, rating=r) for i, n, b, p, r, _ in PRODUCTS)
    db.commit()
    records = {i: {"product_id": i, "confidence": 0.9, **rec} for i, _, _, _, _, rec in PRODUCTS if rec}
    with patch.object(ec, "read_review", return_value={}):
        ec.run_apply(None, records, session=db)
    yield db
    db.close()


@pytest.fixture(autouse=True)
def wired(session):
    types = [
        (t.id, t.name, t.category, t.served, t.synonyms, t.suggestion, t.attribute_schema)
        for t in session.query(ProductType)
    ]
    catalog = build_catalog(types, [(b.id, b.name, b.aliases) for b in session.query(Brand)])
    session.close = lambda: None
    with patch("app.tools.product_tools.SessionLocal", return_value=session), patch(
        "app.tools.product_tools.get_catalog", return_value=catalog
    ):
        yield catalog


def ids(results):
    return [r["product_id"] for r in results]


# ── Bug 1: category filter ────────────────────────────────────────────────────


class TestCategoryFilter:
    def test_electronics_returns_only_tvs(self, wired):
        results = search_products(category="Electronics")
        assert ids(results) == ["TV1"]

    def test_computers_returns_mouse_and_cable(self, wired):
        results = search_products(category="Computers & Accessories")
        assert set(ids(results)) == {"M1", "C1"}

    def test_category_excludes_other_categories(self, wired):
        results = search_products(category="Electronics")
        returned_types = {r["type"] for r in results}
        assert returned_types <= {"tv"}, f"unexpected types: {returned_types}"

    def test_product_type_takes_precedence_over_category(self, wired):
        # when product_type is set, category is ignored (product_type is more specific)
        results = search_products(product_type="mouse", category="Electronics")
        assert ids(results) == ["M1"]

    def test_resolve_category_case_insensitive(self, wired):
        # catalog.resolve_category must match regardless of case
        from app.catalog.runtime import get_catalog

        with patch("app.catalog.runtime.get_catalog", return_value=wired):
            cat = wired.resolve_category("electronics")
            assert cat == "Electronics"

    def test_resolve_category_returns_none_for_product_type(self, wired):
        cat = wired.resolve_category("tv")
        assert cat is None

    def test_resolve_category_returns_none_for_unknown_word(self, wired):
        cat = wired.resolve_category("superpowers")
        assert cat is None


# ── Bug 2: brand fallback ─────────────────────────────────────────────────────


class TestBrandFallback:
    def test_product_dict_uses_brand_name_not_raw_brand(self):
        p = Product(
            product_id="X1",
            name="Room Heater Warmer Wall-Outlet 400W Electric",
            title="Room Heater Warmer",
            brand="Room",  # raw artefact from title
            price=999,
            rating=3.9,
        )
        result = product_dict(p, type_name="room heater", brand_name=None)
        assert result["brand"] is None, f"expected None, got {result['brand']!r}"

    def test_product_dict_returns_canonical_brand_when_brand_id_set(self):
        p = Product(
            product_id="X2",
            name="Mi 43 4K TV",
            title="Mi 43 4K TV",
            brand="MI",  # raw, potentially wrong case
            price=25000,
            rating=4.4,
        )
        result = product_dict(p, type_name="tv", brand_name="Xiaomi")
        assert result["brand"] == "Xiaomi"

    def test_product_dict_brand_none_does_not_use_raw(self):
        p = Product(product_id="X3", name="Time Office USB Cable", title="Time Office USB", brand="Time", price=199, rating=3.5)
        result = product_dict(p, type_name="cable", brand_name=None)
        assert result["brand"] is None


# ── Bug 3: image URL rewriting ────────────────────────────────────────────────


class TestImageUrl:
    WEBP_URL = (
        "https://m.media-amazon.com/images/W/WEBP_402378-T1/images/I/"
        "51qCVJjUDDL._SX300_SY300_QL70_FMwebp_.jpg"
    )
    CANONICAL = (
        "https://m.media-amazon.com/images/I/"
        "51qCVJjUDDL._SX300_SY300_QL70_FMwebp_.jpg"
    )

    def test_webp_proxy_url_is_rewritten(self):
        assert _fix_image_url(self.WEBP_URL) == self.CANONICAL

    def test_standard_url_is_unchanged(self):
        assert _fix_image_url(self.CANONICAL) == self.CANONICAL

    def test_none_is_unchanged(self):
        assert _fix_image_url(None) is None

    def test_empty_string_is_unchanged(self):
        assert _fix_image_url("") == ""

    def test_product_dict_rewrites_image_url(self):
        p = Product(
            product_id="X4",
            name="Some Product",
            title="Some Product",
            brand="Brand",
            price=500,
            rating=4.0,
            img_link=self.WEBP_URL,
        )
        result = product_dict(p, type_name="stationery", brand_name="Brand")
        assert result["image"] == self.CANONICAL
