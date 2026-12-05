#!/bin/bash
# faithful.sh: is the native build the engine guest? Every guest execution of two recorded workloads runs on BOTH the
# real engine (hzengine, the metering images, dev mode) and the native build (native_engine.py TEE mode); the host
# follows the real engine's answers, and each execution's outcome, journal bytes, panic site and guest log lines are
# compared (tee.jsonl, one line per execution).
#   1. coin_match_stageB: the 12 mainnet leaf bundles (engine/results/coin_match_stageB, branch results/coin-match-stageB)
#   2. the core-rules rig: 97 crafted regtest cases vs Bitcoin Core 28.0 (scripts/libzync/ci/rig.sh)
# usage: faithful.sh <hosts dir (libzync-hosts artifact: host_m host_reg hzengine keys/)> <native keys dir (mainnet)>
#                    <native keys dir (regtest)> <stage B inputs dir (leaf_<h>.bin)> <bitcoind 28.0> <Core 28.0 tree> <out>
set -u
HD=$(readlink -f "$1"); NKM=$(readlink -f "$2"); NKR=$(readlink -f "$3"); IN=$(readlink -f "$4"); BD=$(readlink -f "$5"); CS=$(readlink -f "$6")
O=$7; mkdir -p "$O"; O=$(readlink -f "$O")
E=$(cd "$(dirname "$0")" && pwd); Z=$(cd "$E/../../.." && pwd)
for v in $(compgen -e | grep '^HAZYNC_'); do unset "$v"; done
export HZ_TEE_ENGINE=$HD/hzengine HAZYNC_ENGINE=$E/native_engine.py HAZYNC_ENGINE_DEV=1
c_free() { df -BG --output=avail /mnt/c 2>/dev/null | tail -1 | tr -d ' G'; }
if [ -z "${SKIP_STAGEB:-}" ]; then
  mkdir -p "$O/stageB"
  for h in 170 1000 100000 200000 270000 280000 290000 300000 400000 481824 500000 550000; do
    [ "$(c_free)" -lt 25 ] && { echo "C: below 25 GB: stop"; exit 1; }
    rm -rf "$O/stageB/o$h"
    HAZYNC_ENGINE_KEYS=$NKM HZ_TEE_KEYS=$HD/keys/core-meter HZ_TEE_LOG=$O/stageB/tee_$h.jsonl HAZYNC_LEAF_BUNDLE=$IN/leaf_$h.bin \
      nice -n 10 "$HD/host_m" libzync-prove-range "$h" "$h" "$O/stageB/o$h" leaf "$O/stageB/o$h" > "$O/stageB/b$h.log" 2>&1
    echo "STAGEB $h rc=$? executions=$(wc -l < "$O/stageB/tee_$h.jsonl") match=$(grep -c '"MATCH": true' "$O/stageB/tee_$h.jsonl")"
  done
fi
if [ -z "${SKIP_RIG:-}" ]; then
  # rig.sh as CI runs it; its "metering keys" are the native keys (BENCH_NOVERIFY), the tee engine gets the real ones
  HZ_TEE_KEYS=$HD/keys/core-regtest-meter HZ_TEE_LOG=$O/rig_tee.jsonl nice -n 10 "$Z/scripts/libzync/ci/rig.sh" "$HD/host_reg" "$E/native_engine.py" "$NKR" "$BD" "$CS" "$O/rig" > "$O/rig.out" 2>&1
  echo "RIG rc=$? executions=$(wc -l < "$O/rig_tee.jsonl") match=$(grep -c '"MATCH": true' "$O/rig_tee.jsonl")"; grep -a 'PASS\|FAIL' "$O/rig.out" | tail -3
fi
echo FAITHFUL_DONE
