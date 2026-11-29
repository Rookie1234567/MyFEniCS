#!/bin/bash
set -eu
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 MEMPROFILE=1
ulimit -v 4300800
D=axial_20261127
for eta in .125 .25 .5 1; do
  name="taper_eta_${eta#.}"
  TAPER_CONTRAST_MULTIPLIER="$eta" timeout -k 3 160 "${PYTHON:-python}" "$D/taper_contrast_launcher07.py" --out "$D/$name" --method fftBG --band --grouped --matrixfree --graze 1 --pc axial_chunk --wavelength .7 --nx 50 --ny 50 --nz 85 --mm 32 --nn 60 --phi 90 --restart 8 --cycles 2 > "$D/$name.log" 2>&1
done
