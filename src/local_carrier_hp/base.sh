set -eu
for c in granetTE granetTM derrick; do
for m in p1 p2 p3 hp; do python guard.py bench.py "$c" "$m" "$1"; done
done
