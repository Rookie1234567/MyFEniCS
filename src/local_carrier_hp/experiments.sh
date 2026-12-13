set -eu
for m in joint combined skin; do
 for n in granetTE granetTM derrick; do
   if [[ "$m" != joint && "$n" == derrick ]]; then continue; fi
   python guard.py bench.py "$n" "$m" "$1"
 done
done
