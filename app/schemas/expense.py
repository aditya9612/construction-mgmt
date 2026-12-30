from decimal import Decimal
import re

from pydantic import BaseModel, ConfigDict, Field, field_validator
from datetime import date
from typing import Optional


_UPI_ID_RE = re.compile(r"^[A-Za-z0-9.\-_]+@[A-Za-z0-9.\-]+$")
_CHEQUE_NO_RE = re.compile(r"^[A-Za-z0-9/\-]+$")


def _normalize_optional_detail(value: object) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _validate_optional_upi_id(value: object) -> Optional[str]:
    text = _normalize_optional_detail(value)
    if text is None:
        return None
    if len(text) > 150 or not _UPI_ID_RE.match(text):
        raise ValueError("Invalid UPI ID format (expected e.g. name@bank)")
    return text


def _validate_optional_cheque_number(value: object) -> Optional[str]:
    text = _normalize_optional_detail(value)
    if text is None:
        return None
    if len(text) < 3 or len(text) > 100 or not _CHEQUE_NO_RE.match(text):
        raise ValueError("Cheque number must be 3-100 alphanumeric, '/', or '-' characters")
    return text


class ExpenseBase(BaseModel):
    project_id: int
    category: str
    description: str
    amount: Decimal
    expense_date: date
    payment_mode: str
    upi_id: Optional[str] = None
    cheque_number: Optional[str] = None
    bank_name: Optional[str] = None
    account_details: Optional[str] = None


class ExpenseCreate(ExpenseBase):
    boq_item_id: Optional[int] = None
    upi_id: Optional[str] = Field(None, max_length=150)
    cheque_number: Optional[str] = Field(None, max_length=100)
    bank_name: Optional[str] = Field(None, max_length=150)
    account_details: Optional[str] = Field(None, max_length=255)

    @field_validator("upi_id", mode="before")
    @classmethod
    def validate_upi_id(cls, v: object) -> Optional[str]:
        return _validate_optional_upi_id(v)

    @field_validator("cheque_number", mode="before")
    @classmethod
    def validate_cheque_number(cls, v: object) -> Optional[str]:
        return _validate_optional_cheque_number(v)

    @field_validator("bank_name", "account_details", mode="before")
    @classmethod
    def normalize_bank_fields(cls, v: object) -> Optional[str]:
        return _normalize_optional_detail(v)

    @field_validator('boq_item_id', mode='before')
    @classmethod
    def validate_boq_item_id(cls, v: object) -> Optional[int]:
        if v is None:
            return None
        if isinstance(v, str):
            v_str = v.strip()
            if v_str == '':
                raise ValueError('boq_item_id cannot be an empty string')
            if v_str == '0':
                return None
            try:
                v = int(v_str)
            except ValueError:
                raise ValueError('boq_item_id must be a valid integer')
        if isinstance(v, int):
            if v == 0:
                return None
            if v < 0:
                raise ValueError('boq_item_id must be a positive integer')
            return v
        return v


class ExpenseUpdate(BaseModel):
    category: Optional[str] = None
    description: Optional[str] = None
    amount: Optional[Decimal] = None
    expense_date: Optional[date] = None
    payment_mode: Optional[str] = None
    boq_item_id: Optional[int] = None
    upi_id: Optional[str] = Field(None, max_length=150)
    cheque_number: Optional[str] = Field(None, max_length=100)
    bank_name: Optional[str] = Field(None, max_length=150)
    account_details: Optional[str] = Field(None, max_length=255)

    @field_validator("upi_id", mode="before")
    @classmethod
    def validate_update_upi_id(cls, v: object) -> Optional[str]:
        return _validate_optional_upi_id(v)

    @field_validator("cheque_number", mode="before")
    @classmethod
    def validate_update_cheque_number(cls, v: object) -> Optional[str]:
        return _validate_optional_cheque_number(v)

    @field_validator("bank_name", "account_details", mode="before")
    @classmethod
    def normalize_update_bank_fields(cls, v: object) -> Optional[str]:
        return _normalize_optional_detail(v)

    @field_validator('boq_item_id', mode='before')
    @classmethod
    def validate_boq_item_id(cls, v: object) -> Optional[int]:
        if v is None:
            return None
        if isinstance(v, str):
            v_str = v.strip()
            if v_str == '':
                raise ValueError('boq_item_id cannot be an empty string')
            try:
                v = int(v_str)
            except ValueError:
                raise ValueError('boq_item_id must be a valid integer')
        if isinstance(v, int):
            if v <= 0:
                raise ValueError('boq_item_id must be a positive integer')
            return v
        return v


class ExpenseOut(ExpenseBase):
    id: int

    model_config = ConfigDict(from_attributes=True)
        
    boq_item_id: Optional[int]

class ExpenseTrendOut(BaseModel):
    date: date
    amount: float

class ExpenseCategorySummaryOut(BaseModel):
    category: str
    total_amount: float
    percentage: float

class ExpenseDashboardOut(BaseModel):
    total_expense: float
    monthly_expense: float
    project_expense: float
    direct_expense: float
    indirect_expense: float
    pending_approval_count: int
    trend: list[ExpenseTrendOut]
    category_summary: list[ExpenseCategorySummaryOut]

class ProjectAllocationCard(BaseModel):
    project_name: str
    material_cost: float
    labour_cost: float
    equipment_cost: float
    other_expense: float
    total_allocated: float

class ProjectAllocationRecent(BaseModel):
    project_name: str
    expense_category: str
    amount: float
    allocated_date: date
    cost_center: str

class ProjectAllocationsOut(BaseModel):
    projects: list[ProjectAllocationCard]
    recent: list[ProjectAllocationRecent]

class ExpenseLedgerRow(BaseModel):
    date: date
    particular: str
    debit: float
    credit: float
    running_balance: float

class BOQComparisonRow(BaseModel):
    boq_item: str
    unit: str
    boq_qty: float
    boq_rate: float
    boq_amount: float
    actual_amount: float
    variance: float
    variance_percentage: float