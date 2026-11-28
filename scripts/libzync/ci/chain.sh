#!/bin/bash
# libzync CI on the ENGINE (CUTOVER C8.5, 28.11.2026): mainnet from genesis in the host's engine DEV MODE
# (HAZYNC_ENGINE_DEV=1 on a METERING image, the core guest with bench-noverify: every guest executed on hzengine and its
# claims checked, nothing proved; nothing it writes passes as a proof, engine_backend::dev), then the tests built on it.
#   1. mainnet 1..N from genesis; the coin log and block forest equal two independent Python implementations; the
#      guest's undo hash equals undo_ref.py on every block with inputs; the genesis anchor is the pinned one;
#   2. leaf bundles: prep 1..N writes them, its states equal the dev run's; the last LEAVES blocks executed from their
#      bundles alone (an empty block dir but the block's own file) join with the linear block before them to exactly
#      the linear block N's journal;
#   3. joins: N leaves (each a base step on the linear run's state before it) in a balanced tree == the linear block N;
#      a gap, swapped order, the same block twice, a tampered anchor refused with the guest's own message;
#   4. prep continued under another image id re-stamps and stays byte-identical; a crash between the trie flush and its
#      marker restarts from the trie's height (and its control).
# Moved out of CI with C8.5 (engine/C8_PLAN.md, "C8.5"): the coordinator + stock worker test (verify-any refusals of
# RISC Zero FakeReceipts) and the RISC Zero board handover rehearsal. Their engine evidence is a real proof run:
# engine/results/board_dryrun (the board on the engine, prove / fold / verify-any refusals) and
# engine/results/handover_step1..3 (the engine's in-guest handover).
# N (default 200; CI 200, the scheduled run too): the chain's length. LEAVES (default 3).
# usage: chain.sh <mainnet host> <hzengine> <metering keys dir (core-meter)> <out dir>
. "$(dirname "$0")/lib.sh"
H=$(readlink -f "${1:?mainnet host}"); E=$(readlink -f "${2:?hzengine}"); KM=$(readlink -f "${3:?metering keys}")
O=${4:?out dir}; mkdir -p "$O"; O=$(readlink -f "$O")
N=${N:-200}; LEAVES=${LEAVES:-3}
for v in $(compgen -e | grep '^HAZYNC_'); do [ "$v" = HAZYNC_HINT_THREADS ] || unset "$v"; done
[ -e "$KM/BENCH_NOVERIFY" ] || { echo "chain.sh: $KM is not a metering image (no BENCH_NOVERIFY): dev mode refuses it"; exit 1; }
export HAZYNC_ENGINE=$E HAZYNC_ENGINE_KEYS=$KM HAZYNC_ENGINE_DEV=1
export HAZYNC_PROFILE_LAYOUT=cost HAZYNC_CHUNKS=1 HAZYNC_HINT_THREADS=${HAZYNC_HINT_THREADS:-2}
$H method-id | head -1

step "1. mainnet 1..$N from genesis (engine dev mode)"
M=$O/m$N; rm -rf "$M"
HAZYNC_COINLOG_SAVE_EACH=1 $H libzync-prove-range 1 "$N" "$T/mainnet" genesis "$M" > "$O/m$N.log" 2>&1; echo "exit $?"
want "$O/m$N.log" "LZ_PROVE_RANGE_DONE 1..=$N" "prove-range 1..$N finished"
want "$O/m$N.log" "(ENGINE DEV MODE: executions, not proofs)" "the run was the engine's dev mode"
none "$O/m$N.log" "panicked" "no guest or host panic"
STATES_OUT=$O/m${N}_states.jsonl python3 "$Z/scripts/libzync/coinlog_ref.py" "$T/mainnet" "$N" "$M/state_$N.json" > "$O/coinlog_ref.log" 2>&1
want "$O/coinlog_ref.log" "COINLOG_REF_MATCH" "coin log == coinlog_ref.py"
python3 "$Z/scripts/libzync/block_forest_ref.py" check "$T/mainnet/hashes.txt" "$O/m${N}_states.jsonl" "$M/state_$N.json" --undo-from 1 "$T/mainnet" > "$O/forest_ref.log" 2>&1
want "$O/forest_ref.log" "BLOCK_FOREST_OK" "block forest (undo-data commitment in leaves 1..$N) == block_forest_ref.py"
# the control: the same forest without the commitment (the pre-undo leaf format) must NOT match
python3 "$Z/scripts/libzync/block_forest_ref.py" check "$T/mainnet/hashes.txt" "$O/m${N}_states.jsonl" "$M/state_$N.json" > "$O/forest_ref_c.log" 2>&1
want "$O/forest_ref_c.log" "BLOCK_FOREST_MISMATCH" "control: the forest without undo hashes does not match"
# the guest's undo hash of every block with inputs == undo_ref.py. The engine's guest output is in its work dir, not
# the host's: every guest log of the run is the text the reference reads.
G=$O/m${N}_guest.log; cat "$O/m$N.log" > "$G"; find "$M" -name '*.log' -path '*engine*' -print0 | sort -z | xargs -0 -r cat >> "$G"
n=0; bad=0; for h in $(python3 -c "import json;print(' '.join(str(h) for h in range(1,$N+1) if any(t['prevouts'] for t in json.load(open('$T/mainnet/block_%d.json'%h))['txs'])))"); do
  n=$((n+1)); python3 "$Z/scripts/libzync/undo_ref.py" check "$G" "$T/mainnet/block_$h.json" >> "$O/undo_ref.log" 2>&1 || bad=$((bad+1)); done
if [ "$N" -lt 170 ]; then pass "undo hash: no block of 1..$N has inputs (the first is 170)"
elif [ $n -gt 0 ] && [ $bad = 0 ]; then pass "undo hash == undo_ref.py on all $n blocks of 1..$N with inputs"
else fail "undo hash != undo_ref.py on $bad of $n blocks ($(grep -a MISMATCH "$O/undo_ref.log" | head -2))"; fi
GA=$(python3 "$Z/scripts/libzync/genesis_anchor_id.py" mainnet "$(printf '0%.0s' {1..64})" | grep -oE 'anchor_id [0-9a-f]{64}' | cut -d' ' -f2)
SA=$(python3 -c "import json;print(bytes(json.load(open('$M/state_$N.json'))['anchor_id']).hex())")
if [ -n "$GA" ] && [ "$GA" = "$SA" ]; then pass "state_$N anchor_id == the pinned genesis anchor ${GA:0:8}"; else fail "anchor_id ${SA:0:16} != genesis ${GA:0:16}"; fi

step "2. leaf bundles"
L=$O/leaf; rm -rf "$L"; mkdir -p "$L"
HAZYNC_PREP_LEAF_BUNDLES=$L/leaves HAZYNC_PREP_CHECK=$M $H libzync-prep 1 "$N" "$T/mainnet" genesis "$L/prep" > "$L/prep.log" 2>&1
want "$L/prep.log" "LZ_PREP_DONE" "prep 1..$N with bundles"
none "$L/prep.log" "PREP_MISMATCH" "prep states == the dev run's"
first=$((N - LEAVES + 1)); prev=$M/block_$((first - 1)).ovm; ok=1
for h in $(seq "$first" "$N"); do
  mkdir -p "$L/b$h"; cp "$T/mainnet/block_$h.json" "$L/b$h/"
  HAZYNC_LEAF_BUNDLE=$L/leaves/leaf_$h.bin $H libzync-prove-range "$h" "$h" "$L/b$h" leaf "$L/leaf$h" > "$L/leaf$h.log" 2>&1
  want "$L/leaf$h.log" "LZ_PROVE_RANGE_DONE $h..=$h" "leaf $h executed from its bundle alone"
  python3 - "$L/leaf$h/state_$h.json" "$M/state_$h.json" > "$L/leaf${h}_state.log" 2>&1 <<'P'
import json, sys
a, b = (json.load(open(p)) for p in sys.argv[1:])
d = [k for k in a if a[k] != b.get(k)]
print("LEAF_STATE_OK" if d == ["anchor_id"] else f"LEAF_STATE_DIFFERS {d}")
P
  want "$L/leaf${h}_state.log" "LEAF_STATE_OK" "leaf $h state == linear but anchor_id"
  $H libzync-join "$prev" "$L/leaf$h/block_$h.ovm" "$L/j$h.ovm" > "$L/j$h.log" 2>&1 || ok=0
  prev=$L/j$h.ovm
done
if [ $ok = 1 ] && cmp -s "$prev.journal" "$M/block_$N.ovm.journal"; then pass "linear $((first - 1)) + leaves $first..$N joined == linear block $N (journal)"
else fail "the joined journal is not linear block $N's (join exit ok=$ok)"; tail -3 "$L/j$N.log" | sed 's/^/    /'; fi

step "3. joins"
J=$T/mainnet P=${P:-2} bash "$B/join/test_join.sh" "$H" "$M" "$O/join" "${JOIN_N:-$N}" > "$O/join.log" 2>&1
want "$O/join.log" "JOIN_TEST_PASS" "join tree, 4 refused negatives"

step "4. prep re-stamped under another image; prep's crash rule"
H=$H J=$T/mainnet O=$O/restamp bash "$B/prep/restamp_test.sh" > "$O/restamp.log" 2>&1
want "$O/restamp.log" "RESTAMP_TEST_OK" "states and bundles byte-identical"
H=$H J=$T/mainnet O=$O/crash bash "$B/prep/crash_test.sh" > "$O/crash.log" 2>&1
want "$O/crash.log" "CRASH_TEST_OK" "a crash between the trie flush and its marker: restarts from the trie's height, coin log untouched (review 11-12 #3, #8)"
H=$H J=$T/mainnet O=$O/crash-c bash "$B/prep/crash_test.sh" --control > "$O/crash-c.log" 2>&1
want "$O/crash-c.log" "CONTROL OK" "crash test control: the script without the trie-height rule fails"
finish chain
