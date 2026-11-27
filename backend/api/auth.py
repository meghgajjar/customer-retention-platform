"""Cookie sessions, login throttling, and access-control dependencies."""

import hashlib
import os
import secrets
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from pwdlib import PasswordHash
from redis import Redis
from redis.exceptions import RedisError
from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.models import AuthSessionRecord, UserRecord

router = APIRouter(prefix="/api/v1/auth", tags=["Authentication"])

SESSION_COOKIE = "retention_session"
CSRF_COOKIE = "retention_csrf"
SESSION_SECONDS = 8 * 60 * 60

# False supports local HTTP development. Set true when deploying with HTTPS.
secure_setting = os.getenv("AUTH_COOKIE_SECURE", "false").lower()
if secure_setting not in ("true", "false"):
    raise RuntimeError("AUTH_COOKIE_SECURE must be true or false.")
COOKIE_SECURE = secure_setting == "true"

ALLOWED_ORIGINS = {
    value.strip()
    for value in os.getenv(
        "AUTH_ALLOWED_ORIGINS",
        "http://127.0.0.1:5173,http://127.0.0.1:8000",
    ).split(",")
    if value.strip()
}

password_hasher = PasswordHash.recommended()
DUMMY_HASH = password_hasher.hash(secrets.token_urlsafe(32))

login_redis = Redis.from_url(
    os.getenv("AUTH_REDIS_URL", "redis://127.0.0.1:6380/2"),
    socket_connect_timeout=3,
    socket_timeout=3,
)

RATE_SCRIPT = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then
    redis.call('EXPIRE', KEYS[1], ARGV[1])
end
return {count, redis.call('TTL', KEYS[1])}
"""


class LoginInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(
        min_length=3,
        max_length=50,
        pattern=r"^[a-z0-9][a-z0-9_-]{2,49}$",
    )
    password: SecretStr = Field(min_length=1, max_length=128)

    @field_validator("username", mode="before")
    @classmethod
    def normalize_username(cls, value):
        return value.strip().lower() if isinstance(value, str) else value


class UserResponse(BaseModel):
    user_id: str
    username: str
    role: Literal["analyst", "viewer"]


class AuthResponse(BaseModel):
    user: UserResponse


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def public_user(user: UserRecord) -> UserResponse:
    return UserResponse(
        user_id=str(user.user_id),
        username=user.username,
        role=user.role,
    )


@contextmanager
def auth_database_errors(db: Session):
    try:
        yield
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(
            503, "Authentication is temporarily unavailable."
        ) from None


def check_origin(request: Request):
    origin = request.headers.get("origin")
    if origin is not None:
        if origin not in ALLOWED_ORIGINS:
            raise HTTPException(403, "Request origin is not allowed.")
    elif request.headers.get("x-requested-with") != "customer-retention":
        raise HTTPException(403, "An application request header is required.")


def check_login_limit(request: Request, username: str):
    address = request.client.host if request.client else "unknown"
    limits = [
        (f"retention:login:ip:{digest(address)}", 50, 60),
        (f"retention:login:user:{digest(username)}", 10, 900),
    ]

    try:
        for key, maximum, window in limits:
            count, ttl = login_redis.eval(RATE_SCRIPT, 1, key, window)
            if count > maximum:
                raise HTTPException(
                    429,
                    "Too many login attempts. Please try again later.",
                    headers={"Retry-After": str(max(1, ttl))},
                )
    except RedisError:
        raise HTTPException(
            503, "Login is temporarily unavailable."
        ) from None


def current_session(
    request: Request,
    db: Session = Depends(get_db),
):
    token = request.cookies.get(SESSION_COOKIE)
    if not token or len(token) > 128:
        raise HTTPException(401, "Please sign in.")

    with auth_database_errors(db):
        session = db.get(AuthSessionRecord, digest(token))

        if session is None or session.expires_at <= datetime.now(timezone.utc):
            raise HTTPException(401, "Your session is missing or expired.")

        user = db.get(UserRecord, session.user_id)
        if user is None or not user.is_active:
            raise HTTPException(401, "Please sign in.")

        return user, session


def check_csrf(request: Request, session: AuthSessionRecord):
    check_origin(request)
    token = request.headers.get("x-csrf-token", "")
    if (
        not token
        or len(token) > 128
        or not secrets.compare_digest(digest(token), session.csrf_token_hash)
    ):
        raise HTTPException(403, "Invalid CSRF token. Sign in again.")


def require_access(
    request: Request,
    context: tuple = Depends(current_session),
):
    user, session = context

    if request.method not in ("GET", "HEAD", "OPTIONS"):
        check_csrf(request, session)
        if user.role != "analyst":
            raise HTTPException(403, "An analyst account is required.")

    return user


@router.post("/login", response_model=AuthResponse)
def login(
    payload: LoginInput,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    check_origin(request)
    check_login_limit(request, payload.username)

    with auth_database_errors(db):
        user = db.scalar(
            select(UserRecord).where(UserRecord.username == payload.username)
        )

        valid_password = password_hasher.verify(
            payload.password.get_secret_value(),
            user.password_hash if user is not None else DUMMY_HASH,
        )

        if user is None or not valid_password or not user.is_active:
            raise HTTPException(401, "Incorrect username or password.")

        old_token = request.cookies.get(SESSION_COOKIE)
        if old_token and len(old_token) <= 128:
            db.execute(
                delete(AuthSessionRecord)
                .where(AuthSessionRecord.token_hash == digest(old_token))
            )

        session_token = secrets.token_urlsafe(32)
        csrf_token = secrets.token_urlsafe(32)
        now = datetime.now(timezone.utc)

        db.add(AuthSessionRecord(
            token_hash=digest(session_token),
            user_id=user.user_id,
            csrf_token_hash=digest(csrf_token),
            created_at=now,
            expires_at=now + timedelta(seconds=SESSION_SECONDS),
        ))
        result = AuthResponse(user=public_user(user))
        db.commit()

    response.set_cookie(
        SESSION_COOKIE,
        session_token,
        max_age=SESSION_SECONDS,
        path="/api",
        httponly=True,
        secure=COOKIE_SECURE,
        samesite="lax",
    )
    response.set_cookie(
        CSRF_COOKIE,
        csrf_token,
        max_age=SESSION_SECONDS,
        path="/",
        httponly=False,
        secure=COOKIE_SECURE,
        samesite="lax",
    )
    response.headers["Cache-Control"] = "no-store"
    return result


@router.get("/me", response_model=AuthResponse)
def me(response: Response, context: tuple = Depends(current_session)):
    user, _ = context
    response.headers["Cache-Control"] = "no-store"
    return AuthResponse(user=public_user(user))


@router.post("/logout", status_code=204)
def logout(
    request: Request,
    context: tuple = Depends(current_session),
    db: Session = Depends(get_db),
):
    _, session = context
    check_csrf(request, session)

    with auth_database_errors(db):
        db.delete(session)
        db.commit()

    response = Response(status_code=204)
    response.delete_cookie(
        SESSION_COOKIE,
        path="/api",
        httponly=True,
        secure=COOKIE_SECURE,
        samesite="lax",
    )
    response.delete_cookie(
        CSRF_COOKIE,
        path="/",
        secure=COOKIE_SECURE,
        samesite="lax",
    )
    response.headers["Cache-Control"] = "no-store"
    return response
