from pydantic import BaseModel, Field, EmailStr, field_validator
from typing import Optional, List
from datetime import datetime

# =========================================================
# MEASUREMENT
# =========================================================

class DummyMeasurementCreate(BaseModel):
    length: Optional[float] = Field(None, ge=0)
    width: Optional[float] = Field(None, ge=0)
    height: Optional[float] = Field(None, ge=0)
    unit: Optional[str] = "ft"

class DummyMeasurementOut(BaseModel):
    id: int
    length: Optional[float]
    width: Optional[float]
    height: Optional[float]
    unit: Optional[str]
    cubic_feet: float
    cubic_meter: float
    brass: float
    quantity: float
    formula_used: Optional[str]

    class Config:
        from_attributes = True

# =========================================================
# ITEM
# =========================================================

class DummyQuotationItemCreate(BaseModel):
    title: str = Field(..., min_length=1)
    description: Optional[str] = None
    unit: Optional[str] = None
    quantity: float = 1.0
    rate: float = Field(0, ge=0)
    measurements: List[DummyMeasurementCreate] = []

    @field_validator("title")
    @classmethod
    def validate_title(cls, v: str) -> str:
        stripped = v.strip()
        if not stripped:
            raise ValueError("Item title cannot be empty")
        return stripped

class DummyQuotationItemOut(BaseModel):
    id: int
    title: str
    description: Optional[str]
    unit: Optional[str]
    quantity: float
    rate: float
    amount: float
    measurements: List[DummyMeasurementOut]

    class Config:
        from_attributes = True

# =========================================================
# DUMMY QUOTATION
# =========================================================

class CreateDummyQuotation(BaseModel):
    client_name: Optional[str] = None
    mobile_number: Optional[str] = None
    email: Optional[EmailStr] = None
    billing_address: Optional[str] = None
    gst_number: Optional[str] = None
    
    gst_percent: float = Field(0, ge=0, le=100)
    cgst_percent: float = Field(0, ge=0, le=100)
    sgst_percent: float = Field(0, ge=0, le=100)
    
    transport: Optional[float] = None
    other: Optional[float] = None
    
    notes: Optional[str] = None
    
    items: List[DummyQuotationItemCreate]

    @field_validator("items")
    @classmethod
    def validate_items_non_empty(cls, v: List[DummyQuotationItemCreate]) -> List[DummyQuotationItemCreate]:
        if not v:
            raise ValueError("Please add at least one item")
        return v


class UpdateDummyQuotation(BaseModel):
    client_name: Optional[str] = None
    mobile_number: Optional[str] = None
    email: Optional[EmailStr] = None
    billing_address: Optional[str] = None
    gst_number: Optional[str] = None
    
    gst_percent: Optional[float] = Field(None, ge=0, le=100)
    cgst_percent: Optional[float] = Field(None, ge=0, le=100)
    sgst_percent: Optional[float] = Field(None, ge=0, le=100)
    
    transport: Optional[float] = None
    other: Optional[float] = None
    
    notes: Optional[str] = None
    
    items: Optional[List[DummyQuotationItemCreate]] = None

    @field_validator("items")
    @classmethod
    def validate_optional_items_non_empty(
        cls, v: Optional[List[DummyQuotationItemCreate]]
    ) -> Optional[List[DummyQuotationItemCreate]]:
        if v is not None and len(v) == 0:
            raise ValueError("Please add at least one item")
        return v


class DummyQuotationOut(BaseModel):
    id: int
    dummy_quotation_no: str
    company_id: Optional[int]
    
    client_name: Optional[str]
    mobile_number: Optional[str]
    email: Optional[str]
    billing_address: Optional[str]
    gst_number: Optional[str]
    
    subtotal: float
    gst_percent: float
    cgst_percent: float
    sgst_percent: float
    cgst_amount: float
    sgst_amount: float
    transport: Optional[float]
    other: Optional[float]
    grand_total: float
    discount_amount: float
    tds_percent: float
    tds_amount: float
    advance_paid: float
    balance_due: float
    
    notes: Optional[str]
    
    created_at: datetime
    
    items: List[DummyQuotationItemOut]

    class Config:
        from_attributes = True
