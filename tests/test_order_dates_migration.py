"""Task 7 — Alembic dates migration: ordered_at, delivered_at, expected_at.

Tests:
- upgrade() on a minimal orders table adds the three columns
- backfill sets plausible dates for each status
- downgrade() removes them
- upgrade() on an already-upgraded table is idempotent
- demo_shoppers.create_demo_shopper populates all three fields correctly
- app/core/clock._now is injectable (monkeypatchable)
"""

from datetime import datetime, timezone
from unittest.mock import patch

import pytest
import sqlalchemy as sa
from sqlalchemy import create_engine, text

from app.db import demo_shoppers
from app.models.order import Order

# ── migration helper ──────────────────────────────────────────────────────────


def _make_minimal_orders_db(tmp_path, name="migration.db"):
    """SQLite DB with the orders table as it was BEFORE Task 7 migration."""
    db_file = tmp_path / name
    db_url = f"sqlite:///{db_file}"
    engine = create_engine(db_url, connect_args={"check_same_thread": False})
    with engine.connect() as conn:
        conn.execute(text("""
            CREATE TABLE orders (
                id INTEGER PRIMARY KEY,
                order_id VARCHAR UNIQUE NOT NULL,
                user_id VARCHAR NOT NULL,
                product_name VARCHAR NOT NULL,
                status VARCHAR NOT NULL,
                carrier VARCHAR,
                tracking_id VARCHAR,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """))
        conn.commit()
    return engine, db_url


def _run_upgrade(db_url: str) -> None:
    """Run only e1f7a3b2c4d9 upgrade() directly — avoids running the full Alembic chain
    (earlier migrations reference JSONB which SQLite can't compile)."""
    from migrations.versions.e1f7a3b2c4d9_add_order_date_columns import upgrade
    from alembic.runtime.migration import MigrationContext
    from sqlalchemy import create_engine as _ce

    engine = _ce(db_url, connect_args={"check_same_thread": False})
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        from alembic.operations import Operations

        with Operations.context(ctx):
            upgrade()
        conn.commit()
    engine.dispose()


def _run_downgrade(db_url: str) -> None:
    """Run only e1f7a3b2c4d9 downgrade() directly."""
    from migrations.versions.e1f7a3b2c4d9_add_order_date_columns import downgrade
    from alembic.runtime.migration import MigrationContext
    from sqlalchemy import create_engine as _ce

    engine = _ce(db_url, connect_args={"check_same_thread": False})
    with engine.connect() as conn:
        ctx = MigrationContext.configure(conn)
        from alembic.operations import Operations

        with Operations.context(ctx):
            downgrade()
        conn.commit()
    engine.dispose()


def _column_names(engine, table: str) -> set:
    with engine.connect() as conn:
        return {c["name"] for c in sa.inspect(conn).get_columns(table)}


# ── migration tests ───────────────────────────────────────────────────────────


class TestOrderDatesMigration:
    def test_columns_exist_after_upgrade(self, tmp_path):
        engine, db_url = _make_minimal_orders_db(tmp_path)
        _run_upgrade(db_url)
        assert {"ordered_at", "delivered_at", "expected_at"} <= _column_names(engine, "orders")
        engine.dispose()

    def test_backfill_delivered(self, tmp_path):
        engine, db_url = _make_minimal_orders_db(tmp_path)
        with engine.connect() as conn:
            conn.execute(
                text(
                    "INSERT INTO orders (order_id, user_id, product_name, status, created_at) "
                    "VALUES ('ORD-B001', 'u1', 'Iron', 'delivered', '2026-11-20 00:00:00')"
                )
            )
            conn.commit()

        _run_upgrade(db_url)

        with engine.connect() as conn:
            row = conn.execute(
                text("SELECT ordered_at, delivered_at, expected_at FROM orders WHERE order_id='ORD-B001'")
            ).fetchone()

        assert row[0] is not None, "ordered_at must be set for delivered orders"
        assert row[1] is not None, "delivered_at must be set for delivered orders"
        engine.dispose()

    def test_backfill_processing(self, tmp_path):
        engine, db_url = _make_minimal_orders_db(tmp_path)
        with engine.connect() as conn:
            conn.execute(
                text(
                    "INSERT INTO orders (order_id, user_id, product_name, status, created_at) "
                    "VALUES ('ORD-B002', 'u2', 'Kettle', 'processing', '2026-11-20 00:00:00')"
                )
            )
            conn.commit()

        _run_upgrade(db_url)

        with engine.connect() as conn:
            row = conn.execute(
                text("SELECT ordered_at, delivered_at, expected_at FROM orders WHERE order_id='ORD-B002'")
            ).fetchone()

        assert row[0] is not None, "ordered_at must be set for processing orders"
        assert row[2] is not None, "expected_at must be set for processing orders"
        engine.dispose()

    def test_backfill_shipped(self, tmp_path):
        engine, db_url = _make_minimal_orders_db(tmp_path)
        with engine.connect() as conn:
            conn.execute(
                text(
                    "INSERT INTO orders (order_id, user_id, product_name, status, created_at) "
                    "VALUES ('ORD-B003', 'u3', 'TV', 'shipped', '2026-11-20 00:00:00')"
                )
            )
            conn.commit()

        _run_upgrade(db_url)

        with engine.connect() as conn:
            row = conn.execute(
                text("SELECT ordered_at, delivered_at, expected_at FROM orders WHERE order_id='ORD-B003'")
            ).fetchone()

        assert row[0] is not None, "ordered_at must be set for shipped orders"
        assert row[2] is not None, "expected_at must be set for shipped orders"
        engine.dispose()

    def test_downgrade_removes_columns(self, tmp_path):
        engine, db_url = _make_minimal_orders_db(tmp_path, name="downgrade.db")
        _run_upgrade(db_url)
        assert {"ordered_at", "delivered_at", "expected_at"} <= _column_names(engine, "orders")

        _run_downgrade(db_url)
        remaining = _column_names(engine, "orders")
        assert "ordered_at" not in remaining
        assert "delivered_at" not in remaining
        assert "expected_at" not in remaining
        engine.dispose()

    def test_upgrade_twice_is_idempotent(self, tmp_path):
        """Column-exists guard prevents errors on a second run."""
        engine, db_url = _make_minimal_orders_db(tmp_path, name="idempotent.db")
        _run_upgrade(db_url)
        _run_upgrade(db_url)  # second call must not raise
        engine.dispose()


# ── clock injection ───────────────────────────────────────────────────────────


class TestClock:
    def test_now_returns_utc_datetime(self):
        from app.core.clock import _now

        t = _now()
        assert isinstance(t, datetime)
        assert t.tzinfo is not None

    def test_now_is_monkeypatchable(self, monkeypatch):
        from app.core import clock

        frozen = datetime(2026, 1, 15, 12, 0, 0, tzinfo=timezone.utc)
        monkeypatch.setattr(clock, "_now", lambda: frozen)
        assert clock._now() == frozen


# ── demo_shoppers date population ─────────────────────────────────────────────


class TestDemoShopperDates:
    @pytest.fixture(autouse=True)
    def _clear_ip(self):
        demo_shoppers._created_by_ip.clear()
        yield
        demo_shoppers._created_by_ip.clear()

    def _naive(self, dt):
        """Strip timezone for SQLite-safe comparisons (SQLite stores without TZ)."""
        if dt is None:
            return None
        return dt.replace(tzinfo=None) if dt.tzinfo else dt

    def test_dates_set_on_all_orders(self, test_db):
        frozen = datetime(2026, 12, 2, 10, 0, 0, tzinfo=timezone.utc)
        with patch("app.db.demo_shoppers._clock._now", return_value=frozen):
            user_id, _ = demo_shoppers.create_demo_shopper(test_db)

        orders = test_db.query(Order).filter(Order.user_id == user_id).all()
        for o in orders:
            assert o.ordered_at is not None, f"{o.product_name}: ordered_at is None"

    def test_delivered_order_has_delivered_at(self, test_db):
        frozen = datetime(2026, 12, 2, 10, 0, 0, tzinfo=timezone.utc)
        frozen_naive = frozen.replace(tzinfo=None)
        with patch("app.db.demo_shoppers._clock._now", return_value=frozen):
            user_id, _ = demo_shoppers.create_demo_shopper(test_db)

        delivered = test_db.query(Order).filter(Order.user_id == user_id, Order.status == "delivered").first()
        assert delivered is not None
        assert delivered.delivered_at is not None
        assert self._naive(delivered.delivered_at) < frozen_naive

    def test_processing_orders_have_expected_at(self, test_db):
        frozen = datetime(2026, 12, 2, 10, 0, 0, tzinfo=timezone.utc)
        frozen_naive = frozen.replace(tzinfo=None)
        with patch("app.db.demo_shoppers._clock._now", return_value=frozen):
            user_id, _ = demo_shoppers.create_demo_shopper(test_db)

        processing = test_db.query(Order).filter(Order.user_id == user_id, Order.status == "processing").all()
        assert len(processing) == 2
        for o in processing:
            assert o.expected_at is not None
            assert self._naive(o.expected_at) > frozen_naive

    def test_ordered_at_before_now(self, test_db):
        frozen = datetime(2026, 12, 2, 10, 0, 0, tzinfo=timezone.utc)
        frozen_naive = frozen.replace(tzinfo=None)
        with patch("app.db.demo_shoppers._clock._now", return_value=frozen):
            user_id, _ = demo_shoppers.create_demo_shopper(test_db)

        orders = test_db.query(Order).filter(Order.user_id == user_id).all()
        for o in orders:
            assert self._naive(o.ordered_at) < frozen_naive, f"{o.product_name}: ordered_at not before now"
