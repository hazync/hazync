#!/usr/bin/env bash
# build.sh: the engine guest's C/C++ consensus path compiled for the HOST, for the native harnesses (README.md).
#
# The sources are the engine's: the base engine/guest/base.sh lays out (Core v28.0 + 0001 0002 0009 0010 + libzync/0101
# + core-0201/0202; libsecp v0.5.1 + secp-0201/0202), the product guest's verify_input.cpp / core_tx_rules.cpp /
# core_block_rules.cpp (assemble.sh copies them unchanged), and the TU list, lever defines and lifted Core functions READ
# FROM engine/guest/build.rs (guestcfg.py). The Rust half the C calls (batch hook, sqrt hook, SHA-256 extension) is
# hooks/, from the shipped text. Host differences, and nothing else:
#   - no -march=rv32im/-mabi=ilp32; -O2 (or -O1 -g + ASan/UBSan);
#   - serialize.h overlaid with Core's pristine one: patches/0001 adds a Serialize(int) overload that exists because
#     int and int32_t are distinct types on rv32 newlib; on x86-64 glibc they are one type and the overload is a
#     redefinition (as history/fuzz-native/build.sh found);
#   - cshims.c is NOT linked: it replaces libc's strcmp/getenv/_sbrk for the bare guest, and would replace glibc's here
#     (it is tested on its own by prover/methods/guest/test-cshims.sh);
#   - libsecp's callbacks abort (engine/guest/difftest/src/shim.c), as the guest's main.rs aborts.
#
#   HZ_BASE=<base.sh dir> engine/fuzz/native/build.sh [plain|asan]     -> $OUT (default engine/fuzz/native/build-<v>)
set -euo pipefail
V=${1:-plain}
H=$(cd "$(dirname "$0")" && pwd); R=$(cd "$H/../../.." && pwd)
BASE=${HZ_BASE:?HZ_BASE: a tree laid out by engine/guest/base.sh}
CORE=$BASE/bitcoin-core/src; SHIM=$BASE/coreshim; SECP=$BASE/secp256k1; G=$R/prover/methods/guest
OUT=${OUT:-$H/build-$V}; mkdir -p "$OUT/obj" "$OUT/overlay"
JOBS=${JOBS:-4}
case $V in
  plain) OPT=(-O2 -fPIC) ;;
  asan)  OPT=(-O1 -g -fno-omit-frame-pointer "-fsanitize=address,undefined" -fno-sanitize-recover=undefined) ;;
  *) echo "variant: plain or asan"; exit 2 ;;
esac
eval "$(python3 "$H/guestcfg.py" "$R/engine/guest/build.rs" "$CORE" "$OUT")"
git -C "$BASE/bitcoin-core" show HEAD:src/serialize.h > "$OUT/overlay/serialize.h"
grep -q "Serialize(Stream& s, int a)" "$CORE/serialize.h" || { echo "the base's serialize.h has no 0001 int overload: is this an engine base?"; exit 1; }
grep -q "zkvm_sha256_impl" "$CORE/crypto/sha256.cpp" || { echo "the base's sha256.cpp is not core-0201's (zkvm_sha256_impl)"; exit 1; }

CXX=(g++ -std=c++20 -fexceptions -fno-rtti -w -fno-strict-aliasing "${OPT[@]}" "${DEFS[@]}"
     -I"$OUT/overlay" -I"$SHIM" -I"$CORE" -I"$SECP/include" -I"$OUT")
CC=(gcc -w -fno-strict-aliasing "${OPT[@]}" -I"$SECP" -I"$SECP/src" -I"$SECP/include"
    -DECMULT_WINDOW_SIZE=15 -DECMULT_GEN_KB=22 -DENABLE_MODULE_SCHNORRSIG=1 -DENABLE_MODULE_EXTRAKEYS=1
    -DUSE_EXTERNAL_DEFAULT_CALLBACKS=1 -DHAZYNC_BATCH_ECDSA=1 -DHAZYNC_LIFTX_OVM=1 -DHAZYNC_SHA_OVM=1)
jobs=()
compile() {  # compile <obj> <cmd...>
  local o=$1; shift
  if [ ! -f "$o" ]; then "$@" -c -o "$o" 2>> "$OUT/compile.log" || { echo "FAILED: $*" >&2; return 1; }; fi
}
objs=()
for tu in "${TUS[@]}"; do o=$OUT/obj/core_$(tr / _ <<< "$tu").o; objs+=("$o"); compile "$o" "${CXX[@]}" "$CORE/$tu" &
  while [ "$(jobs -rp | wc -l)" -ge "$JOBS" ]; do wait -n; done; done
for f in verify_input.cpp core_tx_rules.cpp core_block_rules.cpp; do o=$OUT/obj/hz_${f%.cpp}.o; objs+=("$o"); compile "$o" "${CXX[@]}" "$G/$f" &
  while [ "$(jobs -rp | wc -l)" -ge "$JOBS" ]; do wait -n; done; done
for f in secp256k1.c precomputed_ecmult.c precomputed_ecmult_gen.c; do o=$OUT/obj/secp_${f%.c}.o; objs+=("$o"); compile "$o" "${CC[@]}" "$SECP/src/$f" & done
o=$OUT/obj/secp_shim.o; objs+=("$o"); compile "$o" "${CC[@]}" "$R/engine/guest/difftest/src/shim.c"
o=$OUT/obj/stubs.o; objs+=("$o"); compile "$o" "${CXX[@]}" "$H/stubs.cpp"
wait
for o in "${objs[@]}"; do [ -f "$o" ] || { echo "missing $o (see $OUT/compile.log)"; exit 1; }; done
rm -f "$OUT/libenginecore.a"; ar rcs "$OUT/libenginecore.a" "${objs[@]}"
# the Rust hooks (one build serves both variants)
HT=${CARGO_TARGET_DIR:-$H/hooks/target}
( cd "$H/hooks" && CARGO_TARGET_DIR=$HT cargo build --release -q )
cp "$HT/release/libhazync_fuzz_native_hooks.a" "$OUT/libhooks.a"
LIBS=("$OUT/libenginecore.a" "$OUT/libhooks.a" -lpthread -ldl -lm)
if [ "$V" = plain ]; then
  g++ -shared -o "$OUT/libengine_native.so" -Wl,--whole-archive "$OUT/libenginecore.a" -Wl,--no-whole-archive "$OUT/libhooks.a" -lpthread -ldl -lm
fi
for t in memsafety realvector; do
  "${CXX[@]}" "$H/$t.cpp" -o "$OUT/$t" "${LIBS[@]}"
done
echo "built $OUT ($V): libenginecore.a ($(stat -c %s "$OUT/libenginecore.a") B), libhooks.a, memsafety, realvector$([ "$V" = plain ] && echo ", libengine_native.so")"
