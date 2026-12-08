"""upgrade_dpr_sections_and_checklists

Revision ID: c4d5e6f7a8b9
Revises: a2b3c4d5e6f7
Create Date: 2026-12-08 09:12:00.000000
"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "c4d5e6f7a8b9"
down_revision = "a2b3c4d5e6f7"
branch_labels = None
depends_on = None


def _add_col_if_missing(inspector, table_name: str, col: sa.Column) -> None:
    cols = {c["name"] for c in inspector.get_columns(table_name)}
    if col.name not in cols:
        op.add_column(table_name, col)


def _drop_col_if_present(inspector, table_name: str, col_name: str) -> None:
    cols = {c["name"] for c in inspector.get_columns(table_name)}
    if col_name in cols:
        op.drop_column(table_name, col_name)


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    if "daily_site_reports" in existing_tables:
        new_dsr_cols = [
            sa.Column("site_engineer_id", sa.Integer(), nullable=True),
            sa.Column("project_manager_id", sa.Integer(), nullable=True),
            sa.Column("working_hours", sa.DECIMAL(5, 2), nullable=True),
            sa.Column("shift", sa.String(50), nullable=True),
            sa.Column("safety_checklist", sa.JSON(), nullable=True),
            sa.Column("today_work_summary", sa.Text(), nullable=True),
            sa.Column("pending_work_details", sa.Text(), nullable=True),
            sa.Column("reasons_for_delay", sa.Text(), nullable=True),
            sa.Column("additional_material_required", sa.Text(), nullable=True),
            sa.Column("additional_labour_required", sa.Text(), nullable=True),
            sa.Column("tomorrow_priority_work", sa.Text(), nullable=True),
            sa.Column("client_pm_remarks", sa.Text(), nullable=True),
            sa.Column("checked_by_id", sa.Integer(), nullable=True),
            sa.Column("checked_at", sa.DateTime(), nullable=True),
            sa.Column("checked_remarks", sa.Text(), nullable=True),
            sa.Column("approved_by_id", sa.Integer(), nullable=True),
            sa.Column("approved_at", sa.DateTime(), nullable=True),
            sa.Column("approved_remarks", sa.Text(), nullable=True),
            sa.Column("rejected_by_id", sa.Integer(), nullable=True),
            sa.Column("rejected_at", sa.DateTime(), nullable=True),
            sa.Column("rejection_remarks", sa.Text(), nullable=True),
        ]
        for col in new_dsr_cols:
            _add_col_if_missing(inspector, "daily_site_reports", col)

    if "work_activities" in existing_tables:
        _add_col_if_missing(
            inspector, "work_activities", sa.Column("location", sa.String(255), nullable=True)
        )

    if "checklist_logs" in existing_tables:
        _add_col_if_missing(
            inspector, "checklist_logs", sa.Column("checklist_item_id", sa.Integer(), nullable=True)
        )
        _add_col_if_missing(
            inspector, "checklist_logs", sa.Column("log_date", sa.Date(), nullable=True)
        )
        _add_col_if_missing(
            inspector, "checklist_logs", sa.Column("item_statuses", sa.JSON(), nullable=True)
        )

    if "dsr_work_plans" not in existing_tables:
        op.create_table(
            "dsr_work_plans",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "dsr_id",
                sa.Integer(),
                sa.ForeignKey("daily_site_reports.id", ondelete="CASCADE"),
                nullable=False,
                index=True,
            ),
            sa.Column("activity_name", sa.String(255), nullable=False),
            sa.Column("location", sa.String(255), nullable=True),
            sa.Column("target_quantity", sa.DECIMAL(18, 2), nullable=False, server_default="0.00"),
            sa.Column("unit", sa.String(50), nullable=True),
            sa.Column(
                "responsible_person_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("responsible_person_name", sa.String(255), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )

    if "dsr_labour_plans" not in existing_tables:
        op.create_table(
            "dsr_labour_plans",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column(
                "dsr_id",
                sa.Integer(),
                sa.ForeignKey("daily_site_reports.id", ondelete="CASCADE"),
                nullable=False,
                index=True,
            ),
            sa.Column(
                "labour_type_id",
                sa.Integer(),
                sa.ForeignKey("labour_types.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("labour_category", sa.String(100), nullable=False),
            sa.Column("required_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("present_count", sa.Integer(), nullable=True),
            sa.Column("remarks", sa.String(255), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    if "dsr_labour_plans" in existing_tables:
        op.drop_table("dsr_labour_plans")
    if "dsr_work_plans" in existing_tables:
        op.drop_table("dsr_work_plans")

    if "checklist_logs" in existing_tables:
        for c in ("item_statuses", "log_date", "checklist_item_id"):
            _drop_col_if_present(inspector, "checklist_logs", c)

    if "work_activities" in existing_tables:
        _drop_col_if_present(inspector, "work_activities", "location")

    if "daily_site_reports" in existing_tables:
        for c in (
            "rejection_remarks",
            "rejected_at",
            "rejected_by_id",
            "approved_remarks",
            "approved_at",
            "approved_by_id",
            "checked_remarks",
            "checked_at",
            "checked_by_id",
            "client_pm_remarks",
            "tomorrow_priority_work",
            "additional_labour_required",
            "additional_material_required",
            "reasons_for_delay",
            "pending_work_details",
            "today_work_summary",
            "safety_checklist",
            "shift",
            "working_hours",
            "project_manager_id",
            "site_engineer_id",
        ):
            _drop_col_if_present(inspector, "daily_site_reports", c)
