"""Retention cases, version-checked updates, and follow-up notes."""

from contextlib import contextmanager
from datetime import datetime, timezone
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from backend.api.case_schemas import (
    CaseCreate,
    CasePage,
    CasePriority,
    CaseResponse,
    CaseStatus,
    CaseUpdate,
    NoteCreate,
    NoteCreated,
    NotePage,
    NoteResponse,
)
from backend.database import get_db
from backend.models import (
    PredictionRecord,
    RetentionCaseRecord,
    RetentionNoteRecord,
)

router = APIRouter(prefix="/api/v1/cases", tags=["Retention cases"])


@contextmanager
def database_errors(db: Session):
    try:
        yield
    except StaleDataError:
        db.rollback()
        raise HTTPException(
            409, "This case changed. Reload it before saving."
        ) from None
    except IntegrityError as exc:
        db.rollback()
        diagnostic = getattr(exc.orig, "diag", None)
        constraint = getattr(diagnostic, "constraint_name", None)
        if constraint == "uq_retention_cases_active_customer":
            raise HTTPException(
                409, "This customer already has an active retention case."
            ) from None
        raise HTTPException(
            503, "The case operation could not be saved."
        ) from None
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(
            503, "Retention cases are temporarily unavailable."
        ) from None
    except HTTPException:
        db.rollback()
        raise


def require_case(db: Session, case_id: UUID):
    record = db.get(RetentionCaseRecord, case_id)
    if record is None:
        raise HTTPException(404, "Retention case not found.")
    return record


def check_version(record, expected_version: int):
    if record.version != expected_version:
        raise HTTPException(
            409, "This case changed. Reload it before saving."
        )


@router.post("", response_model=CaseResponse, status_code=201)
def create_case(payload: CaseCreate, db: Session = Depends(get_db)):
    with database_errors(db):
        prediction = db.get(PredictionRecord, payload.source_prediction_id)

        if prediction is None:
            raise HTTPException(404, "Source prediction not found.")
        if prediction.customer_id is None:
            raise HTTPException(
                422, "A case requires a prediction linked to a customer."
            )

        # Derive the customer from the prediction to prevent mismatched links.
        record = RetentionCaseRecord(
            case_id=uuid4(),
            customer_id=prediction.customer_id,
            source_prediction_id=prediction.prediction_id,
            title=payload.title,
            priority=payload.priority,
            status="open",
        )
        db.add(record)
        db.flush()
        result = CaseResponse.model_validate(record)
        db.commit()
        return result


@router.get("", response_model=CasePage)
def list_cases(
    status: CaseStatus | None = Query(default=None),
    priority: CasePriority | None = Query(default=None),
    customer_id: str | None = Query(
        default=None,
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*$",
    ),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    with database_errors(db):
        statement = select(RetentionCaseRecord)

        if status is not None:
            statement = statement.where(RetentionCaseRecord.status == status)
        if priority is not None:
            statement = statement.where(RetentionCaseRecord.priority == priority)
        if customer_id is not None:
            statement = statement.where(
                RetentionCaseRecord.customer_id == customer_id
            )

        records = db.scalars(
            statement
            .order_by(
                RetentionCaseRecord.created_at.desc(),
                RetentionCaseRecord.case_id.desc(),
            )
            .offset(offset)
            .limit(limit + 1)
        ).all()

        return CasePage(
            items=[CaseResponse.model_validate(row) for row in records[:limit]],
            limit=limit,
            offset=offset,
            has_more=len(records) > limit,
        )


@router.get("/{case_id}", response_model=CaseResponse)
def get_case(case_id: UUID, db: Session = Depends(get_db)):
    with database_errors(db):
        return CaseResponse.model_validate(require_case(db, case_id))


@router.patch("/{case_id}", response_model=CaseResponse)
def update_case(
    case_id: UUID,
    payload: CaseUpdate,
    db: Session = Depends(get_db),
):
    with database_errors(db):
        record = require_case(db, case_id)
        check_version(record, payload.expected_version)

        if record.status == "resolved":
            raise HTTPException(
                409, "Resolved cases cannot be edited. You can still add notes."
            )

        changes = payload.model_dump(
            exclude_unset=True,
            exclude={"expected_version"},
        )
        for name, value in changes.items():
            setattr(record, name, value)

        now = datetime.now(timezone.utc)
        record.updated_at = now
        record.resolved_at = now if record.status == "resolved" else None

        db.flush()
        result = CaseResponse.model_validate(record)
        db.commit()
        return result


@router.post("/{case_id}/notes", response_model=NoteCreated, status_code=201)
def add_note(
    case_id: UUID,
    payload: NoteCreate,
    db: Session = Depends(get_db),
):
    with database_errors(db):
        record = require_case(db, case_id)
        check_version(record, payload.expected_version)

        # Updating the case also checks/increments its version.
        record.updated_at = datetime.now(timezone.utc)
        record.version += 1

        note = RetentionNoteRecord(
            note_id=uuid4(),
            case_id=case_id,
            body=payload.body,
        )
        db.add(note)
        db.flush()

        result = NoteCreated(
            note=NoteResponse.model_validate(note),
            case=CaseResponse.model_validate(record),
        )
        db.commit()
        return result


@router.get("/{case_id}/notes", response_model=NotePage)
def list_notes(
    case_id: UUID,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    with database_errors(db):
        require_case(db, case_id)
        records = db.scalars(
            select(RetentionNoteRecord)
            .where(RetentionNoteRecord.case_id == case_id)
            .order_by(
                RetentionNoteRecord.created_at.desc(),
                RetentionNoteRecord.note_id.desc(),
            )
            .offset(offset)
            .limit(limit + 1)
        ).all()

        return NotePage(
            items=[NoteResponse.model_validate(row) for row in records[:limit]],
            limit=limit,
            offset=offset,
            has_more=len(records) > limit,
        )
