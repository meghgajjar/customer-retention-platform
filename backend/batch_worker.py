"""Process persisted CSV rows in transactional groups."""

import hashlib
import io
import json
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

import joblib
import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from backend.batch_csv import CSVRowError, validate_csv_row
from backend.database import SessionLocal
from backend.ml.risk import get_risk_level
from backend.models import (
    BatchJobRecord,
    BatchRowRecord,
    CustomerRecord,
    PredictionRecord,
)

ARTIFACT_DIR = Path(__file__).resolve().parent / "artifacts"
CHUNK_SIZE = 100


def locked_job(db, job_id):
    return db.scalar(
        select(BatchJobRecord)
        .where(BatchJobRecord.job_id == job_id)
        .with_for_update()
    )


def mark_failed(job_id: UUID, message: str):
    with SessionLocal.begin() as db:
        job = locked_job(db, job_id)
        if job is not None and job.status not in ("completed", "failed"):
            job.status = "failed"
            job.error_message = message[:1000]
            job.finished_at = datetime.now(timezone.utc)


def run_batch(job_id: UUID) -> dict:
    # Completed jobs return without loading the model or writing anything.
    with SessionLocal() as db:
        job = db.get(BatchJobRecord, job_id)
        if job is None:
            raise ValueError("Batch job not found.")
        if job.status in ("completed", "failed"):
            return {"job_id": str(job_id), "status": job.status}

    model_bytes = (ARTIFACT_DIR / "churn_pipeline.joblib").read_bytes()
    fingerprint = hashlib.sha256(model_bytes).hexdigest()
    metadata = json.loads(
        (ARTIFACT_DIR / "metrics.json").read_text(encoding="utf-8")
    )
    pipeline = joblib.load(io.BytesIO(model_bytes))

    while True:
        with SessionLocal.begin() as db:
            # Concurrent deliveries of this job must take turns.
            job = locked_job(db, job_id)

            if job is None:
                raise ValueError("Batch job not found.")

            if job.status in ("completed", "failed"):
                return {"job_id": str(job_id), "status": job.status}

            now = datetime.now(timezone.utc)

            if (
                job.model_sha256 != fingerprint
                or job.model_version != metadata["model_version"]
            ):
                job.status = "failed"
                job.error_message = (
                    "Model artifacts changed after upload. Upload a new job."
                )
                job.finished_at = now
                return {"job_id": str(job_id), "status": "failed"}

            job.status = "running"
            if job.started_at is None:
                job.started_at = now
            job.heartbeat_at = now

            rows = db.scalars(
                select(BatchRowRecord)
                .where(
                    BatchRowRecord.job_id == job_id,
                    BatchRowRecord.status == "pending",
                )
                .order_by(BatchRowRecord.row_number)
                .limit(CHUNK_SIZE)
            ).all()

            if not rows:
                job.status = "completed"
                job.finished_at = now
                return {"job_id": str(job_id), "status": "completed"}

            valid = []
            for row in rows:
                try:
                    customer = validate_csv_row(row.input_data)
                except CSVRowError as exc:
                    row.status = "failed"
                    row.error_message = str(exc)[:1000]
                else:
                    valid.append((row, customer))

            if valid:
                snapshots = [
                    customer.model_dump(
                        mode="json", exclude={"customer_id"}
                    )
                    for _, customer in valid
                ]

                model_inputs = []
                for snapshot in snapshots:
                    model_input = snapshot.copy()
                    if model_input["TotalCharges"] is None:
                        model_input["TotalCharges"] = np.nan
                    model_inputs.append(model_input)

                frame = pd.DataFrame(model_inputs)
                probabilities = pipeline.predict_proba(frame)[:, 1]
                labels = pipeline.predict(frame)

                customer_ids = sorted({
                    customer.customer_id
                    for _, customer in valid
                    if customer.customer_id is not None
                })
                if customer_ids:
                    db.execute(
                        insert(CustomerRecord)
                        .on_conflict_do_nothing(
                            index_elements=["customer_id"]
                        ),
                        [
                            {"customer_id": customer_id}
                            for customer_id in customer_ids
                        ],
                    )

                records = []
                for index, (_, customer) in enumerate(valid):
                    probability = float(probabilities[index])
                    records.append(
                        PredictionRecord(
                            prediction_id=uuid4(),
                            customer_id=customer.customer_id,
                            model_version=job.model_version,
                            created_at=datetime.now(timezone.utc),
                            input_data=snapshots[index],
                            churn_probability=probability,
                            prediction=int(labels[index]),
                            risk_level=get_risk_level(probability),
                        )
                    )

                db.add_all(records)
                # Insert predictions before linking their foreign keys.
                db.flush()

                for (row, _), record in zip(valid, records):
                    row.prediction_id = record.prediction_id
                    row.status = "succeeded"
                    row.error_message = None

            job.heartbeat_at = datetime.now(timezone.utc)

            if len(rows) < CHUNK_SIZE:
                job.status = "completed"
                job.finished_at = job.heartbeat_at

            # Exiting this block commits predictions and row outcomes together.
