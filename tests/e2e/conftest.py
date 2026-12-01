"""Shared fixtures for Playwright e2e tests.

Starts a live uvicorn server on a free port for the duration of the session.
Marked integration so they are excluded from the standard `pytest -m "not integration"` run.
"""

import os
import secrets
import threading
import time

import pytest
import uvicorn

CHAT_URL = None


class _Server(threading.Thread):
    def __init__(self, app, host, port):
        super().__init__(daemon=True)
        self.config = uvicorn.Config(app, host=host, port=port, log_level="error")
        self.server = uvicorn.Server(self.config)

    def run(self):
        self.server.run()

    def stop(self):
        self.server.should_exit = True


@pytest.fixture(scope="session")
def live_server():
    """Start the FastAPI app on a random free port and return its base URL."""
    os.environ.setdefault("DATABASE_URL", "sqlite:///./test.db")
    os.environ.setdefault("GROQ_API_KEY", "ci-mock-key")
    os.environ.setdefault("LANGCHAIN_TRACING_V2", "false")
    os.environ.setdefault("JWT_SECRET_KEY", "ci-" + secrets.token_hex(16))

    from app.main import app  # noqa: PLC0415

    port = 18765
    server = _Server(app, "127.0.0.1", port)
    server.start()
    # wait for the server to accept connections
    for _ in range(20):
        time.sleep(0.3)
        try:
            import socket

            with socket.create_connection(("127.0.0.1", port), timeout=1):
                break
        except OSError:
            pass

    base = f"http://127.0.0.1:{port}"
    yield base
    server.stop()


@pytest.fixture()
def chat_page(page, live_server):
    """Navigate to the chat page as a guest."""
    page.goto(f"{live_server}/static/chat.html")
    # wait for the module script to run and the welcome message to appear
    page.wait_for_selector(".message.assistant", timeout=5000)
    return page
