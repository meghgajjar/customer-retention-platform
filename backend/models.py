"""Database tables for the customer retention platform."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    ForeignKey,
    func,
    CheckConstraint,
    DateTime,
    Float,
    Integer,
    String,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from backend.database import Base


class PredictionRecord(Base):
    __tablename__ = "predictions"

    customer_id: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey(
            "customers.customer_id",
            name="fk_predictions_customer_id",
            ondelete="RESTRICT",
        ),
        nullable=True,
        index=True,
    )

    __table_args__ = (
        CheckConstraint(
            "churn_probability >= 0 AND churn_probability <= 1",
            name="ck_predictions_probability",
        ),
        CheckConstraint(
            "prediction IN (0, 1)",
            name="ck_predictions_label",
        ),
        CheckConstraint(
            "risk_level IN ('Low Risk', 'Medium Risk', 'High Risk')",
            name="ck_predictions_risk",
        ),
    )

    prediction_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
    )
    model_version: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        index=True,
    )
    input_data: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
    )
    churn_probability: Mapped[float] = mapped_column(
        Float,
        nullable=False,
    )
    prediction: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )
    risk_level: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
    )


class CustomerRecord(Base):
    __tablename__ = "customers"

    customer_id: Mapped[str] = mapped_column(
        String(64),
        primary_key=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class BatchJobRecord(Base):
    __tablename__ = "batch_jobs"

    __table_args__ = (
        CheckConstraint(
            "status IN ('queued', 'running', 'completed', 'failed')",
            name="ck_batch_jobs_status",
        ),
        CheckConstraint(
            "total_rows > 0",
            name="ck_batch_jobs_total_rows",
        ),
    )

    job_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True,
    )
    filename: Mapped[str] = mapped_column(
        String(255), nullable=False,
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="queued", index=True,
    )
    total_rows: Mapped[int] = mapped_column(
        Integer, nullable=False,
    )
    model_version: Mapped[str] = mapped_column(
        String(100), nullable=False,
    )
    model_sha256: Mapped[str] = mapped_column(
        String(64), nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        index=True,
    )
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
    )
    heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
    )
    error_message: Mapped[str | None] = mapped_column(
        String(1000), nullable=True,
    )


class BatchRowRecord(Base):
    __tablename__ = "batch_rows"

    __table_args__ = (
        CheckConstraint(
            "row_number >= 1",
            name="ck_batch_rows_number",
        ),
        CheckConstraint(
            "status IN ('pending', 'succeeded', 'failed')",
            name="ck_batch_rows_status",
        ),
        CheckConstraint(
            "(status = 'pending' AND prediction_id IS NULL "
            "AND error_message IS NULL) OR "
            "(status = 'succeeded' AND prediction_id IS NOT NULL "
            "AND error_message IS NULL) OR "
            "(status = 'failed' AND prediction_id IS NULL "
            "AND error_message IS NOT NULL)",
            name="ck_batch_rows_outcome",
        ),
    )

    job_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey(
            "batch_jobs.job_id",
            name="fk_batch_rows_job_id",
            ondelete="CASCADE",
        ),
        primary_key=True,
    )
    row_number: Mapped[int] = mapped_column(
        Integer, primary_key=True,
    )
    input_data: Mapped[dict] = mapped_column(
        JSONB, nullable=False,
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="pending",
    )
    prediction_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey(
            "predictions.prediction_id",
            name="fk_batch_rows_prediction_id",
            ondelete="RESTRICT",
        ),
        nullable=True,
        unique=True,
    )
    error_message: Mapped[str | None] = mapped_column(
        String(1000), nullable=True,
    )


from sqlalchemy import Index, Text, text


class RetentionCaseRecord(Base):
    __tablename__ = "retention_cases"

    __table_args__ = (
        CheckConstraint(
            "status IN ('open', 'in_progress', 'resolved')",
            name="ck_retention_cases_status",
        ),
        CheckConstraint(
            "priority IN ('low', 'medium', 'high')",
            name="ck_retention_cases_priority",
        ),
        CheckConstraint(
            "length(trim(title)) BETWEEN 1 AND 200",
            name="ck_retention_cases_title",
        ),
        CheckConstraint(
            "(status = 'resolved' AND resolved_at IS NOT NULL) OR "
            "(status <> 'resolved' AND resolved_at IS NULL)",
            name="ck_retention_cases_resolution",
        ),
        CheckConstraint(
            "version >= 1",
            name="ck_retention_cases_version",
        ),
        Index(
            "uq_retention_cases_active_customer",
            "customer_id",
            unique=True,
            postgresql_where=text(
                "status IN ('open', 'in_progress')"
            ),
        ),
    )

    case_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True,
    )
    customer_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey(
            "customers.customer_id",
            name="fk_retention_cases_customer_id",
            ondelete="RESTRICT",
        ),
        nullable=False,
        index=True,
    )
    source_prediction_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey(
            "predictions.prediction_id",
            name="fk_retention_cases_prediction_id",
            ondelete="RESTRICT",
        ),
        nullable=False,
        index=True,
    )
    title: Mapped[str] = mapped_column(
        String(200), nullable=False,
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="open",
    )
    priority: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="medium",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        index=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
    )
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="1",
    )

    __mapper_args__ = {"version_id_col": version}


class RetentionNoteRecord(Base):
    __tablename__ = "retention_notes"

    __table_args__ = (
        CheckConstraint(
            "length(trim(body)) BETWEEN 1 AND 5000",
            name="ck_retention_notes_body",
        ),
    )

    note_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True,
    )
    case_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey(
            "retention_cases.case_id",
            name="fk_retention_notes_case_id",
            ondelete="CASCADE",
        ),
        nullable=False,
        index=True,
    )
    body: Mapped[str] = mapped_column(
        Text, nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


from sqlalchemy import Boolean


class UserRecord(Base):
    __tablename__ = "users"

    __table_args__ = (
        CheckConstraint(
            "role IN ('analyst', 'viewer')",
            name="ck_users_role",
        ),
        CheckConstraint(
            "username ~ '^[a-z0-9][a-z0-9_-]{2,49}$'",
            name="ck_users_username",
        ),
    )

    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True,
    )
    username: Mapped[str] = mapped_column(
        String(50), nullable=False, unique=True,
    )
    password_hash: Mapped[str] = mapped_column(
        String(255), nullable=False,
    )
    role: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="viewer",
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )


class AuthSessionRecord(Base):
    __tablename__ = "auth_sessions"

    __table_args__ = (
        CheckConstraint(
            "expires_at > created_at",
            name="ck_auth_sessions_expiry",
        ),
    )

    token_hash: Mapped[str] = mapped_column(
        String(64), primary_key=True,
    )
    user_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey(
            "users.user_id",
            name="fk_auth_sessions_user_id",
            ondelete="CASCADE",
        ),
        nullable=False,
        index=True,
    )
    csrf_token_hash: Mapped[str] = mapped_column(
        String(64), nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        index=True,
    )
