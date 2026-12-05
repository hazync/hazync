#!/bin/bash
# EXPERIMENT (branch exp/security-128; never a release). cpu_compare.sh <height> <rounds> <out dir>: one small block
# proved on CPU under both security profiles with the SAME hzengine binary, interleaved (production, exp-max,
# production, ...), so a box's drift hits both alike. Per profile: the block exported under that profile's keys
# (`host engine-export` executes on the engine under HAZYNC_ENGINE_KEYS), then <rounds> proofs with
# engine/bench/era/prove_loop.sh (wall, leaves, aggregate, peak memory, verify, pack, key pin), the packed proof (.hze,
# what a reader downloads) kept for its size. summary.tsv: one line per proof, plus each REPORT's in-process verify time.
# Environment:
#   HZENGINE        the branch's CPU hzengine (security.rs inside); HZ_SECURITY_PROFILE is set per profile here
#   HOST            the product host (engine-export), e.g. a release hazync-host-x86_64-linux-gnu
#   KEYS_PRODUCTION KEYS_EXP   each profile's image keys dir (reproduce/engine-ids.sh KEEP_KEYS=1 SECURITY_PROFILE=...)
#   TXCOUNTS        getchaintxstats pairs for the export's coin-log model (make_inputs.sh txcounts)
#   CPUS=4-15 NICE=10 BLOCK_TIMEOUT_S=7200
#   MODE=cpu|gpu (prove_loop.sh's mode; gpu on a pod: no taskset/nice, nvidia-smi sampling)
#   BUNDLE_PRODUCTION BUNDLE_EXP: unpacked bundles made elsewhere (blocks.tsv + export/h<height>): no mkblock, no export,
#     so HOST, TXCOUNTS and a node are not needed (the pod case, SECURITY_128_PLAN)
# Needs bitcoind with txindex (prover/tools/mkblock.py) unless the bundles are given. Spends nothing.
set -uo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd); REPO=$(cd "$HERE/../../.." && pwd)
H=${1:?height}; R=${2:?rounds}; O=${3:?out dir}
: "${HZENGINE:?}" "${KEYS_PRODUCTION:?}" "${KEYS_EXP:?}"
MODE=${MODE:-cpu}; CPUS=${CPUS:-4-15}; NICE=${NICE:-10}; export BLOCK_TIMEOUT_S=${BLOCK_TIMEOUT_S:-7200}
if [ "$MODE" = gpu ]; then run(){ "$@"; }; else run(){ taskset -c "$CPUS" nice -n "$NICE" "$@"; }; fi
bundle(){ if [ "$1" = production ]; then echo "${BUNDLE_PRODUCTION:-$O/bundle-production}"; else echo "${BUNDLE_EXP:-$O/bundle-exp-max}"; fi; }
say(){ echo "[$(date +%H:%M:%S)] $*"; }
mkdir -p "$O/blocks" || exit 1
B=$O/blocks/block_$H.json
if [ -z "${BUNDLE_PRODUCTION:-}" ] && [ ! -s "$B" ]; then
  : "${HOST:?}" "${TXCOUNTS:?}"
  (cd "$O/blocks" && run python3 -I "$REPO/prover/tools/mkblock.py" "$H" > "mk_$H.log" 2>&1 \
     && python3 -I "$REPO/engine/bench/era/pick.py" fix-block "block_$H.json" >> "mk_$H.log" 2>&1) || { say "mkblock failed"; exit 1; }
fi
keys(){ [ "$1" = production ] && echo "$KEYS_PRODUCTION" || echo "$KEYS_EXP"; }
for p in production exp-max; do
  X=$(bundle $p)/export/h$H
  [ -f "$X/agg.in" ] && continue
  [ -z "${BUNDLE_PRODUCTION:-}" ] || { say "$p: no $X/agg.in in the given bundle"; exit 1; }
  rm -rf "$X" "$X.lzb" "$X.lzb.work"; mkdir -p "$(dirname "$X")"
  K=$(keys $p)
  ( export HZ_SECURITY_PROFILE=$p HAZYNC_BLOCK=$B HAZYNC_PROFILE_LAYOUT=cost HAZYNC_CHUNKS=16 HAZYNC_CHUNK_TARGET=900000000 \
           HAZYNC_COINLOG_TXCOUNTS=$TXCOUNTS HAZYNC_HINT_THREADS=8 HAZYNC_ENGINE=$HZENGINE HAZYNC_ENGINE_KEYS=$K
    cd "$O/blocks" && run "$HOST" libzync-hints "$X.lzb" > "$O/hints-$p.log" 2>&1 \
      && HAZYNC_LZ_HINTS=$X.lzb run "$HOST" engine-export "$X" > "$O/export-$p.log" 2>&1 )
  grep -q ENGINE_EXPORT_DONE "$O/export-$p.log" || { say "$p: export failed (export-$p.log)"; exit 1; }
  rm -rf "$X.lzb.work"
  printf 'name\theight\n' > "$O/bundle-$p/blocks.tsv"; printf 'h%s\t%s\n' "$H" "$H" >> "$O/bundle-$p/blocks.tsv"
  say "$p: exported h$H ($(cat "$X/chunks") chunks)"
done
for r in $(seq 1 "$R"); do
  for p in production exp-max; do
    D=$O/$p/r$r; [ -f "$D/RUN_DONE" ] && continue
    say "round $r $p"; mkdir -p "$O/$p"
    HZ_SECURITY_PROFILE=$p run bash "$REPO/engine/bench/era/prove_loop.sh" "$MODE" "$HZENGINE" "$(keys $p)" "$(bundle $p)" "$D" "h$H" > "$D.log" 2>&1
    tail -1 "$D/times.tsv"
  done
done
{
  printf 'profile\tround\trc\tverify\tpack\twall_s\tleaves_s\taggregate_s\tpeak_mib\thze_bytes\tverify_in_report_s\tkey_pin\n'
  for p in production exp-max; do for r in $(seq 1 "$R"); do
    D=$O/$p/r$r; l=$(awk -F'\t' 'NR == 2' "$D/times.tsv" 2>/dev/null)
    IFS=$'\t' read -r _ rc v pk w lv ag mib _ pin <<< "$l"
    sz=$(stat -c %s "$D/h$H.hze" 2>/dev/null)
    vt=$(sed -n 's/.*final proof verified in \([0-9.]*\) s.*/\1/p' "$D/h$H.REPORT.txt" 2>/dev/null | tail -1)
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$p" "$r" "$rc" "$v" "$pk" "$w" "$lv" "$ag" "$mib" "${sz:-}" "${vt:-}" "$pin"
  done; done
} > "$O/summary.tsv"
column -t -s $'\t' "$O/summary.tsv"
