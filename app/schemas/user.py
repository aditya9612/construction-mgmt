from datetime import date, datetime, timezone
from typing import Any, Optional, List
from pydantic import EmailStr, Field, field_validator, model_validator
from app.schemas.base import BaseSchema
from app.core.validators import (
    validate_pan,
    validate_aadhaar,
    validate_mobile,
    validate_full_name,
    validate_joining_date,
    validate_password,
)


class UserRoleSchema(BaseSchema):
    value: str


class UserCreate(BaseSchema):
    email: str
    password: str
    full_name: Optional[str] = None
    role: Optional[str] = None


class UserLogin(BaseSchema):
    mobile: str


class OTPLoginResponse(BaseSchema):
    message: str
    mobile: str


class OTPRequest(BaseSchema):
    mobile: str


class OTPVerify(BaseSchema):
    mobile: str
    otp: str


# -------- CREATE --------
class UserCreatePayload(BaseSchema):
    # email: Optional[EmailStr] = None
    email: EmailStr
    password: Optional[str] = None
    mobile_number: str
    full_name: Optional[str] = None
    role: str
    address: Optional[str] = None
    pan_number: Optional[str] = None
    aadhaar_number: Optional[str] = None
    designation: Optional[str] = Field(None, max_length=100)
    department: Optional[str] = Field(None, max_length=100)
    joining_date: Optional[date] = None
    is_active: bool = True

    @field_validator("pan_number")
    @classmethod
    def pan_validator(cls, v):
        return validate_pan(v)

    @field_validator("aadhaar_number")
    @classmethod
    def aadhaar_validator(cls, v):
        return validate_aadhaar(v)

    @field_validator("mobile_number")
    @classmethod
    def mobile_validator(cls, v):
        return validate_mobile(v)

    @field_validator("full_name")
    @classmethod
    def full_name_validator(cls, v):
        return validate_full_name(v)

    @field_validator("joining_date")
    @classmethod
    def joining_date_validator(cls, v):
        return validate_joining_date(v)

    @field_validator("password")
    @classmethod
    def password_validator(cls, v):
        return validate_password(v)


# -------- UPDATE --------
class UserUpdatePayload(BaseSchema):
    full_name: Optional[str] = None
    mobile_number: Optional[str] = None
    email: Optional[EmailStr] = None
    role: Optional[str] = None
    address: Optional[str] = None
    pan_number: Optional[str] = None
    aadhaar_number: Optional[str] = None
    designation: Optional[str] = Field(None, max_length=100)
    department: Optional[str] = Field(None, max_length=100)
    joining_date: Optional[date] = None
    is_active: Optional[bool] = None
    status: Optional[str] = None

    @field_validator("is_active", mode="before")
    @classmethod
    def validate_is_active(cls, v):
        if v is None:
            return v
        if isinstance(v, bool):
            return v
        if isinstance(v, str):
            v_clean = v.strip().lower()
            if v_clean in ["false", "0", "inactive", "deactivated", "disabled"]:
                return False
            if v_clean in ["true", "1", "active", "enabled"]:
                return True
        if isinstance(v, (int, float)):
            return bool(v)
        return v

    @field_validator("pan_number")
    @classmethod
    def pan_validator(cls, v):
        return validate_pan(v)

    @field_validator("aadhaar_number")
    @classmethod
    def aadhaar_validator(cls, v):
        return validate_aadhaar(v)

    @field_validator("mobile_number")
    @classmethod
    def mobile_validator(cls, v):
        return validate_mobile(v)

    @field_validator("full_name")
    @classmethod
    def full_name_validator(cls, v):
        return validate_full_name(v)

    @field_validator("joining_date")
    @classmethod
    def joining_date_validator(cls, v):
        return validate_joining_date(v)


class UserOut(BaseSchema):
    user_id: int
    full_name: Optional[str]
    role: str
    mobile_number: Optional[str]
    email: Optional[str]
    address: Optional[str]
    pan_number: Optional[str]
    aadhaar_number: Optional[str]
    profile_image: Optional[str]
    designation: Optional[str]
    department: Optional[str]
    joining_date: Optional[date]
    is_active: bool
    company_id: Optional[int] = None
    is_super_admin: bool = False

    @model_validator(mode="before")
    @classmethod
    def from_orm_adapter(cls, data: Any) -> Any:
        if hasattr(data, "__tablename__") and data.__tablename__ == "users":
            return {
                "user_id": data.id,
                "full_name": data.full_name,
                "role": data.role.value if hasattr(data.role, "value") else data.role,
                "mobile_number": data.mobile,
                "email": data.email,
                "address": getattr(data, "address", None),
                "pan_number": getattr(data, "pan_number", None),
                "aadhaar_number": getattr(data, "aadhaar_number", None),
                "profile_image": getattr(data, "profile_image", None),
                "designation": getattr(data, "designation", None),
                "department": getattr(data, "department", None),
                "joining_date": getattr(data, "joining_date", None),
                "is_active": data.is_active,
                "company_id": getattr(data, "company_id", None),
                "is_super_admin": getattr(data, "is_super_admin", False),
            }
        return data


class UserAuditOut(BaseSchema):
    id: int
    user_id: int
    field_name: str
    old_value: Optional[str]
    new_value: Optional[str]
    changed_by: Optional[int]
    changed_at: datetime


class UserAttendanceOut(BaseSchema):
    id: int
    user_id: int
    project_id: Optional[int]
    attendance_date: date
    status: str
    in_time: Optional[datetime]
    out_time: Optional[datetime]
    working_hours: float
    overtime_hours: float
    overtime_rate: float
    check_in_image: Optional[str]
    check_out_image: Optional[str]
    check_in_address: Optional[str]
    check_in_latitude: Optional[float] = None
    check_in_longitude: Optional[float] = None
    check_out_address: Optional[str]
    check_out_latitude: Optional[float] = None
    check_out_longitude: Optional[float] = None
    task_id: Optional[int]
    task_description: Optional[str]
    remarks: Optional[str] = None
    work_summary: Optional[str] = None
    task_deadline_reason: Optional[str] = None
    work_report_pdf: Optional[str] = None
    is_approved: bool = False
    approved_by_id: Optional[int] = None
    is_outside_geofence: bool = False
    is_late: bool = False
    late_minutes: int = 0
    is_early_departure: bool = False
    early_minutes: int = 0
    work_location_type: Optional[str] = None

    @model_validator(mode="after")
    def ensure_timezone_aware(self):
        if self.in_time and self.in_time.tzinfo is None:
            self.in_time = self.in_time.replace(tzinfo=timezone.utc)
        if self.out_time and self.out_time.tzinfo is None:
            self.out_time = self.out_time.replace(tzinfo=timezone.utc)
        return self

def _normalize_worker_codes(codes: Optional[List[str]]) -> Optional[List[str]]:
    """Strip whitespace and remove blank entries from optional worker_codes list."""
    if codes is None:
        return None
    cleaned = [c.strip() for c in codes if isinstance(c, str) and c.strip()]
    return cleaned or None


class ProxyBulkCheckInForm(BaseSchema):
    project_id: Optional[int] = None
    user_ids: List[int] = []
    worker_codes: Optional[List[str]] = None
    remarks: Optional[str] = None

    @field_validator("worker_codes", mode="before")
    @classmethod
    def clean_worker_codes(cls, v):
        return _normalize_worker_codes(v)

    @model_validator(mode="after")
    def require_target_users(self):
        if not self.user_ids and not self.worker_codes:
            raise ValueError("Provide at least one user_id or worker_code.")
        return self


class ProxyBulkCheckOutForm(BaseSchema):
    attendance_ids: List[int] = []
    worker_codes: Optional[List[str]] = None
    remarks: Optional[str] = None

    @field_validator("worker_codes", mode="before")
    @classmethod
    def clean_worker_codes(cls, v):
        return _normalize_worker_codes(v)

    @model_validator(mode="after")
    def require_target_attendances(self):
        if not self.attendance_ids and not self.worker_codes:
            raise ValueError("Provide at least one attendance_id or worker_code.")
        return self
