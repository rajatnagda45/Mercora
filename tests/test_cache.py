"""Tests for the pluggable LLM answer cache backends (ADR 0015, app/core/cache.py)."""

import time
from unittest.mock import patch

import pytest


class TestInProcessCache:
    def _make(self, max_size=10):
        from app.core.cache import InProcessCache

        return InProcessCache(max_size=max_size)

    def test_get_miss_returns_none(self):
        c = self._make()
        assert c.get("missing") is None

    def test_put_and_get(self):
        c = self._make()
        c.put("k", {"answer": "yes"})
        assert c.get("k") == {"answer": "yes"}

    def test_expired_entry_returns_none(self, monkeypatch):
        from app.core import config

        monkeypatch.setattr(config, "LLM_CACHE_SECONDS", 1)
        c = self._make()
        c.put("k", "value")
        # fake time jump: mock time.monotonic to be far in the future
        import app.core.cache as cache_mod

        with patch.object(cache_mod.time, "monotonic", return_value=time.monotonic() + 9999):
            assert c.get("k") is None

    def test_lru_eviction_at_max_size(self):
        c = self._make(max_size=3)
        c.put("a", 1)
        c.put("b", 2)
        c.put("c", 3)
        c.put("d", 4)  # evicts "a" (oldest)
        assert c.get("a") is None
        assert c.get("b") == 2
        assert c.get("d") == 4

    def test_access_refreshes_lru_order(self):
        c = self._make(max_size=3)
        c.put("a", 1)
        c.put("b", 2)
        c.put("c", 3)
        c.get("a")  # promote "a" to most-recently-used
        c.put("d", 4)  # should evict "b" now (oldest), not "a"
        assert c.get("a") == 1
        assert c.get("b") is None

    def test_zero_ttl_disables_cache(self, monkeypatch):
        from app.core import config

        monkeypatch.setattr(config, "LLM_CACHE_SECONDS", 0)
        c = self._make()
        c.put("k", "value")
        assert c.get("k") is None

    def test_clear_empties_cache(self):
        c = self._make()
        c.put("x", 42)
        c.clear()
        assert c.get("x") is None

    def test_repr_contains_backend_name(self):
        c = self._make(max_size=5)
        assert "InProcess" in repr(c)


class TestRedisCache:
    @pytest.fixture
    def redis_cache(self):
        import fakeredis
        import app.core.cache as cache_mod

        fake = fakeredis.FakeRedis(decode_responses=True)
        with patch("redis.Redis.from_url", return_value=fake):
            backend = cache_mod.RedisCache("redis://localhost:6379")
        yield backend

    def test_get_miss_returns_none(self, redis_cache):
        assert redis_cache.get("missing") is None

    def test_put_and_get(self, redis_cache):
        redis_cache.put("k", {"answer": "yes"})
        result = redis_cache.get("k")
        assert result == {"answer": "yes"}

    def test_put_pydantic_model(self, redis_cache):
        """Pydantic models are serialised via model_dump."""
        from pydantic import BaseModel

        class _M(BaseModel):
            x: int = 1

        redis_cache.put("pyd", _M())
        result = redis_cache.get("pyd")
        assert result["x"] == 1

    def test_clear_removes_prefixed_keys(self, redis_cache):
        redis_cache.put("a", 1)
        redis_cache.put("b", 2)
        redis_cache.clear()
        assert redis_cache.get("a") is None
        assert redis_cache.get("b") is None

    def test_get_error_returns_none(self, redis_cache, monkeypatch):
        """Redis errors are swallowed and treated as cache misses."""
        monkeypatch.setattr(redis_cache._client, "get", lambda *a: (_ for _ in ()).throw(Exception("conn reset")))
        assert redis_cache.get("k") is None

    def test_put_error_is_silent(self, redis_cache, monkeypatch):
        """Redis write errors are swallowed; the call completes without raising."""
        monkeypatch.setattr(redis_cache._client, "setex", lambda *a, **kw: (_ for _ in ()).throw(Exception("full")))
        redis_cache.put("k", "v")  # must not raise

    def test_repr_contains_backend_name(self, redis_cache):
        assert "Redis" in repr(redis_cache)


class TestBuildBackend:
    def test_no_redis_url_returns_in_process(self, monkeypatch):
        monkeypatch.delenv("REDIS_URL", raising=False)
        from app.core import cache as cache_mod

        backend = cache_mod.build_backend()
        assert "InProcess" in type(backend).__name__

    def test_redis_url_returns_redis_cache(self, monkeypatch):
        import fakeredis

        monkeypatch.setenv("REDIS_URL", "redis://localhost:6379")
        with patch("redis.Redis.from_url", return_value=fakeredis.FakeRedis(decode_responses=True)):
            from app.core import cache as cache_mod

            backend = cache_mod.build_backend()
        assert "Redis" in type(backend).__name__

    def test_redis_connection_failure_falls_back_to_in_process(self, monkeypatch):
        monkeypatch.setenv("REDIS_URL", "redis://localhost:6379")
        with patch("redis.Redis.from_url", side_effect=Exception("refused")):
            from app.core import cache as cache_mod

            backend = cache_mod.build_backend()
        assert "InProcess" in type(backend).__name__


class TestModuleLevelInterface:
    def test_get_put_clear_round_trip(self):
        from app.core import cache as cache_mod
        from app.core.cache import InProcessCache

        orig = cache_mod._backend
        cache_mod.set_backend(InProcessCache())
        try:
            assert cache_mod.get("x") is None
            cache_mod.put("x", 99)
            assert cache_mod.get("x") == 99
            cache_mod.clear()
            assert cache_mod.get("x") is None
        finally:
            cache_mod.set_backend(orig)
