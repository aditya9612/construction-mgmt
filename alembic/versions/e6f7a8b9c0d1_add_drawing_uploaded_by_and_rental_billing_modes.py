"""add_drawing_uploaded_by_and_rental_billing_modes

Revision ID: e6f7a8b9c0d1
Revises: d5e6f7a8b9c0
Create Date: 2026-12-10 18:45:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "e6f7a8b9c0d1"
down_revision = "d5e6f7a8b9c0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    # 1. Add uploaded_by_user_id to drawing_documents + backfill from approvals
    if "drawing_documents" in existing_tables:
        drawing_cols = {c["name"] for c in inspector.get_columns("drawing_documents")}
        if "uploaded_by_user_id" not in drawing_cols:
            op.add_column(
                "drawing_documents",
                sa.Column("uploaded_by_user_id", sa.Integer(), nullable=True),
            )

        existing_indexes = {idx["name"] for idx in inspector.get_indexes("drawing_documents")}
        if "ix_drawing_documents_uploaded_by_user_id" not in existing_indexes:
            op.create_index(
                "ix_drawing_documents_uploaded_by_user_id",
                "drawing_documents",
                ["uploaded_by_user_id"],
            )

        existing_fks = {fk["name"] for fk in inspector.get_foreign_keys("drawing_documents")}
        if "fk_drawing_documents_uploaded_by_user" not in existing_fks and "users" in existing_tables:
            op.create_foreign_key(
                "fk_drawing_documents_uploaded_by_user",
                "drawing_documents",
                "users",
                ["uploaded_by_user_id"],
                ["id"],
                ondelete="SET NULL",
            )

        if "approvals" in existing_tables and "users" in existing_tables:
            op.execute(
                sa.text(
                    "UPDATE drawing_documents "
                    "SET uploaded_by_user_id = ("
                    "  SELECT a.requested_by FROM approvals a "
                    "  WHERE a.entity_type = 'drawing' "
                    "    AND a.entity_id = drawing_documents.id "
                    "    AND a.requested_by IN (SELECT id FROM users) "
                    "  ORDER BY a.id ASC LIMIT 1"
                    ") "
                    "WHERE uploaded_by_user_id IS NULL"
                )
            )

    # 2. Extend equipment_rental.billing_mode ENUM and add nullable total_hours
    if "equipment_rental" in existing_tables:
        rental_cols = {c["name"] for c in inspector.get_columns("equipment_rental")}
        if "total_hours" not in rental_cols:
            op.add_column(
                "equipment_rental",
                sa.Column("total_hours", sa.DECIMAL(10, 2), nullable=True),
            )

        if dialect == "mysql":
            col_type = bind.execute(
                sa.text(
                    "SELECT COLUMN_TYPE FROM INFORMATION_SCHEMA.COLUMNS "
                    "WHERE TABLE_SCHEMA = DATABASE() "
                    "AND TABLE_NAME = 'equipment_rental' AND COLUMN_NAME = 'billing_mode'"
                )
            ).scalar()
            col_str = str(col_type or "").upper()
            if (
                "'PER_WEEK'" not in col_str
                or "'PER_MONTH'" not in col_str
                or "'PER_HOUR'" not in col_str
            ):
                op.execute(
                    sa.text(
                        "ALTER TABLE equipment_rental MODIFY COLUMN billing_mode "
                        "ENUM('PER_DAY','PER_WEEK','PER_MONTH','PER_HOUR','LUMP_SUM') "
                        "NULL DEFAULT NULL"
                    )
                )
        elif dialect == "postgresql":
            with op.get_context().autocommit_block():
                op.execute(sa.text("ALTER TYPE rentalbillingmode ADD VALUE IF NOT EXISTS 'PER_WEEK'"))
                op.execute(sa.text("ALTER TYPE rentalbillingmode ADD VALUE IF NOT EXISTS 'PER_MONTH'"))
                op.execute(sa.text("ALTER TYPE rentalbillingmode ADD VALUE IF NOT EXISTS 'PER_HOUR'"))


def downgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    if "equipment_rental" in existing_tables:
        if dialect == "mysql":
            col_type = bind.execute(
                sa.text(
                    "SELECT COLUMN_TYPE FROM INFORMATION_SCHEMA.COLUMNS "
                    "WHERE TABLE_SCHEMA = DATABASE() "
                    "AND TABLE_NAME = 'equipment_rental' AND COLUMN_NAME = 'billing_mode'"
                )
            ).scalar()
            col_str = str(col_type or "").upper()
            if "'PER_WEEK'" in col_str or "'PER_MONTH'" in col_str or "'PER_HOUR'" in col_str:
                op.execute(
                    sa.text(
                        "UPDATE equipment_rental "
                        "SET billing_mode = 'PER_DAY' "
                        "WHERE billing_mode IN ('PER_WEEK', 'PER_MONTH', 'PER_HOUR')"
                    )
                )
                op.execute(
                    sa.text(
                        "ALTER TABLE equipment_rental MODIFY COLUMN billing_mode "
                        "ENUM('PER_DAY','LUMP_SUM') NULL DEFAULT NULL"
                    )
                )

        rental_cols = {c["name"] for c in inspector.get_columns("equipment_rental")}
        if "total_hours" in rental_cols:
            op.drop_column("equipment_rental", "total_hours")

    if "drawing_documents" in existing_tables:
        existing_fks = {fk["name"] for fk in inspector.get_foreign_keys("drawing_documents")}
        if "fk_drawing_documents_uploaded_by_user" in existing_fks:
            op.drop_constraint(
                "fk_drawing_documents_uploaded_by_user",
                "drawing_documents",
                type_="foreignkey",
            )

        existing_indexes = {idx["name"] for idx in inspector.get_indexes("drawing_documents")}
        if "ix_drawing_documents_uploaded_by_user_id" in existing_indexes:
            op.drop_index(
                "ix_drawing_documents_uploaded_by_user_id",
                table_name="drawing_documents",
            )

        drawing_cols = {c["name"] for c in inspector.get_columns("drawing_documents")}
        if "uploaded_by_user_id" in drawing_cols:
            op.drop_column("drawing_documents", "uploaded_by_user_id")
