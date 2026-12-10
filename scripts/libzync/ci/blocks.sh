#!/bin/bash
# libzync CI on the ENGINE (CUTOVER C8.5, 28.11.2026): real blocks. Core's own vectors are vectors.sh (sharded).
#   1. edge blocks, each valid: the first retarget, both BIP30 repeats, activation boundaries, the largest legacy
#      transaction (364292), segwit activation (481824). Per block: libzync-hints, then engine-export (every chunk and
#      the trie EXECUTED on the core image), then the aggregate executed on the metering image (bench-noverify:
#      env::verify accepts the children without proofs; engine/results/edge_blocks);
#   2. negative tests on block 962,000 against RISC Zero's RECORDED verdicts (engine/scripts/negatives_engine.py,
#      engine/results/negatives_962000), each beside a passing control;
#   3. the undo-data commitment (docs/libzync/UNDO.md): the guest's undo hash of each edge block == undo_ref.py, and its
#      control (a reference without the coinbase flag disagrees on 185956).
#   4. hazync#816: block 962,000 split so that transactions straddle chunks (a taproot one among them); the honest block
#      valid, and a wrong or missing prevout in a split run refused (engine/scripts/split_prevouts_engine.py).
# usage: blocks.sh <mainnet host> <hzengine> <core keys dir> <metering keys dir (core-meter)> <out dir>
. "$(dirname "$0")/lib.sh"
H=$(readlink -f "${1:?mainnet host}"); E=$(readlink -f "${2:?hzengine}"); K=$(readlink -f "${3:?core keys}"); KM=$(readlink -f "${4:?metering keys}")
O=${5:?out dir}; mkdir -p "$O"; O=$(readlink -f "$O")
for v in $(compgen -e | grep '^HAZYNC_'); do [ "$v" = HAZYNC_HINT_THREADS ] || unset "$v"; done
[ ! -e "$K/BENCH_NOVERIFY" ] && [ -e "$KM/BENCH_NOVERIFY" ] || { echo "blocks.sh: want the core image and a metering image"; exit 1; }
export HAZYNC_PROFILE_LAYOUT=cost HAZYNC_HINT_THREADS=${HAZYNC_HINT_THREADS:-2}
# engine-export models the coin log around each block from real transaction counts (lz::cl_synth)
export HAZYNC_COINLOG_TXCOUNTS=$Z/experimental/libzync-bench/cost/txcounts.txt
EDGE="2016 91842 91880 185956 227931 363725 364292 388381 419328 481824"
blk() { local f=$T/edge/block_$1.json; [ -f "$f" ] || f=$Z/prover/testdata/boundaries/block_$1.json; echo "$f"; }
strip() { sed 's/\x1b\[[0-9;]*m//g'; }

step "1. edge blocks"
for h in $EDGE; do
  f=$(blk "$h"); X=$O/x$h; rm -rf "$X"
  HAZYNC_ENGINE=$E HAZYNC_ENGINE_KEYS=$K HAZYNC_BLOCK=$f $H libzync-hints "$O/edge_$h.lzb" > "$O/edge_$h.hints.log" 2>&1; hrc=$?
  HAZYNC_ENGINE=$E HAZYNC_ENGINE_KEYS=$K HAZYNC_BLOCK=$f HAZYNC_LZ_HINTS=$O/edge_$h.lzb $H engine-export "$X" > "$O/edge_$h.export.log" 2>&1; xrc=$?
  arc=1; [ $hrc = 0 ] || xrc="hints exit $hrc"; if [ "$xrc" = 0 ] && [ -f "$X/agg.in" ]; then
    "$E" execute --dir "$KM" --input "$X/agg.in" --self-id --journal "$X/agg.j" --log "$X/agg.guest.log" > "$O/edge_$h.agg.log" 2>&1; arc=$?; fi
  # edge_<h>.log: what undo_ref.py reads (the guest's "undo: block" line is in the aggregate's log). The export's own
  # log holds its collect run, which ends in COLLECT_EXIT (a panic line) by design: the aggregate is judged on its own.
  cat "$O/edge_$h.agg.log" "$X/agg.guest.log" 2>/dev/null | strip > "$O/edge_$h.log"
  if [ "$xrc" = 0 ] && [ $arc = 0 ] && grep -aq '^EXECUTE_OK' "$O/edge_$h.agg.log" && [ -s "$X/agg.j" ] && ! grep -aq 'INVALID\|panicked' "$O/edge_$h.log"; then
    pass "edge $h valid ($(cat "$X/chunks" 2>/dev/null) chunks; aggregate journal $(stat -c %s "$X/agg.j") B)"
  else fail "edge $h (export exit $xrc, aggregate exit $arc)"; grep -a 'INVALID\|panicked\|rror' "$O/edge_$h.log" | head -2 | sed 's/^/    /'; fi
done

step "2. negative tests on block 962,000 (against RISC Zero's recorded verdicts)"
python3 "$Z/engine/scripts/negatives_engine.py" "$H" "$E" "$K" "$KM" "$Z/prover/block_962000.json" "$O/neg" > "$O/neg.log" 2>&1
cat "$O/neg.log"
want "$O/neg.log" "NEGATIVES_ENGINE_OK" "every negative refused, every control passed"

step "3. the undo-data commitment (docs/libzync/UNDO.md): the guest's undo hash == undo_ref.py"
# the edge blocks above; 185956 spends coins created in the same block
for h in $EDGE; do
  python3 "$Z/scripts/libzync/undo_ref.py" check "$O/edge_$h.log" "$(blk "$h")" > "$O/undo_$h.log" 2>&1 \
    && pass "undo $h: $(cut -c1-120 "$O/undo_$h.log")" || fail "undo $h: $(cat "$O/undo_$h.log")"
done
# the control: a reference that drops the coinbase flag must disagree on a block that spends a coinbase coin
python3 - "$Z/scripts/libzync/undo_ref.py" "$O/edge_185956.log" "$(blk 185956)" > "$O/undo_control.log" 2>&1 <<'P'
import importlib.util, json, re, sys
s = importlib.util.spec_from_file_location("u", sys.argv[1]); m = importlib.util.module_from_spec(s); s.loader.exec_module(m)
j = json.load(open(sys.argv[3]))
assert any(p["coin_is_coinbase"] & 1 for t in j["txs"] for p in t["prevouts"]), "block spends no coinbase coin"
for t in j["txs"]:
    for p in t["prevouts"]: p["coin_is_coinbase"] = 0
bad = m.undo_hash(j)[0].hex()
got = re.search(r"undo: block 185956 inputs \d+ hash ([0-9a-f]{64})", open(sys.argv[2], errors="replace").read()).group(1)
print("UNDO_CONTROL_OK" if bad != got else "UNDO_CONTROL_BLIND")
P
want "$O/undo_control.log" "UNDO_CONTROL_OK" "control: a reference without the coinbase flag disagrees with the guest on 185956"
step "the engine's metered-cost cap (hazync#832): a run stopped by it fails loudly, and the host re-splits"
THREADS=$HAZYNC_HINT_THREADS bash "$Z/engine/scripts/cost_cap_engine.sh" "$H" "$E" "$K" "$Z/prover/block_962000.json" "$O/costcap" > "$O/costcap.log" 2>&1
cat "$O/costcap.log"
want "$O/costcap.log" "COST_CAP_OK" "one chunk executes; under a lowered cap it is refused naming the cap; libzync-hints re-splits and finishes"
step "4. split transactions carry only their own prevouts (hazync#816): 962,000 split across chunks, and each wrong or missing prevout refused"
python3 "$Z/engine/scripts/split_prevouts_engine.py" "$H" "$E" "$K" "$KM" "$Z/prover/block_962000.json" "$O/split" > "$O/split.log" 2>&1
cat "$O/split.log"
want "$O/split.log" "SPLIT_PREVOUTS_OK" "the honest block valid with split runs; omit, script, amount, state and digest each refused"
finish blocks
