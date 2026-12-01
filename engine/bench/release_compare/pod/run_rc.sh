#!/bin/bash
# On the pod, after setup.sh: the same blocks on the same card, the engine first, then RISC Zero.
#   engine:    bundle/prove_loop.sh (the era benchmark's loop: prove-block at the defaults, verify, pack) -> out/times.tsv
#   RISC Zero: v0.27.1's host as engine/scripts/pod/run_multi.sh ran v0.26.0's (hints, prove-chunk x N, agg-chunks; the
#              same image 46666b6f), then `verify-any <receipt> <h>` -> out/r0_times.tsv
# One block at a time; BLOCK_TIMEOUT_S bounds each.
cd /workspace || exit 1
mkdir -p out
NAMES=$(cat bundle/names.txt)
BLOCK_TIMEOUT_S=${BLOCK_TIMEOUT_S:-3600} bash bundle/prove_loop.sh gpu bundle/hzengine keys bundle out/ovm $NAMES > out/engine_loop.log 2>&1
T=out/r0_times.tsv
printf 'height\trc\tverify\twall_s\tchunks\tchunk_s\tagg_s\tpeak_mib\tutil_pct\n' > $T
R=/workspace/r0host
for n in $NAMES; do
  h=${n#h}; O=/workspace/r0_$h; rm -rf $O; mkdir -p $O/receipts
  nvidia-smi --query-gpu=utilization.gpu,memory.used --format=csv,noheader,nounits -lms 500 > out/r0_$h.smi 2>/dev/null & SMI=$!
  (
    cd bundle/rblocks || exit 9
    export HAZYNC_BLOCK=$PWD/block_$h.json HAZYNC_PROFILE_LAYOUT=cost HAZYNC_CHUNKS=16 \
           HAZYNC_COINLOG_TXCOUNTS=$PWD/hz_txcounts.txt
    HAZYNC_HINT_THREADS=$(nproc); export HAZYNC_HINT_THREADS
    timeout "${BLOCK_TIMEOUT_S:-3600}" $R libzync-hints $O/b.lzb > $O/hints.log 2>&1 || exit 7
    export HAZYNC_LZ_HINTS=$O/b.lzb HAZYNC_RECEIPTS=$O/receipts
    NCH=$(sed -n 's/^libzync-hints: block [0-9]* \([0-9]*\) chunks.*/\1/p' $O/hints.log | tail -1)
    echo "$NCH" > $O/nch
    s=$(date +%s%N)
    for i in $(seq 0 $((${NCH:-0}-1))); do
      HAZYNC_OUT=$O/receipts/chunk_$i.hzk timeout "${BLOCK_TIMEOUT_S:-3600}" $R prove-chunk $i > $O/prove_$i.log 2>&1 || exit 1
    done
    echo $(( ($(date +%s%N)-s)/1000000 )) > $O/chunk_ms; s=$(date +%s%N)
    HAZYNC_AGG_OUT=$O/block.receipt timeout "${BLOCK_TIMEOUT_S:-3600}" $R agg-chunks > $O/agg.log 2>&1 || exit 2
    echo $(( ($(date +%s%N)-s)/1000000 )) > $O/agg_ms
  ); rc=$?
  kill $SMI 2>/dev/null; wait $SMI 2>/dev/null
  pk=$(awk -F', *' '$2+0 > m {m = $2+0} END {print m+0}' out/r0_$h.smi); ut=$(awk -F', *' '{s += $1; k++} END {if (k) printf "%.0f", s/k}' out/r0_$h.smi)
  v=99; [ $rc = 0 ] && { $R verify-any $O/block.receipt $h > out/r0_${h}_verify.log 2>&1; v=$?; }
  c=$(cat $O/chunk_ms 2>/dev/null); a=$(cat $O/agg_ms 2>/dev/null)
  w=""; [ -n "$c" ] && [ -n "$a" ] && w=$(awk -v c="$c" -v a="$a" 'BEGIN {printf "%.1f", (c+a)/1000}')
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$h" "$rc" "$v" "$w" "$(cat $O/nch 2>/dev/null)" \
    "$(awk -v c="$c" 'BEGIN {if (c != "") printf "%.1f", c/1000}')" "$(awk -v a="$a" 'BEGIN {if (a != "") printf "%.1f", a/1000}')" "$pk" "$ut" >> $T
  mkdir -p out/r0_$h; cp $O/*.log out/r0_$h/ 2>/dev/null; rm -f out/r0_$h.smi
  rm -rf $O/receipts $O/b.lzb
done
echo "rc=0" > out/RUN_DONE
