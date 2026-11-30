"""add user_feedback table

Revision ID: d2e8f4a1b3c7
Revises: f3a9b2c7d1e5
Create Date: 2026-11-30 12:00:00.000000

"""
from typing import Sequence, Union
from alembic import op
import sqlalchemy as sa

revision: str = 'd2e8f4a1b3c7'
down_revision: Union[str, Sequence[str], None] = 'c3a9d2e7f4b1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    tables = sa.inspect(op.get_bind()).get_table_names()
    if "user_feedback" not in tables:
        op.create_table(
            "user_feedback",
            sa.Column("id", sa.String(), nullable=False),
            sa.Column("run_id", sa.String(), nullable=False),
            sa.Column("user_id", sa.String(), nullable=False),
            sa.Column("score", sa.SmallInteger(), nullable=False),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("now()"),
                nullable=False,
            ),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_user_feedback_run_id", "user_feedback", ["run_id"])
        op.create_index("ix_user_feedback_user_id", "user_feedback", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_user_feedback_user_id", table_name="user_feedback")
    op.drop_index("ix_user_feedback_run_id", table_name="user_feedback")
    op.drop_table("user_feedback")
