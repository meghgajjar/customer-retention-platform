"""Check prediction consistency and saved preprocessing behavior."""

from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import pytest


ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def pipeline():
    return joblib.load(
        ROOT / "backend/artifacts/churn_pipeline.joblib"
    )


@pytest.fixture(scope="module")
def customers():
    data = pd.read_csv(
        ROOT / "data/raw/WA_Fn-UseC_-Telco-Customer-Churn.csv"
    )
    data["TotalCharges"] = pd.to_numeric(
        data["TotalCharges"], errors="coerce"
    )
    return data.drop(columns=["customerID", "Churn"])


def test_single_and_batch_predictions_match(pipeline, customers):
    batch = customers.iloc[:20].copy()

    batch_probabilities = pipeline.predict_proba(batch)[:, 1]
    individual_probabilities = np.array([
        pipeline.predict_proba(batch.iloc[[i]])[0, 1]
        for i in range(len(batch))
    ])

    np.testing.assert_allclose(
        individual_probabilities,
        batch_probabilities,
        rtol=1e-10,
        atol=1e-12,
    )


def test_missing_charge_prediction_is_batch_independent(
    pipeline, customers
):
    customer = customers.iloc[[0]].copy()
    customer["TotalCharges"] = np.nan

    companions = customers.iloc[1:10].copy()
    companions["TotalCharges"] = 100_000.0
    batch = pd.concat([customer, companions], ignore_index=True)

    alone = pipeline.predict_proba(customer)[0, 1]
    in_batch = pipeline.predict_proba(batch)[0, 1]

    assert np.isfinite(alone)
    np.testing.assert_allclose(alone, in_batch, atol=1e-12)


def test_missing_charge_uses_saved_training_median(
    pipeline, customers
):
    numeric = pipeline.named_steps[
        "preprocessing"
    ].named_transformers_["numeric"]

    imputer = numeric.named_steps["imputer"]
    columns = list(imputer.feature_names_in_)
    position = columns.index("TotalCharges")
    saved_median = imputer.statistics_[position]

    customer = customers.iloc[[0]].copy()
    customer["TotalCharges"] = np.nan

    transformed = imputer.transform(customer[columns])

    assert transformed[0, position] == pytest.approx(saved_median)


def test_missing_required_column_is_rejected(pipeline, customers):
    invalid = customers.iloc[[0]].drop(columns=["tenure"])

    with pytest.raises(ValueError):
        pipeline.predict_proba(invalid)


def test_unknown_category_is_rejected(pipeline, customers):
    invalid = customers.iloc[[0]].copy()
    invalid["Contract"] = "Unknown contract"

    with pytest.raises(ValueError, match="unknown categories"):
        pipeline.predict_proba(invalid)
