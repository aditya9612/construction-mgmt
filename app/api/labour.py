from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
import io
from fastapi import Form, HTTPException
from pydantic import EmailStr
from app.models.master_data import LabourType
from sqlalchemy import case
from sqlalchemy.orm import selectinload
from typing import Optional
from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import func, or_, select, delete, extract, tuple_, and_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from app.cache import redis as r
from app.core import dependencies as d
from app.core.enums import AttendanceStatus, LabourStatus, OTPolicyType, PayrollStatus
from app.core.validators import validate_and_save_image
from app.db.session import get_db_session
from app.middlewares.rate_limiter import default_rate_limiter_dependency
from app.models.contractor import Contractor
from app.models.labour import (
    Labour,
    LabourAttendance,
    LabourPayroll,
    LabourProject,
    LabourWageRecord,
)
from app.models.master_data import LabourType
from app.models.user import UserAttendance
from app.schemas.user import UserAttendanceOut
from app.models.user import User, UserRole
from app.schemas.base import PaginatedResponse, PaginationMeta
from app.schemas import labour as s
from app.schemas import payroll as payroll_s
from app.core.enums import WagePeriodType
from app.utils.helpers import AppError, NotFoundError, PermissionDeniedError, ValidationError
from app.models.expense import Expense
from app.models.owner import OwnerTransaction
from app.models.approval import Approval
from app.core.logger import logger
import pandas as pd
from app.utils.common import assert_project_access, assert_users_active, generate_business_id
from app.utils.qr import generate_qr
from app.models.project import DSRLabour, Project, ProjectMember
from app.models.quotation import QuotationLabour
from sqlalchemy.exc import IntegrityError
from fastapi import File, UploadFile, Form
from app.utils.pagination import PaginationParams
from datetime import datetime
from zoneinfo import ZoneInfo
from app.models.invoice import Transaction
from app.models.accountant import JournalEntry, JournalLine, Account
from app.models.project import ProjectOTPolicy


async def get_user_project_ids(db, user):
    if getattr(user, "is_super_admin", False):
        result = await db.execute(select(Project.id))
        return [r[0] for r in result.all()]
    if user.company_id is None:
        return []
    if user.role == UserRole.ADMIN.value:
        result = await db.execute(
            select(Project.id).where(Project.company_id == user.company_id)
        )
        return [r[0] for r in result.all()]

    result = await db.execute(
        select(ProjectMember.project_id)
        .join(Project, Project.id == ProjectMember.project_id)
        .where(
            ProjectMember.user_id == user.id,
            Project.company_id == user.company_id,
        )
    )
    return [r[0] for r in result.all()]


LABOUR_READ_ROLES = [
    r.value
    for r in [
        UserRole.ADMIN,
        UserRole.PROJECT_MANAGER,
        UserRole.SITE_ENGINEER,
        UserRole.ACCOUNTANT,
        UserRole.CLIENT,
    ]
]

LABOUR_WRITE_ROLES = [
    r.value
    for r in [
        UserRole.ADMIN,
        UserRole.PROJECT_MANAGER,
        UserRole.SITE_ENGINEER,
        UserRole.CONTRACTOR,
    ]
]

LABOUR_DELETE_ROLES = [
    r.value
    for r in [
        UserRole.ADMIN,
        UserRole.PROJECT_MANAGER,
        UserRole.SITE_ENGINEER,
    ]
]

PAYROLL_ROLES = [
    r.value
    for r in [
        UserRole.ADMIN,
        UserRole.ACCOUNTANT,
        UserRole.PROJECT_MANAGER,
        UserRole.SITE_ENGINEER,
    ]
]

router = APIRouter(
    prefix="/labour", tags=["labour"], dependencies=[default_rate_limiter_dependency()]
)

VERSION_KEY = "cache_version:labour"
ATTENDANCE_VERSION_KEY = "cache_version:labour_attendance"


async def _bump_labour_caches(redis) -> None:
    """Invalidate labour, dashboard, users, and projects list caches."""
    await r.bump_cache_version(redis, VERSION_KEY)
    await r.bump_cache_version(redis, "dashboard_version")
    await r.bump_cache_version(redis, "cache_version:users")
    await r.bump_cache_version(redis, "cache_version:projects")


async def _validate_unique_labour_contact(
    db: AsyncSession,
    *,
    email: Optional[str] = None,
    mobile_number: Optional[str] = None,
    exclude_labour_id: Optional[int] = None,
    exclude_user_id: Optional[int] = None,
) -> None:
    """Ensure email (when provided) and mobile_number do not collide with existing User/Labour records."""
    if email:
        normalized_email = str(email).strip().lower()
        user_email_stmt = select(User.id).where(User.email == normalized_email)
        if exclude_user_id is not None:
            user_email_stmt = user_email_stmt.where(User.id != exclude_user_id)
        labour_email_stmt = select(Labour.id).where(Labour.email == normalized_email)
        if exclude_labour_id is not None:
            labour_email_stmt = labour_email_stmt.where(Labour.id != exclude_labour_id)

        if (await db.scalar(user_email_stmt)) or (await db.scalar(labour_email_stmt)):
            raise HTTPException(
                status_code=400, detail="User with this email already exists"
            )

    if mobile_number:
        normalized_mobile = str(mobile_number).strip()
        user_mobile_stmt = select(User.id).where(User.mobile == normalized_mobile)
        if exclude_user_id is not None:
            user_mobile_stmt = user_mobile_stmt.where(User.id != exclude_user_id)
        labour_mobile_stmt = select(Labour.id).where(
            Labour.mobile_number == normalized_mobile
        )
        if exclude_labour_id is not None:
            labour_mobile_stmt = labour_mobile_stmt.where(
                Labour.id != exclude_labour_id
            )

        if (await db.scalar(user_mobile_stmt)) or (await db.scalar(labour_mobile_stmt)):
            raise HTTPException(
                status_code=400, detail="User with this mobile number already exists"
            )


def _raise_labour_integrity_error(exc: IntegrityError) -> bool:
    """Map DB IntegrityError constraints to specific 400 errors; return True only for retryable worker_code conflicts."""
    orig_str = str(getattr(exc, "orig", None) or exc).lower()
    if "worker_code" in orig_str:
        return True
    if "ix_users_mobile" in orig_str or "ix_labour_mobile" in orig_str or "mobile" in orig_str:
        raise HTTPException(
            status_code=400, detail="User with this mobile number already exists"
        )
    if "ix_users_email" in orig_str or "ix_labour_email" in orig_str or "email" in orig_str:
        raise HTTPException(
            status_code=400, detail="User with this email already exists"
        )
    raise HTTPException(
        status_code=400, detail="Duplicate or invalid labour details."
    )


@router.post("", response_model=s.LabourOut)
async def create_labour(
    payload: s.LabourCreate = Depends(),
    profile_image: UploadFile = File(None),
    current_user: User = Depends(d.require_permission("labour.create")),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(d.get_request_redis),
):
    if current_user.company_id is None:
        raise HTTPException(
            status_code=403,
            detail="Super Admin cannot create labour directly",
        )
    logger.info(f"Creating labour name={payload.labour_name}")

    # Extract user attributes to avoid MissingGreenlet after rollback
    current_user_company_id = current_user.company_id
    current_user_id = current_user.id

    await _validate_unique_labour_contact(
        db,
        email=payload.email,
        mobile_number=payload.mobile_number,
    )

    data = payload.model_dump(exclude_unset=True)
    if data.get("email"):
        data["email"] = str(data["email"]).strip().lower()

    # PROFILE IMAGE
    image_path = None

    if profile_image:
        image_path = await validate_and_save_image(
            file=profile_image, upload_dir="uploads/labour", prefix="labour"
        )

    data["profile_image"] = image_path

    contractor = None

    if payload.contractor_id:
        contractor = await db.get(
            Contractor,
            payload.contractor_id,
        )

        if not contractor or (
            current_user_company_id is not None
            and contractor.company_id != current_user_company_id
        ):
            raise NotFoundError("Contractor not found")

    # =========================================
    # ADD HERE
    # =========================================

    labour_type = await db.get(LabourType, payload.labour_type_id)

    if not labour_type:
        raise ValidationError("Invalid labour_type_id")

    for _ in range(3):
        try:
            worker_code = await generate_business_id(db, Labour, "worker_code", "LAB")
            data["worker_code"] = worker_code

            # Create User for this labour to allow attendance check-in
            user = User(
                email=payload.email or f"{worker_code.lower()}@labour.local",
                mobile=payload.mobile_number,
                full_name=payload.labour_name,
                aadhaar_number=payload.aadhaar_number,
                pan_number=payload.pan_number,
                address=payload.address,
                profile_image=image_path,
                role=UserRole.LABOUR.value,
                is_active=(payload.status == LabourStatus.ACTIVE),
                company_id=current_user_company_id,
                created_by=current_user_id,
            )
            db.add(user)
            await db.flush()

            data["user_id"] = user.id
            project_id = data.pop("project_id", None)

            obj = Labour(**data)
            obj.company_id = current_user_company_id
            db.add(obj)
            await db.flush()

            if project_id:
                try:
                    await assert_project_access(
                        db, project_id=project_id, current_user=current_user
                    )
                except Exception:
                    raise NotFoundError("Project not found")
                db.add(
                    LabourProject(
                        labour_id=obj.id,
                        project_id=project_id,
                    )
                )
                db.add(
                    ProjectMember(
                        project_id=project_id,
                        user_id=user.id,
                    )
                )
                await db.flush()

            await db.refresh(
                obj,
                attribute_names=[
                    "user",
                    "contractor",
                    "labour_type",
                    "projects",
                ],
            )

            await _bump_labour_caches(redis)

            out = s.LabourOut.model_validate(obj)
            if project_id and out.project_id is None:
                out.project_id = project_id
            return out

        except IntegrityError as e:
            await db.rollback()
            if _raise_labour_integrity_error(e):
                logger.warning(f"Labour creation retry due to worker_code conflict: {e}")
                continue

    raise Exception("Failed to create labour")


@router.get("", response_model=PaginatedResponse[s.LabourOut])
async def list_labour(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    search: Optional[str] = None,
    status: Optional[LabourStatus] = None,
    project_id: Optional[int] = None,
    current_user: User = Depends(d.require_permission("labour.view")),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(d.get_request_redis),
):
    if current_user.company_id is None:
        return PaginatedResponse[s.LabourOut](
            items=[],
            meta=PaginationMeta(total=0, limit=limit, offset=offset),
        )
    if project_id:
        try:
            await assert_project_access(
                db, project_id=project_id, current_user=current_user
            )
        except Exception:
            raise NotFoundError("Project not found")

    version = await r.get_cache_version(redis, VERSION_KEY)

    cache_key = f"cache:labour:list:{version}:{current_user.company_id}:{limit}:{offset}:{search}:{status}:{project_id}"

    cached = await r.cache_get_json(redis, cache_key)
    if cached:
        return PaginatedResponse[s.LabourOut].model_validate(cached)

    query = (
        (
            select(Labour).options(
                selectinload(Labour.user),
                selectinload(Labour.contractor),
                selectinload(Labour.labour_type),
                selectinload(Labour.projects),
            )
        )
        .where(Labour.company_id == current_user.company_id)
        .distinct()
    )

    count_query = (
        select(func.count(func.distinct(Labour.id)))
        .select_from(Labour)
        .where(Labour.company_id == current_user.company_id)
    )

    #  Subquery instead of JOIN (union of LabourProject & ProjectMember for SE/Admin consistency)
    if project_id:
        lp_subq = select(LabourProject.labour_id).where(
            LabourProject.project_id == project_id
        )
        pm_subq = select(ProjectMember.user_id).where(
            ProjectMember.project_id == project_id
        )
        project_filter = or_(Labour.id.in_(lp_subq), Labour.user_id.in_(pm_subq))

        query = query.where(project_filter)
        count_query = count_query.where(project_filter)

    if search:
        query = query.outerjoin(Contractor, Labour.contractor_id == Contractor.id)
        count_query = count_query.outerjoin(
            Contractor, Labour.contractor_id == Contractor.id
        )

        search_filter = or_(
            Labour.labour_name.ilike(f"%{search}%"),
            Labour.worker_code.ilike(f"%{search}%"),
            Labour.aadhaar_number.ilike(f"%{search}%"),
            Contractor.name.ilike(f"%{search}%"),
        )
        query = query.where(search_filter)
        count_query = count_query.where(search_filter)

    if status:
        query = query.where(Labour.status == status)
        count_query = count_query.where(Labour.status == status)

    query = query.order_by(Labour.id.desc()).limit(limit).offset(offset)

    total = await db.scalar(count_query)
    rows = (await db.execute(query)).scalars().all()

    items = []
    for row in rows:
        dump = s.LabourOut.model_validate(row).model_dump()
        if project_id is not None:
            dump["project_id"] = project_id
        items.append(dump)

    result = {
        "items": items,
        "meta": {"total": int(total or 0), "limit": limit, "offset": offset},
    }

    await r.cache_set_json(redis, cache_key, result)

    return PaginatedResponse[s.LabourOut].model_validate(result)


from sqlalchemy.orm import selectinload
from sqlalchemy import or_, select, exists, and_
from app.models.labour import LabourWageRecord


@router.get("/payroll", response_model=list[s.PayrollDetailsOut])
async def get_payroll_list(
    project_id: int,
    month: int,
    year: int,
    contractor_id: Optional[int] = Query(None),
    search: Optional[str] = Query(None),
    current_user: User = Depends(d.require_permission("payroll.view")),
    db: AsyncSession = Depends(get_db_session),
):
    try:
        await assert_project_access(
            db,
            project_id=project_id,
            current_user=current_user,
        )
    except Exception:
        raise NotFoundError("Project not found")

    query = (
        select(LabourPayroll, Labour)
        .join(Labour, Labour.id == LabourPayroll.labour_id)
        .options(selectinload(Labour.labour_type))
        .where(
            LabourPayroll.project_id == project_id,
            LabourPayroll.month == month,
            LabourPayroll.year == year,
        )
    )

    if contractor_id:
        query = query.where(Labour.contractor_id == contractor_id)

    if search:
        query = query.where(
            or_(
                Labour.labour_name.ilike(f"%{search}%"),
                Labour.worker_code.ilike(f"%{search}%"),
            )
        )

    result = await db.execute(query)
    rows = result.all()

    return [
        s.PayrollDetailsOut(
            id=payroll.id,
            labour_id=payroll.labour_id,
            project_id=payroll.project_id,
            month=payroll.month,
            year=payroll.year,
            total_working_hours=payroll.total_working_hours,
            total_overtime_hours=payroll.total_overtime_hours,
            total_wage=payroll.total_wage,
            paid_amount=payroll.paid_amount,
            remaining_amount=payroll.remaining_amount,
            status=payroll.status,
            labour_name=labour.labour_name,
            worker_code=labour.worker_code,
            skill_category=labour.skill_category,
            daily_wage_rate=labour.effective_daily_wage,
            contractor_id=labour.contractor_id,
        )
        for payroll, labour in rows
    ]


@router.get("/payroll/stats", response_model=s.PayrollStatsOut)
async def get_payroll_stats(
    project_id: int,
    month: int,
    year: int,
    current_user: User = Depends(d.require_permission("payroll.view")),
    db: AsyncSession = Depends(get_db_session),
):
    try:
        await assert_project_access(
            db, project_id=project_id, current_user=current_user
        )
    except Exception:
        raise NotFoundError("Project not found")

    payroll_sum = await db.execute(
        select(
            func.sum(LabourPayroll.paid_amount).label("paid"),
            func.sum(LabourPayroll.remaining_amount).label("pending"),
            func.sum(LabourPayroll.total_wage).label("budget"),
        ).where(
            LabourPayroll.project_id == project_id,
            LabourPayroll.month == month,
            LabourPayroll.year == year,
            LabourPayroll.status != PayrollStatus.DRAFT,
        )
    )
    res = payroll_sum.first()

    paid = res.paid if res and res.paid is not None else Decimal("0")
    pending = res.pending if res and res.pending is not None else Decimal("0")
    budget = res.budget if res and res.budget is not None else Decimal("0")

    # Count labour advances recorded as expenses
    advance_count = (
        await db.scalar(
            select(func.count(Expense.id)).where(
                Expense.project_id == project_id,
                Expense.category == "Labour Advance",
                extract("month", Expense.expense_date) == month,
                extract("year", Expense.expense_date) == year,
            )
        )
        or 0
    )

    return s.PayrollStatsOut(
        paid_this_month=paid,
        pending_due=pending,
        monthly_budget=budget,
        advance_logs=advance_count,
    )


@router.get(
    "/payroll/contractor-liability", response_model=list[s.ContractorLiabilityOut]
)
async def get_contractor_liability(
    project_id: int,
    month: int,
    year: int,
    current_user: User = Depends(d.require_permission("payroll.view")),
    db: AsyncSession = Depends(get_db_session),
):
    try:
        await assert_project_access(
            db, project_id=project_id, current_user=current_user
        )
    except Exception:
        raise NotFoundError("Project not found")

    query = (
        select(
            Labour.contractor_id,
            Contractor.name.label("contractor_name"),
            func.sum(LabourPayroll.total_wage).label("total_wage"),
            func.sum(LabourPayroll.paid_amount).label("paid_amount"),
            func.sum(LabourPayroll.remaining_amount).label("remaining_amount"),
        )
        .join(Labour, Labour.id == LabourPayroll.labour_id)
        .outerjoin(Contractor, Contractor.id == Labour.contractor_id)
        .where(
            LabourPayroll.project_id == project_id,
            LabourPayroll.month == month,
            LabourPayroll.year == year,
            LabourPayroll.status != PayrollStatus.DRAFT,
        )
        .group_by(Labour.contractor_id, Contractor.name)
    )

    result = await db.execute(query)
    rows = result.all()

    output = []
    for r in rows:
        output.append(
            s.ContractorLiabilityOut(
                contractor_id=r.contractor_id,
                contractor_name=r.contractor_name or "Independent",
                total_wage=r.total_wage or Decimal("0"),
                paid_amount=r.paid_amount or Decimal("0"),
                remaining_amount=r.remaining_amount or Decimal("0"),
            )
        )
    return output


# =============================================


@router.put("/{labour_id}", response_model=s.LabourOut)
async def update_labour(
    labour_id: int,
    aadhaar_number: Optional[str] = Form(None),
    pan_number: Optional[str] = Form(None),
    labour_name: Optional[str] = Form(None),
    mobile_number: Optional[str] = Form(None),
    email: s.OptionalNormalizedEmail = Form(None),
    address: Optional[str] = Form(None),
    labour_type_id: Optional[int] = Form(None),
    custom_daily_wage_rate: Optional[Decimal] = Form(None),
    custom_ot_rate_per_hour: Optional[Decimal] = Form(None),
    contractor_id: Optional[int] = Form(None),
    status: Optional[LabourStatus] = Form(None),
    notes: Optional[str] = Form(None),
    profile_image: UploadFile = File(None),
    current_user: User = Depends(d.require_permission("labour.edit")),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(d.get_request_redis),
):
    if current_user.company_id is None:
        raise HTTPException(
            status_code=403,
            detail="Super Admin cannot update labour directly",
        )
    obj = await db.scalar(select(Labour).where(Labour.id == labour_id))

    if not obj or obj.company_id != current_user.company_id:
        raise NotFoundError("Labour record not found")

    #  FIX: get ALL mappings
    mappings = await db.scalars(
        select(LabourProject.project_id).where(LabourProject.labour_id == labour_id)
    )

    project_ids = mappings.all()

    # CHECK ANY ACCESS ONLY IF ASSIGNED
    if project_ids:

        allowed = False

        for pid in project_ids:
            try:
                await assert_project_access(
                    db, project_id=pid, current_user=current_user
                )

                allowed = True
                break

            except PermissionDeniedError:
                continue

        if not allowed:
            raise PermissionDeniedError("No access to this labour")

    # data = payload.model_dump(exclude_unset=True)

    data = {
        "aadhaar_number": aadhaar_number,
        "pan_number": pan_number,
        "labour_name": labour_name,
        "mobile_number": mobile_number,
        "email": email,
        "address": address,
        "labour_type_id": labour_type_id,
        "custom_daily_wage_rate": custom_daily_wage_rate,
        "custom_ot_rate_per_hour": custom_ot_rate_per_hour,
        "contractor_id": contractor_id,
        "status": status,
        "notes": notes,
    }

    data = {k: v for k, v in data.items() if v is not None}
    if "email" in data:
        data["email"] = str(data["email"]).strip().lower()

    await _validate_unique_labour_contact(
        db,
        email=data.get("email"),
        mobile_number=data.get("mobile_number"),
        exclude_labour_id=obj.id,
        exclude_user_id=obj.user_id,
    )

    # Labour Type validation
    if labour_type_id is not None:

        labour_type = await db.get(
            LabourType,
            labour_type_id,
        )

        if not labour_type:
            raise ValidationError("Invalid labour_type_id")

    # Contractor validation (optional)
    if contractor_id is not None:

        contractor = await db.get(
            Contractor,
            contractor_id,
        )

        if not contractor or (
            current_user.company_id is not None
            and contractor.company_id != current_user.company_id
        ):
            raise NotFoundError("Contractor not found")

    # PROFILE IMAGE UPDATE
    if profile_image:
        image_path = await validate_and_save_image(
            file=profile_image,
            upload_dir="uploads/labour",
            prefix="labour",
        )

        data["profile_image"] = image_path

    for k, v in data.items():
        setattr(obj, k, v)

    # SYNC USER TABLE
    if obj.user_id:
        user = await db.get(User, obj.user_id)

        if user:
            if "labour_name" in data:
                user.full_name = data["labour_name"]

            if "mobile_number" in data:
                user.mobile = data["mobile_number"]

            if "email" in data:
                user.email = data["email"]

            if "aadhaar_number" in data:
                user.aadhaar_number = data["aadhaar_number"]

            if "profile_image" in data:
                user.profile_image = data["profile_image"]

            if "status" in data:
                user.is_active = data["status"] == LabourStatus.ACTIVE

            if "pan_number" in data:
                user.pan_number = data["pan_number"]

            if "address" in data:
                user.address = data["address"]

    try:
        await db.flush()
    except IntegrityError as e:
        await db.rollback()
        _raise_labour_integrity_error(e)

    await db.refresh(
        obj,
        attribute_names=[
            "user",
            "contractor",
            "labour_type",
        ],
    )

    await _bump_labour_caches(redis)

    return s.LabourOut.model_validate(obj, from_attributes=True)


# ====================================================


@router.delete("/{labour_id}", status_code=200)
async def delete_labour(
    labour_id: int,
    current_user: User = Depends(d.require_permission("labour.delete")),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(d.get_request_redis),
):
    if current_user.company_id is None:
        raise HTTPException(
            status_code=403,
            detail="Super Admin cannot delete labour directly",
        )
    obj = await db.scalar(
        select(Labour).where(Labour.id == labour_id).with_for_update()
    )

    if not obj or obj.company_id != current_user.company_id:
        raise NotFoundError("Labour record not found")

    #  FIX: multi-project validation
    mappings = await db.scalars(
        select(LabourProject.project_id).where(LabourProject.labour_id == labour_id)
    )

    project_ids = mappings.all()

    # If labour assigned to projects -> validate access
    if project_ids:
        allowed = False

        for pid in project_ids:
            try:
                await assert_project_access(
                    db, project_id=pid, current_user=current_user
                )
                allowed = True
                break

            except PermissionDeniedError:
                continue

        if not allowed:
            raise PermissionDeniedError("No access to this labour")

    # Block hard delete when historical/financial records exist so audit trails stay intact
    dependency_checks = [
        (LabourAttendance, LabourAttendance.labour_id, "attendance"),
        (LabourPayroll, LabourPayroll.labour_id, "payroll"),
        (LabourWageRecord, LabourWageRecord.labour_id, "wage"),
        (DSRLabour, DSRLabour.labour_id, "DSR"),
        (Expense, Expense.labour_id, "expense"),
        (QuotationLabour, QuotationLabour.labour_id, "quotation"),
    ]
    for model_cls, fk_col, label in dependency_checks:
        if await db.scalar(select(model_cls.id).where(fk_col == labour_id).limit(1)):
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Cannot permanently delete labour with existing {label} records. "
                    "Use the update API to mark as INACTIVE instead."
                ),
            )

    linked_user_id = obj.user_id
    obj.user_id = None
    await db.delete(obj)

    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=400,
            detail=(
                "Cannot permanently delete labour because it is referenced by existing records. "
                "Use the update API to mark as INACTIVE instead."
            ),
        )

    # Clean up the companion Labour user account if unused elsewhere
    if linked_user_id:
        other_labour_id = await db.scalar(
            select(Labour.id).where(Labour.user_id == linked_user_id).limit(1)
        )
        user = await db.get(User, linked_user_id)
        if user and user.role == UserRole.LABOUR.value and other_labour_id is None:
            try:
                async with db.begin_nested():
                    await db.execute(
                        delete(ProjectMember).where(ProjectMember.user_id == linked_user_id)
                    )
                    await db.execute(
                        delete(User).where(User.id == linked_user_id)
                    )
                    db.expunge(user)
                    await db.flush()
            except IntegrityError:
                user_row = await db.get(User, linked_user_id)
                if user_row:
                    user_row.is_active = False

    await _bump_labour_caches(redis)

    return {"message": "Labour deleted permanently"}


@router.post("/assign-project", response_model=s.LabourProjectOut)
async def assign_labour_to_project(
    payload: s.LabourAssignProject,
    current_user: User = Depends(d.require_permission("labour.edit")),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(d.get_request_redis),
):
    if current_user.company_id is None:
        raise HTTPException(
            status_code=403,
            detail="Super Admin cannot assign labour directly",
        )

    labour = await db.get(Labour, payload.labour_id)
    if not labour or labour.company_id != current_user.company_id:
        raise NotFoundError("Labour not found")

    try:
        await assert_project_access(
            db, project_id=payload.project_id, current_user=current_user
        )
    except Exception:
        raise NotFoundError("Project not found")

    if labour.status != LabourStatus.ACTIVE:
        raise ValidationError(
            f"Cannot assign project to inactive labour: {labour.labour_name}"
        )
    if labour.user_id:
        await assert_users_active(
            db,
            user_ids=[labour.user_id],
            context="assign project to",
        )

    existing = await db.scalar(
        select(LabourProject).where(
            LabourProject.labour_id == payload.labour_id,
            LabourProject.project_id == payload.project_id,
        )
    )
    if existing:
        raise ValidationError("Labour already assigned to this project")

    obj = LabourProject(
        labour_id=payload.labour_id,
        project_id=payload.project_id,
    )
    db.add(obj)

    if labour.user_id:
        pm_exists = await db.scalar(
            select(ProjectMember).where(
                ProjectMember.project_id == payload.project_id,
                ProjectMember.user_id == labour.user_id,
            )
        )
        if not pm_exists:
            db.add(
                ProjectMember(
                    project_id=payload.project_id,
                    user_id=labour.user_id,
                )
            )

    await db.flush()
    await db.refresh(obj)
    await _bump_labour_caches(redis)

    return s.LabourProjectOut.model_validate(obj)


# @router.put(
#     "/attendance/{attendance_id}/check-out", response_model=UserAttendanceOut
# )
# async def check_out(
#     attendance_id: int,
#     latitude: float = Form(...),
#     longitude: float = Form(...),
#     location_address: str = Form(...),
#     check_out_image: UploadFile = File(...),
#     current_user: User = Depends(d.require_roles(LABOUR_WRITE_ROLES)),
#     db: AsyncSession = Depends(get_db_session),
#     redis=Depends(d.get_request_redis),
# ):
#     obj = await db.get(UserAttendance, attendance_id)
#     if not obj:
#         raise NotFoundError("Attendance not found")

#     labour = await db.scalar(select(Labour).where(Labour.user_id == obj.user_id))
#     if not labour:
#         raise NotFoundError("Labour not found")

#     await assert_project_access(
#         db, project_id=obj.project_id, current_user=current_user
#     )

#     if obj.out_time:
#         raise ValidationError("Already checked-out")

#     #  ALWAYS USE IST SERVER TIME
#     now = datetime.now(ZoneInfo("Asia/Kolkata"))
#     out_time = now.time()

#     if not obj.in_time:
#         raise ValidationError("Check-in time missing")

#     in_dt = datetime.combine(obj.attendance_date, obj.in_time)
#     out_dt = datetime.combine(obj.attendance_date, out_time)

#     if out_dt < in_dt:
#         out_dt = out_dt + timedelta(days=1)

#     total_hours = (out_dt - in_dt).total_seconds() / 3600

#     if total_hours <= 0:
#         raise ValidationError("Invalid time range")

#     total_hours = round(total_hours, 2)

#     # HALF-DAY LOGIC (UNCHANGED)
#     if obj.status == AttendanceStatus.HALF_DAY:
#         working_hours = Decimal("4")
#         overtime_hours = Decimal("0")
#     else:
#         working_hours = min(Decimal(str(total_hours)), Decimal("8"))
#         calculated_ot = Decimal(str(total_hours)) - working_hours
#         overtime_hours = max( Decimal("0"), calculated_ot )

#     if working_hours + overtime_hours > 24:
#         raise ValidationError("Total hours > 24")

#     # ==================================
#     # PROJECT OT POLICY
#     # ==================================

#     project = await db.get(Project, obj.project_id)

#     if not project:
#         raise NotFoundError("Project not found")

#     policy = await db.scalar(
#         select(ProjectOTPolicy).where(
#             ProjectOTPolicy.project_id == obj.project_id
#         )
#     )

#     hourly_rate = labour.daily_wage_rate / Decimal("8")

#     overtime_rate = Decimal("0")

#     if policy and overtime_hours > 0:

#         today = obj.attendance_date.weekday()

#         # FIXED RATE
#         if policy.policy_type == OTPolicyType.FIXED_RATE:

#             overtime_rate = (
#                 policy.fixed_ot_rate
#                 or Decimal("0")
#             )

#         # MULTIPLIER
#         else:

#             multiplier = (
#                 policy.normal_day_multiplier
#                 or Decimal("1.5")
#             )

#             # Sunday
#             if today == 6:
#                 multiplier = (
#                     policy.sunday_multiplier
#                     or Decimal("2.0")
#                 )

#             # TODO: Holiday Calendar
#             # Temporary manual holiday logic

#             is_holiday = False

#             if is_holiday:
#                 multiplier = (
#                     policy.holiday_multiplier
#                     or Decimal("3.0")
#                 )

#             overtime_rate = hourly_rate * multiplier

#     # ==================================
#     # CHECKOUT IMAGE
#     # ==================================

#     check_out_path = await validate_and_save_image(
#         check_out_image,
#         "uploads/labour_attendance",
#         "checkout"
#     )
#     obj.out_time = out_time
#     obj.working_hours = working_hours
#     obj.overtime_hours = overtime_hours
#     obj.overtime_rate = overtime_rate
#     obj.check_out_image = check_out_path

#     obj.check_out_latitude = Decimal(str(latitude))
#     obj.check_out_longitude = Decimal(str(longitude))
#     obj.check_out_address = location_address

#     # Auto-approve attendance upon checkout
#     obj.is_approved = True
#     obj.approved_by_id = current_user.id

#     await db.flush()

#     total_wage = hourly_rate * working_hours + overtime_rate * overtime_hours

#     total_wage = total_wage.quantize(
#         Decimal("0.01")
#     )

#     existing_expense = await db.scalar(
#         select(Expense).where(
#             Expense.project_id == obj.project_id,
#             Expense.labour_id == labour.id,
#             Expense.category == "Labour",
#             Expense.expense_date == obj.attendance_date,
#         )
#     )

#     if existing_expense:
#         existing_expense.amount = total_wage
#         expense = existing_expense
#     else:
#         expense = Expense(
#             project_id=obj.project_id,
#             labour_id=labour.id,
#             category="Labour",
#             description=f"Labour expense - {obj.attendance_date}",
#             amount=total_wage,
#             expense_date=obj.attendance_date,
#             payment_mode="auto",
#         )
#         db.add(expense)
#         await db.flush()

#     if not project:
#         raise NotFoundError("Project not found")

#     db.add(
#         OwnerTransaction(
#             owner_id=project.owner_id,
#             project_id=obj.project_id,
#             type="debit",
#             amount=total_wage,
#             reference_type="labour",
#             reference_id=expense.id,
#             description=f"Labour expense ({obj.attendance_date})",
#         )
#     )

#     await r.bump_cache_version(redis, ATTENDANCE_VERSION_KEY)
#     await r.bump_cache_version(redis, "dashboard_version")

#     await db.refresh(obj)
#     return obj


@router.get(
    "/{labour_id}/weekly-report",
    response_model=list[s.WeeklyReportOut],
)
async def weekly_report(
    labour_id: int,
    current_user: User = Depends(d.require_permission("labour.view")),
    db: AsyncSession = Depends(get_db_session),
):
    if current_user.company_id is None:
        return []

    labour = (
        await db.execute(
            select(Labour)
            .options(selectinload(Labour.labour_type))
            .where(Labour.id == labour_id)
        )
    ).scalar_one_or_none()

    if not labour or (
        labour.company_id is not None and labour.company_id != current_user.company_id
    ):
        raise NotFoundError("Labour not found")

    project_ids = (
        await db.scalars(
            select(LabourProject.project_id).where(LabourProject.labour_id == labour_id)
        )
    ).all()

    if project_ids:
        allowed = False

        for pid in project_ids:
            try:
                await assert_project_access(
                    db=db,
                    project_id=pid,
                    current_user=current_user,
                )
                allowed = True
                break
            except PermissionDeniedError:
                continue

        if not allowed:
            raise PermissionDeniedError("No access to this labour")

    result = await db.execute(
        select(
            extract("week", UserAttendance.attendance_date).label("week"),
            func.count(UserAttendance.id).label("total_days"),
            func.sum(
                case(
                    (UserAttendance.status == AttendanceStatus.ABSENT, 1),
                    else_=0,
                )
            ).label("absent_days"),
            func.sum(
                case(
                    (UserAttendance.status == AttendanceStatus.HALF_DAY, 1),
                    else_=0,
                )
            ).label("half_days"),
            func.sum(UserAttendance.working_hours).label("hours"),
            func.sum(UserAttendance.overtime_hours).label("ot"),
            func.sum(
                UserAttendance.overtime_hours * UserAttendance.overtime_rate
            ).label("ot_wage"),
        )
        .join(Labour, Labour.user_id == UserAttendance.user_id)
        .where(Labour.id == labour_id)
        .group_by(extract("week", UserAttendance.attendance_date))
        .order_by(extract("week", UserAttendance.attendance_date))
    )

    rows = result.all()

    hourly_rate = labour.effective_daily_wage / Decimal("8")

    return [
        s.WeeklyReportOut(
            week=int(r.week),
            total_days=int(r.total_days or 0),
            present_days=int(
                (r.total_days or 0) - (r.absent_days or 0) - (r.half_days or 0)
            ),
            absent_days=int(r.absent_days or 0),
            half_days=int(r.half_days or 0),
            total_hours=Decimal(r.hours or 0),
            overtime_hours=Decimal(r.ot or 0),
            total_wage=(
                (hourly_rate * Decimal(r.hours or 0)) + Decimal(r.ot_wage or 0)
            ).quantize(Decimal("0.01")),
        )
        for r in rows
    ]


# ==================================================

from sqlalchemy import select, func, case, extract
from sqlalchemy.orm import selectinload
from decimal import Decimal


@router.get(
    "/{labour_id}/monthly-report",
    response_model=list[s.MonthlyReportOut],
)
async def monthly_report(
    labour_id: int,
    current_user: User = Depends(d.require_permission("labour.view")),
    db: AsyncSession = Depends(get_db_session),
):
    from app.utils.common import assert_project_access

    if current_user.company_id is None:
        return []

    labour = (
        await db.execute(
            select(Labour)
            .options(selectinload(Labour.labour_type))
            .where(Labour.id == labour_id)
        )
    ).scalar_one_or_none()

    if not labour or (
        labour.company_id is not None and labour.company_id != current_user.company_id
    ):
        raise NotFoundError("Labour not found")

    project_ids = (
        await db.scalars(
            select(LabourProject.project_id).where(LabourProject.labour_id == labour_id)
        )
    ).all()

    if project_ids:
        allowed = False

        for pid in project_ids:
            try:
                await assert_project_access(
                    db=db,
                    project_id=pid,
                    current_user=current_user,
                )
                allowed = True
                break
            except PermissionDeniedError:
                continue

        if not allowed:
            raise PermissionDeniedError("No access to this labour")

    result = await db.execute(
        select(
            extract("month", UserAttendance.attendance_date).label("month"),
            func.count(UserAttendance.id).label("total_days"),
            func.sum(
                case(
                    (UserAttendance.status == AttendanceStatus.ABSENT, 1),
                    else_=0,
                )
            ).label("absent_days"),
            func.sum(
                case(
                    (UserAttendance.status == AttendanceStatus.HALF_DAY, 1),
                    else_=0,
                )
            ).label("half_days"),
            func.coalesce(
                func.sum(UserAttendance.working_hours),
                Decimal("0"),
            ).label("hours"),
            func.coalesce(
                func.sum(UserAttendance.overtime_hours),
                Decimal("0"),
            ).label("ot"),
            func.coalesce(
                func.sum(UserAttendance.overtime_hours * UserAttendance.overtime_rate),
                Decimal("0"),
            ).label("ot_wage"),
        )
        .join(Labour, Labour.user_id == UserAttendance.user_id)
        .where(Labour.id == labour_id)
        .group_by(extract("month", UserAttendance.attendance_date))
        .order_by(extract("month", UserAttendance.attendance_date))
    )

    rows = result.all()

    hourly_rate = labour.effective_daily_wage / Decimal("8")

    output = []

    for r in rows:
        total_hours = Decimal(r.hours or 0)
        overtime_hours = Decimal(r.ot or 0)
        overtime_wage = Decimal(r.ot_wage or 0)

        output.append(
            s.MonthlyReportOut(
                month=int(r.month),
                total_days=int(r.total_days or 0),
                present_days=int(
                    (r.total_days or 0) - (r.absent_days or 0) - (r.half_days or 0)
                ),
                absent_days=int(r.absent_days or 0),
                half_days=int(r.half_days or 0),
                total_hours=total_hours,
                overtime_hours=overtime_hours,
                total_wage=(hourly_rate * total_hours) + overtime_wage,
            )
        )

    return output


@router.post("/payroll/generate", response_model=list[s.PayrollOut])
async def generate_payroll(
    payload: s.PayrollGenerate,
    current_user: User = Depends(d.require_permission("payroll.create")),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(d.get_request_redis),
):
    logger.info(
        f"Generating payroll project={payload.project_id} month={payload.month} year={payload.year}"
    )

    if payload.month < 1 or payload.month > 12:
        raise ValidationError("Invalid month")

    if payload.year < 2000:
        raise ValidationError("Invalid year")

    try:
        await assert_project_access(
            db=db,
            project_id=payload.project_id,
            current_user=current_user,
        )
    except Exception:
        raise NotFoundError("Project not found")

    try:
        result = await db.execute(
            select(UserAttendance, Labour)
            .join(Labour, Labour.user_id == UserAttendance.user_id)
            .options(selectinload(Labour.labour_type))
            .where(
                UserAttendance.project_id == payload.project_id,
                extract("month", UserAttendance.attendance_date) == payload.month,
                extract("year", UserAttendance.attendance_date) == payload.year,
                ~exists().where(
                    and_(
                        LabourWageRecord.labour_id == Labour.id,
                        LabourWageRecord.project_id == payload.project_id,
                        LabourWageRecord.start_date <= UserAttendance.attendance_date,
                        LabourWageRecord.end_date >= UserAttendance.attendance_date,
                    )
                ),
            )
        )

        rows = result.all()

        if not rows:
            return []

        payroll_map = {}

        for attendance, labour in rows:

            hourly_rate = Decimal(str(labour.effective_daily_wage or 0)) / Decimal("8")

            if attendance.status == AttendanceStatus.ABSENT:
                working_hours = Decimal("0")
                wage = Decimal("0")

            elif attendance.status == AttendanceStatus.HALF_DAY:
                working_hours = Decimal("4")
                ot_hours = Decimal(str(attendance.overtime_hours or 0))
                ot_rate = Decimal(str(attendance.overtime_rate or 0))
                wage = hourly_rate * working_hours + (ot_rate * ot_hours)

            else:
                working_hours = Decimal(str(attendance.working_hours or 0))
                ot_hours = Decimal(str(attendance.overtime_hours or 0))
                ot_rate = Decimal(str(attendance.overtime_rate or 0))
                wage = hourly_rate * working_hours + (ot_rate * ot_hours)

            key = (labour.id, payload.project_id)

            payroll_map.setdefault(
                key,
                {
                    "working_hours": Decimal("0"),
                    "overtime_hours": Decimal("0"),
                    "total_wage": Decimal("0"),
                },
            )

            payroll_map[key]["working_hours"] += working_hours
            payroll_map[key]["overtime_hours"] += Decimal(
                str(attendance.overtime_hours or 0)
            )
            payroll_map[key]["total_wage"] += wage

        output = []

        for (labour_id, project_id), data in payroll_map.items():

            total_wage = data["total_wage"]

            payroll = await db.scalar(
                select(LabourPayroll)
                .where(
                    LabourPayroll.labour_id == labour_id,
                    LabourPayroll.project_id == project_id,
                    LabourPayroll.month == payload.month,
                    LabourPayroll.year == payload.year,
                )
                .with_for_update()
            )

            if payroll:
                if payroll.status in (
                    PayrollStatus.LOCKED,
                    PayrollStatus.PARTIAL,
                    PayrollStatus.PAID,
                    PayrollStatus.PENDING,
                ):
                    raise HTTPException(
                        status_code=400,
                        detail=f"Cannot regenerate payroll for Labour {labour_id} because its status is {payroll.status.value}",
                    )

                payroll.total_working_hours = data["working_hours"]
                payroll.total_overtime_hours = data["overtime_hours"]
                payroll.total_wage = total_wage

                payroll.remaining_amount = max(
                    Decimal("0"), total_wage - payroll.paid_amount
                )

                payroll.status = PayrollStatus.DRAFT

                await db.flush()
                output.append(payroll)
                continue

            advance = await db.scalar(
                select(func.sum(Expense.amount)).where(
                    Expense.labour_id == labour_id,
                    Expense.project_id == project_id,
                    Expense.category == "Labour Advance",
                    extract("month", Expense.expense_date) == payload.month,
                    extract("year", Expense.expense_date) == payload.year,
                )
            ) or Decimal("0")

            remaining_amount = max(Decimal("0"), total_wage - advance)

            payroll = LabourPayroll(
                labour_id=labour_id,
                project_id=project_id,
                month=payload.month,
                year=payload.year,
                total_working_hours=data["working_hours"],
                total_overtime_hours=data["overtime_hours"],
                total_wage=total_wage,
                paid_amount=advance,
                remaining_amount=remaining_amount,
                status=PayrollStatus.DRAFT,
            )

            try:
                async with db.begin_nested():
                    db.add(payroll)
                    await db.flush()
            except IntegrityError:
                db.expunge(payroll)
                existing_payroll = await db.scalar(
                    select(LabourPayroll)
                    .where(
                        LabourPayroll.labour_id == labour_id,
                        LabourPayroll.project_id == project_id,
                        LabourPayroll.month == payload.month,
                        LabourPayroll.year == payload.year,
                    )
                    .with_for_update()
                )
                if not existing_payroll:
                    raise

                if existing_payroll.status in (
                    PayrollStatus.LOCKED,
                    PayrollStatus.PARTIAL,
                    PayrollStatus.PAID,
                    PayrollStatus.PENDING,
                ):
                    raise HTTPException(
                        status_code=400,
                        detail=f"Cannot regenerate payroll for Labour {labour_id} because its status is {existing_payroll.status.value}",
                    )

                existing_payroll.total_working_hours = data["working_hours"]
                existing_payroll.total_overtime_hours = data["overtime_hours"]
                existing_payroll.total_wage = total_wage

                existing_payroll.remaining_amount = max(
                    Decimal("0"), total_wage - existing_payroll.paid_amount
                )

                existing_payroll.status = PayrollStatus.DRAFT

                await db.flush()
                payroll = existing_payroll

            output.append(payroll)

        await db.commit()

        await r.bump_cache_version(redis, VERSION_KEY)
        await r.bump_cache_version(redis, "dashboard_version")

        return output

    except (HTTPException, AppError):
        await db.rollback()
        raise
    except Exception:
        await db.rollback()
        logger.exception("Payroll generation failed")
        raise


# =========================
# PAYROLL LOCK
# =========================
@router.post("/payroll/lock", response_model=list[s.PayrollOut])
async def lock_payroll(
    payload: s.PayrollLock,
    current_user: User = Depends(d.require_permission("payroll.edit")),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(d.get_request_redis),
):
    if not payload.payroll_ids:
        raise HTTPException(status_code=400, detail="Empty payload")

    if len(payload.payroll_ids) != len(set(payload.payroll_ids)):
        raise HTTPException(status_code=400, detail="Duplicate IDs in payload")

    try:
        if current_user.company_id is None:
            raise HTTPException(
                status_code=403, detail="Super Admin cannot lock payroll"
            )

        payrolls = await db.scalars(
            select(LabourPayroll)
            .join(Project, Project.id == LabourPayroll.project_id)
            .where(
                LabourPayroll.id.in_(payload.payroll_ids),
                Project.company_id == current_user.company_id,
            )
            .order_by(LabourPayroll.id)
            .with_for_update()
        )
        payrolls = payrolls.all()

        if len(payrolls) != len(payload.payroll_ids):
            raise HTTPException(
                status_code=400, detail="One or more payroll records not found"
            )

        for p in payrolls:
            if p.status != PayrollStatus.DRAFT:
                raise HTTPException(
                    status_code=400,
                    detail=f"Cannot lock Payroll {p.id}. Current Status: {p.status.value}. Only DRAFT payrolls can be locked.",
                )

        for p in payrolls:
            p.status = PayrollStatus.LOCKED

        await db.flush()

        await r.bump_cache_version(redis, VERSION_KEY)
        await r.bump_cache_version(redis, "dashboard_version")

        return payrolls

    except HTTPException:
        await db.rollback()
        raise
    except Exception:
        await db.rollback()
        logger.exception("Payroll lock failed")
        raise


# =========================
# PAYROLL UNLOCK
# =========================
@router.post("/payroll/unlock", response_model=list[s.PayrollOut])
async def unlock_payroll(
    payload: s.PayrollUnlock,
    current_user: User = Depends(d.require_permission("payroll.edit")),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(d.get_request_redis),
):
    if not payload.payroll_ids:
        raise HTTPException(status_code=400, detail="Empty payload")

    if len(payload.payroll_ids) != len(set(payload.payroll_ids)):
        raise HTTPException(status_code=400, detail="Duplicate IDs in payload")

    try:
        if current_user.company_id is None:
            raise HTTPException(
                status_code=403, detail="Super Admin cannot unlock payroll"
            )

        payrolls = await db.scalars(
            select(LabourPayroll)
            .join(Project, Project.id == LabourPayroll.project_id)
            .where(
                LabourPayroll.id.in_(payload.payroll_ids),
                Project.company_id == current_user.company_id,
            )
            .order_by(LabourPayroll.id)
            .with_for_update()
        )
        payrolls = payrolls.all()

        if len(payrolls) != len(payload.payroll_ids):
            raise HTTPException(
                status_code=400, detail="One or more payroll records not found"
            )

        for p in payrolls:
            if p.status != PayrollStatus.LOCKED or p.paid_amount > 0:
                raise HTTPException(
                    status_code=400,
                    detail=f"Cannot unlock Payroll {p.id}. Current Status: {p.status.value}. Paid Amount: {p.paid_amount}. Only LOCKED payrolls with zero paid_amount can be unlocked.",
                )

        for p in payrolls:
            p.status = PayrollStatus.DRAFT

        await db.flush()

        await r.bump_cache_version(redis, VERSION_KEY)
        await r.bump_cache_version(redis, "dashboard_version")

        return payrolls

    except HTTPException:
        await db.rollback()
        raise
    except Exception:
        await db.rollback()
        logger.exception("Payroll unlock failed")
        raise


# =========================
# PAYROLL PAYMENT
# =========================
@router.post("/payroll/pay", response_model=s.PayrollOut)
async def pay_salary(
    payload: s.PayrollPayment,
    current_user: User = Depends(d.require_permission("payroll.approve")),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(d.get_request_redis),
):
    try:
        try:
            await assert_project_access(
                db,
                project_id=payload.project_id,
                current_user=current_user,
            )
        except Exception:
            raise NotFoundError("Project not found")

        payroll = await db.scalar(
            select(LabourPayroll)
            .where(
                LabourPayroll.labour_id == payload.labour_id,
                LabourPayroll.project_id == payload.project_id,
                LabourPayroll.month == payload.month,
                LabourPayroll.year == payload.year,
            )
            .with_for_update()
        )

        if not payroll:
            raise NotFoundError("Payroll not found")

        if payload.amount <= 0:
            raise ValidationError("Payment amount must be greater than zero")

        if payroll.status == PayrollStatus.DRAFT:
            raise HTTPException(
                status_code=400, detail="Cannot pay DRAFT payroll. Please lock it first."
            )

        if payroll.status == PayrollStatus.PAID:
            raise HTTPException(status_code=400, detail="Payroll is already PAID in full.")

        current_paid = payroll.paid_amount or Decimal("0")
        current_remaining = payroll.remaining_amount or Decimal("0")

        if payload.amount > current_remaining:
            raise ValidationError("Amount exceeds remaining salary")

        # =========================
        # UPDATE PAYROLL
        # =========================
        payroll.paid_amount = current_paid + payload.amount
        payroll.remaining_amount = max(
            Decimal("0"), current_remaining - payload.amount
        )

        payroll.status = (
            PayrollStatus.PAID if payroll.remaining_amount == 0 else PayrollStatus.PARTIAL
        )

        await db.flush()

        # =========================
        #  TRANSACTION (ONLY ONCE)
        # =========================
        txn = Transaction(
            project_id=payload.project_id,
            invoice_id=None,
            type="payment",
            amount=payload.amount,
            mode="cash",
            reference=f"payroll:{payload.labour_id}",
            created_by=current_user.id,
        )
        db.add(txn)

        # =========================
        #  JOURNAL ENTRY
        # =========================
        entry = JournalEntry(
            description="Salary Payment",
            created_by=current_user.id,
        )
        db.add(entry)
        await db.flush()  # get entry.id
        txn.journal_entry_id = entry.id

        project = await db.get(Project, payload.project_id)
        project_company_id = project.company_id if project else current_user.company_id

        wages_payable_query = select(Account).where(Account.code == "WAGES_PAYABLE")
        if project_company_id is not None:
            wages_payable_acc = await db.scalar(
                select(Account).where(
                    Account.code == "WAGES_PAYABLE",
                    Account.company_id == project_company_id,
                )
            )
            if not wages_payable_acc:
                wages_payable_acc = await db.scalar(wages_payable_query)
        else:
            wages_payable_acc = await db.scalar(wages_payable_query)

        if not wages_payable_acc:
            raise HTTPException(
                status_code=400, detail="WAGES_PAYABLE account is not configured."
            )

        from app.utils.accounting import get_primary_cash_account

        try:
            cash_acc = await get_primary_cash_account(db, company_id=project_company_id)
        except ValueError:
            raise HTTPException(
                status_code=400, detail="Primary Cash Account not configured"
            )

        db.add(
            JournalLine(
                entry_id=entry.id,
                account_id=wages_payable_acc.id,
                debit=payload.amount,
                credit=0,
            )
        )

        db.add(
            JournalLine(
                entry_id=entry.id,
                account_id=cash_acc.id,
                debit=0,
                credit=payload.amount,
            )
        )

        # =========================
        # CACHE
        # =========================
        try:
            await r.bump_cache_version(redis, "dashboard_version")
        except Exception as exc:
            logger.warning("Failed to bump dashboard cache version in pay_salary: %s", exc)

        return payroll

    except (HTTPException, AppError):
        await db.rollback()
        raise
    except Exception:
        await db.rollback()
        logger.exception("Payroll payment failed")
        raise


# =========================
# ADVANCE
# =========================


@router.post("/advance")
async def advance_payment(
    payload: s.AdvancePayment,
    current_user: User = Depends(d.require_permission("payroll.create")),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(d.get_request_redis),
):

    try:
        await assert_project_access(
            db,
            project_id=payload.project_id,
            current_user=current_user,
        )
    except Exception:
        raise NotFoundError("Project not found")

    labour = await db.get(Labour, payload.labour_id)
    project = await db.get(Project, payload.project_id)

    if not labour:
        raise NotFoundError("Labour not found")

    if not project:
        raise NotFoundError("Project not found")

    # Check whether this labour's user is assigned to the project
    member = await db.scalar(
        select(ProjectMember).where(
            ProjectMember.project_id == payload.project_id,
            ProjectMember.user_id == labour.user_id,
        )
    )

    if not member:
        raise ValidationError("Labour not assigned to this project")

    expense = Expense(
        project_id=payload.project_id,
        labour_id=payload.labour_id,
        category="Labour Advance",
        amount=payload.amount,
        description=payload.description,
        expense_date=date.today(),
        payment_mode="CASH",
    )

    db.add(expense)

    await db.flush()

    await r.bump_cache_version(redis, "dashboard_version")

    return {"message": "Advance recorded successfully"}


# =========================
# DASHBOARD
# =========================


@router.get(
    "/attendance/dashboard",
    response_model=s.AttendanceDashboardOut,
)
async def attendance_dashboard(
    project_id: int,
    from_date: date,
    to_date: date,
    labour_id: int | None = None,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(d.require_permission("attendance.view")),
):
    try:
        await assert_project_access(
            db,
            project_id=project_id,
            current_user=current_user,
        )
    except Exception:
        raise NotFoundError("Project not found")

    # =====================================================
    # BUILD FILTERS
    # =====================================================

    attendance_filters = [
        UserAttendance.project_id == project_id,
        UserAttendance.attendance_date.between(from_date, to_date),
    ]

    labour = None

    if current_user.role == UserRole.LABOUR.value:
        caller_labour = await db.scalar(
            select(Labour).where(Labour.user_id == current_user.id)
        )
        if not caller_labour:
            raise NotFoundError("Labour profile not found")
        if labour_id is not None and labour_id != caller_labour.id:
            raise HTTPException(
                status_code=403,
                detail="Not authorized to view another labourer's attendance",
            )
        labour = caller_labour
        labour_id = caller_labour.id
        if labour.user_id:
            attendance_filters.append(UserAttendance.user_id == labour.user_id)
        else:
            attendance_filters.append(UserAttendance.user_id == -1)
    elif labour_id is not None:
        labour = await db.get(Labour, labour_id)

        if not labour or (
            current_user.company_id is not None and labour.company_id != current_user.company_id
        ):
            raise HTTPException(
                status_code=404,
                detail="Labour not found",
            )

        if labour.user_id:
            attendance_filters.append(UserAttendance.user_id == labour.user_id)
        else:
            attendance_filters.append(UserAttendance.user_id == -1)
    else:
        labour_users_query = select(Labour.user_id).where(Labour.user_id.is_not(None))
        if current_user.company_id is not None:
            labour_users_query = labour_users_query.where(Labour.company_id == current_user.company_id)
        attendance_filters.append(UserAttendance.user_id.in_(labour_users_query))

    # =====================================================
    # TOTAL LABOUR
    # =====================================================

    if labour_id is None:
        total_labour = (
            await db.scalar(
                select(func.count())
                .select_from(ProjectMember)
                .join(
                    Labour,
                    Labour.user_id == ProjectMember.user_id,
                )
                .where(ProjectMember.project_id == project_id)
            )
        ) or 0
    else:
        total_labour = 1

    # =====================================================
    # PRESENT
    # =====================================================

    present = (
        await db.scalar(
            select(func.count(func.distinct(UserAttendance.user_id))).where(
                *attendance_filters,
                UserAttendance.status == AttendanceStatus.PRESENT,
            )
        )
    ) or 0

    # =====================================================
    # ABSENT
    # =====================================================

    absent = (
        await db.scalar(
            select(func.count(func.distinct(UserAttendance.user_id))).where(
                *attendance_filters,
                UserAttendance.status == AttendanceStatus.ABSENT,
            )
        )
    ) or 0

    # =====================================================
    # HALF DAY
    # =====================================================

    half_day = (
        await db.scalar(
            select(func.count(func.distinct(UserAttendance.user_id))).where(
                *attendance_filters,
                UserAttendance.status == AttendanceStatus.HALF_DAY,
            )
        )
    ) or 0

    # =====================================================
    # TOTAL WORKING HOURS
    # =====================================================

    total_working_hours = (
        await db.scalar(
            select(func.sum(UserAttendance.working_hours)).where(*attendance_filters)
        )
    ) or Decimal("0")

    # =====================================================
    # TOTAL OVERTIME HOURS
    # =====================================================

    total_overtime_hours = (
        await db.scalar(
            select(func.sum(UserAttendance.overtime_hours)).where(*attendance_filters)
        )
    ) or Decimal("0")

    # =====================================================
    # CONTRACT / INDEPENDENT LABOUR
    # =====================================================

    if labour_id is None:

        contract_labour = (
            await db.scalar(
                select(func.count())
                .select_from(ProjectMember)
                .join(
                    Labour,
                    Labour.user_id == ProjectMember.user_id,
                )
                .where(
                    ProjectMember.project_id == project_id,
                    Labour.contractor_id.is_not(None),
                )
            )
        ) or 0

        independent_labour = (
            await db.scalar(
                select(func.count())
                .select_from(ProjectMember)
                .join(
                    Labour,
                    Labour.user_id == ProjectMember.user_id,
                )
                .where(
                    ProjectMember.project_id == project_id,
                    Labour.contractor_id.is_(None),
                )
            )
        ) or 0

    else:

        contract_labour = 1 if labour.contractor_id else 0
        independent_labour = 0 if labour.contractor_id else 1

    # =====================================================
    # ATTENDANCE %
    # =====================================================

    attendance_percentage = (
        round((present / total_labour) * 100, 2) if total_labour else 0
    )

    return s.AttendanceDashboardOut(
        total_labour=total_labour,
        present=present,
        absent=absent,
        half_day=half_day,
        attendance_percentage=attendance_percentage,
        total_working_hours=total_working_hours,
        total_overtime_hours=total_overtime_hours,
        contract_labour=contract_labour,
        independent_labour=independent_labour,
    )


@router.get("/dashboard/stats", response_model=s.DashboardStatsOut)
async def dashboard_stats(
    current_user: User = Depends(d.require_permission("labour.view")),
    db: AsyncSession = Depends(get_db_session),
):
    today = date.today()

    project_ids = await get_user_project_ids(db, current_user)

    total_labour = (
        await db.scalar(
            select(func.count())
            .select_from(UserAttendance)
            .where(
                UserAttendance.attendance_date == today,
                UserAttendance.project_id.in_(project_ids),
            )
        )
        or 0
    )

    total_cost = await db.scalar(
        select(func.sum(Expense.amount)).where(
            Expense.category == "Labour",
            Expense.expense_date == today,
            Expense.project_id.in_(project_ids),
        )
    ) or Decimal("0")

    return s.DashboardStatsOut(
        total_labour_today=total_labour,
        total_cost_today=total_cost,
    )


@router.get("/contractor/{contractor_id}")
async def get_labour_by_contractor(
    contractor_id: int,
    current_user: User = Depends(d.require_permission("labour.view")),
    db: AsyncSession = Depends(get_db_session),
):
    contractor = await db.get(Contractor, contractor_id)
    if not contractor or (
        current_user.company_id is not None
        and contractor.company_id != current_user.company_id
    ):
        return []
    project_ids = await get_user_project_ids(db, current_user)

    result = await db.execute(
        select(Labour)
        .options(
            selectinload(Labour.labour_type),
            selectinload(Labour.user),
            selectinload(Labour.contractor),
        )
        .join(LabourProject, LabourProject.labour_id == Labour.id)
        .where(
            Labour.contractor_id == contractor_id,
            LabourProject.project_id.in_(project_ids),
        )
    )

    rows = result.scalars().unique().all()

    return [
        s.LabourOut.model_validate(
            labour,
            from_attributes=True,
        )
        for labour in rows
    ]


@router.get("/summary/skill")
async def labour_skill_summary(
    project_id: int,
    current_user: User = Depends(d.require_permission("labour.view")),
    db: AsyncSession = Depends(get_db_session),
):
    try:
        await assert_project_access(
            db,
            project_id=project_id,
            current_user=current_user,
        )
    except Exception:
        raise NotFoundError("Project not found")

    result = await db.execute(
        select(LabourType.skill_category, func.count(Labour.id))
        .join(LabourProject)
        .join(LabourType, Labour.labour_type_id == LabourType.id)
        .where(LabourProject.project_id == project_id)
        .group_by(LabourType.skill_category)
    )

    rows = result.fetchall()

    return [{"skill_type": r[0], "count": r[1]} for r in rows]


# =========================
# EXCEL EXPORT
# =========================
@router.get("/report/export")
async def export_excel(
    current_user: User = Depends(d.require_permission("labour.export")),
    project_id: int = Query(...),
    db: AsyncSession = Depends(get_db_session),
):

    try:
        await assert_project_access(
            db,
            project_id=project_id,
            current_user=current_user,
        )
    except Exception:
        raise NotFoundError("Project not found")

    project_ids = await get_user_project_ids(db, current_user)
    result = await db.execute(
        select(Labour)
        .options(selectinload(Labour.labour_type))
        .join(LabourProject)
        .where(
            LabourProject.project_id == project_id, Labour.status == LabourStatus.ACTIVE
        )
        .order_by(Labour.created_at.desc())
    )
    rows = result.scalars().all()

    data = [
        {
            "Sr. No.": idx,
            "Name": r.labour_name,
            "Skill": (
                r.skill_category.value
                if hasattr(r.skill_category, "value")
                else (r.skill_category or "")
            ),
            "Wage": float(r.effective_daily_wage or 0),
        }
        for idx, r in enumerate(rows, 1)
    ]

    df = pd.DataFrame(data)

    stream = io.BytesIO()
    df.to_excel(stream, index=False)
    stream.seek(0)

    return StreamingResponse(
        stream,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=labour.xlsx"},
    )


@router.get("/attendance/export")
async def export_attendance_excel(
    project_id: int,
    from_date: date,
    to_date: date,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(d.require_permission("attendance.export")),
):

    try:
        await assert_project_access(
            db, project_id=project_id, current_user=current_user
        )
    except Exception:
        raise NotFoundError("Project not found")

    query = (
        select(UserAttendance, Labour)
        .join(Labour, Labour.user_id == UserAttendance.user_id)
        .where(
            UserAttendance.project_id == project_id,
            UserAttendance.attendance_date.between(from_date, to_date),
            Labour.status == LabourStatus.ACTIVE,
        )
    )

    result = await db.execute(query)
    rows = result.all()

    data = []

    for att, labour in rows:
        data.append(
            {
                "Labour ID": labour.id,
                "Name": labour.labour_name,
                "Date": att.attendance_date,
                "Check In": att.in_time,
                "Check Out": att.out_time,
                "Working Hours": float(att.working_hours or 0),
                "Overtime": float(att.overtime_hours or 0),
                "Task ID": att.task_id,
                "Check-In Location": att.check_in_address,
                "Check-Out Location": att.check_out_address,
                "Status": att.status,
            }
        )

    df = pd.DataFrame(data)

    stream = io.BytesIO()
    df.to_excel(stream, index=False, engine="openpyxl")
    stream.seek(0)

    return StreamingResponse(
        stream,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=attendance.xlsx"},
    )


from typing import Optional, Literal
from datetime import date
from fastapi import Query


@router.get("/payroll/export")
async def export_payroll_excel(
    month: Optional[int] = None,
    year: Optional[int] = None,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    labour_id: Optional[int] = None,
    format: Literal["excel", "pdf"] = Query("excel", description="Export format"),
    current_user: User = Depends(d.require_permission("payroll.export")),
    db: AsyncSession = Depends(get_db_session),
):
    project_ids = await get_user_project_ids(db, current_user)

    query = select(LabourPayroll, Labour).join(
        Labour, Labour.id == LabourPayroll.labour_id
    )
    query = query.where(LabourPayroll.project_id.in_(project_ids))

    if month is not None:
        query = query.where(LabourPayroll.month == month)
    if year is not None:
        query = query.where(LabourPayroll.year == year)
    if labour_id is not None:
        query = query.where(LabourPayroll.labour_id == labour_id)

    if start_date:
        start_idx = start_date.year * 12 + start_date.month
        query = query.where(
            (LabourPayroll.year * 12 + LabourPayroll.month) >= start_idx
        )
    if end_date:
        end_idx = end_date.year * 12 + end_date.month
        query = query.where((LabourPayroll.year * 12 + LabourPayroll.month) <= end_idx)

    result = await db.execute(
        query.order_by(LabourPayroll.year.desc(), LabourPayroll.month.desc())
    )

    rows = result.all()

    data = []
    for payroll, labour in rows:
        data.append(
            {
                "Labour": labour.labour_name,
                "Working Hours": float(payroll.total_working_hours),
                "OT Hours": float(payroll.total_overtime_hours),
                "Total Wage": float(payroll.total_wage),
                "Paid": float(payroll.paid_amount),
                "Remaining": float(payroll.remaining_amount),
                "Status": payroll.status.value,
            }
        )

    if format == "pdf":
        from reportlab.platypus import (
            SimpleDocTemplate,
            Table,
            TableStyle,
            Paragraph,
            Spacer,
        )
        from reportlab.lib.pagesizes import landscape, letter
        from reportlab.lib import colors
        from reportlab.lib.styles import getSampleStyleSheet

        buffer = io.BytesIO()
        doc = SimpleDocTemplate(buffer, pagesize=landscape(letter))

        table_data = [
            [
                "Labour Name",
                "Working Hours",
                "OT Hours",
                "Total Wage",
                "Paid Amount",
                "Remaining Amount",
                "Status",
            ]
        ]
        for d in data:
            table_data.append(
                [
                    d["Labour"],
                    d["Working Hours"],
                    d["OT Hours"],
                    d["Total Wage"],
                    d["Paid"],
                    d["Remaining"],
                    d["Status"],
                ]
            )

        t = Table(table_data)
        t.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.grey),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.whitesmoke),
                    ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("BOTTOMPADDING", (0, 0), (-1, 0), 12),
                    ("BACKGROUND", (0, 1), (-1, -1), colors.beige),
                    ("GRID", (0, 0), (-1, -1), 1, colors.black),
                ]
            )
        )

        elements = []
        styles = getSampleStyleSheet()
        elements.append(Paragraph("Payroll Export", styles["Title"]))
        elements.append(Spacer(1, 12))
        elements.append(t)

        doc.build(elements)
        buffer.seek(0)

        return StreamingResponse(
            buffer,
            media_type="application/pdf",
            headers={"Content-Disposition": "attachment; filename=payroll.pdf"},
        )

    df = pd.DataFrame(data)

    stream = io.BytesIO()
    df.to_excel(stream, index=False, engine="openpyxl")
    stream.seek(0)

    return StreamingResponse(
        stream,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=payroll.xlsx"},
    )


@router.post("/wages", response_model=payroll_s.LabourWageOut)
async def create_wage_record(
    payload: payroll_s.LabourWageGenerateRequest,
    current_user: User = Depends(d.require_permission("payroll.create")),
    db: AsyncSession = Depends(get_db_session),
):
    try:
        await assert_project_access(
            db, project_id=payload.project_id, current_user=current_user
        )
    except Exception:
        raise NotFoundError("Project not found")

    labour = (
        await db.execute(
            select(Labour)
            .options(selectinload(Labour.labour_type))
            .where(Labour.id == payload.labour_id)
        )
    ).scalar_one_or_none()
    if not labour or (
        current_user.company_id is not None
        and labour.company_id != current_user.company_id
    ):
        raise NotFoundError("Labour not found")

    target_account_id = payload.bank_account_id
    if payload.payment_mode.lower() == "bank":
        if not payload.bank_account_id:
            raise HTTPException(
                status_code=400, detail="bank_account_id is required for Bank Transfer"
            )
        from app.models.accountant import BankAccount

        bank_acc = await db.scalar(
            select(BankAccount).where(BankAccount.id == payload.bank_account_id)
        )
        if not bank_acc:
            raise NotFoundError("Bank account not found")
        target_account_id = bank_acc.account_id

    from sqlalchemy.exc import DBAPIError

    try:
        async with db.begin_nested():
            overlapping = await db.scalar(
                select(LabourWageRecord)
                .where(
                    LabourWageRecord.labour_id == payload.labour_id,
                    LabourWageRecord.project_id == payload.project_id,
                    LabourWageRecord.start_date <= payload.end_date,
                    LabourWageRecord.end_date >= payload.start_date,
                )
                .with_for_update()
            )
            if overlapping:
                raise HTTPException(
                    status_code=409,
                    detail="Wage period overlaps with an existing wage record",
                )

            attendance_rows = (
                (
                    await db.execute(
                        select(LabourAttendance).where(
                            LabourAttendance.labour_id == payload.labour_id,
                            LabourAttendance.project_id == payload.project_id,
                            LabourAttendance.attendance_date >= payload.start_date,
                            LabourAttendance.attendance_date <= payload.end_date,
                        )
                    )
                )
                .scalars()
                .all()
            )

            hourly_rate = (labour.effective_daily_wage or Decimal("0")) / Decimal("8")
            total_wage = Decimal("0")

            for att in attendance_rows:
                if att.status == AttendanceStatus.ABSENT:
                    continue
                elif att.status == AttendanceStatus.HALF_DAY:
                    total_wage += (hourly_rate * Decimal("4")) + (
                        Decimal(str(att.overtime_rate or 0))
                        * Decimal(str(att.overtime_hours or 0))
                    )
                else:
                    total_wage += (
                        hourly_rate * Decimal(str(att.working_hours or 0))
                    ) + (
                        Decimal(str(att.overtime_rate or 0))
                        * Decimal(str(att.overtime_hours or 0))
                    )

            wage_record = LabourWageRecord(
                labour_id=payload.labour_id,
                project_id=payload.project_id,
                period_type=payload.period_type.value,
                start_date=payload.start_date,
                end_date=payload.end_date,
                gross_wage=total_wage,
                net_wage=total_wage,
                payment_mode=payload.payment_mode,
                bank_account_id=target_account_id,
                status="PENDING",
                created_by=current_user.id,
            )
            db.add(wage_record)
            await db.flush()
            await db.refresh(wage_record)
    except DBAPIError as e:
        if (
            e.orig
            and hasattr(e.orig, "args")
            and len(e.orig.args) > 0
            and e.orig.args[0] == 1213
        ):
            logger.warning(
                f"Deadlock detected during wage generation for labour {payload.labour_id}"
            )
            raise HTTPException(
                status_code=409,
                detail="A wage record for this labour and period is already being created or exists. Please retry.",
            )
        raise

    wage_record.labour_name = labour.labour_name
    return wage_record


@router.get("/wages", response_model=PaginatedResponse[payroll_s.LabourWageRegisterOut])
async def list_wages(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    period_type: Optional[str] = None,
    status: Optional[str] = None,
    labour_id: Optional[int] = None,
    project_id: Optional[int] = None,
    current_user: User = Depends(d.require_permission("payroll.view")),
    db: AsyncSession = Depends(get_db_session),
):
    if current_user.company_id is None:
        return PaginatedResponse(
            items=[], meta=PaginationMeta(total=0, limit=limit, offset=offset)
        )

    if start_date and end_date and start_date > end_date:
        raise ValidationError("start_date cannot be greater than end_date")

    if project_id:
        try:
            await assert_project_access(
                db, project_id=project_id, current_user=current_user
            )
        except Exception:
            raise NotFoundError("Project not found")

    query = (
        select(LabourWageRecord, Labour)
        .join(Labour, Labour.id == LabourWageRecord.labour_id)
        .join(Project, Project.id == LabourWageRecord.project_id)
        .options(selectinload(Labour.labour_type))
        .where(Project.company_id == current_user.company_id)
    )
    count_query = (
        select(func.count(LabourWageRecord.id))
        .join(Labour, Labour.id == LabourWageRecord.labour_id)
        .join(Project, Project.id == LabourWageRecord.project_id)
        .where(Project.company_id == current_user.company_id)
    )

    if project_id:
        query = query.where(LabourWageRecord.project_id == project_id)
        count_query = count_query.where(LabourWageRecord.project_id == project_id)

    if labour_id:
        query = query.where(LabourWageRecord.labour_id == labour_id)
        count_query = count_query.where(LabourWageRecord.labour_id == labour_id)

    if period_type:
        query = query.where(LabourWageRecord.period_type == period_type)
        count_query = count_query.where(LabourWageRecord.period_type == period_type)

    if status:
        query = query.where(LabourWageRecord.status == status)
        count_query = count_query.where(LabourWageRecord.status == status)

    if start_date:
        query = query.where(LabourWageRecord.end_date >= start_date)
        count_query = count_query.where(LabourWageRecord.end_date >= start_date)

    if end_date:
        query = query.where(LabourWageRecord.start_date <= end_date)
        count_query = count_query.where(LabourWageRecord.start_date <= end_date)

    query = query.order_by(LabourWageRecord.id.desc()).limit(limit).offset(offset)

    total = await db.scalar(count_query)
    rows = await db.execute(query)

    items = []
    for wage, labour in rows:
        items.append(
            {
                "id": wage.id,
                "labour_name": labour.labour_name,
                "labour_type": labour.labour_type.name if labour.labour_type else None,
                "period": f"{wage.start_date} to {wage.end_date}",
                "gross_wage": wage.gross_wage,
                "net_wage": wage.net_wage,
                "status": wage.status,
            }
        )

    return PaginatedResponse(
        items=items,
        meta=PaginationMeta(total=int(total or 0), limit=limit, offset=offset),
    )


@router.post("/wages/{id}/pay")
async def pay_wage_record(
    id: int,
    current_user: User = Depends(d.require_permission("payroll.approve")),
    db: AsyncSession = Depends(get_db_session),
):
    wage_record = await db.scalar(
        select(LabourWageRecord).where(LabourWageRecord.id == id)
    )
    if not wage_record:
        raise NotFoundError("Wage record not found")

    project = await db.get(Project, wage_record.project_id)
    if not project or (
        current_user.company_id is not None
        and project.company_id != current_user.company_id
    ):
        raise NotFoundError("Wage record not found")

    try:
        await assert_project_access(
            db, project_id=wage_record.project_id, current_user=current_user
        )
    except Exception:
        raise NotFoundError("Wage record not found")

    wage_record = await db.scalar(
        select(LabourWageRecord).where(LabourWageRecord.id == id).with_for_update()
    )

    if wage_record.status == "PAID":
        raise HTTPException(status_code=409, detail="Wage record is already PAID")

    amount = wage_record.net_wage

    if amount <= 0:
        raise HTTPException(
            status_code=400, detail="Payment amount must be greater than zero"
        )

    wage_record.status = "PAID"
    await db.flush()

    txn = Transaction(
        project_id=wage_record.project_id,
        invoice_id=None,
        type="payment",
        amount=amount,
        mode=wage_record.payment_mode or "cash",
        reference=f"wage_record:{wage_record.id}",
        created_by=current_user.id,
    )
    db.add(txn)

    entry = JournalEntry(
        description="Salary Payment",
        entry_type="Payment",
        entry_date=date.today(),
        status="Posted",
        created_by=current_user.id,
    )
    db.add(entry)
    await db.flush()

    wage_project = (
        await db.get(Project, wage_record.project_id)
        if wage_record.project_id
        else None
    )
    wage_company_id = (
        wage_project.company_id if wage_project else None
    ) or current_user.company_id

    wages_payable_stmt = select(Account).where(Account.code == "WAGES_PAYABLE")
    if wage_company_id is not None:
        wages_payable_acc = await db.scalar(
            wages_payable_stmt.where(Account.company_id == wage_company_id)
        )
        if not wages_payable_acc:
            wages_payable_acc = await db.scalar(
                wages_payable_stmt.where(Account.company_id.is_(None))
            )
    else:
        wages_payable_acc = await db.scalar(wages_payable_stmt)
    if not wages_payable_acc:
        raise HTTPException(
            status_code=400, detail="WAGES_PAYABLE account is not configured."
        )

    if wage_record.payment_mode and wage_record.payment_mode.lower() == "bank":
        if not wage_record.bank_account_id:
            raise HTTPException(
                status_code=400, detail="bank_account_id is required for Bank Transfer"
            )
        from app.models.accountant import BankAccount

        bank_stmt = select(BankAccount).where(BankAccount.id == wage_record.bank_account_id)
        if wage_company_id is not None:
            bank_stmt = bank_stmt.where(BankAccount.company_id == wage_company_id)
        bank_acc = await db.scalar(bank_stmt)
        if not bank_acc:
            raise NotFoundError("Bank account not found")
        credit_account_id = bank_acc.account_id
    else:
        from app.utils.accounting import get_primary_cash_account

        try:
            cash_acc = await get_primary_cash_account(db, company_id=wage_company_id)
            credit_account_id = cash_acc.id
        except ValueError:
            raise HTTPException(
                status_code=400, detail="Primary Cash Account not configured"
            )

    db.add(
        JournalLine(
            entry_id=entry.id, account_id=wages_payable_acc.id, debit=amount, credit=0
        )
    )
    db.add(
        JournalLine(
            entry_id=entry.id, account_id=credit_account_id, debit=0, credit=amount
        )
    )

    return {"message": "Wage paid successfully"}


@router.get("/wages/stats", response_model=payroll_s.LabourWageStatsOut)
async def get_wage_stats(
    project_id: int = Query(...),
    current_user: User = Depends(d.require_permission("payroll.view")),
    db: AsyncSession = Depends(get_db_session),
):
    try:
        await assert_project_access(
            db, project_id=project_id, current_user=current_user
        )
    except Exception:
        raise NotFoundError("Project not found")

    pending = await db.scalar(
        select(func.sum(LabourWageRecord.net_wage)).where(
            LabourWageRecord.project_id == project_id,
            LabourWageRecord.status == "PENDING",
        )
    ) or Decimal("0")

    paid = await db.scalar(
        select(func.sum(LabourWageRecord.net_wage)).where(
            LabourWageRecord.project_id == project_id, LabourWageRecord.status == "PAID"
        )
    ) or Decimal("0")

    advance = await db.scalar(
        select(func.sum(Expense.amount)).where(
            Expense.project_id == project_id, Expense.category == "Labour Advance"
        )
    ) or Decimal("0")

    contractor = await db.scalar(
        select(func.sum(Expense.amount)).where(
            Expense.project_id == project_id, Expense.category == "Contractor"
        )
    ) or Decimal("0")

    return {
        "pending_payroll": pending,
        "paid_payroll": paid,
        "advance_given": advance,
        "contractor_payment": contractor,
    }


async def _get_active_labour_or_404(
    db: AsyncSession, labour_id: int, current_user: User
):
    if current_user.company_id is None:
        raise HTTPException(
            status_code=403,
            detail="Super Admin cannot access company labour directly",
        )
    obj = await db.scalar(select(Labour).where(Labour.id == labour_id))
    if not obj or (
        obj.company_id is not None and obj.company_id != current_user.company_id
    ):
        raise NotFoundError("Labour record not found")
    return obj


@router.get("/{labour_id}/qr", response_class=StreamingResponse)
async def generate_labour_qr(
    labour_id: int,
    current_user: User = Depends(d.require_permission("labour.view")),
    db: AsyncSession = Depends(get_db_session),
):
    labour = await _get_active_labour_or_404(db, labour_id, current_user)

    qr_buf = generate_qr(entity_type="LAB", entity_id=labour.id)

    headers = {
        "Cache-Control": "no-store",
        "Content-Disposition": f'inline; filename="labour_{labour.id}.png"',
    }

    return StreamingResponse(qr_buf, media_type="image/png", headers=headers)


@router.get("/{labour_id}", response_model=s.LabourOut)
async def get_labour(
    labour_id: int,
    current_user: User = Depends(d.require_permission("labour.view")),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(d.get_request_redis),
):
    from app.utils.common import assert_project_access

    if current_user.company_id is None:
        raise HTTPException(
            status_code=403,
            detail="Super Admin cannot access company labour directly",
        )

    version = await r.get_cache_version(redis, VERSION_KEY)
    cache_key = f"cache:labour:get:{version}:{current_user.company_id}:{labour_id}"

    #  CACHE HIT
    cached = await r.cache_get_json(redis, cache_key)
    if cached:
        return s.LabourOut.model_validate(cached)

    #  FETCH LABOUR
    obj = await db.scalar(
        select(Labour)
        .options(
            selectinload(Labour.user),
            selectinload(Labour.contractor),
            selectinload(Labour.labour_type),
            selectinload(Labour.projects),
        )
        .where(Labour.id == labour_id)
    )

    if not obj or (
        obj.company_id is not None and obj.company_id != current_user.company_id
    ):
        raise NotFoundError("Labour record not found")

    #  MANY-TO-MANY ACCESS CHECK
    result = await db.scalars(
        select(LabourProject.project_id).where(LabourProject.labour_id == labour_id)
    )

    project_ids = result.all()

    # If labour is assigned to projects,
    # validate access against at least one project

    if project_ids:

        allowed = False

        for pid in project_ids:
            try:
                await assert_project_access(
                    db, project_id=pid, current_user=current_user
                )

                allowed = True
                break

            except PermissionDeniedError:
                continue

        if not allowed:
            raise PermissionDeniedError("No access to this labour")

    out = s.LabourOut.model_validate(obj, from_attributes=True)
    if project_ids and out.project_id is None:
        out.project_id = project_ids[0]

    await r.cache_set_json(redis, cache_key, out.model_dump())

    return out


@router.get("/payroll/weekly-velocity", response_model=list[s.WeeklyVelocityOut])
async def get_weekly_velocity(
    project_id: int,
    month: int,
    year: int,
    current_user: User = Depends(d.require_permission("payroll.view")),
    db: AsyncSession = Depends(get_db_session),
):
    try:
        await assert_project_access(
            db,
            project_id=project_id,
            current_user=current_user,
        )
    except Exception:
        raise NotFoundError("Project not found")

    query = (
        select(
            extract("week", UserAttendance.attendance_date).label("week_number"),
            func.count(UserAttendance.id).label("attendance_count"),
            func.coalesce(
                func.sum(
                    (
                        func.coalesce(
                            Labour.custom_daily_wage_rate,
                            LabourType.default_daily_wage,
                        )
                        / Decimal("8")
                    )
                    * UserAttendance.working_hours
                    + UserAttendance.overtime_rate * UserAttendance.overtime_hours
                ),
                Decimal("0"),
            ).label("total_wage"),
        )
        .join(Labour, Labour.user_id == UserAttendance.user_id)
        .join(LabourType, Labour.labour_type_id == LabourType.id)
        .where(
            UserAttendance.project_id == project_id,
            extract("month", UserAttendance.attendance_date) == month,
            extract("year", UserAttendance.attendance_date) == year,
        )
        .group_by(extract("week", UserAttendance.attendance_date))
        .order_by(extract("week", UserAttendance.attendance_date))
    )

    result = await db.execute(query)
    rows = result.all()

    return [
        s.WeeklyVelocityOut(
            week_number=int(r.week_number),
            total_wage=r.total_wage or Decimal("0"),
            attendance_count=r.attendance_count or 0,
        )
        for r in rows
    ]


@router.get(
    "/payroll/disbursement-history", response_model=list[s.DisbursementHistoryOut]
)
async def get_disbursement_history(
    project_id: int,
    month: int,
    year: int,
    current_user: User = Depends(d.require_permission("payroll.view")),
    db: AsyncSession = Depends(get_db_session),
):
    try:
        await assert_project_access(
            db, project_id=project_id, current_user=current_user
        )
    except Exception:
        raise NotFoundError("Project not found")

    query = (
        select(Transaction)
        .where(
            Transaction.project_id == project_id,
            Transaction.type == "payment",
            Transaction.reference.like("payroll:%"),
            extract("month", Transaction.created_at) == month,
            extract("year", Transaction.created_at) == year,
        )
        .order_by(Transaction.created_at.desc())
    )

    result = await db.execute(query)
    txns = result.scalars().all()

    if not txns:
        return []

    labour_txn_map = {}
    for txn in txns:
        try:
            labour_id = int(txn.reference.replace("payroll:", ""))
            labour_txn_map[labour_id] = txn
        except ValueError:
            continue

    if not labour_txn_map:
        return []

    labour_result = await db.execute(
        select(Labour).where(Labour.id.in_(list(labour_txn_map.keys())))
    )
    labours = {l.id: l for l in labour_result.scalars().all()}

    output = []
    for labour_id, txn in labour_txn_map.items():
        labour = labours.get(labour_id)
        if not labour:
            continue
        output.append(
            s.DisbursementHistoryOut(
                id=txn.id,
                labour_id=labour.id,
                labour_name=labour.labour_name,
                amount=txn.amount,
                mode=txn.mode,
                reference=txn.reference,
                created_at=txn.created_at,
            )
        )
    return output


@router.get("/payroll/fiscal-summary", response_model=s.FiscalSummaryOut)
async def get_fiscal_summary(
    project_id: int,
    month: int,
    year: int,
    current_user: User = Depends(d.require_permission("payroll.view")),
    db: AsyncSession = Depends(get_db_session),
):
    try:
        await assert_project_access(
            db, project_id=project_id, current_user=current_user
        )
    except Exception:
        raise NotFoundError("Project not found")

    payroll_sum = await db.execute(
        select(
            func.sum(LabourPayroll.total_wage).label("total_payout"),
            func.sum(case((LabourPayroll.total_wage > 5000, 1), else_=0)).label(
                "high_payouts"
            ),
        ).where(
            LabourPayroll.project_id == project_id,
            LabourPayroll.month == month,
            LabourPayroll.year == year,
            LabourPayroll.status != PayrollStatus.DRAFT,
        )
    )
    res = payroll_sum.first()

    total_payout = (
        res.total_payout if res and res.total_payout is not None else Decimal("0")
    )

    high_payouts = res.high_payouts if res and res.high_payouts is not None else 0

    # Calculate only Labour Advance expenses for the selected month
    advance_adjusted = await db.scalar(
        select(func.sum(Expense.amount)).where(
            Expense.project_id == project_id,
            Expense.category == "Labour Advance",
            extract("month", Expense.expense_date) == month,
            extract("year", Expense.expense_date) == year,
        )
    ) or Decimal("0")

    ot_count = (
        await db.scalar(
            select(func.count(func.distinct(Labour.id)))
            .select_from(UserAttendance)
            .join(Labour, Labour.user_id == UserAttendance.user_id)
            .where(
                UserAttendance.project_id == project_id,
                extract("month", UserAttendance.attendance_date) == month,
                extract("year", UserAttendance.attendance_date) == year,
                UserAttendance.overtime_hours > 0,
            )
        )
        or 0
    )

    return s.FiscalSummaryOut(
        total_payout=total_payout,
        high_payouts=high_payouts,
        ot_intensive=ot_count,
        advance_adjusted=advance_adjusted,
    )


@router.get("/payroll/momentum", response_model=list[s.PayrollMomentumOut])
async def get_payroll_momentum(
    project_id: int,
    months: int = Query(6, ge=1, le=12),
    current_user: User = Depends(d.require_permission("payroll.view")),
    db: AsyncSession = Depends(get_db_session),
):
    try:
        await assert_project_access(
            db, project_id=project_id, current_user=current_user
        )
    except Exception:
        raise NotFoundError("Project not found")

    today = date.today()
    period_start = today - timedelta(days=30 * months)

    query = (
        select(
            LabourPayroll.month,
            LabourPayroll.year,
            func.sum(LabourPayroll.total_wage).label("total_wage"),
        )
        .where(
            LabourPayroll.project_id == project_id,
            LabourPayroll.status != PayrollStatus.DRAFT,
            or_(
                LabourPayroll.year > period_start.year,
                and_(
                    LabourPayroll.year == period_start.year,
                    LabourPayroll.month >= period_start.month,
                ),
            ),
        )
        .group_by(LabourPayroll.year, LabourPayroll.month)
        .order_by(LabourPayroll.year.desc(), LabourPayroll.month.desc())
        .limit(months)
    )

    result = await db.execute(query)
    rows = result.all()

    month_names = {
        1: "Jan",
        2: "Feb",
        3: "Mar",
        4: "Apr",
        5: "May",
        6: "Jun",
        7: "Jul",
        8: "Aug",
        9: "Sep",
        10: "Oct",
        11: "Nov",
        12: "Dec",
    }

    output = []
    for r in reversed(rows):
        output.append(
            s.PayrollMomentumOut(
                month=r.month,
                year=r.year,
                period_name=month_names.get(r.month, str(r.month)),
                total_wage=r.total_wage or Decimal("0"),
            )
        )
    return output


# ==========================================================
# FIX 3: Replace the ENTIRE get_aggregate_report() function
# with the version below
# ==========================================================


@router.get(
    "/payroll/aggregate-report",
    response_model=list[s.AggregateReportOut],
)
async def get_aggregate_report(
    project_id: int,
    month: int,
    year: int,
    group_by: str = Query("monthly", pattern="^(daily|weekly|monthly)$"),
    current_user: User = Depends(d.require_permission("payroll.view")),
    db: AsyncSession = Depends(get_db_session),
):
    try:
        await assert_project_access(
            db,
            project_id=project_id,
            current_user=current_user,
        )
    except Exception:
        raise NotFoundError("Project not found")

    # ------------------------------------------------------
    # Determine grouping expression
    # ------------------------------------------------------
    if group_by == "daily":
        period_expr = UserAttendance.attendance_date
    elif group_by == "weekly":
        period_expr = extract("week", UserAttendance.attendance_date)
    else:
        period_expr = None

    # ------------------------------------------------------
    # Select columns
    # ------------------------------------------------------
    columns = [
        Labour.id.label("labour_id"),
        Labour.labour_name,
        LabourType.skill_category.label("skill_category"),
        func.coalesce(
            Labour.custom_daily_wage_rate,
            LabourType.default_daily_wage,
        ).label("daily_wage"),
        func.count(
            case(
                (UserAttendance.status == AttendanceStatus.PRESENT, 1),
                else_=None,
            )
        ).label("days_present"),
        func.coalesce(
            func.sum(UserAttendance.overtime_hours),
            Decimal("0"),
        ).label("ot_hours"),
        func.coalesce(
            func.sum(
                (
                    func.coalesce(
                        Labour.custom_daily_wage_rate,
                        LabourType.default_daily_wage,
                    )
                    / Decimal("8")
                )
                * UserAttendance.working_hours
                + (
                    func.coalesce(
                        UserAttendance.overtime_rate,
                        Decimal("0"),
                    )
                    * func.coalesce(
                        UserAttendance.overtime_hours,
                        Decimal("0"),
                    )
                )
            ),
            Decimal("0"),
        ).label("total_wage_earned"),
        Labour.status.label("status"),
    ]

    if period_expr is not None:
        columns.append(period_expr.label("period"))

    # ------------------------------------------------------
    # Query
    # ------------------------------------------------------
    query = (
        select(*columns)
        .join(ProjectMember, ProjectMember.user_id == Labour.user_id)
        .join(LabourType, Labour.labour_type_id == LabourType.id)
        .outerjoin(
            UserAttendance,
            and_(
                UserAttendance.user_id == Labour.user_id,
                UserAttendance.project_id == project_id,
                extract("month", UserAttendance.attendance_date) == month,
                extract("year", UserAttendance.attendance_date) == year,
            ),
        )
        .where(ProjectMember.project_id == project_id)
    )

    group_columns = [
        Labour.id,
        Labour.labour_name,
        LabourType.skill_category,
        Labour.custom_daily_wage_rate,
        LabourType.default_daily_wage,
        Labour.status,
    ]

    if period_expr is not None:
        group_columns.append(period_expr)

    query = query.group_by(*group_columns)

    if period_expr is not None:
        query = query.order_by(period_expr, Labour.labour_name)
    else:
        query = query.order_by(Labour.labour_name)

    result = await db.execute(query)
    rows = result.all()

    return [
        s.AggregateReportOut(
            labour_id=row.labour_id,
            labour_name=row.labour_name,
            skill_category=row.skill_category,
            daily_wage=row.daily_wage,
            days_present=row.days_present or 0,
            ot_hours=row.ot_hours or Decimal("0"),
            total_wage_earned=row.total_wage_earned or Decimal("0"),
            status=(
                row.status.value if hasattr(row.status, "value") else str(row.status)
            ),
        )
        for row in rows
    ]
