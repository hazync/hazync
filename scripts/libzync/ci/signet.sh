#!/bin/bash
# libzync CI on the ENGINE (CUTOVER C8.5, 28.11.2026): signet 1..N from genesis on the signet core guest in the host's
# engine DEV MODE (a metering image: the core guest with features signet + bench-noverify; every guest executed and its
# claims checked, nothing proved), the coin log and block forest against the independent implementations (signet's
# own consensus: the BIP325 block solution is checked per block). N default 100.
# usage: signet.sh <signet host> <hzengine> <signet metering keys dir (core-signet-meter)> <out dir>
. "$(dirname "$0")/lib.sh"
H=$(readlink -f "${1:?signet host}"); E=$(readlink -f "${2:?hzengine}"); KM=$(readlink -f "${3:?signet metering keys}")
O=${4:?out dir}; mkdir -p "$O"; O=$(readlink -f "$O"); N=${N:-100}
for v in $(compgen -e | grep '^HAZYNC_'); do [ "$v" = HAZYNC_HINT_THREADS ] || unset "$v"; done
[ -e "$KM/BENCH_NOVERIFY" ] || { echo "signet.sh: $KM is not a metering image (no BENCH_NOVERIFY): dev mode refuses it"; exit 1; }
export HAZYNC_ENGINE=$E HAZYNC_ENGINE_KEYS=$KM HAZYNC_ENGINE_DEV=1
export HAZYNC_PROFILE_LAYOUT=cost HAZYNC_CHUNKS=1 HAZYNC_HINT_THREADS=${HAZYNC_HINT_THREADS:-2}
$H method-id | head -1
step "signet 1..$N from genesis (engine dev mode)"
G=$O/s$N; rm -rf "$G"
$H libzync-prove-range 1 "$N" "$T/signet" genesis "$G" > "$O/s$N.log" 2>&1; echo "exit $?"
want "$O/s$N.log" "LZ_PROVE_RANGE_DONE 1..=$N" "prove-range 1..$N finished"
want "$O/s$N.log" "(ENGINE DEV MODE: executions, not proofs)" "the run was the engine's dev mode"
none "$O/s$N.log" "panicked" "no guest or host panic"
STATES_OUT=$O/s${N}_states.jsonl python3 "$Z/scripts/libzync/coinlog_ref.py" "$T/signet" "$N" "$G/state_$N.json" > "$O/coinlog_ref.log" 2>&1
want "$O/coinlog_ref.log" "COINLOG_REF_MATCH" "coin log == coinlog_ref.py"
python3 "$Z/scripts/libzync/block_forest_ref.py" check "$T/signet/hashes.txt" "$O/s${N}_states.jsonl" "$G/state_$N.json" --undo-from 1 "$T/signet" > "$O/forest_ref.log" 2>&1
want "$O/forest_ref.log" "BLOCK_FOREST_OK" "block forest (undo-data commitment in leaves 1..$N) == block_forest_ref.py"
finish signet
