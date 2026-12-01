"""add_po_overrun_reason

Revision ID: a2b3c4d5e6f7
Revises: 9d9e36dfef25
Create Date: 2026-12-01 17:18:00.000000
"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "a2b3c4d5e6f7"
down_revision = "9d9e36dfef25"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    if "purchase_orders" in existing_tables:
        po_columns = {col["name"] for col in inspector.get_columns("purchase_orders")}
        if "overrun_reason" not in po_columns:
            op.add_column(
                "purchase_orders",
                sa.Column("overrun_reason", sa.String(500), nullable=True),
            )


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    if "purchase_orders" in existing_tables:
        po_columns = {col["name"] for col in inspector.get_columns("purchase_orders")}
        if "overrun_reason" in po_columns:
            op.drop_column("purchase_orders", "overrun_reason")
