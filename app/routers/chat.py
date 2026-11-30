"""Chat endpoints: /chat (sync) and /chat/stream (SSE)."""

import json
import time
from typing import Optional

from fastapi import APIRouter, Header, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from langchain_core.tracers.context import collect_runs
from langchain_core.tracers.run_collector import RunCollectorCallbackHandler
from sqlalchemy.exc import OperationalError

from app.agents.router import router_graph
from app.core import config
from app.core.llm import ModelsUnavailable
from app.core.logger import get_logger, get_request_id
from app.core.turn import _busy, _refused, finish_turn, start_turn
from app.db.database import SessionLocal
from app.schemas.chat import ChatRequest, ChatResponse

logger = get_logger("app.main")
router = APIRouter()

# What the chat window shows while a step runs. Only these labels and the final reply are streamed,
# so streaming can't bypass a guardrail.
STEP_LABELS = {
    "classify": "Understanding your message…",
    "extract_preferences": "Working out what you're looking for…",
    "search": "Searching products…",
    "loosen": "Nothing exact yet, widening the search…",
    "rank_products": "Picking the best matches…",
    "find_order": "Checking your order…",
    "order_status": "Getting the latest tracking…",
    "open_ticket": "Creating a support ticket…",
    "notify": "Letting our support team know…",
    "cancel_order": "Cancelling your order…",
    "qa_think": "Reading the product details…",
    "qa_tools": "Looking up product facts…",
}


def _event(name: str, data: dict) -> str:
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post("/chat", response_model=ChatResponse)
def chat(
    request_obj: Request,
    chat_request: ChatRequest,
    response: Response,
    x_session_id: Optional[str] = Header(default=None),
):
    db = SessionLocal()
    turn = None
    try:
        turn = start_turn(db, request_obj, chat_request, x_session_id)
        response.headers["X-Session-ID"] = turn.session.session_id
        response.headers["X-User-ID"] = turn.user_id
        if turn.refusal:
            return _refused(db, turn)
        try:
            with collect_runs() as cb:
                graph_result = router_graph.invoke(turn.graph_input, config=turn.config)
        except ModelsUnavailable as e:
            return _busy(db, turn, e)
        run_id = str(cb.traced_runs[0].id) if cb.traced_runs else None
        logger.info(f"request_id={get_request_id()} | langsmith_run_id={run_id}")
        return finish_turn(db, turn, chat_request, graph_result, run_id)

    except HTTPException:
        db.rollback()
        raise
    except OperationalError as e:
        logger.error(f"request_id={get_request_id()} | DB_ERROR | {str(e)}")
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="We're experiencing technical difficulties. Please try again in a moment.",
        )
    except Exception as e:
        logger.error(f"request_id={get_request_id()} | ERROR | {str(e)}")
        db.rollback()
        if turn:
            from app.core.turn import _observe

            _observe(turn, "error")
        raise HTTPException(
            status_code=500,
            detail="Something went wrong on our end. Please try again.",
        )
    finally:
        db.close()


@router.post("/chat/stream")
def chat_stream(
    request_obj: Request,
    chat_request: ChatRequest,
    x_session_id: Optional[str] = Header(default=None),
):
    """Same turn as /chat, as server-sent events: `step` labels while the graph runs, then one
    `reply` event (or an `error` event)."""
    db = SessionLocal()
    try:
        turn = start_turn(db, request_obj, chat_request, x_session_id)
    except Exception:
        db.rollback()
        db.close()
        raise

    _KEEPALIVE_INTERVAL = 15.0

    def events():
        try:
            if turn.refusal:
                yield _event("reply", _refused(db, turn).model_dump())
                return
            last = None
            last_ka = time.monotonic()
            collector = RunCollectorCallbackHandler()
            run_config = {**turn.config, "callbacks": [collector]}
            for _, chunk in router_graph.stream(
                turn.graph_input, config=run_config, stream_mode="tasks", subgraphs=True
            ):
                now = time.monotonic()
                if now - last_ka >= _KEEPALIVE_INTERVAL:
                    yield ": keep-alive\n\n"
                    last_ka = now
                label = STEP_LABELS.get(chunk.get("name")) if "input" in chunk else None
                if label and label != last:
                    last = label
                    yield _event("step", {"label": label})
            run_id = str(collector.traced_runs[0].id) if collector.traced_runs else None
            state = router_graph.get_state(turn.config)
            result = {**state.values, "__interrupt__": list(state.interrupts)}
            response = finish_turn(db, turn, chat_request, result, run_id)
            reply_text = response.response or ""
            _TOKEN_CHUNK = 4
            if not response.action and len(reply_text) > 15:
                words = reply_text.split()
                for i in range(0, len(words), _TOKEN_CHUNK):
                    chunk = " ".join(words[i : i + _TOKEN_CHUNK])
                    if i + _TOKEN_CHUNK < len(words):
                        chunk += " "
                    yield _event("token", {"text": chunk})
                    if config.TOKEN_STREAM_DELAY:
                        time.sleep(config.TOKEN_STREAM_DELAY)
            yield _event("reply", response.model_dump())
        except ModelsUnavailable as e:
            yield _event("reply", _busy(db, turn, e).model_dump())
        except Exception as e:
            logger.error(f"request_id={get_request_id()} | STREAM_ERROR | {str(e)}")
            db.rollback()
            from app.core.turn import _observe

            _observe(turn, "error")
            yield _event("error", {"detail": "Something went wrong on our end. Please try again."})
        finally:
            db.close()

    headers = {"X-Session-ID": turn.session.session_id, "X-User-ID": turn.user_id, "Cache-Control": "no-cache"}
    return StreamingResponse(events(), media_type="text/event-stream", headers=headers)
