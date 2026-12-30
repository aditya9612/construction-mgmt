from decimal import Decimal
from typing import Optional
from sqlalchemy import Column, Integer, String, ForeignKey, Date, DECIMAL
from sqlalchemy.orm import Mapped, mapped_column
from app.models.base import Base, TimestampMixin
from sqlalchemy import UniqueConstraint

class Expense(Base, TimestampMixin):
    __tablename__ = "expenses"

    # __table_args__ = (
    #     UniqueConstraint(
    #         "project_id",
    #         "labour_id",
    #         "expense_date",
    #         "category",
    #         name="uq_labour_daily_expense"
    #     ),
    # ) need t add in future

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    project_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    boq_item_id = Column(
        Integer,
        ForeignKey("boq_items.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    labour_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("labour.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    category: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    description: Mapped[str] = mapped_column(String(255), nullable=False)

    amount: Mapped[Decimal] = mapped_column(DECIMAL(18, 2), nullable=False)

    expense_date: Mapped[str] = mapped_column(Date, nullable=False, index=True)
    payment_mode: Mapped[str] = mapped_column(String(50), nullable=False)
    upi_id: Mapped[Optional[str]] = mapped_column(String(150), nullable=True)
    cheque_number: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    bank_name: Mapped[Optional[str]] = mapped_column(String(150), nullable=True)
    account_details: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    source_type: Mapped[Optional[str]] = mapped_column(
        String(50),
        nullable=True,
        index=True
    )

    idempotency_key: Mapped[Optional[str]] = mapped_column(
        String(255),
        nullable=True,
        unique=True,
        index=True
    )

    request_hash: Mapped[Optional[str]] = mapped_column(
        String(64),
        nullable=True
    )
