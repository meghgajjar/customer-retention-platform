"""Train and evaluate a reproducible customer churn pipeline."""

import json
from pathlib import Path

import joblib
import pandas as pd
import sklearn
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    average_precision_score,
    precision_score,
    recall_score,
    f1_score,
    roc_auc_score,
)
from sklearn.model_selection import (
    GridSearchCV,
    StratifiedKFold,
    train_test_split,
)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler


ROOT = Path(__file__).resolve().parents[2]
DATA_PATH = ROOT / "data/raw/WA_Fn-UseC_-Telco-Customer-Churn.csv"
ARTIFACT_DIR = ROOT / "backend/artifacts"

NUMERIC_COLUMNS = [
    "SeniorCitizen",
    "tenure",
    "MonthlyCharges",
    "TotalCharges",
]


def main():
    if not DATA_PATH.exists():
        raise FileNotFoundError(f"Training dataset not found: {DATA_PATH}")

    data = pd.read_csv(DATA_PATH)

    # Type conversion learns no statistics from the dataset.
    data["TotalCharges"] = pd.to_numeric(
        data["TotalCharges"], errors="coerce"
    )

    X = data.drop(columns=["customerID", "Churn"])
    y = data["Churn"].map({"No": 0, "Yes": 1})

    if y.isna().any():
        raise ValueError("Churn must contain only 'Yes' or 'No'.")

    categorical_columns = [
        column for column in X.columns
        if column not in NUMERIC_COLUMNS
    ]

    # Reserve the test set before fitting any preprocessing.
    X_train, X_test, y_train, y_test = train_test_split(
        X,
        y,
        test_size=0.2,
        stratify=y,
        random_state=42,
    )

    numeric_pipeline = Pipeline([
        ("imputer", SimpleImputer(strategy="median")),
        ("scaler", StandardScaler()),
    ])

    categorical_pipeline = Pipeline([
        ("imputer", SimpleImputer(strategy="most_frequent")),
        ("encoder", OneHotEncoder(
            drop="first",
            handle_unknown="error",
        )),
    ])

    preprocessing = ColumnTransformer([
        ("numeric", numeric_pipeline, NUMERIC_COLUMNS),
        ("categorical", categorical_pipeline, categorical_columns),
    ])

    pipeline = Pipeline([
        ("preprocessing", preprocessing),
        ("classifier", LogisticRegression(
            max_iter=2000,
            random_state=42,
        )),
    ])

    folds = StratifiedKFold(
        n_splits=5,
        shuffle=True,
        random_state=42,
    )

    # Choose regularization using training data only.
    search = GridSearchCV(
        estimator=pipeline,
        param_grid={"classifier__C": [0.1, 1.0, 10.0]},
        scoring="roc_auc",
        cv=folds,
        n_jobs=2,
        refit=True,
        error_score="raise",
    )

    print("Training with 5-fold cross-validation...", flush=True)
    search.fit(X_train, y_train)
    model = search.best_estimator_

    predictions = model.predict(X_test)
    probabilities = model.predict_proba(X_test)[:, 1]

    metrics = {
        "accuracy": float(accuracy_score(y_test, predictions)),
        "precision": float(precision_score(
            y_test, predictions, zero_division=0
        )),
        "recall": float(recall_score(
            y_test, predictions, zero_division=0
        )),
        "f1": float(f1_score(y_test, predictions, zero_division=0)),
        "roc_auc": float(roc_auc_score(y_test, probabilities)),
        "average_precision": float(
            average_precision_score(y_test, probabilities)
        ),
    }

    metadata = {
        "model_version": "v1",
        "sklearn_version": sklearn.__version__,
        "random_state": 42,
        "training_rows": len(X_train),
        "test_rows": len(X_test),
        "input_columns": X.columns.tolist(),
        "best_parameters": search.best_params_,
        "cross_validation_roc_auc": float(search.best_score_),
        "test_metrics": metrics,
    }

    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    model_path = ARTIFACT_DIR / "churn_pipeline.joblib"
    metadata_path = ARTIFACT_DIR / "metrics.json"

    joblib.dump(model, model_path)
    metadata_path.write_text(
        json.dumps(metadata, indent=2) + "\n",
        encoding="utf-8",
    )

    print("\nTraining complete.")
    print(f"Best parameters: {search.best_params_}")
    print("\nTest-set metrics:")
    for name, value in metrics.items():
        print(f"  {name}: {value:.4f}")

    print(f"\nSaved pipeline: {model_path}")
    print(f"Saved metrics:  {metadata_path}")


if __name__ == "__main__":
    main()
