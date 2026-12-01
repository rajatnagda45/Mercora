"""Personal data stays out of logs and traces (ADR 0015)."""

import logging

import pytest

from app.core import redact


@pytest.mark.parametrize(
    "text, expected",
    [
        ("mail me at priya.s@example.co.in please", "mail me at [email] please"),
        ("call 9876543210 or +91 98765 43210", "call [phone] or [phone]"),
        ("ORD-2002 for 29999 rupees, model SM-A5560", "ORD-2002 for 29999 rupees, model SM-A5560"),
        ("tracking 1234567890123", "tracking 1234567890123"),
    ],
)
def test_redact(text, expected):
    assert redact.redact(text) == expected


def test_log_lines_are_masked(caplog):
    logger = logging.getLogger("test.redaction")
    logger.addFilter(redact.RedactingFilter())
    with caplog.at_level(logging.INFO, logger="test.redaction"):
        logger.info("user message=%s", "my email is a.b@gmail.com and phone 9123456789")
    assert caplog.records[0].getMessage() == "user message=my email is [email] and phone [phone]"


def test_app_loggers_have_the_filter():
    from app.core.logger import get_logger

    assert any(isinstance(f, redact.RedactingFilter) for f in get_logger("app.test.redaction").filters)


def test_redact_passthrough_on_non_string():
    assert redact.redact(None) is None
    assert redact.redact("") == ""
    assert redact.redact(42) == 42  # type: ignore[arg-type]


def test_trace_anonymizer_only_when_tracing(monkeypatch):
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "false")
    monkeypatch.setenv("LANGSMITH_TRACING", "false")
    assert redact.install_trace_anonymizer() is False


def test_trace_anonymizer_returns_false_when_import_fails(monkeypatch):
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "true")
    import builtins

    real_import = builtins.__import__

    def _fail_langsmith(name, *args, **kwargs):
        if "langsmith" in name:
            raise ImportError("no langsmith")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _fail_langsmith)
    assert redact.install_trace_anonymizer() is False


def test_trace_anonymizer_installs_when_langsmith_available(monkeypatch):
    """install_trace_anonymizer returns True when langsmith is importable."""
    monkeypatch.setenv("LANGCHAIN_TRACING_V2", "true")
    monkeypatch.setenv("LANGCHAIN_API_KEY", "ci-mock-key")

    mock_client = object()
    mock_anonymizer = object()

    class _FakeRunTrees:
        _CLIENT = None

    class _FakeClient:
        def __new__(cls, *a, **kw):
            return mock_client

    import sys
    import types

    ls_mod = types.ModuleType("langsmith")
    ls_mod.Client = _FakeClient
    ls_anon = types.ModuleType("langsmith.anonymizer")
    ls_anon.create_anonymizer = lambda patterns: mock_anonymizer
    ls_rt = types.ModuleType("langsmith.run_trees")
    ls_rt._CLIENT = None

    with monkeypatch.context() as mp:
        mp.setitem(sys.modules, "langsmith", ls_mod)
        mp.setitem(sys.modules, "langsmith.anonymizer", ls_anon)
        mp.setitem(sys.modules, "langsmith.run_trees", ls_rt)
        result = redact.install_trace_anonymizer()

    assert result is True
    assert ls_rt._CLIENT is mock_client
