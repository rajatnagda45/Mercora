"""Injectable wall-clock. Tests monkeypatch `_now` to freeze time."""

from datetime import datetime, timezone


def _now() -> datetime:
    return datetime.now(timezone.utc)
