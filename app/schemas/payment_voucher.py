from pydantic import BaseModel, ConfigDict, Field, model_validator
from typing import Optional
from datetime import datetime
from decimal import Decimal

class PaymentVoucherBase(BaseModel):
    payment_date: datetime
    party_type: str = Field(..., description="Vendor or Contractor")
    supplier_id: Optional[int] = None
    contractor_id: Optional[int] = None
    vendor_bill_id: int
    
    base_amount: Decimal = Field(default=Decimal(0))
    gst_amount: Decimal = Field(default=Decimal(0))
    gross_amount: Decimal = Field(default=Decimal(0))
    tds_amount: Decimal = Field(default=Decimal(0))
    retention_amount: Decimal = Field(default=Decimal(0))
    net_payable_amount: Decimal = Field(default=Decimal(0))
    
    payment_method: str
    bank_account_id: int
    reference_no: Optional[str] = None

class PaymentVoucherCreate(PaymentVoucherBase):
    @model_validator(mode="after")
    def validate_amounts(self):
        for name, val in (
            ("base_amount", self.base_amount),
            ("gst_amount", self.gst_amount),
            ("gross_amount", self.gross_amount),
            ("tds_amount", self.tds_amount),
            ("retention_amount", self.retention_amount),
            ("net_payable_amount", self.net_payable_amount),
        ):
            if val is not None and val < Decimal("0"):
                raise ValueError(f"{name} cannot be negative")
        if self.gross_amount > Decimal("0"):
            if self.retention_amount > self.gross_amount:
                raise ValueError(
                    f"Retention Amount ({self.retention_amount:,.2f}) cannot exceed Gross Amount ({self.gross_amount:,.2f})"
                )
            if (self.tds_amount + self.retention_amount) > self.gross_amount:
                raise ValueError(
                    f"TDS ({self.tds_amount:,.2f}) + Retention ({self.retention_amount:,.2f}) cannot exceed Gross Amount ({self.gross_amount:,.2f})"
                )
        return self

class PaymentVoucherUpdate(BaseModel):
    status: str

class PaymentVoucherOut(PaymentVoucherBase):
    id: int
    payment_voucher_number: str
    status: str
    journal_entry_id: Optional[int] = None
    created_by: Optional[int] = None
    created_at: datetime
    updated_at: datetime
    project_name: Optional[str] = None
    party_name: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)
