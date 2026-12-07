#!/bin/bash
# memsafety_rounds.sh: memsafety (ASan + UBSan) over EVERY seed transaction and the garbage section, in rounds that each
# finish inside their timeout. Round s of k runs `memsafety <iters> <seed> s k <garbage>` (seed transactions s, s+k, ...;
# the garbage first), so the k rounds together cover the whole seed list once, with a fresh mutation seed each.
# A round passes only if it printed "COVERED: shard s of k" and exited 0; a round cut by its timeout prints
# "INTERRUPTED ..." (exit 3) and counts as a failure, never as coverage.
#
# usage: memsafety_rounds.sh <memsafety (asan build)> <txs.hex (mkcorpus.py --txs)> <out dir>
#   ITERS (mutants per seed, default 2000, as the long campaign), SHARDS (rounds per pass, default 16), GARBAGE
#   (garbage cases per round, default 20000), ROUND_TIMEOUT (default 3h), PASSES (times through the whole list,
#   default 1), JOBS (rounds run at once, default 1; give the runner that many cores).
# Sizing, measured on hazync-coord 07.12.2026 (one core, the asan build of this file): 296 cases/s on seed transactions
# (7,668 cases in 25.9 s: 53 seeds at ITERS=50 + 2,000 garbage), ~340 cases/s on garbage. A seed costs ITERS + ~65 cases
# (the prefixes), so the 10,484 seeds at ITERS=2000 are ~21.6 M cases, ~20 h on one core: 16 rounds of ~1.35 M cases,
# ~76 min each at that rate, leave a 3 h timeout more than 2x headroom on a loaded box.
# The long campaign of 02-04.12.2026 ran ITERS=2000 over all seeds in ONE round under `timeout 3h`: every round was cut
# in the head of the seed list and none reached the garbage (engine/results/fuzz_long_3f300611, coverage gap 1).
# Out (use a fresh dir: the verdict reads every line of results.tsv): <out>/mem_<pass>_<s>.log, <out>/results.tsv (one line per round: cases, findings, wall), <out>/FINDINGS on any failure.
set -u
B=$(readlink -f "${1:?memsafety binary}"); T=$(readlink -f "${2:?txs.hex}"); O=${3:?out dir}; mkdir -p "$O"; O=$(readlink -f "$O")
ITERS=${ITERS:-2000}; SHARDS=${SHARDS:-16}; GARBAGE=${GARBAGE:-20000}; ROUND_TIMEOUT=${ROUND_TIMEOUT:-3h}; PASSES=${PASSES:-1}; JOBS=${JOBS:-1}
export ASAN_OPTIONS=${ASAN_OPTIONS:-abort_on_error=1:detect_leaks=0} UBSAN_OPTIONS=${UBSAN_OPTIONS:-halt_on_error=1:print_stacktrace=1}
round() { # round <pass> <shard>: one round, its line in results.tsv, FINDINGS on failure
  local p=$1 s=$2 seed L t0 rc n f cov
  seed=$(od -An -N8 -tx8 /dev/urandom | tr -d ' '); L=$O/mem_${p}_$s.log; t0=$(date +%s)
  timeout "$ROUND_TIMEOUT" "$B" "$ITERS" "$seed" "$s" "$SHARDS" "$GARBAGE" < "$T" > "$L" 2>&1; rc=$?
  n=$(grep -aoE '^[0-9]+ cases:' "$L" | tail -1 | cut -d' ' -f1); f=$(grep -aoE '[0-9]+ SANITIZER/OTHER FINDINGS' "$L" | tail -1 | cut -d' ' -f1)
  cov=$(grep -ac "^COVERED: shard $s of $SHARDS," "$L")
  printf '%s\tpass %s\tshard %s/%s\tseed %s\trc=%s\tcases=%s\tfindings=%s\tcovered=%s\tsecs=%s\n' "$(date -u +%FT%TZ)" "$p" "$s" "$SHARDS" \
    "$seed" "$rc" "${n:-?}" "${f:-?}" "$cov" "$(( $(date +%s) - t0 ))" >> "$O/results.tsv"
  if [ "$rc" -ne 0 ] || [ "$cov" -ne 1 ]; then echo "pass $p shard $s/$SHARDS seed $seed rc=$rc covered=$cov: $L" >> "$O/FINDINGS"; else gzip -f "$L"; fi
}
for p in $(seq 1 "$PASSES"); do
  for s in $(seq 0 $((SHARDS - 1))); do
    round "$p" "$s" &
    while [ "$(jobs -rp | wc -l)" -ge "$JOBS" ]; do wait -n; done
  done
done
wait
# the verdict from results.tsv, so it holds whatever order the rounds finished in
want=$((PASSES * SHARDS))
got=$(awk -F'\t' -v k="$SHARDS" '$3 ~ ("/" k "$") && $5 == "rc=0" && $8 == "covered=1"' "$O/results.tsv" | wc -l)
cases=$(awk -F'\t' -v k="$SHARDS" '$3 ~ ("/" k "$") {split($6, a, "="); n += a[2]} END {print n + 0}' "$O/results.tsv")
if [ "$got" -ge "$want" ] && [ ! -s "$O/FINDINGS" ]; then
  echo "memsafety rounds: $PASSES pass(es) x $SHARDS shards, $cases cases, ALL COVERED, 0 findings" | tee -a "$O/results.tsv"; exit 0
fi
echo "memsafety rounds: $got of $want rounds covered and clean, $cases cases: FAILED (see $O/FINDINGS)" | tee -a "$O/results.tsv"; exit 1
