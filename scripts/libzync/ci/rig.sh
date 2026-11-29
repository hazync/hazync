#!/bin/bash
# libzync CI on the ENGINE (CUTOVER C8.5, 28.11.2026): the guest against Bitcoin Core itself. The rig
# (experimental/libzync-bench/core_rules/rig.py): a real Bitcoin Core 28.0 bitcoind on regtest and the regtest core guest
# are given the same crafted blocks (built with Core's own test_framework), one per rule; Core's submitblock answer is
# the reference and every case must agree, accept or reject. The guest runs in the host's engine DEV MODE (a metering
# image: the core guest with features regtest + bench-noverify; every guest executed and its claims checked, nothing
# proved). On the engine the guest's own output is in the engine's work dir, so the verdicts are read by
# engine/scripts/rig_reclassify.py (rig.py's own rules on the host's text plus each case's guest logs).
# RIG_ONLY=a,b,c runs those cases only (the base chain is built in full); unset, every case must run and AGREE.
# RIG_SHARD=i/k (CI's matrix) sets RIG_ONLY to cases i, i+k, i+2k, ... of rig.py's list: the k shards run every case once.
# Moved out of CI with C8.5 (engine/C8_PLAN.md): the RISC Zero handover O -> N on the rig's chain (handover/run.sh, a
# RISC Zero receipt handover); the engine's handover is in-guest, its evidence engine/results/handover_step1..3.
# usage: rig.sh <regtest host> <hzengine> <regtest metering keys dir (core-regtest-meter)> <bitcoind 28.0> <Core 28.0 source tree> <out dir>
. "$(dirname "$0")/lib.sh"
H=$(readlink -f "${1:?regtest host}"); E=$(readlink -f "${2:?hzengine}"); KM=$(readlink -f "${3:?regtest metering keys}")
BD=$(readlink -f "${4:?bitcoind}"); CS=$(readlink -f "${5:?Core source}"); O=${6:?out dir}; mkdir -p "$O"; O=$(readlink -f "$O")
for v in $(compgen -e | grep '^HAZYNC_'); do unset "$v"; done
[ -e "$KM/BENCH_NOVERIFY" ] || { echo "rig.sh: $KM is not a metering image (no BENCH_NOVERIFY): dev mode refuses it"; exit 1; }
export HAZYNC_ENGINE=$E HAZYNC_ENGINE_KEYS=$KM HAZYNC_ENGINE_DEV=1
"$BD" -version | head -1; $H method-id | head -1

if [ -n "${RIG_SHARD:-}" ]; then
  RIG_ONLY=$(python3 - "$B/core_rules/rig.py" "$RIG_SHARD" <<'P'
import re, sys
i, k = (int(x) for x in sys.argv[2].split("/")); assert 0 <= i < k
names = re.findall(r"^def c_(\w+)\(", open(sys.argv[1]).read(), re.M)
print(",".join(names[i::k]))
P
) || { echo "rig.sh: RIG_SHARD=$RIG_SHARD is not i/k"; exit 1; }
  export RIG_ONLY; echo "shard $RIG_SHARD: $(tr ',' '\n' <<< "$RIG_ONLY" | grep -c .) cases"
fi
step "rig vs Bitcoin Core 28.0 (regtest, engine dev mode)"
rm -rf "$O/rig"; mkdir -p "$O/rig"
RIG_COINLOG=1 BITCOIND=$BD HZ_CORE_SRC=$CS PYTHONUNBUFFERED=1 RIG_VERBOSE=1 python3 "$B/core_rules/rig.py" "$H" "$O/rig" > "$O/rig.log" 2>&1
echo "rig.py exit $?"; grep -a '^RIG [0-9]* cases' "$O/rig.log" | tail -1
python3 "$Z/engine/scripts/rig_reclassify.py" "$O/rig.log" "$O/rig/out" > "$O/reclassified.txt" 2>&1
L=$(grep -a ' cases ran: ' "$O/reclassified.txt" | tail -1); echo "$L"
all=$(grep -c '^def c_' "$B/core_rules/rig.py")
if [ -n "${RIG_ONLY:-}" ]; then want_n=$(tr ',' '\n' <<< "$RIG_ONLY" | grep -c .); else want_n=$all; fi
ran=$(sed -n 's/^\([0-9]*\) of [0-9]* cases ran: .*/\1/p' <<< "$L")
agree=$(sed -n 's/.* cases ran: .*AGREE \([0-9]*\).*/\1/p' <<< "$L")
if [ -n "$ran" ] && [ "$ran" = "$want_n" ] && [ "$agree" = "$want_n" ] && [ "$L" = "$ran of $all cases ran: AGREE $agree" ]; then
  pass "rig: $agree / $want_n cases agree with Core (of the rig's $all)"
else fail "rig: '$L' (want $want_n of $all ran, every one AGREE)"; grep -av '^AGREE' "$O/reclassified.txt" | head -10 | sed 's/^/    /'; fi
finish rig
