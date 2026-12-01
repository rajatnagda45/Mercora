"""add variant_group_id to products

Revision ID: f7c3d1a9b2e4
Revises: e1f7a3b2c4d9
Create Date: 2026-12-02 14:00:00.000000

Adds variant_group_id VARCHAR nullable + index so the ranker can collapse
colour/size variants before they reach the LLM.  Values are assigned by
scripts/assign_variant_groups.py; NULL is safe until that script runs.
"""

from alembic import op
import sqlalchemy as sa

revision = "f7c3d1a9b2e4"
down_revision = "e1f7a3b2c4d9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("products") as batch_op:
        batch_op.add_column(sa.Column("variant_group_id", sa.String(), nullable=True))
    op.create_index("ix_products_variant_group_id", "products", ["variant_group_id"])


def downgrade() -> None:
    op.drop_index("ix_products_variant_group_id", table_name="products")
    with op.batch_alter_table("products") as batch_op:
        batch_op.drop_column("variant_group_id")
