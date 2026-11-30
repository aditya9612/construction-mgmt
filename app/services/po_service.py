from datetime import datetime
from decimal import Decimal
from typing import List, Optional, Dict, Any

from sqlalchemy import select, func, and_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.material import PurchaseOrder, Material, Supplier
from app.models.purchase_order import PurchaseOrderItem
from app.models.project import Project
from app.models.company import Company
from app.models.master_data import MaterialMaster
from app.services.sequence_service import allocate_material_code
from app.services.notification_service import create_notification, notify_company_stakeholders
from app.utils.helpers import AppError, NotFoundError


async def generate_po_number(db: AsyncSession) -> str:
    """Generates an atomic unique PO number using BusinessSequence."""
    return await allocate_material_code(db, prefix="PO", padding=5)


async def create_purchase_order(
    db: AsyncSession,
    company_id: Optional[int],
    user_id: int,
    supplier_id: int,
    items: List[Dict[str, Any]],
    project_id: Optional[int] = None,
    is_company_wide: bool = False,
    boq_item_id: Optional[int] = None,
    po_number: Optional[str] = None,
) -> PurchaseOrder:
    """
    Creates a multi-item Purchase Order with 100% backward compatibility
    for single-item legacy queries and VendorBill foreign keys.
    """
    # 1. Tenant & Project Validation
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
        effective_company_id = project.company_id
    else:
        effective_company_id = company_id
        if not effective_company_id:
            raise AppError(status_code=400, message="Tenant company_id is required for company-wide Purchase Orders")
        company = await db.get(Company, effective_company_id)
        if not company:
            raise NotFoundError(f"Company with ID {effective_company_id} not found")
        if project_id:
            project = await db.get(Project, project_id)
            if not project:
                raise NotFoundError(f"Project with ID {project_id} not found")
            if project.company_id is not None and project.company_id != effective_company_id:
                raise AppError(status_code=403, message="Forbidden: Project belongs to a different company")

    # 2. Supplier Validation
    supplier = await db.get(Supplier, supplier_id)
    if not supplier:
        raise NotFoundError(f"Supplier with ID {supplier_id} not found")
    if supplier.company_id is not None and supplier.company_id != effective_company_id:
        raise AppError(status_code=403, message="Forbidden: Supplier belongs to a different company")

    if not items:
        raise AppError(status_code=400, message="Purchase Order must contain at least one line item")

    # 3. Sequence generation if po_number not explicitly passed
    if not po_number:
        po_number = await generate_po_number(db)

    # 4. Calculate totals & single-item backward compatibility fields
    total_po_amount = Decimal("0.00")
    total_po_quantity = Decimal("0.000")

    first_item = items[0]
    first_material_id = first_item.get("material_id")
    first_material_name = first_item.get("material_name", "")
    first_rate = Decimal(str(first_item.get("rate", "0.00")))

    po = PurchaseOrder(
        company_id=effective_company_id,
        po_number=po_number,
        is_company_wide=is_company_wide,
        supplier_id=supplier_id,
        project_id=project_id,
        boq_item_id=boq_item_id,
        status="CREATED",
        material_id=first_material_id,
        material_name=first_material_name,
        rate=first_rate,
        quantity=Decimal("0.000"),
        total_amount=Decimal("0.00"),
    )
    db.add(po)
    await db.flush()

    for item_data in items:
        qty = Decimal(str(item_data.get("quantity", "0.000")))
        rate = Decimal(str(item_data.get("rate", "0.00")))
        item_total = (qty * rate).quantize(Decimal("0.01"))

        total_po_quantity += qty
        total_po_amount += item_total

        mat_master_id = item_data.get("material_master_id")
        mat_id = item_data.get("material_id")
        if mat_id and not mat_master_id:
            mat_record = await db.get(Material, mat_id)
            if mat_record and mat_record.material_master_id:
                mat_master_id = mat_record.material_master_id

        if not mat_master_id and item_data.get("material_name"):
            clean_name = str(item_data["material_name"]).strip()
            mat_master_stmt = select(MaterialMaster.id).where(MaterialMaster.name == clean_name).limit(1)
            matched_master_id = (await db.execute(mat_master_stmt)).scalar_one_or_none()
            if matched_master_id:
                mat_master_id = matched_master_id

        po_item = PurchaseOrderItem(
            purchase_order_id=po.id,
            material_master_id=mat_master_id,
            material_id=mat_id,
            material_name=item_data.get("material_name", "Material"),
            quantity=qty,
            received_quantity=Decimal("0.000"),
            rate=rate,
            total_amount=item_total,
            unit=item_data.get("unit"),
            status="PENDING",
        )
        db.add(po_item)

    po.quantity = total_po_quantity
    po.total_amount = total_po_amount

    await notify_company_stakeholders(
        db=db,
        company_id=po.company_id,
        project_id=po.project_id,
        actor_id=user_id,
        title=f"Purchase Order Created: {po.po_number}",
        message=f"PO {po.po_number} with {len(items)} item(s) created by User #{user_id}.",
        type="info",
        link=f"/procurement/po/{po.id}",
    )

    await db.flush()
    await db.commit()
    await db.refresh(po)
    return po


async def approve_purchase_order(
    db: AsyncSession,
    po_id: int,
    user_id: int,
) -> PurchaseOrder:
    """Approves a created Purchase Order."""
    stmt = (
        select(PurchaseOrder)
        .options(selectinload(PurchaseOrder.items))
        .where(PurchaseOrder.id == po_id)
        .with_for_update()
    )
    result = await db.execute(stmt)
    po = result.scalar_one_or_none()

    if not po:
        raise NotFoundError(f"Purchase Order {po_id} not found")

    if po.status not in ("CREATED", "PENDING"):
        raise AppError(status_code=400, message=f"Cannot approve Purchase Order in '{po.status}' status")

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
        .where(PurchaseOrder.id == po_id)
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

