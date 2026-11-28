#!/bin/bash
# C8 (B)/(C) at the current head (28.11.2026, after the round 3 guest fix moved the core image to 755f5c5a): inside a
# private mount namespace, kit2 (a fresh clone at HEAD) over /root/engine-kit. Builds the default core image, the
# regtest METERING image, the product host for mainnet / regtest (engine only, no guest) and the RISC Zero host (its
# guest built) of the SAME commit; then (C) hints + engine-export on both on the repo's five blocks with the engine's
# chunking, every file compared; then (B) Core's vectors and the core-rules rig on the engine.
set -uo pipefail
source ~/.cargo/env; export PATH=$HOME/.cargo/bin:$HOME/.risc0/bin:$PATH
for v in $(compgen -e | grep "^HAZYNC_\|^HZ_"); do unset "$v"; done
export CARGO_BUILD_JOBS=4
W=/root/c8w; KK=/root/engine-kit; V=$W/v2; mkdir -p $V; t0=$(date +%s); say(){ echo "[$(( $(date +%s)-t0 )) s] $*"; }
waitload(){ while :; do l=$(cut -d' ' -f1 /proc/loadavg); m=$(awk '/MemAvailable/{print int($2/1048576)}' /proc/meminfo); awk -v l=$l 'BEGIN{exit !(l<10)}' && [ $m -gt 16 ] && return; sleep 60; done; }
mount --bind $W/kit2 $KK || { echo MOUNT_FAIL; exit 1; }
say "kit2 $(git -C $KK log --oneline -1 | cut -c1-70)"
waitload
cd $KK/engine/host && taskset -c 4-7 nice cargo build --release --locked -q 2>&1 | grep -v '^warning' | tail -3
E=$V/hzengine; cp $KK/engine/host/target/release/hzengine $E || { echo HZENGINE_FAIL; exit 1; }; say "hzengine built"
$KK/engine/guest/base.sh $V/base > $V/base.log 2>&1 || { echo BASE_FAIL; tail -5 $V/base.log; exit 1; }
mkd(){ rm -rf "$1"; mkdir -p "$1"; cp /root/engine/keys-rt29/{sdk.pk,agg.vk,openvm.toml} "$1"/; }
idof(){ python3 -c "import json,hashlib;i=json.load(open('$1/image.json'));print(hashlib.sha256(bytes.fromhex(i['exe']+i['vm'])).hexdigest())"; }
bld(){ local k=$V/keys-$1 g=$2; shift 2; mkd $k; waitload
  env "$@" HZ_BASE=$V/base taskset -c 4-7 nice $E build --dir $k --guest $g > $V/build-$(basename $k).log 2>&1 \
    && say "$(basename $k): image $(idof $k)$( [ -f $k/BENCH_NOVERIFY ] && echo ' (metering)')" || { say "$(basename $k) BUILD_FAIL"; return 1; }; }
$KK/engine/guest/assemble.sh $V/asm-def > $V/asm-def.log 2>&1 || { echo ASM_FAIL; exit 1; }
bld def $V/asm-def/prover/methods/guest OPENVM_BUILD_LOCKED=1 || exit 1
$KK/engine/guest/assemble.sh $V/asm-rtm > $V/asm-rtm.log 2>&1 || { echo ASM_RT_FAIL; exit 1; }
bld rtm $V/asm-rtm/prover/methods/guest HAZYNC_NETWORK=regtest HZ_GUEST_FEATURES=regtest,bench-noverify || exit 1
for spec in mainnet:skip regtest:skip r0:guest; do
  n=${spec%%:*}; ne=(); [ $n = regtest ] && ne=(HAZYNC_NETWORK=regtest); [ "${spec#*:}" = skip ] && ne+=(RISC0_SKIP_BUILD=1)
  waitload
  (cd $KK/prover && env HAZYNC_BASE=/root/product-base6 HAZYNC_LIBZYNC=1 "${ne[@]}" taskset -c 4-7 nice cargo build --release -p host > $V/host-$n.log 2>&1) \
    && cp $KK/prover/target/release/host $V/host_$n && say "host ($n) built" || { echo "HOST_${n}_FAIL"; grep -a "^error" -A6 $V/host-$n.log | head -20; exit 1; }
done
say SETUP2_DONE
# (C)
X=$V/cx; rm -rf $X; mkdir -p $X
for h in 130000 140000 741000 962000 965500; do
  common=(HAZYNC_BLOCK=$KK/prover/block_$h.json HAZYNC_PROFILE_LAYOUT=cost HAZYNC_HINT_THREADS=4 HAZYNC_COINLOG_TXCOUNTS=$KK/experimental/libzync-bench/cost/txcounts.txt HAZYNC_CHUNKS=16 HAZYNC_CHUNK_TARGET=900000000)
  ( cd $KK/prover && env "${common[@]}" taskset -c 4-7 nice $V/host_r0 libzync-hints $X/$h.r0.lzb > $X/h$h.r0.log 2>&1 \
      && env "${common[@]}" HAZYNC_LZ_HINTS=$X/$h.r0.lzb taskset -c 4-7 nice $V/host_r0 engine-export $X/r0_$h > $X/x$h.r0.log 2>&1 ) || { say "$h R0_FAIL"; continue; }
  ( cd $KK/prover && env "${common[@]}" HAZYNC_ENGINE=$E HAZYNC_ENGINE_KEYS=$V/keys-def taskset -c 4-7 nice $V/host_mainnet libzync-hints $X/$h.e.lzb > $X/h$h.e.log 2>&1 \
      && env "${common[@]}" HAZYNC_ENGINE=$E HAZYNC_ENGINE_KEYS=$V/keys-def HAZYNC_LZ_HINTS=$X/$h.e.lzb taskset -c 4-7 nice $V/host_mainnet engine-export $X/e_$h > $X/x$h.e.log 2>&1 ) || { say "$h ENGINE_FAIL"; tail -3 $X/x$h.e.log; continue; }
  r=$(cmp -s $X/$h.r0.lzb $X/$h.e.lzb && echo "bundle same" || echo "bundle DIFFERS")
  r="$r; $(python3 - $X/r0_$h $X/e_$h <<'PY'
import os, sys
a, b = sys.argv[1], sys.argv[2]
m, me = open(f"{a}/method_id", "rb").read(), open(f"{b}/method_id", "rb").read()
out = []
for f in sorted(os.listdir(a)):
    if f in ("method_id", "engine", "agg.r0journal") or f.endswith(".cycles"):
        continue
    x, y = open(f"{a}/{f}", "rb").read(), open(f"{b}/{f}", "rb").read()
    if x == y:
        out.append(f"{f} same"); continue
    occ = [i for i in range(len(x) - 31) if x[i:i + 32] == m]
    d = [i for i in range(len(x)) if i >= len(y) or x[i] != y[i]]
    if len(x) == len(y) and occ and all(any(o <= i < o + 32 for o in occ) for i in d) and all(y[o:o + 32] == me for o in occ):
        out.append(f"{f} same but the host's own image id ({len(occ)} places)")
    else:
        out.append(f"{f} DIFFERS")
print("; ".join(out))
PY
)"
  say "C block $h: $r"
done
say C_DONE
# (B)
python3 $KK/scripts/libzync/core_vectors.py $V/base/bitcoin-core $V/cases.json > $V/cases.log 2>&1 || { echo CASES_FAIL; tail -3 $V/cases.log; }
python3 -c "import json,sys;c=json.load(open(sys.argv[1]));json.dump(c[::16],open(sys.argv[2],'w'))" $V/cases.json $V/cases16.json
say "B: cases $(python3 -c "import json;print(len(json.load(open('$V/cases.json'))))"), sample $(python3 -c "import json;print(len(json.load(open('$V/cases16.json'))))"); core image $(idof $V/keys-def); regtest metering $(idof $V/keys-rtm)"
(
  for sig in plain forged forged-odd forged-rn forged-mixed honest; do
    a=(); cf=$V/cases16.json; if [ $sig = plain ]; then cf=$V/cases.json; else a=(--sig $sig); fi
    s=$(date +%s)
    HAZYNC_ENGINE=$E HAZYNC_ENGINE_KEYS=$V/keys-def HAZYNC_CV_WORK=$V/cvw_$sig taskset -c 4-5 nice $V/host_mainnet core-vectors $cf 500 "${a[@]}" > $V/cv_$sig.out 2>&1
    echo "[$(( $(date +%s)-t0 )) s] B core-vectors $sig: rc $? in $(( $(date +%s)-s )) s :: $(tail -1 $V/cv_$sig.out | cut -c1-200)"
    rm -rf $V/cvw_$sig
  done
) &
CV=$!
(
  s=$(date +%s); rm -rf $V/rigroot
  HAZYNC_ENGINE=$E HAZYNC_ENGINE_KEYS=$V/keys-rtm HAZYNC_ENGINE_DEV=1 RIG_COINLOG=1 \
    BITCOIND=/root/engine/rigx3/bin/bitcoind HZ_CORE_SRC=/root/engine/rigx3/core \
    taskset -c 6-7 nice python3 $KK/experimental/libzync-bench/core_rules/rig.py $V/host_regtest $V/rigroot > $V/rig.log 2>&1
  echo "[$(( $(date +%s)-t0 )) s] B rig: rc $? in $(( $(date +%s)-s )) s :: $(tail -1 $V/rig.log)"
  python3 $KK/engine/scripts/rig_reclassify.py $V/rig.log $V/rigroot/out > $V/rig_reclassified.txt 2>&1
  echo "[$(( $(date +%s)-t0 )) s] B rig reclassified: $(tail -1 $V/rig_reclassified.txt)"
) &
RG=$!
wait $CV $RG
say B_DONE
