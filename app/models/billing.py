from sqlalchemy import Column, Integer, String, ForeignKey, Date, DECIMAL
from sqlalchemy.orm import mapped_column, relationship

from app.models.base import Base, TimestampMixin


class RABill(Base, TimestampMixin):
    __tablename__ = "ra_bills"

    id = Column(Integer, primary_key=True, index=True)

    project_id = Column(
        Integer,
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    contractor_id = mapped_column(
        ForeignKey("contractors.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    measurement_id = Column(
        Integer,
        ForeignKey("final_measurements.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    bill_number = Column(String(100), nullable=False, unique=True, index=True)

    work_description = Column(String(255), nullable=False)

    quantity = Column(DECIMAL(18, 3), nullable=False)
    rate = Column(DECIMAL(18, 2), nullable=False)

    gross_amount = Column(DECIMAL(18, 2), nullable=False)
    deductions = Column(DECIMAL(18, 2), default=0)
    material_deduction = Column(DECIMAL(18, 2), nullable=True, default=0)
    other_deduction = Column(DECIMAL(18, 2), nullable=True, default=0)
    net_amount = Column(DECIMAL(18, 2), nullable=False)

    gst_percent = Column(DECIMAL(5, 2), default=0)
    total_amount = Column(DECIMAL(18, 2), nullable=False)

    bill_date = Column(Date, nullable=False)

    work_order_id = Column(
        Integer,
        ForeignKey("work_orders.id", ondelete="SET NULL"),
        nullable=True,
    )

    quotation_id = Column(
        Integer,
        ForeignKey("quotation_master.id", ondelete="SET NULL"),
        nullable=True,
        unique=True,
        index=True,
    )

    status = Column(String(50), default="Draft")  # Draft → Submitted → Approved → Paid

    project = relationship("Project")
    contractor = relationship("Contractor")
    quotation = relationship("QuotationMaster", lazy="selectin")
