from pydantic import BaseModel, ConfigDict, field_serializer, field_validator, model_validator
from typing import Optional
from decimal import Decimal
from datetime import date


class WorkOrderBase(BaseModel):
    project_id: int
    contractor_id: Optional[int] = None
    boq_id: Optional[int] = None
    work_description: str
    total_quantity: Decimal
    rate: Decimal
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    payment_terms: Optional[str] = None

    @field_validator("total_quantity", "rate")
    def validate_positive(cls, v):
        if v <= 0:
            raise ValueError("Must be greater than 0")
        return v

    @model_validator(mode="after")
    def validate_date_range(self):
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("end_date cannot be earlier than start_date")
        return self


class WorkOrderCreate(WorkOrderBase):
    pass


class WorkOrderUpdate(BaseModel):
    contractor_id: Optional[int] = None
    boq_id: Optional[int] = None
    work_description: Optional[str] = None
    total_quantity: Optional[Decimal] = None
    completed_quantity: Optional[Decimal] = None
    rate: Optional[Decimal] = None
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    payment_terms: Optional[str] = None
    status: Optional[str] = None

    @model_validator(mode="after")
    def validate_date_range(self):
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("end_date cannot be earlier than start_date")
        return self


class WorkOrderOut(BaseModel):
    id: int
    project_id: int
    contractor_id: Optional[int] = None
    boq_id: Optional[int] = None
    work_order_number: str
    work_description: str
    total_quantity: Decimal
    completed_quantity: Decimal
    rate: Decimal
    total_amount: Decimal
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    payment_terms: Optional[str] = None
    status: str
    quotation_id: Optional[int]

    model_config = ConfigDict(from_attributes=True)

    @field_serializer(
        "total_quantity",
        "completed_quantity",
        "rate",
        "total_amount",
        when_used="json",
    )
    def serialize_decimal(self, v: Optional[Decimal]) -> Optional[float]:
        return float(v) if v is not None else None