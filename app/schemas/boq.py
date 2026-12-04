from decimal import Decimal
from typing import Optional

from pydantic import ConfigDict, Field, field_validator
from app.schemas.base import BaseSchema
from app.core.validators import (
    validate_positive_required,
    validate_non_empty_string,
)

# class BOQCreate(BaseSchema):
#     project_id: int
#     item_name: str
#     category: str
#     description: Optional[str] = None
#     quantity: Decimal = Decimal("1")
#     unit: str = "unit"
#     unit_cost: Decimal = Decimal("1")
#     status: Optional[str] = "Active"
#     activity_type_id: Optional[int] = None

class BOQCreate(BaseSchema):
    project_id: int
    item_name: str
    description: Optional[str] = None
    quantity: Decimal = Decimal("1")
    unit_cost: Decimal = Decimal("1")
    status: Optional[str] = "Active"

    activity_type_id: int

    @field_validator("quantity", "unit_cost")
    @classmethod
    def positive_values_validator(cls, v):
        return validate_positive_required(v)


    # @field_validator("item_name", "category", "unit")
    # @classmethod
    # def string_validator(cls, v):
    #     return validate_non_empty_string(v)

    @field_validator("item_name")
    @classmethod
    def string_validator(cls, v):
        return validate_non_empty_string(v)


class BOQUpdate(BaseSchema):
    item_name: Optional[str] = None
    description: Optional[str] = None
    quantity: Optional[Decimal] = None
    unit_cost: Optional[Decimal] = None
    is_completed: Optional[bool] = None
    status: Optional[str] = None
    activity_type_id: Optional[int] = None

    @field_validator("quantity", "unit_cost")
    @classmethod
    def positive_values_validator(cls, v):
        if v is None:
            return v
        return validate_positive_required(v)

    @field_validator("item_name")
    @classmethod
    def string_validator(cls, v):
        if v is None:
            return v
        return validate_non_empty_string(v)


class BOQActualsUpdate(BaseSchema):
    actual_quantity: Decimal
    actual_cost: Decimal

    @field_validator("actual_quantity", "actual_cost")
    @classmethod
    def actuals_validator(cls, v):
        return validate_positive_required(v)


class BOQOut(BaseSchema):
    id: int
    project_id: int

    boq_group_id: int
    version_no: int
    is_latest: bool

    item_name: str
    category: str
    description: Optional[str]

    quantity: float
    unit: str
    unit_cost: float
    total_cost: float

    actual_quantity: float
    actual_cost: float
    variance_cost: float

    activity_type_id: Optional[int]

    is_completed: bool
    status: str
    approval_status: str

    model_config = ConfigDict(from_attributes=True)


class BOQBulkCreate(BaseSchema):
    items: list[BOQCreate]

class BOQImportError(BaseSchema):
    row: int
    message: str

class BOQImportResponse(BaseSchema):
    total_rows: int
    valid_rows: int
    invalid_rows: int
    errors: list[BOQImportError]
    valid_activity_types: list[str]
    items: list[BOQCreate]


# ------------------ COMPOSITE BOQ & BOM SCHEMAS ------------------


class CompositeMaterialItem(BaseSchema):
    material_name: str
    unit: str = "unit"
    estimated_qty: Decimal = Decimal("1")
    quantity_per_unit: Optional[Decimal] = None
    estimated_rate: Optional[Decimal] = Decimal("0.00")
    material_id: Optional[int] = None
    material_master_id: Optional[int] = None
    category: Optional[str] = None
    notes: Optional[str] = None

    model_config = ConfigDict(extra="ignore")


# ------------------ BOQ BOM & YIELD ANALYSIS SCHEMAS ------------------


class BOQMaterialEstimateItemIn(BaseSchema):
    material_master_id: int
    quantity_per_unit: Optional[Decimal] = Field(default=None, ge=Decimal("0"))
    total_estimated_quantity: Optional[Decimal] = Field(default=None, gt=Decimal("0"))
    unit: Optional[str] = None
    estimated_rate: Decimal = Field(default=Decimal("0.00"), ge=Decimal("0"))
    notes: Optional[str] = None


class BOQMaterialEstimateUpsert(BaseSchema):
    items: list[BOQMaterialEstimateItemIn]


class BOQMaterialEstimateOut(BaseSchema):
    id: int
    boq_item_id: int
    material_master_id: int
    material_name: Optional[str] = None
    quantity_per_unit: Decimal
    total_estimated_quantity: Decimal
    unit: Optional[str] = None
    estimated_rate: Decimal
    estimated_amount: Decimal
    notes: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class BOQYieldMaterialRow(BaseSchema):
    material_master_id: int
    material_name: str
    unit: Optional[str] = None
    quantity_per_unit: Decimal
    total_bom_quantity: Decimal
    theoretical_expected_quantity: Decimal
    actual_issued_quantity: Decimal
    total_po_ordered_quantity: Decimal
    variance_quantity: Decimal
    status: str  # WITHIN_LIMIT / EXCESS_CONSUMPTION


class BOQYieldAnalysisOut(BaseSchema):
    boq_item_id: int
    item_name: str
    boq_planned_quantity: Decimal
    work_completed_quantity: Decimal
    completion_percentage: Decimal
    materials: list[BOQYieldMaterialRow]
    unbudgeted_issues: list[dict] = []


class CompositeBOQItem(BaseSchema):
    item_code: Optional[str] = None
    item_name: Optional[str] = None
    description: Optional[str] = None
    category: Optional[str] = "Civil"
    quantity: Decimal = Decimal("1")
    unit: Optional[str] = "unit"
    unit_cost: Optional[Decimal] = None
    rate_per_unit: Optional[Decimal] = None
    activity_type_id: Optional[int] = None
    materials: list[CompositeMaterialItem] = []

    model_config = ConfigDict(extra="ignore")

    def resolve_item_name(self) -> str:
        if self.item_name and self.item_name.strip():
            return self.item_name.strip()
        if self.description and self.description.strip():
            return self.description.strip()
        return "Work Item"

    def resolve_unit_cost(self) -> Decimal:
        if self.rate_per_unit is not None and self.rate_per_unit > 0:
            return self.rate_per_unit
        if self.unit_cost is not None and self.unit_cost > 0:
            return self.unit_cost
        return Decimal("1.00")


class CompositeBOQCreate(BaseSchema):
    project_id: Optional[int] = None
    project_name: Optional[str] = None
    client_name: Optional[str] = None
    boq_group_name: Optional[str] = "Main BOQ"
    items: list[CompositeBOQItem]

    model_config = ConfigDict(extra="ignore")


class CompositeBOQItemOut(BaseSchema):
    id: int
    item_name: str
    category: str
    quantity: float
    unit: str
    unit_cost: float
    total_cost: float
    materials_count: int


class CompositeBOQResponse(BaseSchema):
    status: str
    message: str
    project_id: int
    project_name: str
    boq_group_id: int
    boq_group_name: str
    quotation_id: Optional[int] = None
    quotation_no: Optional[str] = None
    total_estimated_amount: float
    boq_items_count: int
    materials_count: int
    items: list[CompositeBOQItemOut]


class CompositeBOQUpdate(BaseSchema):
    item_name: Optional[str] = None
    description: Optional[str] = None
    category: Optional[str] = None
    quantity: Optional[Decimal] = Field(default=None, gt=Decimal("0"))
    unit: Optional[str] = None
    unit_cost: Optional[Decimal] = Field(default=None, gt=Decimal("0"))
    rate_per_unit: Optional[Decimal] = Field(default=None, gt=Decimal("0"))
    activity_type_id: Optional[int] = None
    materials: Optional[list[CompositeMaterialItem]] = None
    replace_bom: bool = False

    model_config = ConfigDict(extra="ignore")


class CompositeBOQUpdateResponse(BaseSchema):
    status: str = "success"
    message: str
    boq: BOQOut
    bom_items: list[BOQMaterialEstimateOut] = []
    removed_material_master_ids: list[int] = []
