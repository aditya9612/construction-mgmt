"""add_performance_composite_indexes

Revision ID: f5a6b7c8d9e0
Revises: c3d4e5f6a7b8
Create Date: 2026-11-28 20:55:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.engine.reflection import Inspector


# revision identifiers, used by Alembic.
revision: str = 'f5a6b7c8d9e0'
down_revision: Union[str, None] = 'c3d4e5f6a7b8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = Inspector.from_engine(bind)

    def get_index_names(table_name: str) -> set[str]:
        if table_name in inspector.get_table_names():
            return {idx["name"] for idx in inspector.get_indexes(table_name)}
        return set()

    # 1. Alerts composite index (user_id, created_at)
    alert_indexes = get_index_names("alerts")
    if "idx_alerts_user_created" not in alert_indexes and "alerts" in inspector.get_table_names():
        op.create_index(
            "idx_alerts_user_created",
            "alerts",
            ["user_id", "created_at"],
            unique=False,
        )

    # 2. Notifications composite indexes (user_id, is_read) & (user_id, created_at)
    notif_indexes = get_index_names("notifications")
    if "notifications" in inspector.get_table_names():
        if "idx_notifications_user_read" not in notif_indexes:
            op.create_index(
                "idx_notifications_user_read",
                "notifications",
                ["user_id", "is_read"],
                unique=False,
            )
        if "idx_notifications_user_created" not in notif_indexes:
            op.create_index(
                "idx_notifications_user_created",
                "notifications",
                ["user_id", "created_at"],
                unique=False,
            )

    # 3. Invoices composite index (company_id, pending_amount)
    invoice_indexes = get_index_names("invoices")
    if "idx_invoices_company_pending" not in invoice_indexes and "invoices" in inspector.get_table_names():
        op.create_index(
            "idx_invoices_company_pending",
            "invoices",
            ["company_id", "pending_amount"],
            unique=False,
        )

    # 4. Approvals index on status
    approval_indexes = get_index_names("approvals")
    if "idx_approvals_status" not in approval_indexes and "approvals" in inspector.get_table_names():
        op.create_index(
            "idx_approvals_status",
            "approvals",
            ["status"],
            unique=False,
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = Inspector.from_engine(bind)

    def get_index_names(table_name: str) -> set[str]:
        if table_name in inspector.get_table_names():
            return {idx["name"] for idx in inspector.get_indexes(table_name)}
        return set()

    if "idx_approvals_status" in get_index_names("approvals"):
        op.drop_index("idx_approvals_status", table_name="approvals")

    if "idx_invoices_company_pending" in get_index_names("invoices"):
        op.drop_index("idx_invoices_company_pending", table_name="invoices")

    notif_indexes = get_index_names("notifications")
    if "idx_notifications_user_created" in notif_indexes:
        op.drop_index("idx_notifications_user_created", table_name="notifications")
    if "idx_notifications_user_read" in notif_indexes:
        op.drop_index("idx_notifications_user_read", table_name="notifications")

    if "idx_alerts_user_created" in get_index_names("alerts"):
        op.drop_index("idx_alerts_user_created", table_name="alerts")
