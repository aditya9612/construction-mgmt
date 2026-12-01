from pydantic import BaseModel, field_validator
from datetime import date
from typing import Optional
from decimal import Decimal
from app.core.validators import (
    validate_positive_required,
    validate_non_negative,
    validate_bill_date,
)

class RABillBase(BaseModel):
    project_id: int
    contractor_id: Optional[int] = None
    measurement_id: Optional[int] = None
    work_order_id: Optional[int] = None
    bill_number: str
    work_description: str
    quantity: Decimal
    rate: Decimal
    deductions: Decimal = Decimal("0")
    material_deduction: Optional[Decimal] = None
    other_deduction: Optional[Decimal] = None
    gst_percent: Decimal = Decimal("0")
    bill_date: date

    @field_validator("quantity", "rate")
    @classmethod
    def positive_validator(cls, v):
        return validate_positive_required(v)


    @field_validator("deductions", "gst_percent")
    @classmethod
    def non_negative_validator(cls, v):
        return validate_non_negative(v)

    @field_validator("material_deduction", "other_deduction")
    @classmethod
    def optional_non_negative_validator(cls, v):
        if v is None:
            return v
        return validate_non_negative(v)


class RABillCreate(RABillBase):
    auto_deduct_materials: bool = False


class WorkOrderAutoRABillRequest(BaseModel):
    bill_number: Optional[str] = None
    bill_date: Optional[date] = None
    quantity: Optional[Decimal] = None
    gst_percent: Decimal = Decimal("0")
    auto_deduct_materials: bool = True
    extra_deductions: Decimal = Decimal("0")
    work_description: Optional[str] = None

    @field_validator("quantity")
    @classmethod
    def optional_positive_validator(cls, v):
        if v is None:
            return v
        return validate_positive_required(v)

    @field_validator("gst_percent", "extra_deductions")
    @classmethod
    def non_negative_validator(cls, v):
        return validate_non_negative(v)

    @field_validator("bill_date")
    @classmethod
    def optional_bill_date_validator(cls, v):
        if v is None:
            return v
        return validate_bill_date(v)


class RABillUpdate(BaseModel):
    contractor_id: Optional[int] = None
    work_order_id: Optional[int] = None
    work_description: Optional[str] = None
    quantity: Optional[Decimal] = None
    rate: Optional[Decimal] = None
    deductions: Optional[Decimal] = None
    material_deduction: Optional[Decimal] = None
    other_deduction: Optional[Decimal] = None
    gst_percent: Optional[Decimal] = None
    status: Optional[str] = None
    bill_date: Optional[date] = None

    @field_validator("quantity", "rate")
    @classmethod
    def positive_validator(cls, v):
        if v is None:
            return v
        return validate_positive_required(v)


    @field_validator("deductions", "material_deduction", "other_deduction", "gst_percent")
    @classmethod
    def non_negative_validator(cls, v):
        if v is None:
            return v
        return validate_non_negative(v)


    @field_validator("bill_date")
    @classmethod
    def bill_date_validator(cls, v):
        return validate_bill_date(v)

class RABillOut(BaseModel):
    id: int
    project_id: int
    contractor_id: Optional[int] = None
    measurement_id: Optional[int]
    work_order_id: Optional[int]

    # Make optional with default None so validation succeeds
    # even if the SQLAlchemy model does not have this attribute.
    quotation_id: Optional[int] = None

    bill_number: str
    work_description: str
    quantity: Decimal
    rate: Decimal
    gross_amount: Decimal
    deductions: Decimal
    material_deduction: Optional[Decimal] = None
    other_deduction: Optional[Decimal] = None
    net_amount: Decimal
    gst_percent: Decimal
    total_amount: Decimal
    bill_date: date
    status: str

    project_name: Optional[str] = None
    contractor_name: Optional[str] = None
    approval_id: Optional[int] = None
    progress_percent: Optional[float] = None
    total_billed_quantity: Optional[float] = None
    remaining_quantity: Optional[float] = None
    available_to_bill: Optional[float] = None

    class Config:
        from_attributes = True
        json_encoders = {Decimal: float}
