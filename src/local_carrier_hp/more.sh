set -eu
for dir in "$1"/b "$1"/c; do
 for n in granetTE granetTM; do
  python guard.py bench.py "$n" joint "$dir" 5
 done
 python validate.py "$dir"
done
