"""add ordered_at, delivered_at, expected_at to orders

Revision ID: e1f7a3b2c4d9
Revises: d2e8f4a1b3c7
Create Date: 2026-12-02 12:00:00.000000

Adds three nullable date columns.  Nullable first so the upgrade runs on a live
database without locking; a backfill pass sets plausible values for existing
rows based on their current status.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e1f7a3b2c4d9"
down_revision: Union[str, Sequence[str], None] = "d2e8f4a1b3c7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    existing = {c["name"] for c in sa.inspect(conn).get_columns("orders")}

    for col in ("ordered_at", "delivered_at", "expected_at"):
        if col not in existing:
            op.add_column("orders", sa.Column(col, sa.DateTime(timezone=True), nullable=True))

    # Backfill: assign synthetic relative dates for rows that have none yet.
    # Using literal SQL so this works on both Postgres (interval) and SQLite (datetime modifier).
    dialect = conn.dialect.name
    if dialect == "postgresql":
        conn.execute(sa.text("""
                UPDATE orders SET
                    ordered_at  = created_at - INTERVAL '10 days',
                    delivered_at = created_at - INTERVAL '7 days'
                WHERE status = 'delivered' AND ordered_at IS NULL
                """))
        conn.execute(sa.text("""
                UPDATE orders SET
                    ordered_at   = created_at - INTERVAL '5 days',
                    expected_at  = created_at + INTERVAL '3 days'
                WHERE status IN ('shipped', 'in transit', 'out_for_delivery')
                  AND ordered_at IS NULL
                """))
        conn.execute(sa.text("""
                UPDATE orders SET
                    ordered_at  = created_at - INTERVAL '1 day',
                    expected_at = created_at + INTERVAL '7 days'
                WHERE status IN ('processing', 'placed')
                  AND ordered_at IS NULL
                """))
        conn.execute(sa.text("""
                UPDATE orders SET
                    ordered_at = created_at - INTERVAL '3 days'
                WHERE status IN ('cancelled', 'canceled')
                  AND ordered_at IS NULL
                """))
    else:
        # SQLite: datetime() modifier syntax
        conn.execute(sa.text("""
                UPDATE orders SET
                    ordered_at   = datetime(created_at, '-10 days'),
                    delivered_at = datetime(created_at, '-7 days')
                WHERE status = 'delivered' AND ordered_at IS NULL
                """))
        conn.execute(sa.text("""
                UPDATE orders SET
                    ordered_at  = datetime(created_at, '-5 days'),
                    expected_at = datetime(created_at, '+3 days')
                WHERE status IN ('shipped', 'in transit', 'out_for_delivery')
                  AND ordered_at IS NULL
                """))
        conn.execute(sa.text("""
                UPDATE orders SET
                    ordered_at  = datetime(created_at, '-1 day'),
                    expected_at = datetime(created_at, '+7 days')
                WHERE status IN ('processing', 'placed')
                  AND ordered_at IS NULL
                """))
        conn.execute(sa.text("""
                UPDATE orders SET
                    ordered_at = datetime(created_at, '-3 days')
                WHERE status IN ('cancelled', 'canceled')
                  AND ordered_at IS NULL
                """))


def downgrade() -> None:
    op.drop_column("orders", "expected_at")
    op.drop_column("orders", "delivered_at")
    op.drop_column("orders", "ordered_at")
