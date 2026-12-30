from typing import Optional, List
import os
import shutil
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, Query, File, UploadFile, Form
from sqlalchemy import func, select, delete
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi.responses import StreamingResponse, FileResponse
from starlette.concurrency import run_in_threadpool

from app.cache.redis import bump_cache_version, cache_get_json, cache_set_json, get_cache_version
from app.core.dependencies import get_request_redis, require_permission
from app.db.session import get_db_session
from app.middlewares.rate_limiter import default_rate_limiter_dependency
from app.models.document import Document
from app.models.project import Project
from app.models.user import User
from app.core.enums import DocumentStatus
from app.schemas.base import PaginatedResponse, PaginationMeta
from app.schemas.document import DocumentCreate, DocumentOut, DocumentUpdate, DocumentStats
from app.utils.helpers import BadRequestError, NotFoundError, ValidationError

router = APIRouter(prefix="/documents", tags=["documents"], dependencies=[default_rate_limiter_dependency()])

VERSION_KEY = "cache_version:documents"
UPLOAD_DIR = Path("uploads/documents")
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


def _safe_delete_physical_file(file_path: Optional[str]) -> None:
    """
    Safely delete a physical file from the storage directory.
    - Prevents arbitrary filesystem path deletion / path traversal.
    - Missing files or OS errors do not fail the database operation.
    """
    if not file_path:
        return
    try:
        base_dir = UPLOAD_DIR.resolve()
        target_path = Path(file_path).resolve()
        if not target_path.is_relative_to(base_dir):
            return
        if target_path.is_file():
            try:
                target_path.unlink()
            except (FileNotFoundError, PermissionError, OSError):
                pass
    except Exception:
        pass


def is_real_value(value):
    """
    Returns True only when the value is a meaningful user input.
    Ignores:
    - None
    - Empty string
    - Swagger placeholder "string"
    """
    return value not in (None, "", "string")


def _clean_document_title(raw_title: Optional[str], *, label: str = "Document title") -> str:
    """Trim and validate document/folder title length against VARCHAR(255)."""
    cleaned = (raw_title or "").strip()
    if not cleaned:
        raise ValidationError(f"{label} cannot be empty")
    if len(cleaned) > 255:
        raise ValidationError(f"{label} cannot exceed 255 characters")
    return cleaned


def _resolve_uploader_name(
    full_name: Optional[str], email: Optional[str] = None
) -> Optional[str]:
    cleaned_name = (full_name or "").strip()
    if cleaned_name:
        return cleaned_name
    cleaned_email = (email or "").strip()
    return cleaned_email or None


def _serialize_document_out(
    doc: Document,
    *,
    project_name: Optional[str],
    uploaded_by_name: Optional[str],
) -> DocumentOut:
    out = DocumentOut.model_validate(doc)
    out.project_name = project_name
    out.uploaded_by_name = uploaded_by_name
    return out


async def _assert_unique_document_title(
    db: AsyncSession,
    *,
    project_id: int,
    parent_id: Optional[int],
    title: str,
    is_folder: bool,
    exclude_id: Optional[int] = None,
) -> None:
    """Prevent duplicate active documents or folders in the same project folder."""
    filters = [
        Document.project_id == project_id,
        Document.is_deleted == False,
        Document.is_folder == is_folder,
        func.lower(func.trim(Document.title)) == title.strip().lower(),
    ]
    if parent_id is None:
        filters.append(Document.parent_id.is_(None))
    else:
        filters.append(Document.parent_id == parent_id)
    if exclude_id is not None:
        filters.append(Document.id != exclude_id)

    existing_id = await db.scalar(select(Document.id).where(*filters).limit(1))
    if existing_id is not None:
        label = "Folder" if is_folder else "Document"
        raise BadRequestError(f"{label} already exists.")


@router.get("/stats", response_model=DocumentStats)
async def get_document_stats(
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_permission("documents.view")),
):
    """
    Returns statistics for the document repository scoped to the tenant.
    """
    is_sa = getattr(current_user, "is_super_admin", False) is True

    size_query = (
        select(func.coalesce(func.sum(Document.file_size), 0))
        .join(Project, Document.project_id == Project.id)
        .where(Document.is_folder == False, Document.is_deleted == False)
    )
    pending_query = (
        select(func.count(Document.id))
        .join(Project, Document.project_id == Project.id)
        .where(
            Document.status.in_([DocumentStatus.PENDING, DocumentStatus.UNDER_REVIEW]),
            Document.is_folder == False,
            Document.is_deleted == False,
        )
    )
    docs_query = (
        select(func.count(Document.id))
        .join(Project, Document.project_id == Project.id)
        .where(
            Document.is_folder == False,
            Document.is_deleted == False,
        )
    )

    if not is_sa:
        size_query = size_query.where(Project.company_id == current_user.company_id)
        pending_query = pending_query.where(Project.company_id == current_user.company_id)
        docs_query = docs_query.where(Project.company_id == current_user.company_id)

    total_size = await db.scalar(size_query)
    pending_count = await db.scalar(pending_query)
    total_docs = await db.scalar(docs_query)

    raw_bytes = float(total_size or 0)
    raw_gb = raw_bytes / (1024**3)
    # Default to 4 decimal places (consistent with entitlement service).
    # If storage exists (>0 bytes) but rounds to 0.0 at 4 decimals, provide precision up to 6 decimals
    # so that small uploaded documents do not display as 0.
    total_storage_gb = round(raw_gb, 4)
    if raw_bytes > 0 and total_storage_gb == 0.0:
        total_storage_gb = round(raw_gb, 6) or 0.000001

    return DocumentStats(
        total_storage_bytes=int(total_size or 0),
        total_storage_gb=total_storage_gb,
        pending_approvals=int(pending_count or 0),
        total_documents=int(total_docs or 0),
    )


@router.post("", response_model=DocumentOut)
async def create_document(
    project_id: int = Form(...),
    title: Optional[str] = Form(None),
    document_type: Optional[str] = Form("Other"),
    parent_id: Optional[int] = Form(None),
    remarks: Optional[str] = Form(None),
    file: UploadFile = File(...),
    current_user: User = Depends(require_permission("documents.upload")),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(get_request_redis),
):
    """
    Uploads a physical file and creates a document record.
    """
    is_sa = getattr(current_user, "is_super_admin", False) is True

    project = await db.get(Project, project_id)
    if not project or (not is_sa and project.company_id != current_user.company_id):
        raise NotFoundError("Project not found")

    # Validate parent folder if provided
    if parent_id is not None:
        parent = await db.get(Document, parent_id)
        if (
            not parent
            or parent.is_deleted
            or not parent.is_folder
            or parent.project_id != project_id
        ):
            raise NotFoundError("Parent folder not found")

    raw_title = title.strip() if (title is not None and title.strip()) else Path(file.filename or "").name
    doc_title = _clean_document_title(raw_title, label="Document title")

    await _assert_unique_document_title(
        db,
        project_id=project_id,
        parent_id=parent_id,
        title=doc_title,
        is_folder=False,
    )

    # =====================================
    # SECURE VALIDATION AND SAVE
    # =====================================
    from app.core.validators import validate_and_save_document
    file_path_str = await validate_and_save_document(
        file=file,
        upload_dir=str(UPLOAD_DIR),
        prefix="doc"
    )
    file_path = Path(file_path_str)

    file_size = os.path.getsize(file_path)

    obj = Document(
        project_id=project_id,
        title=doc_title,
        document_type=document_type,
        file_url=str(file_path),
        file_size=file_size,
        parent_id=parent_id,
        remarks=remarks,
        uploaded_by_user_id=current_user.id,
        is_folder=False,
        status=DocumentStatus.PENDING
    )

    db.add(obj)
    await db.commit()          # Save to database
    await db.refresh(obj)      # Load uploaded_at, created_at, updated_at, id

    await bump_cache_version(redis, VERSION_KEY)

    return _serialize_document_out(
        obj,
        project_name=project.project_name,
        uploaded_by_name=_resolve_uploader_name(current_user.full_name, current_user.email),
    )


@router.post("/folders", response_model=DocumentOut)
async def create_folder(
    project_id: int,
    title: str,
    parent_id: Optional[int] = None,
    current_user: User = Depends(require_permission("documents.create")),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(get_request_redis),
):
    """
    Creates a new folder in the document repository.
    """
    is_sa = getattr(current_user, "is_super_admin", False) is True

    project = await db.get(Project, project_id)
    if not project or (not is_sa and project.company_id != current_user.company_id):
        raise NotFoundError("Project not found")

    # Validate parent folder if provided
    if parent_id is not None:
        parent = await db.get(Document, parent_id)
        if (
            not parent
            or parent.is_deleted
            or not parent.is_folder
            or parent.project_id != project_id
        ):
            raise NotFoundError("Parent folder not found")

    folder_title = _clean_document_title(title, label="Folder title")
    await _assert_unique_document_title(
        db,
        project_id=project_id,
        parent_id=parent_id,
        title=folder_title,
        is_folder=True,
    )

    obj = Document(
        project_id=project_id,
        title=folder_title,
        is_folder=True,
        parent_id=parent_id,
        uploaded_by_user_id=current_user.id,
        status=DocumentStatus.APPROVED  # Folders don't need approval
    )

    db.add(obj)
    await db.commit()          # Save to database
    await db.refresh(obj)      # Load uploaded_at, created_at, updated_at

    await bump_cache_version(redis, VERSION_KEY)

    return _serialize_document_out(
        obj,
        project_name=project.project_name,
        uploaded_by_name=_resolve_uploader_name(current_user.full_name, current_user.email),
    )


@router.get("", response_model=PaginatedResponse[DocumentOut])
async def list_documents(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    search: Optional[str] = None,
    document_type: Optional[str] = None,
    project_id: Optional[int] = None,
    parent_id: Optional[int] = None,
    current_user: User = Depends(require_permission("documents.view")),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(get_request_redis),
):
    is_sa = getattr(current_user, "is_super_admin", False) is True

    version = await get_cache_version(redis, VERSION_KEY)
    cid = "global" if is_sa else str(current_user.company_id)
    cache_key = f"cache:documents:list:v2:{cid}:{version}:{limit}:{offset}:{search}:{document_type}:{project_id}:{parent_id}"
    cached = await cache_get_json(redis, cache_key)
    if cached is not None:
        return PaginatedResponse[DocumentOut].model_validate(cached)

    # Join with Project to get project_name and filter by company_id;
    # outerjoin User so historical documents with deleted/null uploader still load.
    query = (
        select(Document, Project.project_name, User.full_name, User.email)
        .join(Project, Document.project_id == Project.id)
        .outerjoin(User, Document.uploaded_by_user_id == User.id)
        .where(Document.is_deleted == False)
    )
    count_query = (
        select(func.count())
        .select_from(Document)
        .join(Project, Document.project_id == Project.id)
        .where(Document.is_deleted == False)
    )

    if not is_sa:
        query = query.where(Project.company_id == current_user.company_id)
        count_query = count_query.where(Project.company_id == current_user.company_id)

    if search:
        like = f"%{search}%"
        query = query.where(Document.title.ilike(like))
        count_query = count_query.where(Document.title.ilike(like))

    if document_type:
        query = query.where(Document.document_type == document_type)
        count_query = count_query.where(Document.document_type == document_type)

    if project_id is not None:
        query = query.where(Document.project_id == project_id)
        count_query = count_query.where(Document.project_id == project_id)

    if parent_id is not None:
        query = query.where(Document.parent_id == parent_id)
        count_query = count_query.where(Document.parent_id == parent_id)

    query = query.order_by(Document.is_folder.desc(), Document.id.desc()).limit(limit).offset(offset)

    total = await db.scalar(count_query)
    result = await db.execute(query)

    items = []
    for doc, proj_name, uploader_name, uploader_email in result.all():
        out = _serialize_document_out(
            doc,
            project_name=proj_name,
            uploaded_by_name=_resolve_uploader_name(uploader_name, uploader_email),
        )
        items.append(out.model_dump())

    meta = PaginationMeta(total=int(total or 0), limit=limit, offset=offset)
    res = {"items": items, "meta": meta.model_dump()}
    await cache_set_json(redis, cache_key, res)
    return PaginatedResponse[DocumentOut].model_validate(res)


@router.get("/{document_id}", response_model=DocumentOut)
async def get_document(
    document_id: int,
    current_user: User = Depends(require_permission("documents.view")),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(get_request_redis),
):
    is_sa = getattr(current_user, "is_super_admin", False) is True

    version = await get_cache_version(redis, VERSION_KEY)
    cid = "global" if is_sa else str(current_user.company_id)
    cache_key = f"cache:documents:get:v2:{cid}:{version}:{document_id}"
    cached = await cache_get_json(redis, cache_key)
    if cached is not None:
        return DocumentOut.model_validate(cached)

    query = (
        select(Document, Project.project_name, User.full_name, User.email)
        .join(Project, Document.project_id == Project.id)
        .outerjoin(User, Document.uploaded_by_user_id == User.id)
        .where(Document.id == document_id, Document.is_deleted == False)
    )
    if not is_sa:
        query = query.where(Project.company_id == current_user.company_id)

    result = await db.execute(query)
    row = result.first()
    if row is None:
        raise NotFoundError("Document not found")

    doc, proj_name, uploader_name, uploader_email = row
    out = _serialize_document_out(
        doc,
        project_name=proj_name,
        uploaded_by_name=_resolve_uploader_name(uploader_name, uploader_email),
    )
    await cache_set_json(redis, cache_key, out.model_dump())
    return out


@router.put("/{document_id}", response_model=DocumentOut)
async def update_document(
    document_id: int,
    title: Optional[str] = Form(None),
    document_type: Optional[str] = Form(None),
    remarks: Optional[str] = Form(None),
    status: Optional[DocumentStatus] = Form(None),
    version: Optional[str] = Form(None),
    file: Optional[UploadFile] = File(None),
    current_user: User = Depends(require_permission("documents.edit")),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(get_request_redis),
):
    is_sa = getattr(current_user, "is_super_admin", False) is True

    query = (
        select(Document, Project.project_name, User.full_name, User.email)
        .join(Project, Document.project_id == Project.id)
        .outerjoin(User, Document.uploaded_by_user_id == User.id)
        .where(Document.id == document_id, Document.is_deleted == False)
    )
    if not is_sa:
        query = query.where(Project.company_id == current_user.company_id)

    row = (await db.execute(query)).first()
    if not row:
        raise NotFoundError("Document not found")

    obj, proj_name, uploader_name, uploader_email = row

    if obj.status in [DocumentStatus.UNDER_REVIEW, DocumentStatus.APPROVED]:
        raise ValidationError(f"Cannot edit document. Current status is {obj.status}")

    next_title: Optional[str] = None
    if is_real_value(title):
        next_title = _clean_document_title(title, label="Document title")
    elif file is not None and title is None:
        next_title = _clean_document_title(Path(file.filename or "").stem or obj.title, label="Document title")

    if next_title is not None:
        await _assert_unique_document_title(
            db,
            project_id=obj.project_id,
            parent_id=obj.parent_id,
            title=next_title,
            is_folder=bool(obj.is_folder),
            exclude_id=obj.id,
        )
        obj.title = next_title

    if is_real_value(document_type):
        obj.document_type = document_type

    if is_real_value(remarks):
        obj.remarks = remarks

    if is_real_value(version):
        obj.version = version

    # Replace file if uploaded (validate & save new file before removing old one)
    if file is not None:
        old_file_url = obj.file_url
        from app.core.validators import validate_and_save_document
        file_path_str = await validate_and_save_document(
            file=file,
            upload_dir=str(UPLOAD_DIR),
            prefix="doc"
        )
        file_path = Path(file_path_str)

        obj.file_url = str(file_path)
        obj.file_size = os.path.getsize(file_path)

        if old_file_url:
            _safe_delete_physical_file(old_file_url)

    await db.commit()
    await db.refresh(obj)

    await bump_cache_version(redis, VERSION_KEY)

    return _serialize_document_out(
        obj,
        project_name=proj_name,
        uploaded_by_name=_resolve_uploader_name(uploader_name, uploader_email),
    )


@router.delete("/{document_id}", status_code=200)
async def delete_document(
    document_id: int,
    current_user: User = Depends(require_permission("documents.delete")),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(get_request_redis),
):
    is_sa = getattr(current_user, "is_super_admin", False) is True

    query = (
        select(Document)
        .join(Project, Document.project_id == Project.id)
        .where(Document.id == document_id, Document.is_deleted == False)
    )
    if not is_sa:
        query = query.where(Project.company_id == current_user.company_id)

    obj = await db.scalar(query)
    if obj is None:
        raise NotFoundError("Document not found")

    if obj.status in [DocumentStatus.UNDER_REVIEW, DocumentStatus.APPROVED]:
        raise ValidationError(f"Cannot delete document. Current status is {obj.status}")

    files_to_delete = set()
    if obj.file_url:
        files_to_delete.add(obj.file_url)

    all_descendant_ids = []
    if obj.is_folder:
        # Iteratively collect physical files of all descendant documents across arbitrary nesting depth
        current_parent_ids = [obj.id]
        while current_parent_ids:
            children = (
                await db.execute(
                    select(Document.id, Document.is_folder, Document.file_url).where(
                        Document.parent_id.in_(current_parent_ids),
                    )
                )
            ).all()

            next_parent_ids = []
            for child_id, is_f, furl in children:
                all_descendant_ids.append(child_id)
                if furl:
                    files_to_delete.add(furl)
                if is_f:
                    next_parent_ids.append(child_id)

            current_parent_ids = next_parent_ids

    # Safely delete physical files (guarded against path traversal and missing files)
    for file_path in files_to_delete:
        _safe_delete_physical_file(file_path)

    # Delete all descendant database records across all nesting levels
    if all_descendant_ids:
        await db.execute(
            delete(Document).where(Document.id.in_(all_descendant_ids))
        )

    # Delete database record
    await db.delete(obj)
    await db.flush()

    await bump_cache_version(redis, VERSION_KEY)
    return {"message": "Document deleted successfully"}


@router.get("/{document_id}/download")
async def download_document(
    document_id: int,
    current_user: User = Depends(require_permission("documents.download")),
    db: AsyncSession = Depends(get_db_session),
):
    is_sa = getattr(current_user, "is_super_admin", False) is True

    query = (
        select(Document)
        .join(Project, Document.project_id == Project.id)
        .where(Document.id == document_id, Document.is_deleted == False)
    )
    if not is_sa:
        query = query.where(Project.company_id == current_user.company_id)

    doc = await db.scalar(query)
    if not doc or not doc.file_url:
        raise NotFoundError("Document or file not found")

    try:
        base_dir = UPLOAD_DIR.resolve()
        target_path = Path(doc.file_url).resolve()
        if not target_path.is_relative_to(base_dir) or not target_path.is_file():
            raise NotFoundError("Physical file not found")
    except Exception:
        raise NotFoundError("Physical file not found")

    # Extract extension from stored file path
    file_extension = target_path.suffix  # .jpg, .png, .pdf, etc.

    # Preserve extension in download name
    download_name = f"{doc.title}{file_extension}"

    return FileResponse(
        path=str(target_path),
        filename=download_name,
        media_type="application/octet-stream",
    )
