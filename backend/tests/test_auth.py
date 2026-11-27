"""Real authentication and role checks with isolated database records."""

from datetime import datetime, timedelta, timezone
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from redis.exceptions import RedisError
from sqlalchemy.orm import Session

import backend.api.auth as auth
from backend.api.main import app
from backend.database import engine, get_db
from backend.models import AuthSessionRecord, UserRecord
from backend.tests.test_api import customer

TEST_PASSWORD = "Test-only password for authentication!"


@pytest.fixture(scope="module")
def password_hash():
    return auth.password_hasher.hash(TEST_PASSWORD)


@pytest.fixture
def auth_env(monkeypatch, password_hash):
    previous_overrides = app.dependency_overrides.copy()
    limiter = Mock()
    limiter.eval.return_value = [1, 900]
    monkeypatch.setattr(auth, "login_redis", limiter)

    with engine.connect() as connection:
        transaction = connection.begin()
        db = Session(
            bind=connection,
            join_transaction_mode="create_savepoint",
            expire_on_commit=False,
        )
        usernames = {}

        for role in ("analyst", "viewer"):
            username = f"{role}-{uuid4().hex}"
            usernames[role] = username
            db.add(UserRecord(
                user_id=uuid4(),
                username=username,
                password_hash=password_hash,
                role=role,
                is_active=True,
            ))
        db.commit()

        def override_get_db():
            yield db

        app.dependency_overrides[get_db] = override_get_db
        # These tests must use the real authorization dependency.
        app.dependency_overrides.pop(auth.require_access, None)

        try:
            with TestClient(
                app,
                headers={"X-Requested-With": "customer-retention"},
            ) as client:
                yield client, db, usernames, limiter
        finally:
            app.dependency_overrides.clear()
            app.dependency_overrides.update(previous_overrides)
            db.close()
            transaction.rollback()


def sign_in(client, username):
    response = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": TEST_PASSWORD},
    )
    assert response.status_code == 200
    return response


def csrf_headers(client):
    return {"X-CSRF-Token": client.cookies[auth.CSRF_COOKIE]}


@pytest.mark.parametrize("path", [
    "/api/v1/predictions",
    "/api/v1/cases",
    f"/api/v1/batch-jobs/{uuid4()}",
    f"/api/v1/batch-jobs/{uuid4()}/rows",
    f"/api/v1/batch-jobs/{uuid4()}/results.csv",
])
def test_anonymous_data_access_is_rejected(auth_env, path):
    client, _, _, _ = auth_env
    assert client.get(path).status_code == 401


def test_login_cookie_and_stored_token_hash(auth_env):
    client, db, usernames, _ = auth_env
    response = sign_in(client, usernames["analyst"])

    cookies = response.headers.get_list("set-cookie")
    session_cookie = next(
        value for value in cookies
        if value.startswith(auth.SESSION_COOKIE + "=")
    )
    assert "httponly" in session_cookie.lower()
    assert "samesite=lax" in session_cookie.lower()
    assert "path=/api" in session_cookie.lower()

    token = client.cookies[auth.SESSION_COOKIE]
    assert db.get(AuthSessionRecord, token) is None
    stored = db.get(AuthSessionRecord, auth.digest(token))
    assert stored is not None
    assert stored.csrf_token_hash == auth.digest(
        client.cookies[auth.CSRF_COOKIE]
    )

    profile = client.get("/api/v1/auth/me")
    assert profile.status_code == 200
    assert profile.json()["user"]["role"] == "analyst"
    assert "password_hash" not in profile.text


def test_wrong_password_and_unknown_user_have_same_error(auth_env):
    client, _, usernames, _ = auth_env

    wrong = client.post(
        "/api/v1/auth/login",
        json={
            "username": usernames["analyst"],
            "password": "This password is incorrect",
        },
    )
    unknown = client.post(
        "/api/v1/auth/login",
        json={"username": "missing-user", "password": TEST_PASSWORD},
    )

    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()
    assert auth.SESSION_COOKIE not in client.cookies


def test_viewer_can_read_but_cannot_write(auth_env, customer):
    client, _, usernames, _ = auth_env
    sign_in(client, usernames["viewer"])

    assert client.get("/api/v1/predictions").status_code == 200
    assert client.get("/api/v1/cases").status_code == 200

    rejected = client.post(
        "/api/v1/predictions",
        json=customer,
        headers=csrf_headers(client),
    )
    assert rejected.status_code == 403
    assert rejected.json()["detail"] == "An analyst account is required."


def test_analyst_write_requires_valid_csrf(auth_env, customer):
    client, _, usernames, _ = auth_env
    sign_in(client, usernames["analyst"])

    missing = client.post("/api/v1/predictions", json=customer)
    assert missing.status_code == 403

    incorrect = client.post(
        "/api/v1/predictions",
        json=customer,
        headers={"X-CSRF-Token": "incorrect"},
    )
    assert incorrect.status_code == 403

    accepted = client.post(
        "/api/v1/predictions",
        json=customer,
        headers=csrf_headers(client),
    )
    assert accepted.status_code == 200


def test_untrusted_origin_is_rejected(auth_env, customer):
    client, _, usernames, _ = auth_env

    rejected_login = client.post(
        "/api/v1/auth/login",
        json={"username": usernames["analyst"], "password": TEST_PASSWORD},
        headers={"Origin": "https://untrusted.example"},
    )
    assert rejected_login.status_code == 403

    sign_in(client, usernames["analyst"])
    rejected_write = client.post(
        "/api/v1/predictions",
        json=customer,
        headers={
            **csrf_headers(client),
            "Origin": "https://untrusted.example",
        },
    )
    assert rejected_write.status_code == 403


def test_logout_revokes_session_even_if_cookie_is_replayed(auth_env):
    client, db, usernames, _ = auth_env
    sign_in(client, usernames["analyst"])
    old_token = client.cookies[auth.SESSION_COOKIE]

    response = client.post(
        "/api/v1/auth/logout",
        headers=csrf_headers(client),
    )
    assert response.status_code == 204
    assert db.get(AuthSessionRecord, auth.digest(old_token)) is None

    replay = client.get(
        "/api/v1/auth/me",
        headers={"Cookie": f"{auth.SESSION_COOKIE}={old_token}"},
    )
    assert replay.status_code == 401


def test_expired_session_is_rejected(auth_env):
    client, db, usernames, _ = auth_env
    sign_in(client, usernames["analyst"])

    stored = db.get(
        AuthSessionRecord,
        auth.digest(client.cookies[auth.SESSION_COOKIE]),
    )
    now = datetime.now(timezone.utc)
    stored.created_at = now - timedelta(hours=10)
    stored.expires_at = now - timedelta(hours=1)
    db.commit()

    assert client.get("/api/v1/auth/me").status_code == 401


def test_disabled_account_loses_access(auth_env):
    client, db, usernames, _ = auth_env
    sign_in(client, usernames["analyst"])

    stored = db.get(
        AuthSessionRecord,
        auth.digest(client.cookies[auth.SESSION_COOKIE]),
    )
    user = db.get(UserRecord, stored.user_id)
    user.is_active = False
    db.commit()

    assert client.get("/api/v1/auth/me").status_code == 401


def test_login_rate_limit(auth_env):
    client, _, usernames, limiter = auth_env
    limiter.eval.side_effect = [[1, 60], [11, 850]]

    response = client.post(
        "/api/v1/auth/login",
        json={"username": usernames["analyst"], "password": TEST_PASSWORD},
    )

    assert response.status_code == 429
    assert response.headers["retry-after"] == "850"
    assert auth.SESSION_COOKIE not in client.cookies


def test_login_fails_closed_when_limiter_is_unavailable(auth_env):
    client, _, usernames, limiter = auth_env
    limiter.eval.side_effect = RedisError("Simulated outage")

    response = client.post(
        "/api/v1/auth/login",
        json={"username": usernames["analyst"], "password": TEST_PASSWORD},
    )

    assert response.status_code == 503
    assert auth.SESSION_COOKIE not in client.cookies
