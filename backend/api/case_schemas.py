"""Validation and response contracts for retention cases."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

CaseStatus = Literal["open", "in_progress", "resolved"]
CasePriority = Literal["low", "medium", "high"]


class CaseCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    source_prediction_id: UUID
    title: str = Field(min_length=1, max_length=200)
    priority: CasePriority = "medium"


class CaseUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    expected_version: int = Field(ge=1, strict=True)
    title: str | None = Field(default=None, min_length=1, max_length=200)
    status: CaseStatus | None = None
    priority: CasePriority | None = None

    @model_validator(mode="after")
    def validate_changes(self):
        changes = self.model_fields_set - {"expected_version"}
        if not changes:
            raise ValueError("Provide at least one field to update.")
        if any(getattr(self, name) is None for name in changes):
            raise ValueError("Updated fields cannot be null.")
        return self


class CaseResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    case_id: UUID
    customer_id: str
    source_prediction_id: UUID
    title: str
    status: CaseStatus
    priority: CasePriority
    created_at: datetime
    updated_at: datetime
    resolved_at: datetime | None
    version: int


class CasePage(BaseModel):
    items: list[CaseResponse]
    limit: int
    offset: int
    has_more: bool


class NoteCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    expected_version: int = Field(ge=1, strict=True)
    body: str = Field(min_length=1, max_length=5000)


class NoteResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    note_id: UUID
    case_id: UUID
    body: str
    created_at: datetime


class NoteCreated(BaseModel):
    note: NoteResponse
    case: CaseResponse


class NotePage(BaseModel):
    items: list[NoteResponse]
    limit: int
    offset: int
    has_more: bool
