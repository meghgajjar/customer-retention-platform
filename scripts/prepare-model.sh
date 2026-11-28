#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."

MODEL="backend/artifacts/churn_pipeline.joblib"
METRICS="backend/artifacts/metrics.json"

if [[ -f "$MODEL" && -f "$METRICS" ]]; then
    echo "Model already exists. Skipping training."
    exit 0
fi

if [[ -e "$MODEL" || -e "$METRICS" ]]; then
    echo "Incomplete artifacts detected. Inspect them before continuing."
    exit 1
fi

mkdir -p data/raw backend/artifacts

docker build \
    -f backend/Dockerfile \
    -t customer-retention-trainer:local .

docker run --rm -i \
    --user "$(id -u):$(id -g)" \
    -e HOME=/tmp \
    -v "$PWD/data/raw:/app/data/raw" \
    -v "$PWD/backend/artifacts:/app/backend/artifacts" \
    customer-retention-trainer:local python - <<'TRAIN'
from pathlib import Path
from urllib.request import urlopen
import hashlib
from backend.ml.train import main

path = Path(
    "data/raw/WA_Fn-UseC_-Telco-Customer-Churn.csv"
)

url = (
    "https://raw.githubusercontent.com/IBM/"
    "telco-customer-churn-on-icp4d/master/"
    "data/Telco-Customer-Churn.csv"
)

expected = (
    "16320c9c1ec72448db59aa0a26a0b954010"
    "46bef5d02fd3aeb906448e3055e91"
)

if not path.exists():
    print("Downloading IBM sample dataset...", flush=True)

    with urlopen(url, timeout=60) as response:
        data = response.read()

    if hashlib.sha256(data).hexdigest() != expected:
        raise SystemExit("Dataset checksum verification failed.")

    with path.open("xb") as file:
        file.write(data)

    print("Dataset checksum verified.")
else:
    print("Using existing local dataset.")

main()
TRAIN
