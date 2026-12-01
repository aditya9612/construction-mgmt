from sqlalchemy import Column, Integer, String, ForeignKey, DECIMAL, Date
from sqlalchemy.orm import mapped_column, relationship

from app.models.base import Base, TimestampMixin


class WorkOrder(Base, TimestampMixin):
    __tablename__ = "work_orders"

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

    work_order_number = Column(String(50), unique=True, nullable=False)

    work_description = Column(String(255), nullable=False)

    total_quantity = Column(DECIMAL(18, 2), nullable=False)
    completed_quantity = Column(DECIMAL(18, 2), default=0)

    rate = Column(DECIMAL(18, 2), nullable=False)

    total_amount = Column(DECIMAL(18, 2), nullable=False)

    start_date = Column(Date, nullable=True)
    end_date = Column(Date, nullable=True)
    payment_terms = Column(String(255), nullable=True)

    status = Column(
        String(50),
        default="Assigned"  # Assigned / In Progress / Completed
    )

    boq_id = Column(
        Integer,
        ForeignKey("boq_items.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    quotation_id = Column(
        Integer,
        ForeignKey("quotation_master.id", ondelete="SET NULL"),
        nullable=True,
        unique=True,
        index=True,
    )

    project = relationship("Project")
    contractor = relationship("Contractor")
    quotation = relationship("QuotationMaster", lazy="selectin")
    boq = relationship("BOQ", foreign_keys=[boq_id], lazy="selectin")