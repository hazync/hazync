#!/bin/bash
# sighash_cache_guard_test.sh <base>: patch 0101's legacy sighash cache serves CTransaction ONLY, whatever the levers
# (review R4-5 F2, 28.11.2026). <base> is base.sh's output (or scripts/libzync-base.sh's). Compiles Core's
# script/interpreter.cpp for the guest target (riscv32 g++ of RISC Zero's toolchain, ~/.risc0/cpp/bin, or $GXX) with
# HAZYNC_LEGACY_SIGHASH, with and without HAZYNC_C_HEAP_RECYCLE, and reads the object's symbols: the cache's static
# (HzLegacySighashAll<T>::c) must exist for CTransaction and NOT for CMutableTransaction (which can change in place at
# the same addresses). Before the fix the guard was under HAZYNC_C_HEAP_RECYCLE only, and the build without it had a
# CMutableTransaction cache. Exit 0 when both builds pass.
set -u
B=${1:?usage: sighash_cache_guard_test.sh <base>}
GXX=${GXX:-$HOME/.risc0/cpp/bin/riscv32-unknown-elf-g++}; NM=${NM:-${GXX%g++}nm}
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
fail=0
for rc in "" "-DHAZYNC_C_HEAP_RECYCLE=1"; do
    (cd "$B/bitcoin-core/src" && "$GXX" -std=c++20 -march=rv32im -mabi=ilp32 -O1 -fexceptions -fno-rtti -c script/interpreter.cpp \
        -I. -I../../coreshim -I../../secp256k1/include -DHAZYNC_LEGACY_SIGHASH=1 $rc -o "$T/i.o") > "$T/cc.log" 2>&1 \
        || { echo "compile failed [${rc:-no RECYCLE}]:"; tail -5 "$T/cc.log"; exit 1; }
    syms=$("$NM" -C "$T/i.o" | grep "HzLegacySighashAll<" | grep -v "guard variable")
    tx=$(echo "$syms" | /usr/bin/grep -c "HzLegacySighashAll<CTransaction>" || true)
    mtx=$(echo "$syms" | /usr/bin/grep -c "HzLegacySighashAll<CMutableTransaction>" || true)
    label=${rc:+HAZYNC_C_HEAP_RECYCLE}; label=${label:-without HAZYNC_C_HEAP_RECYCLE}
    if [ "$tx" -ge 1 ] && [ "$mtx" = 0 ]; then echo "ok    $label: the cache serves CTransaction ($tx symbol(s)), no CMutableTransaction instance"
    else echo "WRONG $label: CTransaction $tx, CMutableTransaction $mtx"; fail=1; fi
done
[ $fail = 0 ] && echo "SIGHASH_CACHE_GUARD_PASS" || { echo "SIGHASH_CACHE_GUARD_FAIL"; exit 1; }
