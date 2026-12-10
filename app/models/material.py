from datetime import datetime
from decimal import Decimal
from typing import List, Optional
from sqlalchemy import Column, Integer

from sqlalchemy import (
    Boolean,
    DateTime,
    Date,
    ForeignKey,
    Index,
    String,
    DECIMAL,
    UniqueConstraint,
    Enum as SqlEnum,
    text,
    CheckConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.models.base import Base, TimestampMixin
from app.core.enums import IssueType, TransactionType, RateType

# ================= MATERIAL =================


class Material(Base, TimestampMixin):
    __tablename__ = "materials"

    id: Mapped[int] = mapped_column(primary_key=True)

    material_code = mapped_column(
        String(20),
        unique=True,
        index=True,
    )

    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.id"),
        nullable=False,
    )

    # NEW LINK WITH MASTER DATA
    material_master_id: Mapped[int] = mapped_column(
        ForeignKey(
            "material_master.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
        index=True,
    )

    material_master = relationship(
        "MaterialMaster",
        back_populates="materials",
        lazy="joined",
    )

    is_deleted: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
    )

    # KEEP THESE FOR NOW (Backward Compatibility)
    material_name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )

    category: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )

    unit_id = Column(
        Integer,
        ForeignKey("units.id"),
        nullable=False,
    )

    unit = relationship(
        "Unit",
        lazy="selectin",
    )

    supplier_id: Mapped[int] = mapped_column(
        ForeignKey("suppliers.id"),
        nullable=False,
    )

    supplier = relationship(
        "Supplier",
        lazy="selectin",
    )

    rate_type: Mapped[RateType] = mapped_column(
        SqlEnum(
            RateType,
            name="rate_type_enum",
            create_constraint=True,
            native_enum=False,
        ),
        nullable=False,
    )

    purchase_rate: Mapped[Decimal] = mapped_column(
        DECIMAL(18, 2),
        nullable=False,
    )

    quantity_purchased: Mapped[Decimal] = mapped_column(
        DECIMAL(18, 3),
        nullable=False,
        server_default=text("0.000"),
    )

    quantity_used: Mapped[Decimal] = mapped_column(
        DECIMAL(18, 3),
        nullable=False,
        server_default=text("0.000"),
    )

    remaining_stock: Mapped[Decimal] = mapped_column(
        DECIMAL(18, 3),
        nullable=False,
        server_default=text("0.000"),
    )

    payment_given: Mapped[Decimal] = mapped_column(
        DECIMAL(18, 2),
        nullable=False,
        server_default=text("0.00"),
    )

    payment_pending: Mapped[Decimal] = mapped_column(
        DECIMAL(18, 2),
        nullable=False,
        server_default=text("0.00"),
    )

    total_amount: Mapped[Decimal] = mapped_column(
        DECIMAL(18, 2),
        nullable=False,
        server_default=text("0.00"),
    )

    advance_amount: Mapped[Decimal] = mapped_column(
        DECIMAL(18, 2),
        nullable=False,
        server_default=text("0.00"),
    )

    minimum_stock_level: Mapped[Decimal] = mapped_column(
        DECIMAL(18, 3),
        nullable=False,
        server_default=text("0.000"),
    )

    usages: Mapped[List["MaterialUsage"]] = relationship(
        "MaterialUsage",
        back_populates="material",
        cascade="all, delete",
    )

    transactions: Mapped[List["MaterialTransaction"]] = relationship(
        "MaterialTransaction",
        back_populates="material",
        cascade="all, delete",
    )

    ledger_entries: Mapped[List["MaterialLedger"]] = relationship(
        "MaterialLedger",
        back_populates="material",
        cascade="all, delete",
    )

    @property
    def avg_rate(self):
        if self.quantity_purchased and self.quantity_purchased > Decimal("0"):
            return self.total_amount / self.quantity_purchased
        return Decimal("0.00")

    @property
    def alert_type(self):
        if self.remaining_stock <= Decimal("0"):
            return "OUT_OF_STOCK"

        if self.remaining_stock <= self.minimum_stock_level:
            return "LOW_STOCK"

        return "IN_STOCK"

    __table_args__ = (
        Index("idx_material_project", "project_id"),
        Index("idx_material_deleted", "is_deleted"),
        Index("idx_material_supplier", "supplier_id"),
        UniqueConstraint(
            "project_id",
            "material_master_id",
            "supplier_id",
            name="uq_project_master_supplier",
        ),
        CheckConstraint(
            "remaining_stock >= 0",
            name="check_stock_not_negative",
        ),
        CheckConstraint(
            "minimum_stock_level >= 0",
            name="check_min_stock_not_negative",
        ),
    )


# ================= MATERIAL USAGE =================
class MaterialUsage(Base, TimestampMixin):
    __tablename__ = "material_usage"

    id: Mapped[int] = mapped_column(primary_key=True)

    material_id: Mapped[int] = mapped_column(
        ForeignKey("materials.id", ondelete="CASCADE")
    )
    material = relationship("Material", back_populates="usages")

    boq_item_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("boq_items.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))

    task_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True, index=True
    )
    task = relationship("Task")

    quantity_used: Mapped[Decimal] = mapped_column(DECIMAL(18, 3), nullable=False)

    usage_date: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (Index("idx_usage_material", "material_id"),)


# ================= MATERIAL TRANSACTION =================
class MaterialTransaction(Base, TimestampMixin):
    __tablename__ = "material_transactions"

    id: Mapped[int] = mapped_column(primary_key=True)

    material_id: Mapped[int] = mapped_column(
        ForeignKey("materials.id", ondelete="CASCADE")
    )
    material = relationship("Material", back_populates="transactions")

    boq_item_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("boq_items.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    project_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("projects.id"), nullable=True
    )

    task_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True, index=True
    )
    task = relationship("Task")

    type: Mapped[TransactionType] = mapped_column(
        SqlEnum(
            TransactionType,
            name="transaction_type_enum",
            create_constraint=True,
            native_enum=False,
        )
    )

    quantity: Mapped[Decimal] = mapped_column(DECIMAL(18, 3), nullable=False)

    rate: Mapped[Decimal] = mapped_column(DECIMAL(18, 2), server_default=text("0.00"))

    total_amount: Mapped[Decimal] = mapped_column(
        DECIMAL(18, 2), server_default=text("0.00")
    )

    amount_paid: Mapped[Decimal] = mapped_column(
        DECIMAL(18, 2), server_default=text("0.00")
    )

    payment_pending: Mapped[Decimal] = mapped_column(
        DECIMAL(18, 2), server_default=text("0.00")
    )

    issue_type: Mapped[IssueType] = mapped_column(
        SqlEnum(
            IssueType,
            name="issue_type_enum",
            create_constraint=True,
            native_enum=False,
        ),
        default=IssueType.SYSTEM,
    )

    reference_id: Mapped[Optional[str]] = mapped_column(String(100))
    remarks: Mapped[Optional[str]] = mapped_column(String(255))

    journal_entry_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("journal_entries.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    idempotency_key: Mapped[Optional[str]] = mapped_column(
        String(255), nullable=True, unique=True, index=True
    )

    request_hash: Mapped[Optional[str]] = mapped_column(
        String(64), nullable=True
    )

    transaction_date = mapped_column(
        Date, nullable=False, server_default=text("(CURRENT_DATE)")
    )

    __table_args__ = (
        Index("idx_tx_material", "material_id"),
        Index("idx_tx_project", "project_id"),
        Index("idx_tx_reference", "reference_id"),
    )


# ================= SUPPLIER =================


class Supplier(Base, TimestampMixin):
    __tablename__ = "suppliers"

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("companies.id", ondelete="RESTRICT"), index=True)

    supplier_name: Mapped[str] = mapped_column(String(255), nullable=False)
    contact_person: Mapped[Optional[str]] = mapped_column(String(255))
    phone_email: Mapped[Optional[str]] = mapped_column(String(100))

    gst_number: Mapped[Optional[str]] = mapped_column(String(20))
    address: Mapped[Optional[str]] = mapped_column(String(255))

    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False)

    supplier_materials = relationship(
        "SupplierMaterial",
        back_populates="supplier",
        cascade="all, delete-orphan",
    )


class SupplierMaterial(Base, TimestampMixin):
    """Catalog mapping between a Supplier and the MaterialMaster items they supply."""

    __tablename__ = "supplier_materials"

    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("companies.id", ondelete="CASCADE"), nullable=True, index=True
    )
    supplier_id: Mapped[int] = mapped_column(
        ForeignKey("suppliers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    material_master_id: Mapped[int] = mapped_column(
        ForeignKey("material_master.id", ondelete="CASCADE"), nullable=False, index=True
    )
    default_rate: Mapped[Optional[Decimal]] = mapped_column(DECIMAL(18, 2), nullable=True)
    lead_time_days: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("1"), nullable=False
    )

    supplier = relationship("Supplier", back_populates="supplier_materials")
    material_master = relationship("MaterialMaster", lazy="selectin")

    __table_args__ = (
        UniqueConstraint(
            "supplier_id",
            "material_master_id",
            name="uq_supplier_material_master",
        ),
        Index("idx_supplier_materials_comp_mat", "company_id", "material_master_id"),
    )


# ================= PURCHASE ORDER =================


class PurchaseOrder(Base, TimestampMixin):
    __tablename__ = "purchase_orders"

    id: Mapped[int] = mapped_column(primary_key=True)

    company_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("companies.id"),
        nullable=True,
        index=True,
    )
    po_number: Mapped[Optional[str]] = mapped_column(
        String(50),
        unique=True,
        index=True,
        nullable=True,
    )
    is_company_wide: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("0"),
    )

    boq_item_id = Column(
        Integer,
        ForeignKey("boq_items.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    site_request_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("site_requests.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"))
    project_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("projects.id"),
        nullable=True,
        index=True,
    )
    material_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("materials.id"),
        nullable=True,
    )

    material_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    quantity: Mapped[Optional[Decimal]] = mapped_column(DECIMAL(18, 3), nullable=True)
    rate: Mapped[Optional[Decimal]] = mapped_column(DECIMAL(18, 2), nullable=True)
    total_amount: Mapped[Optional[Decimal]] = mapped_column(DECIMAL(18, 2), nullable=True)

    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False)

    status: Mapped[str] = mapped_column(
        String(50), nullable=False, default="CREATED", server_default=text("'CREATED'")
    )
    approved_by_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id"),
        nullable=True,
    )
    approved_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime,
        nullable=True,
    )
    overrun_reason: Mapped[Optional[str]] = mapped_column(
        String(500),
        nullable=True,
    )

    supplier = relationship("Supplier", lazy="selectin")
    project = relationship("Project", lazy="selectin")
    material = relationship("Material", lazy="selectin")
    site_request = relationship("SiteRequest", lazy="selectin")
    items = relationship(
        "PurchaseOrderItem",
        back_populates="purchase_order",
        cascade="all, delete-orphan",
        lazy="selectin",
    )

    __table_args__ = (Index("idx_po_project", "project_id"),)


# ================= TRANSFER =================
class MaterialTransfer(Base, TimestampMixin):
    __tablename__ = "material_transfers"

    id: Mapped[int] = mapped_column(primary_key=True)

    material_id: Mapped[int] = mapped_column(ForeignKey("materials.id"))
    material = relationship("Material", lazy="joined")

    from_project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))
    to_project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"))

    quantity: Mapped[Decimal] = mapped_column(DECIMAL(18, 3), nullable=False)
    status: Mapped[str] = mapped_column(String(50), default="PENDING")

    reference_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)

    __table_args__ = (Index("idx_transfer_material", "material_id"),)


# ================= LEDGER =================
class MaterialLedger(Base, TimestampMixin):
    __tablename__ = "material_ledger"

    id: Mapped[int] = mapped_column(primary_key=True)

    boq_item_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("boq_items.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    material_id: Mapped[int] = mapped_column(
        ForeignKey("materials.id", ondelete="CASCADE")
    )
    material = relationship("Material", back_populates="ledger_entries")

    type: Mapped[TransactionType] = mapped_column(
        SqlEnum(
            TransactionType,
            name="ledger_type_enum",
            create_constraint=True,
            native_enum=False,
        )
    )

    quantity: Mapped[Decimal] = mapped_column(
        DECIMAL(18, 3), default=Decimal("0.000"), nullable=False
    )
    rate: Mapped[Decimal] = mapped_column(DECIMAL(18, 2), default=Decimal("0"))

    total_amount: Mapped[Decimal] = mapped_column(DECIMAL(18, 2), default=Decimal("0"))
    amount_paid: Mapped[Decimal] = mapped_column(DECIMAL(18, 2), default=Decimal("0"))
    payment_pending: Mapped[Decimal] = mapped_column(
        DECIMAL(18, 2), default=Decimal("0")
    )

    issue_type: Mapped[IssueType] = mapped_column(
        SqlEnum(
            IssueType,
            name="ledger_issue_type_enum",
            create_constraint=True,
            native_enum=False,
        ),
        default=IssueType.SYSTEM,
    )

    project_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("projects.id"), nullable=True
    )

    reference_id: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    remarks: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    transaction_date = mapped_column(
        Date, nullable=False, server_default=text("(CURRENT_DATE)")
    )

    __table_args__ = (
        Index("idx_ledger_material", "material_id"),
        Index("idx_ledger_reference", "reference_id"),
    )
