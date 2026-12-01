#!/bin/bash
# prove_loop.sh <gpu|cpu> <hzengine> <keys dir> <bundle dir> <out dir> [name...]: prove every block of an unpacked era
# bundle (<bundle dir>/blocks.tsv, in its order, or the names given) with `hzengine prove-block` at the engine's
# defaults, one at a time, and time each one the same way on a GPU pod (run_card.py) and on a CPU box (cpu.sh).
# Per block, in <out dir>: <name>.log (tail), <name>.REPORT.txt (chunk / trie / aggregate times), <name>.hze (the block
# proof as the readers' file, `hzengine pack`, checked by the readers' verifier there), <name>.verify.log, <name>.pack.log
# and one line in times.tsv:
#   name rc verify pack wall_s leaves_s aggregate_s peak_mib util_pct key_pin
# peak_mib / util_pct: GPU memory used and mean utilisation from nvidia-smi every 500 ms (gpu), or the prover's peak
# resident memory from /usr/bin/time and its mean CPU % (cpu). A block already in times.tsv is skipped (resumable).
# BLOCK_TIMEOUT_S (default 3600) bounds one block; a failed block is recorded and the loop goes on. RUN_DONE at the end.
# EXPECT_PIN: the pinned key's SHA-256; pack's key_pin is recorded and compared (pin_ok in pins.tsv).
set -u
MODE=${1:?gpu|cpu}; HZ=${2:?hzengine}; KEYS=${3:?keys}; B=${4:?bundle dir}; O=${5:?out dir}; shift 5
TMO=${BLOCK_TIMEOUT_S:-3600}
mkdir -p "$O" || exit 1
T=$O/times.tsv
[ -f "$T" ] || printf 'name\trc\tverify\tpack\twall_s\tleaves_s\taggregate_s\tpeak_mib\tutil_pct\tkey_pin\n' > "$T"
if [ "$MODE" = gpu ]; then
  {
    nvidia-smi --query-gpu=name,driver_version,memory.total,compute_cap,pci.bus_id --format=csv,noheader
    echo "cuda_driver_api $(nvidia-smi | sed -n 's/.*CUDA Version: *\([0-9.]*\).*/\1/p' | head -1)"
    echo "gpu_count $(nvidia-smi -L | wc -l)"
  } > "$O/device.txt" 2>&1
else
  {
    lscpu | sed -n 's/^Model name: *//p' | head -1
    echo "cpus_allowed $(nproc) ($(taskset -pc $$ 2>/dev/null | sed 's/.*: //'))"
    echo "mem_total_kib $(awk '/MemTotal/ {print $2}' /proc/meminfo)"
  } > "$O/device.txt" 2>&1
fi
echo "hzengine $(sha256sum "$HZ" | cut -c1-64)" >> "$O/device.txt"
if [ $# -gt 0 ]; then NAMES=("$@"); else mapfile -t NAMES < <(awk -F'\t' 'NR > 1 && $1 != "" {print $1}' "$B/blocks.tsv"); fi
TIMEV=""; [ -x /usr/bin/time ] && [ -z "${NO_TIMEV:-}" ] && TIMEV=/usr/bin/time   # NO_TIMEV=1: the fallback (tests)
# tree_rss <pid>: resident KiB of the process and all its descendants
tree_rss(){ local s c; s=$(awk '/^VmRSS/ {print $2}' "/proc/$1/status" 2>/dev/null); s=${s:-0}
  for c in $(pgrep -P "$1"); do s=$((s + $(tree_rss "$c"))); done; echo "$s"; }
for n in "${NAMES[@]}"; do
  awk -F'\t' -v n="$n" '$1 == n {f=1} END {exit !f}' "$T" && continue
  X=$B/export/$n; [ -f "$X/agg.in" ] || { printf '%s\t%s\t\t\t\t\t\t\t\t\n' "$n" "no-export" >> "$T"; continue; }
  rm -rf "${O:?}/$n"; SMI=""
  if [ "$MODE" = gpu ]; then
    nvidia-smi --query-gpu=utilization.gpu,memory.used --format=csv,noheader,nounits -lms 500 > "$O/$n.smi" 2>/dev/null & SMI=$!
  fi
  s=$(date +%s%N)
  if [ -n "$TIMEV" ]; then
    timeout "$TMO" "$TIMEV" -v -o "$O/$n.rusage" "$HZ" prove-block --dir "$KEYS" --export "$X" --out "$O/$n" > "$O/$n.full.log" 2>&1; rc=$?
  else
    # no /usr/bin/time (hazync-coord has none): the process tree's resident memory sampled every second (cpu)
    timeout "$TMO" "$HZ" prove-block --dir "$KEYS" --export "$X" --out "$O/$n" > "$O/$n.full.log" 2>&1 & P=$!
    pkr=0
    if [ "$MODE" = cpu ]; then
      while kill -0 "$P" 2>/dev/null; do r=$(tree_rss "$P"); [ "$r" -gt "$pkr" ] && pkr=$r; sleep 0.5; done
    fi
    wait "$P"; rc=$?
  fi
  w=$(( ($(date +%s%N) - s) / 1000000 ))
  [ -n "$SMI" ] && { kill "$SMI" 2>/dev/null; wait "$SMI" 2>/dev/null; }
  if [ "$MODE" = gpu ]; then
    # numeric max (engine/results/gpu_a40_memory: a text compare once called "673" larger than "6643")
    pk=$(awk -F', *' '$2+0 > m {m = $2+0} END {print m+0}' "$O/$n.smi" 2>/dev/null)
    ut=$(awk -F', *' '{s += $1; k++} END {if (k) printf "%.0f", s/k}' "$O/$n.smi" 2>/dev/null)
  elif [ -z "$TIMEV" ]; then
    pk=$((pkr / 1024)); ut=""
  else
    pk=$(awk -F': ' '/Maximum resident set size/ {printf "%.0f", $2/1024}' "$O/$n.rusage" 2>/dev/null)
    ut=$(awk -F': ' '/Percent of CPU this job got/ {gsub(/%/, "", $2); print $2}' "$O/$n.rusage" 2>/dev/null)
  fi
  v=99; p=99; pin=""
  if [ "$rc" = 0 ]; then
    "$HZ" verify --dir "$KEYS" --proof "$O/$n/block" > "$O/$n.verify.log" 2>&1; v=$?
    "$HZ" pack --dir "$KEYS" --proof "$O/$n/block" --out "$O/$n.hze" > "$O/$n.pack.log" 2>&1; p=$?
    pin=$(sed -n 's/^key_pin \([0-9a-f]\{64\}\).*/\1/p' "$O/$n.pack.log" | head -1)
  fi
  cp "$O/$n/REPORT.txt" "$O/$n.REPORT.txt" 2>/dev/null
  # "block: leaves X s + aggregate Y s = Z s" (engine/host/src/block.rs)
  lv=$(sed -n 's/^block: leaves \([0-9.]*\) s + aggregate \([0-9.]*\) s.*/\1/p' "$O/$n.REPORT.txt" 2>/dev/null | tail -1)
  ag=$(sed -n 's/^block: leaves \([0-9.]*\) s + aggregate \([0-9.]*\) s.*/\2/p' "$O/$n.REPORT.txt" 2>/dev/null | tail -1)
  tail -n 200 "$O/$n.full.log" > "$O/$n.log"; rm -f "$O/$n.full.log" "$O/$n.smi"
  rm -rf "${O:?}/$n"                     # the chunk / trie / block proof JSONs: the block's proof is kept as <name>.hze
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$n" "$rc" "$v" "$p" "$(awk -v w="$w" 'BEGIN {printf "%.3f", w/1000}')" \
    "${lv:-}" "${ag:-}" "${pk:-}" "${ut:-}" "${pin:-}" >> "$T"
  if [ -n "${EXPECT_PIN:-}" ]; then printf '%s\t%s\n' "$n" "$([ "$pin" = "$EXPECT_PIN" ] && echo pin_ok || echo pin_BAD)" >> "$O/pins.tsv"; fi
  echo "BLOCKDONE $n rc=$rc verify=$v pack=$p wall_ms=$w"
done
date -u +%s > "$O/RUN_DONE"
echo RUN_DONE
