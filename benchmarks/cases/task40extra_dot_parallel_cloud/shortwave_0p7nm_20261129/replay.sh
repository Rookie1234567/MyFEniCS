#!/usr/bin/env bash
# Keep immutable historical JSON in the branch; run this in a disposable copy.
set -euo pipefail
cd "$(dirname "$0")"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 NUMEXPR_NUM_THREADS=1
PYTHON=${PYTHON:-python}
A=axial_20261127
cd nonseparable_20261126
case "${1:-smoke}" in
  smoke)
    ( cd "$A"
      "$PYTHON" independent_alias_pc07.py
      "$PYTHON" taper_spectral_vie07.py uniform
      "$PYTHON" smooth3d_fem07.py 3 8 9 8 6 axial_chunk uniform
    )
    ;;
  fields)
    export PYTHON
    # Exact same p2 baseline mesh and port list across four contrasts.
    bash "$A/taper_contrast_sweep07.sh"
    for spec in 'z 50 50 130' 'xy 78 78 85'; do
      read -r axis nx ny nz <<< "$spec"
      ( ulimit -v 6500000
        timeout -k 5 420 "$PYTHON" pilot_matrixfree_20261127.py \
          --out "$A/taper_axis_${axis}_only" --method fftBG --band --grouped --matrixfree \
          --graze 1 --pc axial_chunk --wavelength .7 --nx "$nx" --ny "$ny" --nz "$nz" \
          --mm 32 --nn 60 --phi 90 --restart 8 --cycles 2
      )
    done
    ( cd "$A"; "$PYTHON" taper_contrast_observe07.py; "$PYTHON" taper_axis_compare07.py )
    ;;
  reference)
    cd "$A"
    "$PYTHON" born_taper_analytic07.py
    "$PYTHON" born2_taper_continuum07.py
    "$PYTHON" taper_spectral_vie07.py uniform
    "$PYTHON" taper_spectral_vie07.py 56 96 5 13
    "$PYTHON" taper_spectral_vie07.py 56 144 6 13
    "$PYTHON" taper_spectral_vie07.py 72 96 5 13
    "$PYTHON" taper_spectral_vie07.py 88 120 6 13
    "$PYTHON" taper_spectral_vie07.py 56 96 5 13 1
    "$PYTHON" consolidate_taper_spectral07.py
    ;;
  audit)
    cd "$A"
    "$PYTHON" taper_intermediate07.py ref 56 96 5
    "$PYTHON" taper_intermediate07.py refb2 56 96 5
    "$PYTHON" taper_intermediate07.py taper_eta_1 56 88 140 220 320
    "$PYTHON" taper_intermediate07.py taper_axis_xy_only 56 88 140 220 320
    "$PYTHON" taper_intermediate07.py feb2 taper_eta_1 56 88 140 220 320
    "$PYTHON" summarize_intermediate07.py
    "$PYTHON" taper_specular_second07.py
    "$PYTHON" taper_selective_green07.py taper_eta_1 56 7 0
    "$PYTHON" taper_selective_green07.py taper_axis_xy_only 56 7 0
    "$PYTHON" taper_selective_green07.py taper_eta_1 72 8 0
    "$PYTHON" taper_selective_green07.py taper_eta_1 56 7 0 0 -50
    "$PYTHON" taper_selective_green07.py taper_eta_1 56 7 0 0 -15
    ;;
  *) echo "Usage: bash replay.sh [smoke|fields|reference|audit]" >&2; exit 2 ;;
esac
