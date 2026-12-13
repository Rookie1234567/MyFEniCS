set -eu
for dir in "$1"/{a,b,c}; do
 for n in granetTE granetTM; do
  for m in p3 hp; do python guard.py bench.py "$n" "$m" "$dir" 5; done
 done
 python score.py "$dir"
done
