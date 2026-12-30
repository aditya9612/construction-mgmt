"""add_payment_mode_details_to_expenses

Revision ID: f8a9b0c1d2e3
Revises: e6f7a8b9c0d1
Create Date: 2026-12-29 12:30:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "f8a9b0c1d2e3"
down_revision: Union[str, None] = "e6f7a8b9c0d1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_EXPENSE_PAYMENT_COLUMNS = (
    ("upi_id", sa.String(150)),
    ("cheque_number", sa.String(100)),
    ("bank_name", sa.String(150)),
    ("account_details", sa.String(255)),
)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "expenses" not in set(inspector.get_table_names()):
        return

    existing_cols = {col["name"] for col in inspector.get_columns("expenses")}
    for col_name, col_type in _EXPENSE_PAYMENT_COLUMNS:
        if col_name not in existing_cols:
            op.add_column(
                "expenses",
                sa.Column(col_name, col_type, nullable=True),
            )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "expenses" not in set(inspector.get_table_names()):
        return

    existing_cols = {col["name"] for col in inspector.get_columns("expenses")}
    for col_name, _ in reversed(_EXPENSE_PAYMENT_COLUMNS):
        if col_name in existing_cols:
            op.drop_column("expenses", col_name)
