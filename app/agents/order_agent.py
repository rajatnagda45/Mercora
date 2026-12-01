"""Order status. No LLM: the router has already resolved which order the user means,
and order data must be reported exactly as stored."""

from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

from langgraph.graph import END, StateGraph

from app.agents.state import OrderInput, OrderOutput, OrderState
from app.core import clock as _clock
from app.core.logger import get_logger, get_request_id
from app.tools.order_tools import fetch_order_from_db, fetch_user_orders
from app.tools.shipment_tools import fetch_tracking_info

logger = get_logger("app.agents.order_agent")

RETURN_WINDOW_DAYS = 30
_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _parse_dt(value) -> Optional[datetime]:
    """Parse an ISO string, date-only string, or datetime to a UTC-aware datetime."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    s = str(value)
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        pass
    # Date-only "2026-06-06" → treat as noon UTC
    try:
        from datetime import date as _date

        d = _date.fromisoformat(s)
        return datetime(d.year, d.month, d.day, 12, 0, 0, tzinfo=timezone.utc)
    except ValueError:
        return None


def _fmt_date(dt: datetime) -> str:
    """Format as '5 Dec' (same year) or '5 Dec 2027' (different year)."""
    if dt is None:
        return ""
    now_year = _clock._now().year
    month = _MONTHS[dt.month - 1]
    return f"{dt.day} {month}" if dt.year == now_year else f"{dt.day} {month} {dt.year}"


def _policy_line(
    status: str, delivered_at: Optional[datetime], expected_at: Optional[datetime], now: datetime
) -> Optional[str]:
    """What can be done and until when, based on the order's status and dates."""
    if status in ("processing", "placed"):
        return "This order can still be cancelled."
    if status == "delivered":
        if delivered_at:
            deadline = delivered_at + timedelta(days=RETURN_WINDOW_DAYS)
            days_left = (deadline.date() - now.date()).days
            if days_left > 0:
                s = "s" if days_left != 1 else ""
                return f"Returns are open until {_fmt_date(deadline)} ({days_left} day{s} left)."
            elif days_left == 0:
                return "The last day to return this order is today."
            else:
                return "The 30-day return window for this order has closed."
        return "Returns are accepted within 30 days of delivery."
    if status in ("shipped", "in_transit", "out_for_delivery"):
        return "Once delivered, you have 30 days to return it."
    return None


def find_order(state: OrderState) -> dict:
    """Look the order up for this user only. With no order named, a single order is used."""
    user_id = state.get("user_id", "")
    order_id = state.get("order_id")
    orders = fetch_user_orders(user_id)
    if not order_id and len(orders) == 1:
        order_id = orders[0]["order_id"]
    order = fetch_order_from_db(order_id, user_id) if order_id else None
    logger.info(f"request_id={get_request_id()} | order lookup | order_id={order_id} | found={bool(order)}")
    return {"order_id": order_id, "order_data": order, "user_orders": orders}


def route_after_find(state: OrderState) -> Literal["status", "not_found", "no_orders", "list"]:
    if state.get("order_data"):
        return "status"
    if state.get("order_id"):
        return "not_found"
    return "list" if state.get("user_orders") else "no_orders"


def as_data(orders: list) -> list:
    """The orders a reply lists, for the page's order cards (it never parses them out of the text)."""
    return [{k: o.get(k) for k in ("order_id", "product_name", "status")} for o in orders]


def order_lines(orders: list, numbered: bool) -> str:
    shown = orders[:5]
    if numbered:
        lines = [
            f"{i}. **{o['order_id']}** — {o['product_name'][:60]} ({o['status'].title()})"
            for i, o in enumerate(shown, 1)
        ]
    else:
        lines = [f"• **{o['order_id']}** - {o['product_name']} ({o['status']})" for o in shown]
    footer = f"\n_(showing {len(shown)} most recent of {len(orders)} orders)_" if len(orders) > 5 else ""
    return "\n".join(lines) + footer


def list_orders(state: OrderState) -> dict:
    orders = state.get("user_orders") or []
    return {
        "final_response": "You have multiple orders. Which one would you like to check?\n\n"
        f"{order_lines(orders, numbered=False)}\n\nPlease provide the order ID.",
        "listed_orders": as_data(orders),
    }


def respond_no_orders(state: OrderState) -> dict:
    return {"final_response": "I couldn't find any orders on your account. Have you placed an order with us recently?"}


def respond_not_found(state: OrderState) -> dict:
    order_id = state.get("order_id")
    orders = state.get("user_orders") or []
    if not orders:
        return {
            "final_response": f"I couldn't find order **{order_id}** on your account. Please double-check the order ID."
        }
    return {
        "final_response": f"I couldn't find order **{order_id}** on your account. Here are your recent orders:\n\n"
        f"{order_lines(orders, numbered=True)}\n\nPlease reply with the order number you need help with.",
        "listed_orders": as_data(orders),
    }


def order_status(state: OrderState) -> dict:
    """Status + key date + policy, all from stored data. No model, no promises."""
    order = state.get("order_data") or {}
    status = (order.get("status") or "").lower().replace(" ", "_")
    what = f"**{order.get('product_name')}** (order {order.get('order_id')})"
    tracking_id = order.get("tracking_id")
    live = fetch_tracking_info(tracking_id) if tracking_id else None

    now = _clock._now()
    delivered_at = _parse_dt(order.get("delivered_at"))
    expected_at = _parse_dt(order.get("expected_at"))
    ordered_at = _parse_dt(order.get("ordered_at"))

    if status == "delivered":
        date_str = f" on {_fmt_date(delivered_at)}" if delivered_at else ""
        reply = f"{what} was delivered{date_str}."
    elif status in ("shipped", "in_transit", "out_for_delivery"):
        verb = "is out for delivery" if status == "out_for_delivery" else "has shipped"
        carrier = order.get("carrier")
        reply = f"{what} {verb}{' with ' + carrier if carrier else ''}."
        if live:
            details = [live.get("status"), live.get("current_location") and f"at {live['current_location']}"]
            reply += " " + " ".join(d for d in details if d) + "."
        # Expected delivery: order column first, carrier API as fallback
        exp = expected_at or _parse_dt((live or {}).get("estimated_delivery"))
        if exp:
            is_late = exp.date() < now.date()
            if is_late:
                reply += f" Expected delivery was {_fmt_date(exp)} — this may be running late."
            else:
                reply += f" Expected delivery: {_fmt_date(exp)}."
    elif status in ("processing", "placed"):
        date_str = f" on {_fmt_date(ordered_at)}" if ordered_at else ""
        reply = f"{what} was placed{date_str} and is being prepared."
    elif status in ("cancelled", "canceled"):
        reply = f"{what} was cancelled."
    else:
        reply = f"{what} has status: {order.get('status')}."

    if tracking_id and status not in ("processing", "placed", "cancelled", "canceled"):
        reply += f" Tracking ID: {tracking_id}."

    policy = _policy_line(status, delivered_at, expected_at, now)
    if policy:
        reply += f"\n\n{policy}"

    return {"final_response": reply, "tracking_data": live or {}}


def build_order_agent_graph():
    graph = StateGraph(OrderState, input_schema=OrderInput, output_schema=OrderOutput)
    graph.add_node("find_order", find_order)
    graph.add_node("order_status", order_status)
    graph.add_node("respond_not_found", respond_not_found)
    graph.add_node("respond_no_orders", respond_no_orders)
    graph.add_node("list_orders", list_orders)
    graph.set_entry_point("find_order")
    graph.add_conditional_edges(
        "find_order",
        route_after_find,
        {
            "status": "order_status",
            "not_found": "respond_not_found",
            "no_orders": "respond_no_orders",
            "list": "list_orders",
        },
    )
    for node in ("order_status", "respond_not_found", "respond_no_orders", "list_orders"):
        graph.add_edge(node, END)
    return graph.compile()


order_agent_graph = build_order_agent_graph()
