# Customer Retention Platform

A full-stack application that turns telecom churn predictions into a customer
follow-up workflow. Analysts can score customers, process CSV batches, review
prediction history, and manage retention cases. Viewers have read-only access.

Built with React, TypeScript, FastAPI, PostgreSQL, SQLAlchemy, Alembic,
Celery, Redis, and scikit-learn.

## Features

- Individual churn predictions with validated customer inputs.
- Persistent prediction history with customer and risk filters.
- Background CSV prediction jobs with progress and per-row results.
- CSV result downloads and recovery tooling for unfinished jobs.
- Retention cases with priorities, status changes, and notes.
- Version-checked case updates to detect conflicting edits.
- Analyst and viewer roles enforced by the API and reflected in the UI.
- Cookie-based sessions, CSRF protection, password hashing, and login rate limits.
- Docker Compose setup for the application and its dependencies.

## Architecture

The browser connects to Nginx, which serves the React application and forwards
`/api/` requests to FastAPI. PostgreSQL stores customers, predictions, batch
jobs, retention cases, and authentication sessions.

CSV uploads create persisted jobs. Redis carries Celery tasks, and the worker
validates rows, runs predictions, and saves outcomes. Processing supports
repeat delivery without creating additional predictions for completed rows.

Alembic migrations run before the backend and worker start.

## Run locally with Docker

Prerequisites:

- Git.
- Docker with the Docker Compose plugin, running.
- Internet access for the initial image builds and dataset download.

Run the following from the repository root.

### 1. Configure the database

If `.env` does not already exist, copy the example:

```bash
cp -n .env.example .env
```

Edit `.env` and replace the example `POSTGRES_PASSWORD` with your own value.
Keep your existing configuration if you already have one. Do not commit `.env`.

The application frontend defaults to port `8080`, controlled by `APP_PORT`.

### 2. Prepare the model

```bash
bash scripts/prepare-model.sh
```

The script trains inside Docker, so a host Python installation is not required.
When no local dataset exists, it downloads the IBM sample dataset and verifies
the downloaded file's SHA-256 checksum.

An existing local dataset is reused. If both model artifacts already exist,
training is skipped. If only one artifact exists, the script stops for inspection.

Generated artifacts:

- `backend/artifacts/churn_pipeline.joblib`
- `backend/artifacts/metrics.json`

### 3. Build and start the application

```bash
docker compose -p retention-app -f compose.app.yaml build
docker compose -p retention-app -f compose.app.yaml up -d
docker compose -p retention-app -f compose.app.yaml ps -a
```

The migration container should exit successfully. PostgreSQL, Redis, and the
backend have health checks.

### 4. Create an application account

```bash
docker compose -p retention-app -f compose.app.yaml exec backend \
  python -m backend.create_user analyst_demo --role analyst
```

Enter and confirm an application password when prompted. This account password
is separate from the PostgreSQL password.

To create a read-only account:

```bash
docker compose -p retention-app -f compose.app.yaml exec backend \
  python -m backend.create_user viewer_demo --role viewer
```

### 5. Open the application

Visit **http://127.0.0.1:8080** and sign in.

Use `127.0.0.1` as shown: the configured allowed origin uses that hostname.
If you change `APP_PORT`, use the corresponding port in the browser.

## Demonstration workflow

1. Sign in as an analyst.
2. Create a prediction with a customer ID.
3. Find the result in prediction history.
4. Create a retention case, change its status, and add a note.
5. Upload a CSV batch and inspect successful and failed rows.
6. Download the batch results.
7. Sign in as a viewer to demonstrate read-only access.

CSV uploads support up to 10,000 rows and 5 MiB. Inputs use the training
feature columns; omit the target column `Churn`.

## Operations

Inspect application logs:

```bash
docker compose -p retention-app -f compose.app.yaml logs --tail=100 backend worker
```

Run batch recovery when needed:

```bash
docker compose -p retention-app -f compose.app.yaml exec backend \
  python -m backend.recover_batches
```

Recovery is invoked manually in this Compose configuration; no periodic
recovery service is configured.

Stop the application:

```bash
docker compose -p retention-app -f compose.app.yaml down
```

Named volumes retain PostgreSQL and Redis data. Adding `-v` removes those
volumes and their stored data.

Use the same Compose project name, file, and environment configuration when
restarting. The separate `compose.yaml` supports host-based development;
`compose.app.yaml` runs the complete application.

## Validation

Last recorded verification:

- 118 backend tests passed.
- Frontend production build passed.
- Frontend lint passed with no warnings or errors.
- A separate clean installation reproduced the model, built the images,
  applied migrations, and successfully created an analyst account.

The backend test run reported one dependency deprecation warning from
Starlette's use of `httpx` in its test client.

## Model evaluation

The model uses a preprocessing pipeline and logistic regression. Hyperparameters
were selected using five-fold cross-validation on the training split.

Held-out test results:

| Metric | Value |
| --- | ---: |
| Accuracy | 0.8048 |
| Precision | 0.6552 |
| Recall | 0.5588 |
| F1 | 0.6032 |
| ROC AUC | 0.8412 |
| Average precision | 0.6282 |

Risk bands use churn probability:

- Low Risk: below 0.35.
- Medium Risk: 0.35 to below 0.65.
- High Risk: 0.65 or above.

Risk bands and the model's binary prediction are separate outputs.
These metrics describe offline classification performance, not measured
customer-retention improvement.

Dataset source:
https://github.com/IBM/telco-customer-churn-on-icp4d

## Scope and limitations

This is an academic and portfolio application configured for local use.
The frontend binds to the loopback interface. Database and Redis ports are
not published by the full application Compose file.

The configuration uses HTTP and disables Secure cookies for local development.
Public deployment requires HTTPS and appropriate cookie and origin settings.

Analyst and viewer roles operate within a shared workspace. This application
does not implement separate tenant workspaces.
