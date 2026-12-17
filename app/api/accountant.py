from app.utils.pagination import PaginationParams
from app.schemas.base import PaginatedResponse, PaginationMeta
from app.schemas.accountant import FixedAssetOut
from decimal import Decimal
from datetime import date, datetime
from typing import List, Optional

from fastapi.responses import FileResponse, StreamingResponse
from app.models.accountant import RedevelopmentOffer
from app.schemas.accountant import OfferCreate, OfferOut
from fastapi import APIRouter, Depends, UploadFile, File, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, extract, case, or_
from app.core.enums import AccountType, PaymentMode, PettyCashTransactionType
from app.models.accountant import Account, FixedAsset, JournalEntry, JournalLine, BankTransaction, FundTransfer, GSTReturn, BankAccount, TDSDeduction, VendorBill, PettyCashTransaction, PaymentVoucher
from app.schemas.accountant import (
    AccountCreate,
    AccountOut,
    AccountTreeOut,
    AccountDetailOut,
    AccountUpdate,
    AssetCreate,
    JournalEntryCreate,
    PayablePaymentRequest,
    ReceiptCreate,
    ReceiptCreateOut,
    ReceiptOut,
    ReceiptSummaryOut,
    BankTransactionCreate, BankTransactionOut,
    FundTransferCreate, FundTransferOut,
    GSTReturnCreate, GSTReturnOut, GSTReturnUpdate,
    BankAccountCreate, BankAccountUpdate, BankAccountOut, BankLedgerLine, ReconciliationDashboardOut,
    TDSDeductionCreate, TDSDeductionOut, TDSDeductionUpdate, GSTRegisterItem, GSTDashboardOut, GSTReconciliationMismatch,
    GSTReturnStatus, GSTRecentFiling, GSTImportResult,
    PettyCashTransactionCreate, PettyCashTransactionOut, PettyCashLedgerLine
)
from app.db.session import get_db_session
from app.models.billing import RABill
from app.models.invoice import Invoice, Transaction
from app.models.project import Project
from app.models.user import User
from app.core.dependencies import require_roles, get_request_redis
from app.schemas.payment_voucher import PaymentVoucherOut

from app.utils.helpers import NotFoundError, ValidationError
from app.utils.qr import generate_qr

from app.models.user import UserRole

from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.pagesizes import A4
import os


ACCOUNTANT_READ_ROLES = [
    r.value
    for r in [
        UserRole.ADMIN,
        UserRole.PROJECT_MANAGER,
        UserRole.ACCOUNTANT,
    ]
]

ACCOUNTANT_WRITE_ROLES = [
    r.value
    for r in [
        UserRole.ADMIN,
        UserRole.ACCOUNTANT,
    ]
]


def _resolve_tenant_company_id(current_user: User) -> Optional[int]:
    """Return owning company_id for tenant users, None for Super Admin; 403 if tenantless."""
    if getattr(current_user, "is_super_admin", False) is True:
        return None
    company_id = getattr(current_user, "company_id", None)
    if company_id is None:
        raise HTTPException(
            status_code=403,
            detail="User does not belong to any company.",
        )
    return company_id


def generate_offer_pdf(offer):
    import os
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Image, Table, TableStyle
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle

    BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../"))
    logo_path = os.path.join(BASE_DIR, "static", "logo.png")
    stamp_path = os.path.join(BASE_DIR, "static", "stamp.png")
    phone_icon = os.path.join(BASE_DIR, "static", "phone.png")
    email_icon = os.path.join(BASE_DIR, "static", "email.png")
    loc_icon = os.path.join(BASE_DIR, "static", "location.png")

    file_path = f"media/offers/offer_{offer.id}.pdf"
    os.makedirs("media/offers", exist_ok=True)

    doc = SimpleDocTemplate(file_path, pagesize=A4, rightMargin=50, leftMargin=50, topMargin=80, bottomMargin=50)

    styles = getSampleStyleSheet()

    normal = ParagraphStyle(name='NormalSmall', fontSize=10, leading=16, spaceAfter=6)
    bold = ParagraphStyle(name='Bold', fontSize=10, leading=16, spaceAfter=8, spaceBefore=6)
    title = ParagraphStyle(name='Title', alignment=1, fontSize=14, spaceAfter=18)

    content = []

    date_val = offer.created_at.strftime("%d-%m-%Y") if offer.created_at else "-"

    # ================= HEADER =================
    header = Table([
        [
            Image(logo_path, width=130, height=60) if os.path.exists(logo_path) else "",
            Paragraph("<para align=right>Date : ______________</para>", normal)
        ]
    ], colWidths=[220, 275])

    header.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))

    content.append(header)
    content.append(Spacer(1, 16))

    # ================= TITLE =================
    content.append(Paragraph("<b><u>OFFER LETTER</u></b>", title))
    content.append(Spacer(1, 8))

    # ================= SECOND DATE =================
    content.append(
        Paragraph(f"<para align=right>Date: {date_val}</para>", normal)
    )
    content.append(Spacer(1, 12))

    # ================= ADDRESS =================
    content.append(Paragraph("<b>To,</b>", bold))
    content.append(Paragraph(offer.society_name or "-", normal))
    content.append(Paragraph(offer.address or "-", normal))

    content.append(Spacer(1, 14))

    # ================= SUBJECT =================
    content.append(Paragraph("<b>Subject:- REDEVELOPMENT OFFER LETTER</b>", bold))

    # ================= BODY =================
    content.append(Paragraph("Dear Sir/Madam,", normal))

    content.append(Paragraph(
        "It is my pleasure to write this letter and express my intent of re-developing your society/property.",
        normal
    ))

    content.append(Paragraph(
        f"To brief you about my company, <b>{offer.developer_name}</b> is a well-established name in business. "
        "Its presence in central suburbs like Sinhagad Road, Pune. Since more than a decade, "
        f"<b>{offer.developer_name}</b> has successfully ventured into real estate development.",
        normal
    ))

    content.append(Paragraph(
        f"<b>{offer.developer_name}</b>, a well-crafted initiative by visionary leadership.",
        normal
    ))

    content.append(Paragraph(
        "We have proudly made more than 1000+ families happy with commercial and residential spaces. "
        "The purpose of this offer letter is to set forth our offers which are described below:",
        normal
    ))

    content.append(Paragraph(
        "If there is any query in any of the offer terms, amenities, requests, demands etc., "
        "feel free to reach out to us and we will definitely resolve it.",
        normal
    ))

    content.append(Paragraph("<b>Our Re-Development offer includes:</b>", bold))
    content.append(Spacer(1, 12))

    # ================= TABLE =================
    table = Table([
        ["CARPET AREA", f"EXISTING FLAT OWNER WILL GET {offer.extra_carpet_percent}% EXTRA CARPET AREA."]
    ], colWidths=[150, 340])

    table.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 1, colors.black),
        ("ALIGN", (0, 0), (-1, -1), "LEFT"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("PADDING", (0, 0), (-1, -1), 6),
    ]))

    content.append(table)
    content.append(Spacer(1, 16))

    # ================= NOTE =================
    content.append(Paragraph(
        "<b>Note:</b> Corpus fund, rent, shifting charges, and other expenses shall be mutually finalized.",
        normal
    ))

    content.append(Spacer(1, 20))

    # ================= FOOTER =================
    content.append(Spacer(1, 12))  # small gap
    
    phone_img = f'<img src="{phone_icon}" width="10" height="10"/>' if os.path.exists(phone_icon) else ""
    email_img = f'<img src="{email_icon}" width="10" height="10"/>' if os.path.exists(email_icon) else ""
    loc_img = f'<img src="{loc_icon}" width="10" height="10"/>' if os.path.exists(loc_icon) else ""

    footer = Table([
        [
            Image(stamp_path, width=90, height=90) if os.path.exists(stamp_path) else "",
            Paragraph(
                f"<para align=right>"
                f"{offer.contact_phone or '-'} {phone_img}<br/>"
                f"{offer.contact_email or '-'} {email_img}<br/>"
                f"SITE ADD: S.No.57/6B, Plot No.03, Abhiruchi Mall, Pune {loc_img}"
                f"</para>",
                normal
            )
        ]
    ], colWidths=[180, 310])

    footer.setStyle(TableStyle([
        ('LEFTPADDING', (0, 0), (0, 0), 50),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
    ]))

    content.append(footer)

    # ================= BACKGROUND =================
    def draw_background(canvas, doc):
        from reportlab.lib import colors

        W, H = doc.pagesize

        # 1) WATERMARK
        if os.path.exists(logo_path):
            canvas.saveState()
            canvas.drawImage(logo_path, W/2 - 250, H/2 - 120, width=500, height=240, preserveAspectRatio=True, anchor='c')
            canvas.setFillColor(colors.white)
            canvas.setFillAlpha(0.88)
            canvas.rect(0, 0, W, H, fill=1, stroke=0)
            canvas.restoreState()

        # 2) CORNER RIBBONS
        canvas.saveState()
        
        gold = colors.HexColor("#D4AF37")
        grey = colors.HexColor("#666666")

        # Top Right
        canvas.setFillColor(gold)
        p = canvas.beginPath()
        p.moveTo(W, H-40)
        p.lineTo(W-40, H)
        p.lineTo(W-100, H)
        p.lineTo(W, H-100)
        p.close()
        canvas.drawPath(p, fill=1, stroke=0)

        canvas.setFillColor(grey)
        p = canvas.beginPath()
        p.moveTo(W, H-120)
        p.lineTo(W-120, H)
        p.lineTo(W-140, H)
        p.lineTo(W, H-140)
        p.close()
        canvas.drawPath(p, fill=1, stroke=0)

        # Bottom Left
        canvas.setFillColor(gold)
        p = canvas.beginPath()
        p.moveTo(0, 40)
        p.lineTo(40, 0)
        p.lineTo(100, 0)
        p.lineTo(0, 100)
        p.close()
        canvas.drawPath(p, fill=1, stroke=0)

        canvas.setFillColor(grey)
        p = canvas.beginPath()
        p.moveTo(0, 120)
        p.lineTo(120, 0)
        p.lineTo(140, 0)
        p.lineTo(0, 140)
        p.close()
        canvas.drawPath(p, fill=1, stroke=0)

        canvas.restoreState()

    doc.build(content, onFirstPage=draw_background)

    return file_path


router = APIRouter(prefix="/accountant", tags=["Accountant"])


@router.post("/accounts", response_model=AccountOut)
async def create_account(
    payload: AccountCreate,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_WRITE_ROLES)),
):
    from sqlalchemy.exc import IntegrityError as SAIntegrityError
    # Normalize type to lowercase to match AccountType enum values
    data = payload.dict()
    if isinstance(data.get("type"), str):
        data["type"] = data["type"].lower()
    
    # Enforce company_id
    if "company_id" in data:
        del data["company_id"]
    
    obj = Account(company_id=current_user.company_id, **data)
    db.add(obj)
    try:
        await db.commit()
    except (SAIntegrityError, Exception) as e:
        await db.rollback()
        if "Duplicate" in str(e) or "UNIQUE" in str(e).upper() or "1062" in str(e):
            # Return existing account with same code
            existing = await db.scalar(
                select(Account).where(Account.code == payload.code)
            )
            if existing:
                out = AccountOut.from_orm(existing)
                out.status = "Active"
                out.current_balance = 0.0
                out.opening_balance = 0.0
                return out
        raise HTTPException(status_code=500, detail=f"Database error: {str(e)}")
    await db.refresh(obj)
    
    out = AccountOut.from_orm(obj)
    out.status = "Active"
    out.current_balance = 0.0
    out.opening_balance = 0.0
    return out

@router.get("/accounts", response_model=list[AccountOut])
async def list_accounts(
    type: Optional[str] = None,
    search: Optional[str] = None,
    status: Optional[str] = None,
    page: int = 1,
    limit: int = 100,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
):
    # Base query
    query = select(Account).where(Account.company_id == current_user.company_id)
    
    if type:
        query = query.where(Account.type == type)
        
    if search:
        query = query.where(Account.name.ilike(f"%{search}%") | Account.code.ilike(f"%{search}%"))
        
    if status == "Active":
        query = query.where(~Account.name.endswith("[Inactive]"))
    elif status == "Inactive":
        query = query.where(Account.name.endswith("[Inactive]"))
        
    query = query.order_by(Account.id).offset((page - 1) * limit).limit(limit)
    accounts = (await db.execute(query)).scalars().all()
    
    # Calculate balances
    out_list = []
    for acc in accounts:
        # Determine status
        acc_status = "Inactive" if acc.name.endswith("[Inactive]") else "Active"
        
        # Strip suffix for display if needed, but we can just leave it as is or strip it
        display_name = acc.name.replace(" [Inactive]", "") if acc.name.endswith(" [Inactive]") else acc.name
        
        # Calculate balance
        bal_query = await db.execute(
            select(
                func.sum(JournalLine.debit).label("debit"),
                func.sum(JournalLine.credit).label("credit")
            )
            .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
            .where(JournalLine.account_id == acc.id)
            .where(JournalEntry.status == "Posted")
        )
        bal_row = bal_query.first()
        debit = bal_row.debit or 0
        credit = bal_row.credit or 0
        
        if acc.type in [AccountType.ASSET, AccountType.EXPENSE]:
            balance = float(debit - credit)
        else:
            balance = float(credit - debit)
            
        out = AccountOut.from_orm(acc)
        out.name = display_name
        out.status = acc_status
        out.current_balance = balance
        out.opening_balance = 0.0 # Setup opening balance logic if we had a dedicated field, else 0
        
        out_list.append(out)
        
    return out_list

@router.get("/accounts/tree", response_model=list[AccountTreeOut])
async def get_accounts_tree(
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
):
    accounts = (await db.execute(select(Account).where(Account.company_id == current_user.company_id).order_by(Account.id))).scalars().all()
    
    # Build tree
    acc_map = {}
    for acc in accounts:
        display_name = acc.name.replace(" [Inactive]", "") if acc.name.endswith(" [Inactive]") else acc.name
        acc_status = "Inactive" if acc.name.endswith("[Inactive]") else "Active"
        
        out = AccountTreeOut.from_orm(acc)
        out.name = display_name
        out.status = acc_status
        out.current_balance = 0.0
        out.opening_balance = 0.0
        out.children = []
        acc_map[acc.id] = out
        
    tree = []
    for acc in accounts:
        if acc.parent_id and acc.parent_id in acc_map:
            acc_map[acc.parent_id].children.append(acc_map[acc.id])
        else:
            tree.append(acc_map[acc.id])
            
    return tree

@router.get("/accounts/export")
async def export_accounts(
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
):
    import io, csv
    from fastapi.responses import StreamingResponse
    accounts = (await db.execute(select(Account).where(Account.company_id == current_user.company_id).order_by(Account.id))).scalars().all()
    
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["Account Code", "Account Name", "Type", "Parent Account", "Opening Balance", "Current Balance", "Status"])
    
    parent_map = {acc.id: acc.name for acc in accounts}
    
    for acc in accounts:
        display_name = acc.name.replace(" [Inactive]", "") if acc.name.endswith(" [Inactive]") else acc.name
        acc_status = "Inactive" if acc.name.endswith("[Inactive]") else "Active"
        
        bal_query = await db.execute(
            select(
                func.sum(JournalLine.debit).label("debit"),
                func.sum(JournalLine.credit).label("credit")
            )
            .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
            .where(JournalLine.account_id == acc.id)
            .where(JournalEntry.status == "Posted")
        )
        bal_row = bal_query.first()
        debit = bal_row.debit or 0
        credit = bal_row.credit or 0
        
        if acc.type in [AccountType.ASSET, AccountType.EXPENSE]:
            balance = float(debit - credit)
        else:
            balance = float(credit - debit)
            
        parent_name = parent_map.get(acc.parent_id, "")
        
        writer.writerow([
            acc.code,
            display_name,
            acc.type.value if hasattr(acc.type, 'value') else str(acc.type),
            parent_name,
            0.0,
            balance,
            acc_status
        ])
        
    buffer.seek(0)
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=chart_of_accounts.csv"},
    )


@router.get(
    "/accounts/import/template",
    summary="Download Accounts Import CSV Template",
    description="Download a ready-to-fill UTF-8 CSV template compatible with POST /api/v1/accountant/accounts/import.",
)
async def download_accounts_import_template(
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
):
    import csv
    import io
    from fastapi.responses import StreamingResponse

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["Account Code", "Account Name", "Type", "Parent Account"])
    writer.writerows(
        [
            ["1010", "Petty Cash", "Asset", ""],
            ["2010", "Vendor Payable", "Liability", ""],
            ["4010", "Project Billing Income", "Income", ""],
            ["5010", "Site Cement Expense", "Expense", ""],
        ]
    )
    buffer.seek(0)
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": "attachment; filename=accounts_import_template.csv"
        },
    )


@router.post(
    "/accounts/import",
    summary="Import Accounts from CSV",
    description=(
        "Upload a UTF-8 `.csv` file with required headers: `Account Code`, `Account Name`, `Type` "
        "(or `Name`, `Code`, `Type`) and optional `Parent Account` / `Parent ID`. "
        "Allowed `Type` values: `Asset`, `Liability`, `Equity`, `Income` (`Revenue`), `Expense`. "
        "Leave `Parent Account` blank for root accounts, or provide an existing parent account ID/name. "
        "Use `GET /api/v1/accountant/accounts/import/template` to download a sample CSV template."
    ),
)
async def import_accounts(
    file: UploadFile = File(...),
    current_user: User = Depends(require_roles(ACCOUNTANT_WRITE_ROLES)),
    db: AsyncSession = Depends(get_db_session)
):
    try:
        import csv
        from app.core.enums import AccountType
        from sqlalchemy import select

        if file.filename and not file.filename.lower().endswith(".csv"):
            raise HTTPException(
                status_code=400,
                detail="Only CSV files are supported."
            )

        content = await file.read()
        if not content or not content.strip():
            raise HTTPException(
                status_code=400,
                detail="Uploaded file is empty."
            )

        # Validated encoding decoding (UTF-8 BOM via utf-8-sig, UTF-8, and strictly validated cp1252)
        text = None
        for enc in ("utf-8-sig", "utf-8"):
            try:
                text = content.decode(enc)
                break
            except UnicodeDecodeError:
                pass

        if text is None:
            try:
                candidate = content.decode("cp1252")
                if "\x00" not in candidate:
                    text = candidate
            except (UnicodeDecodeError, Exception):
                pass

        if text is None or "\x00" in text:
            raise HTTPException(
                status_code=400,
                detail="Invalid file encoding or binary content. Please upload a valid UTF-8 encoded CSV file."
            )

        lines = text.splitlines()
        if not lines:
            raise HTTPException(
                status_code=400,
                detail="Uploaded file is empty."
            )

        valid = 0
        errors = []

        try:
            reader = csv.reader(lines)
            header = next(reader, None)
        except Exception:
            raise HTTPException(
                status_code=400,
                detail="Malformed CSV file structure."
            )

        if header is None:
            return {
                "valid_records": 0,
                "errors": ["File contains no header row or data."],
                "message": "Import failed due to errors"
            }

        # Detect header mapping if headers exist
        name_idx = 0
        code_idx = 1
        type_idx = 2
        parent_idx: Optional[int] = None

        header_clean = [h.strip().lower().lstrip("\ufeff") for h in header]
        parent_header_names = (
            "parent account",
            "parent_account",
            "parent_id",
            "parentid",
            "parent",
        )
        for p_hdr in parent_header_names:
            if p_hdr in header_clean:
                parent_idx = header_clean.index(p_hdr)
                break

        if "account code" in header_clean and "account name" in header_clean:
            code_idx = header_clean.index("account code")
            name_idx = header_clean.index("account name")
            type_idx = header_clean.index("type") if "type" in header_clean else 2
        elif "name" in header_clean and "code" in header_clean:
            name_idx = header_clean.index("name")
            code_idx = header_clean.index("code")
            type_idx = header_clean.index("type") if "type" in header_clean else 2
        else:
            raise HTTPException(
                status_code=400,
                detail="Missing required CSV columns. Required headers: 'Account Name', 'Account Code', 'Type'."
            )

        rows_data = []
        for i, parts in enumerate(reader, start=2):
            if not parts or not any(p.strip() for p in parts):
                continue
            rows_data.append((i, parts))

        if not rows_data:
            return {
                "valid_records": 0,
                "errors": ["No account records found in CSV file."],
                "message": "Import failed due to errors"
            }

        company_accounts = (
            await db.scalars(
                select(Account).where(Account.company_id == current_user.company_id)
            )
        ).all()
        existing_codes = {acc.code for acc in company_accounts}
        existing_parent_ids = {acc.id for acc in company_accounts}
        existing_parent_names: dict[str, int] = {}
        for acc in company_accounts:
            clean_acc_name = (
                acc.name.replace(" [Inactive]", "")
                if acc.name and acc.name.endswith(" [Inactive]")
                else (acc.name or "")
            ).strip().lower()
            if clean_acc_name and clean_acc_name not in existing_parent_names:
                existing_parent_names[clean_acc_name] = acc.id

        _null_parent_placeholders = {
            "null",
            "none",
            "nil",
            "n/a",
            "na",
            "undefined",
            "-",
        }

        seen_file_codes = set()
        accounts_to_create = []

        for i, parts in rows_data:
            req_len = max(name_idx, code_idx, type_idx) + 1
            if len(parts) < req_len:
                errors.append(f"Line {i}: Missing required columns")
                continue

            name = parts[name_idx].strip()
            code = parts[code_idx].strip()
            type_str = parts[type_idx].strip()
            parent_id_str = (
                parts[parent_idx].strip()
                if parent_idx is not None and len(parts) > parent_idx and parts[parent_idx].strip()
                else None
            )

            if not name:
                errors.append(f"Line {i}: Account name cannot be empty")
                continue
            if len(name) > 100:
                errors.append(f"Line {i}: Account name cannot exceed 100 characters")
                continue
            if not code:
                errors.append(f"Line {i}: Account code cannot be empty")
                continue
            if len(code) > 20:
                errors.append(f"Line {i}: Account code cannot exceed 20 characters")
                continue

            type_clean = type_str.lower()
            if type_clean == "revenue":
                type_clean = "income"

            try:
                acc_type = AccountType(type_clean)
            except ValueError:
                allowed = ", ".join([t.value.title() for t in AccountType])
                errors.append(f"Line {i}: Invalid account type '{type_str}'. Allowed types: {allowed}")
                continue

            if code in existing_codes:
                errors.append(f"Line {i}: Account with code '{code}' already exists in company")
                continue

            if code in seen_file_codes:
                errors.append(f"Line {i}: Duplicate account code '{code}' within uploaded file")
                continue

            seen_file_codes.add(code)

            parent_id = None
            if parent_id_str and parent_id_str.lower() not in _null_parent_placeholders:
                try:
                    parsed_parent_id = int(parent_id_str)
                except ValueError:
                    matched_id = existing_parent_names.get(parent_id_str.lower())
                    if matched_id is None:
                        errors.append(f"Line {i}: Invalid parent ID '{parent_id_str}'")
                        continue
                    parent_id = matched_id
                else:
                    if parsed_parent_id <= 0 or parsed_parent_id not in existing_parent_ids:
                        errors.append(
                            f"Line {i}: Parent account ID '{parent_id_str}' not found in company"
                        )
                        continue
                    parent_id = parsed_parent_id

            acc = Account(
                name=name,
                code=code,
                type=acc_type,
                parent_id=parent_id,
                company_id=current_user.company_id
            )
            accounts_to_create.append(acc)
            valid += 1

        if valid > 0 and len(errors) == 0:
            db.add_all(accounts_to_create)
            try:
                await db.commit()
            except Exception as commit_err:
                await db.rollback()
                raise HTTPException(
                    status_code=400,
                    detail=f"Import failed during database commit: {str(commit_err)}"
                )
        else:
            await db.rollback()

        if errors:
            raise HTTPException(
                status_code=400,
                detail="; ".join(errors)
            )

        return {
            "valid_records": valid,
            "errors": [],
            "message": "Import successful"
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail=f"IMPORT_DEBUG_ERROR: {type(exc).__name__}: {str(exc)}"
        )

@router.get("/accounts/{id}", response_model=AccountDetailOut)
async def get_account_detail(
    id: int,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
):
    acc = await db.scalar(select(Account).where(Account.id == id, Account.company_id == current_user.company_id))
    if not acc:
        raise NotFoundError("Account not found")
        
    display_name = acc.name.replace(" [Inactive]", "") if acc.name.endswith(" [Inactive]") else acc.name
    acc_status = "Inactive" if acc.name.endswith("[Inactive]") else "Active"
    
    bal_query = await db.execute(
        select(
            func.sum(JournalLine.debit).label("debit"),
            func.sum(JournalLine.credit).label("credit")
        )
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .where(JournalLine.account_id == acc.id)
        .where(JournalEntry.status == "Posted")
    )
    bal_row = bal_query.first()
    debit = bal_row.debit or 0
    credit = bal_row.credit or 0
    
    if acc.type in [AccountType.ASSET, AccountType.EXPENSE]:
        balance = float(debit - credit)
    else:
        balance = float(credit - debit)
        
    out = AccountDetailOut.from_orm(acc)
    out.name = display_name
    out.status = acc_status
    out.current_balance = balance
    out.opening_balance = 0.0
    
    if acc.parent_id:
        parent = await db.scalar(select(Account).where(Account.id == acc.parent_id, Account.company_id == current_user.company_id))
        if parent:
            p_out = AccountOut.from_orm(parent)
            p_out.name = parent.name.replace(" [Inactive]", "") if parent.name.endswith(" [Inactive]") else parent.name
            p_out.status = "Inactive" if parent.name.endswith("[Inactive]") else "Active"
            out.parent = p_out
            
    children = (await db.execute(select(Account).where(Account.parent_id == acc.id, Account.company_id == current_user.company_id))).scalars().all()
    for child in children:
        c_out = AccountOut.from_orm(child)
        c_out.name = child.name.replace(" [Inactive]", "") if child.name.endswith(" [Inactive]") else child.name
        c_out.status = "Inactive" if child.name.endswith("[Inactive]") else "Active"
        out.children.append(c_out)
        
    return out

@router.patch("/accounts/{id}", response_model=AccountOut)
async def update_account(
    id: int,
    payload: AccountUpdate,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_WRITE_ROLES)),
):
    acc = await db.scalar(select(Account).where(Account.id == id, Account.company_id == current_user.company_id))
    if not acc:
        raise NotFoundError("Account not found")
        
    # Check parent cycle
    if payload.parent_id is not None:
        if payload.parent_id == id:
            raise ValidationError("Account cannot be its own parent")
        # Could do full cycle check here, keeping it simple for now
        
    is_inactive = acc.name.endswith(" [Inactive]")
    base_name = acc.name.replace(" [Inactive]", "") if is_inactive else acc.name
    
    if payload.name:
        base_name = payload.name
        
    if payload.status:
        is_inactive = (payload.status == "Inactive")
        
    acc.name = f"{base_name} [Inactive]" if is_inactive else base_name
    
    if payload.code:
        acc.code = payload.code
        
    if payload.parent_id is not None:
        acc.parent_id = payload.parent_id
        
    await db.commit()
    await db.refresh(acc)
    
    out = AccountOut.from_orm(acc)
    out.name = base_name
    out.status = "Inactive" if is_inactive else "Active"
    return out

@router.delete("/accounts/{id}")
async def delete_account(
    id: int,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_WRITE_ROLES)),
):
    acc = await db.scalar(select(Account).where(Account.id == id, Account.company_id == current_user.company_id))
    if not acc:
        raise NotFoundError("Account not found")
        
    # Check journal history
    usage_count = await db.scalar(select(func.count(JournalLine.id)).where(JournalLine.account_id == acc.id))
    
    if usage_count and usage_count > 0:
        # Soft delete by renaming
        if not acc.name.endswith(" [Inactive]"):
            acc.name = f"{acc.name} [Inactive]"
            await db.commit()
        return {"message": "Account marked inactive (has financial history)"}
    else:
        # Hard delete safely
        from sqlalchemy.exc import IntegrityError
        from fastapi import HTTPException
        try:
            await db.delete(acc)
            await db.commit()
            return {"message": "Account deleted permanently"}
        except IntegrityError:
            await db.rollback()
            raise HTTPException(status_code=400, detail="Cannot delete account with existing transactions or dependencies")

@router.get("/accounts/{id}/ledger")
async def get_account_ledger(
    id: int,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
):
    acc = await db.scalar(select(Account).where(Account.id == id, Account.company_id == current_user.company_id))
    if not acc:
        raise NotFoundError("Account not found")
        
    query = (
        select(JournalLine, JournalEntry)
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .where(JournalLine.account_id == id)
        .where(JournalEntry.status == "Posted")
        .order_by(JournalEntry.created_at.asc())
    )
    
    results = await db.execute(query)
    
    ledger = []
    running_balance = 0.0
    
    is_normal_debit = acc.type in [AccountType.ASSET, AccountType.EXPENSE]
    
    for line, entry in results:
        if is_normal_debit:
            running_balance += float(line.debit - line.credit)
        else:
            running_balance += float(line.credit - line.debit)
            
        ledger.append({
            "date": entry.created_at.date().isoformat() if entry.created_at else None,
            "voucher_no": f"JV-{entry.id}",
            "description": entry.description,
            "debit": float(line.debit),
            "credit": float(line.credit),
            "balance": running_balance
        })
        
    return ledger

async def _get_scoped_project_or_404(
    db: AsyncSession,
    project_id: int,
    company_id: Optional[int],
) -> Project:
    """Return Project if it exists and belongs to the caller's company scope."""
    project = await db.get(Project, project_id)
    if not project or (company_id is not None and project.company_id != company_id):
        raise NotFoundError("Project not found")
    return project


@router.post("/receipts", response_model=ReceiptCreateOut)
async def create_receipt(
    payload: ReceiptCreate,
    current_user: User = Depends(require_roles(ACCOUNTANT_WRITE_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    if payload.amount <= 0:
        raise ValidationError("Invalid amount")

    company_id = _resolve_tenant_company_id(current_user)
    project = await _get_scoped_project_or_404(db, payload.project_id, company_id)

    mode_val = payload.mode.value if hasattr(payload.mode, "value") else str(payload.mode)

    txn = Transaction(
        project_id=payload.project_id,
        invoice_id=None,
        type="receipt",
        amount=payload.amount,
        mode=mode_val,
        reference=payload.reference,
        created_by=current_user.id,
    )

    db.add(txn)
    await db.commit()
    await db.refresh(txn)

    return ReceiptCreateOut(
        message="Receipt recorded",
        id=txn.id,
        project_id=txn.project_id,
        project_name=project.project_name,
        type=txn.type,
        amount=float(txn.amount),
        mode=txn.mode,
        reference=txn.reference,
        created_by=txn.created_by,
        created_at=txn.created_at,
    )


def _to_receipt_out(txn: Transaction, project_name: Optional[str]) -> ReceiptOut:
    """Serialize Transaction receipt row with its owning project_name."""
    return ReceiptOut(
        id=txn.id,
        project_id=txn.project_id,
        project_name=project_name,
        invoice_id=txn.invoice_id,
        vendor_bill_id=txn.vendor_bill_id,
        journal_entry_id=txn.journal_entry_id,
        type=txn.type,
        amount=float(txn.amount),
        mode=txn.mode.value if hasattr(txn.mode, "value") else str(txn.mode),
        reference=txn.reference,
        linked_to=txn.linked_to,
        created_by=txn.created_by,
        created_at=txn.created_at,
        updated_at=txn.updated_at,
    )


async def _get_scoped_receipt_or_404(
    db: AsyncSession,
    receipt_id: int,
    company_id: Optional[int],
) -> tuple[Transaction, Optional[str]]:
    """Fetch a receipt transaction enforced within the caller's company scope."""
    stmt = (
        select(Transaction, Project.project_name)
        .join(Project, Project.id == Transaction.project_id)
        .where(
            Transaction.id == receipt_id,
            Transaction.type == "receipt",
        )
    )
    if company_id is not None:
        stmt = stmt.where(Project.company_id == company_id)

    row = (await db.execute(stmt)).first()
    if not row:
        raise NotFoundError("Receipt not found")
    return row[0], row[1]


@router.get("/receipts", response_model=List[ReceiptOut])
async def list_receipts(
    project_id: Optional[int] = Query(None, gt=0),
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    company_id = _resolve_tenant_company_id(current_user)
    if project_id is not None:
        await _get_scoped_project_or_404(db, project_id, company_id)

    stmt = (
        select(Transaction, Project.project_name)
        .join(Project, Project.id == Transaction.project_id)
        .where(Transaction.type == "receipt")
    )
    if company_id is not None:
        stmt = stmt.where(Project.company_id == company_id)
    if project_id is not None:
        stmt = stmt.where(Transaction.project_id == project_id)

    stmt = stmt.order_by(Transaction.id.desc())
    rows = (await db.execute(stmt)).all()
    return [_to_receipt_out(txn, project_name) for txn, project_name in rows]


@router.get("/receipts/summary", response_model=ReceiptSummaryOut)
async def receipt_summary(
    project_id: Optional[int] = Query(None, gt=0),
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    company_id = _resolve_tenant_company_id(current_user)
    if project_id is not None:
        await _get_scoped_project_or_404(db, project_id, company_id)

    stmt = (
        select(
            func.count(Transaction.id),
            func.sum(Transaction.amount),
        )
        .select_from(Transaction)
        .join(Project, Project.id == Transaction.project_id)
        .where(Transaction.type == "receipt")
    )
    if company_id is not None:
        stmt = stmt.where(Project.company_id == company_id)
    if project_id is not None:
        stmt = stmt.where(Transaction.project_id == project_id)

    row = (await db.execute(stmt)).first()
    total_count = int(row[0] or 0) if row else 0
    total_amount = float(row[1] or 0) if row else 0.0
    return ReceiptSummaryOut(
        total_receipts=total_amount,
        total_count=total_count,
        total_amount=total_amount,
    )


@router.get("/receipts/{id}", response_model=ReceiptOut)
async def get_receipt(
    id: int,
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    company_id = _resolve_tenant_company_id(current_user)
    txn, project_name = await _get_scoped_receipt_or_404(db, id, company_id)
    return _to_receipt_out(txn, project_name)


@router.post("/receipts/{id}/reverse")
async def reverse_receipt(
    id: int,
    current_user: User = Depends(require_roles(ACCOUNTANT_WRITE_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    company_id = _resolve_tenant_company_id(current_user)
    txn, _ = await _get_scoped_receipt_or_404(db, id, company_id)

    if txn.reference and txn.reference.startswith("REV-"):
        raise ValidationError("Cannot reverse a reversal transaction")

    existing_reversal = await db.scalar(
        select(Transaction).where(Transaction.reference == f"REV-{txn.id}")
    )
    if existing_reversal:
        raise ValidationError("Receipt has already been reversed")

    reversal = Transaction(
        project_id=txn.project_id,
        invoice_id=None,
        type="receipt",
        amount=-txn.amount,
        mode=txn.mode,
        reference=f"REV-{txn.id}",
        created_by=current_user.id,
    )
    db.add(reversal)
    await db.commit()
    await db.refresh(reversal)

    return {
        "message": "Receipt reversed successfully",
        "original_receipt_id": txn.id,
        "reversal_transaction_id": reversal.id,
        "original_amount": float(txn.amount),
        "reversed_amount": float(reversal.amount),
        "reference": reversal.reference
    }

@router.get("/payables/outstanding")
async def outstanding_payables(
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    company_id = _resolve_tenant_company_id(current_user)

    ra_stmt = select(RABill).order_by(RABill.created_at.desc())
    paid_stmt = (
        select(Transaction.linked_to, func.sum(Transaction.amount))
        .where(Transaction.linked_to.like("ra:%"))
        .group_by(Transaction.linked_to)
    )
    if company_id is not None:
        ra_stmt = ra_stmt.join(Project, RABill.project_id == Project.id).where(
            Project.company_id == company_id
        )
        paid_stmt = paid_stmt.join(Project, Transaction.project_id == Project.id).where(
            Project.company_id == company_id
        )

    rows = (await db.execute(ra_stmt)).scalars().all()
    paid_map = dict((await db.execute(paid_stmt)).all())

    result = []

    for ra in rows:
        key = f"ra:{ra.id}"
        paid = paid_map.get(key, 0) or Decimal(0)

        pending = Decimal(ra.total_amount) - paid

        if pending <= 0:
            continue
            
        status = "partial" if paid > 0 else "pending"

        result.append(
            {
                "ra_id": ra.id,
                "project_id": ra.project_id,
                "contractor_id": ra.contractor_id,
                "total_amount": float(ra.total_amount),
                "paid_amount": float(paid),
                "pending_amount": float(pending),
                "status": status,
            }
        )

    return result

@router.get("/payment-requests", response_model=list[PaymentVoucherOut])
async def list_payment_requests(
    status: Optional[str] = None,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES))
):
    from app.models.accountant import VendorBill
    from app.models.project import Project
    from app.models.material import Supplier
    from app.models.contractor import Contractor
    from sqlalchemy.orm import aliased
    from sqlalchemy import case
    
    company_id = _resolve_tenant_company_id(current_user)

    query = (
        select(
            PaymentVoucher,
            Project.project_name,
            case(
                (PaymentVoucher.party_type.in_(["Vendor", "Supplier"]), Supplier.supplier_name),
                (PaymentVoucher.party_type == "Contractor", Contractor.name),
                else_=None
            ).label("party_name")
        )
        .outerjoin(VendorBill, PaymentVoucher.vendor_bill_id == VendorBill.id)
        .outerjoin(Project, VendorBill.project_id == Project.id)
        .outerjoin(Supplier, (PaymentVoucher.party_type.in_(["Vendor", "Supplier"])) & (PaymentVoucher.supplier_id == Supplier.id))
        .outerjoin(Contractor, (PaymentVoucher.party_type == "Contractor") & (PaymentVoucher.contractor_id == Contractor.id))
        .order_by(PaymentVoucher.created_at.desc())
    )

    if company_id is not None:
        query = query.where(
            (VendorBill.company_id == company_id) | (Project.company_id == company_id)
        )

    if status:
        query = query.where(PaymentVoucher.status == status)
        
    rows = (await db.execute(query)).all()
    
    items = []
    for row in rows:
        pv = row.PaymentVoucher
        pv_dict = pv.__dict__.copy()
        pv_dict["project_name"] = row.project_name
        pv_dict["party_name"] = row.party_name
        items.append(PaymentVoucherOut.model_validate(pv_dict))
        
    return items

@router.get("/payables")
async def list_payables(
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    company_id = _resolve_tenant_company_id(current_user)

    ra_stmt = select(RABill).order_by(RABill.created_at.desc())
    paid_stmt = (
        select(Transaction.linked_to, func.sum(Transaction.amount))
        .where(Transaction.linked_to.like("ra:%"))
        .group_by(Transaction.linked_to)
    )
    if company_id is not None:
        ra_stmt = ra_stmt.join(Project, RABill.project_id == Project.id).where(
            Project.company_id == company_id
        )
        paid_stmt = paid_stmt.join(Project, Transaction.project_id == Project.id).where(
            Project.company_id == company_id
        )

    rows = (await db.execute(ra_stmt)).scalars().all()
    paid_map = dict((await db.execute(paid_stmt)).all())

    result = []

    for ra in rows:
        key = f"ra:{ra.id}"
        paid = paid_map.get(key, 0) or Decimal(0)

        pending = Decimal(ra.total_amount) - paid

        if pending == 0:
            status = "paid"
        elif paid > 0:
            status = "partial"
        else:
            status = "pending"

        result.append(
            {
                "ra_id": ra.id,
                "project_id": ra.project_id,
                "contractor_id": ra.contractor_id,
                "total_amount": float(ra.total_amount),
                "paid_amount": float(paid),
                "pending_amount": float(pending),
                "status": status,
            }
        )

    return result


@router.post("/payables/{ra_id}/pay")
async def pay_contractor(
    ra_id: int,
    payload: PayablePaymentRequest,
    current_user: User = Depends(require_roles(ACCOUNTANT_WRITE_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    ra = await db.get(RABill, ra_id)

    if not ra:
        raise NotFoundError("RA Bill not found")

    project = await db.get(Project, ra.project_id) if ra.project_id else None
    is_sa = getattr(current_user, "is_super_admin", False) is True
    if (
        not is_sa
        and current_user.company_id is not None
        and project is not None
        and project.company_id != current_user.company_id
    ):
        raise NotFoundError("RA Bill not found")
    ra_company_id = (
        project.company_id if project else None
    ) or current_user.company_id

    if ra.status not in ["Approved", "Partial", "Paid"]:
        raise ValidationError("Bill must be approved")

    paid = await db.scalar(
        select(func.sum(Transaction.amount)).where(
            Transaction.linked_to == f"ra:{ra.id}"
        )
    ) or Decimal(0)

    pending = Decimal(ra.total_amount) - paid

    if payload.amount <= 0:
        raise ValidationError("Invalid amount")

    req_amount = Decimal(str(payload.amount)).quantize(Decimal('0.01'))
    pending_amount = pending.quantize(Decimal('0.01'))

    if req_amount > pending_amount:
        raise ValidationError("Amount exceeds pending")

    # Get Account IDs scoped to company_id
    contractor_acc = None
    for code in ["CONTRACTOR_PAYABLE", "LIA-001", "LIA-CONTRACTOR"]:
        acc_stmt = select(Account.id).where(Account.code == code)
        if ra_company_id is not None:
            acc_stmt = acc_stmt.where(Account.company_id == ra_company_id)
        contractor_acc = await db.scalar(acc_stmt)
        if contractor_acc:
            break
    if not contractor_acc and ra_company_id is not None:
        from app.utils.accounting import _get_or_create_company_account

        created_acc = await _get_or_create_company_account(
            db,
            code="CONTRACTOR_PAYABLE",
            name="Contractor Payable",
            account_type=AccountType.LIABILITY,
            company_id=ra_company_id,
        )
        contractor_acc = created_acc.id
    if not contractor_acc:
        from fastapi import HTTPException
        raise HTTPException(status_code=400, detail="Contractor liability account is not configured.")

    bank_acc = None
    for code in ["BANK", "BANK-001", "CASH-001", "CASH"]:
        bank_stmt = select(Account.id).where(Account.code == code)
        if ra_company_id is not None:
            bank_stmt = bank_stmt.where(Account.company_id == ra_company_id)
        bank_acc = await db.scalar(bank_stmt)
        if bank_acc:
            break
    if not bank_acc:
        from app.core.enums import AccountType as AT

        asset_stmt = select(Account.id).where(Account.type == AT.ASSET)
        if ra_company_id is not None:
            asset_stmt = asset_stmt.where(Account.company_id == ra_company_id)
        bank_acc = await db.scalar(asset_stmt)

    if not contractor_acc or not bank_acc:
        raise ValidationError("Required accounts not configured")

    txn = Transaction(
        project_id=ra.project_id,
        type="payment",
        amount=payload.amount,
        mode=payload.mode,
        reference=payload.reference,
        linked_to=f"ra:{ra.id}",
        created_by=current_user.id,
    )
    db.add(txn)

    entry = JournalEntry(
        description=f"Payment for RA {ra.id}",
        entry_type="Payment",
        entry_date=date.today(),
        status="Posted",
        created_by=current_user.id,
    )
    db.add(entry)
    await db.flush()  # get entry.id

    db.add_all(
        [
            JournalLine(
                entry_id=entry.id,
                account_id=contractor_acc,
                debit=payload.amount,
                credit=0,
            ),
            JournalLine(
                entry_id=entry.id, account_id=bank_acc, debit=0, credit=payload.amount
            ),
        ]
    )

    new_paid = paid + payload.amount
    new_pending = Decimal(ra.total_amount) - new_paid

    ra.status = "Paid" if new_pending == 0 else "Partial"

    #  IMPORTANT
    await db.commit()

    return {
        "message": "Payment recorded",
        "paid": str(new_paid),
        "pending": str(new_pending),
        "status": ra.status,
    }


@router.get("/transactions")
async def list_transactions(
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
):
    company_id = _resolve_tenant_company_id(current_user)
    stmt = select(Transaction).order_by(Transaction.created_at.desc())
    if company_id is not None:
        stmt = stmt.join(Project, Transaction.project_id == Project.id).where(
            Project.company_id == company_id
        )
    rows = (await db.execute(stmt)).scalars().all()
    return rows


@router.get("/payables/summary")
async def payable_summary(
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
):
    company_id = _resolve_tenant_company_id(current_user)

    ra_stmt = select(RABill).order_by(RABill.created_at.desc())
    paid_stmt = (
        select(Transaction.linked_to, func.sum(Transaction.amount))
        .where(Transaction.linked_to.like("ra:%"))
        .group_by(Transaction.linked_to)
    )
    if company_id is not None:
        ra_stmt = ra_stmt.join(Project, RABill.project_id == Project.id).where(
            Project.company_id == company_id
        )
        paid_stmt = paid_stmt.join(Project, Transaction.project_id == Project.id).where(
            Project.company_id == company_id
        )

    rows = (await db.execute(ra_stmt)).scalars().all()
    paid_map = dict((await db.execute(paid_stmt)).all())

    total = Decimal(0)
    paid = Decimal(0)
    pending = Decimal(0)

    for ra in rows:
        total += Decimal(ra.total_amount)

        key = f"ra:{ra.id}"
        paid_amt = paid_map.get(key, 0) or Decimal(0)

        pending_amt = Decimal(ra.total_amount) - paid_amt

        paid += paid_amt
        pending += pending_amt

    return {
        "total": str(total),  # keep precision
        "paid": str(paid),
        "pending": str(pending),
    }


async def cashflow(
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    inflow = await db.scalar(
        select(func.sum(Transaction.amount)).where(Transaction.type == "receipt")
    )

    outflow = await db.scalar(
        select(func.sum(Transaction.amount)).where(Transaction.type == "payment")
    )

    return {
        "inflow": float(inflow or 0),
        "outflow": float(outflow or 0),
        "balance": float((inflow or 0) - (outflow or 0)),
    }



@router.get("/payables/date-range")
async def payables_by_date(
    start: date,
    end: date,
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    company_id = _resolve_tenant_company_id(current_user)
    stmt = select(RABill).where(RABill.bill_date.between(start, end))
    if company_id is not None:
        stmt = stmt.join(Project, RABill.project_id == Project.id).where(
            Project.company_id == company_id
        )
    rows = (await db.execute(stmt)).scalars().all()

    return rows


# NOTE: POST /accounts is already defined above (create_account).
# This duplicate was removed to avoid shadowing.

# NOTE: GET /accounts is already defined above (list_accounts).
# This duplicate was removed to avoid shadowing.

# ============================
# BANK ACCOUNTS
# ============================
@router.post("/bank-accounts", response_model=BankAccountOut)
async def create_bank_account(
    payload: BankAccountCreate,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_WRITE_ROLES)),
):
    # Verify account_id exists and is an ASSET
    account = await db.scalar(select(Account).where(Account.id == payload.account_id, Account.company_id == current_user.company_id))
    if not account:
        raise NotFoundError("Account not found")
    if account.type != AccountType.ASSET:
        raise ValidationError("Bank account must be linked to an ASSET account")
        
    parent_name = ""
    if account.parent_id:
        parent = await db.scalar(select(Account).where(Account.id == account.parent_id, Account.company_id == current_user.company_id))
        if parent:
            parent_name = parent.name.lower()
            
    if "bank" not in account.name.lower() and "bank" not in parent_name:
        raise ValidationError("Account name or parent must contain 'Bank'")
    
    # Check if a BankAccount already exists for this account
    existing = await db.scalar(select(BankAccount).where(BankAccount.account_id == payload.account_id))
    if existing:
        raise ValidationError("This account is already linked to a bank account")
        
    # Check if account_number is unique
    existing_acc_num = await db.scalar(select(BankAccount).where(BankAccount.account_number == payload.account_number))
    if existing_acc_num:
        raise ValidationError("Account number already exists")

    obj = BankAccount(**payload.dict())
    db.add(obj)
    await db.commit()
    await db.refresh(obj)
    
    # Build out payload
    out = BankAccountOut.from_orm(obj)
    out.ledger_name = account.name
    # balance is 0 for new account
    out.balance = 0.0
    return out

async def _fetch_bank_accounts_with_balances(
    db: AsyncSession,
    company_id: Optional[int],
):
    """Fetch bank accounts scoped by company with posted-only debit/credit totals."""
    query = (
        select(
            BankAccount,
            Account.name.label("ledger_name"),
            func.sum(
                case((JournalEntry.id.isnot(None), JournalLine.debit), else_=0)
            ).label("total_debit"),
            func.sum(
                case((JournalEntry.id.isnot(None), JournalLine.credit), else_=0)
            ).label("total_credit"),
        )
        .join(Account, Account.id == BankAccount.account_id)
        .outerjoin(JournalLine, JournalLine.account_id == BankAccount.account_id)
        .outerjoin(
            JournalEntry,
            (JournalEntry.id == JournalLine.entry_id)
            & (JournalEntry.status == "Posted"),
        )
        .group_by(BankAccount.id, Account.id)
    )
    if company_id is not None:
        query = query.where(Account.company_id == company_id)
    return (await db.execute(query)).all()


@router.get("/bank-accounts", response_model=list[BankAccountOut])
async def list_bank_accounts(
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
):
    company_id = _resolve_tenant_company_id(current_user)
    results = await _fetch_bank_accounts_with_balances(db, company_id)

    out_list = []
    for bank_acc, ledger_name, debit, credit in results:
        balance = float((debit or 0) - (credit or 0))

        out = BankAccountOut.from_orm(bank_acc)
        out.ledger_name = ledger_name
        out.balance = balance
        out_list.append(out)

    return out_list

@router.get("/bank-accounts/export")
async def export_bank_accounts(
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(["Admin", "Accountant"])),
):
    import io, csv
    from fastapi.responses import StreamingResponse
    company_id = _resolve_tenant_company_id(current_user)
    results = await _fetch_bank_accounts_with_balances(db, company_id)

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["Account Name", "Bank Name", "Account Number", "Current Balance", "Status", "Created Date"])

    for bank_acc, ledger_name, debit, credit in results:
        balance = float((debit or 0) - (credit or 0))
        writer.writerow([
            ledger_name or "",
            bank_acc.bank_name or "",
            bank_acc.account_number or "",
            balance,
            "Active" if bank_acc.is_active else "Inactive",
            bank_acc.created_at.strftime("%Y-%m-%d %H:%M:%S") if bank_acc.created_at else ""
        ])

    buffer.seek(0)
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=bank_accounts_export.csv"},
    )

@router.post("/bank-accounts/import")
async def import_bank_accounts(
    file: UploadFile = File(...),
    current_user: User = Depends(require_roles(ACCOUNTANT_WRITE_ROLES)),
    db: AsyncSession = Depends(get_db_session)
):
    import csv
    from sqlalchemy import select
    from app.core.validators import validate_ifsc
    from app.core.enums import AccountType

    content = await file.read()
    text = content.decode('utf-8')
    lines = text.splitlines()
    
    valid = 0
    errors = []
    
    reader = csv.reader(lines)
    try:
        next(reader)
    except StopIteration:
        pass

    for i, parts in enumerate(reader, start=2):
        if not parts or not any(parts):
            continue
        if len(parts) < 3:
            errors.append(f"Line {i}: Invalid format")
            continue
            
        account_id_str = parts[0].strip()
        bank_name = parts[1].strip()
        account_number = parts[2].strip()
        ifsc_code = parts[3].strip() if len(parts) > 3 else None

        try:
            account_id = int(account_id_str)
        except ValueError:
            errors.append(f"Line {i}: Invalid account ID '{account_id_str}'")
            continue
            
        acc = await db.scalar(select(Account).where(Account.id == account_id, Account.company_id == current_user.company_id))
        if not acc or acc.type != AccountType.ASSET:
            errors.append(f"Line {i}: Account must be a valid ASSET account")
            continue

        if "bank" not in acc.name.lower() and (acc.parent and "bank" not in acc.parent.name.lower()):
            errors.append(f"Line {i}: Account name or parent must contain 'Bank'")
            continue

        if ifsc_code:
            try:
                validate_ifsc(ifsc_code)
            except ValueError as e:
                errors.append(f"Line {i}: {str(e)}")
                continue

        bank_acc = BankAccount(
            account_id=account_id,
            bank_name=bank_name,
            account_number=account_number,
            ifsc_code=ifsc_code
        )
        db.add(bank_acc)
        valid += 1
            
    if valid > 0 and len(errors) == 0:
        await db.commit()
    else:
        await db.rollback()
        
    return {
        "valid_records": valid if len(errors) == 0 else 0,
        "errors": errors,
        "message": "Import successful" if len(errors) == 0 else "Import failed due to errors"
    }

@router.get("/bank-accounts/{id}", response_model=BankAccountOut)
async def get_bank_account(
    id: int,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
):
    query = (
        select(BankAccount, Account.name.label("ledger_name"))
        .join(Account, Account.id == BankAccount.account_id)
        .where(BankAccount.id == id, Account.company_id == current_user.company_id)
    )
    result = await db.execute(query)
    row = result.first()
    if not row:
        raise NotFoundError("Bank account not found")
        
    bank_acc, ledger_name = row
    
    bal_query = select(
        func.sum(JournalLine.debit),
        func.sum(JournalLine.credit)
    ).join(JournalEntry, JournalEntry.id == JournalLine.entry_id).where(JournalLine.account_id == bank_acc.account_id).where(JournalEntry.status == "Posted")
    
    bal_result = await db.execute(bal_query)
    debit, credit = bal_result.first()
    
    out = BankAccountOut.from_orm(bank_acc)
    out.ledger_name = ledger_name
    out.balance = float((debit or 0) - (credit or 0))
    return out

@router.patch("/bank-accounts/{id}", response_model=BankAccountOut)
async def update_bank_account(
    id: int,
    payload: BankAccountUpdate,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_WRITE_ROLES)),
):
    query = select(BankAccount).join(Account).where(BankAccount.id == id, Account.company_id == current_user.company_id)
    bank_acc = await db.scalar(query)
    if not bank_acc:
        raise NotFoundError("Bank account not found")
        
    if payload.account_number and payload.account_number != bank_acc.account_number:
        existing = await db.scalar(select(BankAccount).where(BankAccount.account_number == payload.account_number))
        if existing:
            raise ValidationError("Account number already exists")
            
    for k, v in payload.dict(exclude_unset=True).items():
        setattr(bank_acc, k, v)
        
    await db.commit()
    await db.refresh(bank_acc)
    
    return await get_bank_account(id, db, current_user)

async def _build_ledger(db: AsyncSession, account_id: int) -> list[BankLedgerLine]:
    query = (
        select(JournalLine, JournalEntry)
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .where(JournalLine.account_id == account_id)
        .where(JournalEntry.status == "Posted")
        .order_by(JournalEntry.created_at.asc())
    )
    
    results = await db.execute(query)
    
    ledger = []
    running_balance = 0.0
    
    for line, entry in results:
        running_balance += float(line.debit - line.credit)
        ledger.append(BankLedgerLine(
            date=entry.created_at.date(),
            voucher_no=f"JV-{entry.id}",
            description=entry.description,
            debit=float(line.debit),
            credit=float(line.credit),
            balance=running_balance
        ))
        
    return ledger

@router.get("/bank-accounts/{id}/ledger", response_model=list[BankLedgerLine])
async def get_bank_account_ledger(
    id: int,
    skip: int = 0,
    limit: int = 1000,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
):
    query = select(BankAccount).join(Account).where(BankAccount.id == id, Account.company_id == current_user.company_id)
    bank_acc = await db.scalar(query)
    if not bank_acc:
        raise NotFoundError("Bank account not found")
        
    return await _build_ledger(db, bank_acc.account_id)

@router.get("/cash-book/ledger", response_model=list[BankLedgerLine])
async def get_cash_book_ledger(
    skip: int = 0,
    limit: int = 1000,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
):
    from app.utils.accounting import get_primary_cash_account
    from fastapi import HTTPException
    try:
        cash_acc = await get_primary_cash_account(db, company_id=current_user.company_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Primary cash account not configured")
        
    return await _build_ledger(db, cash_acc.id)

@router.get("/cash-book/export")
async def export_cash_book(
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
):
    import io, csv
    from fastapi.responses import StreamingResponse
    from app.utils.accounting import get_primary_cash_account
    from fastapi import HTTPException
    try:
        cash_acc = await get_primary_cash_account(db, company_id=current_user.company_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Primary cash account not configured")
        
    ledger = await _build_ledger(db, cash_acc.id)
    
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["Date", "Voucher No", "Type", "Debit", "Credit", "Balance"])
    
    for line in ledger:
        # Determine type based on debit/credit
        tx_type = "Deposit" if line.debit > 0 else "Payment" if line.credit > 0 else "Journal"
        writer.writerow([
            line.date.isoformat() if line.date else "",
            line.voucher_no,
            tx_type,
            line.debit,
            line.credit,
            line.balance
        ])
        
    buffer.seek(0)
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=cash_book_export.csv"},
    )

@router.post("/cash-book/import")
async def import_cash_book(
    file: UploadFile = File(...),
    current_user: User = Depends(require_roles(ACCOUNTANT_WRITE_ROLES)),
):
    _resolve_tenant_company_id(current_user)
    if not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Only CSV files allowed")
    
    content = await file.read()
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="CSV file too large (max 5MB)")
    text = content.decode('utf-8')
    lines = text.splitlines()
    
    valid = 0
    errors = []
    for i, line in enumerate(lines[1:], start=2):
        if not line.strip(): continue
        parts = line.split(',')
        if len(parts) < 4:
            errors.append(f"Line {i}: Invalid format")
        else:
            valid += 1
            
    return {
        "valid_records": valid,
        "errors": errors
    }


@router.post("/petty-cash/transactions", response_model=PettyCashTransactionOut)
async def create_petty_cash_transaction(
    payload: PettyCashTransactionCreate,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_WRITE_ROLES)),
):
    from app.utils.accounting import get_petty_cash_account
    from app.utils.common import generate_business_id

    if payload.amount <= Decimal('0'):
        raise ValidationError("Amount must be greater than 0")

    try:
        cash_acc = await get_petty_cash_account(db, company_id=current_user.company_id)
    except ValueError:
        raise ValidationError("Petty cash account not configured")

    # Validate based on type
    if payload.type == PettyCashTransactionType.CASH_OUT:
        if not payload.category_id:
            raise ValidationError("Category ID is required for CASH_OUT")
        if payload.category_id == cash_acc.id:
            raise ValidationError("Category cannot be the Petty Cash account")
        category_acc = await db.scalar(select(Account).where(Account.id == payload.category_id, Account.company_id == current_user.company_id))
        if not category_acc or category_acc.type != AccountType.EXPENSE:
            raise ValidationError("Category must be a valid Expense account")

    elif payload.type == PettyCashTransactionType.CASH_IN:
        if not payload.source_account_id:
            raise ValidationError("Source Account ID is required for CASH_IN")
        if payload.source_account_id == cash_acc.id:
            raise ValidationError("Source account cannot be the Petty Cash account")
        source_acc = await db.scalar(select(Account).where(Account.id == payload.source_account_id, Account.company_id == current_user.company_id))
        # Assuming source should be Asset (Bank) or Liability based on existing system. 
        # But wait, BankAccount might enforce ASSET. We will allow ASSET.
        if not source_acc or source_acc.type != AccountType.ASSET:
            raise ValidationError("Source account must be a valid Asset/Bank account")

    # Validate approved_by user if provided
    if payload.approved_by:
        approver = await db.get(User, payload.approved_by)
        if not approver:
            raise ValidationError("Approved by user does not exist")

    voucher_no = await generate_business_id(db, PettyCashTransaction, "voucher_no", "PC")

    try:
        # Accounting logic
        je = JournalEntry(
            description=payload.remarks or f"Petty Cash {payload.type.value}",
            status="Posted",
            entry_type="PettyCash",
            entry_date=payload.transaction_date,
            created_by=current_user.id
        )
        db.add(je)
        await db.flush()

        lines = []
        if payload.type == PettyCashTransactionType.CASH_OUT:
            # Dr Expense, Cr Petty Cash
            lines.append(JournalLine(entry_id=je.id, account_id=payload.category_id, debit=payload.amount, credit=Decimal('0.0')))
            lines.append(JournalLine(entry_id=je.id, account_id=cash_acc.id, debit=Decimal('0.0'), credit=payload.amount))
        else:
            # Dr Petty Cash, Cr Source
            lines.append(JournalLine(entry_id=je.id, account_id=cash_acc.id, debit=payload.amount, credit=Decimal('0.0')))
            lines.append(JournalLine(entry_id=je.id, account_id=payload.source_account_id, debit=Decimal('0.0'), credit=payload.amount))

        db.add_all(lines)
        await db.flush()

        # Business record
        obj = PettyCashTransaction(
            voucher_no=voucher_no,
            type=payload.type.value,
            transaction_date=payload.transaction_date,
            category_id=payload.category_id if payload.type == PettyCashTransactionType.CASH_OUT else None,
            source_account_id=payload.source_account_id if payload.type == PettyCashTransactionType.CASH_IN else None,
            amount=payload.amount,
            paid_to_received_from=payload.paid_to_received_from,
            approved_by=payload.approved_by,
            remarks=payload.remarks,
            journal_entry_id=je.id,
            created_by=current_user.id
        )
        db.add(obj)
        await db.commit()
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=500, detail=f"Transaction failed: {str(e)}")

    await db.refresh(obj)
    
    return PettyCashTransactionOut.from_orm(obj)


@router.get("/petty-cash/ledger", response_model=list[PettyCashLedgerLine])
async def get_petty_cash_ledger(
    skip: int = 0,
    limit: int = 1000,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
):
    from app.utils.accounting import get_petty_cash_account
    from fastapi import HTTPException
    from app.models.accountant import JournalLine, JournalEntry, PettyCashTransaction
    try:
        cash_acc = await get_petty_cash_account(db, company_id=current_user.company_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Petty cash account not configured")
        
    query = (
        select(JournalLine, JournalEntry, PettyCashTransaction, Account)
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .outerjoin(PettyCashTransaction, PettyCashTransaction.journal_entry_id == JournalEntry.id)
        .outerjoin(Account, PettyCashTransaction.category_id == Account.id)
        .where(JournalLine.account_id == cash_acc.id)
        .where(JournalEntry.status == "Posted")
        .order_by(JournalEntry.entry_date.asc(), JournalEntry.created_at.asc())
    )
    
    results = await db.execute(query)
    
    ledger = []
    running_balance = Decimal('0.0')
    
    for line, entry, pc_txn, category_acc in results:
        running_balance += (line.debit - line.credit)
        
        voucher = pc_txn.voucher_no if pc_txn else f"JV-{entry.id}"
        remarks = pc_txn.remarks if pc_txn else entry.description
        category = category_acc.name if category_acc else None
        paid_to = pc_txn.paid_to_received_from if pc_txn else None
        
        ledger.append(PettyCashLedgerLine(
            date=entry.entry_date or entry.created_at.date(),
            voucher_no=voucher,
            description=remarks,
            debit=float(line.debit),
            credit=float(line.credit),
            category=category,
            remarks=remarks,
            paid_to=paid_to,
            cash_in=line.debit,
            cash_out=line.credit,
            balance=float(running_balance)
        ))
        
    return ledger

async def _build_consolidated_bank_ledger(
    db: AsyncSession,
    company_id: Optional[int] = None,
) -> list[dict]:
    # Gets consolidated ledger across company's bank accounts
    query = (
        select(JournalLine, JournalEntry)
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .join(Account, JournalLine.account_id == Account.id)
        .where(Account.name.ilike("%bank%"))
        .where(JournalEntry.status == "Posted")
        .order_by(JournalEntry.created_at.asc())
    )
    if company_id is not None:
        query = query.where(Account.company_id == company_id)

    results = await db.execute(query)

    ledger = []
    running_balance = 0.0

    for line, entry in results:
        running_balance += float(line.debit - line.credit)
        ledger.append({
            "date": entry.created_at.date().isoformat() if entry.created_at else None,
            "reference": f"JV-{entry.id}",
            "details": entry.description,
            "withdrawal": float(line.credit),
            "deposit": float(line.debit),
            "balance": running_balance
        })

    return ledger

@router.get("/bank-book/ledger")
async def get_bank_book_ledger(
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
):
    company_id = _resolve_tenant_company_id(current_user)
    return await _build_consolidated_bank_ledger(db, company_id=company_id)

@router.get("/bank-book/export")
async def export_bank_book(
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
):
    import io, csv
    from fastapi.responses import StreamingResponse
    company_id = _resolve_tenant_company_id(current_user)
    ledger = await _build_consolidated_bank_ledger(db, company_id=company_id)
    
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["Date", "Reference", "Details", "Withdrawal", "Deposit", "Balance"])
    
    for line in ledger:
        writer.writerow([
            line.get("date", ""),
            line.get("reference", ""),
            line.get("details", ""),
            line.get("withdrawal", 0),
            line.get("deposit", 0),
            line.get("balance", 0)
        ])
        
    buffer.seek(0)
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=bank_book_export.csv"},
    )

@router.post("/bank-book/import")
async def import_bank_book(
    file: UploadFile = File(...),
    current_user: User = Depends(require_roles(ACCOUNTANT_WRITE_ROLES)),
):
    _resolve_tenant_company_id(current_user)
    if not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Only CSV files allowed")
    
    content = await file.read()
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="CSV file too large (max 5MB)")
    text = content.decode('utf-8')
    lines = text.splitlines()
    
    valid = 0
    errors = []
    for i, line in enumerate(lines[1:], start=2):
        if not line.strip(): continue
        parts = line.split(',')
        if len(parts) < 4:
            errors.append(f"Line {i}: Invalid format")
        else:
            valid += 1
            
    return {
        "valid_records": valid,
        "errors": errors
    }


@router.post("/journal")
async def create_journal_entry(
    payload: JournalEntryCreate,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_WRITE_ROLES)),
):
    company_id = _resolve_tenant_company_id(current_user)
    if not payload.lines:
        raise ValidationError("At least one journal line is required")

    for line in payload.lines:
        if line.debit < 0 or line.credit < 0:
            raise ValidationError("Debit and credit amounts cannot be negative")
        if line.debit == 0 and line.credit == 0:
            raise ValidationError("Line cannot have both debit and credit = 0")

    total_debit = sum(line.debit for line in payload.lines)
    total_credit = sum(line.credit for line in payload.lines)

    if total_debit != total_credit:
        raise ValidationError("Debit and Credit must be equal")

    account_ids = {line.account_id for line in payload.lines}
    acc_stmt = select(Account.id).where(Account.id.in_(account_ids))
    if company_id is not None:
        acc_stmt = acc_stmt.where(Account.company_id == company_id)
    valid_acc_ids = set((await db.scalars(acc_stmt)).all())
    missing_ids = sorted(account_ids - valid_acc_ids)
    if missing_ids:
        raise NotFoundError(f"Account(s) not found: {', '.join(map(str, missing_ids))}")

    entry = JournalEntry(description=payload.description, created_by=current_user.id)
    db.add(entry)
    await db.flush()

    for line in payload.lines:
        db.add(
            JournalLine(
                entry_id=entry.id,
                account_id=line.account_id,
                debit=line.debit,
                credit=line.credit,
            )
        )

    await db.commit()

    return {"message": "Journal entry created"}


from typing import List, Optional
from sqlalchemy import func
from app.schemas.journal import JournalEntryExtendedOut

@router.get("/journal", response_model=list[JournalEntryExtendedOut])
async def list_journal(
    status: Optional[str] = None,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
):
    from app.models.approval import Approval

    company_id = _resolve_tenant_company_id(current_user)

    query = (
        select(
            JournalEntry,
            func.sum(JournalLine.debit).label("amount"),
            Approval.id.label("approval_id")
        )
        .outerjoin(JournalLine, JournalEntry.id == JournalLine.entry_id)
        .outerjoin(Approval, (Approval.entity_type == "journal_entry") & (Approval.entity_id == JournalEntry.id) & (Approval.status == "Pending"))
        .group_by(JournalEntry.id, Approval.id)
        .order_by(JournalEntry.created_at.desc())
    )

    if company_id is not None:
        company_je_ids = (
            select(JournalLine.entry_id)
            .join(Account, Account.id == JournalLine.account_id)
            .where(Account.company_id == company_id)
        )
        query = query.where(JournalEntry.id.in_(company_je_ids))

    if status:
        query = query.where(JournalEntry.status == status)
        
    rows = (await db.execute(query)).all()
    
    items = []
    for row in rows:
        je = row.JournalEntry
        je_dict = je.__dict__.copy()
        je_dict["amount"] = row.amount
        je_dict["approval_id"] = row.approval_id
        items.append(JournalEntryExtendedOut.model_validate(je_dict))
        
    return items


@router.get("/gst/summary", response_model=GSTDashboardOut)
async def gst_summary(
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
):
    company_id = _require_company_id(current_user)

    input_gst_acc = await db.scalar(
        select(Account).where(
            Account.code == "INPUT_GST",
            Account.company_id == company_id,
        )
    )
    output_gst_acc = await db.scalar(
        select(Account).where(
            Account.code == "OUTPUT_GST",
            Account.company_id == company_id,
        )
    )

    # Calculate Input GST strictly within caller's company accounts (never fallback globally)
    if input_gst_acc:
        input_gst = await db.scalar(
            select(func.sum(JournalLine.debit - JournalLine.credit))
            .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
            .where(JournalLine.account_id == input_gst_acc.id)
            .where(JournalEntry.status == "Posted")
        )
        input_gst = float(input_gst or 0.0)
    else:
        input_gst = 0.0

    # Calculate Output GST strictly within caller's company accounts
    if output_gst_acc:
        output_gst = await db.scalar(
            select(func.sum(JournalLine.credit - JournalLine.debit))
            .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
            .where(JournalLine.account_id == output_gst_acc.id)
            .where(JournalEntry.status == "Posted")
        )
        output_gst = float(output_gst or 0.0)
    else:
        output_gst = 0.0

    tds_collected = await db.scalar(
        _tds_company_joins(select(func.sum(TDSDeduction.tds_amount))).where(
            TDSDeduction.status == "Posted",
            _tds_strict_company_filter(company_id),
        )
    )
    tds_collected = float(tds_collected or 0.0)

    upcoming_return = "GSTR-3B due 20th"

    # Monthly Trend (Mocking 6 months for example, could be done via group by)
    monthly_trend = []
    
    # Return Status (strictly company-owned; legacy NULL rows excluded)
    returns = await db.scalars(
        select(GSTReturn)
        .where(GSTReturn.company_id == company_id)
        .order_by(GSTReturn.created_at.desc())
    )
    returns = returns.all()
    
    return_status = []
    recent_filings = []
    
    # Create some defaults based on returns
    for r in returns:
        return_status.append(GSTReturnStatus(
            return_type=r.return_type,
            filing_period=r.filing_period,
            status=r.status,
            due_date=date.today(), # Normally calculated based on rules
            filing_date=r.filing_date
        ))
        recent_filings.append(GSTRecentFiling(
            return_type=r.return_type,
            filing_period=r.filing_period,
            filing_date=r.filing_date,
            status=r.status
        ))
    
    return GSTDashboardOut(
        input_gst=input_gst,
        output_gst=output_gst,
        net_gst=output_gst - input_gst,
        tds_collected=tds_collected,
        upcoming_return=upcoming_return,
        monthly_trend=monthly_trend,
        return_status=return_status,
        recent_filings=recent_filings
    )


@router.get("/bank/summary")
async def bank_summary(
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
):
    from app.utils.accounting import get_primary_cash_account

    company_id = _resolve_tenant_company_id(current_user)
    cash_acc = None
    try:
        cash_acc = await get_primary_cash_account(db, company_id=company_id)
        cash_balance_query = await db.scalar(
            select(func.sum(JournalLine.debit - JournalLine.credit))
            .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
            .where(JournalLine.account_id == cash_acc.id)
            .where(JournalEntry.status == "Posted")
        )
        cash_balance = float(cash_balance_query or 0.0)
    except ValueError:
        cash_acc = None
        cash_balance = 0.0

    bank_balance_stmt = (
        select(func.sum(JournalLine.debit - JournalLine.credit))
        .join(Account, JournalLine.account_id == Account.id)
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .where(Account.name.ilike("%bank%"))
        .where(JournalEntry.status == "Posted")
    )
    if company_id is not None:
        bank_balance_stmt = bank_balance_stmt.where(Account.company_id == company_id)
    bank_balance = float((await db.scalar(bank_balance_stmt)) or 0.0)

    cash_or_bank_cond = Account.name.ilike("%bank%")
    if cash_acc is not None:
        cash_or_bank_cond = cash_or_bank_cond | (Account.id == cash_acc.id)

    # For Asset (Cash/Bank) accounts: Debit increases balance (Deposit), Credit decreases balance (Withdrawal)
    today_deposit_stmt = (
        select(func.sum(JournalLine.debit))
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .join(Account, JournalLine.account_id == Account.id)
        .where(JournalEntry.status == "Posted")
        .where(JournalEntry.entry_date == date.today())
        .where(cash_or_bank_cond)
    )
    today_withdrawal_stmt = (
        select(func.sum(JournalLine.credit))
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .join(Account, JournalLine.account_id == Account.id)
        .where(JournalEntry.status == "Posted")
        .where(JournalEntry.entry_date == date.today())
        .where(cash_or_bank_cond)
    )
    if company_id is not None:
        today_deposit_stmt = today_deposit_stmt.where(Account.company_id == company_id)
        today_withdrawal_stmt = today_withdrawal_stmt.where(Account.company_id == company_id)

    today_deposit = float((await db.scalar(today_deposit_stmt)) or 0.0)
    today_withdrawal = float((await db.scalar(today_withdrawal_stmt)) or 0.0)

    return {
        "total_bank_balance": bank_balance,
        "available_cash": cash_balance,
        "today_deposit": today_deposit,
        "today_withdrawal": today_withdrawal,
    }



@router.get("/assets", response_model=PaginatedResponse[FixedAssetOut])
async def list_assets(
    project_id: Optional[int] = None,
    purchase_date: Optional[date] = None,
    pagination: PaginationParams = Depends(),
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
):
    from app.models.project import Project
    
    pagination = pagination.normalized()
    
    query = (
        select(FixedAsset, Project.project_name)
        .outerjoin(Project, FixedAsset.project_id == Project.id)
        .order_by(FixedAsset.id.desc())
    )
    
    if project_id:
        query = query.where(FixedAsset.project_id == project_id)
    if purchase_date:
        query = query.where(FixedAsset.purchase_date == purchase_date)
        
    query = query.offset(pagination.offset).limit(pagination.limit)
    rows = (await db.execute(query)).all()
    
    count_query = select(func.count()).select_from(FixedAsset)
    if project_id:
        count_query = count_query.where(FixedAsset.project_id == project_id)
    if purchase_date:
        count_query = count_query.where(FixedAsset.purchase_date == purchase_date)
    total = await db.scalar(count_query)
    
    items = []
    for row in rows:
        fa = row.FixedAsset
        fa_dict = fa.__dict__.copy()
        fa_dict["project_name"] = row.project_name
        items.append(FixedAssetOut.model_validate(fa_dict))
        
    return PaginatedResponse(items=items, meta=PaginationMeta(total=int(total or 0), limit=pagination.limit, offset=pagination.offset))

@router.get("/assets/{id}", response_model=FixedAssetOut)
async def get_asset(
    id: int,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
):
    from app.models.project import Project
    
    query = (
        select(FixedAsset, Project.project_name)
        .outerjoin(Project, FixedAsset.project_id == Project.id)
        .where(FixedAsset.id == id)
    )
    row = (await db.execute(query)).first()
    
    if not row:
        raise HTTPException(status_code=404, detail="Asset not found")
        
    fa = row.FixedAsset
    fa_dict = fa.__dict__.copy()
    fa_dict["project_name"] = row.project_name
    return FixedAssetOut.model_validate(fa_dict)

@router.post("/assets")
async def create_asset(
    payload: AssetCreate,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_WRITE_ROLES)),
):

    if payload.purchase_value <= 0:
        raise ValidationError("Invalid purchase value")

    obj = FixedAsset(
        name=payload.name,
        purchase_value=payload.purchase_value,
        purchase_date=payload.purchase_date,
        depreciation_rate=payload.depreciation_rate,
        project_id=payload.project_id,
        current_value=payload.purchase_value,  # auto set
    )

    db.add(obj)
    await db.commit()
    await db.refresh(obj)

    return obj


@router.get("/assets/{id}/qr", response_class=StreamingResponse)
async def generate_asset_qr(
    id: int,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
):
    asset = await db.get(FixedAsset, id)

    if not asset:
        raise NotFoundError("Asset not found")

    qr_buf = generate_qr(entity_type="AST", entity_id=asset.id)

    headers = {
        "Cache-Control": "no-store",
        "Content-Disposition": f'inline; filename="asset_{asset.id}.png"'
    }

    return StreamingResponse(
        qr_buf,
        media_type="image/png",
        headers=headers,
    )

@router.post("/assets/{id}/depreciate")
async def depreciate_asset(
    id: int,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_WRITE_ROLES)),
):
    company_id = _resolve_tenant_company_id(current_user)
    asset = await db.get(FixedAsset, id)

    if not asset:
        raise NotFoundError("Asset not found")

    if asset.project_id is not None and company_id is not None:
        proj = await db.get(Project, asset.project_id)
        if not proj or proj.company_id != company_id:
            raise NotFoundError("Asset not found")

    current_val = Decimal(str(asset.current_value or 0))
    if current_val <= Decimal("0"):
        raise ValidationError("Asset is already fully depreciated.")

    rate = Decimal(str(asset.depreciation_rate or 0))
    if rate < Decimal("0"):
        raise ValidationError("Depreciation rate cannot be negative.")

    raw_depreciation = current_val * (rate / Decimal("100"))
    depreciation = min(current_val, raw_depreciation).quantize(Decimal("0.01"))
    asset.current_value = max(Decimal("0.00"), current_val - depreciation)

    await db.commit()

    return {
        "asset_id": asset.id,
        "depreciation": float(depreciation),
        "new_value": float(asset.current_value),
    }


@router.get("/reports/trial-balance")
async def trial_balance(
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
):
    company_id = _resolve_tenant_company_id(current_user)
    stmt = (
        select(
            Account.id,
            Account.name,
            Account.type,
            func.sum(JournalLine.debit).label("debit"),
            func.sum(JournalLine.credit).label("credit"),
        )
        .join(JournalLine, JournalLine.account_id == Account.id)
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .where(JournalEntry.status == "Posted")
        .group_by(Account.id)
    )
    if company_id is not None:
        stmt = stmt.where(Account.company_id == company_id)
    result = await db.execute(stmt)

    rows = result.all()

    output = []
    total_debit = 0
    total_credit = 0

    for r in rows:
        debit = float(r.debit or 0)
        credit = float(r.credit or 0)

        total_debit += debit
        total_credit += credit

        output.append(
            {
                "account_id": r.id,
                "account_name": r.name,
                "type": r.type,
                "debit": debit,
                "credit": credit,
            }
        )

    return {
        "accounts": output,
        "total_debit": total_debit,
        "total_credit": total_credit,
    }


@router.get("/reports/balance-sheet")
async def balance_sheet(
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
    as_of: date | None = None,
):
    company_id = _resolve_tenant_company_id(current_user)

    query = (
        select(
            Account.id,
            Account.name,
            Account.type,
            func.sum(JournalLine.debit - JournalLine.credit).label("balance"),
        )
        .join(JournalLine, JournalLine.account_id == Account.id)
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .where(JournalEntry.status == "Posted")
    )
    if company_id is not None:
        query = query.where(Account.company_id == company_id)
    if as_of:
        query = query.where(func.date(JournalEntry.entry_date) <= as_of)
    query = query.group_by(Account.id)

    result = await db.execute(query)

    rows = result.all()

    assets = []
    liabilities = []
    equity = []

    total_assets = 0
    total_liabilities = 0
    total_equity = 0

    for r in rows:
        balance = float(r.balance or 0)

        item = {"account_id": r.id, "account_name": r.name, "balance": balance}

        if r.type == AccountType.ASSET.value:
            assets.append(item)
            total_assets += balance

        elif r.type == AccountType.LIABILITY.value:
            liabilities.append(item)
            total_liabilities += balance

        elif r.type == AccountType.EQUITY.value:
            equity.append(item)
            total_equity += balance

    income_q = (
        select(func.sum(JournalLine.credit - JournalLine.debit))
        .join(Account, Account.id == JournalLine.account_id)
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .where(Account.type == AccountType.INCOME.value)
        .where(JournalEntry.status == "Posted")
    )
    expense_q = (
        select(func.sum(JournalLine.debit - JournalLine.credit))
        .join(Account, Account.id == JournalLine.account_id)
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .where(Account.type == AccountType.EXPENSE.value)
        .where(JournalEntry.status == "Posted")
    )
    if company_id is not None:
        income_q = income_q.where(Account.company_id == company_id)
        expense_q = expense_q.where(Account.company_id == company_id)
    if as_of:
        income_q = income_q.where(func.date(JournalEntry.entry_date) <= as_of)
        expense_q = expense_q.where(func.date(JournalEntry.entry_date) <= as_of)

    income = await db.scalar(income_q)
    expense = await db.scalar(expense_q)

    income = float(income or 0)
    expense = float(expense or 0)

    profit = income - expense

    total_equity += profit

    equity.append({"account_name": "Retained Earnings", "balance": profit})

    return {
        "assets": {"items": assets, "total": total_assets},
        "liabilities": {"items": liabilities, "total": total_liabilities},
        "equity": {"items": equity, "total": total_equity},
        "profit": profit,
        "is_balanced": round(total_assets, 2)
        == round(total_liabilities + total_equity, 2),
    }


@router.post("/offers", response_model=OfferOut)
async def create_offer(
    payload: OfferCreate,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_WRITE_ROLES)),
):
    obj = RedevelopmentOffer(**payload.dict())

    db.add(obj)
    await db.commit()
    await db.refresh(obj)

    return obj

@router.get("/offers/{offer_id}/generate")
async def generate_offer_letter(
    offer_id: int,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
):
    offer = await db.get(RedevelopmentOffer, offer_id)

    if not offer:
        raise NotFoundError("Offer not found")

    date_val = offer.created_at.date() if offer.created_at else "-"

    letter = f"""
RAJVEER CONSTRUCTION

Date: {date_val}

To,
{offer.society_name}
{offer.address}

Subject: Redevelopment Offer Letter

Dear Sir/Madam,

We are pleased to express our intent to redevelop your property.

{offer.developer_name} is a well-established name in real estate development.

We have successfully delivered multiple residential and commercial projects.

Our Offer Includes:
- Existing flat owners will get {offer.extra_carpet_percent}% extra carpet area

Note:
{offer.note or "Details will be finalized mutually."}

Contact:
{offer.contact_phone or '-'}
{offer.contact_email or '-'}
"""

    return {
        "offer_id": offer.id,
        "letter": letter
    }


@router.get("/offers/{offer_id}/pdf")
async def download_offer_pdf(
    offer_id: int,
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
):
    offer = await db.get(RedevelopmentOffer, offer_id)

    if not offer:
        raise NotFoundError("Offer not found")

    #  Generate only once (but still works locally)
    if not getattr(offer, "pdf_path", None):
        file_path = generate_offer_pdf(offer)
        offer.pdf_path = file_path
        await db.commit()
        await db.refresh(offer)
    else:
        file_path = offer.pdf_path

    return FileResponse(
        path=file_path,
        filename=os.path.basename(file_path),
        media_type="application/pdf"
    )


# ===================== BANK RECONCILIATION =====================

async def _get_scoped_bank_account_or_404(
    db: AsyncSession,
    bank_account_id: int,
    company_id: Optional[int],
) -> BankAccount:
    """Fetch a BankAccount scoped to company_id via its linked ledger Account."""
    stmt = (
        select(BankAccount)
        .join(Account, Account.id == BankAccount.account_id)
        .where(BankAccount.id == bank_account_id)
    )
    if company_id is not None:
        stmt = stmt.where(Account.company_id == company_id)
    bank_acc = await db.scalar(stmt)
    if not bank_acc:
        raise HTTPException(status_code=404, detail="Bank account not found")
    return bank_acc


@router.post("/bank/reconciliation/import")
async def import_bank_transactions(
    bank_account_id: int,
    file: UploadFile = File(...),
    current_user: User = Depends(require_roles(ACCOUNTANT_WRITE_ROLES)),
    db: AsyncSession = Depends(get_db_session)
):
    import csv
    import codecs
    from fastapi import HTTPException

    company_id = _resolve_tenant_company_id(current_user)
    bank_acc = await _get_scoped_bank_account_or_404(db, bank_account_id, company_id)

    ledger_account_id = bank_acc.account_id

    try:
        csvReader = csv.DictReader(codecs.iterdecode(file.file, 'utf-8'))
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid CSV format")
    
    added = 0
    skipped = 0

    rows_data = list(csvReader)
    parsed_rows = []
    
    for row in rows_data:
        try:
            txn_date_str = row.get("date", "").strip()
            amount_str = row.get("amount", "0").strip()
            txn_type = row.get("type", "").strip()
            desc = row.get("description", "").strip()
            ref = row.get("reference_number", "").strip()
            
            if not txn_date_str or not amount_str or not txn_type:
                continue
                
            txn_date = datetime.strptime(txn_date_str, "%Y-%m-%d").date()
            amount = Decimal(amount_str)
            parsed_rows.append((txn_date, amount, txn_type, desc, ref))
        except Exception:
            continue

    existing_keys = set()
    if parsed_rows:
        dates = {r[0] for r in parsed_rows}
        stmt = select(
            BankTransaction.transaction_date, 
            BankTransaction.amount, 
            BankTransaction.reference_number
        ).where(
            BankTransaction.bank_account_id == ledger_account_id,
            BankTransaction.transaction_date.in_(dates)
        )
        existing_txns = await db.execute(stmt)
        for t_date, t_amount, t_ref in existing_txns:
            existing_keys.add((t_date, t_amount, t_ref))

    for txn_date, amount, txn_type, desc, ref in parsed_rows:
        key = (txn_date, amount, ref)
        if key in existing_keys:
            skipped += 1
            continue
            
        existing_keys.add(key)
        
        bt = BankTransaction(
            bank_account_id=ledger_account_id,
            transaction_date=txn_date,
            amount=amount,
            type=txn_type,
            description=desc,
            reference_number=ref,
            is_reconciled=0
        )
        db.add(bt)
        added += 1
            
    await db.commit()
    
    return {"added": added, "skipped": skipped}


@router.post("/bank/reconciliation/run")
async def auto_run_bank_reconciliation(
    bank_account_id: int,
    current_user: User = Depends(require_roles(ACCOUNTANT_WRITE_ROLES)),
    db: AsyncSession = Depends(get_db_session)
):
    from fastapi import HTTPException
    from sqlalchemy.orm import aliased, selectinload

    company_id = _resolve_tenant_company_id(current_user)
    bank_acc = await _get_scoped_bank_account_or_404(db, bank_account_id, company_id)

    ledger_account_id = bank_acc.account_id

    # Get all pending bank transactions
    pending_bt_result = await db.scalars(
        select(BankTransaction)
        .where(BankTransaction.bank_account_id == ledger_account_id, BankTransaction.is_reconciled == 0)
    )
    pending_bts = pending_bt_result.all()

    # Get all potential journal lines (unreconciled loosely by checking if any bank transaction matched it)
    # Actually, JournalLine doesn't have an is_reconciled flag, so we look for lines that are not matched.
    matched_je_ids_result = await db.scalars(
        select(BankTransaction.matched_journal_id)
        .where(BankTransaction.matched_journal_id.isnot(None))
    )
    matched_je_ids = set(matched_je_ids_result.all())

    # Get journal entries that contain a line for this bank account and aren't fully matched
    jl = aliased(JournalLine)
    je = aliased(JournalEntry)
    
    unmatched_jes_result = await db.scalars(
        select(je)
        .join(jl, jl.entry_id == je.id)
        .where(jl.account_id == ledger_account_id)
        .options(selectinload(je.lines))
    )
    
    # Simple algorithm: index JEs by amount (and optionally date/reference)
    potential_matches = {}
    for entry in unmatched_jes_result.all():
        if entry.id in matched_je_ids:
            continue
            
        # Find the line that hits this bank account
        for line in entry.lines:
            if line.account_id == ledger_account_id:
                amount = line.debit if line.debit > 0 else line.credit
                potential_matches.setdefault(amount, []).append(entry)
                break
                
    matched_count = 0
    
    for bt in pending_bts:
        candidates = potential_matches.get(bt.amount, [])
        if not candidates:
            continue
            
        best_match = None
        for cand in candidates:
            # check date proximity
            if getattr(cand, "entry_date", None):
                date_diff = abs((bt.transaction_date - cand.entry_date).days)
                if date_diff <= 3:
                    best_match = cand
                    break
            else:
                best_match = cand
                break
                
        if best_match:
            bt.is_reconciled = 1
            bt.matched_journal_id = best_match.id
            matched_count += 1
            # Remove from candidates so it isn't matched twice
            candidates.remove(best_match)
            matched_je_ids.add(best_match.id)
            
    await db.commit()
    return {"reconciled_count": matched_count}

@router.post("/bank/transactions", response_model=BankTransactionOut)
async def create_bank_transaction(
    payload: BankTransactionCreate,
    current_user: User = Depends(require_roles(ACCOUNTANT_WRITE_ROLES)),
    db: AsyncSession = Depends(get_db_session)
):
    company_id = _resolve_tenant_company_id(current_user)
    if payload.amount <= 0:
        raise ValidationError("Amount must be greater than 0")

    acc_stmt = select(Account).where(Account.id == payload.bank_account_id)
    if company_id is not None:
        acc_stmt = acc_stmt.where(Account.company_id == company_id)
    acc = await db.scalar(acc_stmt)
    if not acc:
        raise NotFoundError("Bank ledger account not found")

    bt = BankTransaction(**payload.model_dump())
    db.add(bt)
    await db.commit()
    await db.refresh(bt)
    return bt

@router.get("/bank/reconciliation/pending", response_model=list[BankTransactionOut])
async def get_pending_reconciliations(
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session)
):
    company_id = _resolve_tenant_company_id(current_user)
    stmt = select(BankTransaction).where(BankTransaction.is_reconciled == 0)
    if company_id is not None:
        stmt = stmt.join(Account, Account.id == BankTransaction.bank_account_id).where(
            Account.company_id == company_id
        )
    result = await db.scalars(stmt)
    return result.all()

@router.post("/bank/reconciliation/{transaction_id}/match/{journal_id}")
async def match_bank_transaction(
    transaction_id: int,
    journal_id: int,
    current_user: User = Depends(require_roles(ACCOUNTANT_WRITE_ROLES)),
    db: AsyncSession = Depends(get_db_session)
):
    from fastapi import HTTPException

    company_id = _resolve_tenant_company_id(current_user)
    bt_stmt = select(BankTransaction).where(BankTransaction.id == transaction_id)
    if company_id is not None:
        bt_stmt = bt_stmt.join(Account, Account.id == BankTransaction.bank_account_id).where(
            Account.company_id == company_id
        )
    bt = await db.scalar(bt_stmt)
    je = await db.get(JournalEntry, journal_id)
    if not bt or not je:
        raise HTTPException(status_code=404, detail="Transaction or Journal Entry not found")
        
    # Validate Amount
    je_line = await db.scalar(
        select(JournalLine).where(
            JournalLine.entry_id == je.id,
            JournalLine.account_id == bt.bank_account_id
        ).limit(1)
    )
    if not je_line:
        raise HTTPException(status_code=400, detail="Journal entry does not affect this bank account")
    
    je_amount = float(je_line.debit) if je_line.debit > 0 else float(je_line.credit)
    if float(bt.amount) != je_amount:
        raise HTTPException(status_code=400, detail=f"Amount mismatch: Bank {bt.amount} vs Journal {je_amount}")

    bt.is_reconciled = 1
    bt.matched_journal_id = je.id
    await db.commit()
    return {"message": "Matched successfully"}

@router.get("/bank/reconciliation/history", response_model=list[BankTransactionOut])
async def get_reconciliation_history(
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session)
):
    company_id = _resolve_tenant_company_id(current_user)
    stmt = (
        select(BankTransaction)
        .where(BankTransaction.is_reconciled == 1)
        .order_by(BankTransaction.updated_at.desc())
        .limit(1000)
    )
    if company_id is not None:
        stmt = stmt.join(Account, Account.id == BankTransaction.bank_account_id).where(
            Account.company_id == company_id
        )
    result = await db.scalars(stmt)
    return result.all()

@router.get("/bank/reconciliation/export")
async def export_reconciliation_csv(
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session)
):
    import io, csv

    company_id = _resolve_tenant_company_id(current_user)
    stmt = (
        select(BankTransaction)
        .where(BankTransaction.is_reconciled == 1)
        .order_by(BankTransaction.updated_at.desc())
    )
    if company_id is not None:
        stmt = stmt.join(Account, Account.id == BankTransaction.bank_account_id).where(
            Account.company_id == company_id
        )
    result = await db.scalars(stmt)
    transactions = result.all()

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["ID", "Date", "Amount", "Type", "Description", "Reference", "Reconciled", "Matched Journal ID"])

    for tx in transactions:
        writer.writerow([
            tx.id,
            tx.transaction_date,
            tx.amount,
            tx.type,
            tx.description or "",
            tx.reference_number or "",
            "Yes" if tx.is_reconciled else "No",
            tx.matched_journal_id or ""
        ])

    buffer.seek(0)
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=bank_reconciliation.csv"},
    )

@router.get("/bank/reconciliation/dashboard", response_model=ReconciliationDashboardOut)
async def get_reconciliation_dashboard(
    bank_account_id: Optional[int] = None,
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session)
):
    from fastapi import HTTPException

    if not bank_account_id:
        raise HTTPException(status_code=400, detail="bank_account_id is required.")

    company_id = _resolve_tenant_company_id(current_user)
    bank = await _get_scoped_bank_account_or_404(db, bank_account_id, company_id)
        
    ledger_account_id = bank.account_id

    # Calculate System Balance
    system_balance_query = await db.scalar(
        select(func.sum(JournalLine.debit - JournalLine.credit))
        .join(JournalEntry, JournalEntry.id == JournalLine.entry_id)
        .where(JournalLine.account_id == ledger_account_id)
        .where(JournalEntry.status == "Posted")
    )
    system_balance = float(system_balance_query or 0.0)

    # Calculate Bank Balance from imported statements (Sum of all BankTransactions)
    # Assuming BankTransaction.type == "Credit" increases balance and "Debit" decreases it.
    bank_credits = await db.scalar(
        select(func.sum(BankTransaction.amount)).where(BankTransaction.type == "Credit", BankTransaction.bank_account_id == ledger_account_id)
    )
    bank_debits = await db.scalar(
        select(func.sum(BankTransaction.amount)).where(BankTransaction.type == "Debit", BankTransaction.bank_account_id == ledger_account_id)
    )
    bank_balance = float(bank_credits or 0.0) - float(bank_debits or 0.0)
    
    unreconciled_amount = system_balance - bank_balance

    return ReconciliationDashboardOut(
        system_balance=system_balance,
        bank_balance=bank_balance,
        unreconciled_amount=unreconciled_amount
    )

# ===================== FUND TRANSFERS =====================

@router.post("/transfers", response_model=FundTransferOut)
async def create_fund_transfer(
    payload: FundTransferCreate,
    current_user: User = Depends(require_roles(ACCOUNTANT_WRITE_ROLES)),
    db: AsyncSession = Depends(get_db_session)
):
    from app.utils.accounting import auto_post_journal
    
    # Validation logic to ensure accounts exist
    from_acc = await db.scalar(select(Account).where(Account.id == payload.from_account_id, Account.company_id == current_user.company_id))
    to_acc = await db.scalar(select(Account).where(Account.id == payload.to_account_id, Account.company_id == current_user.company_id))
    
    if not from_acc or not to_acc:
        raise NotFoundError("Accounts not found")

    # Post auto journal
    je = await auto_post_journal(
        db,
        amount=payload.amount,
        debit_code=to_acc.code,
        credit_code=from_acc.code,
        description=f"Fund transfer: {payload.remarks}",
        company_id=current_user.company_id,
        created_by=current_user.id,
    )

    ft = FundTransfer(**payload.model_dump())
    if je:
        ft.journal_entry_id = je.id
        
    db.add(ft)
    await db.commit()
    await db.refresh(ft)
    return ft

@router.get("/transfers", response_model=list[FundTransferOut])
async def list_fund_transfers(
    transfer_type: Optional[str] = Query(None, pattern="^(deposit|withdrawal|transfer)$"),
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session)
):
    company_id = _resolve_tenant_company_id(current_user)
    stmt = select(FundTransfer)
    if company_id is not None:
        stmt = stmt.join(Account, Account.id == FundTransfer.from_account_id).where(
            Account.company_id == company_id
        )

    if transfer_type:
        from app.models.settings import CompanySettings
        settings_stmt = select(CompanySettings)
        if company_id is not None:
            settings_stmt = settings_stmt.where(CompanySettings.company_id == company_id)
        settings = await db.scalar(settings_stmt)
        cash_ids = []
        if settings:
            if settings.primary_cash_account_id:
                cash_ids.append(settings.primary_cash_account_id)
            if settings.petty_cash_account_id:
                cash_ids.append(settings.petty_cash_account_id)

        bank_stmt = select(BankAccount.account_id).join(
            Account, Account.id == BankAccount.account_id
        )
        if company_id is not None:
            bank_stmt = bank_stmt.where(Account.company_id == company_id)
        bank_ids = list(await db.scalars(bank_stmt))

        # Fallback if lists are empty (e.g., system not fully configured)
        if not cash_ids:
            cash_ids = [-1]
        if not bank_ids:
            bank_ids = [-1]

        if transfer_type == "deposit":
            stmt = stmt.where(
                FundTransfer.from_account_id.in_(cash_ids),
                FundTransfer.to_account_id.in_(bank_ids)
            )
        elif transfer_type == "withdrawal":
            stmt = stmt.where(
                FundTransfer.from_account_id.in_(bank_ids),
                FundTransfer.to_account_id.in_(cash_ids)
            )
        elif transfer_type == "transfer":
            stmt = stmt.where(
                FundTransfer.from_account_id.in_(bank_ids),
                FundTransfer.to_account_id.in_(bank_ids)
            )

    result = await db.scalars(stmt)
    return result.all()


@router.get("/transfers/{id}", response_model=FundTransferOut)
async def get_fund_transfer(
    id: int,
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session)
):
    company_id = _resolve_tenant_company_id(current_user)
    stmt = select(FundTransfer).where(FundTransfer.id == id)
    if company_id is not None:
        stmt = stmt.join(Account, Account.id == FundTransfer.from_account_id).where(
            Account.company_id == company_id
        )
    ft = await db.scalar(stmt)
    if not ft:
        raise NotFoundError("Fund transfer not found")
    return ft

# ===================== GST & TAXATION =====================

async def _invalidate_gst_dashboard_cache(redis) -> None:
    if redis is None:
        return
    try:
        from app.cache.redis import bump_cache_version

        await bump_cache_version(redis, "dashboard_version")
    except Exception:
        pass


async def _get_owned_gst_return(
    db: AsyncSession,
    gst_id: int,
    company_id: int,
) -> GSTReturn:
    gstr = await db.scalar(
        select(GSTReturn).where(
            GSTReturn.id == gst_id,
            GSTReturn.company_id == company_id,
        )
    )
    if not gstr:
        raise HTTPException(status_code=404, detail="GST Return not found")
    return gstr


@router.post("/gst/returns", response_model=GSTReturnOut)
async def create_gst_return(
    payload: GSTReturnCreate,
    current_user: User = Depends(require_roles(ACCOUNTANT_WRITE_ROLES)),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(get_request_redis),
):
    company_id = _require_company_id(current_user)
    data = payload.model_dump()
    data.pop("company_id", None)
    gstr = GSTReturn(company_id=company_id, **data)
    db.add(gstr)
    await db.commit()
    await db.refresh(gstr)
    await _invalidate_gst_dashboard_cache(redis)
    return gstr


@router.get("/gst/returns", response_model=list[GSTReturnOut])
async def list_gst_returns(
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
):
    company_id = _require_company_id(current_user)
    result = await db.scalars(
        select(GSTReturn)
        .where(GSTReturn.company_id == company_id)
        .order_by(GSTReturn.created_at.desc())
    )
    return result.all()


def _require_company_id(current_user: User) -> int:
    company_id = getattr(current_user, "company_id", None)
    if company_id is None:
        raise HTTPException(
            status_code=403,
            detail="User does not belong to any tenant company.",
        )
    return company_id


def _tds_company_joins(stmt):
    from app.models.project import Project

    return (
        stmt.outerjoin(VendorBill, TDSDeduction.vendor_bill_id == VendorBill.id)
        .outerjoin(RABill, TDSDeduction.ra_bill_id == RABill.id)
        .outerjoin(Project, RABill.project_id == Project.id)
        .outerjoin(User, TDSDeduction.created_by == User.id)
    )


def _tds_strict_company_filter(company_id: int):
    from sqlalchemy import and_, or_
    from app.models.project import Project

    # Every present source link must resolve to `company_id` (disagreement => fail closed);
    # when neither bill FK is present, `created_by` must belong to `company_id`.
    return and_(
        or_(TDSDeduction.vendor_bill_id.is_(None), VendorBill.company_id == company_id),
        or_(TDSDeduction.ra_bill_id.is_(None), Project.company_id == company_id),
        or_(
            TDSDeduction.created_by.is_(None),
            User.company_id.is_(None),
            User.company_id == company_id,
        ),
        or_(
            TDSDeduction.vendor_bill_id.isnot(None),
            TDSDeduction.ra_bill_id.isnot(None),
            User.company_id == company_id,
        ),
    )


async def _validate_tds_source_links(
    db: AsyncSession,
    company_id: int,
    vendor_bill_id: Optional[int],
    ra_bill_id: Optional[int],
) -> None:
    from app.models.project import Project

    if vendor_bill_id is not None:
        vb_owned = await db.scalar(
            select(VendorBill.id).where(
                VendorBill.id == vendor_bill_id,
                VendorBill.company_id == company_id,
            )
        )
        if not vb_owned:
            raise HTTPException(status_code=404, detail="Vendor Bill not found")

    if ra_bill_id is not None:
        rab_owned = await db.scalar(
            select(RABill.id)
            .join(Project, RABill.project_id == Project.id)
            .where(
                RABill.id == ra_bill_id,
                Project.company_id == company_id,
            )
        )
        if not rab_owned:
            raise HTTPException(status_code=404, detail="RA Bill not found")


async def _get_owned_tds_deduction(
    db: AsyncSession,
    tds_id: int,
    company_id: int,
) -> TDSDeduction:
    from app.core.logger import logger
    from app.models.project import Project

    row = (
        await db.execute(
            _tds_company_joins(
                select(
                    TDSDeduction,
                    VendorBill.company_id.label("vb_company_id"),
                    Project.company_id.label("ra_company_id"),
                    User.company_id.label("user_company_id"),
                ).where(TDSDeduction.id == tds_id)
            )
        )
    ).first()
    if not row:
        raise HTTPException(status_code=404, detail="TDS Deduction not found")

    tds, vb_cid, ra_cid, user_cid = row
    source_cids = set()
    if tds.vendor_bill_id is not None:
        if vb_cid is None:
            logger.warning("tds.ownership_incomplete tds_id=%s source=vendor_bill", tds.id)
            raise HTTPException(status_code=404, detail="TDS Deduction not found")
        source_cids.add(vb_cid)
    if tds.ra_bill_id is not None:
        if ra_cid is None:
            logger.warning("tds.ownership_incomplete tds_id=%s source=ra_bill", tds.id)
            raise HTTPException(status_code=404, detail="TDS Deduction not found")
        source_cids.add(ra_cid)
    if tds.created_by is not None and user_cid is not None:
        source_cids.add(user_cid)

    if len(source_cids) > 1:
        logger.warning("tds.ownership_conflict tds_id=%s", tds.id)
        raise HTTPException(status_code=404, detail="TDS Deduction not found")
    if source_cids != {company_id}:
        raise HTTPException(status_code=404, detail="TDS Deduction not found")
    return tds


@router.get("/tds/deductions", response_model=list[TDSDeductionOut])
async def list_tds_deductions(
    skip: int = 0,
    limit: int = 100,
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session)
):
    if current_user.company_id is None:
        return []

    stmt = _tds_company_joins(select(TDSDeduction)).where(
        _tds_strict_company_filter(current_user.company_id)
    )
    result = await db.scalars(
        stmt.order_by(TDSDeduction.created_at.desc())
        .offset(skip)
        .limit(limit)
    )
    return result.all()

@router.post("/tds/deductions", response_model=TDSDeductionOut)
async def create_tds_deduction(
    payload: TDSDeductionCreate,
    current_user: User = Depends(require_roles(ACCOUNTANT_WRITE_ROLES)),
    db: AsyncSession = Depends(get_db_session)
):
    company_id = _require_company_id(current_user)
    vendor_bill_id = getattr(payload, "vendor_bill_id", None)
    ra_bill_id = getattr(payload, "ra_bill_id", None)

    await _validate_tds_source_links(db, company_id, vendor_bill_id, ra_bill_id)

    # Duplicate checking within verified bill links
    if vendor_bill_id is not None:
        existing = await db.scalar(select(TDSDeduction).where(TDSDeduction.vendor_bill_id == vendor_bill_id))
        if existing:
            raise HTTPException(status_code=400, detail="TDS Deduction already exists for this Vendor Bill.")

    if ra_bill_id is not None:
        existing = await db.scalar(select(TDSDeduction).where(TDSDeduction.ra_bill_id == ra_bill_id))
        if existing:
            raise HTTPException(status_code=400, detail="TDS Deduction already exists for this RA Bill.")

    tds = TDSDeduction(**payload.model_dump())
    tds.created_by = current_user.id

    db.add(tds)

    # Process Auto Journal if posted directly (strictly tenant-scoped tax accounts)
    if tds.status == "Posted":
        from app.models.settings import CompanySettings
        try:
            tds_acc = None
            comp_settings = await db.scalar(
                select(CompanySettings).where(CompanySettings.company_id == company_id)
            )
            if comp_settings and getattr(comp_settings, "tds_payable_account_id", None):
                tds_acc = await db.scalar(
                    select(Account).where(
                        Account.id == comp_settings.tds_payable_account_id,
                        Account.company_id == company_id,
                    )
                )
            if not tds_acc:
                tds_acc = await db.scalar(
                    select(Account).where(
                        Account.code == "TDS_PAYABLE",
                        Account.company_id == company_id,
                    )
                )
            if not tds_acc:
                raise HTTPException(status_code=400, detail="TDS payable account is not configured.")

            vendor_acc = await db.scalar(
                select(Account).where(
                    Account.code == "VENDOR_PAYABLE",
                    Account.company_id == company_id,
                )
            )
            if not vendor_acc:
                raise HTTPException(status_code=400, detail="Vendor liability account is not configured.")

            je = JournalEntry(
                entry_date=date.today(),
                description=f"TDS Deduction for {tds.party_name}",
                entry_type="Auto",
                status="Posted",
                created_by=current_user.id
            )
            db.add(je)
            await db.flush()

            # Debit Vendor, Credit TDS
            jl_debit = JournalLine(entry_id=je.id, account_id=vendor_acc.id, debit=tds.tds_amount, credit=0.0)
            jl_credit = JournalLine(entry_id=je.id, account_id=tds_acc.id, debit=0.0, credit=tds.tds_amount)
            db.add_all([jl_debit, jl_credit])
        except HTTPException:
            await db.rollback()
            raise
        except Exception as e:
            await db.rollback()
            raise HTTPException(status_code=400, detail=str(e))

    try:
        await db.commit()
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=400, detail=f"Database commit failed: {str(e)}")

    await db.refresh(tds)
    return tds

@router.get("/tds/deductions/{id}", response_model=TDSDeductionOut)
async def get_tds_deduction(
    id: int,
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session)
):
    company_id = _require_company_id(current_user)
    return await _get_owned_tds_deduction(db, id, company_id)

@router.patch("/tds/deductions/{id}", response_model=TDSDeductionOut)
async def update_tds_deduction(
    id: int,
    payload: TDSDeductionUpdate,
    current_user: User = Depends(require_roles(ACCOUNTANT_WRITE_ROLES)),
    db: AsyncSession = Depends(get_db_session)
):
    company_id = _require_company_id(current_user)
    tds = await _get_owned_tds_deduction(db, id, company_id)

    is_posted = tds.status == "Posted"
    is_payment_service = tds.status == "PENDING" and tds.vendor_bill_id is not None

    if is_posted or is_payment_service:
        # Prevent accounting-sensitive updates
        sensitive_fields = ['payment_amount', 'tds_rate', 'tds_amount', 'vendor_bill_id', 'ra_bill_id', 'status']
        payload_data = payload.model_dump(exclude_unset=True)
        for field in sensitive_fields:
            if field in payload_data and payload_data[field] != getattr(tds, field):
                raise HTTPException(status_code=400, detail=f"Cannot modify accounting-sensitive field '{field}' on a POSTED or PaymentService-generated record.")

    if getattr(payload, 'status', None) == "Posted" and tds.status != "Posted":
        raise HTTPException(status_code=400, detail="Cannot change TDS status to Posted through update. Use the TDS posting workflow.")

    new_vb_id = getattr(payload, 'vendor_bill_id', None)
    new_rab_id = getattr(payload, 'ra_bill_id', None)
    await _validate_tds_source_links(
        db,
        company_id,
        new_vb_id if new_vb_id is not None and new_vb_id != tds.vendor_bill_id else None,
        new_rab_id if new_rab_id is not None and new_rab_id != tds.ra_bill_id else None,
    )

    # Duplicate checking if changing bill ids
    if new_vb_id is not None and new_vb_id != tds.vendor_bill_id:
        existing = await db.scalar(select(TDSDeduction).where(TDSDeduction.vendor_bill_id == new_vb_id, TDSDeduction.id != id))
        if existing:
            raise HTTPException(status_code=400, detail="TDS Deduction already exists for this Vendor Bill.")

    if new_rab_id is not None and new_rab_id != tds.ra_bill_id:
        existing = await db.scalar(select(TDSDeduction).where(TDSDeduction.ra_bill_id == new_rab_id, TDSDeduction.id != id))
        if existing:
            raise HTTPException(status_code=400, detail="TDS Deduction already exists for this RA Bill.")

    try:
        update_data = payload.model_dump(exclude_unset=True)
        for key, value in update_data.items():
            setattr(tds, key, value)

        await db.commit()
        await db.refresh(tds)
        return tds
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=400, detail=f"Update failed: {str(e)}")


@router.delete("/tds/deductions/{id}", status_code=204)
async def delete_tds_deduction(
    id: int,
    current_user: User = Depends(require_roles(ACCOUNTANT_WRITE_ROLES)),
    db: AsyncSession = Depends(get_db_session)
):
    company_id = _require_company_id(current_user)
    tds = await _get_owned_tds_deduction(db, id, company_id)

    is_posted = tds.status == "Posted"
    is_payment_service = tds.status == "PENDING" and tds.vendor_bill_id is not None

    if is_posted or is_payment_service:
        raise HTTPException(status_code=400, detail="Cannot delete a POSTED or PaymentService-generated TDS record. Please use a reversal mechanism if applicable.")

    try:
        await db.delete(tds)
        await db.commit()
    except Exception as e:
        await db.rollback()
        raise HTTPException(status_code=400, detail=f"Deletion failed: {str(e)}")
        


@router.get("/gst/invoice-register", response_model=list[GSTRegisterItem])
async def gst_invoice_register(
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session)
):
    company_id = _require_company_id(current_user)
    items = []

    invoices = await db.scalars(
        select(Invoice).where(Invoice.company_id == company_id)
    )
    for inv in invoices:
        items.append(GSTRegisterItem(
            date=inv.invoice_date or inv.created_at.date(),
            invoice_no=inv.invoice_number or str(inv.id),
            type='SALES',
            party_name='Customer',
            gstin=inv.party_gstin,
            taxable_amount=float(inv.amount),
            gst_amount=float(inv.gst_amount),
            invoice_total=float(inv.total_amount),
            cgst=float(inv.cgst or 0.0),
            sgst=float(inv.sgst or 0.0),
            igst=float(inv.igst or 0.0),
            invoice_copy_url=inv.invoice_copy_url,
            gst_document_url=inv.gst_document_url,
            attachments=inv.invoice_copy_url
        ))

    vendor_bills = await db.scalars(
        select(VendorBill).where(
            VendorBill.company_id == company_id,
            VendorBill.status != "REJECTED",
        )
    )
    for vb in vendor_bills:
        vb_gst = float(vb.gst_amount or 0.0)
        vb_taxable = (
            float(vb.gross_amount)
            if vb.gross_amount is not None
            else max(0.0, float(vb.total_amount or 0.0) - vb_gst)
        )
        items.append(GSTRegisterItem(
            date=vb.bill_date,
            invoice_no=vb.bill_number,
            type='PURCHASE',
            party_name='Vendor',
            gstin=vb.party_gstin,
            taxable_amount=vb_taxable,
            gst_amount=vb_gst,
            invoice_total=float(vb.total_amount or 0.0),
            cgst=float(vb.cgst or 0.0),
            sgst=float(vb.sgst or 0.0),
            igst=float(vb.igst or 0.0),
            invoice_copy_url=vb.vendor_invoice_url,
            gst_document_url=vb.gst_document_url,
            attachments=vb.vendor_invoice_url,
        ))

    return items

@router.get("/gst/returns/generate", response_model=GSTReturnOut)
async def generate_gst_return(
    filing_period: str,
    return_type: str,
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(get_request_redis),
):
    company_id = _require_company_id(current_user)

    # Calculate from existing tables for the filing period
    # Assuming filing_period format like "2026-07"
    try:
        year, month = map(int, filing_period.split("-"))
    except ValueError:
        year, month = date.today().year, date.today().month

    # Taxable Value & GST Liability from company-owned Invoices
    sales = await db.execute(
        select(func.sum(Invoice.amount), func.sum(Invoice.gst_amount))
        .where(Invoice.company_id == company_id)
        .where(Invoice.status != "CANCELLED")
        .where(extract('year', Invoice.created_at) == year)
        .where(extract('month', Invoice.created_at) == month)
    )
    taxable_value, gst_liability = sales.one()
    taxable_value = float(taxable_value or 0.0)
    gst_liability = float(gst_liability or 0.0)

    # ITC Available from company-owned active Vendor Bills' actual gst_amount
    purchases = await db.execute(
        select(func.coalesce(func.sum(VendorBill.gst_amount), 0))
        .where(VendorBill.company_id == company_id)
        .where(VendorBill.status != "REJECTED")
        .where(extract('year', VendorBill.bill_date) == year)
        .where(extract('month', VendorBill.bill_date) == month)
    )
    itc_available = float(purchases.scalar() or 0.0)

    gst = GSTReturn(
        company_id=company_id,
        filing_period=filing_period,
        return_type=return_type,
        taxable_value=taxable_value,
        gst_liability=gst_liability,
        itc_available=itc_available,
        net_gst_payable=gst_liability - itc_available,
        status="Draft"
    )
    db.add(gst)
    await db.commit()
    await db.refresh(gst)
    await _invalidate_gst_dashboard_cache(redis)
    return gst


async def _match_portal_gst_entry(
    db: AsyncSession,
    company_id: int,
    inv_no: str,
    vendor: str,
    portal_gst: float,
) -> Optional[GSTReconciliationMismatch]:
    erp_bill = await db.scalar(
        select(VendorBill).where(
            VendorBill.bill_number == inv_no,
            VendorBill.company_id == company_id,
        )
    )
    if not erp_bill:
        return GSTReconciliationMismatch(
            invoice_no=inv_no,
            vendor=vendor,
            erp_gst=0.0,
            portal_gst=portal_gst,
            difference=portal_gst,
            status="MISSING_IN_ERP",
        )
    erp_gst = float(erp_bill.total_amount) * 0.18  # Mock ERP GST
    diff = abs(erp_gst - portal_gst)
    if diff > 1.0:  # 1 rupee tolerance
        return GSTReconciliationMismatch(
            invoice_no=inv_no,
            vendor=vendor,
            erp_gst=erp_gst,
            portal_gst=portal_gst,
            difference=diff,
            status="MISMATCH",
        )
    return None


@router.post("/gst/reconciliation/match", response_model=list[GSTReconciliationMismatch])
async def reconcile_gst(
    file: UploadFile = File(...),
    current_user: User = Depends(require_roles(ACCOUNTANT_WRITE_ROLES)),
    db: AsyncSession = Depends(get_db_session)
):
    import json

    company_id = _require_company_id(current_user)

    # In-memory comparison
    content = await file.read()
    text = content.decode('utf-8')

    mismatches = []

    # Try parsing as JSON first
    try:
        data = json.loads(text)
        if isinstance(data, list):
            for row in data:
                inv_no = str(row.get('invoice_no', row.get('inv_no', row.get('Invoice Number', '')))).strip()
                vendor = str(row.get('vendor', row.get('party', row.get('Vendor Name', '')))).strip()
                try:
                    portal_gst = float(row.get('gst_amount', row.get('portal_gst', row.get('Total GST', 0.0))))
                except (ValueError, TypeError):
                    portal_gst = 0.0

                if not inv_no:
                    continue

                mismatch = await _match_portal_gst_entry(db, company_id, inv_no, vendor, portal_gst)
                if mismatch:
                    mismatches.append(mismatch)
            return mismatches
    except json.JSONDecodeError:
        pass # Fallback to CSV parsing below

    lines = text.splitlines()
    # Assume CSV: invoice_no, vendor, gst_amount
    for line in lines[1:]: # Skip header
        if not line.strip(): continue
        parts = line.split(',')
        if len(parts) >= 3:
            inv_no = parts[0].strip()
            vendor = parts[1].strip()
            if not inv_no:
                continue
            try:
                portal_gst = float(parts[2].strip())
            except ValueError:
                portal_gst = 0.0

            mismatch = await _match_portal_gst_entry(db, company_id, inv_no, vendor, portal_gst)
            if mismatch:
                mismatches.append(mismatch)

    return mismatches

@router.get("/gst/returns/{id}", response_model=GSTReturnOut)
async def get_gst_return(
    id: int,
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session)
):
    company_id = _require_company_id(current_user)
    return await _get_owned_gst_return(db, id, company_id)

@router.patch("/gst/returns/{id}", response_model=GSTReturnOut)
async def update_gst_return(
    id: int,
    payload: GSTReturnUpdate,
    current_user: User = Depends(require_roles(ACCOUNTANT_WRITE_ROLES)),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(get_request_redis),
):
    company_id = _require_company_id(current_user)
    gstr = await _get_owned_gst_return(db, id, company_id)

    if gstr.status == "Filed":
        raise HTTPException(status_code=400, detail="Filed GST Return cannot be modified.")

    if getattr(payload, 'status', None) == "Filed" and gstr.status != "Filed":
        raise HTTPException(status_code=400, detail="GST Return cannot be marked as Filed through update. Use the GST filing workflow.")

    update_data = payload.model_dump(exclude_unset=True)
    update_data.pop("company_id", None)
    for key, value in update_data.items():
        setattr(gstr, key, value)

    await db.commit()
    await db.refresh(gstr)
    await _invalidate_gst_dashboard_cache(redis)
    return gstr

@router.delete("/gst/returns/{id}", status_code=204)
async def delete_gst_return(
    id: int,
    current_user: User = Depends(require_roles(ACCOUNTANT_WRITE_ROLES)),
    db: AsyncSession = Depends(get_db_session),
    redis=Depends(get_request_redis),
):
    company_id = _require_company_id(current_user)
    gstr = await _get_owned_gst_return(db, id, company_id)

    if gstr.status == "Filed":
        raise HTTPException(status_code=400, detail="Filed GST Return cannot be deleted.")

    await db.delete(gstr)
    await db.commit()
    await _invalidate_gst_dashboard_cache(redis)
    return None

@router.get("/gst/export")
async def export_gst(
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
    db: AsyncSession = Depends(get_db_session)
):
    import io
    import csv

    company_id = _require_company_id(current_user)

    # Combine company-owned Invoice and VendorBill records
    invoices = await db.scalars(
        select(Invoice).where(Invoice.company_id == company_id)
    )
    vendor_bills = await db.scalars(
        select(VendorBill).where(VendorBill.company_id == company_id)
    )

    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow([
        "Invoice No", "Date", "Type", "Party", "GSTIN",
        "Taxable Amount", "GST Amount", "Total Amount", "Status"
    ])

    for inv in invoices:
        writer.writerow([
            inv.invoice_number or str(inv.id),
            (inv.invoice_date or inv.created_at.date()).isoformat(),
            'SALES',
            'Customer', # Simplified
            inv.party_gstin or '',
            float(inv.amount),
            float(inv.gst_amount),
            float(inv.total_amount),
            inv.status
        ])

    for vb in vendor_bills:
        writer.writerow([
            vb.bill_number,
            vb.bill_date.isoformat() if vb.bill_date else '',
            'PURCHASE',
            'Vendor', # Simplified
            vb.party_gstin or '',
            float(vb.gross_amount or 0.0),
            float(vb.gst_amount or 0.0),
            float(vb.total_amount),
            vb.status
        ])

    response = StreamingResponse(iter([stream.getvalue()]), media_type="text/csv")
    response.headers["Content-Disposition"] = "attachment; filename=gst_register.csv"
    return response

@router.post("/gst/import", response_model=GSTImportResult)
async def import_gst(
    file: UploadFile = File(...),
    current_user: User = Depends(require_roles(ACCOUNTANT_WRITE_ROLES)),
    db: AsyncSession = Depends(get_db_session)
):
    _require_company_id(current_user)
    content = await file.read()
    text = content.decode('utf-8')
    lines = text.splitlines()

    total = max(0, len(lines) - 1)
    valid = 0
    errors = []

    for i, line in enumerate(lines[1:], start=2):
        if not line.strip():
            continue
        parts = line.split(',')
        if len(parts) < 3:
            errors.append(f"Line {i}: Invalid format")
        else:
            valid += 1

    # Do NOT mutate database here

    return GSTImportResult(
        total_records=total,
        valid_records=valid,
        errors=errors
    )

# ================= NEW REPORTS =================

from app.schemas.accountant import VendorPayablesAgingOut, PayablesAgingBucket, BillingReconciliationOut, BillingReconciliationItem
from app.models.accountant import VendorBill
from app.models.billing import RABill
from app.models.invoice import Invoice, Transaction
from app.models.project import Project
from app.models.material import Supplier
from sqlalchemy import case, literal_column

@router.get("/reports/vendor-aging", response_model=VendorPayablesAgingOut)
async def vendor_payables_aging(
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
    supplier_id: Optional[int] = None,
    project_id: Optional[int] = None,
    as_of_date: Optional[date] = None,
):
    from sqlalchemy import and_, or_
    from datetime import date, timedelta
    
    company_id = _resolve_tenant_company_id(current_user)

    today = as_of_date or date.today()
    date_30 = today - timedelta(days=30)
    date_60 = today - timedelta(days=60)
    date_90 = today - timedelta(days=90)
    
    outst_val = case((VendorBill.total_amount - VendorBill.amount_paid > 0, VendorBill.total_amount - VendorBill.amount_paid), else_=0)
    
    query = select(
        Supplier.id.label("vendor_id"),
        func.max(Supplier.supplier_name).label("vendor_name"),
        func.sum(VendorBill.total_amount).label("total_billed"),
        func.sum(VendorBill.amount_paid).label("total_paid"),
        func.sum(outst_val).label("total_outstanding"),
        func.sum(
            case((or_(VendorBill.due_date == None, VendorBill.due_date >= today), outst_val), else_=0)
        ).label("not_due"),
        func.sum(
            case((and_(VendorBill.due_date < today, VendorBill.due_date >= date_30), outst_val), else_=0)
        ).label("days_1_30"),
        func.sum(
            case((and_(VendorBill.due_date < date_30, VendorBill.due_date >= date_60), outst_val), else_=0)
        ).label("days_31_60"),
        func.sum(
            case((and_(VendorBill.due_date < date_60, VendorBill.due_date >= date_90), outst_val), else_=0)
        ).label("days_61_90"),
        func.sum(
            case((VendorBill.due_date < date_90, outst_val), else_=0)
        ).label("days_90_plus")
    ).outerjoin(Supplier, VendorBill.supplier_id == Supplier.id).where(VendorBill.status != "REJECTED")
    
    if company_id is not None:
        query = query.where(VendorBill.company_id == company_id)
    if supplier_id:
        query = query.where(VendorBill.supplier_id == supplier_id)
    if project_id:
        query = query.where(VendorBill.project_id == project_id)
        
    query = query.group_by(Supplier.id)
        
    result = await db.execute(query)
    rows = result.all()
    
    vendors = []
    total_billed = Decimal("0")
    total_paid = Decimal("0")
    total_outstanding = Decimal("0")
    not_due_total = Decimal("0")
    days_1_30_total = Decimal("0")
    days_31_60_total = Decimal("0")
    days_61_90_total = Decimal("0")
    days_90_plus_total = Decimal("0")
    
    for row in rows:
        vendor_id = row.vendor_id
        # Supplier.id can be null if missing due to outerjoin, though supplier_id is not null in DB
        if not vendor_id: continue
        
        vb = Decimal(str(row.total_billed or 0))
        vp = Decimal(str(row.total_paid or 0))
        vo = Decimal(str(row.total_outstanding or 0))
        vnd = Decimal(str(row.not_due or 0))
        vd1 = Decimal(str(row.days_1_30 or 0))
        vd31 = Decimal(str(row.days_31_60 or 0))
        vd61 = Decimal(str(row.days_61_90 or 0))
        vd90 = Decimal(str(row.days_90_plus or 0))
        
        total_billed += vb
        total_paid += vp
        total_outstanding += vo
        not_due_total += vnd
        days_1_30_total += vd1
        days_31_60_total += vd31
        days_61_90_total += vd61
        days_90_plus_total += vd90
        
        vendors.append(PayablesAgingBucket(
            vendor_id=vendor_id,
            vendor_name=row.vendor_name or "Unknown",
            total_billed=vb,
            total_paid=vp,
            total_outstanding=vo,
            not_due=vnd,
            days_1_30=vd1,
            days_31_60=vd31,
            days_61_90=vd61,
            days_90_plus=vd90,
        ))

    return VendorPayablesAgingOut(
        as_of_date=today,
        total_billed=total_billed,
        total_paid=total_paid,
        total_outstanding=total_outstanding,
        overdue_amount=total_outstanding - not_due_total,
        not_due_total=not_due_total,
        days_1_30_total=days_1_30_total,
        days_31_60_total=days_31_60_total,
        days_61_90_total=days_61_90_total,
        days_90_plus_total=days_90_plus_total,
        vendors=vendors
    )

@router.get("/reports/billing-reconciliation", response_model=BillingReconciliationOut)
async def billing_vs_payments_reconciliation(
    db: AsyncSession = Depends(get_db_session),
    current_user: User = Depends(require_roles(ACCOUNTANT_READ_ROLES)),
    project_id: Optional[int] = None,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
):
    from sqlalchemy.orm import selectinload
    from datetime import datetime, time, timedelta
    
    company_id = _resolve_tenant_company_id(current_user)

    # 1. SUMMARY TOTALS
    inv_sum_q = select(
        func.sum(Invoice.total_amount).label('tot'),
        func.sum(Invoice.paid_amount).label('paid'),
        func.sum(Invoice.pending_amount).label('pend')
    ).where(Invoice.status != "CANCELLED")
    
    ra_sum_q = select(
        func.sum(RABill.total_amount).label('tot'),
        func.sum(case((RABill.status == "Paid", RABill.total_amount), else_=0)).label('paid')
    ).where(RABill.status != "CANCELLED")
    
    unalloc_q = select(func.sum(Transaction.amount)).where(
        Transaction.type == "receipt",
        Transaction.invoice_id == None,
        Transaction.linked_to == None
    )

    if company_id is not None:
        inv_sum_q = inv_sum_q.where(Invoice.company_id == company_id)
        ra_sum_q = ra_sum_q.join(Project, RABill.project_id == Project.id).where(
            Project.company_id == company_id
        )
        unalloc_q = unalloc_q.join(Project, Transaction.project_id == Project.id).where(
            Project.company_id == company_id
        )
    
    if project_id:
        inv_sum_q = inv_sum_q.where(Invoice.project_id == project_id)
        ra_sum_q = ra_sum_q.where(RABill.project_id == project_id)
        unalloc_q = unalloc_q.where(Transaction.project_id == project_id)
        
    if start_date:
        dt_start = datetime.combine(start_date, time.min)
        inv_sum_q = inv_sum_q.where(Invoice.created_at >= dt_start)
        ra_sum_q = ra_sum_q.where(RABill.bill_date >= start_date)
        unalloc_q = unalloc_q.where(Transaction.created_at >= dt_start)
        
    if end_date:
        dt_end = datetime.combine(end_date + timedelta(days=1), time.min)
        inv_sum_q = inv_sum_q.where(Invoice.created_at < dt_end)
        ra_sum_q = ra_sum_q.where(RABill.bill_date <= end_date)
        unalloc_q = unalloc_q.where(Transaction.created_at < dt_end)

    inv_sum_res = (await db.execute(inv_sum_q)).first()
    ra_sum_res = (await db.execute(ra_sum_q)).first()
    unalloc_res = await db.scalar(unalloc_q)
    
    total_billed = Decimal(str(inv_sum_res.tot or 0)) + Decimal(str(ra_sum_res.tot or 0))
    total_received = Decimal(str(inv_sum_res.paid or 0)) + Decimal(str(ra_sum_res.paid or 0))
    
    inv_outst = Decimal(str(inv_sum_res.pend or 0))
    ra_outst = Decimal(str(ra_sum_res.tot or 0)) - Decimal(str(ra_sum_res.paid or 0))
    total_outstanding = inv_outst + ra_outst
    
    total_unallocated = Decimal(str(unalloc_res or 0))
    
    # 2. ITEMS PAGINATION
    # Invoices count
    inv_count_q = select(func.count(Invoice.id)).where(Invoice.status != "CANCELLED")
    if company_id is not None: inv_count_q = inv_count_q.where(Invoice.company_id == company_id)
    if project_id: inv_count_q = inv_count_q.where(Invoice.project_id == project_id)
    if start_date: inv_count_q = inv_count_q.where(Invoice.created_at >= datetime.combine(start_date, time.min))
    if end_date: inv_count_q = inv_count_q.where(Invoice.created_at < datetime.combine(end_date + timedelta(days=1), time.min))
    inv_count = await db.scalar(inv_count_q) or 0
    
    items = []
    
    if skip < inv_count:
        inv_limit = min(limit, inv_count - skip)
        inv_q = select(Invoice, Project).outerjoin(Project, Invoice.project_id == Project.id).options(selectinload(Project.owner)).where(Invoice.status != "CANCELLED")
        if company_id is not None: inv_q = inv_q.where(Invoice.company_id == company_id)
        if project_id: inv_q = inv_q.where(Invoice.project_id == project_id)
        if start_date: inv_q = inv_q.where(Invoice.created_at >= datetime.combine(start_date, time.min))
        if end_date: inv_q = inv_q.where(Invoice.created_at < datetime.combine(end_date + timedelta(days=1), time.min))
        
        inv_q = inv_q.order_by(Invoice.id).offset(skip).limit(inv_limit)
        inv_rows = (await db.execute(inv_q)).all()
        for inv, proj in inv_rows:
            tot = Decimal(str(inv.total_amount or 0))
            paid = Decimal(str(inv.paid_amount or 0))
            outst = Decimal(str(inv.pending_amount or 0))
            items.append(BillingReconciliationItem(
                billing_id=inv.id,
                billing_type="invoice",
                reference_number=inv.invoice_number or f"INV-{inv.id}",
                billed_amount=tot,
                paid_amount=paid,
                outstanding_amount=outst,
                status=inv.status.value if hasattr(inv.status, "value") else str(inv.status),
                client_name=proj.owner.owner_name if proj and proj.owner else None,
                project_name=proj.project_name if proj else None,
                discrepancy=(outst != (tot - paid))
            ))
            
    if len(items) < limit:
        ra_skip = max(0, skip - inv_count)
        ra_limit = limit - len(items)
        ra_q = select(RABill, Project).outerjoin(Project, RABill.project_id == Project.id).options(selectinload(Project.owner)).where(RABill.status != "CANCELLED")
        if company_id is not None: ra_q = ra_q.where(Project.company_id == company_id)
        if project_id: ra_q = ra_q.where(RABill.project_id == project_id)
        if start_date: ra_q = ra_q.where(RABill.bill_date >= start_date)
        if end_date: ra_q = ra_q.where(RABill.bill_date <= end_date)
        
        ra_q = ra_q.order_by(RABill.id).offset(ra_skip).limit(ra_limit)
        ra_rows = (await db.execute(ra_q)).all()
        for ra, proj in ra_rows:
            tot = Decimal(str(ra.total_amount or 0))
            paid = tot if ra.status == "Paid" else Decimal("0")
            outst = tot - paid
            items.append(BillingReconciliationItem(
                billing_id=ra.id,
                billing_type="ra_bill",
                reference_number=ra.bill_number or f"RA-{ra.id}",
                billed_amount=tot,
                paid_amount=paid,
                outstanding_amount=outst,
                status=str(ra.status),
                client_name=proj.owner.owner_name if proj and proj.owner else None,
                project_name=proj.project_name if proj else None,
                discrepancy=False
            ))

    return BillingReconciliationOut(
        total_billed=total_billed,
        total_received=total_received,
        total_outstanding=total_outstanding,
        total_unallocated_advances=total_unallocated,
        items=items
    )
