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
