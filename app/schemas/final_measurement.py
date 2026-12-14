from pydantic import BaseModel, ConfigDict, field_validator, model_validator
from app.core.enums import MeasurementStatus
from decimal import Decimal, InvalidOperation

from typing import Any, Optional

# Match FinalMeasurement DB column definitions:
# - Area / rate / retention / totals: DECIMAL(18, 2) -> max 16 integer digits + 2 decimals
# - Quantities: DECIMAL(18, 3) in DB -> max 15 integer digits + max 2 decimals enforced on input
MAX_DECIMAL_18_2 = Decimal("9999999999999999.99")
MAX_QTY_2DP = Decimal("999999999999999.99")


def _parse_measurement_decimal(
    v: Any,
    *,
    field_label: str,
    max_value: Decimal,
    negative_msg: str,
) -> Optional[Decimal]:
    """Validate finite non-negative Decimal, max 2 decimal places, and max digit limit."""
    if v is None:
        return None
    if isinstance(v, bool):
        raise ValueError(f"{field_label} must be a valid number")
    try:
        d = v if isinstance(v, Decimal) else Decimal(str(v).strip())
    except (InvalidOperation, ValueError):
        raise ValueError(f"{field_label} must be a valid number")
    if not d.is_finite():
        raise ValueError(f"{field_label} must be a valid finite number")
    if d < Decimal("0"):
        raise ValueError(negative_msg)

    normalized = d.normalize()
    exp = normalized.as_tuple().exponent
    if d != Decimal("0") and isinstance(exp, int) and exp < -2:
        raise ValueError(f"{field_label} allows a maximum of 2 decimal places.")

    if d > max_value:
        raise ValueError(f"{field_label}: Value exceeds the maximum allowed limit.")

    return d


def _validate_computed_totals(
    final_area: Decimal,
    approved_rate: Decimal,
    extra_area: Decimal,
    extra_rate: Decimal,
) -> tuple[Decimal, Decimal]:
    """Compute total_area and total_amount and ensure both fit DECIMAL(18, 2)."""
    total_area = final_area + extra_area
    if total_area > MAX_DECIMAL_18_2:
        raise ValueError("total_area: Value exceeds the maximum allowed limit.")
    total_amount = final_area * approved_rate + extra_area * extra_rate
    if total_amount > MAX_DECIMAL_18_2:
        raise ValueError("total_amount: Value exceeds the maximum allowed limit.")
    return total_area, total_amount


class FinalMeasurementBase(BaseModel):
    project_id: int
    task_id: Optional[int] = None
    boq_item_id: Optional[int] = None

    final_area: Decimal
    approved_rate: Decimal

    extra_area: Decimal = Decimal("0")
    extra_rate: Decimal = Decimal("0")

    measured_qty: Decimal = Decimal("0")
    certified_qty: Decimal = Decimal("0")
    rejected_qty: Decimal = Decimal("0")
    retention_amount: Decimal = Decimal("0")
    status: str = "DRAFT"

    @field_validator("measured_qty", "certified_qty", "rejected_qty", mode="before")
    @classmethod
    def validate_non_negative_qty(cls, v: Any, info) -> Optional[Decimal]:
        return _parse_measurement_decimal(
            v,
            field_label=info.field_name,
            max_value=MAX_QTY_2DP,
            negative_msg="Quantities cannot be negative",
        )

    @field_validator(
        "final_area",
        "approved_rate",
        "extra_area",
        "extra_rate",
        "retention_amount",
        mode="before",
    )
    @classmethod
    def validate_non_negative_measurement_fields(cls, v: Any, info) -> Optional[Decimal]:
        return _parse_measurement_decimal(
            v,
            field_label=info.field_name,
            max_value=MAX_DECIMAL_18_2,
            negative_msg="Measurement and certification values cannot be negative",
        )

    @field_validator("status", mode="before")
    @classmethod
    def validate_initial_status(cls, v: Optional[str]) -> str:
        if v is None:
            return MeasurementStatus.DRAFT.value
        v_str = str(v).strip().upper()
        valid = [s.value for s in MeasurementStatus]
        if v_str not in valid:
            raise ValueError(f"Invalid status. Must be one of: {valid}")
        if v_str != MeasurementStatus.DRAFT.value:
            raise ValueError(
                f"Cannot set initial status to '{v}'. New measurements must start in 'DRAFT' status."
            )
        return MeasurementStatus.DRAFT.value


class FinalMeasurementCreate(FinalMeasurementBase):
    @model_validator(mode="after")
    def validate_retention_and_totals(self):
        _, subtotal = _validate_computed_totals(
            self.final_area,
            self.approved_rate,
            self.extra_area,
            self.extra_rate,
        )
        retention = Decimal(str(self.retention_amount or 0))
        if retention > subtotal:
            raise ValueError(
                f"Retention Amount ({retention:,.2f}) cannot exceed total subtotal amount ({subtotal:,.2f})"
            )
        return self


class FinalMeasurementUpdate(BaseModel):
    task_id: Optional[int] = None
    boq_item_id: Optional[int] = None
    final_area: Optional[Decimal] = None
    approved_rate: Optional[Decimal] = None
    extra_area: Optional[Decimal] = None
    extra_rate: Optional[Decimal] = None
    measured_qty: Optional[Decimal] = None
    certified_qty: Optional[Decimal] = None
    rejected_qty: Optional[Decimal] = None
    retention_amount: Optional[Decimal] = None
    status: Optional[str] = None

    @field_validator("measured_qty", "certified_qty", "rejected_qty", mode="before")
    @classmethod
    def validate_update_non_negative_qty(cls, v: Any, info) -> Optional[Decimal]:
        return _parse_measurement_decimal(
            v,
            field_label=info.field_name,
            max_value=MAX_QTY_2DP,
            negative_msg="Quantities cannot be negative",
        )

    @field_validator(
        "final_area",
        "approved_rate",
        "extra_area",
        "extra_rate",
        "retention_amount",
        mode="before",
    )
    @classmethod
    def validate_update_non_negative_measurement_fields(cls, v: Any, info) -> Optional[Decimal]:
        return _parse_measurement_decimal(
            v,
            field_label=info.field_name,
            max_value=MAX_DECIMAL_18_2,
            negative_msg="Measurement and certification values cannot be negative",
        )

    @field_validator("status", mode="before")
    @classmethod
    def reject_status_update(cls, v: Optional[str]) -> Optional[str]:
        if v is not None:
            raise ValueError(
                "Status cannot be modified via general measurement update. Use dedicated workflow endpoints."
            )
        return None


class FinalMeasurementOut(BaseModel):
    id: int
    project_id: int
    task_id: Optional[int]
    boq_item_id: Optional[int]

    final_area: float
    approved_rate: float

    extra_area: float
    extra_rate: float

    total_area: float
    total_amount: float

    measured_qty: float
    certified_qty: float
    rejected_qty: float
    retention_amount: float
    status: str

    model_config = ConfigDict(from_attributes=True)


class MeasurementDeleteOut(BaseModel):
    message: str = "Measurement deleted successfully"
