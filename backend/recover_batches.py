"""Resubmit inactive batch jobs without resetting completed rows."""

import argparse
import json
import logging
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import func, select

from backend.database import SessionLocal
from backend.models import BatchJobRecord
from backend.tasks import process_batch

logger = logging.getLogger(__name__)


def recover_batches(
    *,
    job_id: UUID | None = None,
    stale_after_seconds: int = 120,
    limit: int = 20,
) -> dict:
    if stale_after_seconds < 30:
        raise ValueError("The inactivity threshold must be at least 30 seconds.")
    if not 1 <= limit <= 100:
        raise ValueError("Limit must be between 1 and 100.")

    cutoff = datetime.now(timezone.utc) - timedelta(
        seconds=stale_after_seconds
    )

    eligible = (
        BatchJobRecord.status.in_(("queued", "running")),
        func.coalesce(
            BatchJobRecord.heartbeat_at,
            BatchJobRecord.created_at,
        ) < cutoff,
    )

    statement = (
        select(BatchJobRecord.job_id)
        .where(*eligible)
        .order_by(BatchJobRecord.created_at, BatchJobRecord.job_id)
        .limit(limit)
    )
    if job_id is not None:
        statement = statement.where(BatchJobRecord.job_id == job_id)

    with SessionLocal() as db:
        candidates = list(db.scalars(statement))

    report = {
        "submitted": [],
        "publish_failed": [],
        "skipped": [],
    }

    for candidate in candidates:
        # Lock and recheck each job separately so other jobs can keep working.
        with SessionLocal.begin() as db:
            job = db.scalar(
                select(BatchJobRecord)
                .where(
                    BatchJobRecord.job_id == candidate,
                    *eligible,
                )
                .with_for_update(skip_locked=True)
            )

            if job is None:
                report["skipped"].append(str(candidate))
                continue

            try:
                process_batch.apply_async(
                    args=[str(candidate)],
                    retry=False,
                )
            except Exception:
                logger.exception("Could not resubmit batch %s", candidate)
                report["publish_failed"].append(str(candidate))
            else:
                report["submitted"].append(str(candidate))

    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job-id", type=UUID)
    parser.add_argument("--stale-after-seconds", type=int, default=120)
    parser.add_argument("--limit", type=int, default=20)
    args = parser.parse_args()

    if args.stale_after_seconds < 30 or not 1 <= args.limit <= 100:
        parser.error("Use a threshold >= 30 seconds and a limit from 1 to 100.")

    report = recover_batches(
        job_id=args.job_id,
        stale_after_seconds=args.stale_after_seconds,
        limit=args.limit,
    )
    print(json.dumps(report, indent=2))

    if report["publish_failed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
