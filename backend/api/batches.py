"""Upload CSV jobs and retrieve their durable status."""

import hashlib
import logging
import json
from datetime import datetime
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy import func, insert, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from backend.batch_csv import CSVUploadError, MAX_UPLOAD_BYTES, parse_csv
from backend.database import get_db
from backend.models import BatchJobRecord, BatchRowRecord

router = APIRouter(prefix="/api/v1/batch-jobs", tags=["Batch predictions"])
ARTIFACT_DIR = Path(__file__).resolve().parents[1] / "artifacts"


class BatchAccepted(BaseModel):
    job_id: UUID
    status: Literal["queued"]
    total_rows: int


class BatchStatus(BaseModel):
    job_id: UUID
    filename: str
    status: Literal["queued", "running", "completed", "failed"]
    model_version: str
    total_rows: int
    processed_rows: int
    succeeded_rows: int
    failed_rows: int
    pending_rows: int
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    error_message: str | None


@router.post("", response_model=BatchAccepted, status_code=202)
def upload_batch(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    filename = (file.filename or "upload.csv").replace("\\", "/")
    filename = filename.rsplit("/", 1)[-1]

    try:
        if (
            not filename
            or len(filename) > 255
            or not filename.lower().endswith(".csv")
            or any(ord(char) < 32 for char in filename)
        ):
            raise HTTPException(422, "Provide a valid .csv filename.")

        content = file.file.read(MAX_UPLOAD_BYTES + 1)
    finally:
        file.file.close()

    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "CSV exceeds the 5 MiB limit.")

    try:
        rows = parse_csv(content)
    except CSVUploadError as exc:
        raise HTTPException(422, str(exc)) from None

    try:
        model_bytes = (ARTIFACT_DIR / "churn_pipeline.joblib").read_bytes()
        metadata = json.loads(
            (ARTIFACT_DIR / "metrics.json").read_text(encoding="utf-8")
        )
        model_version = metadata["model_version"]
        if not isinstance(model_version, str) or not 1 <= len(model_version) <= 100:
            raise ValueError("Invalid model version.")
    except (OSError, ValueError, KeyError, TypeError):
        raise HTTPException(
            503, "Model artifacts are temporarily unavailable."
        ) from None

    job_id = uuid4()
    job = BatchJobRecord(
        job_id=job_id,
        filename=filename,
        status="queued",
        total_rows=len(rows),
        model_version=model_version,
        model_sha256=hashlib.sha256(model_bytes).hexdigest(),
    )

    try:
        db.add(job)
        db.flush()

        db.execute(
            insert(BatchRowRecord),
            [
                {
                    "job_id": job_id,
                    "row_number": number,
                    "input_data": row,
                    "status": "pending",
                }
                for number, row in enumerate(rows, start=1)
            ],
        )
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(
            503, "Batch could not be saved. Please try again later."
        ) from None

    # Dispatch only after the database commit succeeds.
    # If publishing fails, retain the durable queued job for recovery.
    try:
        from backend.tasks import process_batch

        process_batch.apply_async(args=[str(job_id)], retry=False)
    except Exception:
        logging.getLogger(__name__).exception(
            "Batch %s was saved but could not be dispatched.", job_id
        )

    return BatchAccepted(
        job_id=job_id,
        status="queued",
        total_rows=len(rows),
    )


@router.get("/{job_id}", response_model=BatchStatus)
def get_batch_status(
    job_id: UUID,
    db: Session = Depends(get_db),
):
    # One query gives a consistent snapshot of the job and row counts.
    statement = (
        select(
            BatchJobRecord,
            func.count(BatchRowRecord.row_number).filter(
                BatchRowRecord.status == "succeeded"
            ),
            func.count(BatchRowRecord.row_number).filter(
                BatchRowRecord.status == "failed"
            ),
            func.count(BatchRowRecord.row_number).filter(
                BatchRowRecord.status == "pending"
            ),
        )
        .outerjoin(
            BatchRowRecord,
            BatchRowRecord.job_id == BatchJobRecord.job_id,
        )
        .where(BatchJobRecord.job_id == job_id)
        .group_by(BatchJobRecord.job_id)
    )

    try:
        result = db.execute(statement).one_or_none()
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(
            503, "Batch status is temporarily unavailable."
        ) from None

    if result is None:
        raise HTTPException(404, "Batch job not found.")

    job, succeeded, failed, pending = result

    return BatchStatus(
        job_id=job.job_id,
        filename=job.filename,
        status=job.status,
        model_version=job.model_version,
        total_rows=job.total_rows,
        processed_rows=succeeded + failed,
        succeeded_rows=succeeded,
        failed_rows=failed,
        pending_rows=pending,
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
        error_message=job.error_message,
    )
