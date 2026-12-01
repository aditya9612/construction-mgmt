from typing import Optional
from decimal import Decimal
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession
from datetime import date
from app.db.session import get_db_session
from app.models.billing import RABill
from app.models.project import Project
from app.models.contractor import Contractor
from app.models.owner import OwnerTransaction
from app.models.accountant import JournalEntry, JournalLine
from app.utils.accounting import get_accounts_receivable, get_revenue_account

from app.schemas.billing import RABillCreate, RABillUpdate, RABillOut, WorkOrderAutoRABillRequest
from app.schemas.base import PaginatedResponse, PaginationMeta

from app.utils.helpers import NotFoundError, ValidationError
from app.utils.pagination import PaginationParams
from app.utils.common import assert_project_access

from app.models.approval import Approval
from app.models.user import User
from app.core.dependencies import get_current_active_user, require_roles, require_permission
from app.core.logger import logger

from app.models.user import UserRole

BILLING_READ_ROLES = [
    r.value
    for r in [
        UserRole.ADMIN,
        UserRole.PROJECT_MANAGER,
        UserRole.ACCOUNTANT,
        UserRole.SITE_ENGINEER,
    ]
]

BILLING_WRITE_ROLES = [
    r.value
    for r in [
        UserRole.ADMIN,
        UserRole.PROJECT_MANAGER,
        UserRole.ACCOUNTANT,
    ]
]


router = APIRouter(prefix="/billing", tags=["Billing"])


# ======================
# CREATE
# ======================
@router.post("", response_model=RABillOut)
async def create_ra_bill(
    payload: RABillCreate,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_permission("billing.create")),
):
    from app.models.work_order import WorkOrder
    from app.models.final_measurement import FinalMeasurement
    from app.models.invoice import Invoice
    from app.core.enums import InvoiceSourceType

    project = await db.get(Project, payload.project_id)

    if not project:
        raise NotFoundError("Project not found")

    contractor = None

    if payload.contractor_id:
        contractor = await db.get(
            Contractor,
            payload.contractor_id,
        )

        if not contractor:
            raise HTTPException(
                status_code=404,
                detail="Contractor not found",
            )

    await assert_project_access(
        db,
        project_id=payload.project_id,
        current_user=current_user,
    )

    if payload.bill_date > date.today():
        raise ValidationError("Future bill date not allowed")

    # ================= Measurement Validation =================

    if payload.measurement_id:
        measurement = await db.scalar(
            select(FinalMeasurement)
            .where(FinalMeasurement.id == payload.measurement_id)
            .with_for_update()
        )

        if not measurement:
            raise ValidationError("Measurement not found")

        if measurement.project_id != payload.project_id:
            raise ValidationError("Measurement project mismatch")

        if measurement.status not in ["VERIFIED", "APPROVED"]:
            raise ValidationError(
                "Only VERIFIED or APPROVED measurements can be billed"
            )

        existing_meas_bill = await db.scalar(
            select(RABill.id).where(
                RABill.measurement_id == payload.measurement_id,
            )
        )
        if existing_meas_bill:
            raise ValidationError("RA Bill already exists for this measurement")

        existing_meas_invoice = await db.scalar(
            select(Invoice.id).where(
                Invoice.reference_id == payload.measurement_id,
                Invoice.source_type == InvoiceSourceType.MEASUREMENT,
            )
        )
        if existing_meas_invoice:
            raise ValidationError("Owner invoice already exists for this measurement")

    # ================= Duplicate Bill =================

    existing = await db.scalar(
        select(RABill).where(
            RABill.bill_number == payload.bill_number
        )
    )

    if existing:
        raise ValidationError("Bill number already exists")

    # ================= Work Order Validation =================

    work_order = None

    if payload.work_order_id:

        work_order = await db.get(
            WorkOrder,
            payload.work_order_id,
        )

        if not work_order:
            raise ValidationError("Invalid work order")

        if (
            work_order.contractor_id is not None
            and work_order.contractor_id != payload.contractor_id
        ):
            raise ValidationError("Work order contractor mismatch")

        if work_order.project_id != payload.project_id:
            raise ValidationError("Work order project mismatch")

        if payload.quantity > work_order.completed_quantity:
            raise ValidationError("Billing exceeds completed work")

        total_billed = (
            await db.scalar(
                select(func.sum(RABill.quantity)).where(
                    RABill.work_order_id == payload.work_order_id
                )
            )
            or Decimal("0")
        )

        if total_billed + payload.quantity > work_order.completed_quantity:
            raise ValidationError("Total billing exceeds completed quantity")

    # ================= Amount Calculation =================

    gross = payload.quantity * payload.rate

    effective_deductions = payload.deductions
    if effective_deductions > gross:
        raise ValidationError("Deductions cannot exceed gross")

    if payload.work_order_id and getattr(payload, "auto_deduct_materials", False):
        recovery = await _compute_work_order_material_recovery(db, payload.work_order_id)
        unrecovered = recovery["unrecovered_material_cost"]
        if unrecovered > Decimal("0.00"):
            remaining_capacity = max(Decimal("0.00"), gross - effective_deductions)
            effective_deductions = effective_deductions + min(unrecovered, remaining_capacity)

    net = gross - effective_deductions
    gst_amount = (net * payload.gst_percent) / 100
    total = net + gst_amount

    # ================= Create RA Bill =================

    bill_data = payload.model_dump(exclude={"auto_deduct_materials", "deductions"})
    obj = RABill(
        **bill_data,
        deductions=effective_deductions,
        gross_amount=gross,
        net_amount=net,
        total_amount=total,
        status="Draft",
    )

    db.add(obj)
    if payload.measurement_id and measurement:
        measurement.status = "BILLED"
    await db.flush()

    # ================= Owner Transaction =================

    db.add(
        OwnerTransaction(
            owner_id=project.owner_id,
            project_id=project.id,
            type="debit",
            amount=float(total),
            reference_type="ra_bill",
            reference_id=obj.id,
            description="Contractor RA Bill",
        )
    )

    # ================= Approval =================

    db.add(
        Approval(
            entity_type="bill",
            entity_id=obj.id,
            requested_by=current_user.id,
            status="Pending",
        )
    )

    await db.flush()

    # ================= Response Calculation =================

    progress = None
    total_billed_qty = None
    remaining_qty = None
    available_qty = None

    if work_order:

        if work_order.total_quantity:
            progress = float(
                (obj.quantity / work_order.total_quantity) * 100
            )

        total_billed_qty = (
            await db.scalar(
                select(func.sum(RABill.quantity)).where(
                    RABill.work_order_id == obj.work_order_id
                )
            )
            or Decimal("0")
        )

        remaining_qty = work_order.total_quantity - total_billed_qty
        available_qty = work_order.completed_quantity - total_billed_qty

        total_billed_qty = float(total_billed_qty)
        remaining_qty = float(remaining_qty)
        available_qty = float(available_qty)

    return RABillOut.model_validate(
        {
            **obj.__dict__,
            "progress_percent": (
                round(progress, 2)
                if progress is not None
                else None
            ),
            "total_billed_quantity": total_billed_qty,
            "remaining_quantity": remaining_qty,
            "available_to_bill": available_qty,
        }
    )

# ======================
# LIST
# ======================
@router.get("", response_model=PaginatedResponse[RABillOut])
async def list_ra_bills(
    status: Optional[str] = None,
    pagination: PaginationParams = Depends(),
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_permission("billing.view")),
):
    from app.models.work_order import WorkOrder
    from app.models.project import Project
    from app.models.contractor import Contractor
    from app.models.approval import Approval

    pagination = pagination.normalized()

    query = (
        select(
            RABill,
            Project.project_name,
            Contractor.name.label("contractor_name"),
            Approval.id.label("approval_id")
        )
        .outerjoin(Project, RABill.project_id == Project.id)
        .outerjoin(Contractor, RABill.contractor_id == Contractor.id)
        .outerjoin(Approval, (Approval.entity_type == "bill") & (Approval.entity_id == RABill.id) & (Approval.status == "Pending"))
        .where(Project.company_id == current_user.company_id)
        .order_by(RABill.id.desc())
        .offset(pagination.offset)
        .limit(pagination.limit)
    )

    if status:
        query = query.where(RABill.status == status)

    rows = (await db.execute(query)).all()
    
    total = await db.scalar(
        select(func.count())
        .select_from(RABill)
        .join(Project, RABill.project_id == Project.id)
        .where(Project.company_id == current_user.company_id)
    )

    items = []

    for row in rows:
        r = row.RABill
        project_name = row.project_name
        contractor_name = row.contractor_name
        approval_id = row.approval_id
        progress = None
        total_billed_qty = None
        remaining_qty = None
        available_qty = None

        if r.work_order_id:
            work_order = await db.get(WorkOrder, r.work_order_id)

            if work_order:
                if work_order.total_quantity:
                    progress = float((r.quantity / work_order.total_quantity) * 100)

                total_billed_qty = await db.scalar(
                    select(func.sum(RABill.quantity)).where(
                        RABill.work_order_id == r.work_order_id
                    )
                ) or Decimal("0")

                remaining_qty = work_order.total_quantity - total_billed_qty
                available_qty = work_order.completed_quantity - total_billed_qty

                total_billed_qty = float(total_billed_qty)
                remaining_qty = float(remaining_qty)
                available_qty = float(available_qty)

        items.append(
            RABillOut.model_validate(
                {
                    **r.__dict__,
                    "project_name": project_name,
                    "contractor_name": contractor_name,
                    "approval_id": approval_id,
                    "progress_percent": round(progress, 2) if progress else None,
                    "total_billed_quantity": total_billed_qty,
                    "remaining_quantity": remaining_qty,
                    "available_to_bill": available_qty,
                }
            )
        )

    return PaginatedResponse(
        items=items,
        meta=PaginationMeta(
            total=int(total or 0),
            limit=pagination.limit,
            offset=pagination.offset,
        ),
    )


# ======================
# GET
# ======================
@router.get("/{id}", response_model=RABillOut)
async def get_ra_bill(
    id: int,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_permission("billing.view")),
):
    from app.models.work_order import WorkOrder

    obj = await db.get(RABill, id)
    if not obj:
        raise NotFoundError("RA Bill not found")

    await assert_project_access(
        db,
        project_id=obj.project_id,
        current_user=current_user,
    )

    progress = None
    total_billed_qty = None
    remaining_qty = None
    available_qty = None

    if obj.work_order_id:
        work_order = await db.get(WorkOrder, obj.work_order_id)

        if work_order:
            if work_order.total_quantity:
                progress = float((obj.quantity / work_order.total_quantity) * 100)

            total_billed_qty = await db.scalar(
                select(func.sum(RABill.quantity)).where(
                    RABill.work_order_id == obj.work_order_id
                )
            ) or Decimal("0")

            remaining_qty = work_order.total_quantity - total_billed_qty
            available_qty = work_order.completed_quantity - total_billed_qty

            total_billed_qty = float(total_billed_qty)
            remaining_qty = float(remaining_qty)
            available_qty = float(available_qty)

    return RABillOut.model_validate(
        {
            **obj.__dict__,
            "progress_percent": round(progress, 2) if progress else None,
            "total_billed_quantity": total_billed_qty,
            "remaining_quantity": remaining_qty,
            "available_to_bill": available_qty,
        }
    )

# ======================
# UPDATE
# ======================
@router.put("/{id}", response_model=RABillOut)
async def update_ra_bill(
    id: int,
    payload: RABillUpdate,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_permission("billing.edit")),
):
    from app.models.work_order import WorkOrder

    obj = await db.get(RABill, id)

    if not obj:
        raise NotFoundError("RA Bill not found")

    await assert_project_access(
        db,
        project_id=obj.project_id,
        current_user=current_user,
    )

    data = payload.model_dump(exclude_unset=True)

    # ================= Contractor Validation =================

    if (
        "contractor_id" in data
        and data["contractor_id"] is not None
    ):
        contractor = await db.get(
            Contractor,
            data["contractor_id"],
        )

        if not contractor:
            raise ValidationError("Invalid contractor_id")

    # ================= Work Order Validation =================

    work_order_id = data.get("work_order_id", obj.work_order_id)

    if work_order_id:

        work_order = await db.get(
            WorkOrder,
            work_order_id,
        )

        if not work_order:
            raise ValidationError("Invalid work order")

        contractor_id = data.get(
            "contractor_id",
            obj.contractor_id,
        )

        if (
            work_order.contractor_id is not None
            and work_order.contractor_id != contractor_id
        ):
            raise ValidationError("Work order contractor mismatch")

        if work_order.project_id != obj.project_id:
            raise ValidationError("Work order project mismatch")

    # ================= Update Fields =================

    for k, v in data.items():
        setattr(obj, k, v)

    # ================= Recalculate Amount =================

    gross = obj.quantity * obj.rate

    if (obj.deductions or 0) > gross:
        raise ValidationError("Deductions cannot exceed gross")

    net = gross - (obj.deductions or 0)
    gst_amount = (net * (obj.gst_percent or 0)) / 100
    total = net + gst_amount

    obj.gross_amount = gross
    obj.net_amount = net
    obj.total_amount = total

    await db.flush()

    return RABillOut.model_validate(obj)


# ======================
# DELETE
# ======================
@router.delete("/{id}")
async def delete_ra_bill(
    id: int,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_permission("billing.delete")),
):
    obj = await db.get(RABill, id)
    if not obj:
        raise NotFoundError("RA Bill not found")

    await assert_project_access(
        db,
        project_id=obj.project_id,
        current_user=current_user,
    )

    await db.delete(obj)
    await db.flush()

    return {"success": True}


# ======================
# STATUS FLOW
# ======================


@router.put("/{id}/submit")
async def submit_bill(
    id: int,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_permission("billing.edit")),
):
    obj = await db.get(RABill, id)
    if not obj:
        raise NotFoundError("Bill not found")

    await assert_project_access(db, project_id=obj.project_id, current_user=current_user)

    if obj.status != "Draft":
        raise ValidationError("Only draft bills can be submitted")

    obj.status = "Submitted"

    await db.flush()

    return {"message": "Submitted"}


@router.put("/{id}/approve")
async def approve_bill(
    id: int,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_permission("billing.approve")),
):
    obj = await db.get(RABill, id)
    if not obj:
        raise NotFoundError("Bill not found")

    await assert_project_access(db, project_id=obj.project_id, current_user=current_user)

    if obj.status != "Submitted":
        raise ValidationError("Bill must be submitted first")

    project = await db.get(Project, obj.project_id)
    company_id = (
        getattr(project, "company_id", None)
        or getattr(current_user, "company_id", None)
    )
    if company_id is None:
        raise HTTPException(
            status_code=403,
            detail="Company context required to approve RA Bill and post journal entries",
        )

    obj.status = "Approved"

    # sync approval table
    approval = await db.scalar(
        select(Approval).where(
            Approval.entity_type == "bill",
            Approval.entity_id == obj.id,
        )
    )
    if approval:
        approval.status = "Approved"

    await db.flush()

    # 3. Create Journal Entry
    je = JournalEntry(
        entry_type="Invoice",
        journal_number=f"J-RAB-{obj.id}",
        entry_date=date.today(),
        description=f"RA Bill {obj.bill_number} Approved",
        status="Posted"
    )
    db.add(je)
    await db.flush()

    ar_acc = await get_accounts_receivable(db, company_id=company_id)
    rev_acc = await get_revenue_account(db, company_id=company_id)

    db.add(
        JournalLine(
            entry_id=je.id,
            account_id=ar_acc.id,
            debit=obj.total_amount,
            credit=Decimal(0),
        )
    )

    db.add(
        JournalLine(
            entry_id=je.id,
            account_id=rev_acc.id,
            debit=Decimal(0),
            credit=obj.gross_amount,
        )
    )

    gst_amount = (obj.net_amount * obj.gst_percent) / 100

    if gst_amount > 0:
        from app.utils.accounting import resolve_tax_accounts

        gst_acc = await resolve_tax_accounts(
            db, "output_gst", company_id=company_id
        )

        db.add(
            JournalLine(
                entry_id=je.id,
                account_id=gst_acc.id,
                debit=Decimal(0),
                credit=gst_amount,
            )
        )

    try:
        await db.commit()
    except Exception as exc:
        await db.rollback()
        logger.exception("Failed to approve RA bill id=%s: %s", id, exc)
        raise HTTPException(status_code=500, detail="Failed to approve RA bill")

    return {"message": "Approved"}


@router.put("/{id}/pay")
async def pay_bill(
    id: int,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_permission("billing.edit")),
):
    obj = await db.get(RABill, id)
    if not obj:
        raise NotFoundError("Bill not found")

    await assert_project_access(db, project_id=obj.project_id, current_user=current_user)

    if obj.status != "Approved":
        raise ValidationError("Only approved bills can be paid")

    obj.status = "Paid"

    await db.flush()

    return {"message": "Paid"}


# ================================================================
# MATERIAL RECOVERY SUMMARY & AUTO RA BILL FOR WORK ORDER
# ================================================================
async def _compute_work_order_material_recovery(
    db: AsyncSession,
    work_order_id: int,
) -> dict:
    """Shared helper to compute issued material costs and unrecovered balance for a Work Order."""
    from app.models.inventory import MaterialIssue

    stmt_issues = (
        select(MaterialIssue)
        .options(
            selectinload(MaterialIssue.allocations),
            selectinload(MaterialIssue.material),
        )
        .where(
            MaterialIssue.work_order_id == work_order_id,
            MaterialIssue.status == "ISSUED",
        )
    )
    issues = (await db.execute(stmt_issues)).scalars().all()

    total_issued_material_cost = Decimal("0.00")
    detailed_materials = []

    for issue in issues:
        issue_amount = sum(
            (alloc.total_amount for alloc in issue.allocations),
            Decimal("0.00"),
        )
        total_issued_material_cost += issue_amount
        mat_name = issue.material.material_name if issue.material else f"Material #{issue.material_id}"
        detailed_materials.append({
            "issue_id": issue.id,
            "issue_number": issue.issue_number,
            "material_id": issue.material_id,
            "material_name": mat_name,
            "quantity": float(issue.quantity),
            "amount": float(issue_amount),
            "issued_at": issue.created_at.isoformat() if issue.created_at else None,
        })

    stmt_deductions = select(func.coalesce(func.sum(RABill.deductions), Decimal("0.00"))).where(
        RABill.work_order_id == work_order_id,
        RABill.status != "Rejected",
    )
    already_deducted = await db.scalar(stmt_deductions) or Decimal("0.00")
    unrecovered = max(Decimal("0.00"), total_issued_material_cost - already_deducted)

    return {
        "total_material_issued_cost": total_issued_material_cost,
        "already_deducted_in_bills": already_deducted,
        "unrecovered_material_cost": unrecovered,
        "total_issues_count": len(issues),
        "issued_materials": detailed_materials,
    }


@router.get("/work-orders/{work_order_id}/material-recovery-summary")
async def get_work_order_material_recovery_summary(
    work_order_id: int,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_permission("billing.view")),
):
    """
    Computes unrecovered material cost for a contractor's Work Order.
    Aggregates all MaterialIssue records linked to this work_order_id,
    subtracts existing deductions across active RA Bills, and returns
    the suggested net deduction for upcoming billing.
    """
    from app.models.work_order import WorkOrder

    work_order = await db.get(WorkOrder, work_order_id)
    if not work_order:
        raise NotFoundError("Work order not found")

    await assert_project_access(db, project_id=work_order.project_id, current_user=current_user)

    recovery = await _compute_work_order_material_recovery(db, work_order_id)

    return {
        "work_order_id": work_order.id,
        "work_order_number": work_order.work_order_number,
        "contractor_id": work_order.contractor_id,
        "project_id": work_order.project_id,
        "total_material_issued_cost": float(recovery["total_material_issued_cost"]),
        "already_deducted_in_bills": float(recovery["already_deducted_in_bills"]),
        "unrecovered_material_cost": float(recovery["unrecovered_material_cost"]),
        "suggested_deduction": float(recovery["unrecovered_material_cost"]),
        "total_issues_count": recovery["total_issues_count"],
        "issued_materials": recovery["issued_materials"],
    }


@router.post("/work-orders/{work_order_id}/generate-ra-bill", response_model=RABillOut)
async def generate_ra_bill_from_work_order(
    work_order_id: int,
    payload: WorkOrderAutoRABillRequest = WorkOrderAutoRABillRequest(),
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_permission("billing.create")),
):
    """
    One-click RA Bill generation directly from Work Order progress (Gap 6).
    Automatically calculates unbilled completed quantity (completed_quantity - already_billed)
    and optionally deducts unrecovered contractor material issues.
    """
    from app.models.work_order import WorkOrder

    work_order = await db.get(WorkOrder, work_order_id)
    if not work_order:
        raise NotFoundError("Work order not found")

    await assert_project_access(db, project_id=work_order.project_id, current_user=current_user)

    already_billed = (
        await db.scalar(
            select(func.coalesce(func.sum(RABill.quantity), Decimal("0.000"))).where(
                RABill.work_order_id == work_order_id
            )
        )
        or Decimal("0.000")
    )
    completed_qty = Decimal(str(work_order.completed_quantity or 0))
    available_qty = completed_qty - already_billed

    if available_qty <= Decimal("0.000"):
        raise ValidationError(
            f"No unbilled completed quantity remaining on Work Order {work_order.work_order_number} "
            f"(Completed: {completed_qty}, Already Billed: {already_billed})."
        )

    target_qty = payload.quantity if payload.quantity is not None else available_qty

    bill_number = payload.bill_number
    if not bill_number:
        existing_count = (
            await db.scalar(
                select(func.count(RABill.id)).where(RABill.work_order_id == work_order_id)
            )
            or 0
        )
        candidate = f"RA-{work_order.work_order_number}-{existing_count + 1:03d}"
        exists = await db.scalar(select(RABill.id).where(RABill.bill_number == candidate))
        if exists:
            import uuid
            candidate = f"RA-{work_order.work_order_number}-{uuid.uuid4().hex[:4].upper()}"
        bill_number = candidate

    ra_payload = RABillCreate(
        project_id=work_order.project_id,
        contractor_id=work_order.contractor_id,
        work_order_id=work_order.id,
        bill_number=bill_number,
        work_description=payload.work_description or work_order.work_description,
        quantity=target_qty,
        rate=work_order.rate,
        deductions=payload.extra_deductions,
        auto_deduct_materials=payload.auto_deduct_materials,
        gst_percent=payload.gst_percent,
        bill_date=payload.bill_date or date.today(),
    )
    return await create_ra_bill(payload=ra_payload, db=db, current_user=current_user)
