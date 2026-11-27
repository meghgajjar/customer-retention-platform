"""Customer churn prediction API with persistent history."""

import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

import joblib
import numpy as np
import pandas as pd
from fastapi import Depends, FastAPI, HTTPException, Request
from backend.api.auth import require_access
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from backend.api.schemas import CustomerInput, PredictionResponse
from backend.database import get_db
from backend.models import CustomerRecord, PredictionRecord
from sqlalchemy.dialects.postgresql import insert


ROOT = Path(__file__).resolve().parents[2]
ARTIFACT_DIR = ROOT / "backend/artifacts"


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.pipeline = joblib.load(
        ARTIFACT_DIR / "churn_pipeline.joblib"
    )
    app.state.metadata = json.loads(
        (ARTIFACT_DIR / "metrics.json").read_text(encoding="utf-8")
    )
    yield
    app.state.pipeline = None


app = FastAPI(
    title="Customer Retention API",
    version="0.2.0",
    lifespan=lifespan,
)


from backend.ml.risk import get_risk_level


@app.get("/health")
def health(request: Request):
    return {
        "status": "ok",
        "model_version": request.app.state.metadata["model_version"],
    }


@app.post(
    "/api/v1/predictions",
    response_model=PredictionResponse,
    dependencies=[Depends(require_access)],
)
def predict(
    customer: CustomerInput,
    request: Request,
    db: Session = Depends(get_db),
):
    # Preserve the original input, including null, for JSON storage.
    input_data = customer.model_dump(
        mode="json",
        exclude={"customer_id"},
    )

    # Use NaN only in the model's input frame.
    model_input = input_data.copy()
    if model_input["TotalCharges"] is None:
        model_input["TotalCharges"] = np.nan

    frame = pd.DataFrame([model_input])
    pipeline = request.app.state.pipeline

    probability = float(pipeline.predict_proba(frame)[0, 1])
    prediction = int(pipeline.predict(frame)[0])

    result = PredictionResponse(
        customer_id=customer.customer_id,
        prediction_id=uuid4(),
        model_version=request.app.state.metadata["model_version"],
        created_at=datetime.now(timezone.utc),
        churn_probability=probability,
        prediction=prediction,
        risk_level=get_risk_level(probability),
    )

    record = PredictionRecord(
        **result.model_dump(),
        input_data=input_data,
    )

    try:
        if customer.customer_id is not None:
            db.execute(
                insert(CustomerRecord)
                .values(customer_id=customer.customer_id)
                .on_conflict_do_nothing(index_elements=["customer_id"])
            )

        db.add(record)
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="Prediction could not be saved. Please try again later.",
        ) from None

    # Return success only after the database commit succeeds.
    return result


@app.get(
    "/api/v1/predictions/{prediction_id}",
    response_model=PredictionResponse,
    dependencies=[Depends(require_access)],
)
def get_prediction(
    prediction_id: UUID,
    db: Session = Depends(get_db),
):
    try:
        record = db.get(PredictionRecord, prediction_id)
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="Prediction history is temporarily unavailable.",
        ) from None

    if record is None:
        raise HTTPException(
            status_code=404,
            detail="Prediction not found.",
        )

    return PredictionResponse.model_validate(
        record,
        from_attributes=True,
    )


from typing import Literal

from fastapi import Query
from sqlalchemy import select

from backend.api.schemas import PredictionPage


@app.get(
    "/api/v1/predictions",
    response_model=PredictionPage,
    dependencies=[Depends(require_access)],
)
def list_predictions(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    customer_id: str | None = Query(
        default=None,
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*$",
    ),
    risk_level: Literal[
        "Low Risk", "Medium Risk", "High Risk"
    ] | None = Query(default=None),
    db: Session = Depends(get_db),
):
    statement = select(PredictionRecord)

    if customer_id is not None:
        statement = statement.where(
            PredictionRecord.customer_id == customer_id
        )

    if risk_level is not None:
        statement = statement.where(
            PredictionRecord.risk_level == risk_level
        )

    statement = (
        statement
        .order_by(
            PredictionRecord.created_at.desc(),
            PredictionRecord.prediction_id.desc(),
        )
        .offset(offset)
        .limit(limit + 1)
    )

    try:
        records = db.scalars(statement).all()
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail="Prediction history is temporarily unavailable.",
        ) from None

    return PredictionPage(
        items=[
            PredictionResponse.model_validate(
                record, from_attributes=True
            )
            for record in records[:limit]
        ],
        limit=limit,
        offset=offset,
        has_more=len(records) > limit,
    )


from backend.api.batches import router as batch_router

app.include_router(batch_router, dependencies=[Depends(require_access)])


from backend.api.cases import router as cases_router

app.include_router(cases_router, dependencies=[Depends(require_access)])


from backend.api.auth import router as auth_router

app.include_router(auth_router)
