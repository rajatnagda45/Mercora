"""Order agent: deterministic lookup (owner-only) and status replies."""

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

import app.agents.order_agent as oa
from app.core import clock as _clock

ORDERS = [
    {"order_id": "ORD-2004", "product_name": "Croma 500W Mixer Grinder", "status": "delivered"},
    {"order_id": "ORD-2003", "product_name": "Fire-Boltt Phoenix Smartwatch", "status": "shipped"},
]


def _order(status, **extra):
    return {
        "order_id": "ORD-1",
        "product_name": "Mixer",
        "status": status,
        "carrier": None,
        "tracking_id": None,
        **extra,
    }


class TestFindOrder:
    def test_lookup_is_scoped_to_the_user(self):
        with patch.object(oa, "fetch_user_orders", return_value=ORDERS), patch.object(
            oa, "fetch_order_from_db", return_value=None
        ) as fetch:
            out = oa.find_order({"user_id": "demo-user-1", "order_id": "ORD-9901"})
        fetch.assert_called_once_with("ORD-9901", "demo-user-1")
        assert out["order_data"] is None
        assert oa.route_after_find(out) == "not_found"

    def test_single_order_is_used_when_none_named(self):
        with patch.object(oa, "fetch_user_orders", return_value=ORDERS[:1]), patch.object(
            oa, "fetch_order_from_db", return_value=_order("delivered")
        ):
            out = oa.find_order({"user_id": "u1", "order_id": None})
        assert out["order_id"] == "ORD-2004"
        assert oa.route_after_find(out) == "status"

    def test_several_orders_and_none_named_lists_them(self):
        with patch.object(oa, "fetch_user_orders", return_value=ORDERS):
            out = oa.find_order({"user_id": "u1", "order_id": None})
        assert oa.route_after_find(out) == "list"

    def test_no_orders(self):
        with patch.object(oa, "fetch_user_orders", return_value=[]):
            out = oa.find_order({"user_id": "u1", "order_id": None})
        assert oa.route_after_find(out) == "no_orders"


class TestReplies:
    def test_list(self):
        text = oa.list_orders({"user_orders": ORDERS})["final_response"]
        assert "ORD-2004" in text and "ORD-2003" in text and "Please provide the order ID" in text

    def test_list_footer_when_more_than_five(self):
        many = [dict(ORDERS[0], order_id=f"ORD-{i}") for i in range(7)]
        assert "showing 5 most recent of 7 orders" in oa.list_orders({"user_orders": many})["final_response"]

    def test_not_found_lists_own_orders(self):
        text = oa.respond_not_found({"order_id": "ORD-7777", "user_orders": ORDERS})["final_response"]
        assert "couldn't find order **ORD-7777**" in text and "1. **ORD-2004**" in text

    def test_not_found_without_orders(self):
        assert "double-check" in oa.respond_not_found({"order_id": "ORD-7777", "user_orders": []})["final_response"]

    def test_no_orders(self):
        assert "couldn't find any orders" in oa.respond_no_orders({})["final_response"]


class TestOrderStatus:
    @pytest.mark.parametrize(
        "status,phrase",
        [
            ("delivered", "was delivered"),
            ("shipped", "has shipped"),
            ("out_for_delivery", "is out for delivery"),
            ("processing", "being prepared"),
            ("cancelled", "was cancelled"),
            ("lost", "has status: lost"),
        ],
    )
    def test_each_status(self, status, phrase):
        with patch.object(oa, "fetch_tracking_info", return_value=None):
            assert phrase in oa.order_status({"order_data": _order(status)})["final_response"]

    def test_shipped_with_carrier_and_live_tracking(self, monkeypatch):
        frozen = datetime(2026, 1, 1, tzinfo=timezone.utc)  # so "2026-06-06" formats as "6 Jun"
        monkeypatch.setattr(_clock, "_now", lambda: frozen)
        live = {"status": "In Transit", "current_location": "Mumbai Hub", "estimated_delivery": "2026-06-06"}
        order = _order("shipped", carrier="DTDC", tracking_id="TRK-1")
        with patch.object(oa, "fetch_tracking_info", return_value=live) as track:
            out = oa.order_status({"order_data": order})
        track.assert_called_once_with("TRK-1")
        text = out["final_response"]
        assert "with DTDC" in text and "In Transit at Mumbai Hub" in text
        assert "6 Jun" in text and "Tracking ID: TRK-1" in text

    def test_delivered_with_date_includes_return_window(self, monkeypatch):
        frozen = datetime(2026, 12, 2, tzinfo=timezone.utc)
        monkeypatch.setattr(_clock, "_now", lambda: frozen)
        delivered = (frozen - timedelta(days=7)).isoformat()
        out = oa.order_status({"order_data": _order("delivered", delivered_at=delivered)})
        text = out["final_response"]
        assert "was delivered on 25 Nov" in text
        # Return window: 30 - 7 = 23 days left
        assert "23 days left" in text

    def test_delivered_expired_window(self, monkeypatch):
        frozen = datetime(2026, 12, 2, tzinfo=timezone.utc)
        monkeypatch.setattr(_clock, "_now", lambda: frozen)
        delivered = (frozen - timedelta(days=35)).isoformat()
        text = oa.order_status({"order_data": _order("delivered", delivered_at=delivered)})["final_response"]
        assert "return window" in text and "closed" in text

    def test_processing_includes_cancel_note(self):
        with patch.object(oa, "fetch_tracking_info", return_value=None):
            text = oa.order_status({"order_data": _order("processing")})["final_response"]
        assert "can still be cancelled" in text

    def test_in_transit_late_flag(self, monkeypatch):
        frozen = datetime(2026, 12, 5, tzinfo=timezone.utc)
        monkeypatch.setattr(_clock, "_now", lambda: frozen)
        past = (frozen - timedelta(days=2)).isoformat()
        order = _order("in transit", expected_at=past, carrier="FakeExpress", tracking_id=None)
        with patch.object(oa, "fetch_tracking_info", return_value=None):
            text = oa.order_status({"order_data": order})["final_response"]
        assert "running late" in text

    def test_in_transit_with_expected_at_uses_it_over_carrier(self, monkeypatch):
        """order's expected_at takes priority over carrier estimated_delivery."""
        frozen = datetime(2026, 12, 2, tzinfo=timezone.utc)
        monkeypatch.setattr(_clock, "_now", lambda: frozen)
        future = (frozen + timedelta(days=4)).isoformat()
        order = _order("shipped", expected_at=future, carrier="X", tracking_id="TRK-X")
        live = {"status": "In Transit", "current_location": "Hub", "estimated_delivery": "2026-06-06"}
        with patch.object(oa, "fetch_tracking_info", return_value=live):
            text = oa.order_status({"order_data": order})["final_response"]
        # 6 Jun is the carrier date; order expected_at is "6 Dec" — only the order date should appear
        assert "6 Dec" in text
        assert "6 Jun" not in text


def test_graph_end_to_end():
    with patch.object(oa, "fetch_user_orders", return_value=ORDERS), patch.object(
        oa, "fetch_order_from_db", return_value=dict(ORDERS[0], carrier="BlueDart", tracking_id="TRK-2004")
    ), patch.object(oa, "fetch_tracking_info", return_value=None):
        out = oa.order_agent_graph.invoke({"user_id": "demo-user-1", "order_id": "ORD-2004"})
    # neutral: no "Good news!", includes policy line
    assert out["final_response"].startswith("**Croma 500W Mixer Grinder** (order ORD-2004) was delivered.")
