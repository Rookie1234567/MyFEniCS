set -eu
for n in granetTE granetTM derrick; do
 for g in A B; do
  for j in 2 5; do
   if [ -f "$1/pairs/$g/$n/$j/seal.json" ]; then continue; fi
   if [ ! -f "$1/$g/$n/hp/seal.json" ]; then echo "Missing complete hp for $g/$n"; exit 1; fi
   python guard.py patch_study.py "$1" "$n" "$g" "$j"
  done
 done
done
