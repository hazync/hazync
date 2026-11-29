#!/bin/bash
# segwit_floor.sh <checkout> <work dir> [<old checkout>]: the zeroconf guest's height floor (review R4-3 L-2, 28.11.2026),
# on METERING images (the guest's own checks; env::verify accepts the journals without proofs), build box, CPU.
# The case: the regtest fixture's tip at 110 and its speculative chunk for 111, relabelled MAINNET (profile without the
# regtest bit, the mainnet genesis anchor) and run as mainnet: every check passes except that 111 is below mainnet's
# SegwitHeight 481,824, where Core refuses any witness-bearing transaction in a block. It must be REFUSED by <checkout>'s
# guest; the control (the fixture, regtest, segwit at 0) ACCEPTED. With <old checkout>, its guest is run too (before the
# floor: the relabelled case is accepted). Inputs: /root/engine/rtprep (states), /root/engine/zc1 (chunk, paths, the
# zyncapp host), keys /root/engine/keys-rt29. Uses taskset ${CORES:-12-15}.
set -u
NEW=$(readlink -f "${1:?checkout}"); W=$(readlink -m "${2:?work dir}"); OLD=${3:-}
for v in $(compgen -e | grep "^HAZYNC_\|^HZ_"); do unset "$v"; done
T="taskset -c ${CORES:-12-15} nice"; mkdir -p "$W"
ST=/root/engine/rtprep; Z=/root/engine/zc1; ZH=$Z/zyncapp_skip; C=$Z/x111/chunk_00.r0journal
E=${HZENGINE:-$NEW/engine/host/target/release/hzengine}
build() { # <checkout> <name>: the metering zeroconf image of that checkout -> $W/keys-<name>
    local k=$W/keys-$2
    "$1/engine/zapps/assemble_guest.sh" zeroconf "$W/zg-$2/zeroconf" > "$W/asm-$2.log" 2>&1 || { tail -3 "$W/asm-$2.log"; exit 1; }
    rm -rf "$k"; mkdir -p "$k"; cp /root/engine/keys-rt29/{sdk.pk,agg.vk,openvm.toml} "$k/"
    HZ_GUEST_FEATURES=bench-noverify OPENVM_BUILD_LOCKED=1 $T "$E" build --dir "$k" --guest "$W/zg-$2/zeroconf" > "$W/build-$2.log" 2>&1 \
        || { sed 's/\x1b\[[0-9;]*m//g' "$W/build-$2.log" | grep -a "error\|panicked" | head -5; exit 1; }
    echo "metering image $2: $(sed 's/\x1b\[[0-9;]*m//g' "$W/build-$2.log" | grep -a '^build:' | tail -1)"
}
python3 - "$ST/state_110.json" "$W/state_110_as_mainnet.json" <<'PY'
import json, sys
s = json.load(open(sys.argv[1]))
s["profile"] &= ~8   # PROFILE_REGTEST off: a mainnet core statement
s["anchor_id"] = list(bytes.fromhex("852c5c7e009317c2dd232dcf9b1a9e2babd58df324add461a6ff61824f390167"))   # mainnet genesis anchor
json.dump(s, open(sys.argv[2], "w"))
PY
run() { # <keys> <name> <tip> <net flag>
    (cd "$Z" && $ZH prove-zeroconf "$3" "$C" 0 paths.json out $4 --stream "$W/s.bin" > /dev/null 2>&1) || { echo "$2: STREAM FAILED"; return; }
    $T "$E" execute --dir "$1" --input "$W/s.bin" --journal "$W/s.j" --log "$W/s.log" > "$W/s.out" 2>&1; rc=$?
    why=$(grep -a "panicked" -A1 "$W/s.log" "$W/s.out" 2>/dev/null | grep -av "panicked at\|^--" | head -1 | sed 's/^[^:]*://' | cut -c1-120)
    [ $rc != 0 ] && echo "refused  $2: $why" || echo "ACCEPTED $2"
}
build "$NEW" new
run "$W/keys-new" "[new] control: the fixture (regtest, tip 110, chunk 111)" "$ST/state_110.json" --regtest
run "$W/keys-new" "[new] the same relabelled mainnet (111 < SegwitHeight 481,824)" "$W/state_110_as_mainnet.json" ""
if [ -n "$OLD" ]; then
    build "$(readlink -f "$OLD")" old
    run "$W/keys-old" "[old] control: the fixture" "$ST/state_110.json" --regtest
    run "$W/keys-old" "[old] the same relabelled mainnet" "$W/state_110_as_mainnet.json" ""
fi
echo ZC_SEGWIT_FLOOR_DONE
