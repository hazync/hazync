#!/bin/bash
# cost_cap_engine.sh <product host> <hzengine (CPU build)> <core keys> <block json> <out dir>: hazync#832 on the engine.
# OpenVM's metered-cost execution stops a run past its cap and returns success with no journal; hzengine must fail it
# loudly (COST_CAP_MARK) and the host must re-split the chunk and go on, as for out-of-memory (#794). The cap is made
# reachable on an ordinary block with hzengine's test hook HZ_COST_CAP (lowers the cap; CPU build only):
#   1. the block as ONE chunk, exported and executed without a cap (control): EXECUTE_OK, its engine cost C;
#   2. the same chunk executed with HZ_COST_CAP = 2/5 C: hzengine exits non-zero naming the cap, no EXECUTE_OK;
#   3. libzync-hints on the block as one chunk with the same cap: the host re-splits on the cost cap and finishes.
# Prints COST_CAP_OK only if all three hold.
set -uo pipefail
H=$(readlink -f "${1:?host}"); E=$(readlink -f "${2:?hzengine}"); K=$(readlink -f "${3:?core keys}"); B=$(readlink -f "${4:?block json}")
O=${5:?out dir}; mkdir -p "$O"; O=$(readlink -f "$O")
Z=$(cd "$(dirname "$0")/../.." && pwd)
for v in $(compgen -e | grep '^HAZYNC_\|^HZ_'); do unset "$v"; done
export HAZYNC_PROFILE_LAYOUT=cost HAZYNC_CHUNKS=1 HAZYNC_HINT_THREADS=${THREADS:-2} HAZYNC_ENGINE="$E" HAZYNC_ENGINE_KEYS="$K" HAZYNC_BLOCK="$B"
export HAZYNC_COINLOG_TXCOUNTS=$Z/experimental/libzync-bench/cost/txcounts.txt
bad=0
ok() { echo "PASS $*"; }
no() { echo "WRONG $*"; bad=$((bad + 1)); }

rm -rf "$O/x" "$O"/*.lzb*
"$H" engine-export "$O/x" > "$O/export.log" 2>&1
C=$(cat "$O/x/chunk_00.cycles" 2>/dev/null || echo 0)
if [ "$C" -gt 0 ] && "$E" execute --dir "$K" --input "$O/x/chunk_00.in" > "$O/nocap.log" 2>&1 && grep -q '^EXECUTE_OK' "$O/nocap.log"; then
  ok "1. one chunk, no cap: EXECUTE_OK, engine cost $C"
else no "1. one chunk, no cap (export cost '$C')"; fi

CAP=$((C * 2 / 5))
HZ_COST_CAP=$CAP "$E" execute --dir "$K" --input "$O/x/chunk_00.in" > "$O/cap.log" 2>&1; rc=$?
if [ $rc != 0 ] && grep -q 'GUEST STOPPED AT THE COST CAP' "$O/cap.log" && ! grep -q '^EXECUTE_OK' "$O/cap.log"; then
  ok "2. the same chunk under a cap of $CAP: refused loudly (exit $rc): $(grep -o 'GUEST STOPPED AT THE COST CAP[^;]*' "$O/cap.log" | head -1 | cut -c1-140)"
else no "2. the same chunk under a cap of $CAP: exit $rc, $(grep -c 'GUEST STOPPED AT THE COST CAP' "$O/cap.log") cap lines"; fi

HZ_COST_CAP=$CAP "$H" libzync-hints "$O/capped.lzb" > "$O/hints.log" 2>&1; rc=$?
n=$(grep -c "was stopped at the engine's cost cap (#832): re-split" "$O/hints.log")
if [ $rc = 0 ] && [ "$n" -ge 1 ] && grep -q 'were re-split' "$O/hints.log" && [ -s "$O/capped.lzb" ]; then
  ok "3. libzync-hints under the cap: $n re-split(s), finished ($(grep -o 'chunks ran out[^:]*' "$O/hints.log" | head -1))"
else no "3. libzync-hints under the cap: exit $rc, $n re-split(s)"; grep -a 'panicked\|rror' "$O/hints.log" | head -3; fi

if [ $bad = 0 ]; then echo COST_CAP_OK; else echo "COST_CAP_FAILED ($bad)"; exit 1; fi
