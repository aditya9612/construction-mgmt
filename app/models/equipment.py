from datetime import date, datetime
from decimal import Decimal
from typing import List, Optional

from pydantic import Field
from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    DECIMAL,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Enum as SqlEnum,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.core.enums import PurchaseType
from app.core.enums import EquipmentCondition, EquipmentStatus, RentalBillingMode
from app.models.base import Base, TimestampMixin
from app.schemas.base import BaseSchema


class Equipment(Base, TimestampMixin):
    __tablename__ = "equipment"

    __table_args__ = (
        CheckConstraint(
            "working_hours >= 0",
            name="check_working_hours_positive",
        ),
        CheckConstraint(
            "fuel_used >= 0",
            name="check_fuel_used_positive",
        ),
        CheckConstraint(
            "rental_cost >= 0",
            name="check_equipment_rental_cost_positive",
        ),
        Index(
            "ix_equipment_code_unique_active",
            "equipment_code",
            unique=True,
            postgresql_where=text("is_deleted = false"),
        ),
        Index(
            "ix_equipment_project_condition",
            "project_id",
            "condition",
        ),
        Index(
            "ix_equipment_company_project",
            "company_id",
            "project_id",
        ),
    )

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        autoincrement=True,
    )

    company_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("companies.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )

    project_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("projects.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    equipment_name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        index=True,
    )

    equipment_code: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        index=True,
    )

    operator_name: Mapped[Optional[str]] = mapped_column(
        String(255),
        nullable=True,
    )

    working_hours: Mapped[Decimal] = mapped_column(
        DECIMAL(10, 2),
        nullable=False,
        default=0,
    )

    fuel_used: Mapped[Decimal] = mapped_column(
        DECIMAL(10, 2),
        nullable=False,
        default=0,
    )

    condition: Mapped[Optional[EquipmentCondition]] = mapped_column(
        SqlEnum(EquipmentCondition),
        nullable=True,
        index=True,
    )

    rental_cost: Mapped[Decimal] = mapped_column(
        DECIMAL(10, 2),
        nullable=False,
        default=0,
    )

    maintenance_date: Mapped[Optional[date]] = mapped_column(
        Date,
        nullable=True,
        index=True,
    )

    # Main Status
    status: Mapped[EquipmentStatus] = mapped_column(
        SqlEnum(EquipmentStatus),
        default=EquipmentStatus.AVAILABLE,
        nullable=False,
        index=True,
    )

    is_deleted: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        index=True,
    )

    deleted_at: Mapped[Optional[date]] = mapped_column(
        Date,
        nullable=True,
    )

    deleted_by: Mapped[Optional[int]] = mapped_column(
        Integer,
        nullable=True,
    )

    # Relationships
    usages: Mapped[List["EquipmentUsage"]] = relationship(
        "EquipmentUsage",
        back_populates="equipment",
        cascade="all, delete-orphan",
        lazy="selectin",
    )

    maintenances: Mapped[List["EquipmentMaintenance"]] = relationship(
        "EquipmentMaintenance",
        back_populates="equipment",
        cascade="all, delete-orphan",
        lazy="selectin",
    )

    rentals: Mapped[List["EquipmentRental"]] = relationship(
        "EquipmentRental",
        back_populates="equipment",
        cascade="all, delete-orphan",
        lazy="selectin",
    )

    audit_logs: Mapped[List["EquipmentAuditLog"]] = relationship(
        "EquipmentAuditLog",
        back_populates="equipment",
        cascade="all, delete-orphan",
        lazy="selectin",
    )

    def __repr__(self):
        return (
            f"<Equipment "
            f"id={self.id} "
            f"code={self.equipment_code} "
            f"status={self.status}>"
        )


class EquipmentUsage(Base, TimestampMixin):
    __tablename__ = "equipment_usage"

    __table_args__ = (
        CheckConstraint(
            "working_hours >= 0",
            name="check_usage_hours_positive",
        ),
        CheckConstraint(
            "fuel_used >= 0",
            name="check_usage_fuel_positive",
        ),
        UniqueConstraint(
            "equipment_id",
            "usage_date",
            name="uq_equipment_usage_date",
        ),
        Index(
            "ix_equipment_usage_date",
            "equipment_id",
            "usage_date",
        ),
    )

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
    )

    equipment_id: Mapped[int] = mapped_column(
        ForeignKey("equipment.id", ondelete="CASCADE"),
        index=True,
    )

    equipment: Mapped["Equipment"] = relationship(
        back_populates="usages",
        lazy="selectin",
    )

    boq_item_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("boq_items.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    working_hours: Mapped[Decimal] = mapped_column(
        DECIMAL(10, 2),
        nullable=False,
    )

    fuel_used: Mapped[Decimal] = mapped_column(
        DECIMAL(10, 2),
        nullable=False,
    )

    usage_date: Mapped[date] = mapped_column(
        Date,
        nullable=False,
        index=True,
    )

    notes: Mapped[Optional[str]] = mapped_column(
        String(500),
    )

    rental_rate_at_usage: Mapped[Optional[Decimal]] = mapped_column(
        DECIMAL(10, 2),
        nullable=True,
    )

    cost: Mapped[Optional[Decimal]] = mapped_column(
        DECIMAL(12, 2),
        nullable=True,
    )

    fuel_cost: Mapped[Optional[Decimal]] = mapped_column(
        DECIMAL(12, 2),
        nullable=True,
    )


class EquipmentMaintenance(Base, TimestampMixin):
    __tablename__ = "equipment_maintenance"

    __table_args__ = (
        Index(
            "ix_equipment_maintenance_date",
            "equipment_id",
            "maintenance_date",
        ),
    )

    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.id"),
        nullable=False,
    )

    boq_item_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("boq_items.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
    )

    equipment_id: Mapped[int] = mapped_column(
        ForeignKey("equipment.id", ondelete="CASCADE"),
        index=True,
    )

    description: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )

    maintenance_date: Mapped[date] = mapped_column(
        Date,
        nullable=False,
    )

    cost: Mapped[Optional[Decimal]] = mapped_column(
        DECIMAL(10, 2),
    )

    next_maintenance_date: Mapped[Optional[date]] = mapped_column(
        Date,
    )

    is_completed: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        nullable=False,
        index=True,
    )

    completed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime,
        nullable=True,
    )

    equipment: Mapped["Equipment"] = relationship(
        back_populates="maintenances",
        lazy="selectin",
    )


class EquipmentRental(Base, TimestampMixin):
    __tablename__ = "equipment_rental"

    __table_args__ = (
        CheckConstraint(
            "rental_cost >= 0",
            name="check_rental_cost_positive",
        ),
        Index(
            "ix_equipment_rental_dates",
            "equipment_id",
            "start_date",
            "end_date",
        ),
    )

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
    )

    project_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("projects.id"),
        nullable=True,
    )

    equipment_id: Mapped[int] = mapped_column(
        ForeignKey("equipment.id", ondelete="CASCADE"),
        index=True,
    )

    start_date: Mapped[date] = mapped_column(
        Date,
        nullable=False,
    )

    end_date: Mapped[Optional[date]] = mapped_column(
        Date,
    )

    rental_cost: Mapped[Decimal] = mapped_column(
        DECIMAL(12, 2),
        nullable=False,
    )

    client_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    invoice_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("invoices.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    client_name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )

    notes: Mapped[Optional[str]] = mapped_column(
        Text,
    )

    boq_item_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("boq_items.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    billing_mode: Mapped[Optional[RentalBillingMode]] = mapped_column(
        SqlEnum(RentalBillingMode),
        nullable=True,
    )

    total_hours: Mapped[Optional[Decimal]] = mapped_column(
        DECIMAL(10, 2),
        nullable=True,
    )

    is_completed: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("0"),
        nullable=False,
    )

    equipment: Mapped["Equipment"] = relationship(
        back_populates="rentals",
        lazy="selectin",
    )


class EquipmentAuditLog(Base, TimestampMixin):
    __tablename__ = "equipment_audit_log"

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
    )

    equipment_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("equipment.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    action: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
    )

    old_values: Mapped[Optional[dict]] = mapped_column(
        JSON,
    )

    new_values: Mapped[Optional[dict]] = mapped_column(
        JSON,
    )

    user_id: Mapped[Optional[int]] = mapped_column(
        Integer,
    )

    ip_address: Mapped[Optional[str]] = mapped_column(
        String(45),
    )

    equipment: Mapped[Optional["Equipment"]] = relationship(
        back_populates="audit_logs",
        lazy="selectin",
    )


class EquipmentPurchase(Base, TimestampMixin):
    __tablename__ = "equipment_purchase"

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
    )

    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.id"),
        nullable=False,
    )

    boq_item_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("boq_items.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    purchase_type: Mapped[PurchaseType] = mapped_column(
        SqlEnum(PurchaseType),
        nullable=False,
        index=True,
    )

    asset_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("equipment.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    equipment: Mapped[Optional["Equipment"]] = relationship(
        lazy="selectin",
    )

    purchase_date: Mapped[date] = mapped_column(
        Date,
        nullable=False,
    )

    supplier_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("suppliers.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    vendor_name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )

    invoice_number: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        unique=True,
    )

    quantity: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    unit_price: Mapped[Decimal] = mapped_column(
        DECIMAL(12, 2),
        nullable=False,
    )

    total_amount: Mapped[Decimal] = mapped_column(
        DECIMAL(14, 2),
        nullable=False,
    )

    warranty_end_date: Mapped[Optional[date]] = mapped_column(
        Date,
        nullable=True,
    )

    notes: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
    )

    # Rental-IN fields
    start_date: Mapped[Optional[date]] = mapped_column(
        Date,
        nullable=True,
    )
    expected_end_date: Mapped[Optional[date]] = mapped_column(
        Date,
        nullable=True,
    )
    actual_return_date: Mapped[Optional[date]] = mapped_column(
        Date,
        nullable=True,
    )
    is_received: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
    )
    is_returned: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
    )

class EquipmentInspection(Base, TimestampMixin):
    __tablename__ = "equipment_inspections"

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
    )

    equipment_id: Mapped[int] = mapped_column(
        ForeignKey("equipment.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )

    rental_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("equipment_rental.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    inspection_date: Mapped[date] = mapped_column(
        Date,
        nullable=False,
        default=date.today,
    )

    inspector_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    condition: Mapped[EquipmentCondition] = mapped_column(
        SqlEnum(EquipmentCondition),
        nullable=False,
    )

    damage_description: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
    )

    repair_cost: Mapped[Decimal] = mapped_column(
        DECIMAL(10, 2),
        nullable=False,
        default=0,
    )

    remarks: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
    )

    equipment: Mapped["Equipment"] = relationship(
        lazy="selectin",
    )
