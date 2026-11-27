"""Integration tests for prediction and request validation."""

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from backend.api.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def customer():
    return {
        "gender": "Female",
        "SeniorCitizen": 0,
        "Partner": "Yes",
        "Dependents": "No",
        "tenure": 1,
        "PhoneService": "No",
        "MultipleLines": "No phone service",
        "InternetService": "DSL",
        "OnlineSecurity": "No",
        "OnlineBackup": "Yes",
        "DeviceProtection": "No",
        "TechSupport": "No",
        "StreamingTV": "No",
        "StreamingMovies": "No",
        "Contract": "Month-to-month",
        "PaperlessBilling": "Yes",
        "PaymentMethod": "Electronic check",
        "MonthlyCharges": 29.85,
        "TotalCharges": 29.85,
    }


def test_api_prediction_matches_pipeline(client, customer):
    response = client.post("/api/v1/predictions", json=customer)

    assert response.status_code == 200
    result = response.json()

    frame = pd.DataFrame([customer])
    expected = app.state.pipeline.predict_proba(frame)[0, 1]

    assert result["churn_probability"] == pytest.approx(expected)
    assert result["prediction"] == int(
        app.state.pipeline.predict(frame)[0]
    )
    assert result["model_version"] == app.state.metadata["model_version"]

    from uuid import UUID
    from datetime import datetime

    UUID(result["prediction_id"])
    assert datetime.fromisoformat(result["created_at"]).tzinfo is not None


@pytest.mark.parametrize("omit_field", [True, False])
def test_missing_total_charges_uses_imputer(client, customer, omit_field):
    if omit_field:
        customer.pop("TotalCharges")
    else:
        customer["TotalCharges"] = None

    response = client.post("/api/v1/predictions", json=customer)

    assert response.status_code == 200

    expected_input = {**customer, "TotalCharges": np.nan}
    expected = app.state.pipeline.predict_proba(
        pd.DataFrame([expected_input])
    )[0, 1]

    assert response.json()["churn_probability"] == pytest.approx(expected)


def test_missing_required_field_is_rejected(client, customer):
    customer.pop("tenure")

    response = client.post("/api/v1/predictions", json=customer)

    assert response.status_code == 422
    assert any(
        error["loc"] == ["body", "tenure"]
        for error in response.json()["detail"]
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("MonthlyCharges", -1),
        ("tenure", 1.5),
        ("SeniorCitizen", True),
        ("Contract", "Unknown contract"),
        ("unexpected_field", "unexpected value"),
    ],
)
def test_invalid_field_is_rejected(client, customer, field, value):
    customer[field] = value

    response = client.post("/api/v1/predictions", json=customer)

    assert response.status_code == 422
    assert any(
        error["loc"] == ["body", field]
        for error in response.json()["detail"]
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"MultipleLines": "Yes"},
        {"PhoneService": "Yes"},
        {"InternetService": "No"},
        {"OnlineSecurity": "No internet service"},
    ],
)
def test_contradictory_services_are_rejected(client, customer, changes):
    customer.update(changes)

    response = client.post("/api/v1/predictions", json=customer)

    assert response.status_code == 422
    assert any(
        error["type"] == "value_error"
        for error in response.json()["detail"]
    )


@pytest.fixture(autouse=True)
def isolated_db():
    """Roll back all database changes made by each API test."""
    from sqlalchemy.orm import Session
    from backend.database import engine, get_db

    previous_overrides = app.dependency_overrides.copy()

    with engine.connect() as connection:
        transaction = connection.begin()
        session = Session(
            bind=connection,
            join_transaction_mode="create_savepoint",
            expire_on_commit=False,
        )

        def override_get_db():
            yield session

        app.dependency_overrides[get_db] = override_get_db
        from backend.api.auth import require_access
        app.dependency_overrides[require_access] = lambda: None

        try:
            yield session
        finally:
            app.dependency_overrides.clear()
            app.dependency_overrides.update(previous_overrides)
            session.close()
            transaction.rollback()


def test_prediction_is_saved_and_retrievable(
    client, customer, isolated_db
):
    from uuid import UUID
    from backend.models import PredictionRecord

    response = client.post("/api/v1/predictions", json=customer)
    assert response.status_code == 200
    created = response.json()

    prediction_id = UUID(created["prediction_id"])

    # Check the database row and original customer inputs.
    isolated_db.expire_all()
    record = isolated_db.get(PredictionRecord, prediction_id)

    assert record is not None
    assert record.input_data == customer
    assert record.churn_probability == pytest.approx(
        created["churn_probability"]
    )

    # Check the retrieval endpoint returns the stored result.
    retrieved = client.get(
        f"/api/v1/predictions/{prediction_id}"
    )

    assert retrieved.status_code == 200
    assert retrieved.json() == created


def test_unknown_prediction_returns_404(client):
    from uuid import uuid4

    response = client.get(
        f"/api/v1/predictions/{uuid4()}"
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Prediction not found."


def test_invalid_prediction_id_returns_422(client):
    response = client.get(
        "/api/v1/predictions/not-a-uuid"
    )

    assert response.status_code == 422


@pytest.fixture
def history_records(isolated_db):
    """Create predictable records inside the rollback-only transaction."""
    from datetime import datetime, timezone
    from uuid import UUID
    from backend.models import PredictionRecord

    records = []

    for number, probability, risk in [
        (1, 0.2, "Low Risk"),
        (2, 0.5, "Medium Risk"),
        (3, 0.8, "High Risk"),
    ]:
        record = PredictionRecord(
            prediction_id=UUID(int=number),
            model_version="test-history",
            created_at=datetime(2100, 1, 1, tzinfo=timezone.utc),
            input_data={"test_record": True},
            churn_probability=probability,
            prediction=int(probability >= 0.5),
            risk_level=risk,
        )
        isolated_db.add(record)
        records.append(record)

    isolated_db.flush()
    return records


def test_history_pagination_and_order(client, history_records):
    response = client.get(
        "/api/v1/predictions",
        params={"limit": 2, "offset": 0},
    )

    assert response.status_code == 200
    page = response.json()

    # Equal timestamps are ordered by prediction ID descending.
    assert [item["prediction_id"] for item in page["items"]] == [
        str(history_records[2].prediction_id),
        str(history_records[1].prediction_id),
    ]
    assert page["limit"] == 2
    assert page["offset"] == 0
    assert page["has_more"] is True

    next_response = client.get(
        "/api/v1/predictions",
        params={"limit": 1, "offset": 2},
    )

    assert next_response.status_code == 200
    assert next_response.json()["items"][0]["prediction_id"] == str(
        history_records[0].prediction_id
    )


def test_history_risk_filter(client, history_records):
    response = client.get(
        "/api/v1/predictions",
        params={"risk_level": "High Risk"},
    )

    assert response.status_code == 200
    items = response.json()["items"]

    assert items
    assert items[0]["prediction_id"] == str(
        history_records[2].prediction_id
    )
    assert all(item["risk_level"] == "High Risk" for item in items)


@pytest.mark.parametrize(
    "params",
    [
        {"limit": 0},
        {"limit": 101},
        {"offset": -1},
        {"risk_level": "Unknown Risk"},
    ],
)
def test_invalid_history_query_is_rejected(client, params):
    response = client.get("/api/v1/predictions", params=params)
    assert response.status_code == 422


def test_history_offset_beyond_results(client, isolated_db):
    from sqlalchemy import func, select
    from backend.models import PredictionRecord

    count = isolated_db.scalar(
        select(func.count()).select_from(PredictionRecord)
    )

    response = client.get(
        "/api/v1/predictions",
        params={"offset": count + 10},
    )

    assert response.status_code == 200
    assert response.json()["items"] == []
    assert response.json()["has_more"] is False


def test_repeated_predictions_reuse_customer(client, customer, isolated_db):
    from uuid import UUID, uuid4
    from sqlalchemy import func, select
    from backend.models import CustomerRecord, PredictionRecord

    customer_id = f"TEST-{uuid4().hex}"
    payload = {**customer, "customer_id": customer_id}

    first = client.post("/api/v1/predictions", json=payload)
    second = client.post("/api/v1/predictions", json=payload)

    assert first.status_code == 200
    assert second.status_code == 200

    first_data = first.json()
    second_data = second.json()

    assert first_data["customer_id"] == customer_id
    assert second_data["customer_id"] == customer_id
    assert first_data["prediction_id"] != second_data["prediction_id"]

    customer_count = isolated_db.scalar(
        select(func.count()).select_from(CustomerRecord).where(
            CustomerRecord.customer_id == customer_id
        )
    )
    prediction_count = isolated_db.scalar(
        select(func.count()).select_from(PredictionRecord).where(
            PredictionRecord.customer_id == customer_id
        )
    )

    assert customer_count == 1
    assert prediction_count == 2

    saved = isolated_db.get(
        PredictionRecord, UUID(first_data["prediction_id"])
    )
    assert saved.input_data == customer

    expected = app.state.pipeline.predict_proba(
        pd.DataFrame([customer])
    )[0, 1]
    assert first_data["churn_probability"] == pytest.approx(expected)


def test_customer_history_excludes_other_customers(client, customer):
    from uuid import uuid4

    customer_a = f"TEST-A-{uuid4().hex}"
    customer_b = f"TEST-B-{uuid4().hex}"
    expected_ids = set()

    for customer_id in [customer_a, customer_a, customer_b]:
        response = client.post(
            "/api/v1/predictions",
            json={**customer, "customer_id": customer_id},
        )
        assert response.status_code == 200

        if customer_id == customer_a:
            expected_ids.add(response.json()["prediction_id"])

    history = client.get(
        "/api/v1/predictions",
        params={"customer_id": customer_a},
    )

    assert history.status_code == 200
    page = history.json()

    assert {item["prediction_id"] for item in page["items"]} == expected_ids
    assert all(item["customer_id"] == customer_a for item in page["items"])
    assert page["has_more"] is False

    missing = client.get(
        "/api/v1/predictions",
        params={"customer_id": f"UNKNOWN-{uuid4().hex}"},
    )
    assert missing.status_code == 200
    assert missing.json()["items"] == []


@pytest.mark.parametrize("customer_id", ["", "bad/id", "x" * 65])
def test_invalid_customer_id_is_rejected(client, customer, customer_id):
    response = client.post(
        "/api/v1/predictions",
        json={**customer, "customer_id": customer_id},
    )

    assert response.status_code == 422
    assert any(
        error["loc"] == ["body", "customer_id"]
        for error in response.json()["detail"]
    )
