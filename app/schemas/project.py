import json
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any, List, Optional, Union
from enum import Enum

from fastapi import File, Form, HTTPException, UploadFile
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    computed_field,
    field_serializer,
    field_validator,
    model_validator,
)
from typing_extensions import Annotated
from app.core.enums import (
    ChecklistStatus,
    DocumentStatus,
    IssueCategory,
    IssuePriority,
    IssueStatus,
    MilestoneStatus,
    OTPolicyType,
    ProjectStatus,
    QCStatus,
    SafetyChecklistStatus,
    SiteRequestStatus,
    SiteRequestType,
    TaskPriority,
    TaskStatus,
    WeatherType,
    WorkActivityStatus,
    ProjectType,
    LocationType,
)
from app.schemas.base import BaseSchema
from pydantic_core.core_schema import ValidationInfo
from datetime import date as dt_date
from app.core.validators import (
    validate_activity_name,
    validate_drawing_name,
    validate_non_empty_string,
    validate_progress_date,
    validate_progress_remarks,
    validate_start_end_dates,
    validate_unit,
    validate_work_activity_date,
)
from pydantic import Field

# ===================== PROJECT =====================


class ProjectCreate(BaseSchema):
    project_name: str
    owner_id: int
    description: Optional[str] = None
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    status: Optional[ProjectStatus] = ProjectStatus.PLANNED

    type: Optional[ProjectType] = None
    location_type: Optional[LocationType] = None
    site_address: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    country: Optional[str] = None
    pincode: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None

    shift_start_time: Optional[time] = Field(
        default=time(9, 0), description="Default shift start time (09:00 IST)"
    )
    shift_end_time: Optional[time] = Field(
        default=time(18, 0), description="Default shift end time (18:00 IST)"
    )
    grace_period_minutes: int = 15

    budget_amount: Optional[Decimal] = None

    @field_validator("end_date")
    def validate_dates(cls, v, info: ValidationInfo):

        return validate_start_end_dates(info.data.get("start_date"), v)


class ProjectUpdate(BaseSchema):
    project_name: Optional[str] = None
    description: Optional[str] = None
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    status: Optional[ProjectStatus] = None

    type: Optional[ProjectType] = None
    location_type: Optional[LocationType] = None
    site_address: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    country: Optional[str] = None
    pincode: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None

    shift_start_time: Optional[time] = None
    shift_end_time: Optional[time] = None
    grace_period_minutes: Optional[int] = None

    budget_amount: Optional[Decimal] = None

    @field_validator("end_date")
    def validate_dates(cls, v, info: ValidationInfo):

        return validate_start_end_dates(info.data.get("start_date"), v)


class ProjectOut(BaseSchema):
    id: int
    business_id: str = Field(..., description="Auto-generated project ID (PRJ001)")
    project_name: str
    owner_id: int
    description: Optional[str]
    start_date: Optional[date]
    end_date: Optional[date]
    status: str
    completion_percentage: float = 0.0
    execution_completion_percentage: float = 0.0
    total_milestones: int = 0
    total_tasks: int = 0
    completed_tasks: int = 0
    delayed_tasks: int = 0

    type: Optional[str] = None
    location_type: Optional[str] = None
    site_address: Optional[str] = None
    city: Optional[str] = None
    state: Optional[str] = None
    country: Optional[str] = None
    pincode: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None

    shift_start_time: Optional[time] = None
    shift_end_time: Optional[time] = None
    grace_period_minutes: int = 15

    quotation_id: Optional[int] = None
    budget_amount: Decimal = Decimal("0.00")

    @field_validator("business_id")
    def validate_business_id(cls, v):
        # Allow legacy business_id formats (e.g. '1') without failing serialization
        return v

    class Config:
        from_attributes = True


class ProjectMemberAssign(BaseSchema):
    user_id: int


class ProjectMemberOut(BaseSchema):
    user_id: int
    full_name: Optional[str] = None
    email: Optional[str] = None
    role: Optional[str] = None


# ===================== MILESTONE =====================


class MilestoneCreate(BaseSchema):
    title: str
    description: Optional[str] = None
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    actual_start_date: Optional[date] = None
    actual_end_date: Optional[date] = None
    status: Optional[MilestoneStatus] = MilestoneStatus.PLANNED

    @field_validator("end_date")
    def validate_dates(cls, v, info: ValidationInfo):
        return validate_start_end_dates(info.data.get("start_date"), v)

    @field_validator("actual_end_date")
    def validate_actual_dates(cls, v, info: ValidationInfo):
        return validate_start_end_dates(info.data.get("actual_start_date"), v)

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "title": "Foundation & Plinth Work",
                "description": "Excavation, PCC, and plinth beam casting",
                "start_date": "2026-09-09",
                "end_date": "2026-10-15",
                "status": "Planned",
            }
        }
    )


class MilestoneUpdate(BaseSchema):
    title: Optional[str] = None
    description: Optional[str] = None
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    actual_start_date: Optional[date] = None
    actual_end_date: Optional[date] = None
    status: Optional[MilestoneStatus] = None

    @field_validator("end_date")
    def validate_dates(cls, v, info: ValidationInfo):
        return validate_start_end_dates(info.data.get("start_date"), v)

    @field_validator("actual_end_date")
    def validate_actual_dates(cls, v, info: ValidationInfo):
        return validate_start_end_dates(info.data.get("actual_start_date"), v)

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "title": "Foundation & Plinth Work Updated",
                "description": "Updated work details",
                "start_date": "2026-09-09",
                "end_date": "2026-10-20",
                "status": "In Progress",
            }
        }
    )


class MilestoneOut(BaseSchema):
    id: int
    project_id: int
    title: str
    description: Optional[str] = None
    start_date: Optional[date] = None
    end_date: Optional[date] = None
    actual_start_date: Optional[date] = None
    actual_end_date: Optional[date] = None
    status: MilestoneStatus
    total_tasks: int = 0
    completed_tasks: int = 0
    pending_tasks: int = 0
    delayed_tasks: int = 0
    is_delayed: bool = False
    completion_percentage: float = 0.0
    execution_completion_percentage: float = 0.0


# ===================== TASK =====================


class TaskCreate(BaseSchema):
    title: str
    description: Optional[str] = None

    priority: Union[int, TaskPriority]

    status: TaskStatus = TaskStatus.PLANNED

    start_date: Optional[date] = None
    end_date: Optional[date] = None

    assigned_user_ids: Optional[list[int]] = None

    activity_type_id: Optional[int] = None

    milestone_id: Optional[int] = None

    boq_id: Optional[int] = None

    @field_validator("end_date")
    def validate_dates(cls, v, info: ValidationInfo):

        return validate_start_end_dates(
            info.data.get("start_date"),
            v,
        )


# =========================================================
# TASK CREATE FORM (multipart/form-data support)
# =========================================================


class TaskCreateForm:

    def __init__(
        self,
        title: str = Form(...),
        description: Optional[str] = Form(None),
        priority: Union[int, TaskPriority] = Form(...),
        status: TaskStatus = Form(TaskStatus.PLANNED),
        start_date: Optional[date] = Form(None),
        end_date: Optional[date] = Form(None),
        assigned_user_ids: Optional[str] = Form(None),
        activity_type_id: Optional[int] = Form(None),
        milestone_id: Optional[int] = Form(None),
        boq_id: Optional[int] = Form(None),
    ):

        self.title = title

        self.description = description

        self.priority = priority

        self.status = status

        self.start_date = start_date

        self.end_date = end_date

        parsed_ids = None
        if assigned_user_ids:
            try:
                parsed = json.loads(assigned_user_ids)
                parsed_ids = parsed if isinstance(parsed, list) else [parsed]
            except json.JSONDecodeError:
                parsed_ids = [
                    int(x.strip())
                    for x in assigned_user_ids.split(",")
                    if x.strip().isdigit()
                ]

        self.assigned_user_ids = parsed_ids

        self.activity_type_id = activity_type_id

        self.milestone_id = milestone_id

        self.boq_id = boq_id

    # =====================================================
    # CONVERT TO PYDANTIC SCHEMA
    # =====================================================

    def to_schema(self) -> TaskCreate:

        return TaskCreate(
            title=self.title,
            description=self.description,
            priority=self.priority,
            status=self.status,
            start_date=self.start_date,
            end_date=self.end_date,
            assigned_user_ids=self.assigned_user_ids,
            activity_type_id=self.activity_type_id,
            milestone_id=self.milestone_id,
            boq_id=self.boq_id,
        )


class TaskUpdate(BaseSchema):
    title: str
    description: Optional[str] = None
    priority: Union[int, TaskPriority]

    start_date: Optional[date] = None

    end_date: Optional[date] = None

    status: Optional[TaskStatus] = None

    assigned_user_ids: Optional[list[int]] = None

    activity_type_id: Optional[int] = None

    milestone_id: Optional[int] = None

    boq_id: Optional[int] = None

    @field_validator("end_date")
    def validate_dates(cls, v, info: ValidationInfo):

        return validate_start_end_dates(
            info.data.get("start_date"),
            v,
        )


# =========================================================
# TASK UPDATE FORM (multipart/form-data support)
# =========================================================


class TaskUpdateForm:

    def __init__(
        self,
        title: str = Form(...),
        description: Optional[str] = Form(None),
        priority: Union[int, TaskPriority] = Form(...),
        start_date: Optional[date] = Form(None),
        end_date: Optional[date] = Form(None),
        status: Optional[TaskStatus] = Form(None),
        assigned_user_ids: Optional[str] = Form(None),
        activity_type_id: Optional[int] = Form(None),
        milestone_id: Optional[int] = Form(None),
        boq_id: Optional[int] = Form(None),
        remove_audio: bool = Form(False),
        remove_image: bool = Form(False),
    ):

        self.title = title

        self.description = description

        self.priority = priority

        self.start_date = start_date

        self.end_date = end_date

        self.status = status

        parsed_ids = None
        if assigned_user_ids:
            try:
                parsed = json.loads(assigned_user_ids)
                parsed_ids = parsed if isinstance(parsed, list) else [parsed]
            except json.JSONDecodeError:
                parsed_ids = [
                    int(x.strip())
                    for x in assigned_user_ids.split(",")
                    if x.strip().isdigit()
                ]

        self.assigned_user_ids = parsed_ids

        self.activity_type_id = activity_type_id

        self.milestone_id = milestone_id

        self.boq_id = boq_id

        self.remove_audio = remove_audio

        self.remove_image = remove_image

    def to_schema(self) -> TaskUpdate:

        return TaskUpdate(
            title=self.title,
            description=self.description,
            priority=self.priority,
            start_date=self.start_date,
            end_date=self.end_date,
            status=self.status,
            assigned_user_ids=self.assigned_user_ids,
            activity_type_id=self.activity_type_id,
            milestone_id=self.milestone_id,
            boq_id=self.boq_id,
        )


class AssignedUserOut(BaseSchema):
    id: int
    name: str
    role: Optional[str] = None


class TaskOut(BaseSchema):

    id: int

    project_id: int

    milestone_id: Optional[int] = None

    boq_id: Optional[int] = None

    title: str

    description: Optional[str] = None

    priority: TaskPriority

    status: TaskStatus

    start_date: Optional[date] = None

    end_date: Optional[date] = None

    actual_start_date: Optional[date] = None

    actual_end_date: Optional[date] = None

    created_by_user_id: int

    assigned_users: list[AssignedUserOut] = []

    completion_percentage: float

    is_delayed: bool

    execution_duration: int = 0

    delay_days: int = 0

    actual_cost: float = 0.0

    planned_cost: float = 0.0

    # ================= TASK MEDIA =================

    audio_instruction_url: Optional[str] = None

    instruction_image_url: Optional[str] = None

    task_icon: Optional[str] = None


class TaskProgressUpdate(BaseSchema):

    percentage: Annotated[int, Field(ge=0, le=100)]

    remarks: Optional[str] = None


class TaskProgressOut(BaseSchema):

    id: int

    task_id: int

    percentage: int

    remarks: Optional[str] = None

    created_at: datetime


class TaskPass(BaseSchema):

    new_user_id: int

    remark: Optional[str] = None


class TaskStatusUpdate(BaseSchema):

    status: TaskStatus


# =========================================================
# TASK REQUEST
# =========================================================


def _validate_task_request_description(v: Optional[str]) -> Optional[str]:
    """Normalizes optional task-request description and enforces 3..5000 chars when provided."""
    if v is None:
        return None
    v_stripped = v.strip()
    if not v_stripped or v_stripped.lower() in ("null", "undefined"):
        return None
    if len(v_stripped) < 3:
        raise ValueError("Description must be at least 3 characters")
    if len(v_stripped) > 5000:
        raise ValueError("Description cannot exceed 5000 characters")
    return v_stripped


class TaskRequestBase(BaseModel):
    title: str = Field(..., min_length=3, max_length=255, description="Title of the task request")
    category: str = Field(..., min_length=3, max_length=100, description="Category of the task request (e.g. Construction, Electrical, General)")
    project_id: int = Field(..., description="Project ID")
    priority: str = Field(..., min_length=3, max_length=20, description="Priority (LOW, MEDIUM, HIGH)")
    description: Optional[str] = Field(default=None, max_length=5000, description="Detailed description of the task request")
    attachment_url: Optional[str] = Field(default=None, description="Attachment URL or filename")
    assigned_to: Optional[int] = Field(default=None, description="User ID of assignee")

    @field_validator("title", "category")
    @classmethod
    def validate_title_category(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Field cannot be empty or whitespace only")
        v_stripped = v.strip()
        if len(v_stripped) < 3:
            raise ValueError("Field must be at least 3 characters")
        return v_stripped

    @field_validator("priority")
    @classmethod
    def validate_priority(cls, v: str) -> str:
        if not v:
            raise ValueError("Priority cannot be empty")
        v_upper = v.strip().upper()
        if v_upper not in ("LOW", "MEDIUM", "HIGH"):
            raise ValueError("Priority must be one of: LOW, MEDIUM, HIGH")
        return v_upper

    @field_validator("description")
    @classmethod
    def validate_description(cls, v: Optional[str]) -> Optional[str]:
        return _validate_task_request_description(v)

    @field_validator("attachment_url")
    @classmethod
    def validate_attachment_url(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        v_stripped = v.strip()
        if not v_stripped or v_stripped.lower() in ("null", "undefined"):
            return None
        lower_v = v_stripped.lower()
        if any(lower_v.startswith(s) for s in ("http:", "https:", "javascript:", "data:", "file:", "ftp:")):
            raise ValueError("External URLs and script schemes are not allowed in attachment_url")
        if not lower_v.startswith("/uploads/task_requests/"):
            raise ValueError("attachment_url must be a valid server-managed task request attachment path")
        return v_stripped


# =========================================================
# JSON REQUEST
# =========================================================


class TaskRequestCreate(TaskRequestBase):
    pass


# =========================================================
# FORM DATA REQUEST
# =========================================================


class TaskRequestCreateForm:

    def __init__(
        self,
        project_id: int = Form(..., description="Project ID"),
        title: str = Form(..., min_length=3, max_length=255, description="Title of the task request"),
        category: str = Form(..., min_length=3, max_length=100, description="Category of the task request (e.g. Construction, Electrical, General)"),
        priority: str = Form(..., min_length=3, max_length=20, description="Priority (LOW, MEDIUM, HIGH)"),
        description: Optional[str] = Form(None, max_length=5000, description="Detailed description of the task request"),
        assigned_to: Optional[int] = Form(None, description="User ID to assign to"),
        attachment: Optional[UploadFile] = File(None, description="Attachment file"),
        file: Optional[UploadFile] = File(None, description="Attachment file (alias)"),
        attachment_url: Optional[str] = Form(None, description="Attachment URL or filename"),
    ):
        self.project_id = project_id
        self.title = title
        self.category = category
        self.priority = priority
        self.description = description
        self.assigned_to = assigned_to
        self.attachment = attachment or file
        self.file = file
        self.attachment_url = attachment_url

    def to_schema(self) -> TaskRequestCreate:
        clean_title = self.title.strip() if self.title else ""
        if not clean_title or len(clean_title) < 3:
            raise HTTPException(status_code=422, detail="Title must be at least 3 characters")
        if len(clean_title) > 255:
            raise HTTPException(status_code=422, detail="Title cannot exceed 255 characters")

        clean_category = self.category.strip() if self.category else ""
        if not clean_category or len(clean_category) < 3:
            raise HTTPException(status_code=422, detail="Category must be at least 3 characters")
        if len(clean_category) > 100:
            raise HTTPException(status_code=422, detail="Category cannot exceed 100 characters")

        clean_priority = self.priority.strip().upper() if self.priority else ""
        if not clean_priority or clean_priority.lower() == "null":
            raise HTTPException(status_code=422, detail="Priority cannot be empty")
        if clean_priority not in ("LOW", "MEDIUM", "HIGH"):
            raise HTTPException(status_code=422, detail="Priority must be one of: LOW, MEDIUM, HIGH")

        try:
            clean_desc = _validate_task_request_description(self.description)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))

        has_file = bool(
            (self.attachment and getattr(self.attachment, "filename", None) and self.attachment.filename.strip())
            or (self.file and getattr(self.file, "filename", None) and self.file.filename.strip())
        )
        clean_att_url = self.attachment_url.strip() if self.attachment_url else None
        if clean_att_url in ("", "null", "undefined"):
            clean_att_url = None

        if has_file:
            clean_att_url = None
        elif clean_att_url is not None:
            raise HTTPException(
                status_code=422,
                detail="attachment_url cannot be manually specified during creation; upload an attachment file instead",
            )

        return TaskRequestCreate(
            project_id=self.project_id,
            title=clean_title,
            category=clean_category,
            priority=clean_priority,
            description=clean_desc,
            attachment_url=clean_att_url,
            assigned_to=self.assigned_to,
        )


# =========================================================
# UPDATE
# =========================================================


class TaskRequestUpdate(BaseModel):
    title: str = Field(..., min_length=3, max_length=255, description="Title of the task request")
    category: str = Field(..., min_length=3, max_length=100, description="Category of the task request (e.g. Construction, Electrical, General)")
    priority: str = Field(..., min_length=3, max_length=20, description="Priority (LOW, MEDIUM, HIGH)")
    status: str = Field(..., min_length=1, description="Status (PENDING, APPROVED, REJECTED)")
    description: Optional[str] = Field(default=None, max_length=5000, description="Detailed description of the task request")
    attachment_url: Optional[str] = Field(default=None, description="Attachment URL or filename")
    assigned_to: Optional[int] = Field(default=None, description="User ID of assignee")
    is_deleted: Optional[bool] = Field(default=False, description="Soft delete flag")

    @field_validator("title", "category")
    @classmethod
    def validate_non_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Field cannot be empty or whitespace only")
        v_stripped = v.strip()
        if len(v_stripped) < 3:
            raise ValueError("Field must be at least 3 characters")
        return v_stripped

    @field_validator("status")
    @classmethod
    def validate_status(cls, v: str) -> str:
        v_upper = v.strip().upper()
        if v_upper in ("ACCEPT", "ACCEPTED"):
            return "APPROVED"
        if v_upper in ("REJECT",):
            return "REJECTED"
        if v_upper not in ("PENDING", "APPROVED", "REJECTED"):
            raise ValueError("Status must be one of: PENDING, APPROVED, REJECTED")
        return v_upper

    @field_validator("priority")
    @classmethod
    def validate_priority(cls, v: str) -> str:
        v_upper = v.strip().upper()
        if v_upper not in ("LOW", "MEDIUM", "HIGH"):
            raise ValueError("Priority must be one of: LOW, MEDIUM, HIGH")
        return v_upper

    @field_validator("description")
    @classmethod
    def validate_description(cls, v: Optional[str]) -> Optional[str]:
        return _validate_task_request_description(v)

    @field_validator("attachment_url")
    @classmethod
    def validate_attachment_url(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        v_stripped = v.strip()
        if not v_stripped or v_stripped.lower() in ("null", "undefined"):
            return None
        lower_v = v_stripped.lower()
        if any(lower_v.startswith(s) for s in ("http:", "https:", "javascript:", "data:", "file:", "ftp:")):
            raise ValueError("External URLs and script schemes are not allowed in attachment_url")
        if not lower_v.startswith("/uploads/task_requests/"):
            raise ValueError("attachment_url must be a valid server-managed task request attachment path")
        return v_stripped


# =========================================================
# RESPONSE
# =========================================================


class TaskRequestResponse(TaskRequestBase):
    id: int
    status: str
    is_deleted: bool
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


# ===================== COMMENTS =====================


class CommentCreate(BaseSchema):
    content: str


class CommentOut(BaseSchema):
    id: int
    task_id: int
    author_user_id: int
    content: str


# ===================== DSR BASE =====================


class DSRBase(BaseSchema):
    project_id: int
    task_id: Optional[int] = None
    report_date: date
    # report_date: date = Field(default_factory=date.today)

    site_location: Optional[str] = None

    contractor_id: Optional[int] = None

    weather: Optional[WeatherType] = None

    work_done: str
    work_planned: Optional[str] = None

    machinery_used: Optional[str] = None
    material_received: Optional[str] = None
    material_used: Optional[str] = None

    issues: Optional[str] = None
    safety_observations: Optional[str] = None

    remarks: Optional[str] = None

    @field_validator("work_done")
    def validate_work_done(cls, v):
        if not v.strip():
            raise ValueError("Work done cannot be empty")
        return v

    @field_validator("report_date")
    def validate_report_date(cls, v):
        if v > date.today():
            raise ValueError("Future report date not allowed")
        return v

    @field_validator("contractor_id")
    def validate_contractor_id(cls, v):
        if v is not None and v <= 0:
            raise ValueError("Invalid contractor_id")
        return v


# ===================== CREATE =====================


class DSRSafetyCheckItem(BaseSchema):
    item: str
    status: bool = False
    remarks: Optional[str] = None
    source: Optional[str] = None


class DSRWorkPlanItemIn(BaseSchema):
    activity_name: str
    location: Optional[str] = None
    target_quantity: Decimal = Decimal("0.00")
    unit: Optional[str] = None
    responsible_person_id: Optional[int] = None
    responsible_person_name: Optional[str] = None

    @field_validator("activity_name")
    @classmethod
    def validate_activity_name(cls, v):
        if not v or not v.strip():
            raise ValueError("Activity name cannot be empty")
        return v.strip()

    @field_validator("target_quantity")
    @classmethod
    def validate_target_quantity(cls, v):
        if v < 0:
            raise ValueError("Target quantity cannot be negative")
        return v


class DSRWorkPlanItemOut(BaseSchema):
    model_config = ConfigDict(from_attributes=True)
    id: int
    dsr_id: int
    activity_name: str
    location: Optional[str] = None
    target_quantity: Decimal
    unit: Optional[str] = None
    responsible_person_id: Optional[int] = None
    responsible_person_name: Optional[str] = None


class DSRLabourPlanIn(BaseSchema):
    labour_type_id: Optional[int] = None
    labour_category: str
    required_count: int = Field(ge=0)
    present_count: Optional[int] = Field(default=None, ge=0)
    remarks: Optional[str] = None

    @field_validator("labour_category")
    @classmethod
    def validate_labour_category(cls, v):
        if not v or not v.strip():
            raise ValueError("Labour category cannot be empty")
        return v.strip()


class DSRLabourPlanOut(BaseSchema):
    model_config = ConfigDict(from_attributes=True)
    id: int
    dsr_id: int
    labour_type_id: Optional[int] = None
    labour_category: str
    required_count: int
    present_count: Optional[int] = None
    remarks: Optional[str] = None


class DSRActionRequest(BaseSchema):
    remarks: Optional[str] = None


class DSRCreate(DSRBase):
    latitude: Optional[float] = None
    longitude: Optional[float] = None

    # Section 1 enhancements (Depends()-friendly scalars)
    site_engineer_id: Optional[int] = None
    project_manager_id: Optional[int] = None
    working_hours: Optional[Decimal] = None
    shift: Optional[str] = None

    # Section 8 & 9 & 4 JSON strings (for multipart/Depends() compatibility)
    safety_checklist_json: Optional[str] = None
    tomorrow_plans_json: Optional[str] = None
    labour_plans_json: Optional[str] = None

    # Section H structured remarks
    today_work_summary: Optional[str] = None
    pending_work_details: Optional[str] = None
    reasons_for_delay: Optional[str] = None
    additional_material_required: Optional[str] = None
    additional_labour_required: Optional[str] = None
    tomorrow_priority_work: Optional[str] = None
    client_pm_remarks: Optional[str] = None

    @field_validator("working_hours")
    def validate_working_hours(cls, v):
        if v is not None and v < 0:
            raise ValueError("Working hours cannot be negative")
        return v

    @field_validator("latitude")
    def validate_lat(cls, v):
        if v is not None and not (-90 <= v <= 90):
            raise ValueError("Invalid latitude")
        return v

    @field_validator("longitude")
    def validate_lng(cls, v):
        if v is not None and not (-180 <= v <= 180):
            raise ValueError("Invalid longitude")
        return v


# ===================== UPDATE =====================


class DSRUpdate(BaseSchema):
    report_date: Optional[date] = None
    site_location: Optional[str] = None

    contractor_id: Optional[int] = None

    weather: Optional[WeatherType] = None

    work_done: Optional[str] = None
    work_planned: Optional[str] = None

    machinery_used: Optional[str] = None
    material_received: Optional[str] = None
    material_used: Optional[str] = None

    issues: Optional[str] = None
    safety_observations: Optional[str] = None

    remarks: Optional[str] = None

    latitude: Optional[float] = None
    longitude: Optional[float] = None

    # Section 1
    site_engineer_id: Optional[int] = None
    project_manager_id: Optional[int] = None
    working_hours: Optional[Decimal] = None
    shift: Optional[str] = None

    # Sections 4, 8, 9 structured updates
    safety_checklist: Optional[List[DSRSafetyCheckItem]] = None
    tomorrow_plans: Optional[List[DSRWorkPlanItemIn]] = None
    labour_plans: Optional[List[DSRLabourPlanIn]] = None

    # Section H
    today_work_summary: Optional[str] = None
    pending_work_details: Optional[str] = None
    reasons_for_delay: Optional[str] = None
    additional_material_required: Optional[str] = None
    additional_labour_required: Optional[str] = None
    tomorrow_priority_work: Optional[str] = None
    client_pm_remarks: Optional[str] = None

    @field_validator("working_hours")
    def validate_update_working_hours(cls, v):
        if v is not None and v < 0:
            raise ValueError("Working hours cannot be negative")
        return v

    @field_validator("work_done")
    def validate_update_work_done(cls, v):
        if v is not None and not v.strip():
            raise ValueError("Work done cannot be empty")
        return v

    @field_validator("report_date")
    def validate_update_date(cls, v):
        if v and v > date.today():
            raise ValueError("Future report date not allowed")
        return v

    @field_validator("site_location")
    def validate_site_location(cls, v):
        if v and not v.strip():
            raise ValueError("Site location cannot be empty")
        return v

    @field_validator("contractor_id")
    def validate_contractor_id(cls, v):
        if v is not None and v <= 0:
            raise ValueError("Invalid contractor_id")
        return v


# ===================== DSR PHOTO OUTPUT =====================


class DSRPhotoOut(BaseModel):
    id: int
    file_url: str

    class Config:
        from_attributes = True


# ===================== OUTPUT =====================


class DSROut(DSRBase):
    id: int
    business_id: str
    created_at: datetime
    updated_at: datetime
    created_by_id: Optional[int] = None
    created_by_name: Optional[str] = None
    status: str

    latitude: Optional[float] = None
    longitude: Optional[float] = None

    contractor_name: Optional[str] = None
    total_labour: int = 0
    skilled_labour: int = 0
    unskilled_labour: int = 0

    # Section 1
    site_engineer_id: Optional[int] = None
    site_engineer_name: Optional[str] = None
    project_manager_id: Optional[int] = None
    project_manager_name: Optional[str] = None
    working_hours: Optional[Decimal] = None
    shift: Optional[str] = None

    # Section 8 & H
    safety_checklist: Optional[List[Any]] = None
    today_work_summary: Optional[str] = None
    pending_work_details: Optional[str] = None
    reasons_for_delay: Optional[str] = None
    additional_material_required: Optional[str] = None
    additional_labour_required: Optional[str] = None
    tomorrow_priority_work: Optional[str] = None
    client_pm_remarks: Optional[str] = None

    # Section 10: 3-Tier Verification
    checked_by_id: Optional[int] = None
    checked_by_name: Optional[str] = None
    checked_at: Optional[datetime] = None
    checked_remarks: Optional[str] = None
    approved_by_id: Optional[int] = None
    approved_by_name: Optional[str] = None
    approved_at: Optional[datetime] = None
    approved_remarks: Optional[str] = None
    rejected_by_id: Optional[int] = None
    rejected_by_name: Optional[str] = None
    rejected_at: Optional[datetime] = None
    rejection_remarks: Optional[str] = None

    tomorrow_plans: List[DSRWorkPlanItemOut] = []
    labour_plans: List[DSRLabourPlanOut] = []

    photos: list[Union[DSRPhotoOut, str]] = []

    class Config:
        from_attributes = True


# ===================== PAGINATION META =====================


class PaginationMeta(BaseSchema):
    total: int
    limit: int
    offset: int


# ===================== ISSUES =====================


class IssueBase(BaseSchema):
    project_id: int
    title: str
    category: IssueCategory
    description: Optional[str] = None
    reported_date: date
    priority: IssuePriority = IssuePriority.MEDIUM

    @field_validator("title")
    def validate_title(cls, v):
        return validate_non_empty_string(v)

    @field_validator("reported_date")
    def validate_reported_date(cls, v):
        if v > date.today():
            raise ValueError("Future date not allowed")
        return v


class IssueCreate(IssueBase):
    assigned_to: Optional[int] = None


class IssueUpdate(BaseSchema):
    title: Optional[str] = None
    category: Optional[IssueCategory] = None
    description: Optional[str] = None
    priority: Optional[IssuePriority] = None
    status: Optional[IssueStatus] = None
    assigned_to: Optional[int] = None
    resolution: Optional[str] = None
    reported_date: Optional[date] = None

    @field_validator("title")
    def validate_update_title(cls, v):
        if v is not None and not v.strip():
            raise ValueError("Title cannot be empty")
        return v

    @field_validator("reported_date")
    def validate_update_date(cls, v):
        if v and v > date.today():
            raise ValueError("Future date not allowed")
        return v


class IssueOut(IssueBase):
    id: int
    business_id: str
    status: IssueStatus
    assigned_to: Optional[int]
    resolution: Optional[str]

    class Config:
        from_attributes = True


# ===================== QC =====================


class QCCreate(BaseSchema):
    project_id: int
    task_id: Optional[int] = None
    dsr_id: Optional[int] = None
    inspection_type: str
    test_type: str
    result: float
    standard_value: float
    status: QCStatus
    engineer_name: str
    remarks: Optional[str] = None

    @field_validator("inspection_type", "test_type", "engineer_name")
    def validate_text_fields(cls, v):
        if not v.strip():
            raise ValueError("Field cannot be empty")
        return v


class QCUpdate(BaseSchema):
    project_id: Optional[int] = None
    task_id: Optional[int] = None
    dsr_id: Optional[int] = None
    inspection_type: Optional[str] = None
    test_type: Optional[str] = None
    result: Optional[float] = None
    standard_value: Optional[float] = None
    status: Optional[QCStatus] = None
    engineer_name: Optional[str] = None
    remarks: Optional[str] = None
    remove_report_file: Optional[bool] = None

    @field_validator("inspection_type", "test_type", "engineer_name")
    @classmethod
    def validate_optional_text_fields(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        if not v.strip():
            raise ValueError("Field cannot be empty")
        return v


class QCUpdateForm:
    """Multipart/form-data dependency for QC update requests with optional photo/report upload."""

    def __init__(
        self,
        project_id: Optional[int] = Form(None),
        task_id: Optional[int] = Form(None),
        dsr_id: Optional[int] = Form(None),
        inspection_type: Optional[str] = Form(None),
        test_type: Optional[str] = Form(None),
        result: Optional[float] = Form(None),
        standard_value: Optional[float] = Form(None),
        status: Optional[QCStatus] = Form(None),
        engineer_name: Optional[str] = Form(None),
        remarks: Optional[str] = Form(None),
        remove_report_file: bool = Form(False),
    ):
        self.project_id = project_id
        self.task_id = task_id
        self.dsr_id = dsr_id
        self.inspection_type = inspection_type
        self.test_type = test_type
        self.result = result
        self.standard_value = standard_value
        self.status = status
        self.engineer_name = engineer_name
        self.remarks = remarks
        self.remove_report_file = remove_report_file

    def to_schema(self) -> QCUpdate:
        data = {
            key: val
            for key, val in {
                "project_id": self.project_id,
                "task_id": self.task_id,
                "dsr_id": self.dsr_id,
                "inspection_type": self.inspection_type,
                "test_type": self.test_type,
                "result": self.result,
                "standard_value": self.standard_value,
                "status": self.status,
                "engineer_name": self.engineer_name,
                "remarks": self.remarks,
            }.items()
            if val is not None
        }
        if self.remove_report_file:
            data["remove_report_file"] = True
        return QCUpdate(**data)


class QCOut(QCCreate):
    id: int
    report_file_url: Optional[str] = None
    report_file: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="before")
    @classmethod
    def sync_report_file_before(cls, data: Any) -> Any:
        if isinstance(data, dict):
            val = data.get("report_file_url") or data.get("report_file")
            data.setdefault("report_file_url", val)
            data.setdefault("report_file", val)
        return data

    @model_validator(mode="after")
    def sync_report_file_after(self) -> "QCOut":
        val = self.report_file_url or self.report_file
        if val:
            if not self.report_file_url:
                self.report_file_url = val
            if not self.report_file:
                self.report_file = val
        return self


# ===================== SAFETY =====================


class SafetyCreate(BaseSchema):
    project_id: int
    task_id: Optional[int] = None
    date: date
    safety_checklist_status: SafetyChecklistStatus
    ppe_compliance: bool = True
    violation_type: str
    description: str
    injury_details: Optional[str] = None
    action_taken: Optional[str] = None
    responsible_person: str

    @field_validator("description", "violation_type", "responsible_person")
    def validate_required_text(cls, v):
        if not v.strip():
            raise ValueError("Field cannot be empty")
        return v

    @field_validator("date")
    def validate_date(cls, v):

        if v > date.today():
            raise ValueError("Future date not allowed")

        return v


class SafetyOut(SafetyCreate):
    id: int

    class Config:
        from_attributes = True


# ===================== CHECKLIST =====================


def _validate_checklist_text(
    v: str,
    *,
    field_label: str,
    min_len: int,
    max_len: int,
) -> str:
    """Trim and enforce min/max character lengths matching checklist DB column limits."""
    cleaned = v.strip()
    if not cleaned:
        raise ValueError(f"{field_label} cannot be empty")
    if len(cleaned) < min_len:
        raise ValueError(f"{field_label} must be at least {min_len} characters")
    if len(cleaned) > max_len:
        raise ValueError(f"{field_label} cannot exceed {max_len} characters")
    return cleaned


class ChecklistCreate(BaseSchema):
    project_id: int
    name: str
    type: str

    @field_validator("name")
    @classmethod
    def validate_checklist_name(cls, v: str) -> str:
        return _validate_checklist_text(
            v, field_label="Checklist title", min_len=3, max_len=100
        )

    @field_validator("type")
    @classmethod
    def validate_checklist_type(cls, v: str) -> str:
        return _validate_checklist_text(
            v, field_label="Checklist type", min_len=2, max_len=50
        )


class ChecklistItemCreate(BaseSchema):
    checklist_id: int
    item: str

    @field_validator("item")
    @classmethod
    def validate_item(cls, v: str) -> str:
        return _validate_checklist_text(
            v, field_label="Checklist item", min_len=2, max_len=255
        )


class ChecklistLogCreate(BaseSchema):
    project_id: int
    checklist_id: int
    status: ChecklistStatus
    remarks: Optional[str] = None
    checklist_item_id: Optional[int] = None
    log_date: Optional[dt_date] = None
    item_statuses: Optional[List[DSRSafetyCheckItem]] = None


class ChecklistLogOut(BaseModel):
    id: int
    project_id: Optional[int]
    checklist_id: Optional[int]
    checklist_item_id: Optional[int] = None
    log_date: Optional[dt_date] = None
    item_statuses: Optional[List[Any]] = None
    status: Optional[str]
    remarks: Optional[str]

    model_config = {"from_attributes": True}  #  VERY IMPORTANT


class ChecklistUpdate(BaseSchema):
    name: Optional[str] = None
    description: Optional[str] = None
    project_id: Optional[int] = None
    is_active: Optional[bool] = None

    @field_validator("name")
    @classmethod
    def validate_checklist_name(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        return _validate_checklist_text(
            v, field_label="Checklist title", min_len=3, max_len=100
        )


class ChecklistItemUpdate(BaseSchema):
    item: Optional[str] = None
    item_name: Optional[str] = None
    description: Optional[str] = None
    is_required: Optional[bool] = None
    is_completed: Optional[bool] = None

    @field_validator("item", "item_name")
    @classmethod
    def validate_item(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        return _validate_checklist_text(
            v, field_label="Checklist item", min_len=2, max_len=255
        )


# ===================== SitePhoto =====================


class SitePhotoCreate(BaseSchema):
    project_id: int
    task_id: Optional[int] = None
    dsr_id: Optional[int] = None
    date: Optional[dt_date] = None
    activity_tag: Optional[str] = None
    location_tag: Optional[str] = None
    description: Optional[str] = None


class SitePhotoOut(SitePhotoCreate):
    id: int
    photo_url: str

    class Config:
        from_attributes = True


class DrawingCreate(BaseSchema):
    project_id: int
    drawing_name: str
    version: str
    date: Optional[dt_date] = None
    remarks: Optional[str] = None

    @field_validator("drawing_name")
    def validate_name(cls, v):
        return validate_drawing_name(v)

    @field_validator("version")
    def validate_version(cls, v):
        if v is None:
            return v
        return validate_non_empty_string(v)


class DrawingUpdate(BaseSchema):
    drawing_name: Optional[str] = None
    version: Optional[str] = None
    date: Optional[dt_date] = None
    remarks: Optional[str] = None

    @field_validator("drawing_name")
    def validate_name(cls, v):
        return validate_drawing_name(v)

    @field_validator("version")
    def validate_version(cls, v):
        if v is None:
            return v
        return validate_non_empty_string(v)


class DrawingOut(DrawingCreate):
    id: int
    file_url: Optional[str] = None
    version: Optional[str] = None
    is_folder: bool = False
    parent_id: Optional[int] = None

    approval_status: Optional[DocumentStatus] = None
    approval_id: Optional[int] = None
    uploaded_by_user_id: Optional[int] = None
    uploaded_by_name: Optional[str] = None

    class Config:
        from_attributes = True


class DrawingFolderCreate(BaseSchema):
    folder_name: str
    parent_id: Optional[int] = None

    @field_validator("folder_name")
    def validate_folder_name(cls, v):
        return validate_drawing_name(v)


class DrawingFolderOut(BaseSchema):
    id: int
    project_id: int
    folder_name: str
    parent_id: Optional[int] = None
    is_folder: bool
    uploaded_by_user_id: Optional[int] = None
    uploaded_by_name: Optional[str] = None

    class Config:
        from_attributes = True


# ===================== CREATE =====================


class SiteRequestItemCreate(BaseSchema):
    material_master_id: Optional[int] = None
    boq_item_id: Optional[int] = None
    description: Optional[str] = None
    quantity: float = Field(..., gt=0)
    unit: Optional[str] = None


class SiteRequestItemOut(BaseSchema):
    id: int
    site_request_id: int
    material_master_id: Optional[int] = None
    boq_item_id: Optional[int] = None
    description: Optional[str] = None
    quantity: float
    unit: Optional[str] = None
    fulfilled_quantity: float = 0.0
    status: str = "Pending"

    model_config = ConfigDict(from_attributes=True)


class SiteRequestCreate(BaseSchema):
    project_id: int
    request_type: SiteRequestType
    description: str
    quantity: Optional[float] = Field(default=None, ge=0)
    material_master_id: Optional[int] = None
    boq_item_id: Optional[int] = None
    unit: Optional[str] = None
    required_date: Optional[dt_date] = None
    remarks: Optional[str] = None
    fulfillment_mode: Optional[str] = "PURCHASE"  # PURCHASE / STORE_ISSUE / MIXED
    work_order_id: Optional[int] = None
    items: Optional[List[SiteRequestItemCreate]] = None

    @field_validator("description")
    def validate_description(cls, v):
        return validate_non_empty_string(v)

    @model_validator(mode="after")
    def validate_material_quantity(self):
        if self.items:
            if self.quantity is None:
                self.quantity = float(sum(item.quantity for item in self.items))
        else:
            if self.quantity is None:
                raise ValueError("quantity is required when items list is not provided")
            if self.request_type == SiteRequestType.MATERIAL and self.quantity <= 0:
                raise ValueError("Quantity must be greater than 0 for Material requests")
        return self


# ===================== ACTION =====================


class SiteRequestAction(BaseSchema):
    remarks: Optional[str] = None


class SiteRequestConvertItemRate(BaseSchema):
    site_request_item_id: Optional[int] = None
    material_master_id: Optional[int] = None
    rate: Decimal = Field(..., gt=Decimal("0.00"))
    quantity: Optional[Decimal] = Field(default=None, gt=Decimal("0.000"))


class SiteRequestConvertToPO(BaseSchema):
    supplier_id: int
    rate: Optional[Decimal] = Field(default=None, gt=Decimal("0.00"))
    quantity: Optional[Decimal] = Field(default=None, gt=Decimal("0.000"))
    po_number: Optional[str] = None
    overrun_reason: Optional[str] = Field(default=None, max_length=500)
    items: Optional[List[SiteRequestConvertItemRate]] = None


class SiteRequestFulfillItem(BaseSchema):
    site_request_item_id: Optional[int] = None
    material_id: Optional[int] = None
    quantity: Optional[Decimal] = Field(default=None, gt=Decimal("0.000"))


class SiteRequestFulfillFromStore(BaseSchema):
    work_order_id: Optional[int] = None
    contractor_id: Optional[int] = None
    issued_to: Optional[str] = None
    remarks: Optional[str] = None
    items: Optional[List[SiteRequestFulfillItem]] = None


# ===================== OUTPUT =====================


class SiteRequestOut(BaseSchema):
    id: int
    project_id: int
    request_type: SiteRequestType
    description: str
    quantity: float
    material_master_id: Optional[int] = None
    boq_item_id: Optional[int] = None
    unit: Optional[str] = None
    required_date: Optional[dt_date] = None
    remarks: Optional[str] = None
    fulfillment_mode: Optional[str] = "PURCHASE"
    work_order_id: Optional[int] = None
    requested_by: int
    approved_by: Optional[int]
    status: SiteRequestStatus
    items: List[SiteRequestItemOut] = []

    class Config:
        from_attributes = True


class MessageCreate(BaseSchema):
    message: str
    parent_id: Optional[int] = None
    attachment_url: Optional[str] = None

    @field_validator("message")
    def validate_message(cls, v):
        return validate_non_empty_string(v)


# =========================================================
# WORK ACTIVITY CREATE
# =========================================================


class WorkActivityCreate(BaseSchema):

    project_id: int = Field(gt=0)

    boq_item_id: int = Field(gt=0)

    work_order_id: Optional[int] = Field(
        default=None,
        gt=0,
    )

    engineer_id: Optional[int] = Field(
        default=None,
        gt=0,
    )

    location: Optional[str] = None

    start_date: date

    end_date: date

    @field_validator("end_date")
    @classmethod
    def validate_date_range(cls, v, info: ValidationInfo):

        start_date = info.data.get("start_date")

        if start_date:
            return validate_start_end_dates(start_date, v)

        return v

    @field_validator("start_date", "end_date")
    @classmethod
    def validate_activity_dates(cls, v):

        return validate_work_activity_date(v)


# =========================================================
# WORK ACTIVITY UPDATE
# =========================================================


class WorkActivityUpdate(BaseSchema):

    boq_item_id: int = Field(gt=0)

    work_order_id: Optional[int] = Field(
        default=None,
        gt=0,
    )

    engineer_id: Optional[int] = Field(
        default=None,
        gt=0,
    )

    location: Optional[str] = None

    start_date: Optional[date] = None

    end_date: Optional[date] = None

    @field_validator("start_date", "end_date")
    @classmethod
    def validate_activity_dates(cls, v):

        if v is None:
            return v

        return validate_work_activity_date(v)

    @field_validator("end_date")
    @classmethod
    def validate_date_range(cls, v, info: ValidationInfo):

        if v is None:
            return v

        start_date = info.data.get("start_date")

        if start_date:
            return validate_start_end_dates(start_date, v)

        return v


# =========================================================
# WORK ACTIVITY RESPONSE
# =========================================================


class WorkActivityResponse(BaseSchema):
    model_config = ConfigDict(from_attributes=True)
    id: int
    project_id: int
    boq_item_id: Optional[int] = None
    work_order_id: Optional[int] = None
    activity_name: str
    location: Optional[str] = None
    discipline: Optional[str] = None
    planned_quantity: Decimal
    total_completed: Decimal
    remaining_quantity: Decimal
    completion_percentage: Optional[Decimal] = None
    unit: str
    engineer_id: Optional[int] = None
    status: WorkActivityStatus
    start_date: date
    end_date: date
    created_at: datetime
    updated_at: datetime


class WorkActivityCreateResponse(BaseSchema):

    message: str
    data: WorkActivityResponse


class WorkActivityUpdateResponse(BaseSchema):

    message: str
    data: WorkActivityResponse


class WorkActivityDeleteResponse(BaseSchema):
    message: str


class WorkActivityListResponse(BaseSchema):
    success: bool
    limit: int
    offset: int
    page_count: int
    total_count: int
    data: list[WorkActivityResponse]


class DailyProgressCreate(BaseSchema):

    activity_id: int = Field(gt=0)
    entry_date: date
    today_progress: Decimal = Field(
        gt=0,
        max_digits=12,
        decimal_places=2,
    )

    remarks: Optional[str] = Field(
        default=None,
        max_length=500,
    )

    # ================= ENTRY DATE =================

    @field_validator("entry_date")
    def validate_entry_dates(cls, v):

        return validate_progress_date(v)

    # ================= REMARKS =================

    @field_validator("remarks")
    def validate_remarks(cls, v):

        return validate_progress_remarks(v)


class DailyProgressUpdate(BaseSchema):
    entry_date: Optional[date] = None

    today_progress: Optional[Decimal] = Field(
        default=None,
        gt=0,
        max_digits=12,
        decimal_places=2,
    )

    remarks: Optional[str] = Field(
        default=None,
        max_length=500,
    )

    # ================= ENTRY DATE =================

    @field_validator("entry_date")
    def validate_entry_dates(cls, v):

        if v is None:
            return v

        return validate_progress_date(v)

    # ================= REMARKS =================

    @field_validator("remarks")
    def validate_remarks(cls, v):

        return validate_progress_remarks(v)


class DailyProgressResponse(BaseSchema):
    id: int
    activity_id: int
    entry_date: date
    today_progress: Decimal
    remarks: Optional[str] = None
    created_by: Optional[int] = None
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)


class DailyProgressListResponse(BaseSchema):
    success: bool = True
    message: str
    data: list[DailyProgressResponse]
    pagination: PaginationMeta


class TodayProgressResponse(BaseSchema):
    success: bool = True
    message: str
    engineer_id: int
    entry_date: date
    limit: int
    offset: int
    page_count: int
    total_count: int
    data: list[DailyProgressResponse]


class DailyProgressWithActivityResponse(BaseSchema):

    message: str
    progress: DailyProgressResponse
    activity: WorkActivityResponse

    model_config = ConfigDict(from_attributes=True)


class DailyProgressDeleteResponse(BaseSchema):
    success: bool = True
    message: str


class WorkOrderProgressSummary(BaseSchema):

    id: int
    work_order_number: str
    project_id: int
    planned_quantity: Decimal
    completed_quantity: Decimal
    remaining_quantity: Decimal
    completion_percentage: Decimal
    average_progress: Decimal
    status: WorkActivityStatus


class WorkOrderActivitySummary(BaseSchema):

    total: int
    completed: int
    on_track: int
    delayed: int
    not_started: int


class WorkOrderProgressSummaryResponse(BaseSchema):

    message: str
    work_order: WorkOrderProgressSummary
    activities: WorkOrderActivitySummary


class ActivityProgressSummary(BaseSchema):

    id: int
    activity_name: str
    location: Optional[str] = None
    discipline: Optional[str] = None
    planned_quantity: Decimal
    completed_quantity: Decimal
    remaining_quantity: Decimal
    completion_percentage: Decimal
    status: WorkActivityStatus
    unit: str
    start_date: date
    end_date: date
    engineer_id: Optional[int] = None
    work_order_id: Optional[int] = None
    boq_item_id: int


class WorkProgressHistoryItem(BaseSchema):

    id: int
    activity_id: int
    activity_name: str
    entry_date: date
    today_progress: Decimal
    running_total: Decimal
    remaining_quantity: Decimal
    remarks: Optional[str] = None
    created_at: datetime


class PaginationResponse(BaseSchema):

    total: int
    limit: int
    offset: int
    page_count: int


class WorkProgressHistoryResponse(BaseSchema):

    message: str
    history: list[WorkProgressHistoryItem]
    pagination: PaginationResponse


class ProjectInfoResponse(BaseModel):
    id: int
    project_name: str
    model_config = ConfigDict(from_attributes=True)


class ProjectProgressSummaryData(BaseModel):
    total_activities: int
    completed_activities: int
    on_track_activities: int
    delayed_activities: int
    not_started_activities: int
    planned_quantity: Decimal
    completed_quantity: Decimal
    remaining_quantity: Decimal
    overall_progress_percentage: Decimal
    average_activity_progress: Decimal

    model_config = ConfigDict(from_attributes=True)


class WorkProgressProjectSummaryResponse(BaseModel):
    success: bool = True
    message: str
    project: ProjectInfoResponse
    summary: ProjectProgressSummaryData
    model_config = ConfigDict(from_attributes=True)


class DelayedActivityResponse(BaseSchema):
    id: int
    activity_name: str
    discipline: str | None = None
    work_order_id: int | None = None
    engineer_id: int | None = None
    planned_quantity: Decimal
    completed_quantity: Decimal
    remaining_quantity: Decimal
    completion_percentage: Decimal

    start_date: date
    end_date: date

    delayed_days: int
    status: WorkActivityStatus
    model_config = ConfigDict(from_attributes=True)


class DelayedActivityListResponse(BaseSchema):

    success: bool = True
    message: str
    limit: int
    offset: int
    page_count: int
    total_count: int
    data: list[DelayedActivityResponse]


# =========================================================
# PROJECTS MODULE SUMMARY
# ==========================================================


class ProjectsModuleSummary(BaseSchema):
    total_projects: int
    ongoing_sites: int
    completed_projects: int
    delayed_projects: int


# =========================================================
# PROJECT ACTIVITY ITEM


class ProjectActivityItem(BaseSchema):

    type: str
    user_name: str
    description: str
    project_name: str
    timestamp: datetime

    # ================= STRING VALIDATIONS =================

    @field_validator(
        "type",
        "user_name",
        "description",
        "project_name",
    )
    def validate_strings(cls, v):

        return validate_non_empty_string(v)


# =========================================================
# PROJECTS MODULE RESPONSE


class ProjectsModuleResponse(BaseSchema):
    summary: ProjectsModuleSummary
    activities: List[ProjectActivityItem]


# =======================PROJECTS ot-policy==================================


class ProjectOTPolicyCreate(BaseModel):

    policy_type: OTPolicyType
    normal_day_multiplier: Optional[Decimal] = Decimal("1.5")
    sunday_multiplier: Optional[Decimal] = Decimal("2.0")
    holiday_multiplier: Optional[Decimal] = Decimal("3.0")
    fixed_ot_rate: Optional[Decimal] = None

    @model_validator(mode="after")
    def validate_policy(self):

        if self.policy_type == OTPolicyType.FIXED_RATE:
            if self.fixed_ot_rate is None or self.fixed_ot_rate <= 0:
                raise ValueError("fixed_ot_rate must be > 0 for FixedRate policy")
        else:
            if (
                self.normal_day_multiplier is not None
                and self.normal_day_multiplier <= 0
            ):
                raise ValueError("normal_day_multiplier must be > 0")
            if self.sunday_multiplier is not None and self.sunday_multiplier <= 0:
                raise ValueError("sunday_multiplier must be > 0")
            if self.holiday_multiplier is not None and self.holiday_multiplier <= 0:
                raise ValueError("holiday_multiplier must be > 0")

        return self


class ProjectOTPolicyOut(ProjectOTPolicyCreate):

    id: int

    project_id: int

    model_config = ConfigDict(from_attributes=True)

    @field_serializer(
        "normal_day_multiplier",
        "sunday_multiplier",
        "holiday_multiplier",
        "fixed_ot_rate",
        when_used="json",
    )
    def serialize_decimal(self, v: Optional[Decimal]) -> Optional[float]:
        return float(v) if v is not None else None


# =========================================
# PROJECT MANAGER DASHBOARD ADDITIONS
# =========================================


class ProjectResourceSummaryOut(BaseModel):
    labour: int
    equipment: int
    materials_cost: float


class ProjectHealthScoreOut(BaseModel):
    health: int
    status: str


class CalendarEvent(BaseModel):
    title: str
    date: date
    type: str  # Task, Milestone, Site Visit, Approval, Delivery


class PMCalendarOut(BaseModel):
    events: List[CalendarEvent]


class ProjectLogItem(BaseModel):
    timestamp: datetime
    module: str
    action: str
    message: str
    user_id: int | None = None
    details: dict | None = None
