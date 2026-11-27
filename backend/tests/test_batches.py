"""Batch API and processing tests with database rollback."""

import csv
import io
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

import backend.api.batches as batches_api
import backend.batch_worker as worker
from backend.api.main import app
from backend.database import engine, get_db
from backend.models import BatchJobRecord, BatchRowRecord, PredictionRecord
from backend.tasks import process_batch
from backend.tests.test_api import customer


@pytest.fixture
def batch_env(monkeypatch):
    previous_overrides = app.dependency_overrides.copy()

    with engine.connect() as connection:
        transaction = connection.begin()
        sessions = sessionmaker(
            bind=connection,
            join_transaction_mode="create_savepoint",
            expire_on_commit=False,
        )

        def override_get_db():
            with sessions() as session:
                yield session

        publisher = Mock()
        monkeypatch.setattr(process_batch, "apply_async", publisher)
        monkeypatch.setattr(worker, "SessionLocal", sessions)
        app.dependency_overrides[get_db] = override_get_db
        from backend.api.auth import require_access
        app.dependency_overrides[require_access] = lambda: None

        try:
            yield sessions, publisher
        finally:
            app.dependency_overrides.clear()
            app.dependency_overrides.update(previous_overrides)
            transaction.rollback()


@pytest.fixture
def client(batch_env):
    with TestClient(app) as test_client:
        yield test_client


def upload(client, rows):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)

    return client.post(
        "/api/v1/batch-jobs",
        files={
            "file": (
                "test.csv",
                stream.getvalue().encode("utf-8"),
                "text/csv",
            )
        },
    )


def count_records(sessions, model):
    with sessions() as db:
        return db.scalar(select(func.count()).select_from(model))


def test_upload_saves_job_rows_and_dispatches(client, customer, batch_env):
    sessions, publisher = batch_env
    response = upload(client, [customer, customer])

    assert response.status_code == 202
    accepted = response.json()
    job_id = UUID(accepted["job_id"])

    publisher.assert_called_once_with(args=[str(job_id)], retry=False)

    with sessions() as db:
        job = db.get(BatchJobRecord, job_id)
        rows = db.scalars(
            select(BatchRowRecord)
            .where(BatchRowRecord.job_id == job_id)
            .order_by(BatchRowRecord.row_number)
        ).all()

        assert job.status == "queued"
        assert job.total_rows == 2
        assert len(job.model_sha256) == 64
        assert [row.row_number for row in rows] == [1, 2]
        assert all(row.status == "pending" for row in rows)

    status = client.get(f"/api/v1/batch-jobs/{job_id}").json()
    assert status["pending_rows"] == 2
    assert status["processed_rows"] == 0


def test_bad_csv_creates_no_job(client, batch_env):
    sessions, publisher = batch_env
    before = count_records(sessions, BatchJobRecord)

    response = client.post(
        "/api/v1/batch-jobs",
        files={"file": ("bad.csv", b"tenure\n1\n", "text/csv")},
    )

    assert response.status_code == 422
    assert count_records(sessions, BatchJobRecord) == before
    publisher.assert_not_called()


def test_row_insert_failure_rolls_back_job(
    client, customer, batch_env, monkeypatch
):
    sessions, publisher = batch_env
    before = count_records(sessions, BatchJobRecord)

    def fail_insert(*args, **kwargs):
        raise SQLAlchemyError("Simulated insertion failure")

    monkeypatch.setattr(batches_api, "insert", fail_insert)
    response = upload(client, [customer])

    assert response.status_code == 503
    assert count_records(sessions, BatchJobRecord) == before
    publisher.assert_not_called()


def test_publish_failure_preserves_queued_job(client, customer, batch_env):
    sessions, publisher = batch_env
    publisher.side_effect = ConnectionError("Simulated broker outage")

    response = upload(client, [customer])

    assert response.status_code == 202
    job_id = UUID(response.json()["job_id"])

    with sessions() as db:
        assert db.get(BatchJobRecord, job_id).status == "queued"
        assert db.get(BatchRowRecord, (job_id, 1)).status == "pending"


def test_mixed_rows_match_single_prediction(client, customer, batch_env):
    sessions, _ = batch_env
    valid = dict(customer, customer_id=f"TEST-{uuid4().hex}")
    invalid = dict(valid, tenure="not-a-number")

    response = upload(client, [valid, invalid])
    assert response.status_code == 202
    job_id = UUID(response.json()["job_id"])

    assert worker.run_batch(job_id)["status"] == "completed"

    status_response = client.get(f"/api/v1/batch-jobs/{job_id}")
    assert status_response.status_code == 200
    status = status_response.json()
    assert status["succeeded_rows"] == 1
    assert status["failed_rows"] == 1
    assert status["pending_rows"] == 0
    assert status["processed_rows"] == 2

    single_response = client.post("/api/v1/predictions", json=valid)
    assert single_response.status_code == 200
    single = single_response.json()

    with sessions() as db:
        successful = db.get(BatchRowRecord, (job_id, 1))
        failed = db.get(BatchRowRecord, (job_id, 2))
        prediction = db.get(PredictionRecord, successful.prediction_id)

        assert prediction.customer_id == valid["customer_id"]
        assert prediction.churn_probability == pytest.approx(
            single["churn_probability"]
        )
        assert prediction.prediction == single["prediction"]
        assert prediction.risk_level == single["risk_level"]
        assert "customer_id" not in prediction.input_data
        assert failed.prediction_id is None
        assert "tenure" in failed.error_message


def test_repeat_processing_creates_no_extra_predictions(
    client, customer, batch_env, monkeypatch
):
    sessions, _ = batch_env
    # Exercise multiple transactions, including an exactly full final group.
    monkeypatch.setattr(worker, "CHUNK_SIZE", 1)
    before = count_records(sessions, PredictionRecord)

    response = upload(client, [customer, customer])
    assert response.status_code == 202
    job_id = UUID(response.json()["job_id"])

    assert worker.run_batch(job_id)["status"] == "completed"
    assert count_records(sessions, PredictionRecord) == before + 2

    with sessions() as db:
        original_ids = list(db.scalars(
            select(BatchRowRecord.prediction_id)
            .where(BatchRowRecord.job_id == job_id)
            .order_by(BatchRowRecord.row_number)
        ))

    assert worker.run_batch(job_id)["status"] == "completed"
    assert count_records(sessions, PredictionRecord) == before + 2

    with sessions() as db:
        repeated_ids = list(db.scalars(
            select(BatchRowRecord.prediction_id)
            .where(BatchRowRecord.job_id == job_id)
            .order_by(BatchRowRecord.row_number)
        ))

    assert repeated_ids == original_ids


def test_model_mismatch_fails_without_predictions(
    client, customer, batch_env
):
    sessions, _ = batch_env
    before = count_records(sessions, PredictionRecord)

    response = upload(client, [customer])
    assert response.status_code == 202
    job_id = UUID(response.json()["job_id"])

    with sessions.begin() as db:
        db.get(BatchJobRecord, job_id).model_sha256 = "0" * 64

    assert worker.run_batch(job_id)["status"] == "failed"
    assert count_records(sessions, PredictionRecord) == before

    status = client.get(f"/api/v1/batch-jobs/{job_id}").json()
    assert status["status"] == "failed"
    assert status["pending_rows"] == 1
    assert "changed" in status["error_message"]


def test_unknown_batch_returns_404(client):
    response = client.get(f"/api/v1/batch-jobs/{uuid4()}")
    assert response.status_code == 404


def test_invalid_batch_id_returns_422(client):
    response = client.get("/api/v1/batch-jobs/not-a-uuid")
    assert response.status_code == 422


@pytest.mark.parametrize("previous_status", ["queued", "running"])
def test_recovery_resubmits_inactive_job(
    client, customer, batch_env, monkeypatch, previous_status
):
    from datetime import datetime, timedelta, timezone
    import backend.recover_batches as recovery

    sessions, publisher = batch_env
    monkeypatch.setattr(recovery, "SessionLocal", sessions)

    response = upload(client, [customer])
    assert response.status_code == 202
    job_id = UUID(response.json()["job_id"])

    old = datetime.now(timezone.utc) - timedelta(minutes=5)
    with sessions.begin() as db:
        job = db.get(BatchJobRecord, job_id)
        job.status = previous_status
        job.created_at = old
        job.heartbeat_at = old if previous_status == "running" else None

    publisher.reset_mock()
    report = recovery.recover_batches(job_id=job_id)

    assert report["submitted"] == [str(job_id)]
    publisher.assert_called_once_with(args=[str(job_id)], retry=False)

    # Execute directly; publication remains mocked during automated tests.
    assert worker.run_batch(job_id)["status"] == "completed"
    status = client.get(f"/api/v1/batch-jobs/{job_id}").json()
    assert status["succeeded_rows"] == 1


@pytest.mark.parametrize(
    ("job_status", "recent"),
    [
        ("queued", True),
        ("running", True),
        ("completed", False),
        ("failed", False),
    ],
)
def test_recovery_skips_recent_or_terminal_jobs(
    client, customer, batch_env, monkeypatch, job_status, recent
):
    from datetime import datetime, timedelta, timezone
    import backend.recover_batches as recovery

    sessions, publisher = batch_env
    monkeypatch.setattr(recovery, "SessionLocal", sessions)

    response = upload(client, [customer])
    assert response.status_code == 202
    job_id = UUID(response.json()["job_id"])

    timestamp = datetime.now(timezone.utc)
    if not recent:
        timestamp -= timedelta(minutes=5)

    with sessions.begin() as db:
        job = db.get(BatchJobRecord, job_id)
        job.status = job_status
        job.created_at = timestamp
        job.heartbeat_at = timestamp

    publisher.reset_mock()
    report = recovery.recover_batches(job_id=job_id)

    assert report["submitted"] == []
    publisher.assert_not_called()


def test_recovery_publish_failure_can_be_retried(
    client, customer, batch_env, monkeypatch
):
    from datetime import datetime, timedelta, timezone
    import backend.recover_batches as recovery

    sessions, publisher = batch_env
    monkeypatch.setattr(recovery, "SessionLocal", sessions)

    response = upload(client, [customer])
    assert response.status_code == 202
    job_id = UUID(response.json()["job_id"])

    with sessions.begin() as db:
        db.get(BatchJobRecord, job_id).created_at = (
            datetime.now(timezone.utc) - timedelta(minutes=5)
        )

    publisher.side_effect = ConnectionError("Simulated broker outage")
    report = recovery.recover_batches(job_id=job_id)
    assert report["publish_failed"] == [str(job_id)]

    with sessions() as db:
        assert db.get(BatchJobRecord, job_id).status == "queued"
        assert db.get(BatchRowRecord, (job_id, 1)).status == "pending"

    publisher.side_effect = None
    report = recovery.recover_batches(job_id=job_id)
    assert report["submitted"] == [str(job_id)]


def test_batch_rows_pagination_filtering_and_errors(client, customer):
    invalid = dict(customer, tenure="not-a-number")
    response = upload(client, [customer, invalid, customer])
    assert response.status_code == 202
    job_id = UUID(response.json()["job_id"])
    url = f"/api/v1/batch-jobs/{job_id}/rows"

    pending_response = client.get(url, params={"status": "pending"})
    assert pending_response.status_code == 200
    pending = pending_response.json()
    assert len(pending["items"]) == 3
    assert all(item["prediction"] is None for item in pending["items"])

    assert worker.run_batch(job_id)["status"] == "completed"

    first_response = client.get(url, params={"limit": 2})
    assert first_response.status_code == 200
    first = first_response.json()

    assert [item["row_number"] for item in first["items"]] == [1, 2]
    assert first["has_more"] is True
    assert first["items"][0]["status"] == "succeeded"
    assert first["items"][0]["prediction"]["prediction_id"]
    assert first["items"][0]["error_message"] is None
    assert first["items"][1]["status"] == "failed"
    assert first["items"][1]["prediction"] is None
    assert "tenure" in first["items"][1]["error_message"]

    second = client.get(url, params={"limit": 2, "offset": 2}).json()
    assert [item["row_number"] for item in second["items"]] == [3]
    assert second["has_more"] is False

    failed = client.get(url, params={"status": "failed"}).json()
    assert [item["row_number"] for item in failed["items"]] == [2]

    successful = client.get(url, params={"status": "succeeded"}).json()
    assert [item["row_number"] for item in successful["items"]] == [1, 3]

    pending = client.get(url, params={"status": "pending"}).json()
    assert pending["items"] == []

    beyond = client.get(url, params={"offset": 100}).json()
    assert beyond["items"] == []
    assert beyond["has_more"] is False


def test_batch_rows_do_not_include_other_jobs(client, customer):
    first = upload(client, [customer]).json()["job_id"]
    second = upload(client, [customer, customer]).json()["job_id"]

    first_rows = client.get(f"/api/v1/batch-jobs/{first}/rows").json()
    second_rows = client.get(f"/api/v1/batch-jobs/{second}/rows").json()

    assert len(first_rows["items"]) == 1
    assert len(second_rows["items"]) == 2


@pytest.mark.parametrize("params", [
    {"limit": 0},
    {"limit": 101},
    {"offset": -1},
    {"status": "unknown"},
])
def test_invalid_batch_rows_query(client, params):
    response = client.get(
        f"/api/v1/batch-jobs/{uuid4()}/rows",
        params=params,
    )
    assert response.status_code == 422


def test_unknown_batch_rows_returns_404(client):
    response = client.get(f"/api/v1/batch-jobs/{uuid4()}/rows")
    assert response.status_code == 404


def test_invalid_batch_rows_id_returns_422(client):
    response = client.get("/api/v1/batch-jobs/not-a-uuid/rows")
    assert response.status_code == 422


def test_csv_export_contains_predictions_and_errors(client, customer):
    invalid = dict(customer, tenure="not-a-number")
    response = upload(client, [customer, invalid])
    assert response.status_code == 202
    job_id = UUID(response.json()["job_id"])

    worker.run_batch(job_id)
    exported = client.get(f"/api/v1/batch-jobs/{job_id}/results.csv")

    assert exported.status_code == 200
    assert exported.headers["content-type"].startswith("text/csv")
    assert "attachment" in exported.headers["content-disposition"]
    assert exported.headers["cache-control"] == "no-store"

    rows = list(csv.DictReader(
        io.StringIO(exported.content.decode("utf-8-sig"))
    ))
    assert len(rows) == 2
    assert [row["row_number"] for row in rows] == ["1", "2"]
    assert rows[0]["row_status"] == "succeeded"
    assert rows[0]["prediction_id"]
    assert 0 <= float(rows[0]["churn_probability"]) <= 1
    assert rows[0]["error_message"] == ""
    assert rows[1]["row_status"] == "failed"
    assert rows[1]["prediction_id"] == ""
    assert "tenure" in rows[1]["error_message"]


def test_csv_export_rejects_unfinished_job(client, customer):
    response = upload(client, [customer])
    job_id = response.json()["job_id"]

    exported = client.get(f"/api/v1/batch-jobs/{job_id}/results.csv")
    assert exported.status_code == 409


def test_csv_export_unknown_job_returns_404(client):
    response = client.get(
        f"/api/v1/batch-jobs/{uuid4()}/results.csv"
    )
    assert response.status_code == 404


def test_csv_export_neutralizes_uploaded_formula(client, customer):
    invalid = dict(customer, customer_id="=1+1")
    response = upload(client, [invalid])
    assert response.status_code == 202
    job_id = UUID(response.json()["job_id"])

    worker.run_batch(job_id)
    exported = client.get(f"/api/v1/batch-jobs/{job_id}/results.csv")
    assert exported.status_code == 200

    rows = list(csv.DictReader(
        io.StringIO(exported.content.decode("utf-8-sig"))
    ))
    assert rows[0]["row_status"] == "failed"
    assert rows[0]["customer_id"] == "'=1+1"


def test_csv_export_failed_job_includes_pending_rows(
    client, customer, batch_env
):
    sessions, _ = batch_env
    response = upload(client, [customer])
    job_id = UUID(response.json()["job_id"])

    with sessions.begin() as db:
        db.get(BatchJobRecord, job_id).model_sha256 = "0" * 64

    assert worker.run_batch(job_id)["status"] == "failed"
    exported = client.get(f"/api/v1/batch-jobs/{job_id}/results.csv")
    assert exported.status_code == 200

    rows = list(csv.DictReader(
        io.StringIO(exported.content.decode("utf-8-sig"))
    ))
    assert rows[0]["row_status"] == "pending"
    assert rows[0]["prediction_id"] == ""
