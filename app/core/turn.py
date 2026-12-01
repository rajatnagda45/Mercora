"""Per-request turn lifecycle: start, finish, refusal, busy reply."""

import json
import threading
import time
from dataclasses import dataclass, field
from typing import Optional

from fastapi import Request
from langgraph.types import Command

from app.agents.router import new_turn, router_graph
from app.core import limits
from app.core.langsmith import _submit_turn_feedback
from app.core.logger import get_logger, get_request_id
from app.core.metrics import chat_turn_seconds, chat_turns_total
from app.core.sanitize import sanitize_user_input
from app.core.users import (
    get_current_user_id,
    get_or_create_session,
    get_or_create_user,
    load_conversation_history,
)
from app.core.llm import reset_call_counter
from app.models.message import Message
from app.models.session import Session
from app.schemas.chat import ChatRequest, ChatResponse

logger = get_logger("app.main")

CARD_FIELDS = ("product_id", "title", "brand", "price", "rating", "image", "link")
BUSY_REPLY = "I'm getting a lot of questions right now and couldn't answer this one. " "Please try again in a minute."

# Closed word lists for detecting a typed yes/no answer to a pending question or cancel interrupt.
_YES_WORDS = frozenset({"yes", "y", "haan", "yeah", "yep", "confirm"})
_NO_WORDS = frozenset({"no", "n", "nahi", "nope"})


@dataclass
class Turn:
    """One chat turn, ready to run: who, which conversation, and the graph input (or why not)."""

    user_id: str
    session: Session
    config: dict
    graph_input: object = None
    refusal: Optional[str] = None
    endpoint: str = "/chat"
    started: float = field(default_factory=time.perf_counter)


def _observe(turn: Turn, outcome: str) -> None:
    """Count how the turn ended and time it (Grafana turn panels)."""
    chat_turns_total.labels(endpoint=turn.endpoint, outcome=outcome).inc()
    chat_turn_seconds.labels(endpoint=turn.endpoint).observe(time.perf_counter() - turn.started)


def check_resume(session: Session, user_id: str, thread: dict) -> Optional[str]:
    """A Yes/No answer resumes the paused graph only for the signed-in owner of the conversation,
    and only while a question is actually waiting. Returns the reason to refuse, or None."""
    if user_id.startswith("anon-") or session.user_id != user_id:
        logger.warning(f"request_id={get_request_id()} | resume refused: not this user's conversation")
        return "Please sign in to the account this conversation belongs to."
    if not router_graph.get_state(thread).interrupts:
        return "There's nothing waiting for your confirmation. What would you like to do?"
    return None


def _store_reply(db, session: Session, text: str, run_id=None, payload: dict = None) -> None:
    payload_str = json.dumps(payload) if payload else None
    db.add(
        Message(
            session_id=session.session_id,
            role="assistant",
            content=text,
            langsmith_run_id=run_id,
            payload=payload_str,
        )
    )
    db.commit()
    logger.info(f"request_id={get_request_id()} | Assistant message stored")


def start_turn(db, request_obj: Request, chat_request: ChatRequest, x_session_id: Optional[str]) -> Turn:
    """Shared by /chat and /chat/stream: user, session, stored user message, and the graph input."""
    reset_call_counter()
    chat_request.message = sanitize_user_input(chat_request.message)
    user_id = get_current_user_id(request_obj)
    logger.info(f"request_id={get_request_id()} | user_id={user_id} | message={chat_request.message}")
    get_or_create_user(db, user_id)
    session = get_or_create_session(db, x_session_id or chat_request.session_id, user_id)
    db.add(Message(session_id=session.session_id, role="user", content=chat_request.message))
    db.commit()
    logger.info(f"request_id={get_request_id()} | User message stored | session_id={session.session_id}")

    thread = {"configurable": {"thread_id": session.session_id}}
    config = {
        **thread,
        "tags": [f"user:{user_id}", f"session:{session.session_id}"],
        "metadata": {
            "user_id": user_id,
            "session_id": session.session_id,
            "request_id": get_request_id(),
            "thread_id": session.session_id,
        },
        "run_name": f"chat_request_{get_request_id()[:8]}",
    }
    turn = Turn(user_id=user_id, session=session, config=config, endpoint=request_obj.url.path)
    client_ip = request_obj.client.host if request_obj.client else None
    turn.refusal = limits.check_turn(limits.caller_key(user_id, client_ip))
    if turn.refusal:
        return turn
    if chat_request.confirm is None:
        word = chat_request.message.strip().lower()
        is_yes = word in _YES_WORDS
        is_no = word in _NO_WORDS
        if is_yes or is_no:
            graph_state = router_graph.get_state(thread)
            if graph_state.interrupts:
                # Typed yes/no during a cancel interrupt → same owner check as the button
                turn.refusal = check_resume(session, user_id, thread)
                if not turn.refusal:
                    turn.graph_input = Command(resume={"confirm": is_yes, "user_id": user_id})
                return turn
            pending_q = graph_state.values.get("pending_question") or {}
            if is_yes and pending_q.get("type") == "offer":
                # "yes" to an unavailable-product offer → search for the suggestion
                suggestion = (pending_q.get("search") or {}).get("product") or ""
                history = load_conversation_history(db, session.session_id)
                turn.graph_input = new_turn(suggestion, user_id, session.session_id, history)
                return turn
        history = load_conversation_history(db, session.session_id)
        turn.graph_input = new_turn(
            chat_request.message, user_id, session.session_id, history, filter_edit=chat_request.remove_filter
        )
    else:
        turn.refusal = check_resume(session, user_id, thread)
        if not turn.refusal:
            turn.graph_input = Command(resume={"confirm": chat_request.confirm, "user_id": user_id})
    return turn


def finish_turn(db, turn: Turn, chat_request: ChatRequest, graph_result: dict, run_id=None) -> ChatResponse:
    """Shared by /chat and /chat/stream: the reply (or paused question), stored and returned."""
    paused = graph_result.get("__interrupt__") or []
    action = paused[0].value if paused else None
    text = (action or {}).get("question") or graph_result.get("final_response") or "Something went wrong."
    from app.core.llm import _llm_calls_this_request

    llm_calls = _llm_calls_this_request.get(None) or []
    logger.info(
        f"request_id={get_request_id()} | Graph completed | final_response_preview={text[:80]}"
        f" | llm_calls={len(llm_calls)} | calls={llm_calls}"
    )
    if run_id:
        threading.Thread(target=_submit_turn_feedback, args=(run_id, chat_request.message, text), daemon=True).start()
    products = product_cards(graph_result) if not action else None
    orders = graph_result.get("listed_orders") if not action else None
    active_filters = graph_result.get("active_filters")
    payload = {
        "active_filters": active_filters,
        "products": products,
        "orders": orders,
        "action": action,
    }
    _store_reply(db, turn.session, text, run_id, payload=payload)
    _observe(turn, "answered")
    return ChatResponse(
        session_id=turn.session.session_id,
        user_id=turn.user_id,
        response=text,
        action=action,
        run_id=run_id,
        active_filters=active_filters,
        products=products,
        orders=orders,
    )


def product_cards(graph_result: dict) -> Optional[list]:
    """The products the reply lists (its top 3), with what a card needs."""
    shown = (graph_result.get("ranked_products") or [])[:3]
    return [{k: p.get(k) for k in CARD_FIELDS} for p in shown] or None


def _refused(db, turn: Turn, outcome: str = "") -> ChatResponse:
    _store_reply(db, turn.session, turn.refusal)
    limited = turn.refusal in (limits.RATE_LIMITED, limits.DAILY_LIMIT)
    _observe(turn, outcome or ("limited" if limited else "refused"))
    return ChatResponse(session_id=turn.session.session_id, user_id=turn.user_id, response=turn.refusal)


def _busy(db, turn: Turn, error: Exception) -> ChatResponse:
    """Every model in the fallback chain failed: a normal reply, never an error page."""
    logger.error(f"request_id={get_request_id()} | MODELS_UNAVAILABLE | {error} | cause={error.__cause__!r}"[:500])
    db.rollback()
    turn.refusal = BUSY_REPLY
    return _refused(db, turn, "busy")
