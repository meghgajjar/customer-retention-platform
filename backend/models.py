"""Database tables for the customer retention platform."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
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
