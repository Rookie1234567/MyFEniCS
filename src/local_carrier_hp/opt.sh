set -eu
for m in combined joint; do
 for n in granetTE granetTM; do
  python guard.py bench.py "$n" "$m" "$1" 5
 done
done
python score.py "$1"
