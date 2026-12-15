"""
Atomic, race-condition free database sequence generator for business codes.
Provides row-locked sequence allocation across concurrent transactions,
multiple application workers, and separate worker processes.
"""

from typing import Dict, List, Tuple, Type
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.daily_stock import DailyStockReconciliation
from app.models.inventory import GoodsReceiptNote, MaterialIssue
from app.models.material import Material, PurchaseOrder
from app.models.owner import Owner
from app.models.sequence import BusinessSequence
from app.core.logger import logger


# Maps business sequence prefix -> (table_name, column_name, ORM model, ORM column attr)
_SEQUENCE_SOURCES: Dict[str, Tuple[str, str, Type, object]] = {
    "MAT": ("materials", "material_code", Material, Material.material_code),
    "PO": ("purchase_orders", "po_number", PurchaseOrder, PurchaseOrder.po_number),
    "GRN": ("goods_receipt_notes", "grn_number", GoodsReceiptNote, GoodsReceiptNote.grn_number),
    "MIN": ("material_issues", "issue_number", MaterialIssue, MaterialIssue.issue_number),
    "MRN": ("material_issues", "issue_number", MaterialIssue, MaterialIssue.issue_number),
    "DSR": (
        "daily_stock_reconciliation",
        "reconciliation_number",
        DailyStockReconciliation,
        DailyStockReconciliation.reconciliation_number,
    ),
    "OWN": ("owners", "owner_code", Owner, Owner.owner_code),
}


async def _get_max_existing_material_number(
    db: AsyncSession,
    prefix: str = "MAT",
) -> int:
    """
    Safely queries the highest integer suffix for standard codes matching f'^{prefix}[0-9]+$'
    from the authoritative table for `prefix`. Ignores non-standard, malformed, or hyphenated codes.
    """
    table_name, col_name, _model, col_attr = _SEQUENCE_SOURCES.get(
        prefix,
        ("materials", "material_code", Material, Material.material_code),
    )

    try:
        stmt = text(
            f"SELECT IFNULL(MAX(CAST(SUBSTRING({col_name}, {len(prefix) + 1}) AS UNSIGNED)), 0) "
            f"FROM {table_name} WHERE {col_name} REGEXP :pattern"
        )
        res = await db.execute(stmt, {"pattern": f"^{prefix}[0-9]+$"})
        val = res.scalar()
        if val is not None:
            return int(val)
    except Exception as e:
        logger.warning(
            f"Database REGEXP query failed for prefix '{prefix}' on {table_name}.{col_name}, using fallback: {e}"
        )

    # Dialect-agnostic fallback
    stmt_fallback = select(col_attr).where(col_attr.like(f"{prefix}%"))
    res_fallback = await db.execute(stmt_fallback)
    max_num = 0
    for code in res_fallback.scalars().all():
        if code and code.startswith(prefix):
            suffix = code[len(prefix) :]
            if suffix.isdigit():
                try:
                    max_num = max(max_num, int(suffix))
                except ValueError:
                    pass
    return max_num


async def allocate_material_codes(
    db: AsyncSession,
    count: int = 1,
    prefix: str = "MAT",
    padding: int = 3,
) -> List[str]:
    """
    Atomically allocates the next `count` sequential business codes using
    an exclusive row lock on `business_sequences`.

    Guarantees:
    - Zero collisions across concurrent transactions.
    - Zero collisions across multiple worker processes.
    - Retains sequential gapless allocation during normal operations.
    - Preserves existing material codes and formatting.
    - Fully compatible with database transaction rollback.
    """
    if count <= 0:
        return []

    # 1. Acquire exclusive lock on the sequence row
    stmt = (
        select(BusinessSequence)
        .where(BusinessSequence.sequence_name == prefix)
        .with_for_update()
    )
    result = await db.execute(stmt)
    seq = result.scalar_one_or_none()

    # 2. Self-healing initialization if row is not yet present (e.g. in test DB)
    if seq is None:
        try:
            await db.execute(
                text(
                    "INSERT INTO business_sequences (sequence_name, current_value) "
                    "VALUES (:seq_name, 0) "
                    "ON DUPLICATE KEY UPDATE current_value = current_value"
                ),
                {"seq_name": prefix},
            )
            await db.flush()
        except Exception as e:
            logger.debug(f"Sequence insert notice (concurrent init): {e}")

        # Re-query with exclusive row lock
        result = await db.execute(
            select(BusinessSequence)
            .where(BusinessSequence.sequence_name == prefix)
            .with_for_update()
        )
        seq = result.scalar_one()

    # 3. Ensure current_value is at least the highest existing in target table
    # This guards against lagging sequences or manual out-of-band insertions.
    max_existing = await _get_max_existing_material_number(db, prefix)
    base_val = max(seq.current_value, max_existing)
    start_num = base_val + 1
    end_num = base_val + count
    seq.current_value = end_num

    await db.flush()

    # 4. Format codes with requested prefix and padding
    codes = [
        f"{prefix}{str(n).zfill(padding)}"
        for n in range(start_num, end_num + 1)
    ]
    return codes


async def allocate_material_code(
    db: AsyncSession,
    prefix: str = "MAT",
    padding: int = 3,
) -> str:
    """
    Convenience method to allocate a single atomic business code.
    """
    codes = await allocate_material_codes(
        db=db,
        count=1,
        prefix=prefix,
        padding=padding,
    )
    return codes[0]
