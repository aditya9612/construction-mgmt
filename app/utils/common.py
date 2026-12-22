from typing import Optional
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
import re
from app.models import project as m
from app.models.user import User, UserRole
from app.utils.helpers import PermissionDeniedError, NotFoundError
from app.models.contractor import ContractorProject
from app.models.project import ProjectMember
from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError


async def assert_project_access(
    db: AsyncSession,
    *,
    project_id: int,
    current_user: User,
):
    if getattr(current_user, "is_super_admin", False):
        return

    role_str = str(current_user.role or "").strip().lower()
    if role_str.startswith("admin") or role_str.startswith("accountant") or current_user.role in [UserRole.ADMIN.value, UserRole.ACCOUNTANT.value]:
        # Check tenant access
        project = await db.get(m.Project, project_id)
        if not project:
            raise PermissionDeniedError("Project not found")
        if current_user.company_id is not None and project.company_id != current_user.company_id:
            raise PermissionDeniedError("Project belongs to another company")
        return

    query = (
        select(func.count())
        .select_from(m.ProjectMember)
        .join(m.Project, m.Project.id == m.ProjectMember.project_id)
        .where(
            m.ProjectMember.project_id == project_id,
            m.ProjectMember.user_id == current_user.id,
        )
    )
    if current_user.company_id is not None:
        query = query.where(m.Project.company_id == current_user.company_id)

    exists = await db.scalar(query)

    if not exists:
        if current_user.role == UserRole.CLIENT.value:
            from app.models.quotation import QuotationMaster

            q_match = await db.scalar(
                select(func.count())
                .select_from(QuotationMaster)
                .where(
                    QuotationMaster.project_id == project_id,
                    QuotationMaster.client_user_id == current_user.id,
                )
            )
            if q_match:
                return

        if current_user.role == UserRole.LABOUR.value:
            from app.models.labour import Labour, LabourProject

            labour_query = (
                select(func.count())
                .select_from(LabourProject)
                .join(Labour, Labour.id == LabourProject.labour_id)
                .join(m.Project, m.Project.id == LabourProject.project_id)
                .where(
                    LabourProject.project_id == project_id,
                    Labour.user_id == current_user.id,
                )
            )
            if current_user.company_id is not None:
                labour_query = labour_query.where(m.Project.company_id == current_user.company_id)

            labour_exists = await db.scalar(labour_query)
            if labour_exists:
                return

        raise PermissionDeniedError("User is not part of this project or company")


async def assert_task_project(db: AsyncSession, task_id: int | None, project_id: int):
    if not task_id:
        return
    task = await db.get(m.Task, task_id)
    if not task:
        from app.utils.helpers import ValidationError
        raise ValidationError("Task not found")
    if task.project_id != project_id:
        from app.utils.helpers import ValidationError
        raise ValidationError("Task does not belong to the specified project")


async def validate_contractor_access(
    db,
    contractor_id: int,
    current_user,
):
    """
    Ensure user has access to contractor via project mapping
    """
    if getattr(current_user, "is_super_admin", False):
        return

    from app.models.contractor import Contractor
    contractor = await db.get(Contractor, contractor_id)
    if not contractor:
        raise NotFoundError("Contractor not found")
    if current_user.company_id is not None and contractor.company_id != current_user.company_id:
        raise NotFoundError("Contractor not found")

    result = await db.execute(
        select(ContractorProject.project_id).where(
            ContractorProject.contractor_id == contractor_id
        )
    )
    contractor_project_ids = [r[0] for r in result.all()]

    if current_user.role == UserRole.ADMIN.value:
        return

    # If contractor has no project assignments yet, company-level access suffices
    if not contractor_project_ids:
        return

    result = await db.execute(
        select(ProjectMember.project_id).where(ProjectMember.user_id == current_user.id)
    )
    user_project_ids = [r[0] for r in result.all()]

    if not set(contractor_project_ids).intersection(set(user_project_ids)):
        raise PermissionDeniedError("Access denied")


async def generate_business_id(
    db,
    model,
    column_name: str,
    prefix: str,
    padding: int = 3,
    max_retries: int = 5,
):
    """
    Generic business ID generator.
    For MAT material codes, delegates to the atomic database sequence service
    to guarantee race-condition free sequential allocation across concurrent requests.
    """
    if (prefix == "MAT" and column_name == "material_code") or (
        prefix == "OWN" and column_name == "owner_code"
    ):
        from app.services.sequence_service import allocate_material_code
        return await allocate_material_code(db=db, prefix=prefix, padding=padding)

    column = getattr(model, column_name)

    result = await db.execute(select(column).where(column.like(f"{prefix}%")))
    existing_codes = set(result.scalars().all())

    max_num = 0
    for code in existing_codes:
        if code and code.startswith(prefix):
            suffix = code[len(prefix):].lstrip("-").lstrip("_")
            if suffix.isdigit():
                max_num = max(max_num, int(suffix))

    new_number = max_num + 1
    for _ in range(max_retries):
        new_id = f"{prefix}{str(new_number).zfill(padding)}"
        if new_id not in existing_codes:
            exists = await db.scalar(select(func.count()).where(column == new_id))
            if not exists:
                return new_id
        new_number += 1

    raise Exception("Unable to generate unique business ID after retries")


# app/utils/common.py

from sqlalchemy.ext.asyncio import AsyncSession


async def create_system_alert(
    db: AsyncSession,
    user_id: int,
    title: str,
    message: str,
    priority: str = "Medium",
    category: str = "System",
    project_id: int | None = None,
    alert_type: str | None = None,
):
    """
    Creates a system alert.

    Extra parameters (title, priority, category, project_id, alert_type)
    are accepted so that existing API calls do not need to change.

    Stored fields:
    - project_id
    - alert_type
    - user_id
    - message
    """

    from app.models.alert import Alert

    alert = Alert(
        project_id=project_id,          # <-- important fix
        alert_type=alert_type,          # <-- important fix
        user_id=user_id,
        message=f"{title}: {message}",
    )

    db.add(alert)
    await db.flush()
    return alert


async def generate_readable_master_code(
    db: AsyncSession,
    model,
    prefix: str,
    name: str,
    code_column: str = "unique_code",
    padding: int = 3,
):
    """
    Example:
    LAB-MASON-001
    ACT-BRICKWORK-001
    """

    column = getattr(model, code_column)

    # Clean name
    cleaned_name = re.sub(r"[^A-Za-z0-9 ]", "", name)
    cleaned_name = cleaned_name.upper().replace(" ", "-")

    base_prefix = f"{prefix}-{cleaned_name}-"

    result = await db.execute(
        select(func.max(column)).where(column.like(f"{base_prefix}%"))
    )

    last_code = result.scalar()

    if last_code:
        try:
            last_number = int(last_code.split("-")[-1])
        except Exception:
            last_number = 0
    else:
        last_number = 0

    next_number = last_number + 1

    return f"{base_prefix}{str(next_number).zfill(padding)}"


async def assert_users_active(
    db: AsyncSession,
    *,
    user_ids: list[int],
    context: str = "assign task to",
) -> None:
    """Reject deactivated/deleted users and any linked Labour whose status is not Active."""
    unique_ids = list(dict.fromkeys(uid for uid in user_ids if uid is not None))
    if not unique_ids:
        return

    from app.core.enums import LabourStatus
    from app.models.labour import Labour
    from app.utils.helpers import ValidationError

    users = (
        await db.execute(select(User).where(User.id.in_(unique_ids)))
    ).scalars().all()
    users_by_id = {u.id: u for u in users}

    labours = (
        await db.execute(select(Labour).where(Labour.user_id.in_(unique_ids)))
    ).scalars().all()
    labour_by_uid = {lab.user_id: lab for lab in labours if lab.user_id is not None}

    inactive_names: list[str] = []
    for uid in unique_ids:
        user = users_by_id.get(uid)
        labour = labour_by_uid.get(uid)

        user_inactive = user is not None and (
            getattr(user, "is_deleted", False) or not bool(user.is_active)
        )
        labour_status = (
            labour.status.value
            if labour is not None and hasattr(labour.status, "value")
            else (
                str(labour.status)
                if labour is not None and labour.status is not None
                else None
            )
        )
        labour_inactive = (
            labour is not None and labour_status != LabourStatus.ACTIVE.value
        )

        if user_inactive or labour_inactive:
            display = (
                (labour.labour_name if labour is not None and labour.labour_name else None)
                or (user.full_name if user is not None and user.full_name else None)
                or f"ID {uid}"
            )
            inactive_names.append(f"{display} (user_id={uid})")

    if inactive_names:
        raise ValidationError(
            f"Cannot {context} inactive user/labour: {', '.join(inactive_names)}"
        )


def normalize_role_filter(role: Optional[str]) -> Optional[str]:
    """Validate and canonicalize an optional UserRole filter string."""
    if role is None:
        return None
    cleaned = role.strip()
    if not cleaned:
        return None
    from fastapi import HTTPException
    from app.models.user import ROLES

    canonical = {r.lower(): r for r in ROLES}.get(cleaned.lower())
    if canonical is None:
        raise HTTPException(
            status_code=422,
            detail=f"Invalid role. Use one of: {ROLES}",
        )
    return canonical
