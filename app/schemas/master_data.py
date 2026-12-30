from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from typing import Optional
from decimal import Decimal
from app.core import enums as e
from app.core.validators import validate_positive_decimal

# =====================================================

# COMMON

# =====================================================


class MasterDataBase(BaseModel):

    name: str

    # unique_code: Optional[str] = None

    category: Optional[str] = None

    @field_validator("name")
    def validate_name(cls, v):

        if not v.strip():
            raise ValueError("Name cannot be empty")

        return v.strip()


# =====================================================

# UNIT

# =====================================================


class UnitCreate(MasterDataBase):
    pass


class UnitUpdate(BaseModel):

    name: Optional[str] = None

    # unique_code: Optional[str] = None

    category: Optional[str] = None

    is_active: Optional[bool] = None

    @field_validator("name")
    def validate_name(cls, v):
        if v is None:
            return v
        if not isinstance(v, str):
            raise ValueError("Name must be a string")
        v_stripped = v.strip()
        if not v_stripped:
            raise ValueError("Name cannot be empty")
        return v_stripped



class UnitOut(BaseModel):

    id: int

    name: str

    unique_code: Optional[str]

    category: Optional[str]

    is_active: bool

    model_config = ConfigDict(from_attributes=True)


# =====================================================

# LABOUR TYPE MASTER

# =====================================================


# =====================================================
# LABOUR TYPE MASTER
# =====================================================


class LabourTypeCreate(MasterDataBase):

    skill_category: e.SkillType

    default_daily_wage: Decimal

    default_working_hours: int = 8

    default_ot_rate_per_hour: Optional[Decimal] = None

    is_active: bool = True

    @field_validator("default_daily_wage")
    def validate_daily_wage(cls, v):

        return validate_positive_decimal(v, "Default daily wage")

    @field_validator("default_ot_rate_per_hour")
    def validate_ot_rate(cls, v):

        if v is None:
            return v

        return validate_positive_decimal(v, "Default OT rate")


class LabourTypeUpdate(BaseModel):

    name: Optional[str] = None

    # unique_code: Optional[str] = None

    category: Optional[str] = None

    skill_category: Optional[e.SkillType] = None

    default_daily_wage: Optional[Decimal] = None

    default_working_hours: Optional[int] = None

    default_ot_rate_per_hour: Optional[Decimal] = None

    is_active: Optional[bool] = None

    @field_validator("name")
    def validate_name(cls, v):
        if v is None:
            return v
        if not isinstance(v, str):
            raise ValueError("Name must be a string")
        v_stripped = v.strip()
        if not v_stripped:
            raise ValueError("Name cannot be empty")
        return v_stripped


    @field_validator("default_daily_wage")
    def validate_daily_wage(cls, v):

        if v is None:
            return v

        return validate_positive_decimal(v, "Default daily wage")

    @field_validator("default_ot_rate_per_hour")
    def validate_ot_rate(cls, v):

        if v is None:
            return v

        return validate_positive_decimal(v, "Default OT rate")


class LabourTypeOut(MasterDataBase):

    id: int

    unique_code: Optional[str]

    default_daily_wage: Decimal

    default_working_hours: int

    skill_category: e.SkillType

    default_ot_rate_per_hour: Optional[Decimal]

    is_active: bool

    model_config = ConfigDict(from_attributes=True)


# =====================================================

# ACTIVITY TYPE

# =====================================================


class ActivityTypeCreate(MasterDataBase):

    default_unit_id: Optional[int] = None


class ActivityTypeUpdate(BaseModel):

    name: Optional[str] = None

    category: Optional[str] = None

    default_unit_id: Optional[int] = None

    is_active: Optional[bool] = None

    @field_validator("name")
    def validate_name(cls, v):
        if v is None:
            return v
        if not isinstance(v, str):
            raise ValueError("Name must be a string")
        v_stripped = v.strip()
        if not v_stripped:
            raise ValueError("Name cannot be empty")
        return v_stripped



class ActivityTypeOut(MasterDataBase):

    id: int

    unique_code: Optional[str]

    default_unit_id: Optional[int]

    is_active: bool

    model_config = ConfigDict(from_attributes=True)


_INT32_MAX = 2_147_483_647
_DECIMAL_18_2_MAX = Decimal("9999999999999999.99")


# =====================================================

# MATERIAL MASTER

# =====================================================


class MaterialMasterCreate(MasterDataBase):

    unit_id: int = Field(..., gt=0, le=_INT32_MAX)

    brand: Optional[str] = None

    specification: Optional[str] = None

    hsn_code: Optional[str] = None

    default_rate: Optional[Decimal] = Field(
        None,
        ge=0,
        le=_DECIMAL_18_2_MAX,
        max_digits=18,
        decimal_places=2,
        allow_inf_nan=False,
    )

    minimum_stock_level: Optional[int] = Field(0, ge=0, le=_INT32_MAX)

    is_active: bool = True


class MaterialMasterUpdate(BaseModel):

    name: Optional[str] = None

    unit_id: Optional[int] = Field(None, gt=0, le=_INT32_MAX)

    category: Optional[str] = None

    brand: Optional[str] = None

    specification: Optional[str] = None

    hsn_code: Optional[str] = None

    default_rate: Optional[Decimal] = Field(
        None,
        ge=0,
        le=_DECIMAL_18_2_MAX,
        max_digits=18,
        decimal_places=2,
        allow_inf_nan=False,
    )

    minimum_stock_level: Optional[int] = Field(None, ge=0, le=_INT32_MAX)

    is_active: Optional[bool] = None

    @field_validator("name")
    def validate_name(cls, v):
        if v is None:
            return v
        if not isinstance(v, str):
            raise ValueError("Name must be a string")
        v_stripped = v.strip()
        if not v_stripped:
            raise ValueError("Name cannot be empty")
        return v_stripped



class MaterialMasterOut(MasterDataBase):

    id: int

    unit_id: int
    unit_name: Optional[str] = None
    brand: Optional[str]

    unique_code: Optional[str]

    specification: Optional[str]

    hsn_code: Optional[str]

    default_rate: Optional[Decimal]

    minimum_stock_level: Optional[int]

    is_active: bool

    model_config = ConfigDict(from_attributes=True)


class MaterialMasterBulkItem(BaseModel):

    name: str
    unit_id: Optional[int] = Field(None, gt=0, le=_INT32_MAX)
    unit_name: Optional[str] = None
    category: Optional[str] = None
    brand: Optional[str] = None
    specification: Optional[str] = None
    hsn_code: Optional[str] = None
    default_rate: Optional[Decimal] = Field(
        None,
        ge=0,
        le=_DECIMAL_18_2_MAX,
        max_digits=18,
        decimal_places=2,
        allow_inf_nan=False,
    )
    minimum_stock_level: Optional[int] = Field(0, ge=0, le=_INT32_MAX)
    is_active: bool = True

    @field_validator("name")
    def validate_name(cls, v):
        if not isinstance(v, str) or not v.strip():
            raise ValueError("Name cannot be empty")
        stripped = v.strip()
        if len(stripped) > 150:
            raise ValueError("Name cannot exceed 150 characters")
        return stripped

    @field_validator("unit_name")
    def validate_unit_name(cls, v):
        if v is None:
            return None
        stripped = v.strip()
        return stripped or None

    @model_validator(mode="after")
    def validate_unit_reference(self):
        if self.unit_id is None and not self.unit_name:
            raise ValueError("Either unit_id or unit_name must be provided")
        return self


class MaterialMasterBulkCreate(BaseModel):

    items: list[MaterialMasterBulkItem] = Field(..., min_length=1, max_length=500)
    skip_duplicates: bool = False


class MaterialMasterBulkRowError(BaseModel):

    row: int
    field: str
    message: str


class MaterialMasterBulkSkippedItem(BaseModel):

    row: int
    name: str
    reason: str


class MaterialMasterBulkResponse(BaseModel):

    success: bool = True
    message: str
    total_rows: int
    created_count: int
    skipped_count: int = 0
    created_items: list[MaterialMasterOut]
    skipped_items: list[MaterialMasterBulkSkippedItem] = []


# =====================================================

# UNIFIED

# =====================================================


class MasterDataUnified(BaseModel):

    id: int

    name: str

    unique_code: Optional[str]

    category: Optional[str]

    system_tag: str

    unit: Optional[str] = None

    skill_category: Optional[e.SkillType] = None


# =====================================================

# STATS

# =====================================================


class MasterDataStats(BaseModel):

    total_materials: int

    total_labour_types: int

    total_activity_types: int

    total_units: int
