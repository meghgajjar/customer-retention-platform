import logging
import os
from uuid import UUID

from sqlalchemy.exc import SQLAlchemyError

from backend.batch_worker import mark_failed, run_batch
from backend.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="backend.tasks.worker_check")
def worker_check():
    return {
        "status": "ok",
        "worker_pid": os.getpid(),
    }


@celery_app.task(name="backend.tasks.process_batch")
def process_batch(job_id: str):
    parsed_id = UUID(job_id)

    try:
        return run_batch(parsed_id)
    except SQLAlchemyError:
        # Committed groups remain saved. Resubmitting can resume pending rows.
        logger.exception("Database error processing batch %s", job_id)
        raise RuntimeError(
            "Database operation failed. This job can be resubmitted."
        ) from None
    except Exception:
        logger.exception("Processing failed for batch %s", job_id)
        try:
            mark_failed(
                parsed_id,
                "Batch processing failed. Check the worker logs.",
            )
        except SQLAlchemyError:
            logger.exception("Could not record failure for batch %s", job_id)
        raise RuntimeError("Batch processing failed.") from None
