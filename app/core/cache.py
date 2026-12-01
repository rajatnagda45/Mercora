"""LLM answer cache backends (ADR 0015).

The cache avoids re-calling the model for identical prompts (temperature=0 → deterministic).
Two backends share a common interface so the rest of the code is unaware of which is active:
  - InProcessCache: an LRU OrderedDict with a threading lock. Works on one instance; resets on
    restart. Zero extra infrastructure.
  - RedisCache: a Redis-backed cache (Upstash-compatible). Survives restarts; shared across
    instances; requires REDIS_URL env var pointing at a Redis-compatible endpoint.

Wire up:
  import app.core.cache as cache
  backend = cache.build_backend()   # picks by REDIS_URL presence
  cache.set_backend(backend)        # app/main.py calls this once at startup
  # then everywhere: cache.get(key) / cache.put(key, value)
"""

import json
import threading
import time
from collections import OrderedDict
from typing import Any, Optional

from app.core import config
from app.core.logger import get_logger

logger = get_logger("app.core.cache")

_MAX_IN_PROCESS = 512


class InProcessCache:
    """LRU OrderedDict with a TTL, protected by a threading lock."""

    def __init__(self, max_size: int = _MAX_IN_PROCESS) -> None:
        self._data: OrderedDict = OrderedDict()
        self._lock = threading.Lock()
        self._max = max_size

    def get(self, key: str) -> Optional[Any]:
        with self._lock:
            entry = self._data.get(key)
            if entry is None:
                return None
            stored_at, value = entry
            if time.monotonic() - stored_at > config.LLM_CACHE_SECONDS:
                del self._data[key]
                return None
            self._data.move_to_end(key)
            return value

    def put(self, key: str, value: Any) -> None:
        if config.LLM_CACHE_SECONDS <= 0:
            return
        with self._lock:
            self._data[key] = (time.monotonic(), value)
            self._data.move_to_end(key)
            while len(self._data) > self._max:
                self._data.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()

    def __repr__(self) -> str:
        return f"InProcessCache(size={len(self._data)}, max={self._max})"


class RedisCache:
    """Redis-backed cache using the same TTL as InProcessCache.

    Keys are prefixed with ``mercora:llm:`` so they don't collide with other apps on the same
    Redis instance. Values are JSON-serialised; non-serialisable objects fall back silently to
    no-cache on that call.
    """

    _PREFIX = "mercora:llm:"

    def __init__(self, url: str) -> None:
        import redis

        self._client = redis.Redis.from_url(url, decode_responses=True, socket_connect_timeout=2)
        logger.info("RedisCache connected | url=***")

    def get(self, key: str) -> Optional[Any]:
        try:
            raw = self._client.get(self._PREFIX + key)
            if raw is None:
                return None
            return json.loads(raw)
        except Exception as exc:
            logger.warning(f"RedisCache.get error — falling back to miss | {type(exc).__name__}: {exc}")
            return None

    def put(self, key: str, value: Any) -> None:
        if config.LLM_CACHE_SECONDS <= 0:
            return
        try:
            raw = json.dumps(value, default=lambda o: o.model_dump() if hasattr(o, "model_dump") else str(o))
            self._client.setex(self._PREFIX + key, config.LLM_CACHE_SECONDS, raw)
        except Exception as exc:
            logger.warning(f"RedisCache.put error — skipping cache write | {type(exc).__name__}: {exc}")

    def clear(self) -> None:
        try:
            keys = self._client.keys(self._PREFIX + "*")
            if keys:
                self._client.delete(*keys)
        except Exception as exc:
            logger.warning(f"RedisCache.clear error | {type(exc).__name__}: {exc}")

    def __repr__(self) -> str:
        return f"RedisCache(prefix={self._PREFIX!r})"


def build_backend() -> "InProcessCache | RedisCache":
    """Return a RedisCache if REDIS_URL is set, else an InProcessCache."""
    import os

    url = os.getenv("REDIS_URL", "").strip()
    if url:
        try:
            backend = RedisCache(url)
            logger.info("LLM cache backend: Redis")
            return backend
        except Exception as exc:
            logger.warning(f"Redis connection failed — falling back to InProcessCache | {exc}")
    logger.info("LLM cache backend: InProcess")
    return InProcessCache()


# Module-level singleton — replaced by set_backend() at startup.
_backend: "InProcessCache | RedisCache" = InProcessCache()


def set_backend(backend: "InProcessCache | RedisCache") -> None:
    global _backend
    _backend = backend


def get(key: str) -> Optional[Any]:
    return _backend.get(key)


def put(key: str, value: Any) -> None:
    _backend.put(key, value)


def clear() -> None:
    _backend.clear()
