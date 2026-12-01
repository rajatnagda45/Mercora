"""Task 9 — state equals screen.

Tests:
- respond_unavailable clears preferences so a refused product type never leaks
- respond_unavailable sets / clears pending_question based on whether a suggestion exists
- Typed yes/no during a cancel interrupt routes to Command(resume=...)
- Typed "yes" to a pending offer triggers a search for the suggestion
- Typed "yes" with nothing pending is treated as a normal new turn
- Message.payload is stored by _store_reply and returned by /messages
- ensure_message_payload_column is idempotent
"""

import json
from unittest.mock import MagicMock, patch

import pytest

import app.agents.product_agent as pa
from app.agents.product_agent import EMPTY_PREFERENCES, respond_unavailable
from app.db.migrate_schema import ensure_message_payload_column

# ── respond_unavailable ───────────────────────────────────────────────────────


class TestRespondUnavailable:
    def _state(self, item, suggestion):
        return {
            "not_carried": {"item": item, "suggestion": suggestion},
            "preferences": {"product": item, "brand": "sony", "features": ["gaming"]},
        }

    def test_clears_preferences_with_suggestion(self):
        result = respond_unavailable(self._state("laptop", "laptop bag"))
        assert result["preferences"] == EMPTY_PREFERENCES

    def test_clears_preferences_without_suggestion(self):
        result = respond_unavailable(self._state("phone", None))
        assert result["preferences"] == EMPTY_PREFERENCES

    def test_clears_active_filters(self):
        result = respond_unavailable(self._state("laptop", "laptop bag"))
        assert result["active_filters"] == []

    def test_clears_relaxed_filters(self):
        result = respond_unavailable(self._state("laptop", "laptop bag"))
        assert result["relaxed_filters"] == []

    def test_pending_question_set_when_suggestion_exists(self):
        result = respond_unavailable(self._state("laptop", "laptop bag"))
        pq = result["pending_question"]
        assert pq is not None
        assert pq["type"] == "offer"
        assert pq["search"]["product"] == "laptop bag"
        assert "laptop bag" in pq["text"]

    def test_pending_question_none_when_no_suggestion(self):
        result = respond_unavailable(self._state("phone", None))
        assert result["pending_question"] is None

    def test_reply_includes_suggestion_offer(self):
        result = respond_unavailable(self._state("laptop", "laptop bag"))
        assert "laptop bag" in result["final_response"]
        assert "Would you like" in result["final_response"]

    def test_reply_includes_catalog_when_no_suggestion(self):
        with patch.object(pa, "CATALOG_BLURB", "TVs, Irons"):
            result = respond_unavailable(self._state("phone", None))
        assert "TVs, Irons" in result["final_response"]


# ── Typed yes/no → start_turn routing ────────────────────────────────────────


def _mock_start_turn_deps(monkeypatch, session_id="sess-1", user_id="demo-user-1"):
    """Return (mock_db, mock_request, mock_session) with common turn deps patched."""
    mock_session = MagicMock()
    mock_session.session_id = session_id
    mock_session.user_id = user_id

    mock_db = MagicMock()

    mock_request = MagicMock()
    mock_request.url.path = "/chat"
    mock_request.client.host = "127.0.0.1"

    import app.core.turn as t

    monkeypatch.setattr(t, "get_current_user_id", lambda _req: user_id)
    monkeypatch.setattr(t, "get_or_create_user", lambda db, uid: None)
    monkeypatch.setattr(t, "get_or_create_session", lambda db, sid, uid: mock_session)
    monkeypatch.setattr(t, "reset_call_counter", lambda: None)

    from app.core import limits

    monkeypatch.setattr(limits, "check_turn", lambda key: None)
    monkeypatch.setattr(limits, "caller_key", lambda uid, ip: "k")

    return mock_db, mock_request, mock_session


def _graph_state(interrupts=None, pending_question=None):
    """Build a minimal graph state mock."""
    gs = MagicMock()
    gs.interrupts = interrupts or []
    gs.values = {"pending_question": pending_question}
    return gs


class TestTypedYesNoRouting:
    def test_typed_yes_with_interrupt_becomes_resume_command(self, monkeypatch):
        from app.schemas.chat import ChatRequest
        import app.core.turn as t
        from langgraph.types import Command

        mock_db, mock_request, mock_session = _mock_start_turn_deps(monkeypatch)
        gs = _graph_state(interrupts=[MagicMock()])

        monkeypatch.setattr(t.router_graph, "get_state", lambda cfg: gs)

        turn = t.start_turn(mock_db, mock_request, ChatRequest(message="yes"), "sess-1")
        assert isinstance(turn.graph_input, Command)
        assert turn.graph_input.resume["confirm"] is True
        assert turn.graph_input.resume["user_id"] == "demo-user-1"

    def test_typed_no_with_interrupt_becomes_resume_command(self, monkeypatch):
        from app.schemas.chat import ChatRequest
        import app.core.turn as t
        from langgraph.types import Command

        mock_db, mock_request, mock_session = _mock_start_turn_deps(monkeypatch)
        gs = _graph_state(interrupts=[MagicMock()])

        monkeypatch.setattr(t.router_graph, "get_state", lambda cfg: gs)

        turn = t.start_turn(mock_db, mock_request, ChatRequest(message="no"), "sess-1")
        assert isinstance(turn.graph_input, Command)
        assert turn.graph_input.resume["confirm"] is False

    def test_typed_haan_with_interrupt_becomes_resume_true(self, monkeypatch):
        from app.schemas.chat import ChatRequest
        import app.core.turn as t
        from langgraph.types import Command

        mock_db, mock_request, mock_session = _mock_start_turn_deps(monkeypatch)
        gs = _graph_state(interrupts=[MagicMock()])

        monkeypatch.setattr(t.router_graph, "get_state", lambda cfg: gs)

        turn = t.start_turn(mock_db, mock_request, ChatRequest(message="haan"), "sess-1")
        assert isinstance(turn.graph_input, Command)
        assert turn.graph_input.resume["confirm"] is True

    def test_typed_yes_to_pending_offer_uses_suggestion(self, monkeypatch):
        from app.schemas.chat import ChatRequest
        import app.core.turn as t
        from app.agents.router import new_turn as _new_turn

        mock_db, mock_request, mock_session = _mock_start_turn_deps(monkeypatch)
        pq = {"type": "offer", "search": {"product": "laptop bag"}, "text": "Would you like to see laptop bags?"}
        gs = _graph_state(interrupts=[], pending_question=pq)

        monkeypatch.setattr(t.router_graph, "get_state", lambda cfg: gs)
        monkeypatch.setattr(t, "load_conversation_history", lambda db, sid: [])

        turn = t.start_turn(mock_db, mock_request, ChatRequest(message="yes"), "sess-1")
        # Must be a dict (new_turn output), not a Command
        assert isinstance(turn.graph_input, dict)
        assert turn.graph_input["user_message"] == "laptop bag"

    def test_typed_yes_no_pending_no_interrupt_is_normal_turn(self, monkeypatch):
        from app.schemas.chat import ChatRequest
        import app.core.turn as t

        mock_db, mock_request, mock_session = _mock_start_turn_deps(monkeypatch)
        gs = _graph_state(interrupts=[], pending_question=None)

        monkeypatch.setattr(t.router_graph, "get_state", lambda cfg: gs)
        monkeypatch.setattr(t, "load_conversation_history", lambda db, sid: [])

        turn = t.start_turn(mock_db, mock_request, ChatRequest(message="yes"), "sess-1")
        # Treated as a normal turn — user_message is the literal "yes"
        assert isinstance(turn.graph_input, dict)
        assert turn.graph_input["user_message"] == "yes"

    def test_regular_message_never_checks_graph_state(self, monkeypatch):
        from app.schemas.chat import ChatRequest
        import app.core.turn as t

        mock_db, mock_request, mock_session = _mock_start_turn_deps(monkeypatch)
        get_state_called = []

        def _get_state(cfg):
            get_state_called.append(1)
            return _graph_state()

        monkeypatch.setattr(t.router_graph, "get_state", _get_state)
        monkeypatch.setattr(t, "load_conversation_history", lambda db, sid: [])

        t.start_turn(mock_db, mock_request, ChatRequest(message="show me a TV"), "sess-1")
        assert get_state_called == [], "get_state should not be called for a non-yes/no message"


# ── Message payload storage ───────────────────────────────────────────────────


class TestMessagePayload:
    def test_store_reply_stores_payload_as_json(self, test_db):
        from app.core.turn import _store_reply
        from app.models.message import Message
        from app.models.session import Session

        session = Session(session_id="payload-t1", user_id="u-payload-1")
        test_db.add(session)
        test_db.commit()

        products = [{"product_id": "P1", "title": "Iron"}]
        _store_reply(
            test_db,
            session,
            "Here are some options.",
            payload={
                "active_filters": [{"field": "brand", "value": "philips"}],
                "products": products,
                "orders": None,
                "action": None,
            },
        )

        msg = test_db.query(Message).filter(Message.session_id == "payload-t1").first()
        assert msg is not None
        parsed = json.loads(msg.payload)
        assert parsed["products"] == products
        assert parsed["active_filters"][0]["value"] == "philips"

    def test_store_reply_without_payload_stores_null(self, test_db):
        from app.core.turn import _store_reply
        from app.models.message import Message
        from app.models.session import Session

        session = Session(session_id="payload-t2", user_id="u-payload-2")
        test_db.add(session)
        test_db.commit()

        _store_reply(test_db, session, "Hi!")

        msg = test_db.query(Message).filter(Message.session_id == "payload-t2").first()
        assert msg.payload is None

    def test_messages_endpoint_returns_payload(self, client, test_db):
        from app.models.message import Message
        from app.models.session import Session

        session = Session(session_id="payload-t3", user_id="u-payload-3")
        test_db.add(session)
        products = [{"product_id": "P2", "title": "Kettle"}]
        msg = Message(
            session_id="payload-t3",
            role="assistant",
            content="Here are results.",
            payload=json.dumps({"products": products, "active_filters": [], "orders": None, "action": None}),
        )
        test_db.add(msg)
        test_db.commit()

        r = client.get("/messages/payload-t3", headers={"x-user-id": "u-payload-3"})
        assert r.status_code == 200
        messages = r.json()["messages"]
        assistant_msgs = [m for m in messages if m["role"] == "assistant"]
        assert len(assistant_msgs) == 1
        assert assistant_msgs[0]["payload"]["products"] == products

    def test_messages_endpoint_returns_null_payload_for_old_messages(self, client, test_db):
        from app.models.message import Message
        from app.models.session import Session

        session = Session(session_id="payload-t4", user_id="u-payload-4")
        test_db.add(session)
        msg = Message(session_id="payload-t4", role="assistant", content="Old reply.", payload=None)
        test_db.add(msg)
        test_db.commit()

        r = client.get("/messages/payload-t4", headers={"x-user-id": "u-payload-4"})
        assert r.status_code == 200
        messages = r.json()["messages"]
        assert messages[0]["payload"] is None


# ── ensure_message_payload_column idempotency ────────────────────────────────


class TestEnsurePayloadColumn:
    def test_runs_twice_without_error(self, test_db):
        """Column already exists on the test DB; calling it again must not raise."""
        ensure_message_payload_column()
        ensure_message_payload_column()
