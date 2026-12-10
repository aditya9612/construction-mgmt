"""add_delayed_cancelled_to_project_status

Revision ID: d5e6f7a8b9c0
Revises: c4d5e6f7a8b9
Create Date: 2026-12-10 13:20:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "d5e6f7a8b9c0"
down_revision = "c4d5e6f7a8b9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    if "projects" in existing_tables:
        if dialect == "mysql":
            col_type = bind.execute(
                sa.text(
                    "SELECT COLUMN_TYPE FROM INFORMATION_SCHEMA.COLUMNS "
                    "WHERE TABLE_SCHEMA = DATABASE() "
                    "AND TABLE_NAME = 'projects' AND COLUMN_NAME = 'status'"
                )
            ).scalar()
            col_str = str(col_type or "").upper()
            if "'DELAYED'" not in col_str or "'CANCELLED'" not in col_str:
                op.execute(
                    sa.text(
                        "ALTER TABLE projects MODIFY COLUMN status "
                        "ENUM('PLANNED','ONGOING','COMPLETED','ON_HOLD','DELAYED','CANCELLED') "
                        "NOT NULL DEFAULT 'PLANNED'"
                    )
                )
        elif dialect == "postgresql":
            with op.get_context().autocommit_block():
                op.execute(sa.text("ALTER TYPE projectstatus ADD VALUE IF NOT EXISTS 'DELAYED'"))
                op.execute(sa.text("ALTER TYPE projectstatus ADD VALUE IF NOT EXISTS 'CANCELLED'"))

    if "supplier_materials" not in existing_tables:
        op.create_table(
            "supplier_materials",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column(
                "company_id",
                sa.Integer(),
                sa.ForeignKey("companies.id", ondelete="CASCADE"),
                nullable=True,
            ),
            sa.Column(
                "supplier_id",
                sa.Integer(),
                sa.ForeignKey("suppliers.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "material_master_id",
                sa.Integer(),
                sa.ForeignKey("material_master.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("default_rate", sa.DECIMAL(18, 2), nullable=True),
            sa.Column("lead_time_days", sa.Integer(), nullable=True),
            sa.Column(
                "is_active",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("1"),
            ),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.UniqueConstraint(
                "supplier_id",
                "material_master_id",
                name="uq_supplier_material_master",
            ),
        )
        op.create_index("ix_supplier_materials_company_id", "supplier_materials", ["company_id"])
        op.create_index("ix_supplier_materials_supplier_id", "supplier_materials", ["supplier_id"])
        op.create_index(
            "ix_supplier_materials_material_master_id",
            "supplier_materials",
            ["material_master_id"],
        )
        op.create_index(
            "idx_supplier_materials_comp_mat",
            "supplier_materials",
            ["company_id", "material_master_id"],
        )


def downgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    if "supplier_materials" in existing_tables:
        op.drop_table("supplier_materials")

    if "projects" not in existing_tables:
        return

    if dialect == "mysql":
        col_type = bind.execute(
            sa.text(
                "SELECT COLUMN_TYPE FROM INFORMATION_SCHEMA.COLUMNS "
                "WHERE TABLE_SCHEMA = DATABASE() "
                "AND TABLE_NAME = 'projects' AND COLUMN_NAME = 'status'"
            )
        ).scalar()
        col_str = str(col_type or "").upper()
        if "'DELAYED'" in col_str or "'CANCELLED'" in col_str:
            # Map extended enum rows back safely before narrowing the ENUM definition.
            op.execute(sa.text("UPDATE projects SET status = 'ONGOING' WHERE status = 'DELAYED'"))
            op.execute(sa.text("UPDATE projects SET status = 'ON_HOLD' WHERE status = 'CANCELLED'"))
            op.execute(
                sa.text(
                    "ALTER TABLE projects MODIFY COLUMN status "
                    "ENUM('PLANNED','ONGOING','COMPLETED','ON_HOLD') "
                    "NOT NULL DEFAULT 'PLANNED'"
                )
            )
