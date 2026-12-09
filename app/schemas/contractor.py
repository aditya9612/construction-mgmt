from pydantic import BaseModel, ConfigDict, Field, field_validator
from typing import Optional
from decimal import Decimal

from app.core.validators import normalize_and_validate_gst


class ContractorBase(BaseModel):
    name: str = Field(..., min_length=1)
    work_type: str = Field(..., min_length=1)
    contact_number: str = Field(..., min_length=10, max_length=15)
    gst_number: Optional[str] = None
    rate_type: str = Field(..., min_length=1)

    total_work_assigned: Decimal = Field(default=Decimal("0"), ge=0)
    payment_given: Decimal = Field(default=Decimal("0"), ge=0)

    bank_details: Optional[str] = None

    @field_validator("contact_number")
    def validate_phone(cls, v):
        if not v.isdigit() or len(v) != 10:
            raise ValueError("Invalid phone number")
        return v

    @field_validator("gst_number")
    def validate_gst(cls, v):
        return normalize_and_validate_gst(v)


class ContractorCreate(ContractorBase):
    pass


class ContractorUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1)
    work_type: Optional[str] = Field(default=None, min_length=1)
    contact_number: Optional[str] = Field(default=None, min_length=10, max_length=15)
    gst_number: Optional[str] = None
    rate_type: Optional[str] = Field(default=None, min_length=1)

    total_work_assigned: Optional[Decimal] = Field(default=None, ge=0)

    bank_details: Optional[str] = None

    @field_validator("gst_number")
    def validate_gst(cls, v):
        return normalize_and_validate_gst(v)


class ContractorOut(BaseModel):
    id: int
    contractor_id: str
    name: str
    work_type: str
    contact_number: str
    gst_number: Optional[str]
    rate_type: str

    total_work_assigned: Decimal
    payment_given: Decimal
    payment_pending: Decimal

    bank_details: Optional[str]

    model_config = ConfigDict(from_attributes=True)