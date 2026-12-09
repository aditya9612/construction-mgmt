from typing import List, Optional
from fastapi import APIRouter, Depends, Query, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.core.dependencies import get_current_active_user, require_permission, get_request_redis
from app.models.user import User
from app.schemas.inventory_workflow import (
    PurchaseOrderCreate,
    PurchaseOrderUpdate,
    PurchaseOrderOut,
    PurchaseOrderBulkCreate,
    PurchaseOrderBulkOut,
)
from app.schemas.material import MessageResponse
from app.services.po_service import (
    create_purchase_order,
    create_bulk_purchase_orders,
    approve_purchase_order,
    get_purchase_order,
    list_purchase_orders,
    update_purchase_order,
    delete_purchase_order,
)
from app.cache.redis import bump_cache_version
from app.utils.helpers import NotFoundError

VERSION_KEY = "cache_version:materials"
DASHBOARD_VERSION_KEY = "dashboard_version"

router = APIRouter(prefix="/purchase-orders", tags=["Purchase Orders Workflow"])


def _enforce_company_isolation(current_user: User, target_company_id: Optional[int]) -> Optional[int]:
    """Area F: Strict Tenant Isolation Gatekeeper."""
    if getattr(current_user, "is_super_admin", False):
        return target_company_id or current_user.company_id
    if not current_user.company_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: User is not associated with any company",
        )
    if target_company_id is not None and current_user.company_id != target_company_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Cross-company access is strictly prohibited",
        )
    return current_user.company_id


@router.post("/create", response_model=PurchaseOrderOut, status_code=status.HTTP_201_CREATED)
async def create_po_endpoint(
    payload: PurchaseOrderCreate,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_permission("po.create")),
):
    """Creates a multi-item Purchase Order with single-item backward compatibility."""
    eff_comp = _enforce_company_isolation(current_user, payload.company_id)
    if payload.is_company_wide and not eff_comp:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Tenant company_id is required for company-wide Purchase Orders",
        )
    items_dicts = [item.model_dump() for item in payload.items]
    po = await create_purchase_order(
        db=db,
        company_id=eff_comp,
        user_id=current_user.id,
        supplier_id=payload.supplier_id,
        items=items_dicts,
        project_id=payload.project_id,
        is_company_wide=payload.is_company_wide,
        boq_item_id=payload.boq_item_id,
        site_request_id=payload.site_request_id,
        po_number=payload.po_number,
        overrun_reason=payload.overrun_reason,
    )
    return po


@router.post("/create-bulk", response_model=PurchaseOrderBulkOut, status_code=status.HTTP_201_CREATED)
async def create_bulk_po_endpoint(
    payload: PurchaseOrderBulkCreate,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_permission("po.create")),
):
    """Creates one atomic Purchase Order per supplier across multiple suppliers."""
    eff_comp = _enforce_company_isolation(current_user, payload.company_id)
    if payload.is_company_wide and not eff_comp:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Tenant company_id is required for company-wide Purchase Orders",
        )

    if payload.supplier_orders is not None:
        orders_payload = [
            {
                "supplier_id": grp.supplier_id,
                "po_number": grp.po_number,
                "overrun_reason": grp.overrun_reason,
                "items": [item.model_dump() for item in grp.items],
            }
            for grp in payload.supplier_orders
        ]
    else:
        shared_items = [item.model_dump() for item in (payload.items or [])]
        orders_payload = [
            {
                "supplier_id": sid,
                "items": shared_items,
            }
            for sid in (payload.supplier_ids or [])
        ]

    created_pos = await create_bulk_purchase_orders(
        db=db,
        company_id=eff_comp,
        user_id=current_user.id,
        supplier_orders=orders_payload,
        project_id=payload.project_id,
        is_company_wide=payload.is_company_wide,
        boq_item_id=payload.boq_item_id,
        site_request_id=payload.site_request_id,
        overrun_reason=payload.overrun_reason,
    )
    return PurchaseOrderBulkOut(
        created_count=len(created_pos),
        purchase_orders=created_pos,
    )


@router.post("/{po_id}/approve", response_model=PurchaseOrderOut)
async def approve_po_endpoint(
    po_id: int,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_permission("po.approve")),
):
    """Approves a created Purchase Order."""
    po = await get_purchase_order(db=db, po_id=po_id)
    if not po:
        raise NotFoundError(f"Purchase Order {po_id} not found")
    _enforce_company_isolation(current_user, po.company_id)
    return await approve_purchase_order(db=db, po_id=po_id, user_id=current_user.id)


@router.get("/list", response_model=List[PurchaseOrderOut])
async def list_po_endpoint(
    company_id: Optional[int] = Query(None),
    project_id: Optional[int] = Query(None),
    status: Optional[str] = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_permission("po.view")),
):
    """Lists purchase orders with filters."""
    eff_comp = _enforce_company_isolation(current_user, company_id)
    return await list_purchase_orders(
        db=db,
        company_id=eff_comp,
        project_id=project_id,
        status=status,
        skip=skip,
        limit=limit,
    )


@router.get("/{po_id}", response_model=PurchaseOrderOut)
async def get_po_endpoint(
    po_id: int,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_permission("po.view")),
):
    """Retrieves a single Purchase Order with items."""
    po = await get_purchase_order(db=db, po_id=po_id)
    if not po:
        raise NotFoundError(f"Purchase Order {po_id} not found")
    _enforce_company_isolation(current_user, po.company_id)
    return po


@router.put("/{po_id}", response_model=PurchaseOrderOut)
async def update_po_endpoint(
    po_id: int,
    payload: PurchaseOrderUpdate,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_permission("po.edit")),
    redis=Depends(get_request_redis),
):
    """Updates an existing Purchase Order."""
    eff_comp = _enforce_company_isolation(current_user, None)
    update_dict = payload.model_dump(exclude_unset=True)
    po = await update_purchase_order(
        db=db,
        po_id=po_id,
        user_id=current_user.id,
        company_id=eff_comp,
        update_data=update_dict,
    )
    if redis:
        await bump_cache_version(redis, VERSION_KEY)
        await bump_cache_version(redis, DASHBOARD_VERSION_KEY)
    return po


@router.delete("/{po_id}", response_model=MessageResponse)
async def delete_po_endpoint(
    po_id: int,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_permission("po.delete")),
    redis=Depends(get_request_redis),
):
    """Soft deletes/cancels a Purchase Order if not pending, approved, or received."""
    eff_comp = _enforce_company_isolation(current_user, None)
    res = await delete_purchase_order(
        db=db,
        po_id=po_id,
        user_id=current_user.id,
        company_id=eff_comp,
    )
    if redis:
        await bump_cache_version(redis, VERSION_KEY)
        await bump_cache_version(redis, DASHBOARD_VERSION_KEY)
    return MessageResponse(
        success=res["success"],
        message=res["message"],
        resource_id=res["resource_id"],
    )
