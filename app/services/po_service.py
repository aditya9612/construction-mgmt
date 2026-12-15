from datetime import datetime
from decimal import Decimal
from typing import List, Optional, Dict, Any, Tuple

from sqlalchemy import select, func, and_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.material import PurchaseOrder, Material, Supplier, SupplierMaterial
from app.models.purchase_order import PurchaseOrderItem
from app.models.project import Project, SiteRequest
from app.models.company import Company
from app.models.master_data import MaterialMaster, Unit
from app.models.inventory import GoodsReceiptNote
from app.models.user import ActivityLog, User
from app.services.sequence_service import allocate_material_code, allocate_material_codes
from app.services.notification_service import create_notification, notify_company_stakeholders
from app.utils.helpers import AppError, NotFoundError


_PLACEHOLDER_PO_NUMBERS = {"null", "none", "undefined", "string"}


def _normalize_custom_po_number(raw: Optional[str]) -> Optional[str]:
    """Treat blank or Swagger placeholder strings ('null', 'string', etc.) as omitted."""
    if raw is None:
        return None
    cleaned = str(raw).strip()
    if not cleaned or cleaned.lower() in _PLACEHOLDER_PO_NUMBERS:
        return None
    return cleaned


async def generate_po_number(db: AsyncSession) -> str:
    """Generates an atomic unique PO number using BusinessSequence."""
    return await allocate_material_code(db, prefix="PO", padding=5)


async def _validate_boq_budget_and_bom_caps(
    db: AsyncSession,
    boq_item_id: int,
    project_id: Optional[int],
    po_total_amount: Decimal,
    line_items: List[Dict[str, Any]],
    exclude_po_id: Optional[int] = None,
    overrun_reason: Optional[str] = None,
) -> bool:
    """
    Validates that a Purchase Order fits within:
    1) The remaining BOQ item cost budget (BOQ.total_cost), AND
    2) Any per-material BOM estimated quantity cap (BOQMaterialEstimate.total_estimated_quantity).
    If exceeded without `overrun_reason`, raises 400. When a valid `overrun_reason` is supplied,
    returns True so the PO can be submitted in CREATED status for explicit Admin/PM approval.
    """
    from app.models.boq import BOQ, BOQMaterialEstimate

    clean_reason = overrun_reason.strip() if overrun_reason and overrun_reason.strip() else None
    is_overrun = False

    boq = await db.get(BOQ, boq_item_id)
    if not boq:
        raise NotFoundError(f"BOQ item with ID {boq_item_id} not found")
    if project_id and boq.project_id != project_id:
        raise AppError(status_code=400, message=f"BOQ item {boq_item_id} does not belong to Project {project_id}")

    stmt_committed = select(
        func.coalesce(func.sum(PurchaseOrder.total_amount), Decimal("0.00"))
    ).where(
        PurchaseOrder.boq_item_id == boq_item_id,
        PurchaseOrder.status.notin_(["CANCELLED", "REJECTED"]),
        PurchaseOrder.is_deleted == False,
    )
    if exclude_po_id is not None:
        stmt_committed = stmt_committed.where(PurchaseOrder.id != exclude_po_id)

    already_committed = await db.scalar(stmt_committed) or Decimal("0.00")
    boq_budget = boq.total_cost or (boq.quantity * boq.unit_cost) or Decimal("0.00")

    if boq_budget > Decimal("0.00"):
        remaining_budget = boq_budget - already_committed
        if po_total_amount > remaining_budget:
            if clean_reason is None:
                raise AppError(
                    status_code=400,
                    message=(
                        f"Purchase Order total (₹{po_total_amount:.2f}) exceeds remaining BOQ budget (₹{remaining_budget:.2f}) "
                        f"for BOQ item '{boq.item_name}'. Total Budget: ₹{boq_budget:.2f}, Already Committed: ₹{already_committed:.2f}. "
                        f"Provide 'overrun_reason' to submit for approval."
                    ),
                )
            is_overrun = True

    bom_rows = (
        await db.execute(
            select(BOQMaterialEstimate).where(BOQMaterialEstimate.boq_item_id == boq_item_id)
        )
    ).scalars().all()

    if bom_rows and line_items:
        bom_by_master = {row.material_master_id: row for row in bom_rows}
        req_qty_by_master: Dict[int, Tuple[Decimal, str]] = {}
        for item in line_items:
            mm_id = item.get("mat_master_id")
            if mm_id is None:
                continue
            qty = Decimal(str(item.get("qty") or "0.000"))
            name = item.get("mat_name") or f"Material #{mm_id}"
            prev_qty, _ = req_qty_by_master.get(mm_id, (Decimal("0.000"), name))
            req_qty_by_master[mm_id] = (prev_qty + qty, name)

        for mm_id, (req_qty, mat_name) in req_qty_by_master.items():
            bom_est = bom_by_master.get(mm_id)
            if not bom_est or (bom_est.total_estimated_quantity or Decimal("0.000")) <= Decimal("0.000"):
                continue

            stmt_qty_ordered = (
                select(func.coalesce(func.sum(PurchaseOrderItem.quantity), Decimal("0.000")))
                .join(PurchaseOrder, PurchaseOrderItem.purchase_order_id == PurchaseOrder.id)
                .where(
                    PurchaseOrder.boq_item_id == boq_item_id,
                    PurchaseOrder.status.notin_(["CANCELLED", "REJECTED"]),
                    PurchaseOrder.is_deleted == False,
                    PurchaseOrderItem.is_deleted == False,
                    PurchaseOrderItem.material_master_id == mm_id,
                )
            )
            if exclude_po_id is not None:
                stmt_qty_ordered = stmt_qty_ordered.where(PurchaseOrder.id != exclude_po_id)

            already_ordered_qty = await db.scalar(stmt_qty_ordered) or Decimal("0.000")
            remaining_qty = bom_est.total_estimated_quantity - already_ordered_qty
            if req_qty > remaining_qty:
                if clean_reason is None:
                    raise AppError(
                        status_code=400,
                        message=(
                            f"Purchase Order quantity ({req_qty}) for '{mat_name}' exceeds remaining BOQ BOM limit ({remaining_qty}) "
                            f"for BOQ item '{boq.item_name}'. BOM Estimate: {bom_est.total_estimated_quantity}, Already Ordered: {already_ordered_qty}. "
                            f"Provide 'overrun_reason' to submit for approval."
                        ),
                    )
                is_overrun = True

    return is_overrun


async def _resolve_po_company_and_project(
    db: AsyncSession,
    company_id: Optional[int],
    project_id: Optional[int],
    is_company_wide: bool,
) -> int:
    """Validates tenant isolation and project/company scope for PO creation."""
    if not is_company_wide:
        if not project_id:
            raise AppError(status_code=400, message="Project ID is required for site-specific Purchase Orders")
        project = await db.get(Project, project_id)
        if not project:
            raise NotFoundError(f"Project with ID {project_id} not found")
        if project.company_id is None:
            raise AppError(status_code=400, message="Project must belong to a company")
        if company_id is not None and project.company_id != company_id:
            raise AppError(status_code=403, message="Forbidden: Project belongs to a different company")
        return project.company_id

    if not company_id:
        raise AppError(status_code=400, message="Tenant company_id is required for company-wide Purchase Orders")
    company = await db.get(Company, company_id)
    if not company:
        raise NotFoundError(f"Company with ID {company_id} not found")
    if project_id:
        project = await db.get(Project, project_id)
        if not project:
            raise NotFoundError(f"Project with ID {project_id} not found")
        if project.company_id is not None and project.company_id != company_id:
            raise AppError(status_code=403, message="Forbidden: Project belongs to a different company")
    return company_id


async def _assert_supplier_supplies_materials(
    db: AsyncSession,
    supplier: Supplier,
    material_master_ids: List[int],
    mat_names_by_id: Dict[int, str],
) -> None:
    """Enforce supplier catalog checks when the supplier has active catalog mappings.

    Progressive safety: legacy suppliers with zero configured mappings in
    `supplier_materials` continue to work without breaking existing workflows.
    Once a supplier has one or more active catalog entries, ordered materials
    must belong to that supplier's catalog.
    """
    if not material_master_ids:
        return

    mapped_ids = set(
        (
            await db.scalars(
                select(SupplierMaterial.material_master_id).where(
                    SupplierMaterial.supplier_id == supplier.id,
                    SupplierMaterial.is_active == True,
                )
            )
        ).all()
    )
    if not mapped_ids:
        return

    for mm_id in material_master_ids:
        if mm_id not in mapped_ids:
            mat_label = mat_names_by_id.get(mm_id, f"ID {mm_id}")
            raise AppError(
                status_code=400,
                message=(
                    f"Supplier '{supplier.supplier_name}' does not supply '{mat_label}' "
                    f"(Material Master ID {mm_id}). Assign this material to the supplier's catalog first."
                ),
            )


async def _validate_supplier_and_items(
    db: AsyncSession,
    effective_company_id: int,
    project_id: Optional[int],
    supplier_id: int,
    items: List[Dict[str, Any]],
) -> Tuple[Decimal, Decimal, List[Dict[str, Any]]]:
    """Validates supplier ownership and every line item before persisting a PO."""
    supplier = await db.get(Supplier, supplier_id)
    if not supplier:
        raise NotFoundError(f"Supplier with ID {supplier_id} not found")
    if supplier.company_id is not None and supplier.company_id != effective_company_id:
        raise AppError(status_code=403, message="Forbidden: Supplier belongs to a different company")

    if not items:
        raise AppError(status_code=400, message="Purchase Order must contain at least one line item")

    total_po_amount = Decimal("0.00")
    total_po_quantity = Decimal("0.000")
    validated_items: List[Dict[str, Any]] = []

    for item_data in items:
        qty = Decimal(str(item_data.get("quantity", "0.000")))
        rate = Decimal(str(item_data.get("rate", "0.00")))
        if qty <= Decimal("0.000") or rate <= Decimal("0.00"):
            raise AppError(status_code=400, message="Item quantity and rate must be greater than zero")
        item_total = (qty * rate).quantize(Decimal("0.01"))

        total_po_quantity += qty
        total_po_amount += item_total

        mat_master_id = item_data.get("material_master_id")
        mat_id = item_data.get("material_id")

        if not mat_master_id and not mat_id:
            raise AppError(status_code=400, message="A valid material_master_id is required for every line item")

        if mat_id:
            mat_record = await db.get(Material, mat_id)
            if not mat_record or mat_record.is_deleted:
                raise NotFoundError(f"Material with ID {mat_id} not found")
            if project_id and mat_record.project_id != project_id:
                raise AppError(status_code=400, message=f"Material {mat_id} does not belong to Project {project_id}")
            if mat_record.supplier_id != supplier_id:
                raise AppError(status_code=400, message=f"Material {mat_id} does not belong to Supplier {supplier_id}")
            if not mat_master_id:
                if not mat_record.material_master_id:
                    raise AppError(status_code=400, message=f"Material {mat_id} has no linked Material Master record")
                mat_master_id = mat_record.material_master_id
            elif mat_record.material_master_id and mat_record.material_master_id != mat_master_id:
                raise AppError(
                    status_code=400,
                    message=f"Material {mat_id} master ID {mat_record.material_master_id} does not match specified material_master_id {mat_master_id}"
                )

        mat_master = await db.get(MaterialMaster, mat_master_id)
        if not mat_master:
            raise NotFoundError(f"Material Master with ID {mat_master_id} not found")
        if not mat_master.is_active:
            raise AppError(status_code=400, message=f"Material Master '{mat_master.name}' is inactive")
        if mat_master.company_id is not None and mat_master.company_id != effective_company_id:
            raise AppError(status_code=403, message="Forbidden: Material Master belongs to a different company")

        req_mat_name = item_data.get("material_name")
        if req_mat_name and req_mat_name.strip() and req_mat_name.strip().lower() != mat_master.name.strip().lower():
            raise AppError(
                status_code=400,
                message=f"Material name '{req_mat_name}' conflicts with Material Master name '{mat_master.name}'"
            )

        unit_name = item_data.get("unit")
        if not unit_name and mat_master.unit_id:
            unit_obj = await db.get(Unit, mat_master.unit_id)
            if unit_obj:
                unit_name = unit_obj.name

        validated_items.append({
            "mat_master_id": mat_master.id,
            "mat_id": mat_id,
            "mat_name": mat_master.name,
            "qty": qty,
            "rate": rate,
            "item_total": item_total,
            "unit": unit_name,
        })

    await _assert_supplier_supplies_materials(
        db,
        supplier,
        [v["mat_master_id"] for v in validated_items],
        {v["mat_master_id"]: v["mat_name"] for v in validated_items},
    )

    return total_po_quantity, total_po_amount, validated_items


async def _validate_and_lock_site_request(
    db: AsyncSession,
    site_request_id: Optional[int],
    project_id: Optional[int],
) -> Optional[SiteRequest]:
    if site_request_id is None:
        return None
    site_req = (
        await db.execute(
            select(SiteRequest).where(SiteRequest.id == site_request_id).with_for_update()
        )
    ).scalar_one_or_none()
    if not site_req:
        raise NotFoundError(f"Site Request {site_request_id} not found")
    if project_id and site_req.project_id != project_id:
        raise AppError(status_code=400, message=f"Site Request {site_request_id} belongs to a different project")
    if site_req.status != "Approved":
        raise AppError(
            status_code=400,
            message=f"Site Request {site_request_id} must be 'Approved' before creating a Purchase Order (current status: '{site_req.status}').",
        )
    existing_po_for_req = await db.scalar(
        select(PurchaseOrder.id).where(
            PurchaseOrder.site_request_id == site_request_id,
            PurchaseOrder.status.notin_(["CANCELLED", "REJECTED"]),
            PurchaseOrder.is_deleted == False,
        )
    )
    if existing_po_for_req:
        raise AppError(
            status_code=400,
            message=f"Site Request {site_request_id} is already linked to active Purchase Order #{existing_po_for_req}.",
        )
    return site_req


async def _persist_single_po(
    db: AsyncSession,
    *,
    effective_company_id: int,
    user_id: int,
    supplier_id: int,
    project_id: Optional[int],
    is_company_wide: bool,
    boq_item_id: Optional[int],
    site_request_id: Optional[int],
    po_number: str,
    overrun_reason: Optional[str],
    is_overrun: bool,
    total_po_quantity: Decimal,
    total_po_amount: Decimal,
    validated_items: List[Dict[str, Any]],
) -> PurchaseOrder:
    first_item = validated_items[0]
    po = PurchaseOrder(
        company_id=effective_company_id,
        po_number=po_number,
        is_company_wide=is_company_wide,
        supplier_id=supplier_id,
        project_id=project_id,
        boq_item_id=boq_item_id,
        site_request_id=site_request_id,
        status="CREATED",
        material_id=first_item["mat_id"],
        material_name=first_item["mat_name"],
        rate=first_item["rate"],
        quantity=total_po_quantity,
        total_amount=total_po_amount,
        overrun_reason=overrun_reason,
    )
    db.add(po)
    await db.flush()

    for v_item in validated_items:
        db.add(
            PurchaseOrderItem(
                purchase_order_id=po.id,
                material_master_id=v_item["mat_master_id"],
                material_id=v_item["mat_id"],
                material_name=v_item["mat_name"],
                quantity=v_item["qty"],
                received_quantity=Decimal("0.000"),
                rate=v_item["rate"],
                total_amount=v_item["item_total"],
                unit=v_item["unit"],
                status="PENDING",
            )
        )

    if user_id and await db.scalar(select(User.id).where(User.id == user_id)):
        db.add(
            ActivityLog(
                action="CREATE_PO",
                entity="PurchaseOrder",
                entity_id=po.id,
                performed_by=user_id,
                details={
                    "po_number": po.po_number,
                    "project_id": po.project_id,
                    "overrun_reason": overrun_reason,
                },
            )
        )

    overrun_note = f" [BOQ Overrun Reason: {overrun_reason}]" if is_overrun and overrun_reason else ""
    await notify_company_stakeholders(
        db=db,
        company_id=po.company_id,
        project_id=po.project_id,
        actor_id=user_id,
        title=f"Purchase Order Created: {po.po_number}" + (" (Overrun Approval Required)" if is_overrun else ""),
        message=f"PO {po.po_number} with {len(validated_items)} item(s) created by User #{user_id}.{overrun_note}",
        type="warning" if is_overrun else "info",
        link=f"/procurement/po/{po.id}",
    )
    return po


async def create_purchase_order(
    db: AsyncSession,
    company_id: Optional[int],
    user_id: int,
    supplier_id: int,
    items: List[Dict[str, Any]],
    project_id: Optional[int] = None,
    is_company_wide: bool = False,
    boq_item_id: Optional[int] = None,
    site_request_id: Optional[int] = None,
    po_number: Optional[str] = None,
    overrun_reason: Optional[str] = None,
) -> PurchaseOrder:
    """
    Creates a multi-item Purchase Order with 100% backward compatibility
    for single-item legacy queries and VendorBill foreign keys.
    """
    effective_company_id = await _resolve_po_company_and_project(
        db, company_id, project_id, is_company_wide
    )
    total_po_quantity, total_po_amount, validated_items = await _validate_supplier_and_items(
        db, effective_company_id, project_id, supplier_id, items
    )

    po_number = _normalize_custom_po_number(po_number)
    if not po_number:
        po_number = await generate_po_number(db)
    else:
        existing_po = await db.scalar(
            select(PurchaseOrder.id).where(PurchaseOrder.po_number == po_number)
        )
        if existing_po:
            raise AppError(status_code=400, message=f"PO number '{po_number}' already exists")

    clean_overrun_reason = overrun_reason.strip() if overrun_reason and overrun_reason.strip() else None
    is_overrun = False
    if boq_item_id is not None:
        is_overrun = await _validate_boq_budget_and_bom_caps(
            db=db,
            boq_item_id=boq_item_id,
            project_id=project_id,
            po_total_amount=total_po_amount,
            line_items=validated_items,
            overrun_reason=clean_overrun_reason,
        )

    site_req = await _validate_and_lock_site_request(db, site_request_id, project_id)
    po = await _persist_single_po(
        db,
        effective_company_id=effective_company_id,
        user_id=user_id,
        supplier_id=supplier_id,
        project_id=project_id,
        is_company_wide=is_company_wide,
        boq_item_id=boq_item_id,
        site_request_id=site_request_id,
        po_number=po_number,
        overrun_reason=clean_overrun_reason,
        is_overrun=is_overrun,
        total_po_quantity=total_po_quantity,
        total_po_amount=total_po_amount,
        validated_items=validated_items,
    )
    if site_req is not None:
        site_req.status = "Converted"

    await db.flush()
    await db.commit()
    await db.refresh(po)
    return po


async def create_bulk_purchase_orders(
    db: AsyncSession,
    company_id: Optional[int],
    user_id: int,
    supplier_orders: List[Dict[str, Any]],
    project_id: Optional[int] = None,
    is_company_wide: bool = False,
    boq_item_id: Optional[int] = None,
    site_request_id: Optional[int] = None,
    overrun_reason: Optional[str] = None,
) -> List[PurchaseOrder]:
    """
    Atomically creates one PurchaseOrder per supplier inside a single transaction,
    enforcing combined BOQ budget & BOM cap checks across the whole batch.
    """
    if not supplier_orders:
        raise AppError(status_code=400, message="At least one supplier order is required")

    effective_company_id = await _resolve_po_company_and_project(
        db, company_id, project_id, is_company_wide
    )

    seen_suppliers: set[int] = set()
    custom_po_numbers: List[str] = []
    prepared_orders: List[Dict[str, Any]] = []
    combined_amount = Decimal("0.00")
    combined_items: List[Dict[str, Any]] = []

    for grp in supplier_orders:
        sup_id = grp["supplier_id"]
        if sup_id in seen_suppliers:
            raise AppError(
                status_code=400,
                message=f"Duplicate supplier_id {sup_id} in bulk Purchase Order request",
            )
        seen_suppliers.add(sup_id)

        tot_qty, tot_amt, v_items = await _validate_supplier_and_items(
            db, effective_company_id, project_id, sup_id, grp["items"]
        )
        combined_amount += tot_amt
        combined_items.extend(v_items)

        raw_po_num = _normalize_custom_po_number(grp.get("po_number"))
        if raw_po_num:
            if raw_po_num in custom_po_numbers:
                raise AppError(
                    status_code=400,
                    message=f"Duplicate PO number '{raw_po_num}' in bulk request",
                )
            custom_po_numbers.append(raw_po_num)

        grp_reason = grp.get("overrun_reason") or overrun_reason
        clean_reason = grp_reason.strip() if grp_reason and grp_reason.strip() else None

        prepared_orders.append(
            {
                "supplier_id": sup_id,
                "po_number": raw_po_num,
                "overrun_reason": clean_reason,
                "total_qty": tot_qty,
                "total_amt": tot_amt,
                "validated_items": v_items,
            }
        )

    if custom_po_numbers:
        existing_num = await db.scalar(
            select(PurchaseOrder.po_number).where(PurchaseOrder.po_number.in_(custom_po_numbers))
        )
        if existing_num:
            raise AppError(status_code=400, message=f"PO number '{existing_num}' already exists")

    batch_clean_reason = overrun_reason.strip() if overrun_reason and overrun_reason.strip() else None
    effective_boq_reason = batch_clean_reason or next(
        (p["overrun_reason"] for p in prepared_orders if p["overrun_reason"]), None
    )
    is_overrun = False
    if boq_item_id is not None:
        is_overrun = await _validate_boq_budget_and_bom_caps(
            db=db,
            boq_item_id=boq_item_id,
            project_id=project_id,
            po_total_amount=combined_amount,
            line_items=combined_items,
            overrun_reason=effective_boq_reason,
        )

    site_req = await _validate_and_lock_site_request(db, site_request_id, project_id)

    missing_num_count = sum(1 for p in prepared_orders if p["po_number"] is None)
    allocated_codes = (
        await allocate_material_codes(db, count=missing_num_count, prefix="PO", padding=5)
        if missing_num_count > 0
        else []
    )
    code_iter = iter(allocated_codes)

    created_pos: List[PurchaseOrder] = []
    for p in prepared_orders:
        po_num = p["po_number"] or next(code_iter)
        po = await _persist_single_po(
            db,
            effective_company_id=effective_company_id,
            user_id=user_id,
            supplier_id=p["supplier_id"],
            project_id=project_id,
            is_company_wide=is_company_wide,
            boq_item_id=boq_item_id,
            site_request_id=site_request_id,
            po_number=po_num,
            overrun_reason=p["overrun_reason"],
            is_overrun=is_overrun,
            total_po_quantity=p["total_qty"],
            total_po_amount=p["total_amt"],
            validated_items=p["validated_items"],
        )
        created_pos.append(po)

    if site_req is not None:
        site_req.status = "Converted"

    await db.flush()
    await db.commit()
    for po in created_pos:
        await db.refresh(po)
    return created_pos


async def apply_purchase_order_approval(
    db: AsyncSession,
    *,
    po: PurchaseOrder,
    user_id: int,
) -> None:
    """Apply PO approval metadata and notify company stakeholders within the active transaction."""
    po.status = "APPROVED"
    po.approved_by_id = user_id
    po.approved_at = datetime.utcnow()

    await notify_company_stakeholders(
        db=db,
        company_id=po.company_id,
        project_id=po.project_id,
        actor_id=user_id,
        title=f"Purchase Order Approved: {po.po_number}",
        message=f"PO {po.po_number} has been approved by User #{user_id}.",
        type="success",
        link=f"/procurement/po/{po.id}",
    )


async def approve_purchase_order(
    db: AsyncSession,
    po_id: int,
    user_id: int,
) -> PurchaseOrder:
    """Approves a created Purchase Order."""
    from app.models.approval import Approval

    stmt = (
        select(PurchaseOrder)
        .options(selectinload(PurchaseOrder.items))
        .where(
            PurchaseOrder.id == po_id,
            PurchaseOrder.is_deleted == False,
        )
        .with_for_update()
    )
    result = await db.execute(stmt)
    po = result.scalar_one_or_none()

    if not po:
        raise NotFoundError(f"Purchase Order {po_id} not found")

    if po.status not in ("CREATED", "PENDING"):
        raise AppError(status_code=400, message=f"Cannot approve Purchase Order in '{po.status}' status")

    await apply_purchase_order_approval(db, po=po, user_id=user_id)

    pending_approvals = (
        await db.scalars(
            select(Approval).where(
                func.lower(Approval.entity_type) == "purchase_order",
                Approval.entity_id == po.id,
                Approval.status == "Pending",
            )
        )
    ).all()
    for appr in pending_approvals:
        appr.status = "Approved"
        appr.approved_by = user_id

    await db.commit()
    await db.refresh(po)
    return po


async def get_purchase_order(
    db: AsyncSession,
    po_id: int,
) -> Optional[PurchaseOrder]:
    """Retrieves a single Purchase Order with relationships."""
    stmt = (
        select(PurchaseOrder)
        .options(
            selectinload(PurchaseOrder.items),
            selectinload(PurchaseOrder.supplier),
            selectinload(PurchaseOrder.project),
        )
        .where(
            PurchaseOrder.id == po_id,
            PurchaseOrder.is_deleted == False,
        )
    )
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def list_purchase_orders(
    db: AsyncSession,
    company_id: Optional[int] = None,
    project_id: Optional[int] = None,
    status: Optional[str] = None,
    skip: int = 0,
    limit: int = 50,
) -> List[PurchaseOrder]:
    """Lists purchase orders with filters."""
    stmt = (
        select(PurchaseOrder)
        .options(
            selectinload(PurchaseOrder.items),
            selectinload(PurchaseOrder.supplier),
            selectinload(PurchaseOrder.project),
        )
    )
    conditions = [PurchaseOrder.is_deleted == False]
    if company_id:
        conditions.append(PurchaseOrder.company_id == company_id)
    if project_id:
        conditions.append(PurchaseOrder.project_id == project_id)
    if status:
        conditions.append(PurchaseOrder.status == status)

    stmt = stmt.where(and_(*conditions)).order_by(PurchaseOrder.id.desc()).offset(skip).limit(limit)
    result = await db.execute(stmt)
    return result.scalars().all()


def recalculate_po_status(po: PurchaseOrder) -> str:
    """
    Authoritative PO status calculation across all inward, QC, and cancellation workflows.
    - CANCELLED PO remains CANCELLED.
    - Zero received quantity across all active items preserves APPROVED (if approved) or CREATED.
    - All active items fully received (received_quantity >= quantity) -> RECEIVED.
    - Some received quantity (any active item received_quantity > 0) but not all fully received -> PARTIALLY_RECEIVED.
    - Empty PO items collection preserves existing status (or CREATED/APPROVED).
    """
    if po.status == "CANCELLED":
        return "CANCELLED"

    active_items = [it for it in (po.items or []) if not it.is_deleted]
    if not active_items:
        return "APPROVED" if po.approved_by_id else (po.status or "CREATED")

    total_received = sum((it.received_quantity or Decimal("0.000")) for it in active_items)
    if total_received <= Decimal("0.000"):
        return "APPROVED" if po.approved_by_id else "CREATED"

    if all((it.received_quantity or Decimal("0.000")) >= it.quantity for it in active_items):
        return "RECEIVED"

    return "PARTIALLY_RECEIVED"


async def update_purchase_order(
    db: AsyncSession,
    po_id: int,
    user_id: int,
    company_id: Optional[int],
    update_data: Dict[str, Any],
) -> PurchaseOrder:
    """
    Updates an existing Purchase Order and synchronizes its line items.
    Enforces tenant isolation, Material Master validation, and strict status protection.
    """
    stmt = (
        select(PurchaseOrder)
        .options(
            selectinload(PurchaseOrder.items),
            selectinload(PurchaseOrder.supplier),
            selectinload(PurchaseOrder.project),
        )
        .where(
            PurchaseOrder.id == po_id,
            PurchaseOrder.is_deleted == False,
        )
        .with_for_update()
    )
    po = (await db.execute(stmt)).scalar_one_or_none()
    if not po or po.is_deleted:
        raise NotFoundError("PO not found")

    effective_company_id = company_id or po.company_id
    if company_id is not None and po.company_id is not None and po.company_id != company_id:
        raise AppError(status_code=403, message="Forbidden: Cross-company access is strictly prohibited")

    if po.status in ["PENDING", "APPROVED", "PARTIALLY_RECEIVED", "RECEIVED", "CANCELLED"]:
        raise AppError(
            status_code=400,
            message=f"Cannot edit a Purchase Order that is pending or approved.",
        )

    if any((it.received_quantity or Decimal("0.000")) > Decimal("0.000") for it in (po.items or [])):
        raise AppError(
            status_code=400,
            message="Cannot edit a Purchase Order that has received items.",
        )

    # 1. Project updates
    if "project_id" in update_data and update_data["project_id"] is not None:
        new_proj = await db.get(Project, update_data["project_id"])
        if not new_proj:
            raise NotFoundError("Project not found")
        if new_proj.company_id is not None and effective_company_id is not None and new_proj.company_id != effective_company_id:
            raise AppError(status_code=403, message="Forbidden: Project belongs to another company")
        po.project_id = update_data["project_id"]

    # 2. Supplier updates
    active_supplier: Optional[Supplier] = None
    if "supplier_id" in update_data and update_data["supplier_id"] is not None:
        new_sup = await db.get(Supplier, update_data["supplier_id"])
        if not new_sup or new_sup.is_deleted:
            raise NotFoundError("Supplier not found")
        if new_sup.company_id is not None and effective_company_id is not None and new_sup.company_id != effective_company_id:
            raise AppError(status_code=403, message="Forbidden: Supplier belongs to another company")
        po.supplier_id = update_data["supplier_id"]
        active_supplier = new_sup
    elif po.supplier_id is not None:
        active_supplier = await db.get(Supplier, po.supplier_id)

    if "boq_item_id" in update_data:
        po.boq_item_id = update_data["boq_item_id"]
    if "is_company_wide" in update_data and update_data["is_company_wide"] is not None:
        po.is_company_wide = update_data["is_company_wide"]
    if "po_number" in update_data and update_data["po_number"]:
        po.po_number = update_data["po_number"]
    if "overrun_reason" in update_data:
        raw_reason = update_data["overrun_reason"]
        po.overrun_reason = raw_reason.strip() if raw_reason and str(raw_reason).strip() else None

    # 3. Items updates
    if update_data.get("items") and len(update_data["items"]) > 0:
        validated_items = []
        total_qty = Decimal("0.000")
        total_amt = Decimal("0.00")

        for item_data in update_data["items"]:
            qty = Decimal(str(item_data.get("quantity", "0.000")))
            rate = Decimal(str(item_data.get("rate", "0.00")))
            if qty <= Decimal("0.000") or rate <= Decimal("0.00"):
                raise AppError(status_code=400, message="Item quantity and rate must be greater than zero")
            item_total = (qty * rate).quantize(Decimal("0.01"))
            total_qty += qty
            total_amt += item_total

            mat_master_id = item_data.get("material_master_id")
            mat_id = item_data.get("material_id")
            if not mat_master_id and not mat_id:
                raise AppError(status_code=400, message="A valid material_master_id is required for every line item")

            if mat_id:
                mat_record = await db.get(Material, mat_id)
                if not mat_record or mat_record.is_deleted:
                    raise NotFoundError(f"Material with ID {mat_id} not found")
                if po.project_id and mat_record.project_id != po.project_id:
                    raise AppError(status_code=400, message=f"Material {mat_id} does not belong to Project {po.project_id}")
                if mat_record.supplier_id != po.supplier_id:
                    raise AppError(status_code=400, message=f"Material {mat_id} does not belong to Supplier {po.supplier_id}")
                if not mat_master_id:
                    if not mat_record.material_master_id:
                        raise AppError(status_code=400, message=f"Material {mat_id} has no linked Material Master record")
                    mat_master_id = mat_record.material_master_id

            mat_master = await db.get(MaterialMaster, mat_master_id)
            if not mat_master:
                raise NotFoundError(f"Material Master with ID {mat_master_id} not found")
            if not mat_master.is_active:
                raise AppError(status_code=400, message=f"Material Master '{mat_master.name}' is inactive")
            if mat_master.company_id is not None and effective_company_id is not None and mat_master.company_id != effective_company_id:
                raise AppError(status_code=403, message="Forbidden: Material Master belongs to a different company")

            unit_name = item_data.get("unit")
            if not unit_name and mat_master.unit_id:
                unit_obj = await db.get(Unit, mat_master.unit_id)
                if unit_obj:
                    unit_name = unit_obj.name

            validated_items.append({
                "mat_master_id": mat_master.id,
                "mat_id": mat_id,
                "mat_name": mat_master.name,
                "qty": qty,
                "rate": rate,
                "item_total": item_total,
                "unit": unit_name,
            })

        if active_supplier is not None:
            await _assert_supplier_supplies_materials(
                db,
                active_supplier,
                [v["mat_master_id"] for v in validated_items],
                {v["mat_master_id"]: v["mat_name"] for v in validated_items},
            )

        for old_item in list(po.items or []):
            await db.delete(old_item)
        if po.items is not None:
            po.items.clear()

        for v in validated_items:
            new_it = PurchaseOrderItem(
                purchase_order_id=po.id,
                material_master_id=v["mat_master_id"],
                material_id=v["mat_id"],
                material_name=v["mat_name"],
                quantity=v["qty"],
                received_quantity=Decimal("0.000"),
                rate=v["rate"],
                total_amount=v["item_total"],
                unit=v["unit"],
                status="PENDING",
            )
            db.add(new_it)

        first = validated_items[0]
        po.material_id = first["mat_id"]
        po.material_name = first["mat_name"]
        po.rate = first["rate"]
        po.quantity = total_qty
        po.total_amount = total_amt
    else:
        # Legacy / single item direct update
        new_qty = Decimal(str(update_data["quantity"])) if "quantity" in update_data and update_data["quantity"] is not None else po.quantity
        new_rate = Decimal(str(update_data["rate"])) if "rate" in update_data and update_data["rate"] is not None else po.rate
        if (new_qty is not None and new_qty <= Decimal("0.000")) or (new_rate is not None and new_rate <= Decimal("0.00")):
            raise AppError(status_code=400, message="Invalid quantity or rate")

        mat_master_id = update_data.get("material_master_id")
        mat_id = update_data.get("material_id") or po.material_id

        if mat_id:
            mat_record = await db.get(Material, mat_id)
            if not mat_record or mat_record.is_deleted:
                raise NotFoundError(f"Material with ID {mat_id} not found")
            if po.project_id and mat_record.project_id != po.project_id:
                raise AppError(status_code=400, message="Material does not belong to project")
            if po.supplier_id and mat_record.supplier_id != po.supplier_id:
                raise AppError(status_code=400, message="Material does not belong to supplier")
            if not mat_master_id:
                mat_master_id = mat_record.material_master_id

        if mat_master_id:
            mat_master = await db.get(MaterialMaster, mat_master_id)
            if not mat_master or not mat_master.is_active:
                raise AppError(status_code=400, message="Linked Material Master record is invalid or inactive")
            if mat_master.company_id is not None and effective_company_id is not None and mat_master.company_id != effective_company_id:
                raise AppError(status_code=403, message="Forbidden: Material Master belongs to a different company")
            po.material_name = mat_master.name
        elif "material_name" in update_data and update_data["material_name"]:
            po.material_name = update_data["material_name"]

        if active_supplier is not None:
            check_ids: List[int] = []
            check_names: Dict[int, str] = {}
            if mat_master_id:
                check_ids.append(mat_master_id)
                check_names[mat_master_id] = po.material_name or f"ID {mat_master_id}"
            else:
                for it in (po.items or []):
                    if not it.is_deleted and it.material_master_id:
                        check_ids.append(it.material_master_id)
                        check_names[it.material_master_id] = it.material_name or f"ID {it.material_master_id}"
            await _assert_supplier_supplies_materials(db, active_supplier, check_ids, check_names)

        po.material_id = mat_id
        po.quantity = new_qty
        po.rate = new_rate
        if new_qty is not None and new_rate is not None:
            po.total_amount = (new_qty * new_rate).quantize(Decimal("0.01"))

        if po.items and len(po.items) > 0:
            first_item = po.items[0]
            if mat_master_id:
                first_item.material_master_id = mat_master_id
            if mat_id:
                first_item.material_id = mat_id
            first_item.material_name = po.material_name
            if new_qty:
                first_item.quantity = new_qty
            if new_rate:
                first_item.rate = new_rate
            if po.total_amount:
                first_item.total_amount = po.total_amount
        elif mat_master_id and new_qty and new_rate:
            new_item = PurchaseOrderItem(
                purchase_order_id=po.id,
                material_master_id=mat_master_id,
                material_id=mat_id,
                material_name=po.material_name or f"Material {mat_master_id}",
                quantity=new_qty,
                received_quantity=Decimal("0.000"),
                rate=new_rate,
                total_amount=po.total_amount or Decimal("0.00"),
                status="PENDING",
            )
            db.add(new_item)

    # P2 & Gap 5: Validate BOQ Budget & BOM Quantity Cap if po.boq_item_id is set
    if po.boq_item_id is not None:
        await db.flush()
        check_items = [
            {
                "mat_master_id": it.material_master_id,
                "mat_name": it.material_name,
                "qty": it.quantity,
            }
            for it in (
                await db.execute(
                    select(PurchaseOrderItem).where(
                        PurchaseOrderItem.purchase_order_id == po.id,
                        PurchaseOrderItem.is_deleted == False,
                    )
                )
            ).scalars().all()
        ]
        await _validate_boq_budget_and_bom_caps(
            db=db,
            boq_item_id=po.boq_item_id,
            project_id=po.project_id,
            po_total_amount=po.total_amount or Decimal("0.00"),
            line_items=check_items,
            exclude_po_id=po.id,
            overrun_reason=po.overrun_reason,
        )

    await db.flush()
    return po


async def delete_purchase_order(
    db: AsyncSession,
    po_id: int,
    user_id: int,
    company_id: Optional[int],
) -> Dict[str, Any]:
    """
    Safely soft-deletes a Purchase Order and its items if not approved or received.
    Enforces company isolation and checks for dependent GRNs or received stock.
    """
    stmt = (
        select(PurchaseOrder)
        .options(
            selectinload(PurchaseOrder.items),
        )
        .where(
            PurchaseOrder.id == po_id,
            PurchaseOrder.is_deleted == False,
        )
        .with_for_update()
    )
    po = (await db.execute(stmt)).scalar_one_or_none()
    if not po or po.is_deleted:
        raise NotFoundError("PO not found")

    if company_id is not None and po.company_id is not None and po.company_id != company_id:
        raise AppError(status_code=403, message="Forbidden: Cross-company access is strictly prohibited")

    if po.status in ["PENDING", "APPROVED"]:
        raise AppError(
            status_code=400,
            message="Cannot delete a Purchase Order that is pending or approved.",
        )
    if po.status in ["PARTIALLY_RECEIVED", "RECEIVED"]:
        raise AppError(
            status_code=400,
            message=f"Cannot delete a Purchase Order that has received items (status: {po.status}).",
        )

    # Check dependent GRNs
    grn_stmt = (
        select(GoodsReceiptNote.id)
        .where(
            GoodsReceiptNote.purchase_order_id == po_id,
            GoodsReceiptNote.status != "CANCELLED",
        )
        .limit(1)
    )
    if (await db.execute(grn_stmt)).scalar_one_or_none():
        raise AppError(
            status_code=400,
            message="Cannot delete Purchase Order with associated Goods Receipt Notes (GRN).",
        )

    if any((it.received_quantity or Decimal("0.000")) > Decimal("0.000") for it in (po.items or [])):
        raise AppError(
            status_code=400,
            message="Cannot delete a Purchase Order that has received items.",
        )

    po.is_deleted = True
    po.status = "CANCELLED"
    for item in (po.items or []):
        item.is_deleted = True

    await db.flush()
    return {
        "success": True,
        "message": "Purchase order deleted successfully",
        "resource_id": po_id,
    }

