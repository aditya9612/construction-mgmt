from pydantic import BaseModel, ConfigDict, Field, field_validator
from typing import Optional


def _validate_approval_remarks(v: Optional[str]) -> Optional[str]:
    """Ensure approval remarks fit within the VARCHAR(255) database column."""
    if v is None:
        return None
    if len(v) > 255:
        raise ValueError("Remarks cannot exceed 255 characters")
    return v


class ApprovalCreate(BaseModel):
    entity_type: str
    entity_id: int = Field(..., gt=0, le=2147483647)
    remarks: Optional[str] = None

    @field_validator("entity_type")
    @classmethod
    def validate_entity_type(cls, v: str) -> str:
        cleaned = v.strip().lower()
        if not cleaned:
            raise ValueError("Entity type cannot be empty")
        if len(cleaned) > 50:
            raise ValueError("Entity type cannot exceed 50 characters")
        return cleaned

    @field_validator("remarks")
    @classmethod
    def validate_remarks(cls, v: Optional[str]) -> Optional[str]:
        return _validate_approval_remarks(v)


class ApprovalAction(BaseModel):
    remarks: Optional[str] = None

    @field_validator("remarks")
    @classmethod
    def validate_remarks(cls, v: Optional[str]) -> Optional[str]:
        return _validate_approval_remarks(v)


class ApprovalOut(BaseModel):
    id: int
    entity_type: str
    entity_id: int
    status: str
    requested_by: int
    requested_by_name: Optional[str] = None
    approved_by: Optional[int] = None
    approved_by_name: Optional[str] = None
    remarks: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)
