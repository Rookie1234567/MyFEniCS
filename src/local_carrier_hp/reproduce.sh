#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
out="${1:?Specify a new result directory}"
mkdir "$out"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 BLIS_NUM_THREADS=1 MKL_NUM_THREADS=1
bash base.sh "$out/main"
bash experiments.sh "$out/main"
for n in granetTE granetTM derrick; do python guard.py fixed.py "$n" "$out/fixed"; done
python guard.py audit.py "$out/main"
python validate.py "$out/main"
python score.py "$out/fixed"
bash repeat.sh "$out/repeat"
bash opt.sh "$out/opt"
bash more.sh "$out/joint_repeat"
python statistics_hp.py "$out"
python images.py "$out/main" "$out/plots"
