#!/usr/bin/env bash
# build.sh <regtest|mainnet>: the engine's core guest built NATIVELY (README.md): the sources engine/guest/assemble.sh
# lays out (the product guest + the engine's edits, as every engine image), native_edits.py's three edits, and the
# C/C++ consensus path compiled for the host with the TUs / defines / lifted Core functions READ FROM
# engine/guest/build.rs (../native/guestcfg.py). Target i686-unknown-linux-gnu: the guest is rv32 (usize = 32 bits;
# c_heap.rs asserts it), so the host build is 32-bit too.
#
#   HZ_BASE=<engine/guest/base.sh dir> M32=<dir with m32-gcc / m32-g++> engine/fuzz/block/build.sh regtest
#   -> $OUT/guest-<net> (default OUT=engine/fuzz/block/build)
set -euo pipefail
NET=${1:?usage: build.sh regtest|mainnet}
case $NET in regtest|mainnet) ;; *) echo "network: regtest or mainnet"; exit 2 ;; esac
# HZ_ACT_HEIGHTS=dersig@H,cltv@H,csv@H,segwit@H: regtest activation heights (native_edits.py 5), for fuzz.py --act-heights
[ -n "${HZ_ACT_HEIGHTS:-}" ] && [ "$NET" != regtest ] && { echo "HZ_ACT_HEIGHTS is for a regtest build"; exit 2; }
H=$(cd "$(dirname "$0")" && pwd); R=$(cd "$H/../../.." && pwd)
BASE=${HZ_BASE:?HZ_BASE: a tree laid out by engine/guest/base.sh}
M32=${M32:?M32: a dir with m32-gcc and m32-g++ (gcc -m32 with a 32-bit libc / libstdc++)}
OUT=${OUT:-$H/build}; W=$OUT/$NET; mkdir -p "$W/obj" "$W/overlay"
JOBS=${JOBS:-2}
CORE=$BASE/bitcoin-core/src; SHIM=$BASE/coreshim; SECP=$BASE/secp256k1
grep -q "zkvm_sha256_impl" "$CORE/crypto/sha256.cpp" || { echo "$BASE is not an engine base (engine/guest/base.sh)"; exit 1; }

# 1. the engine guest's sources, assembled exactly as for an image, then the native edits
rm -rf "$W/asm"; "$R/engine/guest/assemble.sh" "$W/asm" > "$W/assemble.log"
G=$W/asm/prover/methods/guest
python3 "$H/native_edits.py" "$G" "$H/platform" "$W"

# 2. the C/C++ half (what engine/guest/build.rs compiles; its guards ran in the image builds). Host differences: no
#    rv32 flags; serialize.h overlaid with Core's pristine one (patches/0001's Serialize(int) overload is a redefinition
#    where int and int32_t are one type, as on i686 glibc); cshims.c not linked (it replaces newlib's strcmp/getenv/_sbrk);
#    ../native/stubs.cpp for three symbols on paths the guest never runs (each aborts if reached).
eval "$(python3 "$R/engine/fuzz/native/guestcfg.py" "$R/engine/guest/build.rs" "$CORE" "$W")"
git -C "$BASE/bitcoin-core" show HEAD:src/serialize.h > "$W/overlay/serialize.h"
NDEF=(); [ "$NET" = regtest ] && NDEF=(-DHAZYNC_REGTEST=1)
OPT=(-O3 -ffunction-sections -fdata-sections)
CXX=("$M32/m32-g++" -std=c++20 -fexceptions -fno-rtti -w -fno-strict-aliasing "${OPT[@]}" "${DEFS[@]}" "${NDEF[@]}"
     -I"$W/overlay" -I"$SHIM" -I"$CORE" -I"$SECP/include" -I"$W")
CC=("$M32/m32-gcc" -w -fno-strict-aliasing "${OPT[@]}" -I"$SECP" -I"$SECP/src" -I"$SECP/include"
    -DECMULT_WINDOW_SIZE=15 -DECMULT_GEN_KB=22 -DENABLE_MODULE_SCHNORRSIG=1 -DENABLE_MODULE_EXTRAKEYS=1
    -DUSE_EXTERNAL_DEFAULT_CALLBACKS=1 -DHAZYNC_BATCH_ECDSA=1 -DHAZYNC_LIFTX_OVM=1 -DHAZYNC_SHA_OVM=1)
compile() { local o=$1; shift; [ -f "$o" ] || "$@" -c -o "$o" 2>> "$W/compile.log" || { echo "FAILED: $*" >&2; return 1; }; }
objs=()
for tu in "${TUS[@]}"; do o=$W/obj/core_$(tr / _ <<< "$tu").o; objs+=("$o"); compile "$o" "${CXX[@]}" "$CORE/$tu" &
  while [ "$(jobs -rp | wc -l)" -ge "$JOBS" ]; do wait -n; done; done
for f in verify_input.cpp core_tx_rules.cpp core_block_rules.cpp; do o=$W/obj/hz_${f%.cpp}.o; objs+=("$o"); compile "$o" "${CXX[@]}" "$G/$f" &
  while [ "$(jobs -rp | wc -l)" -ge "$JOBS" ]; do wait -n; done; done
for f in secp256k1.c precomputed_ecmult.c precomputed_ecmult_gen.c; do o=$W/obj/secp_${f%.c}.o; objs+=("$o"); compile "$o" "${CC[@]}" "$SECP/src/$f" &
  while [ "$(jobs -rp | wc -l)" -ge "$JOBS" ]; do wait -n; done; done
o=$W/obj/stubs.o; objs+=("$o"); compile "$o" "${CXX[@]}" "$R/engine/fuzz/native/stubs.cpp"
wait
for o in "${objs[@]}"; do [ -f "$o" ] || { echo "missing $o (see $W/compile.log)"; exit 1; }; done
rm -f "$W/libenginecore.a"; ar rcs "$W/libenginecore.a" "${objs[@]}"
cp "$(dirname "$M32")/root/usr/lib/gcc/x86_64-linux-gnu/11/32/libstdc++.a" "$W/" 2>/dev/null || true

# 3. the guest's Rust, natively (features as reproduce/engine-ids.sh's metering images: default + bench-noverify)
FEATS=bench-noverify; [ "$NET" = regtest ] && FEATS=regtest,bench-noverify
export CARGO_TARGET_I686_UNKNOWN_LINUX_GNU_LINKER=$M32/m32-gcc CC_i686_unknown_linux_gnu=$M32/m32-gcc CXX_i686_unknown_linux_gnu=$M32/m32-g++
export CARGO_BUILD_JOBS=${CARGO_BUILD_JOBS:-2} CARGO_TARGET_DIR=${CARGO_TARGET_DIR:-$OUT/target}
for v in $(compgen -e | grep '^CARGO_FEATURE_'); do unset "$v"; done
( cd "$G" && HAZYNC_NETWORK=$([ "$NET" = regtest ] && echo regtest) cargo build --release --target i686-unknown-linux-gnu --features "$FEATS" 2>&1 | tail -3 )
cp "$CARGO_TARGET_DIR/i686-unknown-linux-gnu/release/hazync-engine-guest" "$OUT/guest-$NET"
echo "${HZ_ACT_HEIGHTS:-}" > "$OUT/guest-$NET.act"   # fuzz.py --act-heights checks it
echo "built $OUT/guest-$NET (assembled from $(git -C "$R" rev-parse --short HEAD); sha256 $(sha256sum "$OUT/guest-$NET" | cut -c1-16))"
