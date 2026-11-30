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
        with patch.object(main_module, "SessionLocal", return_value=session):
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

        with patch("app.main.router_graph.invoke", return_value=mock_result):
            response = client.post(
                "/chat",
                json={"message": "Hello"},
            )
        assert response.status_code == 200
        assert "response" in response.json()

    def test_chat_returns_session_id(self, client):
        """Chat response includes session_id"""
        mock_result = {"final_response": "Hello!"}

        with patch("app.main.router_graph.invoke", return_value=mock_result):
            response = client.post(
                "/chat",
                json={"message": "Hello"},
            )
        assert "session_id" in response.json()

    def test_chat_with_user_id_header(self, client):
        """Chat works with X-User-ID header"""
        mock_result = {"final_response": "How can I help?"}

        with patch("app.main.router_graph.invoke", return_value=mock_result):
            response = client.post("/chat", json={"message": "Hello"}, headers={"x-user-id": "demo-user-1"})
        assert response.status_code == 200
        assert response.json()["user_id"] == "demo-user-1"
