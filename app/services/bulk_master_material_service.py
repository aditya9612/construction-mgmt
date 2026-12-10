"""
Production-safe bulk Material Master service.
Supports .xlsx/.csv template generation, file parsing with formula-injection
guards, JSON array bulk creation, and atomic database persistence.
"""

import csv
import io
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from fastapi import HTTPException
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.cache import redis as r
from app.models import master_data as m
from app.models.user import User
from app.schemas import master_data as s
from app.utils.helpers import is_formula_injection_risk, scan_xlsx_formula_rows

ALLOWED_EXTENSIONS = {".xlsx", ".csv"}
MAX_FILE_SIZE = 5 * 1024 * 1024  # 5 MB
MAX_ROWS = 500
VERSION_KEY = "master_version"
SHEET_NAME = "Material Master"

HEADER_ALIASES: Dict[str, str] = {
    # Name
    "name": "name",
    "material_name": "name",
    "materialname": "name",
    "material": "name",
    "item_name": "name",
    "itemname": "name",
    # Unit Name / Generic Unit column
    "unit": "unit_name",
    "unit_name": "unit_name",
    "unitname": "unit_name",
    "uom": "unit_name",
    # Unit ID
    "unit_id": "unit_id",
    "unitid": "unit_id",
    "uom_id": "unit_id",
    "uomid": "unit_id",
    # Category
    "category": "category",
    "material_category": "category",
    "materialcategory": "category",
    # Brand
    "brand": "brand",
    "make": "brand",
    # Specification
    "specification": "specification",
    "specifications": "specification",
    "spec": "specification",
    "specs": "specification",
    "description": "specification",
    # HSN Code
    "hsn_code": "hsn_code",
    "hsncode": "hsn_code",
    "hsn": "hsn_code",
    # Default Rate
    "default_rate": "default_rate",
    "defaultrate": "default_rate",
    "rate": "default_rate",
    "base_rate": "default_rate",
    "baserate": "default_rate",
    # Minimum Stock Level
    "minimum_stock_level": "minimum_stock_level",
    "minimumstocklevel": "minimum_stock_level",
    "min_stock_level": "minimum_stock_level",
    "minstocklevel": "minimum_stock_level",
    "min_stock": "minimum_stock_level",
    "minstock": "minimum_stock_level",
    "minimum_stock": "minimum_stock_level",
    # Is Active
    "is_active": "is_active",
    "isactive": "is_active",
    "active": "is_active",
    "status": "is_active",
}

NUMERIC_COLS = {"unit_id", "default_rate", "minimum_stock_level"}

STRING_FIELD_LIMITS = {
    "category": 100,
    "brand": 100,
    "specification": 255,
    "hsn_code": 50,
}


def normalize_header(header: str) -> str:
    """Normalize raw header string to canonical field name."""
    if not header:
        return ""
    clean = re.sub(r"[^a-zA-Z0-9_]", "", header.strip().lower().replace(" ", "_"))
    return HEADER_ALIASES.get(clean, clean)


def _clean_optional_text(value: Any, *, integer_like: bool = False) -> Optional[str]:
    """Convert raw spreadsheet/JSON cell value to stripped string or None."""
    if value is None:
        return None
    if integer_like and isinstance(value, (int, float)) and not isinstance(value, bool):
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        return str(value).strip() or None
    text = str(value).strip()
    return text if text else None


def _parse_bool(value: Any) -> Tuple[Optional[bool], Optional[str]]:
    """Parse boolean value from bool, int, or text. Defaults empty to True."""
    if value is None:
        return True, None
    if isinstance(value, bool):
        return value, None
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(int(value)), None
    text = str(value).strip().lower()
    if text == "":
        return True, None
    if text in {"true", "yes", "y", "1", "active"}:
        return True, None
    if text in {"false", "no", "n", "0", "inactive"}:
        return False, None
    return None, "Invalid boolean value for 'is_active'. Use true/false or yes/no."


def _parse_non_negative_int(value: Any, field_name: str, default: int = 0) -> Tuple[Optional[int], Optional[str]]:
    """Parse integer >= 0 (accepts whole floats like 10.0 from Excel)."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return default, None
    if isinstance(value, bool):
        return None, f"Invalid integer for '{field_name}'."
    try:
        dec = Decimal(str(value).strip())
    except InvalidOperation:
        return None, f"Invalid integer for '{field_name}': '{value}'."
    if dec != dec.to_integral_value():
        return None, f"'{field_name}' must be a whole integer."
    val = int(dec)
    if val < 0:
        return None, f"'{field_name}' cannot be negative."
    return val, None


def _parse_non_negative_decimal(value: Any, field_name: str) -> Tuple[Optional[Decimal], Optional[str]]:
    """Parse optional Decimal >= 0 quantized to 2 decimal places."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, None
    if isinstance(value, bool):
        return None, f"Invalid decimal for '{field_name}'."
    try:
        dec = Decimal(str(value).strip())
    except InvalidOperation:
        return None, f"Invalid decimal for '{field_name}': '{value}'."
    if dec < 0:
        return None, f"'{field_name}' cannot be negative."
    return dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), None


# ==============================================================================
# 1. TEMPLATE GENERATION
# ==============================================================================


def generate_master_material_upload_template(
    file_format: str = "xlsx",
    units: Optional[Sequence[m.Unit]] = None,
) -> Tuple[bytes, str, str]:
    """
    Generate a downloadable .xlsx or .csv template for bulk Material Master upload.
    Returns (content_bytes, filename, media_type).
    """
    active_units = [u for u in (units or []) if u.is_active is not False]
    sample_unit_1 = active_units[0].name if len(active_units) >= 1 else "Bags"
    sample_unit_2 = active_units[1].name if len(active_units) >= 2 else sample_unit_1

    headers = [
        "Name",
        "Unit",
        "Category",
        "Brand",
        "Specification",
        "HSN Code",
        "Default Rate",
        "Minimum Stock Level",
        "Is Active",
    ]
    sample_rows = [
        [
            "OPC 53 Grade Cement",
            sample_unit_1,
            "Cement",
            "UltraTech",
            "50 Kg Bag",
            "2523",
            410.00,
            100,
            "true",
        ],
        [
            "TMT Steel Bar 12mm",
            sample_unit_2,
            "Steel",
            "Tata Tiscon",
            "Fe 550D Grade",
            "7214",
            65.50,
            500,
            "true",
        ],
    ]

    if file_format.lower() == "csv":
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(headers)
        for row in sample_rows:
            writer.writerow(row)
        return (
            output.getvalue().encode("utf-8"),
            "material_master_bulk_upload_template.csv",
            "text/csv; charset=utf-8",
        )

    wb = Workbook()
    ws = wb.active
    ws.title = SHEET_NAME

    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="0B2B5C", end_color="0B2B5C", fill_type="solid")
    center_align = Alignment(horizontal="center", vertical="center", wrap_text=True)
    border_side = Side(style="thin", color="CCCCCC")
    cell_border = Border(left=border_side, right=border_side, top=border_side, bottom=border_side)

    ws.append(headers)
    ws.row_dimensions[1].height = 28
    ws.freeze_panes = "A2"

    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = center_align
        cell.border = cell_border

    for row_data in sample_rows:
        ws.append(row_data)

    for row_idx in range(2, len(sample_rows) + 2):
        ws.row_dimensions[row_idx].height = 20
        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=row_idx, column=col_idx)
            cell.alignment = Alignment(
                horizontal="right" if col_idx in (7, 8) else "left",
                vertical="center",
            )
            cell.border = cell_border

    column_widths = [28, 16, 18, 18, 28, 14, 15, 22, 12]
    for idx, width in enumerate(column_widths, start=1):
        ws.column_dimensions[get_column_letter(idx)].width = width

    # Sheet 2: Instructions
    ws_guide = wb.create_sheet(title="Instructions")
    guide_headers = ["Column Name", "Required", "Data Type", "Allowed Values / Format", "Description & Constraints"]
    ws_guide.append(guide_headers)
    ws_guide.row_dimensions[1].height = 24
    guide_fill = PatternFill(start_color="34495E", end_color="34495E", fill_type="solid")
    for col_idx in range(1, len(guide_headers) + 1):
        cell = ws_guide.cell(row=1, column=col_idx)
        cell.font = header_font
        cell.fill = guide_fill
        cell.alignment = center_align
        cell.border = cell_border

    guide_rows = [
        ["Name", "YES", "Text (max 150)", "Unique material name", "Must be unique across Material Master (case-insensitive)."],
        ["Unit", "YES", "Unit Name or ID", "e.g., Bags, Kg, Nos or Unit ID", "Must match an active Unit in Master Data (see Available Units sheet)."],
        ["Category", "NO", "Text (max 100)", "e.g., Cement, Steel, Electrical", "Optional material classification."],
        ["Brand", "NO", "Text (max 100)", "e.g., UltraTech, Tata", "Optional manufacturer or brand name."],
        ["Specification", "NO", "Text (max 255)", "e.g., OPC 53 Grade, Fe 550D", "Optional technical specification."],
        ["HSN Code", "NO", "Text (max 50)", "e.g., 2523, 7214", "Optional GST HSN code."],
        ["Default Rate", "NO", "Decimal (>= 0)", "e.g., 410.00", "Optional default unit rate."],
        ["Minimum Stock Level", "NO", "Integer (>= 0)", "e.g., 100 (default 0)", "Default minimum stock alert threshold."],
        ["Is Active", "NO", "Boolean", "true / false (default true)", "Whether material is active in catalog."],
    ]
    for info in guide_rows:
        ws_guide.append(info)
    for idx, width in enumerate([22, 12, 18, 32, 58], start=1):
        ws_guide.column_dimensions[get_column_letter(idx)].width = width

    # Sheet 3: Available Units reference
    if active_units:
        ws_units = wb.create_sheet(title="Available Units")
        unit_headers = ["Unit ID", "Unit Name", "Unique Code", "Category"]
        ws_units.append(unit_headers)
        ws_units.row_dimensions[1].height = 24
        for col_idx in range(1, len(unit_headers) + 1):
            cell = ws_units.cell(row=1, column=col_idx)
            cell.font = header_font
            cell.fill = guide_fill
            cell.alignment = center_align
            cell.border = cell_border
        for u in active_units:
            ws_units.append([u.id, u.name, u.unique_code or "", u.category or ""])
        for idx, width in enumerate([12, 24, 24, 24], start=1):
            ws_units.column_dimensions[get_column_letter(idx)].width = width

    stream = io.BytesIO()
    wb.save(stream)
    stream.seek(0)
    return (
        stream.getvalue(),
        "material_master_bulk_upload_template.xlsx",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


# ==============================================================================
# 2. FILE PARSING (.xlsx / .csv)
# ==============================================================================


def _extract_rows_from_table(
    raw_rows: List[Sequence[Any]],
    file_label: str,
) -> List[Dict[str, Any]]:
    """Shared header normalization, formula check, and row extraction for Excel/CSV."""
    if not raw_rows or len(raw_rows) < 2:
        raise HTTPException(
            status_code=400,
            detail=f"{file_label} file contains no data rows. Please use the standard template.",
        )

    header_row = raw_rows[0]
    header_map: Dict[int, str] = {}
    seen_headers: Set[str] = set()

    for col_idx, h in enumerate(header_row):
        if h is None or not str(h).strip():
            continue
        canonical = normalize_header(str(h))
        if canonical in seen_headers:
            raise HTTPException(
                status_code=400,
                detail=f"Duplicate column header detected in {file_label}: '{str(h).strip()}'",
            )
        if canonical:
            seen_headers.add(canonical)
            header_map[col_idx] = canonical

    if "name" not in seen_headers:
        raise HTTPException(
            status_code=400,
            detail=f"Missing required column in {file_label}: 'Name'.",
        )
    if "unit_name" not in seen_headers and "unit_id" not in seen_headers:
        raise HTTPException(
            status_code=400,
            detail=f"Missing required column in {file_label}: 'Unit' (or 'Unit ID').",
        )

    rows_data: List[Dict[str, Any]] = []
    for row_idx, row in enumerate(raw_rows[1:], start=2):
        if not row or all(c is None or str(c).strip() == "" for c in row):
            continue

        row_dict: Dict[str, Any] = {"_row_number": row_idx}
        for col_idx, cell_value in enumerate(row):
            canonical = header_map.get(col_idx)
            if is_formula_injection_risk(cell_value, text_only=(canonical not in NUMERIC_COLS)):
                raise HTTPException(
                    status_code=400,
                    detail=f"Row {row_idx}: Potentially dangerous spreadsheet formula or macro payload rejected.",
                )
            if canonical:
                row_dict[canonical] = cell_value
        rows_data.append(row_dict)

    if not rows_data:
        raise HTTPException(status_code=400, detail="File contains no valid data rows to process.")

    if len(rows_data) > MAX_ROWS:
        raise HTTPException(
            status_code=400,
            detail=f"File exceeds maximum allowed limit of {MAX_ROWS} rows. Please split the upload.",
        )

    return rows_data


def parse_master_material_file(content: bytes, filename: str) -> List[Dict[str, Any]]:
    """Parse uploaded .xlsx or .csv file into normalized Material Master row dicts."""
    if not filename:
        raise HTTPException(status_code=400, detail="Missing file name.")

    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file format '{ext}'. Only .xlsx and .csv are supported.",
        )

    if len(content) == 0:
        raise HTTPException(status_code=400, detail="The uploaded file is empty.")

    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(
            status_code=400,
            detail=f"File exceeds maximum allowed size of {MAX_FILE_SIZE // (1024 * 1024)}MB.",
        )

    if ext == ".xlsx":
        try:
            wb = load_workbook(filename=io.BytesIO(content), data_only=True)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Failed to read Excel workbook: {str(exc)}")

        sheet_to_use = SHEET_NAME if SHEET_NAME in wb.sheetnames else None
        ws = wb[sheet_to_use] if sheet_to_use else wb.active
        raw_rows = list(ws.iter_rows(values_only=True))

        # Build numeric column index set for raw formula scan
        numeric_indices: Set[int] = set()
        if raw_rows:
            for col_idx, h in enumerate(raw_rows[0]):
                if h is not None and normalize_header(str(h)) in NUMERIC_COLS:
                    numeric_indices.add(col_idx)

        formula_flags = scan_xlsx_formula_rows(content, sheet_name=sheet_to_use, numeric_cols=numeric_indices)
        if formula_flags:
            raise HTTPException(status_code=400, detail=formula_flags[min(formula_flags)])

        return _extract_rows_from_table(raw_rows, "Excel")

    # .csv
    try:
        decoded = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            decoded = content.decode("latin-1")
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid CSV encoding. Please use UTF-8.")

    raw_rows = list(csv.reader(io.StringIO(decoded)))
    return _extract_rows_from_table(raw_rows, "CSV")


# ==============================================================================
# 3. SHARED VALIDATION & ATOMIC PERSISTENCE
# ==============================================================================


def _build_master_code_base(name: str) -> str:
    """Build MAT-<CLEANED_NAME>- prefix safely bounded so final code <= 50 chars."""
    cleaned_name = re.sub(r"[^A-Za-z0-9 ]", "", name).strip().upper()
    cleaned_name = re.sub(r"\s+", "-", cleaned_name)
    cleaned_name = cleaned_name[:40].strip("-") or "ITEM"
    return f"MAT-{cleaned_name}-"


async def _allocate_batch_unique_codes(db: AsyncSession, names: Sequence[str]) -> List[str]:
    """Allocate unique MAT-... codes across a batch without DB roundtrip collisions."""
    base_prefixes = [_build_master_code_base(n) for n in names]
    unique_prefixes = list(set(base_prefixes))

    max_seq_by_prefix: Dict[str, int] = {bp: 0 for bp in unique_prefixes}
    used_codes: Set[str] = set()

    if unique_prefixes:
        existing_rows = await db.execute(
            select(m.MaterialMaster.unique_code).where(
                or_(*[m.MaterialMaster.unique_code.like(f"{bp}%") for bp in unique_prefixes])
            )
        )
        for existing_code in existing_rows.scalars().all():
            if not existing_code:
                continue
            used_codes.add(existing_code)
            for bp in unique_prefixes:
                if existing_code.startswith(bp):
                    suffix = existing_code[len(bp):]
                    if suffix.isdigit():
                        num = int(suffix)
                        if num > max_seq_by_prefix[bp]:
                            max_seq_by_prefix[bp] = num

    allocated: List[str] = []
    for bp in base_prefixes:
        seq = max_seq_by_prefix[bp] + 1
        candidate = f"{bp}{str(seq).zfill(3)}"
        while candidate in used_codes:
            seq += 1
            candidate = f"{bp}{str(seq).zfill(3)}"
        max_seq_by_prefix[bp] = seq
        used_codes.add(candidate)
        allocated.append(candidate)

    return allocated


def _resolve_unit(
    raw_unit_id: Any,
    raw_unit_name: Any,
    units_by_id: Dict[int, m.Unit],
    units_by_name: Dict[str, m.Unit],
) -> Tuple[Optional[m.Unit], Optional[str], Optional[str]]:
    """Resolve Unit from unit_id or unit_name (also handles numeric ID placed in Unit column)."""
    if raw_unit_id is not None and str(raw_unit_id).strip() != "":
        uid_int, uid_err = _parse_non_negative_int(raw_unit_id, "unit_id", default=0)
        if uid_err or not uid_int:
            return None, "unit_id", f"Invalid unit_id '{raw_unit_id}'."
        unit = units_by_id.get(uid_int)
        if not unit:
            return None, "unit_id", f"Unit ID {uid_int} not found."
        if unit.is_active is False:
            return None, "unit_id", f"Unit '{unit.name}' (ID {uid_int}) is inactive."
        return unit, None, None

    unit_name_str = _clean_optional_text(raw_unit_name, integer_like=True)
    if not unit_name_str:
        return None, "unit", "Unit is required."

    # Lookup by exact name first
    unit = units_by_name.get(unit_name_str.lower())
    if unit:
        if unit.is_active is False:
            return None, "unit", f"Unit '{unit.name}' is inactive."
        return unit, None, None

    # Fallback: if user entered a numeric Unit ID inside the 'Unit' column
    if unit_name_str.isdigit():
        unit = units_by_id.get(int(unit_name_str))
        if unit:
            if unit.is_active is False:
                return None, "unit", f"Unit '{unit.name}' is inactive."
            return unit, None, None

    return None, "unit", f"Unit '{unit_name_str}' not found in Master Units."


async def bulk_create_material_masters(
    db: AsyncSession,
    current_user: User,
    raw_items: Sequence[Dict[str, Any]],
    *,
    skip_duplicates: bool = False,
    redis: Any = None,
) -> s.MaterialMasterBulkResponse:
    """
    Shared validator + atomic persistence pipeline for both JSON bulk create
    and Excel/CSV bulk upload of MaterialMaster items.
    """
    if not raw_items:
        raise HTTPException(status_code=400, detail="At least one material item is required.")
    if len(raw_items) > MAX_ROWS:
        raise HTTPException(
            status_code=400,
            detail=f"Batch exceeds maximum allowed limit of {MAX_ROWS} items.",
        )

    # Preload Units
    units_res = await db.execute(select(m.Unit).order_by(m.Unit.id))
    all_units = units_res.scalars().all()
    units_by_id: Dict[int, m.Unit] = {u.id: u for u in all_units}
    units_by_name: Dict[str, m.Unit] = {}
    for u in all_units:
        if not u.name:
            continue
        key = u.name.strip().lower()
        # Prefer active unit if duplicate casing exists
        if key not in units_by_name or (units_by_name[key].is_active is False and u.is_active is not False):
            units_by_name[key] = u

    errors: List[s.MaterialMasterBulkRowError] = []
    seen_batch_names: Dict[str, int] = {}
    validated_rows: List[Dict[str, Any]] = []

    for idx, raw in enumerate(raw_items, start=1):
        row_num = int(raw.get("_row_number") or idx)

        # 1. Name
        name = _clean_optional_text(raw.get("name"))
        if not name:
            errors.append(s.MaterialMasterBulkRowError(row=row_num, field="name", message="Material name is required."))
            continue
        if len(name) > 150:
            errors.append(
                s.MaterialMasterBulkRowError(
                    row=row_num, field="name", message="Material name cannot exceed 150 characters."
                )
            )
            continue

        lower_name = name.lower()
        if lower_name in seen_batch_names:
            errors.append(
                s.MaterialMasterBulkRowError(
                    row=row_num,
                    field="name",
                    message=f"Duplicate material name '{name}' in upload (first seen at row {seen_batch_names[lower_name]}).",
                )
            )
            continue
        seen_batch_names[lower_name] = row_num

        # 2. Unit
        unit_obj, unit_field, unit_err = _resolve_unit(
            raw.get("unit_id"),
            raw.get("unit_name"),
            units_by_id,
            units_by_name,
        )
        if unit_err or not unit_obj:
            errors.append(
                s.MaterialMasterBulkRowError(
                    row=row_num,
                    field=unit_field or "unit",
                    message=unit_err or "Invalid unit.",
                )
            )
            continue

        # 3. Optional string fields with DB column bounds
        cleaned_texts: Dict[str, Optional[str]] = {}
        row_has_text_error = False
        for field_key, max_len in STRING_FIELD_LIMITS.items():
            val = _clean_optional_text(raw.get(field_key), integer_like=(field_key == "hsn_code"))
            if val is not None and len(val) > max_len:
                errors.append(
                    s.MaterialMasterBulkRowError(
                        row=row_num,
                        field=field_key,
                        message=f"'{field_key}' cannot exceed {max_len} characters.",
                    )
                )
                row_has_text_error = True
            cleaned_texts[field_key] = val

        # 4. Numeric & Boolean fields
        default_rate, rate_err = _parse_non_negative_decimal(raw.get("default_rate"), "default_rate")
        if rate_err:
            errors.append(s.MaterialMasterBulkRowError(row=row_num, field="default_rate", message=rate_err))
            row_has_text_error = True

        min_stock, stock_err = _parse_non_negative_int(
            raw.get("minimum_stock_level"), "minimum_stock_level", default=0
        )
        if stock_err:
            errors.append(s.MaterialMasterBulkRowError(row=row_num, field="minimum_stock_level", message=stock_err))
            row_has_text_error = True

        is_active, active_err = _parse_bool(raw.get("is_active"))
        if active_err:
            errors.append(s.MaterialMasterBulkRowError(row=row_num, field="is_active", message=active_err))
            row_has_text_error = True

        if row_has_text_error:
            continue

        validated_rows.append(
            {
                "row": row_num,
                "name": name,
                "lower_name": lower_name,
                "unit": unit_obj,
                "category": cleaned_texts["category"],
                "brand": cleaned_texts["brand"],
                "specification": cleaned_texts["specification"],
                "hsn_code": cleaned_texts["hsn_code"],
                "default_rate": default_rate,
                "minimum_stock_level": min_stock if min_stock is not None else 0,
                "is_active": True if is_active is None else is_active,
            }
        )

    # 5. Check existing names in DB (matches create_material_master uniqueness behavior)
    to_create: List[Dict[str, Any]] = []
    skipped_items: List[s.MaterialMasterBulkSkippedItem] = []

    if validated_rows:
        candidate_lower_names = [row["lower_name"] for row in validated_rows]
        existing_res = await db.execute(
            select(m.MaterialMaster.name).where(
                func.lower(m.MaterialMaster.name).in_(candidate_lower_names)
            )
        )
        existing_lower_names = {n.strip().lower() for n in existing_res.scalars().all() if n}

        for row in validated_rows:
            if row["lower_name"] in existing_lower_names:
                if skip_duplicates:
                    skipped_items.append(
                        s.MaterialMasterBulkSkippedItem(
                            row=row["row"],
                            name=row["name"],
                            reason="Material already exists in Material Master",
                        )
                    )
                else:
                    errors.append(
                        s.MaterialMasterBulkRowError(
                            row=row["row"],
                            field="name",
                            message=f"Material '{row['name']}' already exists in Material Master.",
                        )
                    )
            else:
                to_create.append(row)

    if errors:
        raise HTTPException(
            status_code=400,
            detail={
                "message": f"Bulk Material Master creation failed with {len(errors)} validation error(s).",
                "errors": [e.model_dump() for e in errors],
            },
        )

    if not to_create:
        return s.MaterialMasterBulkResponse(
            success=True,
            message=f"All {len(skipped_items)} material(s) already exist and were skipped.",
            total_rows=len(raw_items),
            created_count=0,
            skipped_count=len(skipped_items),
            created_items=[],
            skipped_items=skipped_items,
        )

    # 6. Allocate unique codes and persist atomically
    allocated_codes = await _allocate_batch_unique_codes(db, [row["name"] for row in to_create])
    created_objs: List[Tuple[m.MaterialMaster, m.Unit]] = []

    try:
        for row, code in zip(to_create, allocated_codes):
            obj = m.MaterialMaster(
                company_id=current_user.company_id,
                name=row["name"],
                category=row["category"],
                unit_id=row["unit"].id,
                brand=row["brand"],
                specification=row["specification"],
                hsn_code=row["hsn_code"],
                default_rate=row["default_rate"],
                minimum_stock_level=row["minimum_stock_level"],
                is_active=row["is_active"],
                unique_code=code,
            )
            db.add(obj)
            created_objs.append((obj, row["unit"]))

        await db.commit()
        for obj, _ in created_objs:
            await db.refresh(obj)
    except IntegrityError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=400,
            detail=f"Bulk Material Master creation failed due to a database constraint conflict: {str(exc.orig)}",
        )
    except Exception:
        await db.rollback()
        raise

    await r.bump_cache_version(redis, VERSION_KEY)

    created_out = [
        s.MaterialMasterOut(
            id=obj.id,
            name=obj.name,
            category=obj.category,
            unit_id=obj.unit_id,
            unit_name=unit.name,
            brand=obj.brand,
            unique_code=obj.unique_code,
            specification=obj.specification,
            hsn_code=obj.hsn_code,
            default_rate=obj.default_rate,
            minimum_stock_level=obj.minimum_stock_level,
            is_active=obj.is_active,
        )
        for obj, unit in created_objs
    ]

    msg = f"Successfully created {len(created_out)} material master item(s)."
    if skipped_items:
        msg += f" Skipped {len(skipped_items)} existing item(s)."

    return s.MaterialMasterBulkResponse(
        success=True,
        message=msg,
        total_rows=len(raw_items),
        created_count=len(created_out),
        skipped_count=len(skipped_items),
        created_items=created_out,
        skipped_items=skipped_items,
    )
