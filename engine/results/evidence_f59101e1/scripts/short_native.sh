#!/bin/bash
# short_native.sh: the native harnesses at f253f0d1 as configured in /root/fuzz-3f300611/fuzz_native.sh:
# realvector once, then 15 differential.py rounds of 200,000 cases (fresh random seeds), logged.
export HOME=/root
F=/root/evidence-b3; O=$F/out/native; mkdir -p $O
$F/native-plain/realvector < $F/realvector.in > $O/realvector.log 2>&1; echo -e "$(date -u +%FT%TZ)\trealvector\trc=$?" >> $O/results.tsv
for n in $(seq 1 15); do
  seed=$(od -An -N8 -tx8 /dev/urandom | tr -d ' ')
  echo -e "$(date -u +%FT%TZ)\t$n\tdifferential\t$seed" >> $O/seeds.tsv
  t0=$(date +%s)
  (cd $F/repo/engine/fuzz/native && timeout 3h python3 differential.py $F/native-plain/libengine_native.so --cases 200000 --seed $seed) > $O/diff_$n.log 2>&1; rc=$?
  echo -e "$(date -u +%FT%TZ)\t$n\tdifferential\t$seed\trc=$rc\tsecs=$(( $(date +%s) - t0 ))" >> $O/results.tsv
  [ $rc -ne 0 ] && echo "differential round $n seed $seed rc=$rc: $O/diff_$n.log" >> $O/FINDINGS
done
echo "NATIVE_SHORT_DONE $(date -u +%FT%TZ)" >> $O/results.tsv
