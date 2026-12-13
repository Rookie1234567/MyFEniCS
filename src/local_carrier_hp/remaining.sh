set -eu
python guard.py window_check.py "$1"
python guard.py marginal.py "$1"
