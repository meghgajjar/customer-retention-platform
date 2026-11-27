"""Integration tests for retention cases and follow-up notes."""

from uuid import uuid4

import pytest

from backend.tests.test_api import client, customer, isolated_db


def create_prediction(client, customer, customer_id=None):
    payload = dict(customer)
    payload["customer_id"] = customer_id or f"CASE-{uuid4().hex}"
    response = client.post("/api/v1/predictions", json=payload)
    assert response.status_code == 200
    return response.json()


def create_case(client, prediction, **changes):
    payload = {
        "source_prediction_id": prediction["prediction_id"],
        "title": "Contact customer about renewal",
        "priority": "high",
    }
    payload.update(changes)
    return client.post("/api/v1/cases", json=payload)


def test_create_and_retrieve_case(client, customer):
    prediction = create_prediction(client, customer)
    response = create_case(client, prediction)

    assert response.status_code == 201
    case = response.json()
    assert case["customer_id"] == prediction["customer_id"]
    assert case["source_prediction_id"] == prediction["prediction_id"]
    assert case["status"] == "open"
    assert case["priority"] == "high"
    assert case["version"] == 1
    assert case["resolved_at"] is None

    retrieved = client.get(f"/api/v1/cases/{case['case_id']}")
    assert retrieved.status_code == 200
    assert retrieved.json() == case


def test_duplicate_active_case_is_rejected(client, customer):
    prediction = create_prediction(client, customer)
    first = create_case(client, prediction)
    assert first.status_code == 201

    # A different prediction for the same customer must also be blocked.
    another = create_prediction(
        client, customer, customer_id=prediction["customer_id"]
    )
    duplicate = create_case(client, another)

    assert duplicate.status_code == 409
    assert "already has an active" in duplicate.json()["detail"]

    # The failed write must not damage the existing case.
    case_id = first.json()["case_id"]
    assert client.get(f"/api/v1/cases/{case_id}").status_code == 200


def test_case_requires_customer_link(client, customer):
    response = client.post("/api/v1/predictions", json=customer)
    assert response.status_code == 200

    result = create_case(client, response.json())
    assert result.status_code == 422
    assert "linked to a customer" in result.json()["detail"]


def test_unknown_source_prediction_returns_404(client):
    response = client.post(
        "/api/v1/cases",
        json={
            "source_prediction_id": str(uuid4()),
            "title": "Follow up",
        },
    )
    assert response.status_code == 404


def test_updates_increment_version_and_reject_stale_edits(client, customer):
    prediction = create_prediction(client, customer)
    case = create_case(client, prediction).json()
    url = f"/api/v1/cases/{case['case_id']}"

    changed = client.patch(
        url,
        json={
            "expected_version": case["version"],
            "status": "in_progress",
            "priority": "medium",
        },
    )
    assert changed.status_code == 200
    updated = changed.json()
    assert updated["status"] == "in_progress"
    assert updated["priority"] == "medium"
    assert updated["version"] == case["version"] + 1

    stale = client.patch(
        url,
        json={
            "expected_version": case["version"],
            "title": "This outdated edit must not be saved",
        },
    )
    assert stale.status_code == 409

    current = client.get(url).json()
    assert current["title"] == case["title"]
    assert current["version"] == updated["version"]


def test_notes_are_saved_and_stale_notes_are_rejected(client, customer):
    prediction = create_prediction(client, customer)
    case = create_case(client, prediction).json()
    url = f"/api/v1/cases/{case['case_id']}/notes"

    response = client.post(
        url,
        json={
            "expected_version": case["version"],
            "body": "  Called customer; requested a follow-up tomorrow.  ",
        },
    )
    assert response.status_code == 201
    created = response.json()
    assert created["note"]["body"] == (
        "Called customer; requested a follow-up tomorrow."
    )
    assert created["case"]["version"] == case["version"] + 1

    stale = client.post(
        url,
        json={
            "expected_version": case["version"],
            "body": "Outdated note submission",
        },
    )
    assert stale.status_code == 409

    notes = client.get(url).json()
    assert len(notes["items"]) == 1
    assert notes["items"][0]["note_id"] == created["note"]["note_id"]


def test_resolution_allows_new_case_and_preserves_old_case(client, customer):
    prediction = create_prediction(client, customer)
    case = create_case(client, prediction).json()
    url = f"/api/v1/cases/{case['case_id']}"

    response = client.patch(
        url,
        json={
            "expected_version": case["version"],
            "status": "resolved",
        },
    )
    assert response.status_code == 200
    resolved = response.json()
    assert resolved["resolved_at"] is not None

    rejected = client.patch(
        url,
        json={
            "expected_version": resolved["version"],
            "status": "open",
        },
    )
    assert rejected.status_code == 409

    # Notes remain available after resolution.
    note = client.post(
        f"{url}/notes",
        json={
            "expected_version": resolved["version"],
            "body": "Follow-up finished; no retention outcome was measured.",
        },
    )
    assert note.status_code == 201

    new_case = create_case(client, prediction)
    assert new_case.status_code == 201
    assert new_case.json()["case_id"] != case["case_id"]
    assert client.get(url).json()["status"] == "resolved"


def test_case_filters_and_pagination(client, customer):
    prediction = create_prediction(client, customer)
    first = create_case(client, prediction).json()

    resolved = client.patch(
        f"/api/v1/cases/{first['case_id']}",
        json={"expected_version": first["version"], "status": "resolved"},
    )
    assert resolved.status_code == 200

    second = create_case(client, prediction, priority="low").json()
    params = {"customer_id": prediction["customer_id"], "limit": 1}

    first_page = client.get("/api/v1/cases", params=params).json()
    assert len(first_page["items"]) == 1
    assert first_page["has_more"] is True

    second_page = client.get(
        "/api/v1/cases", params={**params, "offset": 1}
    ).json()
    assert len(second_page["items"]) == 1
    assert second_page["has_more"] is False
    assert {
        first_page["items"][0]["case_id"],
        second_page["items"][0]["case_id"],
    } == {first["case_id"], second["case_id"]}

    filtered = client.get(
        "/api/v1/cases",
        params={
            "customer_id": prediction["customer_id"],
            "status": "open",
            "priority": "low",
        },
    ).json()
    assert [item["case_id"] for item in filtered["items"]] == [second["case_id"]]


@pytest.mark.parametrize("changes", [
    {"title": "   "},
    {"title": "x" * 201},
    {"priority": "urgent"},
    {"customer_id": "must-not-be-client-controlled"},
])
def test_invalid_case_creation_is_rejected(client, customer, changes):
    prediction = create_prediction(client, customer)
    response = create_case(client, prediction, **changes)
    assert response.status_code == 422


@pytest.mark.parametrize("payload", [
    {"expected_version": 1},
    {"expected_version": True, "status": "in_progress"},
    {"expected_version": 1, "title": None},
    {"expected_version": 1, "status": "unknown"},
])
def test_invalid_case_update_is_rejected(client, customer, payload):
    prediction = create_prediction(client, customer)
    case = create_case(client, prediction).json()

    response = client.patch(
        f"/api/v1/cases/{case['case_id']}",
        json=payload,
    )
    assert response.status_code == 422


@pytest.mark.parametrize("body", ["   ", "x" * 5001])
def test_invalid_note_is_rejected(client, customer, body):
    prediction = create_prediction(client, customer)
    case = create_case(client, prediction).json()

    response = client.post(
        f"/api/v1/cases/{case['case_id']}/notes",
        json={"expected_version": case["version"], "body": body},
    )
    assert response.status_code == 422


def test_unknown_case_returns_404(client):
    assert client.get(f"/api/v1/cases/{uuid4()}").status_code == 404


def test_invalid_case_id_returns_422(client):
    assert client.get("/api/v1/cases/not-a-uuid").status_code == 422
