from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db_session
from app.core.dependencies import (
    get_current_active_user,
    get_effective_user_permissions,
    has_permission,
    require_permission,
)
from app.models.user import User
from app.schemas.inventory_workflow import (
    CancellationOTPRequest,
    CancellationOTPVerify,
    CancellationRequestListItemOut,
    CancellationRequestOut,
)
from app.services.cancellation_service import (
    list_cancellation_requests,
    request_cancellation_otp,
    verify_and_execute_cancellation,
)

router = APIRouter(prefix="/cancellation", tags=["Document OTP Cancellation"])


async def _require_cancel_view_permission(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
) -> User:
    """Allows both Makers (cancel.request) and Checkers (cancel.approve) to list cancellation requests."""
    if getattr(current_user, "is_super_admin", False) is True:
        return current_user
    perms = await get_effective_user_permissions(db, current_user)
    if has_permission(perms, "transaction.cancel.approve") or has_permission(perms, "transaction.cancel.request"):
        return current_user
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={
            "message": "Insufficient permissions",
            "required": ["transaction.cancel.approve", "transaction.cancel.request"],
            "missing": ["transaction.cancel.approve"],
        },
    )


def _enforce_company_isolation(current_user: User, target_company_id: Optional[int]) -> int:
    """Area F: Strict Tenant Isolation Gatekeeper."""
    if getattr(current_user, "is_super_admin", False):
        return target_company_id or current_user.company_id or 1
    if target_company_id is not None and current_user.company_id != target_company_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Cross-company access is strictly prohibited",
        )
    return current_user.company_id


@router.post("/request-otp", status_code=status.HTTP_201_CREATED)
async def request_otp_endpoint(
    payload: CancellationOTPRequest,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_permission("transaction.cancel.request")),
):
    """
    Maker step: Requests a cancellation OTP for PO, GRN, MIN, or Daily Stock.
    Dispatches cryptographic OTP securely out-of-band to designated checkers.
    """
    eff_comp = _enforce_company_isolation(current_user, payload.company_id)
    req, _raw_otp = await request_cancellation_otp(
        db=db,
        company_id=eff_comp,
        user_id=current_user.id,
        document_type=payload.document_type,
        document_id=payload.document_id,
        reason=payload.reason,
    )
    return {
        "message": "Cancellation OTP requested successfully and dispatched to authorized checkers.",
        "request_id": req.id,
        "document_type": req.document_type,
        "document_id": req.document_id,
        "document_number": req.document_number,
        "expires_at": req.expires_at.isoformat(),
        "status": req.status,
    }


@router.post("/verify-otp", response_model=CancellationRequestOut)
async def verify_otp_endpoint(
    payload: CancellationOTPVerify,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_permission("transaction.cancel.approve")),
):
    """
    Checker step: Verifies keyed HMAC-SHA256 OTP and executes atomic stock reversal.
    Strict 2-person rule enforced: Checker cannot be the Maker.
    """
    eff_comp = _enforce_company_isolation(current_user, payload.company_id)
    return await verify_and_execute_cancellation(
        db=db,
        company_id=eff_comp,
        user_id=current_user.id,
        request_id=payload.request_id,
        otp=payload.otp,
    )


@router.get("/requests", response_model=List[CancellationRequestListItemOut])
async def list_cancellation_requests_endpoint(
    company_id: Optional[int] = Query(None),
    status_filter: Optional[str] = Query(
        None,
        alias="status",
        description="Filter by status: PENDING, VERIFIED, EXPIRED, FAILED, CANCELLED",
    ),
    document_type: Optional[str] = Query(
        None,
        description="Filter by document type: PO, GRN, MIN, DAILY_STOCK",
    ),
    pending_only: bool = Query(
        False,
        description="Only return active non-expired PENDING requests",
    ),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(_require_cancel_view_permission),
):
    """
    Lists OTP cancellation requests for the tenant company with request_id,
    document info, requester/verifier names, and whether the current user can approve.
    """
    eff_comp = _enforce_company_isolation(current_user, company_id)
    return await list_cancellation_requests(
        db=db,
        company_id=eff_comp,
        current_user_id=current_user.id,
        status_filter=status_filter,
        document_type=document_type,
        pending_only=pending_only,
        limit=limit,
        offset=offset,
    )
