"""add_phase2_indent_return_bill_breakup

Revision ID: 9d9e36dfef25
Revises: 7b7c14becd03
Create Date: 2026-12-01 09:15:00.000000
"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '9d9e36dfef25'
down_revision = '7b7c14becd03'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    # 1. Site Requests: fulfillment_mode, work_order_id
    if "site_requests" in existing_tables:
        sr_columns = {col["name"] for col in inspector.get_columns("site_requests")}

        if "fulfillment_mode" not in sr_columns:
            op.add_column("site_requests", sa.Column("fulfillment_mode", sa.String(30), nullable=True))

        if "work_order_id" not in sr_columns:
            op.add_column("site_requests", sa.Column("work_order_id", sa.Integer(), nullable=True))
            op.create_index("ix_site_requests_work_order_id", "site_requests", ["work_order_id"])
            op.create_foreign_key(
                "fk_site_requests_work_order_id",
                "site_requests",
                "work_orders",
                ["work_order_id"],
                ["id"],
                ondelete="SET NULL",
            )

    # 2. Site Request Items (Multi-item Indent support)
    if "site_request_items" not in existing_tables:
        op.create_table(
            "site_request_items",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("site_request_id", sa.Integer(), sa.ForeignKey("site_requests.id", ondelete="CASCADE"), nullable=False),
            sa.Column("material_master_id", sa.Integer(), sa.ForeignKey("material_master.id", ondelete="SET NULL"), nullable=True),
            sa.Column("boq_item_id", sa.Integer(), sa.ForeignKey("boq_items.id", ondelete="SET NULL"), nullable=True),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("quantity", sa.Float(), nullable=False),
            sa.Column("unit", sa.String(50), nullable=True),
            sa.Column("fulfilled_quantity", sa.Float(), nullable=False, server_default="0"),
            sa.Column("status", sa.String(20), nullable=False, server_default="Pending"),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_site_request_items_site_request_id", "site_request_items", ["site_request_id"])
        op.create_index("ix_site_request_items_material_master_id", "site_request_items", ["material_master_id"])
        op.create_index("ix_site_request_items_boq_item_id", "site_request_items", ["boq_item_id"])

    # 3. Material Issues: parent_issue_id (for Material Returns linked to original MIN)
    if "material_issues" in existing_tables:
        mi_columns = {col["name"] for col in inspector.get_columns("material_issues")}

        if "parent_issue_id" not in mi_columns:
            op.add_column("material_issues", sa.Column("parent_issue_id", sa.Integer(), nullable=True))
            op.create_index("ix_material_issues_parent_issue_id", "material_issues", ["parent_issue_id"])
            op.create_foreign_key(
                "fk_material_issues_parent_issue_id",
                "material_issues",
                "material_issues",
                ["parent_issue_id"],
                ["id"],
                ondelete="SET NULL",
            )

    # 4. RA Bills: material_deduction, other_deduction breakup columns
    if "ra_bills" in existing_tables:
        ra_columns = {col["name"] for col in inspector.get_columns("ra_bills")}

        if "material_deduction" not in ra_columns:
            op.add_column("ra_bills", sa.Column("material_deduction", sa.DECIMAL(18, 2), nullable=True))

        if "other_deduction" not in ra_columns:
            op.add_column("ra_bills", sa.Column("other_deduction", sa.DECIMAL(18, 2), nullable=True))


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    if "ra_bills" in existing_tables:
        ra_columns = {col["name"] for col in inspector.get_columns("ra_bills")}
        for col_name in ["other_deduction", "material_deduction"]:
            if col_name in ra_columns:
                op.drop_column("ra_bills", col_name)

    if "material_issues" in existing_tables:
        mi_columns = {col["name"] for col in inspector.get_columns("material_issues")}
        if "parent_issue_id" in mi_columns:
            try:
                op.drop_constraint("fk_material_issues_parent_issue_id", "material_issues", type_="foreignkey")
            except Exception:
                pass
            try:
                op.drop_index("ix_material_issues_parent_issue_id", table_name="material_issues")
            except Exception:
                pass
            op.drop_column("material_issues", "parent_issue_id")

    if "site_request_items" in existing_tables:
        op.drop_table("site_request_items")

    if "site_requests" in existing_tables:
        sr_columns = {col["name"] for col in inspector.get_columns("site_requests")}
        if "work_order_id" in sr_columns:
            try:
                op.drop_constraint("fk_site_requests_work_order_id", "site_requests", type_="foreignkey")
            except Exception:
                pass
            try:
                op.drop_index("ix_site_requests_work_order_id", table_name="site_requests")
            except Exception:
                pass
            op.drop_column("site_requests", "work_order_id")
        if "fulfillment_mode" in sr_columns:
            op.drop_column("site_requests", "fulfillment_mode")
