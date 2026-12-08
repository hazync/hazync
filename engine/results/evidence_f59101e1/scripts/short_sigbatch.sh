#!/bin/bash
# short_sigbatch.sh: one round pair of /root/fuzz-3f300611/fuzz_sigbatch.sh at f253f0d1: batch 2 h + msm 1 h, shipped mode, 3 workers
export PATH=/root/.cargo/bin:$PATH HOME=/root
F=/root/evidence-b3; B=$F/repo/engine/fuzz/sigbatch/target/release/hazync-fuzz-sigbatch; O=$F/out/sigbatch; mkdir -p $O
n=0
for pass in batch msm; do
  secs=$([ $pass = batch ] && echo 7200 || echo 3600); seed=$(od -An -N8 -tx8 /dev/urandom | tr -d ' '); n=$((n+1))
  echo -e "$(date -u +%FT%TZ)\t$n\t$pass\t0x$seed\t$secs" >> $O/seeds.tsv
  $B --pass $pass --mode shipped --secs $secs --jobs 3 --seed 0x$seed > $O/run_${n}_$pass.log 2>&1; rc=$?
  echo -e "$(date -u +%FT%TZ)\t$n\t$pass\t0x$seed\trc=$rc" >> $O/results.tsv
  [ $rc -ne 0 ] && echo "FINDING or failure in round $n ($pass, seed 0x$seed): $O/run_${n}_$pass.log" >> $O/FINDINGS
done
echo "SIGBATCH_SHORT_DONE $(date -u +%FT%TZ)" >> $O/results.tsv
