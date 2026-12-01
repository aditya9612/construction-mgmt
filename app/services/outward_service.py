import csv
import io
import uuid
import orjson
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import List, Optional, Dict, Any, Tuple
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill, Alignment
from starlette.concurrency import run_in_threadpool

from sqlalchemy import select, and_, asc, case, func, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.cache.redis import LUA_ATOMIC_GETDEL
from app.core.logger import logger
from app.models.inventory import (
    MaterialIssue,
    MaterialIssueAllocation,
    StockBatch,
    ProjectMaterialValuation,
)
from app.models.material import (
    Material,
    MaterialTransaction,
    MaterialLedger,
)
from app.models.notification import Notification
from app.models.project import Project
from app.models.contractor import Contractor
from app.core.enums import TransactionType, IssueType
from app.services.sequence_service import allocate_material_code
from app.services.notification_service import create_notification, notify_company_stakeholders
from app.utils.helpers import (
    AppError,
    NotFoundError,
    is_formula_injection_risk,
    scan_xlsx_formula_rows,
    resolve_min_stock_threshold,
)


async def _validate_outward_boq_bom_overrun_remarks(
    db: AsyncSession,
    boq_item_id: int,
    material_master_id: Optional[int],
    material_name: str,
    issue_qty: Decimal,
    remarks: Optional[str],
) -> bool:
    """
    Requires non-empty `remarks` when issuing material beyond the configured BOQ BOM cap.
    Returns True if the issue exceeds the BOM cap (with valid remarks), else False.
    """
    if material_master_id is None:
        return False

    from app.models.boq import BOQMaterialEstimate

    bom_est = (
        await db.execute(
            select(BOQMaterialEstimate).where(
                and_(
                    BOQMaterialEstimate.boq_item_id == boq_item_id,
                    BOQMaterialEstimate.material_master_id == material_master_id,
                )
            )
        )
    ).scalar_one_or_none()
    if not bom_est or (bom_est.total_estimated_quantity or Decimal("0.000")) <= Decimal("0.000"):
        return False

    issued_sum = await db.scalar(
        select(func.coalesce(func.sum(MaterialIssue.quantity), Decimal("0.000"))).where(
            MaterialIssue.boq_item_id == boq_item_id,
            MaterialIssue.material_master_id == material_master_id,
            MaterialIssue.status == "ISSUED",
        )
    ) or Decimal("0.000")
    returned_sum = await db.scalar(
        select(func.coalesce(func.sum(MaterialIssue.quantity), Decimal("0.000"))).where(
            MaterialIssue.boq_item_id == boq_item_id,
            MaterialIssue.material_master_id == material_master_id,
            MaterialIssue.status == "RETURNED",
        )
    ) or Decimal("0.000")

    net_issued = max(Decimal("0.000"), Decimal(str(issued_sum)) - Decimal(str(returned_sum)))
    projected = net_issued + issue_qty
    bom_limit = Decimal(str(bom_est.total_estimated_quantity))

    if projected > bom_limit:
        if not remarks or not remarks.strip():
            raise AppError(
                status_code=400,
                message=(
                    f"Material issue quantity ({projected}) for '{material_name}' exceeds BOQ BOM limit ({bom_limit}). "
                    f"Please provide 'remarks' explaining the reason for excess usage/wastage."
                ),
            )
        return True
    return False


async def generate_issue_number(db: AsyncSession) -> str:
    """Generates an atomic unique MIN number."""
    return await allocate_material_code(db, prefix="MIN", padding=5)


async def create_material_issue(
    db: AsyncSession,
    company_id: int,
    user_id: int,
    project_id: int,
    material_id: int,
    quantity: Decimal,
    issue_type: str,
    issued_to: Optional[str] = None,
    contractor_id: Optional[int] = None,
    boq_item_id: Optional[int] = None,
    work_order_id: Optional[int] = None,
    idempotency_key: Optional[str] = None,
    remarks: Optional[str] = None,
) -> MaterialIssue:
    """
    20-step atomic outward dispatch (MIN).
    Option A: Single outer transaction with nested savepoint duplicate recovery,
    FIFO batch depletion, Ind AS 2 MWA financial recording, and consolidated stock decrement.
    """
    if quantity <= Decimal("0.000"):
        raise AppError(status_code=400, message="Issue quantity must be strictly greater than 0")

    # 1. Idempotency Check (Pre-check)
    if idempotency_key:
        stmt = (
            select(MaterialIssue)
            .options(
                selectinload(MaterialIssue.allocations),
                selectinload(MaterialIssue.material),
            )
            .where(
                and_(
                    MaterialIssue.company_id == company_id,
                    MaterialIssue.idempotency_key == idempotency_key,
                )
            )
        )
        existing_issue = (await db.execute(stmt)).scalar_one_or_none()
        if existing_issue:
            return existing_issue

    # 2. Validate Project
    project = await db.get(Project, project_id)
    if not project:
        raise NotFoundError(f"Project {project_id} not found")
    if project.company_id != company_id:
        raise AppError(status_code=403, message="Forbidden: Project belongs to a different company")

    # 2.1 Validate Work Order & Contractor linkage (if provided)
    if work_order_id is not None:
        from app.models.work_order import WorkOrder
        work_order = await db.get(WorkOrder, work_order_id)
        if not work_order:
            raise NotFoundError(f"Work Order {work_order_id} not found")
        if work_order.project_id != project_id:
            raise AppError(status_code=400, message=f"Work Order {work_order_id} does not belong to Project {project_id}")
        if contractor_id is not None and work_order.contractor_id is not None:
            if work_order.contractor_id != contractor_id:
                raise AppError(
                    status_code=400,
                    message=f"Work Order {work_order_id} belongs to Contractor {work_order.contractor_id}, not {contractor_id}",
                )
        if contractor_id is None and work_order.contractor_id is not None:
            contractor_id = work_order.contractor_id
        if boq_item_id is None and work_order.boq_id is not None:
            boq_item_id = work_order.boq_id

    # 2.2 Validate Contractor (if provided)
    if contractor_id is not None:
        contractor = await db.get(Contractor, contractor_id)
        if not contractor:
            raise NotFoundError(f"Contractor {contractor_id} not found")
        if contractor.company_id is not None and contractor.company_id != company_id:
            raise AppError(status_code=403, message="Forbidden: Contractor belongs to a different company")

    # 2.3 Validate BOQ Item (if provided)
    if boq_item_id is not None:
        from app.models.boq import BOQ
        boq_item = await db.get(BOQ, boq_item_id)
        if not boq_item:
            raise NotFoundError(f"BOQ item {boq_item_id} not found")
        if boq_item.project_id != project_id:
            raise AppError(status_code=400, message=f"BOQ item {boq_item_id} does not belong to Project {project_id}")

    # 3. Lock and validate Material on site
    stmt_mat = (
        select(Material)
        .where(
            and_(
                Material.id == material_id,
                Material.project_id == project_id,
                Material.is_deleted == False,
            )
        )
        .with_for_update()
    )
    material = (await db.execute(stmt_mat)).scalar_one_or_none()
    if not material:
        raise NotFoundError(f"Material {material_id} not found on project {project_id}")

    if material.remaining_stock < quantity:
        raise AppError(
            status_code=400,
            message=(
                f"Insufficient stock for material '{material.material_name}'. "
                f"Available: {material.remaining_stock}, Requested: {quantity}"
            ),
        )

    clean_remarks = remarks.strip() if remarks and remarks.strip() else None
    is_bom_overrun = False
    if boq_item_id is not None:
        is_bom_overrun = await _validate_outward_boq_bom_overrun_remarks(
            db=db,
            boq_item_id=boq_item_id,
            material_master_id=material.material_master_id,
            material_name=material.material_name,
            issue_qty=quantity,
            remarks=clean_remarks,
        )

    # 4. Generate Issue Number
    issue_number = await generate_issue_number(db)

    # 5. Create MaterialIssue in nested savepoint
    savepoint = await db.begin_nested()
    try:
        issue = MaterialIssue(
            issue_number=issue_number,
            company_id=company_id,
            project_id=project_id,
            material_master_id=material.material_master_id,
            material_id=material.id,
            quantity=quantity,
            issue_type=issue_type,
            issued_to=issued_to,
            contractor_id=contractor_id,
            work_order_id=work_order_id,
            boq_item_id=boq_item_id,
            idempotency_key=idempotency_key,
            status="ISSUED",
            created_by_id=user_id,
            remarks=clean_remarks,
        )
        db.add(issue)
        await db.flush()
    except IntegrityError as e:
        await savepoint.rollback()
        # Recover duplicate concurrent request
        if idempotency_key:
            stmt = (
                select(MaterialIssue)
                .options(selectinload(MaterialIssue.allocations))
                .where(
                    and_(
                        MaterialIssue.company_id == company_id,
                        MaterialIssue.idempotency_key == idempotency_key,
                    )
                )
            )
            existing_issue = (await db.execute(stmt)).scalar_one_or_none()
            if existing_issue:
                return existing_issue
        raise AppError(status_code=409, message=f"Integrity conflict during issue creation: {e}")

    # 6. FIFO Batch Depletion
    # Policy: OPENING_BALANCE batches (receipt_date IS NULL) allocated first per BD-17.
    # For post-migration GRN batches, chronological receipt_date ASC is strictly primary.
    # Deterministic chronological tie-breaker is id ASC. purchase_rate is NEVER primary.
    stmt_batches = (
        select(StockBatch)
        .where(
            and_(
                StockBatch.project_id == project_id,
                StockBatch.material_master_id == material.material_master_id,
                StockBatch.current_balance > Decimal("0.000"),
                StockBatch.status == "ACTIVE",
            )
        )
        .order_by(
            case((StockBatch.receipt_date.is_(None), 0), else_=1).asc(),
            StockBatch.receipt_date.asc(),
            StockBatch.id.asc(),
        )
        .with_for_update()
    )
    batches = (await db.execute(stmt_batches)).scalars().all()

    remaining_to_allocate = quantity
    total_financial_cost = Decimal("0.00")

    for batch in batches:
        if remaining_to_allocate <= Decimal("0.000"):
            break

        take_qty = min(remaining_to_allocate, batch.current_balance)
        batch.current_balance -= take_qty
        if batch.current_balance == Decimal("0.000"):
            batch.status = "DEPLETED"

        batch_amount = (take_qty * batch.purchase_rate).quantize(Decimal("0.01"))
        total_financial_cost += batch_amount

        allocation = MaterialIssueAllocation(
            issue_id=issue.id,
            batch_id=batch.id,
            allocated_quantity=take_qty,
            unit_rate=batch.purchase_rate,
            total_amount=batch_amount,
        )
        db.add(allocation)
        remaining_to_allocate -= take_qty

    # 7. Fallback if batches were slightly out of sync with remaining_stock (e.g. legacy records)
    if remaining_to_allocate > Decimal("0.000"):
        unit_rate = material.purchase_rate or Decimal("0.00")
        unbatched_amount = (remaining_to_allocate * unit_rate).quantize(Decimal("0.01"))
        total_financial_cost += unbatched_amount

    # 8. Decrement consolidated site stock
    material.remaining_stock -= quantity
    material.quantity_used += quantity

    # 9. Ind AS 2 Moving Weighted Average on Current On-Hand Stock (Area C)
    stmt_val = (
        select(ProjectMaterialValuation)
        .where(
            and_(
                ProjectMaterialValuation.project_id == project_id,
                ProjectMaterialValuation.material_master_id == material.material_master_id,
            )
        )
        .with_for_update()
    )
    val = (await db.execute(stmt_val)).scalar_one_or_none()

    if val and val.total_purchased_quantity > Decimal("0.000") and val.current_moving_weighted_average_rate > Decimal("0.00"):
        mwa_rate = val.current_moving_weighted_average_rate
    elif material.purchase_rate and material.purchase_rate > Decimal("0.00"):
        mwa_rate = material.purchase_rate
    elif quantity > 0:
        mwa_rate = (total_financial_cost / quantity).quantize(Decimal("0.01"))
    else:
        mwa_rate = Decimal("0.00")

    outward_cost = (quantity * mwa_rate).quantize(Decimal("0.01"))

    if val:
        rem_qty = max(Decimal("0.000"), val.total_purchased_quantity - quantity)
        rem_amt = max(Decimal("0.00"), val.total_purchased_amount - outward_cost)
        if rem_qty <= Decimal("0.000"):
            val.total_purchased_quantity = Decimal("0.000")
            val.total_purchased_amount = Decimal("0.00")
            val.current_moving_weighted_average_rate = Decimal("0.00")
        else:
            val.total_purchased_quantity = rem_qty
            val.total_purchased_amount = rem_amt
            val.current_moving_weighted_average_rate = (rem_amt / rem_qty).quantize(Decimal("0.01"))
        val.last_recalculated_at = datetime.utcnow()

    mwa_total_amount = outward_cost

    # 10. Financial Audit Ledger and MaterialTransaction
    mat_tx = MaterialTransaction(
        material_id=material.id,
        project_id=project_id,
        boq_item_id=boq_item_id,
        type=TransactionType.USAGE,
        quantity=quantity,
        rate=mwa_rate,
        total_amount=mwa_total_amount,
        reference_id=issue.issue_number,
        remarks=clean_remarks,
    )
    db.add(mat_tx)

    ledger_entry = MaterialLedger(
        material_id=material.id,
        project_id=project_id,
        boq_item_id=boq_item_id,
        type=TransactionType.USAGE,
        quantity=quantity,
        rate=mwa_rate,
        total_amount=mwa_total_amount,
        reference_id=issue.issue_number,
        remarks=clean_remarks,
    )
    db.add(ledger_entry)
    await db.flush()

    # P0: Live BOQ Actuals update if boq_item_id is linked
    if boq_item_id is not None:
        from app.utils.boq_calc import recalculate_boq_actuals
        try:
            await recalculate_boq_actuals(db, boq_id=boq_item_id, lock=True)
        except Exception as exc:
            logger.warning(f"Could not recalculate BOQ {boq_item_id} actuals: {exc}")

    # 11. Event Notifications (Area B & E)
    overrun_note = f" [BOM Overrun Reason: {clean_remarks}]" if is_bom_overrun and clean_remarks else ""
    await notify_company_stakeholders(
        db=db,
        company_id=company_id,
        project_id=project_id,
        actor_id=user_id,
        title=f"Material Issue Dispatched: {issue.issue_number}" + (" (BOM Limit Exceeded)" if is_bom_overrun else ""),
        message=f"MIN {issue.issue_number} of {quantity} units for {material.material_name} dispatched to {issued_to or 'Site'}.{overrun_note}",
        type="warning" if is_bom_overrun else "info",
        link=f"/inventory/issues/{issue.id}",
    )
    min_threshold = resolve_min_stock_threshold(material)
    if material.remaining_stock <= min_threshold:
        mat_link = f"/inventory/materials/{material.id}"
        recent_alert = (
            await db.execute(
                select(Notification.id)
                .where(
                    and_(
                        Notification.type == "alert",
                        Notification.link == mat_link,
                        Notification.title.like("Low Stock Alert%"),
                        Notification.created_at >= func.date_sub(func.now(), text("INTERVAL 60 MINUTE")),
                    )
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if recent_alert is None:
            severity = "CRITICAL" if material.remaining_stock <= Decimal("0.000") else "LOW"
            await notify_company_stakeholders(
                db=db,
                company_id=company_id,
                project_id=project_id,
                actor_id=user_id,
                title=f"Low Stock Alert ({severity}): {material.material_name}",
                message=f"Material '{material.material_name}' (Code: {material.material_code}) is {severity}: {material.remaining_stock} remaining (threshold {min_threshold}).",
                type="alert",
                link=mat_link,
            )

    await db.commit()
    await db.refresh(issue)
    return issue


async def return_material_from_site(
    db: AsyncSession,
    company_id: int,
    user_id: int,
    project_id: int,
    quantity: Decimal,
    material_id: Optional[int] = None,
    parent_issue_id: Optional[int] = None,
    work_order_id: Optional[int] = None,
    contractor_id: Optional[int] = None,
    boq_item_id: Optional[int] = None,
    returned_by: Optional[str] = None,
    idempotency_key: Optional[str] = None,
    remarks: Optional[str] = None,
) -> MaterialIssue:
    """
    Contractor / Site Material Return (MRN) back into site store inventory.
    Restores FIFO StockBatch balances, increments Material.remaining_stock,
    updates Ind AS 2 ProjectMaterialValuation, logs MaterialTransaction (RETURN),
    recalculates BOQ live actuals, and reduces Work Order net issued material cost.
    """
    if quantity <= Decimal("0.000"):
        raise AppError(status_code=400, message="Return quantity must be strictly greater than 0")

    if idempotency_key:
        existing_ret = (
            await db.execute(
                select(MaterialIssue)
                .options(selectinload(MaterialIssue.allocations), selectinload(MaterialIssue.material))
                .where(
                    and_(
                        MaterialIssue.company_id == company_id,
                        MaterialIssue.idempotency_key == idempotency_key,
                    )
                )
            )
        ).scalar_one_or_none()
        if existing_ret:
            return existing_ret

    project = await db.get(Project, project_id)
    if not project:
        raise NotFoundError(f"Project {project_id} not found")
    if project.company_id != company_id:
        raise AppError(status_code=403, message="Forbidden: Project belongs to a different company")

    parent_issue = None
    if parent_issue_id is not None:
        parent_issue = (
            await db.execute(
                select(MaterialIssue)
                .options(selectinload(MaterialIssue.allocations))
                .where(MaterialIssue.id == parent_issue_id)
                .with_for_update()
            )
        ).scalar_one_or_none()
        if not parent_issue or parent_issue.status != "ISSUED":
            raise NotFoundError(f"Issued Material Issue {parent_issue_id} not found")
        if parent_issue.project_id != project_id or parent_issue.company_id != company_id:
            raise AppError(status_code=400, message=f"Material Issue {parent_issue_id} does not belong to Project {project_id}")

        already_returned = (
            await db.scalar(
                select(func.coalesce(func.sum(MaterialIssue.quantity), Decimal("0.000"))).where(
                    MaterialIssue.parent_issue_id == parent_issue_id,
                    MaterialIssue.status == "RETURNED",
                )
            )
            or Decimal("0.000")
        )
        max_returnable = Decimal(str(parent_issue.quantity)) - Decimal(str(already_returned))
        if quantity > max_returnable:
            raise AppError(
                status_code=400,
                message=(
                    f"Return quantity ({quantity}) exceeds remaining returnable quantity ({max_returnable}) "
                    f"for Issue {parent_issue.issue_number} (Issued: {parent_issue.quantity}, Already Returned: {already_returned})."
                ),
            )

        if material_id is not None and material_id != parent_issue.material_id:
            raise AppError(status_code=400, message="material_id does not match the original Material Issue")
        material_id = parent_issue.material_id
        if work_order_id is None:
            work_order_id = parent_issue.work_order_id
        elif parent_issue.work_order_id is not None and work_order_id != parent_issue.work_order_id:
            raise AppError(status_code=400, message="work_order_id does not match the original Material Issue")
        if contractor_id is None:
            contractor_id = parent_issue.contractor_id
        if boq_item_id is None:
            boq_item_id = parent_issue.boq_item_id

    if material_id is None:
        raise AppError(status_code=400, message="material_id or parent_issue_id is required")

    if work_order_id is not None:
        from app.models.work_order import WorkOrder
        wo = await db.get(WorkOrder, work_order_id)
        if not wo:
            raise NotFoundError(f"Work Order {work_order_id} not found")
        if wo.project_id != project_id:
            raise AppError(status_code=400, message=f"Work Order {work_order_id} does not belong to Project {project_id}")
        if contractor_id is None and wo.contractor_id is not None:
            contractor_id = wo.contractor_id
        if boq_item_id is None and wo.boq_id is not None:
            boq_item_id = wo.boq_id

        if parent_issue is None:
            issued_wo = (
                await db.scalar(
                    select(func.coalesce(func.sum(MaterialIssue.quantity), Decimal("0.000"))).where(
                        MaterialIssue.work_order_id == work_order_id,
                        MaterialIssue.material_id == material_id,
                        MaterialIssue.status == "ISSUED",
                    )
                )
                or Decimal("0.000")
            )
            returned_wo = (
                await db.scalar(
                    select(func.coalesce(func.sum(MaterialIssue.quantity), Decimal("0.000"))).where(
                        MaterialIssue.work_order_id == work_order_id,
                        MaterialIssue.material_id == material_id,
                        MaterialIssue.status == "RETURNED",
                    )
                )
                or Decimal("0.000")
            )
            net_wo_held = Decimal(str(issued_wo)) - Decimal(str(returned_wo))
            if quantity > net_wo_held:
                raise AppError(
                    status_code=400,
                    message=(
                        f"Return quantity ({quantity}) exceeds unreturned material issued to Work Order #{work_order_id} "
                        f"({net_wo_held} remaining)."
                    ),
                )

    material = (
        await db.execute(
            select(Material)
            .where(and_(Material.id == material_id, Material.project_id == project_id, Material.is_deleted == False))
            .with_for_update()
        )
    ).scalar_one_or_none()
    if not material:
        raise NotFoundError(f"Material {material_id} not found on project {project_id}")

    return_number = await allocate_material_code(db, prefix="MRN", padding=5)

    savepoint = await db.begin_nested()
    try:
        ret_issue = MaterialIssue(
            issue_number=return_number,
            company_id=company_id,
            project_id=project_id,
            material_master_id=material.material_master_id,
            material_id=material.id,
            quantity=quantity,
            issue_type="RETURN",
            issued_to=returned_by,
            contractor_id=contractor_id,
            work_order_id=work_order_id,
            boq_item_id=boq_item_id,
            parent_issue_id=parent_issue_id,
            idempotency_key=idempotency_key,
            status="RETURNED",
            created_by_id=user_id,
            remarks=remarks,
        )
        db.add(ret_issue)
        await db.flush()
    except IntegrityError as e:
        await savepoint.rollback()
        if idempotency_key:
            existing_ret = (
                await db.execute(
                    select(MaterialIssue)
                    .options(selectinload(MaterialIssue.allocations))
                    .where(and_(MaterialIssue.company_id == company_id, MaterialIssue.idempotency_key == idempotency_key))
                )
            ).scalar_one_or_none()
            if existing_ret:
                return existing_ret
        raise AppError(status_code=409, message=f"Integrity conflict during material return: {e}")

    # Restore StockBatch balances & compute exact financial return amount
    remaining_to_restore = quantity
    total_return_amount = Decimal("0.00")

    if parent_issue and parent_issue.allocations:
        for orig_alloc in reversed(list(parent_issue.allocations)):
            if remaining_to_restore <= Decimal("0.000"):
                break
            batch = await db.get(StockBatch, orig_alloc.batch_id)
            if not batch:
                continue
            restore_qty = min(remaining_to_restore, Decimal(str(orig_alloc.allocated_quantity)))
            batch.current_balance += restore_qty
            batch.status = "ACTIVE"
            restore_amt = (restore_qty * Decimal(str(orig_alloc.unit_rate))).quantize(Decimal("0.01"))
            total_return_amount += restore_amt
            db.add(
                MaterialIssueAllocation(
                    issue_id=ret_issue.id,
                    batch_id=batch.id,
                    allocated_quantity=restore_qty,
                    unit_rate=orig_alloc.unit_rate,
                    total_amount=restore_amt,
                )
            )
            remaining_to_restore -= restore_qty

    stmt_val = (
        select(ProjectMaterialValuation)
        .where(
            and_(
                ProjectMaterialValuation.project_id == project_id,
                ProjectMaterialValuation.material_master_id == material.material_master_id,
            )
        )
        .with_for_update()
    )
    val = (await db.execute(stmt_val)).scalar_one_or_none()

    if remaining_to_restore > Decimal("0.000"):
        fallback_rate = (
            val.current_moving_weighted_average_rate
            if val and val.current_moving_weighted_average_rate > Decimal("0.00")
            else (material.purchase_rate or Decimal("0.00"))
        )
        fallback_amt = (remaining_to_restore * fallback_rate).quantize(Decimal("0.01"))
        total_return_amount += fallback_amt

        ret_batch = StockBatch(
            batch_number=f"RET-{return_number}",
            project_id=project_id,
            material_master_id=material.material_master_id,
            supplier_id=material.supplier_id,
            initial_quantity=remaining_to_restore,
            current_balance=remaining_to_restore,
            purchase_rate=fallback_rate,
            receipt_date=datetime.utcnow(),
            batch_source="RETURN",
            status="ACTIVE",
        )
        db.add(ret_batch)
        await db.flush()
        db.add(
            MaterialIssueAllocation(
                issue_id=ret_issue.id,
                batch_id=ret_batch.id,
                allocated_quantity=remaining_to_restore,
                unit_rate=fallback_rate,
                total_amount=fallback_amt,
            )
        )

    # Restore site Material stock
    material.remaining_stock += quantity
    material.quantity_used = max(Decimal("0.000"), (material.quantity_used or Decimal("0.000")) - quantity)

    # Restore Ind AS 2 Moving Weighted Average valuation
    if val:
        val.total_purchased_quantity += quantity
        val.total_purchased_amount += total_return_amount
        if val.total_purchased_quantity > Decimal("0.000"):
            val.current_moving_weighted_average_rate = (
                val.total_purchased_amount / val.total_purchased_quantity
            ).quantize(Decimal("0.01"))
        val.last_recalculated_at = datetime.utcnow()

    eff_rate = (total_return_amount / quantity).quantize(Decimal("0.01")) if quantity > Decimal("0.000") else Decimal("0.00")

    db.add(
        MaterialTransaction(
            material_id=material.id,
            project_id=project_id,
            boq_item_id=boq_item_id,
            type=TransactionType.ADJUSTMENT,
            issue_type=IssueType.SITE,
            quantity=quantity,
            rate=eff_rate,
            total_amount=total_return_amount,
            reference_id=ret_issue.issue_number,
            remarks=remarks,
        )
    )
    db.add(
        MaterialLedger(
            material_id=material.id,
            project_id=project_id,
            boq_item_id=boq_item_id,
            type=TransactionType.ADJUSTMENT,
            issue_type=IssueType.SITE,
            quantity=quantity,
            rate=eff_rate,
            total_amount=total_return_amount,
            reference_id=ret_issue.issue_number,
            remarks=remarks,
        )
    )
    await db.flush()

    if boq_item_id is not None:
        from app.utils.boq_calc import recalculate_boq_actuals
        try:
            await recalculate_boq_actuals(db, boq_id=boq_item_id, lock=True)
        except Exception as exc:
            logger.warning(f"Could not recalculate BOQ {boq_item_id} actuals on return: {exc}")

    await notify_company_stakeholders(
        db=db,
        company_id=company_id,
        project_id=project_id,
        actor_id=user_id,
        title=f"Material Returned to Store: {ret_issue.issue_number}",
        message=f"MRN {ret_issue.issue_number} of {quantity} units for {material.material_name} returned to store.",
        type="info",
        link=f"/inventory/issues/{ret_issue.id}",
    )

    await db.commit()
    await db.refresh(ret_issue)
    return ret_issue


async def get_material_issue(
    db: AsyncSession,
    issue_id: int,
) -> Optional[MaterialIssue]:
    """Retrieves a single MaterialIssue with its allocations and relationships."""
    stmt = (
        select(MaterialIssue)
        .options(
            selectinload(MaterialIssue.allocations).selectinload(MaterialIssueAllocation.batch),
            selectinload(MaterialIssue.material),
            selectinload(MaterialIssue.material_master),
            selectinload(MaterialIssue.project),
            selectinload(MaterialIssue.contractor),
            selectinload(MaterialIssue.created_by),
        )
        .where(MaterialIssue.id == issue_id)
    )
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def list_material_issues(
    db: AsyncSession,
    company_id: Optional[int] = None,
    project_id: Optional[int] = None,
    material_id: Optional[int] = None,
    work_order_id: Optional[int] = None,
    issue_type: Optional[str] = None,
    skip: int = 0,
    limit: int = 50,
) -> List[MaterialIssue]:
    """Lists Material Issues with filters."""
    stmt = (
        select(MaterialIssue)
        .options(
            selectinload(MaterialIssue.allocations),
            selectinload(MaterialIssue.material),
            selectinload(MaterialIssue.project),
        )
    )
    conditions = []
    if company_id:
        conditions.append(MaterialIssue.company_id == company_id)
    if project_id:
        conditions.append(MaterialIssue.project_id == project_id)
    if material_id:
        conditions.append(MaterialIssue.material_id == material_id)
    if work_order_id:
        conditions.append(MaterialIssue.work_order_id == work_order_id)
    if issue_type:
        conditions.append(MaterialIssue.issue_type == issue_type)

    if conditions:
        stmt = stmt.where(and_(*conditions))

    stmt = stmt.order_by(MaterialIssue.id.desc()).offset(skip).limit(limit)
    result = await db.execute(stmt)
    return result.scalars().all()


# ================= BULK OUTWARD UPLOAD =================

BULK_OUTWARD_TOKEN_PREFIX = "bulk_upload:outward:"
_bulk_outward_token_store: Dict[str, Dict[str, Any]] = {}
ALLOWED_BULK_ISSUE_TYPES = {
    "SITE_CONSUMPTION",
    "CONTRACTOR_ISSUE",
    "TRANSFER",
    "RETURN",
    "DAMAGE",
    "LOSS",
    "ADJUSTMENT",
    "SYSTEM",
    "SITE",
    "VENDOR",
}


def generate_bulk_outward_template() -> io.BytesIO:
    """Generates an Excel workbook template (.xlsx) for bulk outward material issues."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Bulk Outward Upload"

    headers = [
        "Project ID",
        "Material ID",
        "Quantity",
        "Issue Type",
        "Issued To",
        "Contractor ID",
        "BOQ Item ID",
        "Remarks",
    ]
    ws.append(headers)

    header_fill = PatternFill(start_color="1F497D", end_color="1F497D", fill_type="solid")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    ws.append([1, 101, 10.000, "SITE_CONSUMPTION", "Tower A Slab", "", "", "Routine slab dispatch"])

    for col in ws.columns:
        max_len = max(len(str(cell.value or "")) for cell in col)
        ws.column_dimensions[col[0].column_letter].width = max(max_len + 4, 16)

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return output


async def parse_and_validate_bulk_outward_file(
    db: AsyncSession,
    file_bytes: bytes,
    filename: str,
    company_id: int,
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Parses and validates Excel or CSV bulk outward material issue rows."""
    rows_data: List[Dict[str, Any]] = []
    errors: List[str] = []
    formula_flagged_rows: Dict[int, str] = {}

    if filename.lower().endswith(".xlsx"):
        try:
            formula_flagged_rows = scan_xlsx_formula_rows(file_bytes, numeric_cols={0, 1, 2, 5, 6})
            wb = await run_in_threadpool(load_workbook, io.BytesIO(file_bytes), data_only=True)
            ws = wb.active
            all_rows = list(ws.iter_rows(values_only=True))
            if not all_rows or len(all_rows) < 2:
                return [], ["Uploaded Excel file is empty or missing data rows."]
            for idx, row in enumerate(all_rows[1:], start=2):
                if not any(row) and idx not in formula_flagged_rows:
                    continue
                rows_data.append({
                    "row_num": idx,
                    "project_id": row[0] if len(row) > 0 else None,
                    "material_id": row[1] if len(row) > 1 else None,
                    "quantity": row[2] if len(row) > 2 else None,
                    "issue_type": row[3] if len(row) > 3 else None,
                    "issued_to": row[4] if len(row) > 4 else None,
                    "contractor_id": row[5] if len(row) > 5 else None,
                    "boq_item_id": row[6] if len(row) > 6 else None,
                    "remarks": row[7] if len(row) > 7 else None,
                })
        except Exception as e:
            return [], [f"Failed to read Excel file: {str(e)}"]
    else:
        try:
            text = file_bytes.decode("utf-8-sig", errors="replace")
            all_rows = list(csv.reader(text.splitlines()))
            if not all_rows or len(all_rows) < 2:
                return [], ["Uploaded CSV file is empty or missing data rows."]
            for idx, row in enumerate(all_rows[1:], start=2):
                if not any(row):
                    continue
                rows_data.append({
                    "row_num": idx,
                    "project_id": row[0] if len(row) > 0 else None,
                    "material_id": row[1] if len(row) > 1 else None,
                    "quantity": row[2] if len(row) > 2 else None,
                    "issue_type": row[3] if len(row) > 3 else None,
                    "issued_to": row[4] if len(row) > 4 else None,
                    "contractor_id": row[5] if len(row) > 5 else None,
                    "boq_item_id": row[6] if len(row) > 6 else None,
                    "remarks": row[7] if len(row) > 7 else None,
                })
        except Exception as e:
            return [], [f"Failed to read CSV file: {str(e)}"]

    validated_items: List[Dict[str, Any]] = []
    cumulative_mat_qty: Dict[int, Decimal] = {}

    for r in rows_data:
        row_num = r["row_num"]
        if row_num in formula_flagged_rows:
            errors.append(formula_flagged_rows[row_num])
            continue
        if (
            is_formula_injection_risk(r.get("project_id"))
            or is_formula_injection_risk(r.get("material_id"))
            or is_formula_injection_risk(r.get("quantity"))
            or is_formula_injection_risk(r.get("issue_type"), text_only=True)
            or is_formula_injection_risk(r.get("issued_to"), text_only=True)
            or is_formula_injection_risk(r.get("contractor_id"))
            or is_formula_injection_risk(r.get("boq_item_id"))
            or is_formula_injection_risk(r.get("remarks"), text_only=True)
        ):
            errors.append(f"Row {row_num}: Potentially dangerous spreadsheet formula or macro payload rejected.")
            continue

        try:
            pid = int(str(r["project_id"]).strip())
        except (ValueError, TypeError):
            errors.append(f"Row {row_num}: Invalid or missing Project ID.")
            continue

        try:
            mid = int(str(r["material_id"]).strip())
        except (ValueError, TypeError):
            errors.append(f"Row {row_num}: Invalid or missing Material ID.")
            continue

        try:
            qty = Decimal(str(r["quantity"]).strip())
            if qty <= Decimal("0"):
                errors.append(f"Row {row_num}: Issue quantity must be strictly greater than 0.")
                continue
        except (InvalidOperation, TypeError, ValueError):
            errors.append(f"Row {row_num}: Invalid quantity '{r['quantity']}'.")
            continue

        raw_type = str(r["issue_type"]).strip().upper() if r["issue_type"] is not None else ""
        if raw_type not in ALLOWED_BULK_ISSUE_TYPES:
            errors.append(
                f"Row {row_num}: Invalid Issue Type '{r['issue_type']}'. "
                f"Allowed: {', '.join(sorted(ALLOWED_BULK_ISSUE_TYPES))}."
            )
            continue

        contractor_id = None
        if r.get("contractor_id") is not None and str(r["contractor_id"]).strip() != "":
            try:
                contractor_id = int(str(r["contractor_id"]).strip())
            except (ValueError, TypeError):
                errors.append(f"Row {row_num}: Invalid Contractor ID '{r['contractor_id']}'.")
                continue

        boq_item_id = None
        if r.get("boq_item_id") is not None and str(r["boq_item_id"]).strip() != "":
            try:
                boq_item_id = int(str(r["boq_item_id"]).strip())
            except (ValueError, TypeError):
                errors.append(f"Row {row_num}: Invalid BOQ Item ID '{r['boq_item_id']}'.")
                continue

        proj = await db.get(Project, pid)
        if not proj:
            errors.append(f"Row {row_num}: Project {pid} does not exist.")
            continue
        if proj.company_id != company_id:
            errors.append(f"Row {row_num}: Project {pid} belongs to a different company.")
            continue

        mat = await db.get(Material, mid)
        if not mat or mat.is_deleted:
            errors.append(f"Row {row_num}: Material {mid} does not exist.")
            continue
        if mat.project_id != pid:
            errors.append(f"Row {row_num}: Material {mid} does not belong to Project {pid}.")
            continue

        projected_total = cumulative_mat_qty.get(mid, Decimal("0.000")) + qty
        if projected_total > (mat.remaining_stock or Decimal("0.000")):
            errors.append(
                f"Row {row_num}: Insufficient stock for material {mid} "
                f"(available: {mat.remaining_stock}, cumulative requested: {projected_total})."
            )
            continue
        cumulative_mat_qty[mid] = projected_total

        if contractor_id is not None:
            contractor = await db.get(Contractor, contractor_id)
            if not contractor or (contractor.company_id is not None and contractor.company_id != company_id):
                errors.append(f"Row {row_num}: Contractor {contractor_id} not found or forbidden.")
                continue

        validated_items.append({
            "row_number": row_num,
            "project_id": pid,
            "material_id": mid,
            "material_name": mat.material_name,
            "quantity": qty,
            "issue_type": raw_type,
            "issued_to": str(r["issued_to"]).strip() if r.get("issued_to") is not None and str(r["issued_to"]).strip() else None,
            "contractor_id": contractor_id,
            "boq_item_id": boq_item_id,
            "remarks": str(r["remarks"]).strip() if r.get("remarks") is not None and str(r["remarks"]).strip() else None,
        })

    return validated_items, errors


async def store_bulk_outward_token(
    token: str,
    items: List[Dict[str, Any]],
    ttl_seconds: int = 900,
    redis: Any = None,
    user_id: Optional[int] = None,
    company_id: Optional[int] = None,
) -> None:
    """Stores bulk outward preview token in shared Redis (or in-memory fallback)."""
    serialized = []
    for it in items:
        row = dict(it)
        if isinstance(row.get("quantity"), Decimal):
            row["quantity"] = str(row["quantity"])
        serialized.append(row)

    payload = {
        "items": serialized,
        "user_id": user_id,
        "company_id": company_id,
        "expires_at": datetime.utcnow().timestamp() + ttl_seconds,
    }
    if redis is not None:
        key = f"{BULK_OUTWARD_TOKEN_PREFIX}{token}"
        try:
            await redis.set(key, orjson.dumps(payload), ex=ttl_seconds)
            return
        except Exception as exc:
            logger.warning(f"Failed to store bulk outward token in Redis: {exc}")

    _bulk_outward_token_store[token] = {
        "items": items,
        "user_id": user_id,
        "company_id": company_id,
        "expires_at": datetime.utcnow().timestamp() + ttl_seconds,
    }


async def retrieve_and_consume_bulk_outward_token(
    token: str,
    redis: Any = None,
    user_id: Optional[int] = None,
    company_id: Optional[int] = None,
) -> Optional[List[Dict[str, Any]]]:
    """Atomically consumes a single-use bulk outward token using Lua GETDEL in Redis."""
    if not token or not isinstance(token, str):
        return None

    if redis is not None:
        key = f"{BULK_OUTWARD_TOKEN_PREFIX}{token}"
        try:
            raw = await redis.eval(LUA_ATOMIC_GETDEL, 1, key)
            if not raw:
                return None
            payload = orjson.loads(raw)
            if not payload or not isinstance(payload, dict):
                return None
            if company_id is not None and payload.get("company_id") is not None and payload["company_id"] != company_id:
                return None
            if user_id is not None and payload.get("user_id") is not None and payload["user_id"] != user_id:
                return None
            items = payload.get("items", [])
            for it in items:
                if "quantity" in it:
                    it["quantity"] = Decimal(str(it["quantity"]))
            return items
        except Exception as exc:
            logger.warning(f"Failed atomic Lua token consumption from Redis for bulk outward: {exc}")

    entry = _bulk_outward_token_store.pop(token, None)
    if not entry:
        return None
    if datetime.utcnow().timestamp() > entry.get("expires_at", 0):
        return None
    if company_id is not None and entry.get("company_id") is not None and entry["company_id"] != company_id:
        return None
    if user_id is not None and entry.get("user_id") is not None and entry["user_id"] != user_id:
        return None
    return entry.get("items")
