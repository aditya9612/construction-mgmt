import os
from fastapi import APIRouter, Depends, File, Form , HTTPException, UploadFile, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.db.session import get_db_session
from app.models.settings import CompanySettings, UserSettings
from app.schemas.settings import CompanySettingsOut, CompanySettingsUpdate, UserSettingsUpdate, UserSettingsOut
from app.models.user import User, ActivityLog, UserRole
from app.core.dependencies import get_current_active_user, require_permission, get_request_redis
from app.schemas.user import UserOut
from datetime import date
from typing import Optional
from app.core.validators import (
    validate_and_save_image,
    validate_full_name,
    validate_pan,
    validate_aadhaar,
    validate_joining_date,
)

router = APIRouter(prefix="/settings", tags=["Settings"])


#  GET SETTINGS
@router.get("", response_model=UserSettingsOut)
async def get_settings(
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    obj = await db.scalar(
        select(UserSettings).where(UserSettings.user_id == current_user.id)
    )

    if not obj:
        obj = UserSettings(user_id=current_user.id)
        db.add(obj)
        await db.commit()
        await db.refresh(obj)

    return obj


#  UPDATE SETTINGS
@router.put("", response_model=UserSettingsOut)
async def update_settings(
    payload: UserSettingsUpdate,
    current_user: User = Depends(get_current_active_user),
    db: AsyncSession = Depends(get_db_session),
):
    if payload.default_project_id is not None and current_user.role == UserRole.CLIENT.value:
        from app.models.project import Project, ProjectMember
        from app.models.quotation import QuotationMaster

        member_match = await db.scalar(
            select(ProjectMember).where(
                ProjectMember.project_id == payload.default_project_id,
                ProjectMember.user_id == current_user.id,
            )
        )
        if not member_match:
            quotation_match = await db.scalar(
                select(QuotationMaster).where(
                    QuotationMaster.project_id == payload.default_project_id,
                    QuotationMaster.client_user_id == current_user.id,
                )
            )
            if not quotation_match:
                raise HTTPException(
                    status_code=400,
                    detail="Selected project is not assigned to this client.",
                )

    obj = await db.scalar(
        select(UserSettings).where(UserSettings.user_id == current_user.id)
    )

    if not obj:
        obj = UserSettings(user_id=current_user.id)
        db.add(obj)

    for k, v in payload.model_dump(exclude_unset=True).items():
        setattr(obj, k, v)

    await db.commit()
    await db.refresh(obj)

    return obj


PROFILE_UPLOAD_DIR = "uploads/profile"

os.makedirs(
    PROFILE_UPLOAD_DIR,
    exist_ok=True
)

from uuid import uuid4
from app.api.user import log_user_changes, log_activity

@router.put(
    "/profile",
    response_model=UserOut
)
async def update_profile(

    # =========================================
    # FORM FIELDS
    # =========================================

    full_name: Optional[str] = Form(None),

    address: Optional[str] = Form(None),

    pan_number: Optional[str] = Form(None),

    aadhaar_number: Optional[str] = Form(None),

    designation: Optional[str] = Form(None),

    # =========================================
    # FILE
    # =========================================

    profile_image: UploadFile = File(None),

    # =========================================
    # REMOVE PROFILE IMAGE
    # =========================================

    remove_profile_image: bool = Form(False),

    current_user: User = Depends(get_current_active_user),

    db: AsyncSession = Depends(get_db_session),
):

    # =========================================
    # NORMALIZE EMPTY STRINGS
    # =========================================

    full_name = full_name or None
    address = address or None
    pan_number = pan_number or None
    aadhaar_number = aadhaar_number or None
    designation = designation or None

    data_for_audit = {}
    updated_fields = []

    # =========================================
    # VALIDATE + PREPARE TEXT FIELDS
    # =========================================

    try:
        if full_name is not None:
            data_for_audit["full_name"] = validate_full_name(
                full_name
            )

        if address is not None:
            data_for_audit["address"] = address.strip()

        if pan_number is not None:
            data_for_audit["pan_number"] = validate_pan(
                pan_number
            )

        if aadhaar_number is not None:
            data_for_audit["aadhaar_number"] = validate_aadhaar(
                aadhaar_number
            )

        if designation is not None:
            data_for_audit["designation"] = designation.strip()

    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))

    # =========================================
    # VALIDATE IMAGE REQUEST
    # =========================================

    if remove_profile_image and profile_image is not None:
        raise HTTPException(
            status_code=400,
            detail="Cannot remove and upload a profile image in the same request."
        )

    # =========================================
    # PROFILE IMAGE
    # =========================================

    old_image_path = current_user.profile_image

    if remove_profile_image:
        data_for_audit["profile_image"] = None

    elif profile_image is not None:

        file_path = await validate_and_save_image(
            file=profile_image,
            upload_dir=PROFILE_UPLOAD_DIR,
            prefix="profile"
        )

        data_for_audit["profile_image"] = file_path

    # =========================================
    # AUDIT LOGGING
    # =========================================

    change_group_id = str(uuid4())
    await log_user_changes(db, current_user, data_for_audit, current_user.id, change_group_id)

    for k, v in data_for_audit.items():
        if hasattr(current_user, k) and getattr(current_user, k) != v:
            setattr(current_user, k, v)
            updated_fields.append(k)

    if (remove_profile_image or profile_image is not None) and old_image_path:
        # Remove old image if it exists
        if os.path.exists(old_image_path):
            try:
                os.remove(old_image_path)
            except OSError:
                pass

    if updated_fields:
        await log_activity(
            db,
            action="UPDATE_PROFILE",
            entity="USER",
            entity_id=current_user.id,
            performed_by=current_user.id,
            details={"fields_updated": updated_fields},
        )

    # =========================================
    # SAVE
    # =========================================

    await db.commit()

    await db.refresh(current_user)

    return current_user

# @router.put(
#     "/profile",
#     response_model=UserOut
# )
# async def update_profile(

#     # =========================================
#     # FORM FIELDS
#     # =========================================

#     full_name: Optional[str] = Form(None),

#     address: Optional[str] = Form(None),

#     pan_number: Optional[str] = Form(None),

#     aadhaar_number: Optional[str] = Form(None),

#     designation: Optional[str] = Form(None),

#     joining_date: Optional[date] = Form(None),


#     # =========================================
#     # FILE
#     # =========================================

#     profile_image: UploadFile = File(None),

#     current_user: User = Depends(get_current_active_user),

#     db: AsyncSession = Depends(get_db_session),
# ):

#     # =========================================
#     # NORMALIZE EMPTY STRINGS
#     # =========================================

#     full_name = full_name or None
#     address = address or None
#     pan_number = pan_number or None
#     aadhaar_number = aadhaar_number or None
#     designation = designation or None
#     # =========================================
#     # VALIDATE + UPDATE TEXT FIELDS
#     # =========================================

#     if full_name is not None:
#         current_user.full_name = validate_full_name(
#             full_name
#         )

#     if address is not None:
#         current_user.address = address.strip()

#     if pan_number is not None:
#         current_user.pan_number = validate_pan(
#             pan_number
#         )

#     if aadhaar_number is not None:
#         current_user.aadhaar_number = validate_aadhaar(
#             aadhaar_number
#         )

#     if designation is not None:
#         current_user.designation = designation.strip()

#     if joining_date is not None:
#         current_user.joining_date = validate_joining_date(
#             joining_date
#         )

#     # =========================================
#     # PROFILE IMAGE VALIDATION + UPLOAD
#     # =========================================

#     if profile_image:

#         file_path = await validate_and_save_image(
#             file=profile_image,
#             upload_dir=PROFILE_UPLOAD_DIR,
#             prefix="profile"
#         )

#         current_user.profile_image = file_path

#     # =========================================
#     # SAVE
#     # =========================================

#     await db.commit()

#     await db.refresh(current_user)

#     return current_user


@router.get("/profile", response_model=UserOut)
async def get_profile(
    current_user: User = Depends(get_current_active_user),
):
    return current_user


UPLOAD_DIR = "uploads/company"

os.makedirs(
    UPLOAD_DIR,
    exist_ok=True
)


# =========================================================
# GET SETTINGS
# =========================================================

@router.get(
    "/company",
    response_model=CompanySettingsOut
)
async def get_company_settings(
    response: Response,
    current_user: User = Depends(require_permission("settings.view")),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(get_request_redis),
):
    if not current_user.company_id:
        raise HTTPException(
            status_code=403,
            detail="Super Admin cannot access tenant company settings."
        )

    cache_key = f"company_settings:{current_user.company_id}"
    if redis:
        try:
            cached = await redis.get(cache_key)
            if cached:
                response.headers["Cache-Control"] = "no-store"
                return CompanySettingsOut.model_validate_json(cached)
        except Exception:
            pass

    settings = await db.scalar(
        select(CompanySettings).where(CompanySettings.company_id == current_user.company_id)
    )

    if not settings:
        settings = CompanySettings(company_id=current_user.company_id)
        db.add(settings)
        await db.commit()
        await db.refresh(settings)

    out = CompanySettingsOut.model_validate(settings)
    if redis:
        try:
            await redis.set(cache_key, out.model_dump_json(), ex=300)
        except Exception:
            pass

    response.headers["Cache-Control"] = "no-store"
    return out


# =========================================================
# UPDATE SETTINGS
# =========================================================

@router.put(
    "/company",
    response_model=CompanySettingsOut
)
async def update_company_settings(
    payload: CompanySettingsUpdate,
    current_user: User = Depends(require_permission("settings.edit")),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(get_request_redis),
):
    if not current_user.company_id:
        raise HTTPException(
            status_code=403,
            detail="Super Admin cannot update tenant company settings."
        )

    settings = await db.scalar(
        select(CompanySettings).where(CompanySettings.company_id == current_user.company_id)
    )

    if not settings:
        settings = CompanySettings(company_id=current_user.company_id)
        db.add(settings)
        await db.flush()

    update_data = payload.model_dump(
        exclude_unset=True
    )

    changed_fields = []

    for key, value in update_data.items():
        if key != "company_id":
            old_value = getattr(settings, key, None)
            if old_value != value:
                changed_fields.append(key)
            setattr(settings, key, value)

    if changed_fields:
        db.add(
            ActivityLog(
                action="COMPANY_SETTINGS_UPDATED",
                entity="company_settings",
                entity_id=settings.id,
                performed_by=current_user.id,
                details={
                    "changed_fields": changed_fields,
                    "message": "Company settings updated"
                }
            )
        )

    await db.commit()
    await db.refresh(settings)

    if redis:
        try:
            await redis.delete(f"company_settings:{current_user.company_id}")
        except Exception:
            pass

    return settings


# =========================================================
# UPLOAD LOGO
# =========================================================

@router.post("/upload-logo")
async def upload_logo(
    file: UploadFile = File(...),
    current_user: User = Depends(require_permission("settings.upload")),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(get_request_redis),
):
    if not current_user.company_id:
        raise HTTPException(
            status_code=403,
            detail="Super Admin cannot upload tenant company logo."
        )

    settings = await db.scalar(
        select(CompanySettings).where(CompanySettings.company_id == current_user.company_id)
    )

    if not settings:
        settings = CompanySettings(company_id=current_user.company_id)
        db.add(settings)

    file_path = await validate_and_save_image(
        file=file,
        upload_dir=UPLOAD_DIR,
        prefix=f"logo_{current_user.company_id}"
    )

    settings.company_logo = file_path

    await db.commit()

    if redis:
        try:
            await redis.delete(f"company_settings:{current_user.company_id}")
        except Exception:
            pass

    return {
        "message": "Logo uploaded successfully",
        "file_path": file_path
    }


# =========================================================
# UPLOAD SIGNATURE
# =========================================================

@router.post("/upload-signature")
async def upload_signature(
    file: UploadFile = File(...),
    current_user: User = Depends(require_permission("settings.upload")),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(get_request_redis),
):
    if not current_user.company_id:
        raise HTTPException(
            status_code=403,
            detail="Super Admin cannot upload tenant company signature."
        )

    settings = await db.scalar(
        select(CompanySettings).where(CompanySettings.company_id == current_user.company_id)
    )

    if not settings:
        settings = CompanySettings(company_id=current_user.company_id)
        db.add(settings)

    file_path = await validate_and_save_image(
        file=file,
        upload_dir=UPLOAD_DIR,
        prefix=f"signature_{current_user.company_id}"
    )

    settings.signature_image = file_path

    await db.commit()

    if redis:
        try:
            await redis.delete(f"company_settings:{current_user.company_id}")
        except Exception:
            pass

    return {
        "message": "Signature uploaded successfully",
        "file_path": file_path
    }
