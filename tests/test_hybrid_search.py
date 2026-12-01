"""Hybrid search (ADR 0014): fusion, query text, the "we don't carry" check and product cards.

Unit tests run on SQLite with a fake embedder; the pgvector SQL itself is covered by the
integration test at the end (needs the local Postgres with embeddings loaded)."""

import os
from unittest.mock import MagicMock, patch

import pytest

import app.agents.product_agent as pa
import app.agents.product_rank as pr
from app.agents.state import ProductState
from app.core import config
from app.search import embeddings, hybrid


@pytest.fixture(autouse=True)
def catalog(yaml_catalog):
    return yaml_catalog


@pytest.fixture
def hybrid_on(monkeypatch):
    monkeypatch.setattr(config, "PRODUCT_SEARCH", "hybrid")
    monkeypatch.setattr(hybrid, "hybrid_available", lambda: True)


class TestFusion:
    def test_reciprocal_rank_fusion_rewards_agreement(self):
        order = hybrid.rrf({"vector": [1, 2, 3], "text": [2, 3, 4], "type": [2]}, {}, k=60)
        assert order[0] == 2  # in all three lists
        assert set(order) == {1, 2, 3, 4}

    def test_weights_and_repeatable_ties(self):
        assert hybrid.rrf({"vector": [1], "type": [2]}, {"type": 2.0}, k=60) == [2, 1]
        assert hybrid.rrf({"vector": [5], "text": [3]}, {}, k=60) == [3, 5]  # equal scores: lower id first

    def test_nothing_to_fuse(self):
        assert hybrid.rrf({}, {}, k=60) == []


class TestEmbeddingText:
    def test_product_document_uses_the_products_own_words_not_type_names(self):
        doc = embeddings.product_document(
            "Philips Lint Remover",
            "Philips GC026 Lint Remover for Woolens",
            {"kind": "fabric shaver", "rechargeable": True, "battery_mah": 1200, "colors": ["blue", "white"]},
        )
        assert doc.startswith("Philips Lint Remover. fabric shaver. Philips GC026")
        assert "rechargeable" in doc and "1200 battery mah" in doc and "blue white" in doc
        assert "Home & Kitchen" not in doc

    def test_empty_attributes(self):
        assert embeddings.product_document("Mouse", "", None) == "Mouse"

    def test_pgvector_text_form(self):
        assert embeddings.to_pgvector([0.5, -0.25]) == "[0.500000,-0.250000]"

    def test_query_gets_the_retrieval_instruction(self):
        class FakeModel:
            def embed(self, texts, **_):
                self.seen = texts
                return iter([[0.1, 0.2]])

        fake = FakeModel()
        with patch.object(embeddings, "_model", return_value=fake):
            assert embeddings.embed_query("heater") == [0.1, 0.2]
        assert fake.seen == [embeddings.QUERY_PREFIX + "heater"]


class TestQueryAndDispatch:
    def test_query_text_is_product_features_and_message(self, hybrid_on):
        f = pa.search_filters({"product": "headphones", "features": ["wireless"]}, "need wireless headphones")
        assert f["query"] == "headphones wireless need wireless headphones"

    def test_unknown_product_word_is_not_a_hard_keyword_under_hybrid(self, hybrid_on):
        f = pa.search_filters({"product": "pointing device"})
        assert (f["product_type"], f["keywords"], f["query"]) == (None, [], "pointing device")

    def test_type_search_keeps_the_name_keyword(self, monkeypatch):
        monkeypatch.setattr(config, "PRODUCT_SEARCH", "type")
        assert pa.search_filters({"product": "drone"})["keywords"] == ["drone"]

    def test_search_node_uses_hybrid_with_the_query(self, hybrid_on):
        with patch.object(hybrid, "hybrid_search", return_value=[{"product_id": "P1"}]) as fake:
            out = pa.find_products.invoke({"preferences": {"product": "tv"}, "user_message": "a tv"})
        assert out["search_results"] == [{"product_id": "P1"}]
        assert fake.call_args.kwargs["query"] == "tv a tv"
        assert fake.call_args.kwargs["product_type"] == "tv"

    def test_other_types_alone_dont_stop_the_loosening(self, hybrid_on):
        def fake(**kwargs):  # with the brand: only a Sony cable; without it: headphones
            if kwargs["brand"]:
                return [{"product_id": "C1", "type": "cable"}]
            return [{"product_id": "H1", "type": "headphones"}]

        prefs = {"product": "headphones", "brand": "Sony", "max_price": 500}
        with patch.object(hybrid, "hybrid_search", side_effect=fake):
            out = pa.find_products.invoke({"preferences": prefs, "user_message": "sony headphones under 500"})
        assert out["relaxed_filters"] == ["price", "brand"]
        assert out["search_results"][0]["product_id"] == "H1"

    def test_found_what_was_asked(self):
        assert pa.found_what_was_asked([{"type": "tv"}], {"product_type": "tv"})
        assert not pa.found_what_was_asked([{"type": "tv remote"}], {"product_type": "tv"})
        assert pa.found_what_was_asked([{"type": "tv remote"}], {"product_type": None})
        assert not pa.found_what_was_asked([], {"product_type": None})

    def test_falls_back_to_type_search_without_embeddings(self, monkeypatch):
        monkeypatch.setattr(config, "PRODUCT_SEARCH", "hybrid")
        monkeypatch.setattr(hybrid, "hybrid_available", lambda: False)
        with patch.object(pa, "search_products", return_value=[]) as fake:
            pa.find_products.invoke({"preferences": {"product": "tv"}})
        assert "query" not in fake.call_args.kwargs

    def test_not_available_on_sqlite(self):
        assert hybrid.hybrid_available() is False
        assert hybrid.catalog_match("lint remover") is None


def _extract(message, model_output, matches):
    parsed = pa.ProductSearch.model_validate(model_output)
    with patch.object(pa, "call_llm", return_value=parsed), patch.object(hybrid, "catalog_match", side_effect=matches):
        return pa.extract_preferences(ProductState(user_message=message, preferences={}))


class TestNotCarriedCheck:
    def test_close_catalog_match_searches_instead_of_refusing(self, hybrid_on):
        close = {"type": "lint remover", "word": "lint remover", "similarity": 0.81}
        result = _extract("remove fuzz balls from my sweaters", {"not_carried": "clothing"}, [None, close])
        assert result["not_carried"] is None
        assert result["preferences"]["product"] == "lint remover"

    def test_distant_match_still_refuses(self, hybrid_on):
        far = {"type": "laptop stand", "word": "laptop table", "similarity": 0.70}
        result = _extract("sofa", {"not_carried": "sofa"}, [far, far])
        assert result["not_carried"] == {"item": "sofa", "suggestion": None}

    def test_types_we_dont_sell_are_never_rescued(self, hybrid_on):
        with patch.object(hybrid, "catalog_match") as match:
            result = _extract("laptop", {"product": "laptop"}, [])
        assert result["not_carried"]["suggestion"] == "laptop bag"
        match.assert_not_called()

    def test_off_with_type_search(self, monkeypatch):
        monkeypatch.setattr(config, "PRODUCT_SEARCH", "type")
        result = _extract("sofa", {"not_carried": "sofa"}, [])
        assert result["not_carried"]["item"] == "sofa"


class TestRankerOff:
    def test_keeps_the_search_order_without_a_model_call(self, monkeypatch):
        monkeypatch.setattr(config, "PRODUCT_RANKER", "off")
        candidates = [{"product_id": f"P{i}", "name": f"n{i}", "price": 100, "rating": 4.0} for i in range(7)]
        with patch.object(pr, "call_llm") as llm:
            out = pa.rank_products(ProductState(search_results=candidates, preferences={}))
        llm.assert_not_called()
        assert [p["product_id"] for p in out["ranked_products"]] == ["P0", "P1", "P2", "P3", "P4"]


class TestProductCards:
    def test_cards_carry_photo_price_rating_and_link(self):
        from app.main import product_cards

        ranked = [
            {
                "product_id": f"P{i}",
                "title": f"T{i}",
                "brand": "B",
                "price": 999,
                "rating": 4.2,
                "image": "https://img/x.jpg",
                "link": "https://shop/x",
                "description": "long text",
            }
            for i in range(5)
        ]
        cards = product_cards({"ranked_products": ranked})
        assert len(cards) == 3  # the reply lists the top 3
        assert cards[0] == {
            "product_id": "P0",
            "title": "T0",
            "brand": "B",
            "price": 999,
            "rating": 4.2,
            "image": "https://img/x.jpg",
            "link": "https://shop/x",
        }
        assert product_cards({"ranked_products": []}) is None
        assert product_cards({}) is None


@pytest.mark.integration
def test_hybrid_search_on_postgres():
    """Live pgvector SQL against the local baseline database (embeddings loaded)."""
    url = os.getenv("HYBRID_TEST_DATABASE_URL")
    if not url:
        pytest.skip("set HYBRID_TEST_DATABASE_URL to a Postgres database with embeddings")
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    engine = create_engine(url)
    with patch.object(hybrid, "engine", engine), patch.object(hybrid, "SessionLocal", sessionmaker(bind=engine)):
        hybrid._ready = False
        assert hybrid.hybrid_available()
        results = hybrid.hybrid_search(query="remove fuzz balls from my sweaters", limit=5)
        assert results and all(r["type"] == "lint remover" for r in results[:3])
        assert hybrid.catalog_match("lint remover")["similarity"] > 0.75


class TestHybridAvailable:
    def setup_method(self):
        hybrid._ready = False

    def teardown_method(self):
        hybrid._ready = False

    def test_returns_true_immediately_when_already_ready(self):
        hybrid._ready = True
        assert hybrid.hybrid_available() is True

    def test_returns_false_when_non_postgres_dialect(self):
        mock_engine = MagicMock()
        mock_engine.dialect.name = "mysql"
        with patch.object(hybrid, "engine", mock_engine):
            assert hybrid.hybrid_available() is False

    def test_queries_embedding_meta_when_postgres_embeddings_found(self):
        mock_db = MagicMock()
        mock_db.execute.return_value.scalar.return_value = 100
        mock_engine = MagicMock()
        mock_engine.dialect.name = "postgresql"
        with (
            patch.object(hybrid, "engine", mock_engine),
            patch.object(hybrid, "SessionLocal", return_value=mock_db),
        ):
            result = hybrid.hybrid_available()
        assert result is True
        assert hybrid._ready is True
        mock_db.close.assert_called_once()

    def test_handles_db_exception_gracefully(self):
        mock_db = MagicMock()
        mock_db.execute.side_effect = Exception("connection refused")
        mock_engine = MagicMock()
        mock_engine.dialect.name = "postgresql"
        with (
            patch.object(hybrid, "engine", mock_engine),
            patch.object(hybrid, "SessionLocal", return_value=mock_db),
        ):
            result = hybrid.hybrid_available()
        assert result is False
        assert hybrid._ready is False
        mock_db.rollback.assert_called_once()
        mock_db.close.assert_called_once()

    def test_embeddings_not_found_returns_false(self):
        mock_db = MagicMock()
        mock_db.execute.return_value.scalar.return_value = 0
        mock_engine = MagicMock()
        mock_engine.dialect.name = "postgresql"
        with (
            patch.object(hybrid, "engine", mock_engine),
            patch.object(hybrid, "SessionLocal", return_value=mock_db),
        ):
            assert hybrid.hybrid_available() is False


class TestWhereClause:
    def test_served_only_with_no_filters(self):
        clause, params = hybrid._where(None, None, None, None, None)
        assert clause == "t.served"
        assert params == {}

    def test_brand_filter(self):
        clause, params = hybrid._where(42, None, None, None, None)
        assert "p.brand_id = :brand_id" in clause
        assert params["brand_id"] == 42

    def test_max_price_filter(self):
        clause, params = hybrid._where(None, 500, None, None, None)
        assert "p.price <= :max_price" in clause
        assert params["max_price"] == 500

    def test_min_price_filter(self):
        clause, params = hybrid._where(None, None, 100, None, None)
        assert "p.price >= :min_price" in clause
        assert params["min_price"] == 100

    def test_min_rating_filter(self):
        clause, params = hybrid._where(None, None, None, 4.0, None)
        assert "p.rating >= :min_rating" in clause
        assert params["min_rating"] == 4.0

    def test_keyword_filter_wraps_in_percent(self):
        clause, params = hybrid._where(None, None, None, None, ["wireless"])
        assert "p.name ILIKE :kw0" in clause
        assert params["kw0"] == "%wireless%"

    def test_multiple_keywords_get_indexed_params(self):
        clause, params = hybrid._where(None, None, None, None, ["wireless", "noise"])
        assert "p.name ILIKE :kw0" in clause and "p.name ILIKE :kw1" in clause
        assert params["kw0"] == "%wireless%" and params["kw1"] == "%noise%"

    def test_all_filters_combined(self):
        clause, params = hybrid._where(5, 999, 100, 4.0, ["gaming"])
        for fragment in ["p.brand_id", "p.price <=", "p.price >=", "p.rating >=", "ILIKE :kw0"]:
            assert fragment in clause
        assert len(params) == 5

    def test_empty_keywords_list_adds_no_clauses(self):
        clause, params = hybrid._where(None, None, None, None, [])
        assert clause == "t.served"
        assert params == {}


class TestQueryVector:
    def setup_method(self):
        hybrid._query_vector.cache_clear()

    def teardown_method(self):
        hybrid._query_vector.cache_clear()

    def test_delegates_to_recorded_vector(self):
        with patch("app.core.llm.recorded_vector", return_value="[0.1,0.2]") as mock_rv:
            result = hybrid._query_vector("test query")
        assert result == "[0.1,0.2]"
        mock_rv.assert_called_once()

    def test_caches_result_on_repeated_calls(self):
        with patch("app.core.llm.recorded_vector", return_value="[0.3,0.4]") as mock_rv:
            r1 = hybrid._query_vector("repeated query")
            r2 = hybrid._query_vector("repeated query")
        assert r1 == r2 == "[0.3,0.4]"
        assert mock_rv.call_count == 1


class TestHybridSearchUnit:
    def setup_method(self):
        hybrid._ready = False
        hybrid._query_vector.cache_clear()

    def teardown_method(self):
        hybrid._ready = False
        hybrid._query_vector.cache_clear()

    def test_returns_empty_list_when_brand_not_found(self):
        with patch("app.search.hybrid.get_catalog") as mock_catalog:
            mock_catalog.return_value.resolve_brand.return_value = None
            result = hybrid.hybrid_search(brand="UnknownBrand")
        assert result == []

    def test_returns_empty_when_all_candidate_lists_empty(self):
        mock_db = MagicMock()
        mock_db.execute.return_value.scalars.return_value.all.return_value = []
        with patch.object(hybrid, "SessionLocal", return_value=mock_db):
            result = hybrid.hybrid_search()
        assert result == []

    def test_always_rolls_back_and_closes_on_exception(self):
        mock_db = MagicMock()
        mock_db.execute.side_effect = Exception("db error")
        with patch.object(hybrid, "SessionLocal", return_value=mock_db):
            with pytest.raises(Exception, match="db error"):
                hybrid.hybrid_search(query="headphones")
        mock_db.rollback.assert_called_once()
        mock_db.close.assert_called_once()

    def test_vector_and_text_queries_fire_for_non_empty_query(self):
        mock_db = MagicMock()
        mock_db.execute.return_value.scalars.return_value.all.return_value = []
        with (
            patch.object(hybrid, "SessionLocal", return_value=mock_db),
            patch.object(hybrid, "_query_vector", return_value="[0.1,0.2]"),
        ):
            hybrid.hybrid_search(query="headphones")
        assert mock_db.execute.call_count >= 3

    def test_category_param_added_when_no_product_type(self):
        mock_db = MagicMock()
        mock_db.execute.return_value.scalars.return_value.all.return_value = []
        with (
            patch.object(hybrid, "SessionLocal", return_value=mock_db),
            patch.object(hybrid, "_query_vector", return_value="[0.1,0.2]"),
        ):
            hybrid.hybrid_search(query="heater", category="appliances")
        all_params = [c.args[1] for c in mock_db.execute.call_args_list if len(c.args) > 1]
        assert any("category" in p for p in all_params)

    def test_full_pipeline_returns_product_dicts(self):
        mock_db = MagicMock()
        vec_res = MagicMock()
        vec_res.scalars.return_value.all.return_value = [1, 2]
        txt_res = MagicMock()
        txt_res.scalars.return_value.all.return_value = [2, 3]
        join_res = MagicMock()
        join_res.all.return_value = [(1, "headphones", "Sony"), (2, "headphones", None)]
        mock_db.execute.side_effect = [MagicMock(), vec_res, txt_res, join_res]

        mock_p1 = MagicMock()
        mock_p1.id = 1
        mock_p1.attributes = {}
        mock_p2 = MagicMock()
        mock_p2.id = 2
        mock_p2.attributes = {}
        mock_db.query.return_value.filter.return_value.all.return_value = [mock_p1, mock_p2]

        with (
            patch.object(hybrid, "SessionLocal", return_value=mock_db),
            patch.object(hybrid, "_query_vector", return_value="[0.1,0.2]"),
            patch("app.tools.product_tools.product_dict", side_effect=lambda p, t, b: {"product_id": p.id, "type": t}),
        ):
            results = hybrid.hybrid_search(query="headphones", limit=10)

        assert len(results) == 2
        assert all(r["type"] == "headphones" for r in results)

    def test_type_query_fires_when_product_type_given(self):
        mock_db = MagicMock()
        type_res = MagicMock()
        type_res.all.return_value = [(1, {}), (2, {})]
        join_res = MagicMock()
        join_res.all.return_value = [(1, "tv", None), (2, "tv", None)]
        mock_db.execute.side_effect = [MagicMock(), type_res, join_res]

        mock_p1 = MagicMock()
        mock_p1.id = 1
        mock_p1.attributes = {}
        mock_p2 = MagicMock()
        mock_p2.id = 2
        mock_p2.attributes = {}
        mock_db.query.return_value.filter.return_value.all.return_value = [mock_p1, mock_p2]

        with (
            patch.object(hybrid, "SessionLocal", return_value=mock_db),
            patch("app.tools.product_tools.product_dict", side_effect=lambda p, t, b: {"product_id": p.id, "type": t}),
        ):
            results = hybrid.hybrid_search(product_type="tv", limit=5)

        assert len(results) == 2
        assert all(r["type"] == "tv" for r in results)


class TestCatalogMatchUnit:
    def setup_method(self):
        hybrid._ready = False
        hybrid._query_vector.cache_clear()

    def teardown_method(self):
        hybrid._ready = False
        hybrid._query_vector.cache_clear()

    def test_returns_none_for_empty_phrase(self):
        assert hybrid.catalog_match("") is None

    def test_returns_none_for_whitespace_phrase(self):
        assert hybrid.catalog_match("   ") is None

    def test_returns_none_when_not_available(self):
        with patch.object(hybrid, "hybrid_available", return_value=False):
            assert hybrid.catalog_match("headphones") is None

    def test_returns_none_when_no_db_result(self):
        mock_db = MagicMock()
        mock_db.execute.return_value.first.return_value = None
        with (
            patch.object(hybrid, "hybrid_available", return_value=True),
            patch.object(hybrid, "SessionLocal", return_value=mock_db),
            patch.object(hybrid, "_query_vector", return_value="[0.1,0.2]"),
        ):
            result = hybrid.catalog_match("sofa")
        assert result is None

    def test_returns_match_dict_using_kind(self):
        mock_db = MagicMock()
        mock_db.execute.return_value.first.return_value = ("lint remover", "fabric shaver", 0.87)
        with (
            patch.object(hybrid, "hybrid_available", return_value=True),
            patch.object(hybrid, "SessionLocal", return_value=mock_db),
            patch.object(hybrid, "_query_vector", return_value="[0.1,0.2]"),
        ):
            result = hybrid.catalog_match("remove fuzz")
        assert result == {"type": "lint remover", "word": "fabric shaver", "similarity": 0.87}

    def test_falls_back_to_type_name_when_kind_is_other(self):
        mock_db = MagicMock()
        mock_db.execute.return_value.first.return_value = ("headphones", "other", 0.75)
        with (
            patch.object(hybrid, "hybrid_available", return_value=True),
            patch.object(hybrid, "SessionLocal", return_value=mock_db),
            patch.object(hybrid, "_query_vector", return_value="[0.1,0.2]"),
        ):
            result = hybrid.catalog_match("earpods")
        assert result["word"] == "headphones"

    def test_falls_back_to_type_name_when_kind_is_none(self):
        mock_db = MagicMock()
        mock_db.execute.return_value.first.return_value = ("headphones", None, 0.80)
        with (
            patch.object(hybrid, "hybrid_available", return_value=True),
            patch.object(hybrid, "SessionLocal", return_value=mock_db),
            patch.object(hybrid, "_query_vector", return_value="[0.1,0.2]"),
        ):
            result = hybrid.catalog_match("buds")
        assert result["word"] == "headphones"

    def test_always_closes_db(self):
        mock_db = MagicMock()
        mock_db.execute.return_value.first.side_effect = Exception("db error")
        with (
            patch.object(hybrid, "hybrid_available", return_value=True),
            patch.object(hybrid, "SessionLocal", return_value=mock_db),
            patch.object(hybrid, "_query_vector", return_value="[0.1,0.2]"),
        ):
            with pytest.raises(Exception):
                hybrid.catalog_match("headphones")
        mock_db.close.assert_called_once()


class TestRankerAfterWidening:
    def _rank(self, ranking, relaxed):
        candidates = [
            {"product_id": "H1", "name": "4-Port USB Hub", "type": "adapter", "price": 500, "rating": 4.2},
            {"product_id": "C1", "name": "USB Cable", "type": "cable", "price": 200, "rating": 4.5},
        ]
        state = ProductState(
            search_results=candidates, preferences={"product": "usb hub"}, relaxed_filters=relaxed, user_message="x"
        )
        with patch.object(pr, "call_llm", return_value=ranking):
            return pa.rank_products(state)["ranked_products"]

    def test_requested_type_is_shown_when_the_ranker_rejects_a_widened_search(self):
        shown = self._rank(pa.Ranking(same_kind=[], exact=[]), ["attributes"])
        assert [p["product_id"] for p in shown] == ["H1"] and shown[0]["llm_tier"] == 1

    def test_ranker_rejection_stands_when_nothing_was_widened(self):
        assert self._rank(pa.Ranking(same_kind=[], exact=[]), []) == []


def test_a_need_with_no_product_word_is_searched_when_the_catalog_has_it(hybrid_on):
    close = {"type": "lint remover", "word": "lint remover", "similarity": 0.76}
    result = _extract("remove fuzz balls from my sweaters", {}, [None, close])
    assert result["preferences"]["product"] == "lint remover" and result["not_carried"] is None


def test_greeting_with_no_close_product_still_asks(hybrid_on):
    far = {"type": "tv", "word": "tv", "similarity": 0.55}
    result = _extract("hello there", {}, [None, far])
    assert not result["preferences"].get("product")
