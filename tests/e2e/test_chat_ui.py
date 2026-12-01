"""Playwright e2e tests for the Mercora chat UI.

Run with:
    DATABASE_URL=sqlite:///./test.db GROQ_API_KEY=ci-mock-key LANGCHAIN_TRACING_V2=false \\
        JWT_SECRET_KEY=ci-test venv/bin/pytest tests/e2e/ -v --browser chromium

These are excluded from the standard CI run (marked integration).
"""

import pytest

pytestmark = pytest.mark.integration


class TestPageLoad:
    def test_title(self, chat_page):
        assert "Mercora" in chat_page.title()

    def test_welcome_message_appears(self, chat_page):
        msg = chat_page.locator(".message.assistant").first
        assert "assistant" in msg.get_attribute("class")
        text = msg.text_content()
        assert "Mercora" in text or "assistant" in text.lower()

    def test_input_is_focusable(self, chat_page):
        inp = chat_page.locator("#messageInput")
        inp.click()
        assert inp.is_enabled()

    def test_send_button_present(self, chat_page):
        assert chat_page.locator("#sendButton").is_visible()

    def test_sidebar_quick_buttons(self, chat_page):
        btns = chat_page.locator("[data-action]")
        assert btns.count() >= 6

    def test_guest_banner_visible(self, chat_page):
        banner = chat_page.locator("#guestBanner")
        assert banner.is_visible()


class TestMobileSidebar:
    def test_toggle_button_hidden_on_desktop(self, chat_page):
        chat_page.set_viewport_size({"width": 1280, "height": 800})
        toggle = chat_page.locator("#sidebarToggle")
        # on desktop the toggle is hidden via CSS; not visible
        assert not toggle.is_visible()

    def test_toggle_button_visible_on_mobile(self, chat_page):
        chat_page.set_viewport_size({"width": 375, "height": 812})
        chat_page.wait_for_timeout(200)
        toggle = chat_page.locator("#sidebarToggle")
        assert toggle.is_visible()

    def test_sidebar_opens_on_toggle(self, chat_page):
        chat_page.set_viewport_size({"width": 375, "height": 812})
        chat_page.wait_for_timeout(200)
        sidebar = chat_page.locator("#sidebar")
        # starts closed
        assert not sidebar.evaluate("el => el.classList.contains('sidebar-open')")
        chat_page.locator("#sidebarToggle").click()
        chat_page.wait_for_timeout(300)
        assert sidebar.evaluate("el => el.classList.contains('sidebar-open')")

    def test_overlay_closes_sidebar(self, chat_page):
        chat_page.set_viewport_size({"width": 375, "height": 812})
        chat_page.wait_for_timeout(200)
        chat_page.locator("#sidebarToggle").click()
        chat_page.wait_for_timeout(300)
        # click on the overlay outside the 260 px sidebar area
        chat_page.locator("#sidebarOverlay").click(position={"x": 350, "y": 300})
        chat_page.wait_for_timeout(300)
        sidebar = chat_page.locator("#sidebar")
        assert not sidebar.evaluate("el => el.classList.contains('sidebar-open')")


class TestQuickActions:
    def test_quick_action_populates_input(self, chat_page):
        btn = chat_page.locator("[data-action='my orders']")
        btn.click()
        # sendMessage fires, which clears the input — the user message should appear
        chat_page.wait_for_selector(".message.user", timeout=3000)
        user_msg = chat_page.locator(".message.user").first
        assert "orders" in user_msg.text_content().lower()


class TestSendMessage:
    def test_typing_indicator_appears(self, chat_page):
        chat_page.locator("#messageInput").fill("hello")
        chat_page.locator("#sendButton").click()
        # typing indicator appears while waiting for a response
        chat_page.wait_for_selector(".typing", timeout=3000)
        # then disappears and an assistant reply appears
        chat_page.wait_for_selector(".typing", state="detached", timeout=10000)
        assert chat_page.locator(".message.assistant").count() >= 2

    def test_enter_key_sends_message(self, chat_page):
        before = chat_page.locator(".message.user").count()
        chat_page.locator("#messageInput").fill("test")
        chat_page.keyboard.press("Enter")
        chat_page.wait_for_selector(".message.user", timeout=3000)
        assert chat_page.locator(".message.user").count() > before
