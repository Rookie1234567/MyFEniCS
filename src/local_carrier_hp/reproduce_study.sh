#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
run="${1:?Use a fresh artifact directory}"
mkdir "$run"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1 BLIS_NUM_THREADS=1
bash study.sh "$run"
bash pairs.sh "$run"
bash remaining.sh "$run"
python stability_report.py "$run" "$run/report"
python tolerance_sweep.py "$run/report"
python verify_study.py "$run/report"
