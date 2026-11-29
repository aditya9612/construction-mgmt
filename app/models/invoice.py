from datetime import datetime
from sqlalchemy import (
    Column,
    Integer,
    String,
    ForeignKey,
    DECIMAL,
    Date,
    DateTime,
    Enum,
    JSON,
    Index,
)
from sqlalchemy.sql import func
from sqlalchemy.orm import relationship
from app.core.enums import InvoiceSourceType, InvoiceStatus, InvoiceType
from app.models.base import Base


# ===================== INVOICE =====================
class Invoice(Base):
    __tablename__ = "invoices"

    __table_args__ = (
        Index("idx_invoices_company_pending", "company_id", "pending_amount"),
    )

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id", ondelete="CASCADE"), nullable=True)

    # Relations
    project_id = Column(
        Integer,
        ForeignKey("projects.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    owner_id = Column(
        Integer, ForeignKey("owners.id", ondelete="CASCADE"), nullable=True, index=True
    )

    # Linked data
    linked_expense_ids = Column(JSON, nullable=True)

    # Type
    type = Column(
        Enum(InvoiceType),
        nullable=False,
    )  # owner / labour / material / contractor

    source_type = Column(
        Enum(
            InvoiceSourceType,
            values_callable=lambda obj: [e.value for e in obj]
        ),
        nullable=True,
        index=True,
    ) # quotation / measurement / manual

    reference_id = Column(Integer, nullable=True, index=True)

    quotation_id = Column(
        Integer,
        ForeignKey("quotation_master.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        unique=True,
    )

    # Financials
    amount = Column(DECIMAL(18, 2), nullable=False)

    gst_percent = Column(DECIMAL(5, 2), default=0)
    gst_amount = Column(DECIMAL(18, 2), default=0)

    tax_percent = Column(DECIMAL(5, 2), default=0)
    tax_amount = Column(DECIMAL(18, 2), default=0)

    total_amount = Column(DECIMAL(18, 2), nullable=False)

    # NEW GST INVOICE FIELDS
    invoice_number = Column(String(50), nullable=True, index=True)
    invoice_date = Column(Date, nullable=True)
    party_gstin = Column(String(20), nullable=True)
    cgst = Column(DECIMAL(18, 2), nullable=True, default=0.0)
    sgst = Column(DECIMAL(18, 2), nullable=True, default=0.0)
    igst = Column(DECIMAL(18, 2), nullable=True, default=0.0)
    invoice_copy_url = Column(String(500), nullable=True)
    gst_document_url = Column(String(500), nullable=True)

    #  PAYMENT TRACKING (CRITICAL)
    paid_amount = Column(DECIMAL(18, 2), default=0)
    pending_amount = Column(DECIMAL(18, 2), nullable=False)

    # Status (ENUM)
    status = Column(
        Enum(InvoiceStatus, values_callable=lambda obj: [e.value for e in obj]),
        default=InvoiceStatus.PENDING,
    )

    # Meta
    description = Column(String(255), nullable=True)
    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    # Relationships
    transactions = relationship(
        "Transaction",
        back_populates="invoice",
        cascade="all, delete-orphan",
    )

    quotation = relationship("QuotationMaster", lazy="selectin")

    payments = relationship(
        "ClientPayment",
        back_populates="invoice",
        cascade="all, delete-orphan",
    )


# ===================== TRANSACTION =====================
class Transaction(Base):
    __tablename__ = "transactions"

    id = Column(Integer, primary_key=True)

    # Relations
    project_id = Column(Integer, ForeignKey("projects.id"), nullable=False, index=True)
    invoice_id = Column(Integer, ForeignKey("invoices.id"), nullable=True, index=True)
    vendor_bill_id = Column(Integer, ForeignKey("vendor_bills.id", ondelete="SET NULL"), nullable=True, index=True)
    journal_entry_id = Column(Integer, ForeignKey("journal_entries.id", ondelete="SET NULL"), nullable=True, index=True)

    # Type: receipt (incoming) / payment (outgoing)
    type = Column(String(20), nullable=False)

    # Financial
    amount = Column(DECIMAL(18, 2), nullable=False)

    # Payment Info
    mode = Column(String(20), nullable=False)  # cash / bank / upi
    reference = Column(String(100), nullable=True)

    linked_to = Column(String(50), nullable=True, index=True)

    # Audit
    created_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)

    # Relationship
    invoice = relationship("Invoice", back_populates="transactions")
    journal_entry = relationship("JournalEntry", foreign_keys=[journal_entry_id])
