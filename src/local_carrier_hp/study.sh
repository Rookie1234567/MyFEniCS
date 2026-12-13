set -eu
for n in granetTE granetTM derrick; do
 for m in hp skin; do
  if [ "$n" = derrick ] && [ "$m" = skin ]; then continue; fi
  for g in A B; do python guard.py mesh_study.py "$n" "$m" "$1" "$g"; done
 done
done
python stability.py "$1"
