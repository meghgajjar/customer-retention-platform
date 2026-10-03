"""Customer churn prediction API."""

import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import joblib
import numpy as np
import pandas as pd
from fastapi import FastAPI, Request

from backend.api.schemas import CustomerInput, PredictionResponse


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
    version="0.1.0",
    lifespan=lifespan,
)


def get_risk_level(probability: float) -> str:
    if probability < 0.35:
        return "Low Risk"
    if probability < 0.65:
        return "Medium Risk"
    return "High Risk"


@app.get("/health")
def health(request: Request):
    return {
        "status": "ok",
        "model_version": request.app.state.metadata["model_version"],
    }


@app.post(
    "/api/v1/predictions",
    response_model=PredictionResponse,
)
def predict(customer: CustomerInput, request: Request):
    values = customer.model_dump()

    if values["TotalCharges"] is None:
        values["TotalCharges"] = np.nan

    frame = pd.DataFrame([values])
    pipeline = request.app.state.pipeline

    probability = float(pipeline.predict_proba(frame)[0, 1])
    prediction = int(pipeline.predict(frame)[0])

    return PredictionResponse(
        prediction_id=uuid4(),
        model_version=request.app.state.metadata["model_version"],
        created_at=datetime.now(timezone.utc),
        churn_probability=probability,
        prediction=prediction,
        risk_level=get_risk_level(probability),
    )
