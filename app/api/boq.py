from decimal import Decimal
from typing import Optional
from openpyxl import Workbook
from starlette.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
import tempfile
import csv
from fastapi import APIRouter, Depends, Query, UploadFile, File, HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle
from reportlab.lib import colors

from app.cache.redis import (
    bump_cache_version,
    cache_get_json,
    cache_set_json,
    get_cache_version,
)
from app.core.enums import TaskStatus
from app.core.dependencies import (
    get_current_active_user,
    get_request_redis,
    require_permission,
)
from app.db.session import get_db_session
from app.middlewares.rate_limiter import default_rate_limiter_dependency
from app.utils.common import assert_project_access
from app.models.boq import BOQ, BOQAudit, BOQGroup, BOQMaterialEstimate
from app.models.settings import CompanySettings
from app.models.master_data import ActivityType, MaterialMaster, Unit
from app.models.project import Project, Task
from app.models.user import User, UserRole
from app.models.quotation import (
    QuotationMaster,
    QuotationItem,
    QuotationMaterial,
    QuotationStatus,
)
from app.schemas.base import PaginatedResponse, PaginationMeta
from app.schemas.boq import (
    BOQCreate,
    BOQOut,
    BOQUpdate,
    BOQActualsUpdate,
    BOQBulkCreate,
    BOQImportResponse,
    BOQImportError,
    CompositeBOQCreate,
    CompositeBOQResponse,
    CompositeBOQItemOut,
    CompositeBOQUpdate,
    CompositeBOQUpdateResponse,
    BOQMaterialEstimateUpsert,
    BOQMaterialEstimateOut,
    BOQYieldMaterialRow,
    BOQYieldAnalysisOut,
)
from app.utils.helpers import (
    InvalidStateError,
    NotFoundError,
    ValidationError,
    PermissionDeniedError,
    AppError,
)
from app.core.logger import logger
from app.models.boq import BOQAudit

import tempfile
from datetime import datetime
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from openpyxl.formatting.rule import CellIsRule
from openpyxl.worksheet.datavalidation import DataValidation
import openpyxl
from io import BytesIO
from pydantic import ValidationError

from reportlab.lib import colors
from reportlab.lib.pagesizes import landscape, A4
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, PageBreak
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
import os

FONT_NAME = "Helvetica"
FONT_BOLD = "Helvetica-Bold"
if os.path.exists("C:/Windows/Fonts/arial.ttf"):
    pdfmetrics.registerFont(TTFont("Arial", "C:/Windows/Fonts/arial.ttf"))
    FONT_NAME = "Arial"
    FONT_BOLD = "Arial"  # Fallback if bold not found
elif os.path.exists("C:/Windows/Fonts/arialbd.ttf"):
    pdfmetrics.registerFont(TTFont("Arial-Bold", "C:/Windows/Fonts/arialbd.ttf"))
    FONT_BOLD = "Arial-Bold"

from sqlalchemy.orm import selectinload
from app.models.owner import Owner


router = APIRouter(
    prefix="/boq",
    tags=["boq"],
    dependencies=[default_rate_limiter_dependency()],
)

VERSION_KEY = "cache_version:boq"
DASHBOARD_VERSION_KEY = "dashboard_version"


# ------------------ HELPERS ------------------


def calculate_cost(
    quantity: Decimal, unit_cost: Decimal, actual_cost: Decimal = Decimal(0)
):
    total = quantity * unit_cost
    variance = total - actual_cost
    return total, variance


async def assert_project_access_masked(
    db: AsyncSession,
    *,
    project_id: int,
    current_user: User,
) -> Project:
    """Validate project existence, company ownership, and project membership.

    Masks foreign/inaccessible projects as 404 Not Found.
    """
    project = await db.scalar(select(Project).where(Project.id == project_id))
    if not project:
        raise NotFoundError("Project not found")

    is_super = getattr(current_user, "is_super_admin", False) or getattr(current_user, "role", None) in ["Super Admin", "SuperAdmin"]
    if not is_super and current_user.company_id is not None and project.company_id != current_user.company_id:
        raise NotFoundError("Project not found")

    try:
        await assert_project_access(db, project_id=project_id, current_user=current_user)
    except (PermissionDeniedError, NotFoundError):
        raise NotFoundError("Project not found")

    return project


async def _get_boq_or_404(
    db: AsyncSession,
    *,
    boq_id: int,
    current_user: User,
) -> tuple[BOQ, Project]:
    """Resolve BOQ -> Project -> Company ownership chain and verify access.

    Masks foreign/nonexistent resources as 404 Not Found.
    """
    obj = await db.scalar(select(BOQ).where(BOQ.id == boq_id, BOQ.status != "Deleted"))
    if not obj:
        raise NotFoundError("BOQ item not found")

    project = await assert_project_access_masked(db, project_id=obj.project_id, current_user=current_user)
    return obj, project


async def _upsert_boq_material_estimate(
    db: AsyncSession,
    *,
    boq_item: BOQ,
    company_id: Optional[int],
    material_master_id: int,
    quantity_per_unit: Optional[Decimal],
    total_estimated_quantity: Optional[Decimal],
    unit_name: Optional[str],
    estimated_rate: Decimal,
    notes: Optional[str],
) -> BOQMaterialEstimate:
    """Validate MaterialMaster ownership and upsert a per-BOQ-item BOM row."""
    mm = await db.get(MaterialMaster, material_master_id)
    if not mm or not mm.is_active:
        raise NotFoundError(f"Active Material Master {material_master_id} not found")
    if mm.company_id is not None and company_id is not None and mm.company_id != company_id:
        raise PermissionDeniedError("Material Master belongs to a different company")

    boq_qty = Decimal(str(boq_item.quantity or 0))
    if quantity_per_unit is not None and quantity_per_unit > Decimal("0"):
        q_per_unit = Decimal(str(quantity_per_unit)).quantize(Decimal("0.0001"))
        total_est = (
            Decimal(str(total_estimated_quantity)).quantize(Decimal("0.001"))
            if total_estimated_quantity is not None and total_estimated_quantity > Decimal("0")
            else (q_per_unit * boq_qty).quantize(Decimal("0.001"))
        )
    elif total_estimated_quantity is not None and total_estimated_quantity > Decimal("0"):
        total_est = Decimal(str(total_estimated_quantity)).quantize(Decimal("0.001"))
        q_per_unit = (
            (total_est / boq_qty).quantize(Decimal("0.0001"))
            if boq_qty > Decimal("0")
            else Decimal("0.0000")
        )
    else:
        raise AppError(
            status_code=400,
            message="Either quantity_per_unit (> 0) or total_estimated_quantity (> 0) is required for BOM item.",
        )

    resolved_unit = unit_name
    if not resolved_unit and mm.unit_id:
        u = await db.get(Unit, mm.unit_id)
        if u:
            resolved_unit = u.name

    est_rate = Decimal(str(estimated_rate or 0)).quantize(Decimal("0.01"))
    est_amt = (total_est * est_rate).quantize(Decimal("0.01"))

    existing = await db.scalar(
        select(BOQMaterialEstimate).where(
            BOQMaterialEstimate.boq_item_id == boq_item.id,
            BOQMaterialEstimate.material_master_id == material_master_id,
        )
    )
    if existing:
        existing.quantity_per_unit = q_per_unit
        existing.total_estimated_quantity = total_est
        existing.unit = resolved_unit
        existing.estimated_rate = est_rate
        existing.estimated_amount = est_amt
        existing.notes = notes
        return existing

    est = BOQMaterialEstimate(
        boq_item_id=boq_item.id,
        material_master_id=material_master_id,
        quantity_per_unit=q_per_unit,
        total_estimated_quantity=total_est,
        unit=resolved_unit,
        estimated_rate=est_rate,
        estimated_amount=est_amt,
        notes=notes,
    )
    db.add(est)
    return est


def _to_bom_out(est: BOQMaterialEstimate) -> BOQMaterialEstimateOut:
    return BOQMaterialEstimateOut(
        id=est.id,
        boq_item_id=est.boq_item_id,
        material_master_id=est.material_master_id,
        material_name=est.material_master.name if est.material_master else None,
        quantity_per_unit=est.quantity_per_unit,
        total_estimated_quantity=est.total_estimated_quantity,
        unit=est.unit,
        estimated_rate=est.estimated_rate,
        estimated_amount=est.estimated_amount,
        notes=est.notes,
    )


# ------------------ 1. CREATE ------------------


@router.post("", response_model=BOQOut)
async def create_boq(
    payload: BOQCreate,
    current_user: User = Depends(require_permission("boq.create")),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(get_request_redis),
):
    logger.info(f"Creating BOQ project_id={payload.project_id}")

    project = await assert_project_access_masked(db, project_id=payload.project_id, current_user=current_user)

    # Master data validation
    activity = await db.get(ActivityType, payload.activity_type_id)
    if not activity:
        raise NotFoundError("Invalid activity type")

    unit_name = "unit"
    if activity.default_unit_id:
        from app.models.master_data import Unit

        unit_obj = await db.get(Unit, activity.default_unit_id)
        if unit_obj:
            unit_name = unit_obj.name

    try:
        quantity = Decimal(str(payload.quantity))
        unit_cost = Decimal(str(payload.unit_cost))
        total_cost, variance = calculate_cost(quantity, unit_cost)

        group = BOQGroup(
            project_id=payload.project_id,
            name=payload.item_name,
        )
        db.add(group)
        await db.flush()

        obj = BOQ(
            project_id=payload.project_id,
            boq_group_id=group.id,
            version_no=1,
            is_latest=True,
            item_name=payload.item_name,
            category=activity.category or "General",
            description=payload.description,
            quantity=quantity,
            unit=unit_name,
            unit_cost=unit_cost,
            total_cost=total_cost,
            actual_quantity=Decimal(0),
            actual_cost=Decimal(0),
            variance_cost=variance,
            status=payload.status,
            approval_status="Draft",
            activity_type_id=payload.activity_type_id,
        )

        db.add(obj)
        await db.flush()
        res = BOQOut.model_validate(obj)
        await db.commit()

    except Exception:
        await db.rollback()
        logger.exception("BOQ creation failed")
        raise

    if redis:
        try:
            await bump_cache_version(redis, VERSION_KEY)
            await bump_cache_version(redis, DASHBOARD_VERSION_KEY)
        except Exception as exc:
            logger.warning(f"Failed to bump BOQ cache version on create: {exc}")

    logger.info(f"BOQ created id={obj.id} project_id={payload.project_id}")
    return res


# ------------------ COMPOSITE CREATE (BOQ + BOM) ------------------


@router.post("/composite-create", response_model=CompositeBOQResponse)
async def create_composite_boq(
    payload: CompositeBOQCreate,
    current_user: User = Depends(require_permission("boq.create")),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(get_request_redis),
):
    """
    Composite API endpoint that takes a consolidated payload of BOQ work items
    and their estimated required materials (BOM), saving them simultaneously into
    boq_items (for progress & budget tracking) and quotation_materials (for client
    quotation & future work order conversion).
    """
    if not payload.items:
        raise AppError(status_code=400, message="At least one item is required in 'items'")

    # 1. Resolve Project
    project: Optional[Project] = None
    if payload.project_id:
        project = await assert_project_access_masked(db, project_id=payload.project_id, current_user=current_user)
        if payload.project_name and payload.project_name.strip():
            if (project.project_name or "").strip().lower() != payload.project_name.strip().lower():
                raise AppError(
                    status_code=400,
                    message=(
                        f"Project mismatch: project_id {project.id} belongs to '{project.project_name}', "
                        f"which does not match project_name '{payload.project_name.strip()}'."
                    ),
                )
    elif payload.project_name and payload.project_name.strip():
        query = select(Project).where(Project.project_name == payload.project_name.strip())
        is_super = getattr(current_user, "is_super_admin", False) or getattr(current_user, "role", None) in ["Super Admin", "SuperAdmin"]
        if not is_super and current_user.company_id is not None:
            query = query.where(Project.company_id == current_user.company_id)
        project = await db.scalar(query)
        if not project:
            raise NotFoundError(f"Project '{payload.project_name}' not found")
        await assert_project_access_masked(db, project_id=project.id, current_user=current_user)
    else:
        raise AppError(status_code=400, message="Either 'project_id' or 'project_name' must be provided")

    try:
        # 2. Resolve / Create BOQGroup
        group_name = (payload.boq_group_name or "Main BOQ").strip()
        group = await db.scalar(
            select(BOQGroup)
            .where(
                BOQGroup.project_id == project.id,
                BOQGroup.name == group_name,
            )
            .order_by(BOQGroup.id.desc())
        )
        if not group:
            group = BOQGroup(
                project_id=project.id,
                name=group_name,
                current_version=1,
                status="Draft",
            )
            db.add(group)
            await db.flush()

        # 3. Resolve / Create QuotationMaster
        quotation = await db.scalar(
            select(QuotationMaster)
            .where(QuotationMaster.project_id == project.id)
            .order_by(QuotationMaster.id.desc())
        )
        if not quotation:
            from app.api.quotation import generate_quotation_no
            quotation_no = await generate_quotation_no(db)

            owner_name = payload.client_name
            owner_mobile = "9999999999"
            if not owner_name and project.owner_id:
                owner = await db.get(Owner, project.owner_id)
                if owner:
                    owner_name = owner.owner_name
                    owner_mobile = owner.mobile or "9999999999"
            if not owner_name:
                owner_name = "Client"

            quotation = QuotationMaster(
                quotation_no=quotation_no,
                company_id=project.company_id,
                project_id=project.id,
                project_name=project.project_name,
                project_type=str(project.type or "Commercial"),
                client_name=owner_name,
                mobile_number=owner_mobile,
                status=QuotationStatus.DRAFT,
                subtotal=Decimal("0.00"),
                grand_total=Decimal("0.00"),
            )
            db.add(quotation)
            await db.flush()

        # 4. Fetch default ActivityType if items lack activity_type_id
        default_activity = await db.scalar(
            select(ActivityType)
            .where(
                (ActivityType.company_id == project.company_id) | (ActivityType.company_id == None),
                ActivityType.is_active == True,
            )
            .order_by(ActivityType.id.asc())
        )

        created_item_summaries = []
        total_boq_amount = Decimal("0.00")
        total_materials_count = 0

        for item in payload.items:
            item_name = item.resolve_item_name()
            quantity = Decimal(str(item.quantity or 1))
            unit_cost = item.resolve_unit_cost()
            item_total, variance = calculate_cost(quantity, unit_cost)
            total_boq_amount += item_total

            # Resolve activity details
            act_id = item.activity_type_id
            unit = item.unit or "unit"
            category = item.category or "Civil"
            if act_id:
                act_obj = await db.get(ActivityType, act_id)
                if act_obj:
                    category = act_obj.category or category
                    if act_obj.default_unit_id:
                        from app.models.master_data import Unit
                        unit_obj = await db.get(Unit, act_obj.default_unit_id)
                        if unit_obj and not item.unit:
                            unit = unit_obj.name
            elif default_activity:
                act_id = default_activity.id
                if not item.category and default_activity.category:
                    category = default_activity.category
                if not item.unit and default_activity.default_unit:
                    unit = default_activity.default_unit.name

            # Create BOQ item
            boq_item = BOQ(
                project_id=project.id,
                boq_group_id=group.id,
                version_no=group.current_version,
                is_latest=True,
                item_name=item_name,
                category=category,
                description=item.description or item_name,
                quantity=quantity,
                unit=unit,
                unit_cost=unit_cost,
                total_cost=item_total,
                actual_quantity=Decimal("0.000"),
                actual_cost=Decimal("0.00"),
                variance_cost=variance,
                status="Active",
                approval_status="Draft",
                activity_type_id=act_id,
            )
            db.add(boq_item)
            await db.flush()

            # Create corresponding QuotationItem
            q_item = QuotationItem(
                quotation_id=quotation.id,
                item_type=category,
                title=item_name,
                description=item.description or item_name,
                unit=unit,
                quantity=float(quantity),
                rate=unit_cost,
                amount=item_total,
            )
            db.add(q_item)

            # Create QuotationMaterials & per-BOQ BOM estimates
            for mat in item.materials:
                est_qty = float(mat.estimated_qty or 1)
                est_rate = mat.estimated_rate or Decimal("0.00")
                est_amt = Decimal(str(est_qty)) * est_rate

                q_material = QuotationMaterial(
                    quotation_id=quotation.id,
                    material_id=mat.material_id,
                    material_name=mat.material_name,
                    category=mat.category or category,
                    unit=mat.unit or "Nos",
                    estimated_quantity=est_qty,
                    estimated_rate=est_rate,
                    estimated_amount=est_amt,
                    notes=mat.notes or f"Required for {item_name}",
                )
                db.add(q_material)
                total_materials_count += 1

                resolved_mm_id = mat.material_master_id
                if resolved_mm_id is None and mat.material_name:
                    mm_match = await db.scalar(
                        select(MaterialMaster).where(
                            func.lower(MaterialMaster.name) == mat.material_name.strip().lower(),
                            (MaterialMaster.company_id == project.company_id) | (MaterialMaster.company_id == None),
                            MaterialMaster.is_active == True,
                        )
                    )
                    if mm_match:
                        resolved_mm_id = mm_match.id

                if resolved_mm_id is not None:
                    await _upsert_boq_material_estimate(
                        db=db,
                        boq_item=boq_item,
                        company_id=project.company_id,
                        material_master_id=resolved_mm_id,
                        quantity_per_unit=mat.quantity_per_unit,
                        total_estimated_quantity=Decimal(str(est_qty)),
                        unit_name=mat.unit,
                        estimated_rate=est_rate,
                        notes=mat.notes or f"Required for {item_name}",
                    )

            created_item_summaries.append(
                CompositeBOQItemOut(
                    id=boq_item.id,
                    item_name=boq_item.item_name,
                    category=boq_item.category,
                    quantity=float(boq_item.quantity),
                    unit=boq_item.unit,
                    unit_cost=float(boq_item.unit_cost),
                    total_cost=float(boq_item.total_cost),
                    materials_count=len(item.materials),
                )
            )

        # 5. Flush & Recalculate Quotation Totals
        await db.flush()
        await db.refresh(
            quotation,
            attribute_names=["items", "labour_items", "material_items", "extra_charge_items"],
        )
        from app.api.quotation import calculate_quotation_totals
        calculate_quotation_totals(quotation)

        await db.commit()

        if redis:
            try:
                await bump_cache_version(redis, VERSION_KEY)
                await bump_cache_version(redis, DASHBOARD_VERSION_KEY)
            except Exception as exc:
                logger.warning(f"Failed to bump BOQ cache version: {exc}")

        return CompositeBOQResponse(
            status="success",
            message="BOQ items and Material estimates created successfully",
            project_id=project.id,
            project_name=project.project_name,
            boq_group_id=group.id,
            boq_group_name=group.name,
            quotation_id=quotation.id,
            quotation_no=quotation.quotation_no,
            total_estimated_amount=float(total_boq_amount),
            boq_items_count=len(created_item_summaries),
            materials_count=total_materials_count,
            items=created_item_summaries,
        )

    except Exception:
        await db.rollback()
        logger.exception("Composite BOQ creation failed")
        raise


# ------------------ 2. LIST ------------------


@router.get("", response_model=PaginatedResponse[BOQOut])
async def list_boq(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    search: Optional[str] = None,
    status: Optional[str] = None,
    approval_status: Optional[str] = None,
    project_id: Optional[int] = None,
    category: Optional[str] = None,
    version_no: Optional[int] = None,
    current_user: User = Depends(require_permission("boq.view")),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(get_request_redis),
):
    is_super = getattr(current_user, "is_super_admin", False) or getattr(current_user, "role", None) in ["Super Admin", "SuperAdmin"]

    # If project_id is supplied, enforce project membership and mask foreign as 404
    if project_id is not None:
        await assert_project_access_masked(db, project_id=project_id, current_user=current_user)

    version = await get_cache_version(redis, VERSION_KEY)
    tenant_cache_id = current_user.company_id if current_user.company_id is not None else "superadmin"

    cache_key = (
        f"cache:boq:list:{tenant_cache_id}:{version}:{limit}:{offset}:{search}:"
        f"{status}:{project_id}:{category}:{version_no}"
    )

    cached = await cache_get_json(redis, cache_key)
    if cached is not None:
        return PaginatedResponse[BOQOut].model_validate(cached)

    if search:
        logger.info(f"BOQ search query={search}")

    # Exclude soft-deleted BOQs
    query = select(BOQ).join(Project, Project.id == BOQ.project_id).where(BOQ.status != "Deleted")
    count_query = select(func.count()).select_from(BOQ).join(Project, Project.id == BOQ.project_id).where(BOQ.status != "Deleted")

    if not is_super:
        query = query.where(Project.company_id == current_user.company_id)
        count_query = count_query.where(Project.company_id == current_user.company_id)

    if search:
        like = f"%{search}%"
        query = query.where(BOQ.item_name.ilike(like))
        count_query = count_query.where(BOQ.item_name.ilike(like))

    if status:
        query = query.where(BOQ.status == status)
        count_query = count_query.where(BOQ.status == status)

    if approval_status:
        query = query.where(BOQ.approval_status == approval_status)
        count_query = count_query.where(BOQ.approval_status == approval_status)

    if project_id is not None:
        query = query.where(BOQ.project_id == project_id)
        count_query = count_query.where(BOQ.project_id == project_id)

    if category:
        query = query.where(BOQ.category == category)
        count_query = count_query.where(BOQ.category == category)

    if version_no:
        query = query.where(BOQ.version_no == version_no)
        count_query = count_query.where(BOQ.version_no == version_no)
    else:
        query = query.where(BOQ.is_latest == True)
        count_query = count_query.where(BOQ.is_latest == True)

    query = query.order_by(BOQ.id.desc()).limit(limit).offset(offset)

    total = await db.scalar(count_query)
    rows = (await db.execute(query)).scalars().all()

    items = [BOQOut.model_validate(r).model_dump() for r in rows]
    meta = PaginationMeta(total=int(total or 0), limit=limit, offset=offset)

    result = {
        "items": items,
        "meta": meta.model_dump(),
    }

    await cache_set_json(redis, cache_key, result)
    return PaginatedResponse[BOQOut].model_validate(result)


# ------------------ 3. TEMPLATE ------------------


@router.get("/template/excel")
async def download_boq_template(
    current_user: User = Depends(require_permission("boq.view")),
    db: AsyncSession = Depends(get_db_session)
):
    wb = Workbook()
    ws = wb.active
    ws.title = "BOQ Entry"

    headers = ["Item Name", "Description", "Quantity", "Unit Cost", "Activity Type"]
    ws.append(headers)

    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="2C3E50")

    ws.column_dimensions["A"].width = 30
    ws.column_dimensions["B"].width = 40
    ws.column_dimensions["C"].width = 15
    ws.column_dimensions["D"].width = 15
    ws.column_dimensions["E"].width = 25

    # Fetch Activity Types with their Category and Default Unit
    from app.models.master_data import ActivityType
    from sqlalchemy.orm import selectinload
    activities = (await db.execute(
        select(ActivityType)
        .options(selectinload(ActivityType.default_unit))
        .where(ActivityType.is_active == True)
    )).scalars().all()

    # Create Reference Data Sheet
    ws_ref = wb.create_sheet(title="Reference Data")
    ref_headers = ["Activity Type", "Category", "Default Unit"]
    ws_ref.append(ref_headers)
    for col_idx in range(1, len(ref_headers) + 1):
        cell = ws_ref.cell(row=1, column=col_idx)
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="BDC3C7")
        ws_ref.column_dimensions[openpyxl.utils.get_column_letter(col_idx)].width = 25

    if activities:
        for idx, act in enumerate(activities, start=2):
            unit_name = act.default_unit.name if act.default_unit else ""
            ws_ref.cell(row=idx, column=1, value=act.name)
            ws_ref.cell(row=idx, column=2, value=act.category or "")
            ws_ref.cell(row=idx, column=3, value=unit_name)

        # Set Data Validation using the Reference Data sheet
        dv = DataValidation(type="list", formula1=f"='Reference Data'!$A$2:$A${len(activities)+1}", allow_blank=True)
        ws.add_data_validation(dv)
        dv.add("E2:E1000")

    file = tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx")
    await run_in_threadpool(wb.save, file.name)
    return FileResponse(file.name, filename="BOQ_Template.xlsx")


# ------------------ 4. IMPORT ------------------


@router.post("/groups/{group_id}/import/excel", response_model=BOQImportResponse)
async def import_boq_excel(
    group_id: int,
    file: UploadFile = File(...),
    current_user: User = Depends(require_permission("boq.create")),
    db: AsyncSession = Depends(get_db_session)
):
    parent = await db.scalar(
        select(BOQ).where(BOQ.boq_group_id == group_id, BOQ.is_latest == True, BOQ.status != "Deleted")
    )
    if not parent:
        raise NotFoundError("BOQ Group not found")

    await assert_project_access_masked(db, project_id=parent.project_id, current_user=current_user)

    content = await file.read()
    wb = await run_in_threadpool(openpyxl.load_workbook, filename=BytesIO(content), data_only=True)
    ws = wb["BOQ Entry"] if "BOQ Entry" in wb.sheetnames else wb.active

    from app.models.master_data import ActivityType
    activities = (await db.execute(select(ActivityType).where(ActivityType.is_active == True))).scalars().all()

    activity_map = {}
    valid_activity_types = []
    for a in activities:
        activity_map[a.name.strip().lower()] = a.id
        valid_activity_types.append(a.name)

    rows = list(ws.iter_rows(values_only=True))
    if not rows or len(rows) < 2:
        return BOQImportResponse(total_rows=0, valid_rows=0, invalid_rows=0, errors=[], items=[], valid_activity_types=valid_activity_types)

    headers = [str(h).strip().lower() if h else "" for h in rows[0]]

    col_map = {
        "item_name": -1,
        "description": -1,
        "quantity": -1,
        "unit_cost": -1,
        "activity_type": -1
    }

    for idx, h in enumerate(headers):
        if "item name" in h: col_map["item_name"] = idx
        elif "description" in h: col_map["description"] = idx
        elif "quantity" in h: col_map["quantity"] = idx
        elif "unit cost" in h: col_map["unit_cost"] = idx
        elif "activity type" in h: col_map["activity_type"] = idx

    errors = []
    valid_data = []

    for row_idx, row in enumerate(rows[1:], start=2):
        if all(cell is None or str(cell).strip() == "" for cell in row):
            continue

        item_name = str(row[col_map["item_name"]]).strip() if col_map["item_name"] != -1 and row[col_map["item_name"]] is not None else None
        desc = str(row[col_map["description"]]).strip() if col_map["description"] != -1 and row[col_map["description"]] is not None else None
        qty_str = row[col_map["quantity"]] if col_map["quantity"] != -1 and row[col_map["quantity"]] is not None else None
        cost_str = row[col_map["unit_cost"]] if col_map["unit_cost"] != -1 and row[col_map["unit_cost"]] is not None else None
        act_str = str(row[col_map["activity_type"]]).strip() if col_map["activity_type"] != -1 and row[col_map["activity_type"]] is not None else None

        row_errors = []

        act_id = None
        if not act_str:
            row_errors.append("Activity Type is required")
        else:
            clean_act_str = act_str.strip().lower()
            act_id = activity_map.get(clean_act_str)
            if not act_id:
                row_errors.append(f"Activity Type '{act_str}' not found. Please select a valid type from the dropdown.")

        try:
            qty = Decimal(str(qty_str))
            if qty <= 0:
                row_errors.append("Quantity must be greater than 0")
        except:
            row_errors.append("Quantity must be a valid number")
            qty = Decimal("0")

        try:
            cost = Decimal(str(cost_str))
            if cost <= 0:
                row_errors.append("Unit cost must be greater than 0")
        except:
            row_errors.append("Unit cost must be a valid number")
            cost = Decimal("0")

        if not item_name:
            row_errors.append("Item Name is required")

        if row_errors:
            for e in row_errors:
                errors.append(BOQImportError(row=row_idx, message=e))
        else:
            try:
                boq_item = BOQCreate(
                    project_id=parent.project_id,
                    item_name=item_name,
                    description=desc,
                    quantity=qty,
                    unit_cost=cost,
                    activity_type_id=act_id,
                    status="Active"
                )
                valid_data.append(boq_item)
            except ValidationError as ve:
                for err in ve.errors():
                    errors.append(BOQImportError(row=row_idx, message=f"{err['loc'][0]}: {err['msg']}"))

    return BOQImportResponse(
        total_rows=len(valid_data) + len(set([e.row for e in errors])),
        valid_rows=len(valid_data),
        invalid_rows=len(set([e.row for e in errors])),
        errors=errors,
        valid_activity_types=valid_activity_types,
        items=valid_data
    )


# ------------------ 5. GET ------------------


@router.get("/{boq_id}", response_model=BOQOut)
async def get_boq(
    boq_id: int,
    current_user: User = Depends(require_permission("boq.view")),
    db: AsyncSession = Depends(get_db_session),
):
    obj, _ = await _get_boq_or_404(db, boq_id=boq_id, current_user=current_user)
    return BOQOut.model_validate(obj)


# ------------------ 6. UPDATE ------------------


@router.put("/{boq_id}", response_model=BOQOut)
async def update_boq(
    boq_id: int,
    payload: BOQUpdate,
    current_user: User = Depends(require_permission("boq.edit")),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(get_request_redis),
):
    logger.info(f"Updating BOQ id={boq_id}")

    obj, _ = await _get_boq_or_404(db, boq_id=boq_id, current_user=current_user)

    # prevent modifying historical versions
    if not obj.is_latest:
        raise InvalidStateError(
            "Cannot modify old BOQ version. Create a new version first."
        )

    if obj.approval_status == "Approved":
        raise InvalidStateError(
            "Approved BOQ cannot be modified. Create a new version first."
        )

    try:
        data = payload.model_dump(exclude_unset=True)

        if payload.activity_type_id is not None:
            activity = await db.get(ActivityType, payload.activity_type_id)
            if not activity:
                raise NotFoundError("Invalid activity type")

            obj.category = activity.category or obj.category or "General" or obj.category or "General"
            unit_name = "unit"

            if activity.default_unit_id:
                from app.models.master_data import Unit
                unit_obj = await db.get(Unit, activity.default_unit_id)
                if unit_obj:
                    unit_name = unit_obj.name

            obj.unit = unit_name

        for k, v in data.items():
            setattr(obj, k, v)

        quantity = Decimal(str(obj.quantity))
        unit_cost = Decimal(str(obj.unit_cost))

        total_cost, variance = calculate_cost(
            quantity, unit_cost, obj.actual_cost or Decimal(0)
        )

        obj.total_cost = total_cost
        obj.variance_cost = variance

        await db.flush()
        res = BOQOut.model_validate(obj)
        await db.commit()

    except Exception:
        await db.rollback()
        logger.exception(f"BOQ update failed id={boq_id}")
        raise

    if redis:
        try:
            await bump_cache_version(redis, VERSION_KEY)
            await bump_cache_version(redis, DASHBOARD_VERSION_KEY)
        except Exception as exc:
            logger.warning(f"Failed to bump BOQ cache version on update: {exc}")

    logger.info(f"BOQ updated id={boq_id}")
    return res


@router.put("/{boq_id}/composite", response_model=CompositeBOQUpdateResponse)
async def update_composite_boq(
    boq_id: int,
    payload: CompositeBOQUpdate,
    current_user: User = Depends(require_permission("boq.edit")),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(get_request_redis),
):
    """
    Atomically updates a Draft BOQ item along with its per-material BOM estimates.
    When `replace_bom=True` and `materials` is supplied, removes omitted BOM rows
    unless already referenced by active Purchase Orders or Material Issues.
    """
    obj, project = await _get_boq_or_404(db, boq_id=boq_id, current_user=current_user)

    if not obj.is_latest:
        raise InvalidStateError(
            "Cannot modify old BOQ version. Create a new version first."
        )
    if obj.approval_status == "Approved":
        raise InvalidStateError(
            "Approved BOQ cannot be modified. Create a new version first."
        )

    removed_mm_ids: list[int] = []
    try:
        if payload.activity_type_id is not None:
            activity = await db.get(ActivityType, payload.activity_type_id)
            if not activity:
                raise NotFoundError("Invalid activity type")
            obj.activity_type_id = activity.id
            if activity.category and payload.category is None:
                obj.category = activity.category
            if activity.default_unit_id and payload.unit is None:
                unit_obj = await db.get(Unit, activity.default_unit_id)
                if unit_obj:
                    obj.unit = unit_obj.name

        if payload.item_name is not None and payload.item_name.strip():
            obj.item_name = payload.item_name.strip()
        if payload.description is not None:
            obj.description = payload.description
        if payload.category is not None and payload.category.strip():
            obj.category = payload.category.strip()
        if payload.unit is not None and payload.unit.strip():
            obj.unit = payload.unit.strip()
        if payload.quantity is not None:
            obj.quantity = Decimal(str(payload.quantity))

        effective_rate = payload.rate_per_unit if payload.rate_per_unit is not None else payload.unit_cost
        if effective_rate is not None:
            obj.unit_cost = Decimal(str(effective_rate))

        quantity = Decimal(str(obj.quantity or 0))
        unit_cost = Decimal(str(obj.unit_cost or 0))
        total_cost, variance = calculate_cost(quantity, unit_cost, obj.actual_cost or Decimal(0))
        obj.total_cost = total_cost
        obj.variance_cost = variance

        if payload.materials is not None:
            target_mm_ids: set[int] = set()
            for mat in payload.materials:
                resolved_mm_id = mat.material_master_id
                if resolved_mm_id is None and mat.material_name and mat.material_name.strip():
                    mm_match = await db.scalar(
                        select(MaterialMaster).where(
                            func.lower(MaterialMaster.name) == mat.material_name.strip().lower(),
                            (MaterialMaster.company_id == project.company_id) | (MaterialMaster.company_id == None),
                            MaterialMaster.is_active == True,
                        )
                    )
                    if mm_match:
                        resolved_mm_id = mm_match.id

                if resolved_mm_id is None:
                    raise AppError(
                        status_code=400,
                        message=(
                            f"Active Material Master not found for BOM item '{mat.material_name}'. "
                            f"Please provide a valid 'material_master_id'."
                        ),
                    )

                target_mm_ids.add(resolved_mm_id)
                explicit_est_qty = (
                    Decimal(str(mat.estimated_qty))
                    if "estimated_qty" in mat.model_fields_set and mat.estimated_qty is not None
                    else (
                        None
                        if mat.quantity_per_unit is not None and mat.quantity_per_unit > Decimal("0")
                        else Decimal(str(mat.estimated_qty or 1))
                    )
                )
                await _upsert_boq_material_estimate(
                    db=db,
                    boq_item=obj,
                    company_id=project.company_id,
                    material_master_id=resolved_mm_id,
                    quantity_per_unit=mat.quantity_per_unit,
                    total_estimated_quantity=explicit_est_qty,
                    unit_name=mat.unit,
                    estimated_rate=mat.estimated_rate or Decimal("0.00"),
                    notes=mat.notes or f"Required for {obj.item_name}",
                )

            if payload.replace_bom:
                existing_boms = (
                    await db.execute(
                        select(BOQMaterialEstimate).where(BOQMaterialEstimate.boq_item_id == obj.id)
                    )
                ).scalars().all()
                to_remove = [b for b in existing_boms if b.material_master_id not in target_mm_ids]
                if to_remove:
                    from app.models.material import PurchaseOrder
                    from app.models.purchase_order import PurchaseOrderItem
                    from app.models.inventory import MaterialIssue

                    for bom_row in to_remove:
                        mm_id = bom_row.material_master_id
                        in_po = await db.scalar(
                            select(PurchaseOrderItem.id)
                            .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderItem.purchase_order_id)
                            .where(
                                PurchaseOrder.boq_item_id == obj.id,
                                PurchaseOrder.is_deleted == False,
                                PurchaseOrder.status.notin_(["CANCELLED", "REJECTED"]),
                                PurchaseOrderItem.is_deleted == False,
                                PurchaseOrderItem.material_master_id == mm_id,
                            )
                            .limit(1)
                        )
                        if in_po is not None:
                            raise AppError(
                                status_code=400,
                                message=f"Cannot remove BOM material #{mm_id}: already referenced by an active Purchase Order.",
                            )
                        in_issue = await db.scalar(
                            select(MaterialIssue.id)
                            .where(
                                MaterialIssue.boq_item_id == obj.id,
                                MaterialIssue.material_master_id == mm_id,
                                MaterialIssue.status == "ISSUED",
                            )
                            .limit(1)
                        )
                        if in_issue is not None:
                            raise AppError(
                                status_code=400,
                                message=f"Cannot remove BOM material #{mm_id}: already referenced by an issued Material Issue.",
                            )
                        await db.delete(bom_row)
                        removed_mm_ids.append(mm_id)

        await db.flush()
        bom_rows = (
            await db.execute(
                select(BOQMaterialEstimate)
                .options(selectinload(BOQMaterialEstimate.material_master))
                .where(BOQMaterialEstimate.boq_item_id == obj.id)
                .order_by(BOQMaterialEstimate.id.asc())
            )
        ).scalars().all()
        res_boq = BOQOut.model_validate(obj)
        res_boms = [_to_bom_out(r) for r in bom_rows]
        await db.commit()

    except Exception:
        await db.rollback()
        logger.exception(f"Composite BOQ update failed id={boq_id}")
        raise

    if redis:
        try:
            await bump_cache_version(redis, VERSION_KEY)
            await bump_cache_version(redis, DASHBOARD_VERSION_KEY)
        except Exception as exc:
            logger.warning(f"Failed to bump BOQ cache version on composite update: {exc}")

    return CompositeBOQUpdateResponse(
        status="success",
        message="BOQ item and BOM estimates updated successfully",
        boq=res_boq,
        bom_items=res_boms,
        removed_material_master_ids=removed_mm_ids,
    )


# ------------------ 7. DELETE ------------------


@router.delete("/{boq_id}")
async def delete_boq(
    boq_id: int,
    current_user: User = Depends(require_permission("boq.delete")),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(get_request_redis),
):
    logger.info(f"Deleting BOQ id={boq_id}")

    obj, _ = await _get_boq_or_404(db, boq_id=boq_id, current_user=current_user)

    if not obj.is_latest:
        raise InvalidStateError(
            "Cannot modify old BOQ version. Create a new version first."
        )

    if obj.approval_status == "Approved":
        raise InvalidStateError(
            "Approved BOQ cannot be modified. Create a new version first."
        )

    obj.status = "Deleted"
    try:
        await db.flush()
        res = {"message": "BOQ deleted successfully", "boq_id": boq_id}
        await db.commit()
    except Exception:
        await db.rollback()
        logger.exception(f"BOQ delete failed id={boq_id}")
        raise

    if redis:
        try:
            await bump_cache_version(redis, VERSION_KEY)
            await bump_cache_version(redis, DASHBOARD_VERSION_KEY)
        except Exception as exc:
            logger.warning(f"Failed to bump BOQ cache version on delete: {exc}")

    logger.info(f"BOQ soft-deleted id={boq_id}")
    return res


# ------------------ 8. ACTUALS ------------------


@router.post("/{boq_id}/actuals", response_model=BOQOut)
async def update_actuals(
    boq_id: int,
    payload: BOQActualsUpdate,
    redis=Depends(get_request_redis),
    current_user: User = Depends(require_permission("boq.edit")),
    db: AsyncSession = Depends(get_db_session),
):
    logger.info(f"Updating BOQ actuals id={boq_id}")

    obj, _ = await _get_boq_or_404(db, boq_id=boq_id, current_user=current_user)

    # prevent modifying historical versions
    if not obj.is_latest:
        raise InvalidStateError("Cannot modify old BOQ version.")

    if obj.approval_status == "Approved":
        raise InvalidStateError(
            "Approved BOQ cannot be modified. Create a new version first."
        )

    raise HTTPException(
        status_code=403,
        detail="Manual BOQ actuals override is disabled to guarantee financial determinism. Actuals are calculated automatically from usage and expenses."
    )


# ------------------ 9. SUMMARY ------------------


@router.get("/summary/{project_id}")
async def boq_summary(
    project_id: int,
    current_user: User = Depends(require_permission("boq.view")),
    db: AsyncSession = Depends(get_db_session),
):
    await assert_project_access_masked(db, project_id=project_id, current_user=current_user)
    result = await db.execute(
        select(func.count(), func.sum(BOQ.total_cost), func.sum(BOQ.actual_cost)).where(
            BOQ.project_id == project_id, BOQ.is_latest == True, BOQ.status != "Deleted"
        )
    )

    total_items, estimated, actual = result.one()

    return {
        "total_items": total_items or 0,
        "estimated": float(estimated or 0),
        "actual": float(actual or 0),
        "difference": float((estimated or 0) - (actual or 0)),
    }


# ------------------ 10. COMPARISON ------------------


@router.get("/comparison/{project_id}")
async def boq_comparison(
    project_id: int,
    current_user: User = Depends(require_permission("boq.view")),
    db: AsyncSession = Depends(get_db_session),
):
    await assert_project_access_masked(db, project_id=project_id, current_user=current_user)
    rows = (
        (
            await db.execute(
                select(BOQ).where(
                    BOQ.project_id == project_id,
                    BOQ.is_latest == True,
                    BOQ.status != "Deleted",
                )
            )
        )
        .scalars()
        .all()
    )

    return [
        {
            "item_name": r.item_name,
            "estimated": float(r.total_cost),
            "actual": float(r.actual_cost),
            "variance": float(r.variance_cost),
        }
        for r in rows
    ]


# ------------------ 11. REPORT ------------------


@router.get("/{boq_id}/report")
async def boq_report(
    boq_id: int,
    current_user: User = Depends(require_permission("boq.view")),
    db: AsyncSession = Depends(get_db_session),
):
    base, _ = await _get_boq_or_404(db, boq_id=boq_id, current_user=current_user)

    rows = (
        (
            await db.execute(
                select(BOQ)
                .where(
                    BOQ.boq_group_id == base.boq_group_id,
                    BOQ.version_no == base.version_no,
                    BOQ.status != "Deleted",
                )
                .order_by(BOQ.id.asc())
            )
        )
        .scalars()
        .all()
    )

    total_estimated = sum(float(r.total_cost) for r in rows)
    total_actual = sum(float(r.actual_cost) for r in rows)

    return {
        "total_items": len(rows),
        "estimated": total_estimated,
        "actual": total_actual,
        "difference": total_estimated - total_actual,
    }


# ------------------ 12. ALERTS ------------------


@router.get("/{boq_id}/alerts")
async def boq_alerts(
    boq_id: int,
    current_user: User = Depends(require_permission("boq.view")),
    db: AsyncSession = Depends(get_db_session),
):
    base, _ = await _get_boq_or_404(db, boq_id=boq_id, current_user=current_user)

    rows = (
        (
            await db.execute(
                select(BOQ)
                .where(
                    BOQ.boq_group_id == base.boq_group_id,
                    BOQ.version_no == base.version_no,
                    BOQ.status != "Deleted",
                )
                .order_by(BOQ.id.asc())
            )
        )
        .scalars()
        .all()
    )

    alerts = []
    for r in rows:
        if r.actual_cost > r.total_cost:
            alerts.append(
                {
                    "item": r.item_name,
                    "message": "Cost exceeded estimate",
                }
            )

    return {"alerts": alerts}


# ------------------ 13. VERSIONS ------------------


@router.get("/{boq_id}/versions")
async def get_versions(
    boq_id: int,
    current_user: User = Depends(require_permission("boq.view")),
    db: AsyncSession = Depends(get_db_session),
):
    base, _ = await _get_boq_or_404(db, boq_id=boq_id, current_user=current_user)

    result = await db.execute(
        select(BOQ.version_no)
        .where(
            BOQ.boq_group_id == base.boq_group_id,
            BOQ.status != "Deleted",
        )
        .distinct()
        .order_by(BOQ.version_no.desc())
    )

    return {"versions": [v[0] for v in result.fetchall()]}


# ------------------ 14. PROJECT BOQ ------------------


@router.get("/project/{project_id}", response_model=list[BOQOut])
async def get_boq_by_project(
    project_id: int,
    current_user: User = Depends(require_permission("boq.view")),
    db: AsyncSession = Depends(get_db_session),
):
    await assert_project_access_masked(db, project_id=project_id, current_user=current_user)
    rows = (
        (
            await db.execute(
                select(BOQ)
                .where(
                    BOQ.project_id == project_id,
                    BOQ.is_latest == True,
                    BOQ.status != "Deleted",
                )
                .order_by(BOQ.id.asc())
            )
        )
        .scalars()
        .all()
    )

    return [BOQOut.model_validate(r) for r in rows]


# ------------------ 15. ADD ITEM ------------------


@router.post("/groups/{group_id}/items", response_model=BOQOut)
async def add_item(
    group_id: int,
    payload: BOQCreate,
    current_user: User = Depends(require_permission("boq.create")),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(get_request_redis),
):
    parent = await db.scalar(
        select(BOQ)
        .where(
            BOQ.boq_group_id == group_id,
            BOQ.is_latest == True,
            BOQ.status != "Deleted",
        )
        .order_by(BOQ.id.asc())
    )

    if not parent:
        raise NotFoundError("BOQ not found")

    await assert_project_access_masked(db, project_id=parent.project_id, current_user=current_user)

    # prevent modifying old versions
    if not parent.is_latest:
        raise InvalidStateError(
            "Cannot modify old BOQ version. Create a new version first."
        )

    if parent.approval_status == "Approved":
        raise InvalidStateError(
            "Approved BOQ cannot be modified. Create a new version first."
        )

    activity = await db.get(ActivityType, payload.activity_type_id)
    if not activity:
        raise NotFoundError("Invalid activity type")

    unit_name = "unit"
    if activity.default_unit_id:
        from app.models.master_data import Unit
        unit_obj = await db.get(Unit, activity.default_unit_id)
        if unit_obj:
            unit_name = unit_obj.name

    quantity = Decimal(str(payload.quantity))
    unit_cost = Decimal(str(payload.unit_cost))
    total_cost, variance = calculate_cost(quantity, unit_cost)

    # Force project_id to parent.project_id to prevent cross-project injection
    obj = BOQ(
        project_id=parent.project_id,
        boq_group_id=parent.boq_group_id,
        version_no=parent.version_no,
        is_latest=True,
        item_name=payload.item_name,
        category=activity.category or "General",
        description=payload.description,
        quantity=quantity,
        unit=unit_name,
        unit_cost=unit_cost,
        total_cost=total_cost,
        variance_cost=variance,
        status=payload.status,
        approval_status="Draft",
        activity_type_id=payload.activity_type_id,
    )

    db.add(obj)
    try:
        await db.flush()
        res = BOQOut.model_validate(obj)
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    if redis:
        try:
            await bump_cache_version(redis, VERSION_KEY)
            await bump_cache_version(redis, DASHBOARD_VERSION_KEY)
        except Exception as exc:
            logger.warning(f"Failed to bump BOQ cache version on add item: {exc}")

    return res


# ------------------ 16. GET ITEMS ------------------


@router.get("/groups/{group_id}/items", response_model=list[BOQOut])
async def get_items(
    group_id: int,
    current_user: User = Depends(require_permission("boq.view")),
    db: AsyncSession = Depends(get_db_session),
):
    base = await db.scalar(
        select(BOQ).where(
            BOQ.boq_group_id == group_id,
            BOQ.is_latest == True,
            BOQ.status != "Deleted",
        )
    )

    if not base:
        raise NotFoundError("BOQ not found")

    await assert_project_access_masked(db, project_id=base.project_id, current_user=current_user)

    rows = (
        (
            await db.execute(
                select(BOQ)
                .where(
                    BOQ.boq_group_id == base.boq_group_id,
                    BOQ.version_no == base.version_no,
                    BOQ.status != "Deleted",
                )
                .order_by(BOQ.id.asc())
            )
        )
        .scalars()
        .all()
    )

    return [BOQOut.model_validate(r) for r in rows]


# ------------------ 17. UPDATE ITEM ------------------


@router.put("/items/{item_id}", response_model=BOQOut)
async def update_item(
    item_id: int,
    payload: BOQUpdate,
    current_user: User = Depends(require_permission("boq.edit")),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(get_request_redis),
):
    obj, _ = await _get_boq_or_404(db, boq_id=item_id, current_user=current_user)

    # prevent modifying historical versions
    if not obj.is_latest:
        raise InvalidStateError(
            "Cannot modify old BOQ version. Create a new version first."
        )

    if obj.approval_status == "Approved":
        raise InvalidStateError(
            "Approved BOQ cannot be modified. Create a new version first."
        )

    data = payload.model_dump(exclude_unset=True)

    if payload.activity_type_id is not None:
        activity = await db.get(ActivityType, payload.activity_type_id)
        if not activity:
            raise NotFoundError("Invalid activity type")

        obj.category = activity.category or obj.category or "General"
        unit_name = "unit"

        if activity.default_unit_id:
            from app.models.master_data import Unit
            unit_obj = await db.get(Unit, activity.default_unit_id)
            if unit_obj:
                unit_name = unit_obj.name

        obj.unit = unit_name

    for k, v in data.items():
        setattr(obj, k, v)

    quantity = Decimal(str(obj.quantity))
    unit_cost = Decimal(str(obj.unit_cost))

    total, variance = calculate_cost(quantity, unit_cost, obj.actual_cost or Decimal(0))
    obj.total_cost = total
    obj.variance_cost = variance

    try:
        await db.flush()
        res = BOQOut.model_validate(obj)
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    if redis:
        try:
            await bump_cache_version(redis, VERSION_KEY)
            await bump_cache_version(redis, DASHBOARD_VERSION_KEY)
        except Exception as exc:
            logger.warning(f"Failed to bump BOQ cache version on update item: {exc}")

    return res


# ------------------ 18. BULK ADD ITEMS ------------------


@router.post("/groups/{group_id}/items/bulk")
async def bulk_add_items(
    group_id: int,
    payload: BOQBulkCreate,
    current_user: User = Depends(require_permission("boq.create")),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(get_request_redis),
):
    parent = await db.scalar(
        select(BOQ)
        .where(
            BOQ.boq_group_id == group_id,
            BOQ.is_latest == True,
            BOQ.status != "Deleted",
        )
        .order_by(BOQ.id.asc())
    )

    if not parent:
        raise NotFoundError("BOQ not found")

    await assert_project_access_masked(db, project_id=parent.project_id, current_user=current_user)

    if not parent.is_latest:
        raise InvalidStateError(
            "Cannot modify old BOQ version. Create a new version first."
        )

    if parent.approval_status == "Approved":
        raise InvalidStateError(
            "Approved BOQ cannot be modified. Create a new version first."
        )

    created_items = []

    try:
        for item in payload.items:
            activity = await db.get(ActivityType, item.activity_type_id)
            if not activity:
                raise NotFoundError("Invalid activity type")

            unit_name = "unit"
            if activity.default_unit_id:
                from app.models.master_data import Unit
                unit_obj = await db.get(Unit, activity.default_unit_id)
                if unit_obj:
                    unit_name = unit_obj.name

            quantity = Decimal(str(item.quantity))
            unit_cost = Decimal(str(item.unit_cost))
            total_cost, variance = calculate_cost(quantity, unit_cost)

            # Force project_id to parent.project_id to prevent injection
            obj = BOQ(
                project_id=parent.project_id,
                boq_group_id=parent.boq_group_id,
                version_no=parent.version_no,
                is_latest=True,
                item_name=item.item_name,
                category=activity.category or "General",
                description=item.description,
                quantity=quantity,
                unit=unit_name,
                unit_cost=unit_cost,
                total_cost=total_cost,
                actual_quantity=Decimal("0"),
                actual_cost=Decimal("0"),
                variance_cost=variance,
                is_completed=False,
                status=item.status,
                approval_status="Draft",
                activity_type_id=item.activity_type_id,
            )

            db.add(obj)
            created_items.append(obj)

        await db.flush()
        res = {
            "message": f"{len(created_items)} items created",
            "items": [
                BOQOut.model_validate(item)
                for item in created_items
            ],
        }
        await db.commit()

    except Exception:
        await db.rollback()
        raise

    if redis:
        try:
            await bump_cache_version(redis, VERSION_KEY)
            await bump_cache_version(redis, DASHBOARD_VERSION_KEY)
        except Exception as exc:
            logger.warning(f"Failed to bump BOQ cache version on bulk add items: {exc}")

    return res


# ------------------ 19. DELETE ITEM ------------------


@router.delete("/items/{item_id}")
async def delete_item(
    item_id: int,
    current_user: User = Depends(require_permission("boq.delete")),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(get_request_redis),
):
    obj, _ = await _get_boq_or_404(db, boq_id=item_id, current_user=current_user)

    # prevent deleting historical versions
    if not obj.is_latest:
        raise InvalidStateError(
            "Cannot modify old BOQ version. Create a new version first."
        )

    if obj.approval_status == "Approved":
        raise InvalidStateError(
            "Approved BOQ cannot be modified. Create a new version first."
        )

    obj.status = "Deleted"
    try:
        await db.flush()
        res = {"message": "BOQ deleted successfully", "item_id": item_id}
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    if redis:
        try:
            await bump_cache_version(redis, VERSION_KEY)
            await bump_cache_version(redis, DASHBOARD_VERSION_KEY)
        except Exception as exc:
            logger.warning(f"Failed to bump BOQ cache version on delete item: {exc}")

    return res


# ------------------ 20. CREATE VERSION ------------------


@router.post("/groups/{group_id}/versions")
async def create_version(
    group_id: int,
    current_user: User = Depends(require_permission("boq.create")),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(get_request_redis),
):
    base = await db.scalar(
        select(BOQ).where(
            BOQ.boq_group_id == group_id,
            BOQ.is_latest == True,
            BOQ.status != "Deleted",
        )
    )

    if not base:
        raise NotFoundError("BOQ not found")

    await assert_project_access_masked(db, project_id=base.project_id, current_user=current_user)

    if base.approval_status != "Approved":
        raise InvalidStateError(
            "Only approved BOQ versions can create a new version."
        )

    group = await db.get(BOQGroup, base.boq_group_id)
    if not group:
        raise NotFoundError("BOQ group not found")

    new_version = group.current_version + 1
    group.current_version = new_version
    group.name = base.item_name

    await db.execute(
        update(BOQ)
        .where(
            BOQ.boq_group_id == base.boq_group_id,
            BOQ.version_no == base.version_no,
            BOQ.is_latest == True,
        )
        .values(is_latest=False)
    )

    rows = (
        (
            await db.execute(
                select(BOQ)
                .where(
                    BOQ.boq_group_id == base.boq_group_id,
                    BOQ.version_no == base.version_no,
                    BOQ.status != "Deleted",
                )
                .order_by(BOQ.id.asc())
            )
        )
        .scalars()
        .all()
    )

    for r in rows:
        db.add(
            BOQ(
                project_id=r.project_id,
                boq_group_id=base.boq_group_id,
                version_no=new_version,
                is_latest=True,
                item_name=r.item_name,
                category=r.category,
                description=r.description,
                quantity=r.quantity,
                unit=r.unit,
                unit_cost=r.unit_cost,
                total_cost=r.total_cost,
                actual_quantity=Decimal(0),
                actual_cost=Decimal(0),
                variance_cost=Decimal(0),
                status="Active",
                approval_status="Draft",
                activity_type_id=r.activity_type_id,
            )
        )
    try:
        await db.flush()
        res = {
            "message": "Version created successfully",
            "version": new_version,
            "boq_group_id": base.boq_group_id,
        }
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    if redis:
        try:
            await bump_cache_version(redis, VERSION_KEY)
            await bump_cache_version(redis, DASHBOARD_VERSION_KEY)
        except Exception as exc:
            logger.warning(f"Failed to bump BOQ cache version on create version: {exc}")

    return res


# ------------------ 21. EXPORT JSON ------------------


@router.get("/{boq_id}/export/json")
async def export_boq_json(
    boq_id: int,
    current_user: User = Depends(require_permission("boq.export")),
    db: AsyncSession = Depends(get_db_session),
):
    base, _ = await _get_boq_or_404(db, boq_id=boq_id, current_user=current_user)

    rows = (
        (
            await db.execute(
                select(BOQ)
                .where(
                    BOQ.boq_group_id == base.boq_group_id,
                    BOQ.version_no == base.version_no,
                    BOQ.status != "Deleted",
                )
                .order_by(BOQ.id.asc())
            )
        )
        .scalars()
        .all()
    )

    return [BOQOut.model_validate(r).model_dump() for r in rows]


# ------------------ 22. EXPORT EXCEL ------------------


@router.get("/{boq_id}/export/excel")
async def export_boq_excel(
    boq_id: int,
    current_user: User = Depends(require_permission("boq.export")),
    db: AsyncSession = Depends(get_db_session),
):
    base, _ = await _get_boq_or_404(db, boq_id=boq_id, current_user=current_user)

    project = await db.scalar(select(Project).options(selectinload(Project.owner)).where(Project.id == base.project_id))
    if not project:
        raise NotFoundError("Project not found")

    rows = (await db.execute(select(BOQ).where(BOQ.boq_group_id == base.boq_group_id, BOQ.version_no == base.version_no, BOQ.status != "Deleted").order_by(BOQ.id.asc()))).scalars().all()
    if not rows:
        raise NotFoundError("No BOQ data found")

    # Scope company settings to project.company_id to prevent cross-tenant branding leak
    company_settings = await db.scalar(select(CompanySettings).where(CompanySettings.company_id == project.company_id))
    company_name = company_settings.company_name if company_settings and company_settings.company_name else "Construction Company"

    file_path = await _generate_boq_excel(base, list(rows), project, current_user, company_name)
    return FileResponse(file_path, filename=f"BOQ_{project.business_id}_v{base.version_no}.xlsx")


# ------------------ 23. EXPORT PDF ------------------


@router.get("/{boq_id}/export/pdf")
async def export_boq_pdf(
    boq_id: int,
    current_user: User = Depends(require_permission("boq.export")),
    db: AsyncSession = Depends(get_db_session),
):
    base, _ = await _get_boq_or_404(db, boq_id=boq_id, current_user=current_user)

    project = await db.scalar(select(Project).options(selectinload(Project.owner)).where(Project.id == base.project_id))
    if not project:
        raise NotFoundError("Project not found")

    rows = (await db.execute(select(BOQ).where(BOQ.boq_group_id == base.boq_group_id, BOQ.version_no == base.version_no, BOQ.status != "Deleted").order_by(BOQ.id.asc()))).scalars().all()
    if not rows:
        raise NotFoundError("No BOQ data found")

    # Scope company settings to project.company_id to prevent cross-tenant branding leak
    company_settings = await db.scalar(select(CompanySettings).where(CompanySettings.company_id == project.company_id))
    company_name = company_settings.company_name if company_settings and company_settings.company_name else "Construction Company"

    file_path = await run_in_threadpool(_generate_boq_pdf, base, list(rows), project, current_user, company_name)
    return FileResponse(file_path, filename=f"BOQ_{project.business_id}_v{base.version_no}.pdf")


# ------------------ 24. OPTIMIZE ------------------


@router.get("/{boq_id}/optimize")
async def boq_optimize(
    boq_id: int,
    current_user: User = Depends(require_permission("boq.view")),
    db: AsyncSession = Depends(get_db_session),
):
    base, _ = await _get_boq_or_404(db, boq_id=boq_id, current_user=current_user)

    rows = (
        (
            await db.execute(
                select(BOQ)
                .where(
                    BOQ.boq_group_id == base.boq_group_id,
                    BOQ.version_no == base.version_no,
                    BOQ.status != "Deleted",
                )
                .order_by(BOQ.id.asc())
            )
        )
        .scalars()
        .all()
    )

    suggestions = []
    for r in rows:
        if r.actual_cost > r.total_cost:
            suggestions.append(
                {
                    "item": r.item_name,
                    "suggestion": "Reduce cost or renegotiate vendor",
                    "over_budget_by": float(r.actual_cost - r.total_cost),
                }
            )

    return {"suggestions": suggestions}


# ------------------ 25. AUDIT LOGS ------------------


@router.get("/{boq_id}/logs")
async def boq_logs(
    boq_id: int,
    current_user: User = Depends(require_permission("boq.view")),
    db: AsyncSession = Depends(get_db_session),
):
    base, _ = await _get_boq_or_404(db, boq_id=boq_id, current_user=current_user)

    rows = (
        (
            await db.execute(
                select(BOQAudit)
                .where(BOQAudit.boq_id == base.id)
                .order_by(BOQAudit.id.desc())
            )
        )
        .scalars()
        .all()
    )

    return [
        {
            "action": r.action,
            "message": r.message,
            "user_id": r.user_id,
            "timestamp": r.created_at,
            "changes": r.changes,
        }
        for r in rows
    ]


# ------------------ 26. AUDIT LOGS CSV EXPORT ------------------


@router.get("/{boq_id}/logs/export/csv")
async def export_boq_logs_csv(
    boq_id: int,
    current_user: User = Depends(require_permission("boq.export")),
    db: AsyncSession = Depends(get_db_session),
):
    base, _ = await _get_boq_or_404(db, boq_id=boq_id, current_user=current_user)

    rows = (
        (
            await db.execute(
                select(BOQAudit)
                .where(BOQAudit.boq_id == base.id)
                .order_by(BOQAudit.id.desc())
            )
        )
        .scalars()
        .all()
    )

    if not rows:
        raise NotFoundError("No audit logs found for this BOQ")

    file = tempfile.NamedTemporaryFile(
        delete=False, suffix=".csv", mode="w", newline="", encoding="utf-8"
    )
    file_path = file.name

    writer = csv.writer(file)
    writer.writerow(["ID", "Action", "Message", "User ID", "Timestamp", "Changes"])

    for r in rows:
        writer.writerow(
            [
                r.id,
                r.action,
                r.message,
                r.user_id,
                r.created_at.strftime("%Y-%m-%d %H:%M:%S") if r.created_at else "",
                str(r.changes) if r.changes else "",
            ]
        )

    file.close()
    return FileResponse(
        file_path, filename=f"boq_audit_logs_{boq_id}.csv", media_type="text/csv"
    )


# ------------------ 27. TASK GENERATION ------------------


@router.post("/{boq_id}/generate-tasks")
async def generate_tasks_from_boq(
    boq_id: int,
    milestone_id: Optional[int] = None,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_permission("tasks.create")),
    redis=Depends(get_request_redis),
):
    boq, _ = await _get_boq_or_404(db, boq_id=boq_id, current_user=current_user)

    # prevent task generation from historical versions
    if not boq.is_latest:
        raise InvalidStateError("Cannot generate task from old BOQ version.")

    if boq.approval_status != "Approved":
        raise InvalidStateError("BOQ must be approved before generating tasks.")

    # prevent duplicate task generation
    existing_task = await db.scalar(select(Task).where(Task.boq_id == boq.id))
    if existing_task:
        return {
            "message": "Task already exists for this BOQ",
            "task_id": existing_task.id,
        }

    if milestone_id:
        from app.models.project import Milestone

        milestone = await db.scalar(
            select(Milestone).where(Milestone.id == milestone_id)
        )
        if not milestone:
            raise NotFoundError("Milestone not found")
        if milestone.project_id != boq.project_id:
            raise ValidationError(
                "Milestone does not belong to the same project as the BOQ"
            )

    task = Task(
        project_id=boq.project_id,
        boq_id=boq.id,
        milestone_id=milestone_id,
        activity_type_id=boq.activity_type_id,
        title=boq.item_name,
        description=boq.description,
        priority=1,
        status=TaskStatus.PLANNED,
        created_by_user_id=current_user.id,
        completion_percentage=0,
    )

    db.add(task)
    try:
        await db.flush()
        await db.refresh(task)
        res = {
            "message": "Task created from BOQ",
            "task_id": task.id,
            "milestone_id": milestone_id,
        }
        await db.commit()
    except Exception:
        await db.rollback()
        raise

    if redis:
        try:
            await bump_cache_version(redis, VERSION_KEY)
            await bump_cache_version(redis, DASHBOARD_VERSION_KEY)
        except Exception as exc:
            logger.warning(f"Failed to bump BOQ cache version on generate tasks: {exc}")

    return res


# ==============================================================================
# BOQ BILL OF MATERIALS (BOM) & YIELD ANALYSIS (GAP 5)
# ==============================================================================


@router.post("/{boq_id}/bom", response_model=list[BOQMaterialEstimateOut])
async def upsert_boq_bom(
    boq_id: int,
    payload: BOQMaterialEstimateUpsert,
    current_user: User = Depends(require_permission("boq.edit")),
    db: AsyncSession = Depends(get_db_session),
):
    """Add or update per-material BOM / Rate Analysis requirements for a BOQ item."""
    boq, project = await _get_boq_or_404(db, boq_id=boq_id, current_user=current_user)
    if not payload.items:
        raise AppError(status_code=400, message="At least one BOM material item is required")

    saved = []
    for item in payload.items:
        est = await _upsert_boq_material_estimate(
            db=db,
            boq_item=boq,
            company_id=project.company_id,
            material_master_id=item.material_master_id,
            quantity_per_unit=item.quantity_per_unit,
            total_estimated_quantity=item.total_estimated_quantity,
            unit_name=item.unit,
            estimated_rate=item.estimated_rate,
            notes=item.notes,
        )
        saved.append(est)

    await db.commit()
    for est in saved:
        await db.refresh(est)
    return [_to_bom_out(est) for est in saved]


@router.get("/{boq_id}/bom", response_model=list[BOQMaterialEstimateOut])
async def get_boq_bom(
    boq_id: int,
    current_user: User = Depends(require_permission("boq.view")),
    db: AsyncSession = Depends(get_db_session),
):
    """List BOM material estimates configured for a BOQ item."""
    await _get_boq_or_404(db, boq_id=boq_id, current_user=current_user)
    rows = (
        await db.execute(
            select(BOQMaterialEstimate)
            .where(BOQMaterialEstimate.boq_item_id == boq_id)
            .order_by(BOQMaterialEstimate.id.asc())
        )
    ).scalars().all()
    return [_to_bom_out(r) for r in rows]


@router.get("/{boq_id}/yield-analysis", response_model=BOQYieldAnalysisOut)
async def get_boq_yield_analysis(
    boq_id: int,
    current_user: User = Depends(require_permission("boq.view")),
    db: AsyncSession = Depends(get_db_session),
):
    """
    Standard vs Actual Material Consumption (Yield / Wastage Analysis) for a BOQ item.
    Compares theoretical consumption (based on BOM rate analysis x completed work quantity)
    against actual site outward issues (MIN).
    """
    from app.models.inventory import MaterialIssue
    from app.models.material import PurchaseOrder
    from app.models.purchase_order import PurchaseOrderItem
    from app.models.work_order import WorkOrder
    from app.models.project import WorkActivity

    boq, _ = await _get_boq_or_404(db, boq_id=boq_id, current_user=current_user)

    wo_completed = await db.scalar(
        select(func.coalesce(func.sum(WorkOrder.completed_quantity), Decimal("0.000"))).where(
            WorkOrder.boq_id == boq_id
        )
    ) or Decimal("0.000")
    act_completed = await db.scalar(
        select(func.coalesce(func.sum(WorkActivity.total_completed), Decimal("0.000"))).where(
            WorkActivity.boq_item_id == boq_id
        )
    ) or Decimal("0.000")
    work_completed_qty = max(Decimal(str(wo_completed)), Decimal(str(act_completed)))

    boq_qty = Decimal(str(boq.quantity or 0))
    completion_pct = (
        ((work_completed_qty / boq_qty) * Decimal("100.00")).quantize(Decimal("0.01"))
        if boq_qty > Decimal("0")
        else Decimal("0.00")
    )

    bom_rows = (
        await db.execute(
            select(BOQMaterialEstimate)
            .where(BOQMaterialEstimate.boq_item_id == boq_id)
            .order_by(BOQMaterialEstimate.id.asc())
        )
    ).scalars().all()

    issued_rows = (
        await db.execute(
            select(
                MaterialIssue.material_master_id,
                func.coalesce(func.sum(MaterialIssue.quantity), Decimal("0.000")),
            )
            .where(
                MaterialIssue.boq_item_id == boq_id,
                MaterialIssue.status == "ISSUED",
            )
            .group_by(MaterialIssue.material_master_id)
        )
    ).all()
    returned_rows = (
        await db.execute(
            select(
                MaterialIssue.material_master_id,
                func.coalesce(func.sum(MaterialIssue.quantity), Decimal("0.000")),
            )
            .where(
                MaterialIssue.boq_item_id == boq_id,
                MaterialIssue.status == "RETURNED",
            )
            .group_by(MaterialIssue.material_master_id)
        )
    ).all()
    returned_by_master = {mm_id: Decimal(str(qty)) for mm_id, qty in returned_rows}
    issued_by_master = {
        mm_id: max(Decimal("0.000"), Decimal(str(qty)) - returned_by_master.get(mm_id, Decimal("0.000")))
        for mm_id, qty in issued_rows
    }

    po_rows = (
        await db.execute(
            select(
                PurchaseOrderItem.material_master_id,
                func.coalesce(func.sum(PurchaseOrderItem.quantity), Decimal("0.000")),
            )
            .join(PurchaseOrder, PurchaseOrderItem.purchase_order_id == PurchaseOrder.id)
            .where(
                PurchaseOrder.boq_item_id == boq_id,
                PurchaseOrder.status.notin_(["CANCELLED", "REJECTED"]),
                PurchaseOrder.is_deleted == False,
                PurchaseOrderItem.is_deleted == False,
            )
            .group_by(PurchaseOrderItem.material_master_id)
        )
    ).all()
    po_by_master = {mm_id: Decimal(str(qty)) for mm_id, qty in po_rows if mm_id is not None}

    material_analysis: list[BOQYieldMaterialRow] = []
    bom_master_ids = set()

    for est in bom_rows:
        bom_master_ids.add(est.material_master_id)
        q_per_unit = Decimal(str(est.quantity_per_unit or 0))
        total_bom = Decimal(str(est.total_estimated_quantity or 0))

        if q_per_unit > Decimal("0"):
            theoretical_qty = (work_completed_qty * q_per_unit).quantize(Decimal("0.001"))
        elif boq_qty > Decimal("0"):
            theoretical_qty = ((work_completed_qty / boq_qty) * total_bom).quantize(Decimal("0.001"))
        else:
            theoretical_qty = Decimal("0.000")

        actual_issued = issued_by_master.get(est.material_master_id, Decimal("0.000")).quantize(Decimal("0.001"))
        po_ordered = po_by_master.get(est.material_master_id, Decimal("0.000")).quantize(Decimal("0.001"))
        variance = (actual_issued - theoretical_qty).quantize(Decimal("0.001"))
        row_status = "EXCESS_CONSUMPTION" if variance > Decimal("0.000") else "WITHIN_LIMIT"

        material_analysis.append(
            BOQYieldMaterialRow(
                material_master_id=est.material_master_id,
                material_name=est.material_master.name if est.material_master else f"Material #{est.material_master_id}",
                unit=est.unit,
                quantity_per_unit=q_per_unit,
                total_bom_quantity=total_bom,
                theoretical_expected_quantity=theoretical_qty,
                actual_issued_quantity=actual_issued,
                total_po_ordered_quantity=po_ordered,
                variance_quantity=variance,
                status=row_status,
            )
        )

    unbudgeted = []
    for mm_id, qty in issued_by_master.items():
        if mm_id not in bom_master_ids:
            mm = await db.get(MaterialMaster, mm_id)
            unbudgeted.append(
                {
                    "material_master_id": mm_id,
                    "material_name": mm.name if mm else f"Material #{mm_id}",
                    "actual_issued_quantity": float(qty),
                }
            )

    return BOQYieldAnalysisOut(
        boq_item_id=boq.id,
        item_name=boq.item_name,
        boq_planned_quantity=boq_qty,
        work_completed_quantity=work_completed_qty,
        completion_percentage=completion_pct,
        materials=material_analysis,
        unbudgeted_issues=unbudgeted,
    )


# ==============================================================================
# ENTERPRISE BOQ EXCEL EXPORT
# ==============================================================================
async def _generate_boq_excel(base: BOQ, rows: list[BOQ], project: Project, user: User, company_name: str) -> str:
    wb = Workbook()

    # ---------------------------------------------------------
    # SHEET 1: PROJECT SUMMARY
    # ---------------------------------------------------------
    ws_summary = wb.active
    ws_summary.title = "Project Summary"

    # Styling
    header_font = Font(bold=True, size=14, color="FFFFFF")
    header_fill = PatternFill(start_color="2C3E50", end_color="2C3E50", fill_type="solid")
    bold_font = Font(bold=True)

    ws_summary.append(["ENTERPRISE BOQ EXPORT"])
    ws_summary["A1"].font = Font(bold=True, size=18)
    ws_summary.append([])

    info_data = [
        ["Company Name", company_name],
        ["Project Name", project.project_name],
        ["Project Code", project.business_id],
        ["Owner Name", project.owner.owner_name if project.owner else "N/A"],
        ["Site Address", project.site_address or "N/A"],
        ["BOQ Version", f"v{base.version_no}"],
        ["Approval Status", base.approval_status],
        ["Generated Date", datetime.utcnow().strftime("%Y-%m-%d %H:%M")],
        ["Generated By", user.full_name]
    ]

    for r in info_data:
        ws_summary.append(r)
        ws_summary.cell(row=ws_summary.max_row, column=1).font = bold_font

    ws_summary.append([])
    ws_summary.append(["SUMMARY METRICS"])
    ws_summary.cell(row=ws_summary.max_row, column=1).font = header_font
    ws_summary.cell(row=ws_summary.max_row, column=1).fill = header_fill

    total_est = sum(float(r.total_cost) for r in rows)
    total_act = sum(float(r.actual_cost) for r in rows)
    total_var = sum(float(r.variance_cost) for r in rows)
    comp_pct = (total_act / total_est * 100) if total_est > 0 else 0

    metrics = [
        ["Total BOQ Items", len(rows)],
        ["Total Estimated Cost", total_est],
        ["Total Actual Cost", total_act],
        ["Total Variance", total_var],
        ["Completion %", f"{comp_pct:.2f}%"]
    ]

    for m in metrics:
        ws_summary.append(m)
        ws_summary.cell(row=ws_summary.max_row, column=1).font = bold_font

    ws_summary.column_dimensions["A"].width = 25
    ws_summary.column_dimensions["B"].width = 40

    # ---------------------------------------------------------
    # SHEET 2: BOQ DETAILS
    # ---------------------------------------------------------
    ws_details = wb.create_sheet(title="BOQ Details")

    headers = [
        "Sr No", "Item Name", "Category", "Description", "Quantity", "Unit",
        "Unit Rate", "Estimated Cost", "Actual Quantity", "Actual Cost",
        "Variance", "Completion %", "Status", "Approval Status"
    ]
    ws_details.append(headers)

    # Format Headers
    for col in range(1, len(headers) + 1):
        cell = ws_details.cell(row=1, column=col)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center")

    ws_details.auto_filter.ref = f"A1:N1"
    ws_details.freeze_panes = "A2"

    # Group by Category
    categories = {}
    for r in rows:
        categories.setdefault(r.category, []).append(r)

    sr_no = 1
    current_row = 2

    for cat, items in categories.items():
        cat_est = 0
        cat_act = 0
        cat_var = 0

        for r in items:
            est_cost = float(r.total_cost)
            act_cost = float(r.actual_cost)
            var_cost = float(r.variance_cost)
            comp = (act_cost / est_cost) if est_cost > 0 else 0

            cat_est += est_cost
            cat_act += act_cost
            cat_var += var_cost

            row_data = [
                sr_no,
                r.item_name,
                r.category,
                r.description,
                float(r.quantity),
                r.unit,
                float(r.unit_cost),
                est_cost,
                float(r.actual_quantity),
                act_cost,
                var_cost,
                comp,
                r.status,
                r.approval_status
            ]
            ws_details.append(row_data)

            # Format numbers
            ws_details.cell(row=current_row, column=7).number_format = '#,##0.00'
            ws_details.cell(row=current_row, column=8).number_format = '#,##0.00'
            ws_details.cell(row=current_row, column=10).number_format = '#,##0.00'
            ws_details.cell(row=current_row, column=11).number_format = '#,##0.00'
            ws_details.cell(row=current_row, column=12).number_format = '0.00%'

            sr_no += 1
            current_row += 1

        # Category Subtotal
        ws_details.append([
            "", f"SUBTOTAL: {cat}", "", "", "", "", "",
            cat_est, "", cat_act, cat_var, "", "", ""
        ])
        subtotal_fill = PatternFill(start_color="E0E0E0", end_color="E0E0E0", fill_type="solid")
        for col in range(1, len(headers) + 1):
            cell = ws_details.cell(row=current_row, column=col)
            cell.fill = subtotal_fill
            cell.font = bold_font
            if col in [8, 10, 11]:
                cell.number_format = '#,##0.00'
        current_row += 1

    # Grand Total
    ws_details.append([
        "", "GRAND TOTAL", "", "", "", "", "",
        total_est, "", total_act, total_var, "", "", ""
    ])
    gt_fill = PatternFill(start_color="1A5276", end_color="1A5276", fill_type="solid")
    for col in range(1, len(headers) + 1):
        cell = ws_details.cell(row=current_row, column=col)
        cell.fill = gt_fill
        cell.font = Font(bold=True, color="FFFFFF")
        if col in [8, 10, 11]:
            cell.number_format = '#,##0.00'

    # Auto width
    for i, col in enumerate(ws_details.columns, 1):
        ws_details.column_dimensions[get_column_letter(i)].width = 15
    ws_details.column_dimensions["B"].width = 30
    ws_details.column_dimensions["D"].width = 40

    # Conditional Formatting for Variance
    red_fill = PatternFill(start_color="FFC7CE", end_color="FFC7CE", fill_type="solid")
    red_font = Font(color="9C0006")
    yellow_fill = PatternFill(start_color="FFEB9C", end_color="FFEB9C", fill_type="solid")
    yellow_font = Font(color="9C6500")
    green_fill = PatternFill(start_color="C6EFCE", end_color="C6EFCE", fill_type="solid")
    green_font = Font(color="006100")

    # Column 11 is Variance. We need to format based on % variance which is Variance / Estimated
    # Since we can't easily do relative % rule here, we format based on raw numbers:
    # Actually, simpler to format Completion % (Col 12).
    # But user asked: Green: Actual <= Estimated, Yellow: Var 0-10%, Red: Var > 10%
    # We will apply directly to the Variance column if we can, or just loop through.
    # It's easier to apply via a loop for precise rules.
    for row in range(2, current_row):
        est_cell = ws_details.cell(row=row, column=8)
        var_cell = ws_details.cell(row=row, column=11)
        if type(est_cell.value) in (int, float) and type(var_cell.value) in (int, float):
            est = float(est_cell.value)
            var = float(var_cell.value)
            if est > 0:
                var_pct = var / est
                if var_pct <= 0:
                    var_cell.fill = green_fill
                    var_cell.font = green_font
                elif 0 < var_pct <= 0.10:
                    var_cell.fill = yellow_fill
                    var_cell.font = yellow_font
                else:
                    var_cell.fill = red_fill
                    var_cell.font = red_font

    # ---------------------------------------------------------
    # SHEET 3: CATEGORY COST ANALYSIS
    # ---------------------------------------------------------
    ws_cost = wb.create_sheet(title="Category Cost Analysis")
    ws_cost.append(["Category", "Item Count", "Estimated Cost", "Actual Cost", "Variance", "Variance %"])
    for col in range(1, 7):
        ws_cost.cell(row=1, column=col).font = header_font
        ws_cost.cell(row=1, column=col).fill = header_fill

    cat_stats = []
    for cat, items in categories.items():
        count = len(items)
        est = sum(float(i.total_cost) for i in items)
        act = sum(float(i.actual_cost) for i in items)
        var = sum(float(i.variance_cost) for i in items)
        var_pct = (var / est) if est > 0 else 0
        cat_stats.append([cat, count, est, act, var, var_pct])

    for r in cat_stats:
        ws_cost.append(r)
        row = ws_cost.max_row
        ws_cost.cell(row=row, column=3).number_format = '#,##0.00'
        ws_cost.cell(row=row, column=4).number_format = '#,##0.00'
        ws_cost.cell(row=row, column=5).number_format = '#,##0.00'
        ws_cost.cell(row=row, column=6).number_format = '0.00%'

    for i in range(1, 7):
        ws_cost.column_dimensions[get_column_letter(i)].width = 20

    # ---------------------------------------------------------
    # SHEET 4: PROGRESS ANALYSIS
    # ---------------------------------------------------------
    ws_prog = wb.create_sheet(title="Progress Analysis")
    ws_prog.append(["Item Name", "Planned Quantity", "Actual Quantity", "Completion %"])
    for col in range(1, 5):
        ws_prog.cell(row=1, column=col).font = header_font
        ws_prog.cell(row=1, column=col).fill = header_fill

    for r in rows:
        est_qty = float(r.quantity)
        act_qty = float(r.actual_quantity)
        comp = (act_qty / est_qty) if est_qty > 0 else 0
        ws_prog.append([r.item_name, est_qty, act_qty, comp])
        row = ws_prog.max_row
        ws_prog.cell(row=row, column=4).number_format = '0.00%'

        # Highlight low progress
        if comp < 0.20:
            ws_prog.cell(row=row, column=4).font = red_font

    ws_prog.column_dimensions["A"].width = 40
    ws_prog.column_dimensions["B"].width = 20
    ws_prog.column_dimensions["C"].width = 20
    ws_prog.column_dimensions["D"].width = 20

    # ---------------------------------------------------------
    # SHEET 5: MANAGEMENT SUMMARY
    # ---------------------------------------------------------
    ws_mgmt = wb.create_sheet(title="Management Summary")

    ws_mgmt.append(["TOP 10 HIGHEST COST ITEMS"])
    ws_mgmt.cell(row=ws_mgmt.max_row, column=1).font = header_font
    ws_mgmt.cell(row=ws_mgmt.max_row, column=1).fill = header_fill
    ws_mgmt.append(["Item Name", "Category", "Estimated Cost", "Actual Cost"])

    top_cost = sorted(rows, key=lambda x: float(x.total_cost), reverse=True)[:10]
    for r in top_cost:
        ws_mgmt.append([r.item_name, r.category, float(r.total_cost), float(r.actual_cost)])

    ws_mgmt.append([])
    ws_mgmt.append([])

    ws_mgmt.append(["TOP 10 HIGHEST VARIANCE ITEMS (BUDGET RISKS)"])
    ws_mgmt.cell(row=ws_mgmt.max_row, column=1).font = header_font
    ws_mgmt.cell(row=ws_mgmt.max_row, column=1).fill = PatternFill(start_color="C0392B", end_color="C0392B", fill_type="solid")
    ws_mgmt.append(["Item Name", "Category", "Variance Amount", "Variance %"])

    top_var = sorted(rows, key=lambda x: float(x.variance_cost), reverse=True)[:10]
    for r in top_var:
        est = float(r.total_cost)
        var = float(r.variance_cost)
        var_pct = (var / est) if est > 0 else 0
        ws_mgmt.append([r.item_name, r.category, var, var_pct])
        ws_mgmt.cell(row=ws_mgmt.max_row, column=4).number_format = '0.00%'

    ws_mgmt.column_dimensions["A"].width = 40
    ws_mgmt.column_dimensions["B"].width = 20
    ws_mgmt.column_dimensions["C"].width = 20
    ws_mgmt.column_dimensions["D"].width = 20

    file = tempfile.NamedTemporaryFile(delete=False, suffix=".xlsx")
    wb.save(file.name)
    return file.name

# ==============================================================================
# ENTERPRISE BOQ PDF EXPORT
# ==============================================================================
def _generate_boq_pdf(base: BOQ, rows: list[BOQ], project: Project, user: User, company_name: str) -> str:
    file = tempfile.NamedTemporaryFile(delete=False, suffix=".pdf")
    doc = SimpleDocTemplate(file.name, pagesize=landscape(A4), rightMargin=30, leftMargin=30, topMargin=30, bottomMargin=18)

    elements = []
    styles = getSampleStyleSheet()
    title_style = styles["Title"]
    h2_style = styles["Heading2"]

    # ---------------------------------------------------------
    # PAGE 1: EXECUTIVE SUMMARY
    # ---------------------------------------------------------
    elements.append(Paragraph("Enterprise BOQ Report", title_style))
    elements.append(Spacer(1, 20))

    info_data = [
        ["Company Name", company_name],
        ["Project Name", project.project_name],
        ["Project Code", project.business_id],
        ["Owner Name", project.owner.owner_name if project.owner else "N/A"],
        ["BOQ Version", f"v{base.version_no}"],
        ["Generated Date", datetime.utcnow().strftime("%Y-%m-%d %H:%M")]
    ]

    info_table = Table(info_data, colWidths=[150, 300])
    info_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (0, -1), colors.HexColor('#2c3e50')),
        ('TEXTCOLOR', (0, 0), (0, -1), colors.whitesmoke),
        ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
        ('FONTNAME', (0, 0), (-1, -1), FONT_BOLD),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
        ('TOPPADDING', (0, 0), (-1, -1), 8),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey)
    ]))

    elements.append(info_table)
    elements.append(Spacer(1, 40))

    total_est = sum(float(r.total_cost) for r in rows)
    total_act = sum(float(r.actual_cost) for r in rows)
    total_var = sum(float(r.variance_cost) for r in rows)
    comp_pct = (total_act / total_est * 100) if total_est > 0 else 0

    currency_sym = "₹" if FONT_NAME == "Arial" else "Rs."

    metrics_data = [
        ["SUMMARY METRICS", ""],
        ["Total Estimated Cost", f"{currency_sym} {total_est:,.2f}"],
        ["Total Actual Cost", f"{currency_sym} {total_act:,.2f}"],
        ["Total Variance", f"{currency_sym} {total_var:,.2f}"],
        ["Completion %", f"{comp_pct:.2f}%"]
    ]

    metrics_table = Table(metrics_data, colWidths=[200, 250])
    metrics_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (1, 0), colors.HexColor('#16a085')),
        ('TEXTCOLOR', (0, 0), (1, 0), colors.whitesmoke),
        ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
        ('FONTNAME', (0, 0), (-1, -1), FONT_NAME),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
        ('TOPPADDING', (0, 0), (-1, -1), 8),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey)
    ]))

    elements.append(metrics_table)
    elements.append(PageBreak())

    # ---------------------------------------------------------
    # PAGE 2+: DETAILED BOQ TABLE
    # ---------------------------------------------------------
    elements.append(Paragraph("Detailed BOQ Items", h2_style))
    elements.append(Spacer(1, 10))

    headers = [
        "Sr No", "Item Name", "Category", "Qty", "Unit",
        f"Est Rate ({currency_sym})", f"Est Cost ({currency_sym})", "Act Qty", f"Act Cost ({currency_sym})",
        f"Variance ({currency_sym})", "Comp %"
    ]

    table_data = [headers]

    categories = {}
    for r in rows:
        categories.setdefault(r.category, []).append(r)

    sr_no = 1
    for cat, items in categories.items():
        cat_est = 0
        cat_act = 0
        cat_var = 0

        for r in items:
            est = float(r.total_cost)
            act = float(r.actual_cost)
            var = float(r.variance_cost)
            comp = (act / est * 100) if est > 0 else 0

            cat_est += est
            cat_act += act
            cat_var += var

            table_data.append([
                str(sr_no),
                r.item_name[:25], # truncate for PDF fit
                r.category[:15],
                f"{float(r.quantity):.1f}",
                r.unit,
                f"{float(r.unit_cost):,.2f}",
                f"{est:,.2f}",
                f"{float(r.actual_quantity):.1f}",
                f"{act:,.2f}",
                f"{var:,.2f}",
                f"{comp:.1f}%"
            ])
            sr_no += 1

        # Category subtotal
        table_data.append([
            "", f"SUBTOTAL: {cat}", "", "", "", "",
            f"{currency_sym} {cat_est:,.2f}", "", f"{currency_sym} {cat_act:,.2f}", f"{currency_sym} {cat_var:,.2f}", ""
        ])

    # Grand Total
    table_data.append([
        "", "GRAND TOTAL", "", "", "", "",
        f"{currency_sym} {total_est:,.2f}", "", f"{currency_sym} {total_act:,.2f}", f"{currency_sym} {total_var:,.2f}", ""
    ])

    t = Table(table_data, repeatRows=1, colWidths=[30, 140, 80, 50, 40, 60, 80, 50, 80, 80, 50])

    # Complex styling to handle subtotals and totals dynamically
    t_style = [
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#2c3e50')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('ALIGN', (1, 1), (1, -1), 'LEFT'), # Item Name
        ('FONTNAME', (0, 0), (-1, -1), FONT_NAME),
        ('BOTTOMPADDING', (0, 0), (-1, 0), 6),
        ('GRID', (0, 0), (-1, -1), 0.25, colors.lightgrey),
        ('FONTSIZE', (0, 0), (-1, -1), 8),
    ]

    # Apply subtotal / grand total styles by row index
    for idx, row in enumerate(table_data):
        if row[1].startswith("SUBTOTAL"):
            t_style.append(('BACKGROUND', (0, idx), (-1, idx), colors.HexColor('#ecf0f1')))
            t_style.append(('FONTNAME', (0, idx), (-1, idx), FONT_BOLD))
        elif row[1] == "GRAND TOTAL":
            t_style.append(('BACKGROUND', (0, idx), (-1, idx), colors.HexColor('#34495e')))
            t_style.append(('TEXTCOLOR', (0, idx), (-1, idx), colors.white))
            t_style.append(('FONTNAME', (0, idx), (-1, idx), FONT_BOLD))

    t.setStyle(TableStyle(t_style))
    elements.append(t)
    elements.append(PageBreak())

    # ---------------------------------------------------------
    # FINAL PAGE: MANAGEMENT ANALYSIS
    # ---------------------------------------------------------
    elements.append(Paragraph("Management Analysis", title_style))
    elements.append(Spacer(1, 20))

    elements.append(Paragraph("Top 5 Highest Cost Items", h2_style))
    top_cost = sorted(rows, key=lambda x: float(x.total_cost), reverse=True)[:5]
    tc_data = [["Item Name", "Category", f"Estimated Cost ({currency_sym})", f"Actual Cost ({currency_sym})"]]
    for r in top_cost:
        tc_data.append([r.item_name, r.category, f"{float(r.total_cost):,.2f}", f"{float(r.actual_cost):,.2f}"])

    tc_table = Table(tc_data, colWidths=[200, 150, 100, 100])
    tc_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#2980b9')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
        ('FONTNAME', (0, 0), (-1, 0), FONT_BOLD),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey)
    ]))
    elements.append(tc_table)
    elements.append(Spacer(1, 30))

    elements.append(Paragraph("Top 5 Highest Variance Items (Risk)", h2_style))
    top_var = sorted(rows, key=lambda x: float(x.variance_cost), reverse=True)[:5]
    tv_data = [["Item Name", "Category", f"Variance ({currency_sym})", "Variance %"]]
    for r in top_var:
        est = float(r.total_cost)
        var = float(r.variance_cost)
        pct = (var/est*100) if est > 0 else 0
        tv_data.append([r.item_name, r.category, f"{var:,.2f}", f"{pct:.1f}%"])

    tv_table = Table(tv_data, colWidths=[200, 150, 100, 100])
    tv_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#c0392b')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
        ('FONTNAME', (0, 0), (-1, 0), FONT_BOLD),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey)
    ]))
    elements.append(tv_table)

    def on_page(canvas, doc):
        canvas.saveState()
        canvas.setFont('Helvetica', 9)
        canvas.drawString(30, 10, f"{company_name} - Project {project.business_id}")
        canvas.drawRightString(A4[1] - 30, 10, f"Page {doc.page}")
        canvas.restoreState()

    doc.build(elements, onFirstPage=on_page, onLaterPages=on_page)
    return file.name

