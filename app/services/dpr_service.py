"""Automated Daily Progress Report (DPR) aggregation and calculation service."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.enums import (
    AttendanceStatus,
    ChecklistStatus,
    EquipmentCondition,
    EquipmentStatus,
    IssueStatus,
    LabourStatus,
    QCStatus,
    SafetyChecklistStatus,
    TransactionType,
    WorkActivityStatus,
)
from app.models.company import Company
from app.models.equipment import Equipment, EquipmentMaintenance, EquipmentUsage
from app.models.expense import Expense
from app.models.labour import Labour, LabourAttendance, LabourProject
from app.models.master_data import LabourType, MaterialMaster, Unit
from app.models.material import Material, MaterialTransaction
from app.models.owner import Owner
from app.models.project import (
    Checklist,
    ChecklistItem,
    ChecklistLog,
    DailyProgressEntry,
    DailySiteReport,
    DSRLabourPlan,
    DSRWorkPlanItem,
    Issue,
    Project,
    ProjectMember,
    QCRecord,
    SafetyIncident,
    WorkActivity,
)
from app.models.settings import CompanySettings
from app.models.user import User, UserRole


STANDARD_SAFETY_QUALITY_CHECKS: List[str] = [
    "PPE kits available and used",
    "Safety helmets and shoes checked",
    "Site safety inspection completed",
    "Concrete quality checked",
    "Steel reinforcement inspected",
    "Material quality verified",
    "Housekeeping completed",
    "Work area barricaded / secured",
]

DPR_EXPENSE_BUCKETS: List[tuple[str, str]] = [
    ("Labour Charges", "Daily wages & contractor labour"),
    ("Material Purchase", "Cement / Steel / Aggregates / Supplies"),
    ("Machinery Rental", "Equipment / JCB / Crane rental & fuel"),
    ("Transportation", "Material & site transport"),
    ("Other Expenses", "Miscellaneous site expenses"),
]

CALCULATION_FORMULAS: List[Dict[str, str]] = [
    {"calculation": "Pending Work", "formula": "Planned - Completed"},
    {"calculation": "Work Progress", "formula": "(Completed / Planned) * 100"},
    {"calculation": "Closing Stock", "formula": "Opening + Received - Used"},
    {"calculation": "Labour Absent", "formula": "Required - Present"},
    {"calculation": "Labour Attendance", "formula": "(Present / Required) * 100"},
    {"calculation": "Machinery Breakdown", "formula": "Available - Working"},
    {"calculation": "Equipment Availability", "formula": "(Working / Available) * 100"},
    {"calculation": "Total Expenses", "formula": "Sum of all daily expenses"},
    {"calculation": "Cumulative Expenses", "formula": "Previous + Today's Expenses"},
    {"calculation": "Remaining Budget", "formula": "Project Budget - Cumulative Expenses"},
]


def _q2(val: Any) -> float:
    return float(Decimal(str(val or 0)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _q3(val: Any) -> float:
    return float(Decimal(str(val or 0)).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP))


def _enum_str(val: Any) -> Optional[str]:
    if val is None:
        return None
    return val.value if hasattr(val, "value") else str(val)


def _derive_project_shift_hours(project: Project) -> Optional[float]:
    if project.shift_start_time and project.shift_end_time:
        start_dt = datetime.combine(date.today(), project.shift_start_time)
        end_dt = datetime.combine(date.today(), project.shift_end_time)
        if end_dt < start_dt:
            end_dt += timedelta(days=1)
        hours = (end_dt - start_dt).total_seconds() / 3600.0
        return round(hours, 2)
    return None


def _categorize_expense(category: Optional[str], description: Optional[str]) -> str:
    text = f"{category or ''} {description or ''}".lower()
    if any(k in text for k in ("labour", "labor", "wage", "payroll", "mason", "worker", "contractor")):
        return "Labour Charges"
    if any(k in text for k in ("material", "cement", "steel", "sand", "aggregate", "brick", "supplier", "hardware")):
        return "Material Purchase"
    if any(k in text for k in ("machinery", "equipment", "rental", "crane", "jcb", "mixer", "fuel", "diesel")):
        return "Machinery Rental"
    if any(k in text for k in ("transport", "freight", "cartage", "delivery", "vehicle")):
        return "Transportation"
    return "Other Expenses"


async def _load_company_letterhead(db: AsyncSession, project: Project) -> Dict[str, Any]:
    company_name = "INFRA PILOT"
    cs: Optional[CompanySettings] = None
    if project.company_id:
        company = await db.get(Company, project.company_id)
        if company and company.name:
            company_name = company.name
        cs = await db.scalar(
            select(CompanySettings).where(CompanySettings.company_id == project.company_id)
        )
    if cs and cs.company_name:
        company_name = cs.company_name

    return {
        "company_id": project.company_id,
        "company_name": company_name,
        "company_logo": cs.company_logo if cs else None,
        "mobile_number": cs.mobile_number if cs else None,
        "email": cs.email if cs else None,
        "website": cs.website if cs else None,
        "address": cs.address if cs else None,
        "gst_number": cs.gst_number if cs else None,
        "signature_image": cs.signature_image if cs else None,
    }


async def _load_project_role_users(db: AsyncSession, project_id: int) -> Dict[str, Optional[str]]:
    rows = (
        await db.execute(
            select(User.role, User.full_name)
            .join(ProjectMember, ProjectMember.user_id == User.id)
            .where(ProjectMember.project_id == project_id, User.is_deleted == False)  # noqa: E712
        )
    ).all()
    pm_name = None
    se_name = None
    for role, full_name in rows:
        if role == UserRole.PROJECT_MANAGER.value and not pm_name:
            pm_name = full_name
        elif role == UserRole.SITE_ENGINEER.value and not se_name:
            se_name = full_name
    return {"project_manager_name": pm_name, "site_engineer_name": se_name}


async def _build_work_progress(
    db: AsyncSession, project_id: int, report_date: date
) -> Dict[str, Any]:
    activities = (
        await db.scalars(
            select(WorkActivity)
            .where(WorkActivity.project_id == project_id)
            .order_by(WorkActivity.id.asc())
        )
    ).all()

    activity_ids = [a.id for a in activities]
    cum_by_act: Dict[int, Decimal] = {}
    today_by_act: Dict[int, Decimal] = {}
    has_entries_act: set[int] = set()

    if activity_ids:
        cum_rows = (
            await db.execute(
                select(
                    DailyProgressEntry.activity_id,
                    func.coalesce(func.sum(DailyProgressEntry.today_progress), 0),
                )
                .where(
                    DailyProgressEntry.activity_id.in_(activity_ids),
                    DailyProgressEntry.entry_date <= report_date,
                )
                .group_by(DailyProgressEntry.activity_id)
            )
        ).all()
        for act_id, qty in cum_rows:
            has_entries_act.add(act_id)
            cum_by_act[act_id] = Decimal(str(qty or 0))

        today_rows = (
            await db.execute(
                select(
                    DailyProgressEntry.activity_id,
                    func.coalesce(func.sum(DailyProgressEntry.today_progress), 0),
                )
                .where(
                    DailyProgressEntry.activity_id.in_(activity_ids),
                    DailyProgressEntry.entry_date == report_date,
                )
                .group_by(DailyProgressEntry.activity_id)
            )
        ).all()
        for act_id, qty in today_rows:
            today_by_act[act_id] = Decimal(str(qty or 0))

    items: List[Dict[str, Any]] = []
    fully_completed = 0
    in_progress = 0
    not_started = 0
    delayed = 0

    for idx, act in enumerate(activities, start=1):
        planned = Decimal(str(act.planned_quantity or 0))
        if act.id in has_entries_act:
            completed = min(planned, cum_by_act[act.id]) if planned > 0 else cum_by_act[act.id]
        else:
            completed = Decimal(str(act.total_completed or 0))
        today_qty = today_by_act.get(act.id, Decimal("0.00"))
        pending = max(Decimal("0.00"), planned - completed)
        pct = (
            float(((completed / planned) * Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
            if planned > 0
            else 0.0
        )

        act_status_raw = _enum_str(act.status)
        if completed >= planned and planned > 0:
            computed_status = "Completed"
            fully_completed += 1
        elif completed > 0:
            computed_status = "In Progress"
            in_progress += 1
        else:
            computed_status = "Not Started"
            not_started += 1

        if act_status_raw == WorkActivityStatus.DELAY.value or (
            act.end_date and act.end_date < report_date and completed < planned
        ):
            delayed += 1

        items.append(
            {
                "sr_no": idx,
                "activity_id": act.id,
                "work_description": act.activity_name,
                "location": act.location or "-",
                "discipline": act.discipline,
                "planned_qty": _q2(planned),
                "today_completed_qty": _q2(today_qty),
                "completed_qty": _q2(completed),
                "pending_qty": _q2(pending),
                "unit": act.unit,
                "progress_percentage": pct,
                "status": computed_status,
            }
        )

    return {
        "items": items,
        "summary": {
            "total_activities": len(items),
            "fully_completed_activities": fully_completed,
            "in_progress_activities": in_progress,
            "not_started_activities": not_started,
            "delayed_activities": delayed,
        },
    }


def _tx_signed_delta(tx: MaterialTransaction) -> Decimal:
    qty = Decimal(str(tx.quantity or 0))
    if tx.type in (TransactionType.PURCHASE, TransactionType.TRANSFER_IN, TransactionType.RETURN):
        return qty
    if tx.type in (TransactionType.USAGE, TransactionType.TRANSFER_OUT):
        return -qty
    # ADJUSTMENT stores signed quantities (GRN cancel negative, MIN cancel positive)
    return qty


async def _build_material_consumption(
    db: AsyncSession, project_id: int, report_date: date
) -> Dict[str, Any]:
    materials = (
        await db.scalars(
            select(Material)
            .options(selectinload(Material.material_master), selectinload(Material.unit))
            .where(Material.project_id == project_id, Material.is_deleted == False)  # noqa: E712
            .order_by(Material.id.asc())
        )
    ).all()

    mat_ids = [m.id for m in materials]
    tx_by_mat: Dict[int, List[MaterialTransaction]] = defaultdict(list)
    if mat_ids:
        txs = (
            await db.scalars(
                select(MaterialTransaction)
                .where(
                    MaterialTransaction.material_id.in_(mat_ids),
                    MaterialTransaction.transaction_date >= report_date,
                )
                .order_by(MaterialTransaction.transaction_date.asc(), MaterialTransaction.id.asc())
            )
        ).all()
        for tx in txs:
            tx_by_mat[tx.material_id].append(tx)

    grouped: Dict[tuple, Dict[str, Any]] = {}
    for mat in materials:
        master_name = mat.material_master.name if mat.material_master else mat.material_name
        unit_name = mat.unit.name if mat.unit else ""
        key = (mat.material_master_id, master_name, unit_name)

        current_rem = Decimal(str(mat.remaining_stock or 0))
        min_level = Decimal(str(mat.minimum_stock_level or 0))
        later_delta = Decimal("0.000")
        today_net_delta = Decimal("0.000")
        today_received = Decimal("0.000")
        today_used = Decimal("0.000")

        for tx in tx_by_mat.get(mat.id, []):
            tx_date = tx.transaction_date
            delta = _tx_signed_delta(tx)
            if tx_date > report_date:
                later_delta += delta
            elif tx_date == report_date:
                today_net_delta += delta
                if tx.type in (TransactionType.PURCHASE, TransactionType.TRANSFER_IN):
                    today_received += Decimal(str(tx.quantity or 0))
                elif tx.type in (TransactionType.USAGE, TransactionType.TRANSFER_OUT):
                    today_used += Decimal(str(tx.quantity or 0))
                elif tx.type == TransactionType.RETURN:
                    today_used = max(Decimal("0.000"), today_used - Decimal(str(tx.quantity or 0)))
                elif tx.type == TransactionType.ADJUSTMENT:
                    if tx.reference_id and str(tx.reference_id).startswith("CANCEL-"):
                        today_used = max(Decimal("0.000"), today_used - Decimal(str(tx.quantity or 0)))

        closing_stock = max(Decimal("0.000"), current_rem - later_delta)
        opening_stock = max(Decimal("0.000"), closing_stock - today_net_delta)

        if key not in grouped:
            grouped[key] = {
                "material_master_id": mat.material_master_id,
                "material": master_name,
                "opening_stock": Decimal("0.000"),
                "received": Decimal("0.000"),
                "used": Decimal("0.000"),
                "closing_stock": Decimal("0.000"),
                "minimum_stock_level": Decimal("0.000"),
                "unit": unit_name,
            }
        entry = grouped[key]
        entry["opening_stock"] += opening_stock
        entry["received"] += today_received
        entry["used"] += today_used
        entry["closing_stock"] += closing_stock
        entry["minimum_stock_level"] += min_level

    items: List[Dict[str, Any]] = []
    out_of_stock = 0
    low_stock = 0
    for entry in grouped.values():
        closing = entry["closing_stock"]
        min_lvl = entry["minimum_stock_level"]
        if closing <= Decimal("0.000"):
            status = "Out of Stock"
            out_of_stock += 1
        elif min_lvl > Decimal("0.000") and closing <= min_lvl:
            status = "Low Stock"
            low_stock += 1
        else:
            status = "Available"

        items.append(
            {
                "material_master_id": entry["material_master_id"],
                "material": entry["material"],
                "opening_stock": _q3(entry["opening_stock"]),
                "received": _q3(entry["received"]),
                "used": _q3(entry["used"]),
                "closing_stock": _q3(closing),
                "unit": entry["unit"],
                "stock_status": status,
            }
        )

    return {
        "items": items,
        "summary": {
            "total_materials": len(items),
            "out_of_stock_count": out_of_stock,
            "low_stock_count": low_stock,
        },
    }


async def _build_labour_attendance(
    db: AsyncSession, project_id: int, report_date: date, dsr: Optional[DailySiteReport]
) -> Dict[str, Any]:
    assigned_rows = (
        await db.execute(
            select(LabourType.id, LabourType.name, func.count(func.distinct(Labour.id)))
            .join(Labour, Labour.labour_type_id == LabourType.id)
            .join(LabourProject, LabourProject.labour_id == Labour.id)
            .where(
                LabourProject.project_id == project_id,
                Labour.status == LabourStatus.ACTIVE,
            )
            .group_by(LabourType.id, LabourType.name)
        )
    ).all()
    assigned_by_name: Dict[str, int] = {name: int(cnt or 0) for _, name, cnt in assigned_rows}

    att_rows = (
        await db.execute(
            select(
                LabourType.name,
                LabourAttendance.status,
                func.count(func.distinct(LabourAttendance.labour_id)),
            )
            .join(Labour, Labour.id == LabourAttendance.labour_id)
            .outerjoin(LabourType, Labour.labour_type_id == LabourType.id)
            .where(
                LabourAttendance.project_id == project_id,
                LabourAttendance.attendance_date == report_date,
            )
            .group_by(LabourType.name, LabourAttendance.status)
        )
    ).all()

    present_by_name: Dict[str, int] = defaultdict(int)
    absent_att_by_name: Dict[str, int] = defaultdict(int)
    for cat_name, st, cnt in att_rows:
        cat = cat_name or "General"
        if st in (AttendanceStatus.PRESENT, AttendanceStatus.HALF_DAY):
            present_by_name[cat] += int(cnt or 0)
        elif st == AttendanceStatus.ABSENT:
            absent_att_by_name[cat] += int(cnt or 0)

    items: List[Dict[str, Any]] = []
    plans = list(dsr.labour_plans) if dsr and dsr.labour_plans else []
    seen_cats: set[str] = set()

    if plans:
        for plan in plans:
            cat = plan.labour_category
            seen_cats.add(cat)
            required = int(plan.required_count or 0)
            present = (
                int(plan.present_count)
                if plan.present_count is not None
                else int(present_by_name.get(cat, 0))
            )
            absent = max(0, required - present)
            att_pct = round((present / required) * 100.0, 2) if required > 0 else 0.0
            items.append(
                {
                    "labour_category": cat,
                    "required": required,
                    "present": present,
                    "absent": absent,
                    "attendance_percentage": att_pct,
                }
            )

    # Append any project labour categories with assigned/attendance data not covered by explicit plans
    extra_cats = sorted((set(assigned_by_name.keys()) | set(present_by_name.keys()) | set(absent_att_by_name.keys())) - seen_cats)
    for cat in extra_cats:
        present = present_by_name.get(cat, 0)
        marked_total = present + absent_att_by_name.get(cat, 0)
        required = max(assigned_by_name.get(cat, 0), marked_total)
        if required == 0 and present == 0:
            continue
        absent = max(0, required - present)
        att_pct = round((present / required) * 100.0, 2) if required > 0 else 0.0
        items.append(
            {
                "labour_category": cat,
                "required": required,
                "present": present,
                "absent": absent,
                "attendance_percentage": att_pct,
            }
        )

    total_required = sum(i["required"] for i in items)
    total_present = sum(i["present"] for i in items)
    total_absent = max(0, total_required - total_present)
    overall_pct = round((total_present / total_required) * 100.0, 2) if total_required > 0 else 0.0

    # Fallback to scalar counts stored on DSR if no category records exist yet
    if not items and dsr and (dsr.total_labour or 0) > 0:
        total_present = int(dsr.total_labour or 0)
        total_required = total_present
        total_absent = 0
        overall_pct = 100.0

    return {
        "items": items,
        "summary": {
            "total_required": total_required,
            "total_present": total_present,
            "total_absent": total_absent,
            "attendance_percentage": overall_pct,
        },
    }


async def _build_machinery_equipment(
    db: AsyncSession, project_id: int, report_date: date
) -> Dict[str, Any]:
    equipments = (
        await db.scalars(
            select(Equipment)
            .where(Equipment.project_id == project_id, Equipment.is_deleted == False)  # noqa: E712
            .order_by(Equipment.id.asc())
        )
    ).all()

    eq_ids = [e.id for e in equipments]
    usage_hours_by_eq: Dict[int, Decimal] = defaultdict(lambda: Decimal("0.00"))
    used_eq_ids: set[int] = set()
    open_maint_eq_ids: set[int] = set()

    if eq_ids:
        usage_rows = (
            await db.execute(
                select(
                    EquipmentUsage.equipment_id,
                    func.coalesce(func.sum(EquipmentUsage.working_hours), 0),
                )
                .where(
                    EquipmentUsage.equipment_id.in_(eq_ids),
                    EquipmentUsage.usage_date == report_date,
                )
                .group_by(EquipmentUsage.equipment_id)
            )
        ).all()
        for eid, hrs in usage_rows:
            used_eq_ids.add(eid)
            usage_hours_by_eq[eid] = Decimal(str(hrs or 0))

        maint_rows = (
            await db.scalars(
                select(EquipmentMaintenance.equipment_id).where(
                    EquipmentMaintenance.equipment_id.in_(eq_ids),
                    EquipmentMaintenance.is_completed == False,  # noqa: E712
                    EquipmentMaintenance.maintenance_date <= report_date,
                )
            )
        ).all()
        open_maint_eq_ids.update(maint_rows)

    grouped: Dict[str, Dict[str, Any]] = {}
    for eq in equipments:
        name = eq.equipment_name
        if name not in grouped:
            grouped[name] = {
                "equipment": name,
                "available": 0,
                "working": 0,
                "breakdown": 0,
                "hours": Decimal("0.00"),
            }
        g = grouped[name]
        g["available"] += 1

        is_down = (
            eq.status in (EquipmentStatus.MAINTENANCE, EquipmentStatus.DAMAGED)
            or eq.condition in (EquipmentCondition.DAMAGED, EquipmentCondition.REPAIR, EquipmentCondition.MAINTENANCE)
            or eq.id in open_maint_eq_ids
        )
        if not is_down and (eq.id in used_eq_ids or eq.status == EquipmentStatus.IN_PROJECT or eq.status == EquipmentStatus.AVAILABLE):
            g["working"] += 1
        g["hours"] += usage_hours_by_eq.get(eq.id, Decimal("0.00"))

    items: List[Dict[str, Any]] = []
    for g in grouped.values():
        avail = g["available"]
        working = min(avail, g["working"])
        breakdown = max(0, avail - working)
        items.append(
            {
                "equipment": g["equipment"],
                "available": avail,
                "working": working,
                "breakdown": breakdown,
                "hours": _q2(g["hours"]),
            }
        )

    total_avail = sum(i["available"] for i in items)
    total_working = sum(i["working"] for i in items)
    total_breakdown = max(0, total_avail - total_working)
    total_hours = round(sum(i["hours"] for i in items), 2)
    avail_pct = round((total_working / total_avail) * 100.0, 2) if total_avail > 0 else 0.0

    return {
        "items": items,
        "summary": {
            "total_equipment": total_avail,
            "working_equipment": total_working,
            "breakdown_equipment": total_breakdown,
            "total_hours": total_hours,
            "equipment_availability_percentage": avail_pct,
        },
    }


async def _build_expenses_and_financials(
    db: AsyncSession, project: Project, report_date: date
) -> Dict[str, Any]:
    expenses = (
        await db.scalars(
            select(Expense)
            .where(Expense.project_id == project.id, Expense.expense_date <= report_date)
            .order_by(Expense.expense_date.asc(), Expense.id.asc())
        )
    ).all()

    prev_total = Decimal("0.00")
    today_total = Decimal("0.00")
    material_cost = Decimal("0.00")
    labour_cost = Decimal("0.00")
    machinery_cost = Decimal("0.00")
    daily_bucket_totals: Dict[str, Decimal] = defaultdict(lambda: Decimal("0.00"))
    daily_bucket_descs: Dict[str, List[str]] = defaultdict(list)

    for exp in expenses:
        amt = Decimal(str(exp.amount or 0))
        bucket = _categorize_expense(exp.category, exp.description)

        if bucket == "Material Purchase":
            material_cost += amt
        elif bucket == "Labour Charges":
            labour_cost += amt
        elif bucket == "Machinery Rental":
            machinery_cost += amt

        if exp.expense_date == report_date:
            today_total += amt
            daily_bucket_totals[bucket] += amt
            if exp.description:
                daily_bucket_descs[bucket].append(exp.description)
        else:
            prev_total += amt

    daily_items: List[Dict[str, Any]] = []
    for bucket_name, default_desc in DPR_EXPENSE_BUCKETS:
        descs = daily_bucket_descs.get(bucket_name)
        daily_items.append(
            {
                "expense_category": bucket_name,
                "description": "; ".join(descs[:3]) if descs else default_desc,
                "amount": _q2(daily_bucket_totals[bucket_name]),
            }
        )

    total_budget = Decimal(str(project.budget_amount or 0))
    cumulative = prev_total + today_total
    remaining_budget = total_budget - cumulative

    return {
        "daily_expenses": {
            "items": daily_items,
            "total_daily_expenses": _q2(today_total),
        },
        "financial_summary": {
            "total_project_budget": _q2(total_budget),
            "previous_total_expenses": _q2(prev_total),
            "today_total_expenses": _q2(today_total),
            "cumulative_expenses": _q2(cumulative),
            "remaining_budget": _q2(remaining_budget),
            "material_cost": _q2(material_cost),
            "labour_cost": _q2(labour_cost),
            "machinery_cost": _q2(machinery_cost),
        },
    }


async def _build_site_issues(
    db: AsyncSession, project_id: int, report_date: date, dsr: Optional[DailySiteReport]
) -> Dict[str, Any]:
    rows = (
        await db.execute(
            select(Issue, User.full_name)
            .outerjoin(User, User.id == Issue.assigned_to)
            .where(
                Issue.project_id == project_id,
                Issue.reported_date <= report_date,
            )
            .order_by(Issue.reported_date.desc(), Issue.id.desc())
        )
    ).all()

    items: List[Dict[str, Any]] = []
    material_issue_titles: List[str] = []
    machinery_issue_titles: List[str] = []

    for iss, assignee_name in rows:
        raw_status = _enum_str(iss.status) or "Open"
        display_status = "Resolved" if (raw_status == IssueStatus.CLOSED.value and iss.resolution) else raw_status
        cat = _enum_str(iss.category) or "Delay"
        priority = _enum_str(iss.priority) or "Medium"

        items.append(
            {
                "issue_id": iss.id,
                "issue": iss.title,
                "category": cat,
                "responsible_person": assignee_name or "Site Manager",
                "priority": priority,
                "status": display_status,
                "reported_date": iss.reported_date.isoformat() if iss.reported_date else None,
            }
        )
        if raw_status == IssueStatus.OPEN.value:
            if cat.lower() == "material" or "material" in iss.title.lower():
                material_issue_titles.append(iss.title)
            if "machine" in iss.title.lower() or "equipment" in iss.title.lower() or "mixer" in iss.title.lower():
                machinery_issue_titles.append(iss.title)

    return {
        "items": items,
        "dsr_issues_note": dsr.issues if dsr else None,
        "material_issues_summary": ", ".join(material_issue_titles) if material_issue_titles else None,
        "machinery_issues_summary": ", ".join(machinery_issue_titles) if machinery_issue_titles else None,
    }


async def _build_safety_checklist(
    db: AsyncSession, project_id: int, report_date: date, dsr: Optional[DailySiteReport]
) -> Dict[str, Any]:
    if dsr and isinstance(dsr.safety_checklist, list) and dsr.safety_checklist:
        normalized = []
        for entry in dsr.safety_checklist:
            if isinstance(entry, dict) and entry.get("item"):
                normalized.append(
                    {
                        "item": entry["item"],
                        "status": bool(entry.get("status", False)),
                        "remarks": entry.get("remarks"),
                        "source": entry.get("source") or "dsr",
                    }
                )
        if normalized:
            return {
                "items": normalized,
                "safety_observations": dsr.safety_observations,
            }

    # Auto-build from ChecklistLog, SafetyIncident, and QCRecord on report_date
    log_item_map: Dict[str, bool] = {}
    log_rows = (
        await db.execute(
            select(ChecklistLog, ChecklistItem.item)
            .outerjoin(ChecklistItem, ChecklistItem.id == ChecklistLog.checklist_item_id)
            .where(
                ChecklistLog.project_id == project_id,
                ChecklistLog.log_date == report_date,
            )
        )
    ).all()
    all_done = any(l.status == ChecklistStatus.DONE for l, _ in log_rows)
    for l, item_label in log_rows:
        if item_label:
            log_item_map[item_label.strip().lower()] = (l.status == ChecklistStatus.DONE)
        if isinstance(l.item_statuses, list):
            for st in l.item_statuses:
                if isinstance(st, dict) and st.get("item"):
                    log_item_map[st["item"].strip().lower()] = bool(st.get("status", False))

    safety_inc = (
        await db.scalars(
            select(SafetyIncident).where(
                SafetyIncident.project_id == project_id,
                SafetyIncident.date == report_date,
            )
        )
    ).all()
    ppe_ok = any(s.ppe_compliance for s in safety_inc)
    safety_done = any(s.safety_checklist_status == SafetyChecklistStatus.COMPLETED for s in safety_inc)

    qc_rows = (
        await db.scalars(
            select(QCRecord).where(
                QCRecord.project_id == project_id,
                func.date(QCRecord.created_at) == report_date,
            )
        )
    ).all()
    qc_passed_types = " ".join(
        f"{q.inspection_type or ''} {q.test_type or ''}".lower()
        for q in qc_rows
        if (q.status or "").lower() in (QCStatus.PASSED.value.lower(), "pass", "passed", "approved")
    )

    items: List[Dict[str, Any]] = []
    for label in STANDARD_SAFETY_QUALITY_CHECKS:
        lower = label.lower()
        checked = log_item_map.get(lower)
        source = "checklist_log"
        if checked is None:
            if "ppe" in lower or "helmet" in lower:
                checked = ppe_ok or all_done
                source = "safety_incident" if ppe_ok else "auto"
            elif "safety inspection" in lower:
                checked = safety_done or all_done
                source = "safety_incident" if safety_done else "auto"
            elif "concrete" in lower:
                checked = ("concrete" in qc_passed_types) or all_done
                source = "qc_record"
            elif "steel" in lower:
                checked = ("steel" in qc_passed_types) or all_done
                source = "qc_record"
            elif "material" in lower:
                checked = ("material" in qc_passed_types) or all_done
                source = "qc_record"
            else:
                checked = all_done
                source = "auto"

        items.append(
            {
                "item": label,
                "status": bool(checked),
                "remarks": None,
                "source": source,
            }
        )

    return {
        "items": items,
        "safety_observations": dsr.safety_observations if dsr else None,
    }


def _build_tomorrow_planning(dsr: Optional[DailySiteReport]) -> Dict[str, Any]:
    items: List[Dict[str, Any]] = []
    if dsr and dsr.tomorrow_plans:
        for plan in dsr.tomorrow_plans:
            resp_name = (
                plan.responsible_person.full_name
                if plan.responsible_person
                else plan.responsible_person_name
            )
            items.append(
                {
                    "id": plan.id,
                    "activity": plan.activity_name,
                    "location": plan.location or "-",
                    "target_quantity": _q2(plan.target_quantity),
                    "unit": plan.unit or "-",
                    "responsible_person": resp_name or "-",
                }
            )
    return {
        "items": items,
        "work_planned_text": dsr.work_planned if dsr else None,
    }


def _build_approval_verification(
    dsr: Optional[DailySiteReport],
    site_engineer_name: Optional[str],
    project_manager_name: Optional[str],
    client_name: Optional[str],
) -> Dict[str, Any]:
    return {
        "status": dsr.status if dsr else "Draft",
        "prepared_by": {
            "role": "Site Engineer",
            "name": site_engineer_name or (dsr.created_by.full_name if dsr and dsr.created_by else None),
            "date": dsr.created_at.date().isoformat() if dsr and dsr.created_at else None,
            "remarks": (dsr.today_work_summary or dsr.work_done) if dsr else None,
        },
        "checked_by": {
            "role": "Project Manager",
            "name": (dsr.checked_by.full_name if dsr and dsr.checked_by else project_manager_name),
            "date": dsr.checked_at.date().isoformat() if dsr and dsr.checked_at else None,
            "remarks": dsr.checked_remarks if dsr else None,
            "verified": bool(dsr and dsr.checked_by_id),
        },
        "approved_by": {
            "role": "Client / Consultant",
            "name": (dsr.approved_by.full_name if dsr and dsr.approved_by else client_name),
            "date": dsr.approved_at.date().isoformat() if dsr and dsr.approved_at else None,
            "remarks": dsr.approved_remarks if dsr else None,
            "approved": bool(dsr and dsr.status == "Approved"),
        },
    }


async def build_full_dpr_payload(
    db: AsyncSession,
    project_id: int,
    report_date: date,
    dsr_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Builds the full Sections 1-11 (A-H) automated Daily Progress Report payload."""
    project = await db.scalar(
        select(Project)
        .options(selectinload(Project.owner))
        .where(Project.id == project_id)
    )
    if not project:
        return {}

    dsr_stmt = (
        select(DailySiteReport)
        .options(
            selectinload(DailySiteReport.contractor),
            selectinload(DailySiteReport.created_by),
            selectinload(DailySiteReport.site_engineer),
            selectinload(DailySiteReport.project_manager),
            selectinload(DailySiteReport.checked_by),
            selectinload(DailySiteReport.approved_by),
            selectinload(DailySiteReport.rejected_by),
            selectinload(DailySiteReport.tomorrow_plans).selectinload(DSRWorkPlanItem.responsible_person),
            selectinload(DailySiteReport.labour_plans),
            selectinload(DailySiteReport.photos),
        )
    )
    if dsr_id is not None:
        dsr_stmt = dsr_stmt.where(DailySiteReport.id == dsr_id, DailySiteReport.project_id == project_id)
    else:
        dsr_stmt = dsr_stmt.where(
            DailySiteReport.project_id == project_id,
            DailySiteReport.report_date == report_date,
        )
    dsr = await db.scalar(dsr_stmt)
    if dsr:
        report_date = dsr.report_date

    letterhead = await _load_company_letterhead(db, project)
    role_users = await _load_project_role_users(db, project_id)

    site_engineer_name = (
        dsr.site_engineer.full_name
        if dsr and dsr.site_engineer
        else role_users["site_engineer_name"] or (dsr.created_by.full_name if dsr and dsr.created_by else None)
    )
    project_manager_name = (
        dsr.project_manager.full_name
        if dsr and dsr.project_manager
        else role_users["project_manager_name"]
    )
    client_name = project.owner.owner_name if project.owner else None

    shift_label = dsr.shift if dsr and dsr.shift else (
        f"{project.shift_start_time.strftime('%H:%M')}-{project.shift_end_time.strftime('%H:%M')}"
        if project.shift_start_time and project.shift_end_time
        else None
    )
    working_hours = (
        _q2(dsr.working_hours)
        if dsr and dsr.working_hours is not None
        else _derive_project_shift_hours(project)
    )

    project_info = {
        "project_name": project.project_name,
        "project_id": project.business_id or str(project.id),
        "project_pk": project.id,
        "client_name": client_name,
        "contractor_name": dsr.contractor.name if dsr and dsr.contractor else None,
        "site_location": (dsr.site_location if dsr and dsr.site_location else project.site_address),
        "dpr_number": dsr.business_id if dsr else None,
        "report_date": report_date.isoformat(),
        "weather": _enum_str(dsr.weather) if dsr else None,
        "site_engineer": site_engineer_name,
        "project_manager": project_manager_name,
        "working_hours": working_hours,
        "shift": shift_label,
        "status": dsr.status if dsr else "Draft",
        "work_done_note": dsr.work_done if dsr else None,
    }

    work_progress = await _build_work_progress(db, project_id, report_date)
    material_consumption = await _build_material_consumption(db, project_id, report_date)
    labour_attendance = await _build_labour_attendance(db, project_id, report_date, dsr)
    machinery_equipment = await _build_machinery_equipment(db, project_id, report_date)
    fin = await _build_expenses_and_financials(db, project, report_date)
    site_issues = await _build_site_issues(db, project_id, report_date, dsr)
    safety_checklist = await _build_safety_checklist(db, project_id, report_date, dsr)
    tomorrow_planning = _build_tomorrow_planning(dsr)
    approval_verification = _build_approval_verification(
        dsr, site_engineer_name, project_manager_name, client_name
    )

    # Section G: Final Site Status & Remarks
    wp_sum = work_progress["summary"]
    pending_parts = [
        f"{item['pending_qty']:g} {item['unit']} {item['work_description']}"
        for item in work_progress["items"]
        if item["pending_qty"] > 0
    ]
    mat_issues = site_issues["material_issues_summary"] or (
        f"{material_consumption['summary']['out_of_stock_count']} out of stock, "
        f"{material_consumption['summary']['low_stock_count']} low stock"
        if (material_consumption["summary"]["out_of_stock_count"] + material_consumption["summary"]["low_stock_count"]) > 0
        else "None"
    )
    absent_cnt = labour_attendance["summary"]["total_absent"]
    labour_issues = f"{absent_cnt} workers absent" if absent_cnt > 0 else "No shortages"

    down_machines = [
        f"{m['breakdown']} {m['equipment']} breakdown"
        for m in machinery_equipment["items"]
        if m["breakdown"] > 0
    ]
    mach_issues = site_issues["machinery_issues_summary"] or (
        ", ".join(down_machines) if down_machines else "All equipment operational"
    )

    if wp_sum["total_activities"] > 0 and wp_sum["fully_completed_activities"] == wp_sum["total_activities"]:
        overall_status = "Completed"
    elif wp_sum["in_progress_activities"] > 0 or wp_sum["fully_completed_activities"] > 0:
        overall_status = "Work in Progress"
    else:
        overall_status = "Not Started"

    final_site_status = {
        "total_activities": wp_sum["total_activities"],
        "completed_activities": wp_sum["fully_completed_activities"],
        "in_progress": wp_sum["in_progress_activities"],
        "not_started": wp_sum["not_started_activities"],
        "pending_work": ", ".join(pending_parts) if pending_parts else "No pending work",
        "material_issues": mat_issues,
        "labour_issues": labour_issues,
        "machinery_issues": mach_issues,
        "overall_site_status": overall_status,
    }

    # Section H: Site Engineer Final Remarks
    final_remarks = {
        "today_work_completed": (dsr.today_work_summary or dsr.work_done) if dsr else None,
        "pending_work_details": (dsr.pending_work_details if dsr and dsr.pending_work_details else final_site_status["pending_work"]),
        "reasons_for_delay": dsr.reasons_for_delay if dsr else None,
        "additional_material_required": dsr.additional_material_required if dsr else None,
        "additional_labour_required": dsr.additional_labour_required if dsr else None,
        "tomorrow_priority_work": (dsr.tomorrow_priority_work or dsr.work_planned) if dsr else None,
        "client_pm_remarks": (
            dsr.client_pm_remarks
            if dsr and dsr.client_pm_remarks
            else (dsr.approved_remarks or dsr.checked_remarks or dsr.remarks if dsr else None)
        ),
    }

    return {
        "dsr": dsr,
        "company": letterhead,
        "project_info": project_info,
        "work_progress": work_progress,
        "material_consumption": material_consumption,
        "labour_attendance": labour_attendance,
        "machinery_equipment": machinery_equipment,
        "daily_expenses": fin["daily_expenses"],
        "site_issues": site_issues,
        "safety_checklist": safety_checklist,
        "tomorrow_planning": tomorrow_planning,
        "approval_verification": approval_verification,
        "final_summary": {
            "work_completed_pending": work_progress["items"],
            "work_status_dashboard": wp_sum,
            "activity_wise_progress": [
                {"activity": i["work_description"], "progress_percentage": i["progress_percentage"]}
                for i in work_progress["items"]
            ],
            "material_stock_summary": [
                {
                    "material": i["material"],
                    "closing_stock": i["closing_stock"],
                    "unit": i["unit"],
                    "stock_status": i["stock_status"],
                }
                for i in material_consumption["items"]
            ],
            "labour_summary": labour_attendance["summary"],
            "machinery_summary": machinery_equipment["summary"],
            "financial_calculation": fin["financial_summary"],
            "formulas": CALCULATION_FORMULAS,
            "final_site_status": final_site_status,
            "site_engineer_final_remarks": final_remarks,
        },
    }


def serialize_dsr_out(obj: DailySiteReport):
    """Hydrates DSROut with human-readable relationship names safely (no lazy-load IO)."""
    from sqlalchemy import inspect as sa_inspect
    from app.schemas.project import DSROut

    unloaded = sa_inspect(obj).unloaded
    dsr_out = DSROut.model_validate(obj, from_attributes=True)
    if "contractor" not in unloaded and obj.contractor:
        dsr_out.contractor_name = obj.contractor.name
    if "created_by" not in unloaded and obj.created_by:
        dsr_out.created_by_name = obj.created_by.full_name
    if "site_engineer" not in unloaded and obj.site_engineer:
        dsr_out.site_engineer_name = obj.site_engineer.full_name
    if "project_manager" not in unloaded and obj.project_manager:
        dsr_out.project_manager_name = obj.project_manager.full_name
    if "checked_by" not in unloaded and obj.checked_by:
        dsr_out.checked_by_name = obj.checked_by.full_name
    if "approved_by" not in unloaded and obj.approved_by:
        dsr_out.approved_by_name = obj.approved_by.full_name
    if "rejected_by" not in unloaded and obj.rejected_by:
        dsr_out.rejected_by_name = obj.rejected_by.full_name
    if "tomorrow_plans" not in unloaded and obj.tomorrow_plans:
        enriched_plans = []
        for plan, plan_out in zip(obj.tomorrow_plans, dsr_out.tomorrow_plans):
            plan_unloaded = sa_inspect(plan).unloaded
            if (
                "responsible_person" not in plan_unloaded
                and plan.responsible_person
                and not plan_out.responsible_person_name
            ):
                plan_out.responsible_person_name = plan.responsible_person.full_name
            enriched_plans.append(plan_out)
        dsr_out.tomorrow_plans = enriched_plans
    return dsr_out
