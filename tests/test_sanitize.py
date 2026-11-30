"""Input sanitization: control-char stripping and 2000-char truncation."""

import app.core.sanitize as sanitize_module


def test_normal_message_is_unchanged():
    assert sanitize_module.sanitize_user_input("show me headphones under 2000") == "show me headphones under 2000"


def test_null_bytes_are_stripped():
    assert sanitize_module.sanitize_user_input("hello\x00world") == "helloworld"


def test_control_chars_stripped():
    dirty = "show me\x07headphones\x1bunder 2000"
    cleaned = sanitize_module.sanitize_user_input(dirty)
    assert cleaned == "show meheadphonesunder 2000"


def test_newlines_and_tabs_preserved():
    # \n, \r, \t are not stripped — they appear in multi-line messages.
    text = "line1\nline2\ttabbed"
    assert sanitize_module.sanitize_user_input(text) == text


def test_truncation_at_2000_chars():
    long_msg = "a" * 3000
    result = sanitize_module.sanitize_user_input(long_msg)
    assert len(result) == 2000


def test_empty_string_returns_empty():
    assert sanitize_module.sanitize_user_input("") == ""


def test_non_string_returns_empty():
    assert sanitize_module.sanitize_user_input(None) == ""  # type: ignore[arg-type]


def test_counter_increments_on_sanitization(monkeypatch):
    calls = []
    monkeypatch.setattr(sanitize_module.input_sanitized_total, "inc", lambda: calls.append(1))
    sanitize_module.sanitize_user_input("a" * 3000)
    assert len(calls) == 1


def test_counter_not_incremented_for_clean_input(monkeypatch):
    calls = []
    monkeypatch.setattr(sanitize_module.input_sanitized_total, "inc", lambda: calls.append(1))
    sanitize_module.sanitize_user_input("clean input")
    assert len(calls) == 0
