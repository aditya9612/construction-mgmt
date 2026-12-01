"""add_work_order_boq_indent_bom_links

Revision ID: 7b7c14becd03
Revises: f5a6b7c8d9e0
Create Date: 2026-12-01 01:48:00.183320
"""

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '7b7c14becd03'
down_revision = 'f5a6b7c8d9e0'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    # 1. Work Orders: start_date, end_date, payment_terms, boq_id
    if "work_orders" in existing_tables:
        wo_columns = {col["name"] for col in inspector.get_columns("work_orders")}

        if "start_date" not in wo_columns:
            op.add_column("work_orders", sa.Column("start_date", sa.Date(), nullable=True))

        if "end_date" not in wo_columns:
            op.add_column("work_orders", sa.Column("end_date", sa.Date(), nullable=True))

        if "payment_terms" not in wo_columns:
            op.add_column("work_orders", sa.Column("payment_terms", sa.String(255), nullable=True))

        if "boq_id" not in wo_columns:
            op.add_column("work_orders", sa.Column("boq_id", sa.Integer(), nullable=True))
            op.create_index("ix_work_orders_boq_id", "work_orders", ["boq_id"])
            op.create_foreign_key(
                "fk_work_orders_boq_id",
                "work_orders",
                "boq_items",
                ["boq_id"],
                ["id"],
                ondelete="SET NULL",
            )

    # 2. Material Issues: work_order_id
    if "material_issues" in existing_tables:
        mi_columns = {col["name"] for col in inspector.get_columns("material_issues")}

        if "work_order_id" not in mi_columns:
            op.add_column("material_issues", sa.Column("work_order_id", sa.Integer(), nullable=True))
            op.create_index("ix_material_issues_work_order_id", "material_issues", ["work_order_id"])
            op.create_foreign_key(
                "fk_material_issues_work_order_id",
                "material_issues",
                "work_orders",
                ["work_order_id"],
                ["id"],
                ondelete="SET NULL",
            )

    # 3. Site Requests (Material Indent): material_master_id, boq_item_id, unit, required_date, remarks
    if "site_requests" in existing_tables:
        sr_columns = {col["name"] for col in inspector.get_columns("site_requests")}

        if "material_master_id" not in sr_columns:
            op.add_column("site_requests", sa.Column("material_master_id", sa.Integer(), nullable=True))
            op.create_index("ix_site_requests_material_master_id", "site_requests", ["material_master_id"])
            op.create_foreign_key(
                "fk_site_requests_material_master_id",
                "site_requests",
                "material_master",
                ["material_master_id"],
                ["id"],
                ondelete="SET NULL",
            )

        if "boq_item_id" not in sr_columns:
            op.add_column("site_requests", sa.Column("boq_item_id", sa.Integer(), nullable=True))
            op.create_index("ix_site_requests_boq_item_id", "site_requests", ["boq_item_id"])
            op.create_foreign_key(
                "fk_site_requests_boq_item_id",
                "site_requests",
                "boq_items",
                ["boq_item_id"],
                ["id"],
                ondelete="SET NULL",
            )

        if "unit" not in sr_columns:
            op.add_column("site_requests", sa.Column("unit", sa.String(50), nullable=True))

        if "required_date" not in sr_columns:
            op.add_column("site_requests", sa.Column("required_date", sa.Date(), nullable=True))

        if "remarks" not in sr_columns:
            op.add_column("site_requests", sa.Column("remarks", sa.Text(), nullable=True))

    # 4. Purchase Orders: site_request_id
    if "purchase_orders" in existing_tables:
        po_columns = {col["name"] for col in inspector.get_columns("purchase_orders")}

        if "site_request_id" not in po_columns:
            op.add_column("purchase_orders", sa.Column("site_request_id", sa.Integer(), nullable=True))
            op.create_index("ix_purchase_orders_site_request_id", "purchase_orders", ["site_request_id"])
            op.create_foreign_key(
                "fk_purchase_orders_site_request_id",
                "purchase_orders",
                "site_requests",
                ["site_request_id"],
                ["id"],
                ondelete="SET NULL",
            )

    # 5. BOQ Material Estimates (BOM / Rate Analysis)
    if "boq_material_estimates" not in existing_tables:
        op.create_table(
            "boq_material_estimates",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("boq_item_id", sa.Integer(), sa.ForeignKey("boq_items.id", ondelete="CASCADE"), nullable=False),
            sa.Column("material_master_id", sa.Integer(), sa.ForeignKey("material_master.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("quantity_per_unit", sa.DECIMAL(18, 4), nullable=False, server_default="0"),
            sa.Column("total_estimated_quantity", sa.DECIMAL(18, 3), nullable=False, server_default="0"),
            sa.Column("unit", sa.String(50), nullable=True),
            sa.Column("estimated_rate", sa.DECIMAL(18, 2), nullable=False, server_default="0"),
            sa.Column("estimated_amount", sa.DECIMAL(18, 2), nullable=False, server_default="0"),
            sa.Column("notes", sa.String(500), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("boq_item_id", "material_master_id", name="uq_boq_material_estimate"),
        )
        op.create_index("ix_boq_material_estimates_boq_item_id", "boq_material_estimates", ["boq_item_id"])
        op.create_index("ix_boq_material_estimates_material_master_id", "boq_material_estimates", ["material_master_id"])


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    # 5. Drop BOQ Material Estimates
    if "boq_material_estimates" in existing_tables:
        op.drop_table("boq_material_estimates")

    # 4. Purchase Orders: drop site_request_id
    if "purchase_orders" in existing_tables:
        po_columns = {col["name"] for col in inspector.get_columns("purchase_orders")}
        if "site_request_id" in po_columns:
            try:
                op.drop_constraint("fk_purchase_orders_site_request_id", "purchase_orders", type_="foreignkey")
            except Exception:
                pass
            try:
                op.drop_index("ix_purchase_orders_site_request_id", table_name="purchase_orders")
            except Exception:
                pass
            op.drop_column("purchase_orders", "site_request_id")

    # 3. Site Requests: drop indent columns
    if "site_requests" in existing_tables:
        sr_columns = {col["name"] for col in inspector.get_columns("site_requests")}
        for col_name, fk_name, idx_name in [
            ("boq_item_id", "fk_site_requests_boq_item_id", "ix_site_requests_boq_item_id"),
            ("material_master_id", "fk_site_requests_material_master_id", "ix_site_requests_material_master_id"),
        ]:
            if col_name in sr_columns:
                try:
                    op.drop_constraint(fk_name, "site_requests", type_="foreignkey")
                except Exception:
                    pass
                try:
                    op.drop_index(idx_name, table_name="site_requests")
                except Exception:
                    pass
                op.drop_column("site_requests", col_name)
        for col_name in ["remarks", "required_date", "unit"]:
            if col_name in sr_columns:
                op.drop_column("site_requests", col_name)

    # 2. Material Issues: drop work_order_id
    if "material_issues" in existing_tables:
        mi_columns = {col["name"] for col in inspector.get_columns("material_issues")}
        if "work_order_id" in mi_columns:
            try:
                op.drop_constraint("fk_material_issues_work_order_id", "material_issues", type_="foreignkey")
            except Exception:
                pass
            try:
                op.drop_index("ix_material_issues_work_order_id", table_name="material_issues")
            except Exception:
                pass
            op.drop_column("material_issues", "work_order_id")

    # 1. Work Orders: drop boq_id, payment_terms, end_date, start_date
    if "work_orders" in existing_tables:
        wo_columns = {col["name"] for col in inspector.get_columns("work_orders")}
        if "boq_id" in wo_columns:
            try:
                op.drop_constraint("fk_work_orders_boq_id", "work_orders", type_="foreignkey")
            except Exception:
                pass
            try:
                op.drop_index("ix_work_orders_boq_id", table_name="work_orders")
            except Exception:
                pass
            op.drop_column("work_orders", "boq_id")
        for col_name in ["payment_terms", "end_date", "start_date"]:
            if col_name in wo_columns:
                op.drop_column("work_orders", col_name)
