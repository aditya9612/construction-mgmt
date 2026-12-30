from decimal import Decimal, ROUND_HALF_UP
from typing import Optional
from datetime import datetime
from app.core.validators import normalize_and_validate_gst
from app.models.boq import BOQ
import re
from typing import List, Optional


from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

_INT32_MAX = 2_147_483_647
_DECIMAL_18_2_MAX = Decimal("9999999999999999.99")
_DECIMAL_18_3_MAX = Decimal("999999999999999.999")

from app.core.enums import (
    TransactionType,
    RateType,
    IssueType,
)

from app.core.validators import (
    validate_material_name,
    validate_material_string,
    validate_material_number,
)


# ================= BASE =================
class BaseSchema(BaseModel):
    model_config = ConfigDict(
        from_attributes=True,
        json_encoders={Decimal: lambda v: round(float(v), 2)},
    )


class MessageResponse(BaseSchema):
    success: bool = True
    message: str
    resource_id: Optional[int] = None


# ================= MATERIAL =================
class MaterialCreate(BaseSchema):

    project_id: int = Field(..., gt=0, le=_INT32_MAX)

    material_master_id: int = Field(
        ...,
        gt=0,
        le=_INT32_MAX,
    )

    supplier_id: int = Field(
        ...,
        gt=0,
        le=_INT32_MAX,
    )

    purchase_rate: Decimal = Field(
        ...,
        gt=0,
        le=_DECIMAL_18_2_MAX,
        max_digits=18,
        decimal_places=2,
        allow_inf_nan=False,
    )

    rate_type: RateType

    quantity_purchased: Decimal = Field(
        default=Decimal("0"),
        ge=0,
        le=_DECIMAL_18_3_MAX,
        max_digits=18,
        decimal_places=3,
        allow_inf_nan=False,
    )

    payment_given: Decimal = Field(
        default=Decimal("0"),
        ge=0,
        le=_DECIMAL_18_2_MAX,
        max_digits=18,
        decimal_places=2,
        allow_inf_nan=False,
    )

    minimum_stock_level: Decimal = Field(
        default=Decimal("0"),
        ge=0,
        le=_DECIMAL_18_3_MAX,
        max_digits=18,
        decimal_places=3,
        allow_inf_nan=False,
    )

    @field_validator(
        "quantity_purchased",
        "payment_given",
        "purchase_rate",
        "minimum_stock_level",
    )
    def non_negative(cls, v, info):
        return validate_material_number(
            v,
            info.field_name,
        )

    @model_validator(mode="after")
    def validate_total_amount_limit(self):
        total = (self.quantity_purchased * self.purchase_rate).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        if total > _DECIMAL_18_2_MAX:
            raise ValueError(
                "quantity_purchased * purchase_rate exceeds maximum allowed total_amount (9999999999999999.99)"
            )
        return self


class MaterialUpdate(BaseSchema):

    material_master_id: Optional[int] = Field(
        None,
        gt=0,
        le=_INT32_MAX,
    )

    supplier_id: Optional[int] = Field(
        None,
        gt=0,
        le=_INT32_MAX,
    )

    purchase_rate: Optional[Decimal] = Field(
        None,
        gt=0,
        le=_DECIMAL_18_2_MAX,
        max_digits=18,
        decimal_places=2,
        allow_inf_nan=False,
    )

    minimum_stock_level: Optional[Decimal] = Field(
        None,
        ge=0,
        le=_DECIMAL_18_3_MAX,
        max_digits=18,
        decimal_places=3,
        allow_inf_nan=False,
    )

    rate_type: Optional[RateType] = None

    @field_validator(
        "purchase_rate",
        "minimum_stock_level",
    )
    def validate_numbers(cls, v, info):
        return validate_material_number(
            v,
            info.field_name,
        )


class MaterialOut(BaseSchema):

    id: int
    material_code: Optional[str] = None

    project_id: int

    material_master_id: int
    material_master_name: Optional[str] = None

    # Add these
    material_master_brand: Optional[str] = None
    material_master_specification: Optional[str] = None
    material_master_hsn_code: Optional[str] = None

    material_name: Optional[str] = ""
    category: Optional[str] = ""

    unit_id: int
    unit_name: Optional[str] = ""

    supplier_id: int
    supplier_name: Optional[str] = None

    purchase_rate: Decimal = Field(..., examples=[425.00])
    rate_type: RateType

    quantity_purchased: Decimal = Field(..., examples=[150.0])
    quantity_used: Decimal = Field(..., examples=[40.0])
    remaining_stock: Decimal = Field(..., examples=[110.0])

    total_amount: float = Field(..., examples=[63750.00])

    payment_given: float = Field(..., examples=[40000.00])
    payment_pending: float = Field(..., examples=[23750.00])

    extra_paid: float = Field(default=0.0, examples=[0.0])

    minimum_stock_level: float = Field(..., examples=[25.0])

    alert_type: str = Field(..., examples=["IN_STOCK"])

    model_config = ConfigDict(
        from_attributes=True,
        json_schema_extra={
            "example": {
                "id": 1,
                "material_code": "MAT001",
                "project_id": 1,
                "material_master_id": 1,
                "material_master_name": "OPC Cement 53 Grade",
                "material_master_brand": "Generic Brand",
                "material_master_specification": "53 Grade Ordinary Portland Cement",
                "material_master_hsn_code": "25232930",
                "material_name": "OPC Cement 53 Grade",
                "category": "Cement",
                "unit_id": 1,
                "unit_name": "Bags",
                "supplier_id": 1,
                "supplier_name": "ABC Building Materials",
                "purchase_rate": 425.00,
                "rate_type": "FIXED",
                "quantity_purchased": 150.0,
                "quantity_used": 40.0,
                "remaining_stock": 110.0,
                "total_amount": 63750.00,
                "payment_given": 40000.00,
                "payment_pending": 23750.00,
                "extra_paid": 0.0,
                "minimum_stock_level": 25.0,
                "alert_type": "IN_STOCK",
            }
        },
    )


# ================= PURCHASE =================
class PurchaseMaterial(BaseSchema):

    quantity: Decimal = Field(
        ...,
        gt=0,
        le=_DECIMAL_18_3_MAX,
        max_digits=18,
        decimal_places=3,
        allow_inf_nan=False,
    )

    rate: Decimal = Field(
        ...,
        gt=0,
        le=_DECIMAL_18_2_MAX,
        max_digits=18,
        decimal_places=2,
        allow_inf_nan=False,
    )

    amount_paid: Decimal = Field(
        ...,
        ge=0,
        le=_DECIMAL_18_2_MAX,
        max_digits=18,
        decimal_places=2,
        allow_inf_nan=False,
    )

    project_id: int = Field(
        ...,
        gt=0,
        le=_INT32_MAX,
    )

    issue_type: Optional[IssueType] = None

    boq_item_id: Optional[int] = Field(
        None,
        gt=0,
        le=_INT32_MAX,
    )

    @field_validator("quantity")
    def quantity_positive(cls, v):

        if v <= 0:
            raise ValueError("Quantity must be > 0")

        return v

    @field_validator("amount_paid")
    def amount_valid(cls, v):

        if v < 0:
            raise ValueError("Payment cannot be negative")

        return v

    @model_validator(mode="after")
    def validate_purchase_total_limit(self):
        total = (self.quantity * self.rate).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        if total > _DECIMAL_18_2_MAX:
            raise ValueError(
                "quantity * rate exceeds maximum allowed total_amount (9999999999999999.99)"
            )
        return self


# ================= USAGE =================
class UsageMaterial(BaseSchema):

    quantity: Decimal = Field(
        ...,
        gt=0,
        le=_DECIMAL_18_3_MAX,
        max_digits=18,
        decimal_places=3,
        allow_inf_nan=False,
    )

    project_id: int = Field(
        ...,
        gt=0,
        le=_INT32_MAX,
    )
    task_id: Optional[int] = Field(None, gt=0, le=_INT32_MAX)

    issue_type: Optional[IssueType] = None
    boq_item_id: Optional[int] = Field(None, gt=0, le=_INT32_MAX)

    @field_validator("quantity")
    def positive(cls, v):

        if v <= 0:
            raise ValueError("Must be greater than 0")

        return v



# ================= USAGE REVERSAL =================
class MaterialUsageReverse(BaseSchema):
    quantity: Decimal = Field(
        ...,
        gt=0,
        le=_DECIMAL_18_3_MAX,
        max_digits=18,
        decimal_places=3,
        allow_inf_nan=False,
        description="The amount of material usage to reverse. Must be > 0."
    )
    reason: str = Field(
        ...,
        min_length=1,
        max_length=255,
        description="Reason for reversing the usage transaction."
    )

    @field_validator("quantity")
    def positive(cls, v):
        if v <= 0:
            raise ValueError("Must be greater than 0")
        return v

# ================= SUPPLIER =================
class SupplierCreate(BaseSchema):

    supplier_name: str = Field(
        ...,
        min_length=3,
        max_length=255,
    )

    contact_person: Optional[str] = Field(
        None,
        max_length=255,
    )

    phone_email: Optional[str] = Field(
        None,
        max_length=100,
    )

    gst_number: Optional[str] = Field(
        None,
        max_length=20,
    )

    address: Optional[str] = Field(
        None,
        max_length=255,
    )

    material_master_ids: Optional[List[int]] = None

    @field_validator("supplier_name")
    def validate_name(cls, v):

        if not v or len(v.strip()) < 3:
            raise ValueError("Supplier name must be at least 3 characters")

        v = " ".join(v.strip().split())

        if not re.match(
            r"^[A-Za-z0-9\s&.,()-]+$",
            v,
        ):
            raise ValueError("Invalid supplier name")

        return v.title()

    @field_validator("contact_person")
    def validate_contact_person(cls, v):

        if v is None:
            return v

        v = " ".join(v.strip().split())

        if not re.match(
            r"^[A-Za-z. ]+$",
            v,
        ):
            raise ValueError("Invalid contact person name")

        return v.title()

    @field_validator("phone_email")
    def validate_phone(cls, v):

        if v is None:
            return v

        v = v.strip()

        if v.isdigit():

            if not re.fullmatch(
                r"[6-9]\d{9}",
                v,
            ):
                raise ValueError("Invalid phone number")

        return v

    @field_validator("gst_number")
    def validate_gst(cls, v):
        return normalize_and_validate_gst(v)

    @field_validator("address")
    def validate_address(cls, v):

        if v is None:
            return v

        return " ".join(v.strip().split())


class SupplierOut(BaseSchema):

    id: int
    supplier_name: str
    contact_person: Optional[str]
    phone_email: Optional[str]
    gst_number: Optional[str]
    address: Optional[str]
    material_master_ids: List[int] = Field(default_factory=list)


class SupplierUpdate(BaseSchema):
    supplier_name: Optional[str] = Field(None, min_length=3, max_length=255)
    contact_person: Optional[str] = Field(None, max_length=255)
    phone_email: Optional[str] = Field(None, max_length=100)
    gst_number: Optional[str] = Field(None, max_length=20)
    address: Optional[str] = Field(None, max_length=255)
    material_master_ids: Optional[List[int]] = None

    @field_validator("gst_number")
    def validate_gst(cls, v):
        return normalize_and_validate_gst(v)


class SupplierMaterialItemIn(BaseSchema):
    material_master_id: int = Field(..., gt=0)
    default_rate: Optional[Decimal] = Field(None, gt=0, max_digits=18, decimal_places=2)
    lead_time_days: Optional[int] = Field(None, ge=0, le=365)


class SupplierMaterialsAssignRequest(BaseSchema):
    material_master_ids: Optional[List[int]] = None
    materials: Optional[List[SupplierMaterialItemIn]] = None


class SupplierMaterialOut(BaseSchema):
    id: int
    supplier_id: int
    material_master_id: int
    material_name: str
    category: Optional[str] = None
    unit_id: Optional[int] = None
    unit_name: Optional[str] = None
    brand: Optional[str] = None
    unique_code: Optional[str] = None
    default_rate: Optional[Decimal] = None
    lead_time_days: Optional[int] = None
    is_active: bool = True


class MaterialSupplierOut(BaseSchema):
    supplier_id: int
    supplier_name: str
    contact_person: Optional[str] = None
    phone_email: Optional[str] = None
    gst_number: Optional[str] = None
    default_rate: Optional[Decimal] = None
    lead_time_days: Optional[int] = None
    is_active: bool = True


# ================= PURCHASE ORDER =================
class PurchaseOrderCreate(BaseSchema):

    supplier_id: int = Field(
        ...,
        gt=0,
    )

    project_id: int = Field(
        ...,
        gt=0,
    )

    material_id: int = Field(
        ...,
        gt=0,
    )
    boq_item_id: Optional[int] = None
    quantity: Decimal = Field(
        ...,
        gt=0,
        max_digits=18,
        decimal_places=3,
    )

    rate: Decimal = Field(
        ...,
        gt=0,
        max_digits=18,
        decimal_places=2,
    )

    @field_validator("quantity", "rate")
    def positive(cls, v):

        if v <= 0:
            raise ValueError("Must be greater than 0")

        return v


class PurchaseOrderOut(BaseSchema):

    id: int

    material_id: Optional[int] = None
    supplier_id: Optional[int] = None
    project_id: Optional[int] = None
    boq_item_id: Optional[int] = None

    material_name: Optional[str] = None

    quantity: float = 0.0
    rate: float = 0.0

    total_amount: float = 0.0

    status: Optional[str] = "CREATED"
    created_at: Optional[datetime] = None


# ================= TRANSFER =================
class TransferMaterial(BaseSchema):

    id: int
    name: str


class TransferProject(BaseSchema):

    id: int
    name: str


class TransferCreate(BaseSchema):

    material_id: int = Field(
        ...,
        gt=0,
    )

    from_project_id: int = Field(
        ...,
        gt=0,
    )

    to_project_id: int = Field(
        ...,
        gt=0,
    )

    quantity: Decimal = Field(
        ...,
        gt=0,
        max_digits=18,
        decimal_places=3,
    )

    @field_validator("quantity")
    def positive(cls, v):

        if v <= 0:
            raise ValueError("Must be greater than 0")

        return v

    @field_validator("to_project_id")
    def validate_project_difference(
        cls,
        v,
        info,
    ):

        from_project_id = info.data.get("from_project_id")

        if from_project_id and from_project_id == v:
            raise ValueError("From and To project cannot be same")

        return v


class TransferOut(BaseSchema):

    id: int

    material: Optional[TransferMaterial] = None

    from_project: Optional[TransferProject] = None

    to_project: Optional[TransferProject] = None

    quantity: float

    status: str

    created_at: Optional[datetime] = None


class TransferStatusUpdate(BaseSchema):
    status: str = Field(..., description="Target status: COMPLETED or CANCELLED", examples=["COMPLETED"])


# ================= INVENTORY =================
class InventoryAdjustRequest(BaseSchema):

    material_id: int = Field(
        ...,
        gt=0,
        le=_INT32_MAX,
    )

    new_stock: Decimal = Field(
        ...,
        ge=0,
        le=_DECIMAL_18_3_MAX,
        max_digits=18,
        decimal_places=3,
        allow_inf_nan=False,
    )

    reason: str = Field(
        ...,
        min_length=3,
        max_length=255,
    )

    @field_validator("reason")
    def validate_reason(cls, v):

        if not v or not v.strip():
            raise ValueError("Reason required")

        return " ".join(v.strip().split())


class InventoryOut(BaseSchema):

    material_id: int

    material_name: str

    remaining_stock: float

    unit_id: Optional[int] = None

    unit_name: Optional[str] = ""

    avg_rate: float

    total_value: float

    project_id: int


class ProjectInventoryOut(BaseSchema):

    material_id: int

    material_name: str

    remaining_stock: float

    unit_id: Optional[int] = None

    unit_name: Optional[str] = ""

    avg_rate: float

    total_value: float

    project_id: int


class InventoryValuationOut(BaseSchema):

    project_id: Optional[int] = None

    total_value: float


# ================= LOG =================
class MaterialLogOut(BaseSchema):

    id: int
    boq_item_id: Optional[int] = None
    material_id: int
    material_name: Optional[str] = None
    supplier_id: Optional[int] = None
    supplier_name: Optional[str] = None

    type: TransactionType

    quantity: float
    rate: float

    avg_rate: Optional[float] = 0.0

    total_amount: float

    amount_paid: float
    payment_pending: float

    issue_type: Optional[str] = None

    project_id: Optional[int] = None
    task_id: Optional[int] = None

    created_at: Optional[datetime] = None


# ================= SUMMARY =================
class SummaryOut(BaseSchema):

    total_materials: int

    total_stock_value: float

    total_pending_payments: float


# ================= REPORT =================
class MaterialReport(BaseSchema):
    material_id: int
    material_code: Optional[str] = None
    material_master_id: Optional[int] = None
    material_master_name: Optional[str] = None

    material_master_brand: Optional[str] = None
    material_master_specification: Optional[str] = None
    material_master_hsn_code: Optional[str] = None
    unit_id: Optional[int] = None
    unit_name: Optional[str] = None
    material_name: str
    category: str

    supplier_id: Optional[int] = None
    supplier_name: Optional[str] = None

    project_id: int

    total_purchased: float
    total_used: float
    remaining_stock: float

    avg_rate: float
    stock_value: float

    payment_given: float
    payment_pending: float

    minimum_stock_level: float

    alert_type: str


class MaterialReportSummary(BaseSchema):

    total_materials: int

    total_purchased: float
    total_used: float
    total_remaining: float

    total_stock_value: float

    total_payment_given: float
    total_payment_pending: float

    in_stock_count: int
    low_stock_count: int
    out_of_stock_count: int


class MaterialReportResponse(BaseSchema):

    summary: MaterialReportSummary

    materials: list[MaterialReport]


# ================= PRICE HISTORY =================
class PriceHistoryOut(BaseSchema):

    rate: float

    date: str


# ================= LOW STOCK =================
class LowStockResponse(BaseSchema):

    material_id: int

    material_name: str

    total_purchased: float
    total_used: float

    remaining_stock: float

    total_cost: float

    payment_pending: float

    unit: str

    project_id: int


class PurchaseOrderUpdate(BaseSchema):
    quantity: Optional[Decimal] = None
    rate: Optional[Decimal] = None
    status: Optional[str] = None


class TransferListResponse(BaseSchema):
    total: int
    skip: int
    limit: int
    data: List[TransferOut]


class MaterialTransactionOut(BaseSchema):
    id: int

    material_id: int
    boq_item_id: Optional[int] = None
    project_id: Optional[int] = None
    task_id: Optional[int] = None

    type: TransactionType

    quantity: float
    rate: float
    avg_rate: float

    total_amount: float

    amount_paid: float
    payment_pending: float

    issue_type: Optional[IssueType] = None

    created_at: datetime


class InventoryAdjustResponse(BaseSchema):
    material_id: int
    material_name: str

    old_stock: float
    new_stock: float
    difference: float

    avg_rate: float

    reason: str
    reference_id: str

    message: str


class ProjectTransactionOut(BaseSchema):
    id: int

    type: str

    material_id: int
    material_name: str

    supplier_name: Optional[str]

    quantity: float
    total_amount: float

    project_id: int

    created_at: datetime


class InventoryItemOut(BaseSchema):
    material_id: int
    material_name: str

    remaining_stock: float

    unit_name: Optional[str]

    avg_rate: float

    total_value: float

    project_id: int


class AIMaterialRecommendationRequest(BaseSchema):
    project_id: int
    target_days: int = 30


class SupplierRecommendationDetail(BaseSchema):
    supplier_id: int
    supplier_name: str
    last_purchase_rate: float
    average_delivery_days: float
    supplier_score: float
    recommendation_reason: str


class RecommendationSummary(BaseSchema):
    critical_items: int
    warning_items: int
    estimated_budget: float


class MaterialRecommendationDetail(BaseSchema):
    material_id: int
    material_name: str
    current_stock: float
    remaining_days: float
    recommended_purchase: float
    estimated_cost: float
    priority: str
    reason: str
    risk: str
    unit_name: Optional[str] = None
    supplier_name: Optional[str] = None
    minimum_stock: Optional[float] = None
    recommended_supplier: Optional[SupplierRecommendationDetail] = None


class AIMaterialRecommendationResponse(BaseSchema):
    project_id: int
    summary: RecommendationSummary
    recommendations: List[MaterialRecommendationDetail]


class SupplierRecommendationResponse(BaseSchema):
    project_id: int
    supplier_recommendations: List[SupplierRecommendationDetail]


class AIProcurementSummaryResponse(BaseSchema):
    project_id: int
    procurement_summary: str
    overall_risk: str
    recommended_action: str
    estimated_budget: float
    critical_materials: List[str]


class DailyConsumptionItem(BaseSchema):
    date: str
    material_name: str
    quantity_used: float


class ConsumptionDaySummary(BaseSchema):
    date: str
    quantity_used: float
    material_name: Optional[str] = None


class MaterialConsumptionTrendResponse(BaseSchema):
    project_id: int
    period_days: int = 30
    daily_trends: List[DailyConsumptionItem]
    average_daily_consumption: float
    highest_consumption_day: Optional[ConsumptionDaySummary] = None
    lowest_consumption_day: Optional[ConsumptionDaySummary] = None


class ReorderAlertOut(BaseSchema):
    id: Optional[int] = None
    material_id: int
    material_name: str
    project_id: int
    remaining_stock: float
    minimum_stock: float
    recommended_quantity: float
    priority: str
    timestamp: str
    message: str


class ReorderAlertsResponse(BaseSchema):
    project_id: int
    alerts: List[ReorderAlertOut]
    total_alerts: int


# ==============================================================================
# BULK MATERIAL UPLOAD SCHEMAS
# ==============================================================================


class BulkMaterialError(BaseSchema):
    row: int
    column: Optional[str] = None
    message: str
    value: Optional[str] = None


class BulkMaterialRowPreview(BaseSchema):
    row_number: int
    project_id: int
    project_name: Optional[str] = None
    material_master_id: int
    material_name: Optional[str] = None
    unit_name: Optional[str] = None
    category: Optional[str] = None
    supplier_id: int
    supplier_name: Optional[str] = None
    purchase_rate: Decimal
    rate_type: RateType
    quantity_purchased: Decimal = Decimal("0")
    payment_given: Decimal = Decimal("0")
    minimum_stock_level: Decimal = Decimal("0")
    total_amount: Decimal = Decimal("0")
    status: str = "VALID"
    errors: List[str] = []


class BulkMaterialPreviewResponse(BaseSchema):
    total_rows: int
    valid_rows: int
    error_rows: int
    can_commit: bool
    import_token: Optional[str] = None
    errors: List[BulkMaterialError] = []
    preview_data: List[BulkMaterialRowPreview] = []


class BulkMaterialCommitRequest(BaseSchema):
    import_token: str


class BulkMaterialImportedItem(BaseSchema):
    id: int
    material_code: str
    material_name: str
    project_id: int
    supplier_id: int
    material_master_id: int
    purchase_rate: Decimal
    quantity_purchased: Decimal
    total_amount: Decimal
    payment_given: Decimal
    remaining_stock: Decimal


class BulkMaterialCommitResponse(BaseSchema):
    imported_count: int
    materials: List[BulkMaterialImportedItem]
    message: str
