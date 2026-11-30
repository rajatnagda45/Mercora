import json
import pytest
from unittest.mock import MagicMock, patch
from fastapi.testclient import TestClient


class TestHealthEndpoint:

    def test_health_check(self, client):
        """Health endpoint returns 200"""
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json()["status"] == "ok"

    def test_health_answers_head(self, client):
        """Uptime monitors ping with HEAD; a 405 would read as the site being down"""
        assert client.head("/health").status_code == 200


class TestReadyEndpoint:
    def test_ready_returns_200_when_db_and_llm_ok(self, client):
        from app.core import llm as llm_module
        from unittest.mock import MagicMock

        with patch.object(llm_module, "_chain", return_value=[MagicMock(), MagicMock()]):
            response = client.get("/ready")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "ready"
        assert body["db"] == "ok"
        assert body["llm_models_ready"] == 2

    def test_ready_returns_503_when_db_fails(self, client):
        from sqlalchemy.exc import OperationalError
        import app.main as main_module

        session = MagicMock()
        session.execute.side_effect = OperationalError("connect", {}, Exception("refused"))
        import app.routers.health as health_module

        with patch.object(health_module, "SessionLocal", return_value=session):
            response = client.get("/ready")
        assert response.status_code == 503


class TestChatEndpoint:

    def test_chat_requires_message(self, client):
        """Chat endpoint requires message field"""
        response = client.post("/chat", json={})
        assert response.status_code == 422

    def test_chat_with_anonymous_user(self, client):
        """Chat works with anonymous user"""
        mock_result = {"final_response": "How can I help you?"}

        with patch("app.routers.chat.router_graph.invoke", return_value=mock_result):
            response = client.post(
                "/chat",
                json={"message": "Hello"},
            )
        assert response.status_code == 200
        assert "response" in response.json()

    def test_chat_returns_session_id(self, client):
        """Chat response includes session_id"""
        mock_result = {"final_response": "Hello!"}

        with patch("app.routers.chat.router_graph.invoke", return_value=mock_result):
            response = client.post(
                "/chat",
                json={"message": "Hello"},
            )
        assert "session_id" in response.json()

    def test_chat_with_user_id_header(self, client):
        """Chat works with X-User-ID header"""
        mock_result = {"final_response": "How can I help?"}

        with patch("app.routers.chat.router_graph.invoke", return_value=mock_result):
            response = client.post("/chat", json={"message": "Hello"}, headers={"x-user-id": "demo-user-1"})
        assert response.status_code == 200
        assert response.json()["user_id"] == "demo-user-1"


class TestTokenStreaming:
    """SSE /chat/stream emits token events before the final reply event."""

    def _parse_sse(self, body: str) -> list:
        """Return list of (event_name, data_dict) from an SSE body."""
        events = []
        for block in body.split("\n\n"):
            block = block.strip()
            if not block:
                continue
            name = next((line[7:] for line in block.splitlines() if line.startswith("event: ")), None)
            raw = next((line[6:] for line in block.splitlines() if line.startswith("data: ")), None)
            if name and raw:
                events.append((name, json.loads(raw)))
        return events

    def test_stream_emits_token_events_before_reply(self, client):
        from langgraph.types import PregelTask
        from unittest.mock import MagicMock

        mock_state = MagicMock()
        mock_state.values = {"final_response": "Here are some great options for you today."}
        mock_state.interrupts = []

        with (
            patch("app.routers.chat.router_graph.stream", return_value=iter([])),
            patch("app.routers.chat.router_graph.get_state", return_value=mock_state),
        ):
            resp = client.post(
                "/chat/stream",
                json={"message": "show me headphones"},
                headers={"x-user-id": "stream-test-user"},
            )
        assert resp.status_code == 200
        events = self._parse_sse(resp.text)
        names = [e[0] for e in events]
        assert "token" in names, "SSE stream must include token events"
        assert "reply" in names, "SSE stream must end with a reply event"
        # All token events must precede the reply event
        reply_idx = names.index("reply")
        for i, name in enumerate(names):
            if name == "token":
                assert i < reply_idx, "token events must come before reply"
        # Assembled token text must equal the full response
        token_text = "".join(e[1]["text"] for e in events if e[0] == "token")
        assert token_text.strip() == "Here are some great options for you today."

    def test_stream_skips_tokens_for_confirm_cancel(self, client):
        from unittest.mock import MagicMock

        interrupt_value = {"type": "confirm_cancel", "question": "Cancel ORD-2005?"}
        mock_interrupt = MagicMock()
        mock_interrupt.value = interrupt_value
        mock_state = MagicMock()
        mock_state.values = {"final_response": None}
        mock_state.interrupts = [mock_interrupt]

        with (
            patch("app.routers.chat.router_graph.stream", return_value=iter([])),
            patch("app.routers.chat.router_graph.get_state", return_value=mock_state),
        ):
            resp = client.post(
                "/chat/stream",
                json={"message": "cancel my order"},
                headers={"x-user-id": "stream-test-user"},
            )
        assert resp.status_code == 200
        events = self._parse_sse(resp.text)
        names = [e[0] for e in events]
        assert "token" not in names, "confirm_cancel must not emit token events"
        assert "reply" in names


class TestFeedbackEndpoint:
    """Feedback is stored in DB and always returns 200 (no 503 without LangSmith)."""

    def test_feedback_returns_200_without_langsmith(self, client):
        with patch("app.core.langsmith._get_langsmith_client", return_value=None):
            resp = client.post(
                "/api/feedback",
                json={"run_id": "test-run-123", "score": 1},
                headers={"x-user-id": "feedback-test-user"},
            )
        assert resp.status_code == 200
        assert resp.json()["ok"] is True

    def test_feedback_stored_in_db(self, client, test_db):
        from app.models.feedback import UserFeedback

        with patch("app.core.langsmith._get_langsmith_client", return_value=None):
            client.post(
                "/api/feedback",
                json={"run_id": "db-store-run-456", "score": -1},
                headers={"x-user-id": "feedback-test-user"},
            )
        rows = test_db.query(UserFeedback).filter(UserFeedback.run_id == "db-store-run-456").all()
        assert len(rows) == 1
        assert rows[0].score == -1

    def test_feedback_forwards_to_langsmith_when_configured(self, client):
        mock_client = MagicMock()
        with patch("app.routers.messages._get_langsmith_client", return_value=mock_client):
            client.post(
                "/api/feedback",
                json={"run_id": "ls-fwd-run-789", "score": 1},
                headers={"x-user-id": "feedback-test-user"},
            )
        mock_client.create_feedback.assert_called_once_with(run_id="ls-fwd-run-789", key="user_feedback", score=1)
