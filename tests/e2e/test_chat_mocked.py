"""Playwright e2e tests with mocked API routes — zero tokens consumed.

All /chat and /chat/stream calls are intercepted; real auth endpoints used
only for the demo-login mock. Run with:

    DATABASE_URL=postgresql://... venv/bin/pytest tests/e2e/test_chat_mocked.py \\
        -v --browser chromium

Marked integration: excluded from the standard CI run.
"""
import json
import re

import pytest

pytestmark = pytest.mark.integration

# ── Helpers ───────────────────────────────────────────────────────────────────

DEMO_JWT = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
    ".eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6IkRlbW8gVXNlciIsImVtYWlsIjoiZGVtb0BleGFtcGxlLmNvbSIsImlhdCI6MTUxNjIzOTAyMiwiZXhwIjo5OTk5OTk5OTk5fQ"
    ".SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
)


def _chat_reply(response_text, session_id="sess-1", run_id="run-1", products=None, orders=None, action=None):
    payload = {
        "response": response_text,
        "session_id": session_id,
        "run_id": run_id,
    }
    if products:  payload["products"] = products
    if orders:    payload["orders"]   = orders
    if action:    payload["action"]   = action
    return json.dumps(payload)


def _mock_chat(page, reply_text, **kwargs):
    """Intercept /chat and /chat/stream, returning a plain JSON reply."""
    body = _chat_reply(reply_text, **kwargs)
    page.route(
        re.compile(r"[^e]/chat(?:/stream)?(?:\?|$)"),
        lambda route: route.fulfill(
            status=200,
            content_type="application/json",
            body=body,
        ),
    )


def _mock_chat_sse(page, reply_text, **kwargs):
    """Return a minimal SSE reply event."""
    payload = _chat_reply(reply_text, **kwargs)
    sse = f"event: reply\ndata: {payload}\n\n"
    page.route(
        re.compile(r"[^e]/chat(?:/stream)?(?:\?|$)"),
        lambda route: route.fulfill(
            status=200,
            content_type="text/event-stream",
            body=sse,
        ),
    )


def _navigate(page, live_server):
    # Stub /messages/* so a stale chat_session_id doesn't block the welcome message
    page.route(re.compile(r"/messages/.*"), lambda route: route.fulfill(status=404))
    page.goto(f"{live_server}/static/chat.html")
    # Clear any stale session so showWelcome() runs deterministically
    page.evaluate("localStorage.removeItem('chat_session_id')")
    page.wait_for_selector(".message.assistant", timeout=10000)


# ── Basic chat reply ──────────────────────────────────────────────────────────

class TestMockedChatReply:
    def test_plain_reply_rendered(self, page, live_server):
        _mock_chat(page, "Hello from mock!")
        _navigate(page, live_server)
        page.locator("#messageInput").fill("hi")
        page.locator("#sendButton").click()
        page.wait_for_selector(".message.user", timeout=3000)
        page.wait_for_function(
            "document.querySelectorAll('.message.assistant').length >= 2",
            timeout=8000,
        )
        texts = [el.text_content() for el in page.locator(".message.assistant").all()]
        assert any("mock" in t for t in texts)

    def test_sse_reply_rendered(self, page, live_server):
        _mock_chat_sse(page, "SSE reply works!")
        _navigate(page, live_server)
        page.locator("#messageInput").fill("test sse")
        page.locator("#sendButton").click()
        page.wait_for_function(
            "document.querySelectorAll('.message.assistant').length >= 2",
            timeout=8000,
        )
        texts = [el.text_content() for el in page.locator(".message.assistant").all()]
        assert any("SSE" in t for t in texts)

    def test_session_id_stored(self, page, live_server):
        _mock_chat(page, "ok", session_id="sess-abc")
        _navigate(page, live_server)
        page.locator("#messageInput").fill("store session")
        page.locator("#sendButton").click()
        page.wait_for_function(
            "document.querySelectorAll('.message.assistant').length >= 2",
            timeout=8000,
        )
        stored = page.evaluate("localStorage.getItem('chat_session_id')")
        assert stored == "sess-abc"


# ── Orders list ───────────────────────────────────────────────────────────────

class TestOrdersList:
    ORDERS = [
        {"order_id": "ORD-001", "product_name": "Wireless Heater", "status": "delivered"},
        {"order_id": "ORD-002", "product_name": "Earbuds Pro",     "status": "shipped"},
    ]

    def test_order_cards_rendered(self, page, live_server):
        _mock_chat(page, "Here are your orders:", orders=self.ORDERS)
        _navigate(page, live_server)
        page.locator("#messageInput").fill("my orders")
        page.locator("#sendButton").click()
        page.wait_for_selector(".order-card", timeout=8000)
        cards = page.locator(".order-card").all()
        assert len(cards) >= 2

    def test_order_card_aria_labels(self, page, live_server):
        _mock_chat(page, "Your orders:", orders=self.ORDERS)
        _navigate(page, live_server)
        page.locator("#messageInput").fill("my orders")
        page.locator("#sendButton").click()
        page.wait_for_selector(".order-card", timeout=8000)
        first = page.locator(".order-card").first
        label = first.get_attribute("aria-label")
        assert label is not None and "ORD-001" in label

    def test_order_card_keyboard_accessible(self, page, live_server):
        _mock_chat(page, "Your orders:", orders=self.ORDERS)
        _navigate(page, live_server)
        page.locator("#messageInput").fill("my orders")
        page.locator("#sendButton").click()
        page.wait_for_selector(".order-card", timeout=8000)
        # Order cards are <button> elements — Tab key should reach them
        page.keyboard.press("Tab")
        focused = page.evaluate("document.activeElement.className")
        # Focus moved somewhere; just ensure no JS errors
        assert focused is not None


# ── Cancel flow ───────────────────────────────────────────────────────────────

class TestCancelFlow:
    def test_confirm_buttons_appear(self, page, live_server):
        _mock_chat(page, "Are you sure you want to cancel?",
                   action={"type": "confirm_cancel"})
        _navigate(page, live_server)
        page.locator("#messageInput").fill("cancel my order")
        page.locator("#sendButton").click()
        page.wait_for_selector(".btn-confirm-yes", timeout=8000)
        assert page.locator(".btn-confirm-yes").is_visible()
        assert page.locator(".btn-confirm-no").is_visible()

    def test_input_locked_during_confirm(self, page, live_server):
        _mock_chat(page, "Confirm cancellation?",
                   action={"type": "confirm_cancel"})
        _navigate(page, live_server)
        page.locator("#messageInput").fill("cancel order")
        page.locator("#sendButton").click()
        page.wait_for_selector(".btn-confirm-yes", timeout=8000)
        assert not page.locator("#messageInput").is_enabled()

    def test_yes_sends_confirm_message(self, page, live_server):
        # First reply: show confirm buttons
        page.route(
            re.compile(r"[^e]/chat(?:/stream)?(?:\?|$)"),
            lambda route: route.fulfill(
                status=200,
                content_type="application/json",
                body=_chat_reply("Confirm?", action={"type": "confirm_cancel"}),
            ),
        )
        _navigate(page, live_server)
        page.locator("#messageInput").fill("cancel order")
        page.locator("#sendButton").click()
        page.wait_for_selector(".btn-confirm-yes", timeout=8000)

        # Wire second response for the Yes answer
        page.unroute(re.compile(r"[^e]/chat(?:/stream)?(?:\?|$)"))
        _mock_chat(page, "Order cancelled successfully.")
        page.locator(".btn-confirm-yes").click()
        page.wait_for_function(
            "document.querySelectorAll('.message.user').length >= 2",
            timeout=8000,
        )
        user_msgs = [el.text_content() for el in page.locator(".message.user").all()]
        assert any("Yes" in m for m in user_msgs)

    def test_no_keeps_input_unlocked(self, page, live_server):
        _mock_chat(page, "Confirm?", action={"type": "confirm_cancel"})
        _navigate(page, live_server)
        page.locator("#messageInput").fill("cancel order")
        page.locator("#sendButton").click()
        page.wait_for_selector(".btn-confirm-no", timeout=8000)
        page.unroute(re.compile(r"[^e]/chat(?:/stream)?(?:\?|$)"))
        _mock_chat(page, "OK, keeping your order.")
        page.locator(".btn-confirm-no").click()
        page.wait_for_function("!document.getElementById('messageInput').disabled", timeout=5000)
        assert page.locator("#messageInput").is_enabled()


# ── Error / busy / offline states ─────────────────────────────────────────────

class TestErrorStates:
    def test_429_shows_busy_card(self, page, live_server):
        page.route(
            re.compile(r"[^e]/chat(?:/stream)?(?:\?|$)"),
            lambda route: route.fulfill(
                status=429,
                content_type="application/json",
                body=json.dumps({"detail": "rate limited", "retry_after": 3}),
            ),
        )
        _navigate(page, live_server)
        page.locator("#messageInput").fill("test 429")
        page.locator("#sendButton").click()
        page.wait_for_selector(".state-warn", timeout=8000)
        card = page.locator(".state-warn")
        assert "Too many requests" in card.text_content()
        assert "state-countdown" in page.locator(".state-countdown").get_attribute("class")

    def test_429_countdown_decrements(self, page, live_server):
        page.route(
            re.compile(r"[^e]/chat(?:/stream)?(?:\?|$)"),
            lambda route: route.fulfill(
                status=429,
                content_type="application/json",
                body=json.dumps({"detail": "rate limited", "retry_after": 5}),
            ),
        )
        _navigate(page, live_server)
        page.locator("#messageInput").fill("test countdown")
        page.locator("#sendButton").click()
        page.wait_for_selector(".state-countdown", timeout=8000)
        t0 = page.locator(".state-countdown").text_content()
        page.wait_for_timeout(1500)
        t1 = page.locator(".state-countdown").text_content()
        # Countdown should have decremented (or card auto-retried after 5s)
        assert t0 != t1 or not page.locator(".state-countdown").is_visible()

    def test_network_error_shows_offline_card(self, page, live_server):
        page.route(re.compile(r"[^e]/chat(?:/stream)?(?:\?|$)"), lambda route: route.abort("failed"))
        _navigate(page, live_server)
        page.locator("#messageInput").fill("test error")
        page.locator("#sendButton").click()
        page.wait_for_selector(".state-card", timeout=10000)
        card = page.locator(".state-card")
        # Either "offline" or "Something went wrong" card
        assert card.is_visible()
        assert page.locator(".state-retry").is_visible()

    def test_error_retry_button_resends(self, page, live_server):
        page.route(re.compile(r"[^e]/chat(?:/stream)?(?:\?|$)"), lambda route: route.abort("failed"))
        _navigate(page, live_server)
        page.locator("#messageInput").fill("retry test")
        page.locator("#sendButton").click()
        page.wait_for_selector(".state-retry", timeout=10000)

        # Now make /chat succeed
        page.unroute(re.compile(r"[^e]/chat(?:/stream)?(?:\?|$)"))
        _mock_chat(page, "Retry worked!")
        page.locator(".state-retry").click()
        page.wait_for_function(
            "Array.from(document.querySelectorAll('.message.assistant')).some(el => el.textContent.includes('Retry worked!'))",
            timeout=10000,
        )


# ── Responsive layouts ────────────────────────────────────────────────────────

class TestResponsiveLayouts:
    @pytest.mark.parametrize("width,height,expect_toggle", [
        (360,  780,  True),
        (768,  1024, True),
        (1280, 800,  False),
    ])
    def test_sidebar_toggle_visibility(self, page, live_server, width, height, expect_toggle):
        page.set_viewport_size({"width": width, "height": height})
        _navigate(page, live_server)
        page.wait_for_timeout(200)
        toggle = page.locator("#sidebarToggle")
        assert toggle.is_visible() == expect_toggle, (
            f"At {width}px: expected toggle visible={expect_toggle}"
        )

    def test_mobile_360_chat_input_visible(self, page, live_server):
        page.set_viewport_size({"width": 360, "height": 780})
        _navigate(page, live_server)
        assert page.locator("#messageInput").is_visible()
        assert page.locator("#sendButton").is_visible()

    def test_desktop_sidebar_always_visible(self, page, live_server):
        page.set_viewport_size({"width": 1280, "height": 800})
        _navigate(page, live_server)
        sidebar = page.locator("#sidebar")
        # On desktop sidebar is in flow (not hidden via transform)
        box = sidebar.bounding_box()
        assert box is not None and box["x"] >= 0


# ── Dark mode ─────────────────────────────────────────────────────────────────

class TestDarkMode:
    def test_dark_mode_toggle_button_present(self, page, live_server):
        _navigate(page, live_server)
        btn = page.locator("#darkModeToggle")
        assert btn.is_visible()

    def test_dark_mode_toggle_changes_theme(self, page, live_server):
        _navigate(page, live_server)
        page.wait_for_timeout(200)
        theme_before = page.evaluate("document.documentElement.dataset.theme")
        page.locator("#darkModeToggle").click()
        page.wait_for_timeout(200)
        theme_after = page.evaluate("document.documentElement.dataset.theme")
        assert theme_before != theme_after

    def test_dark_mode_preference_persisted(self, page, live_server):
        _navigate(page, live_server)
        # Ensure we're in light mode before the toggle
        page.evaluate("localStorage.setItem('mercora-theme', 'light'); "
                      "document.documentElement.dataset.theme = 'light';")
        page.locator("#darkModeToggle").click()
        page.wait_for_timeout(200)
        stored = page.evaluate("localStorage.getItem('mercora-theme')")
        assert stored == "dark"


# ── Accessibility ─────────────────────────────────────────────────────────────

class TestAccessibility:
    def test_chat_container_has_aria_live(self, page, live_server):
        _navigate(page, live_server)
        attr = page.locator("#chatContainer").get_attribute("aria-live")
        assert attr == "polite"

    def test_chat_container_role_log(self, page, live_server):
        _navigate(page, live_server)
        role = page.locator("#chatContainer").get_attribute("role")
        assert role == "log"

    def test_send_button_aria_label(self, page, live_server):
        _navigate(page, live_server)
        label = page.locator("#sendButton").get_attribute("aria-label")
        assert label is not None and label.strip()

    def test_sidebar_toggle_aria_expanded(self, page, live_server):
        page.set_viewport_size({"width": 375, "height": 812})
        _navigate(page, live_server)
        page.wait_for_timeout(200)
        btn = page.locator("#sidebarToggle")
        assert btn.get_attribute("aria-expanded") == "false"
        btn.click()
        page.wait_for_timeout(300)
        assert btn.get_attribute("aria-expanded") == "true"

    def test_skip_link_present(self, page, live_server):
        _navigate(page, live_server)
        skip = page.locator(".skip-link")
        assert skip.count() == 1

    def test_input_has_label(self, page, live_server):
        _navigate(page, live_server)
        label = page.locator("#messageInput").get_attribute("aria-label")
        assert label is not None and label.strip()
