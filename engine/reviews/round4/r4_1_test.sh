#!/bin/bash
# R4-1 #1 tests on hazync-coord, 4 cores (12-15), own dirs under /root/r41 only.
# $R/selftest-guest = a copy of engine/selftest-guest with a dummy "path = \"/.../platform/none\"" comment line appended to its
# Cargo.toml (hzengine build's remap_flags needs one). Keys: /root/engine/keys-rt29. Product host: /root/c8w/host_mainnet.
set -u
source ~/.cargo/env
for v in $(compgen -e | grep "^HAZYNC_\|^HZ_"); do unset "$v"; done
R=/root/r41; t0=$(date +%s); say(){ echo "[$(( $(date +%s)-t0 )) s] $*"; }
export RAYON_NUM_THREADS=4 CARGO_BUILD_JOBS=4
T="taskset -c 12-15 nice"
cd $R/repo && git fetch -q origin r4-1-dag-binding && git checkout -q -B r4-1-dag-binding FETCH_HEAD && say "repo $(git log --oneline -1 | cut -c1-80)"
(cd engine/host && $T cargo build --release --features r41-forge 2>&1 | grep -E "^error|Finished" ) || exit 1
E=$R/repo/engine/host/target/release/hzengine
mkd(){ rm -rf "$1"; mkdir -p "$1"; cp /root/engine/keys-rt29/{sdk.pk,agg.vk,openvm.toml} "$1"/; }
# --- B: the PoC on the selftest guest (it takes the input commitment from the host, as the platform guest did)
if [ "${SKIP_B:-0}" != 1 ]; then
mkd $R/keys-self; mkdir -p $R/st
$T $E build --dir $R/keys-self --guest $R/selftest-guest > $R/st/build.log 2>&1 && say "selftest image built" || { say SELF_BUILD_FAIL; exit 1; }
for v in 1 2; do $T $E selftest-leaf --dir $R/keys-self --value $v --out $R/st/l$v > $R/st/l$v.log 2>&1 && say "leaf $v proved" || { say LEAF_FAIL; exit 1; }; done
HZ_R41_FORGE=1 $T $E selftest-node --dir $R/keys-self --left $R/st/l1 --right $R/st/l2 --out $R/st/n_forged > $R/st/n_forged.log 2>&1; say "FORGED selftest node: rc $?"
grep -a "R41" $R/st/n_forged.log
$E verify --dir $R/keys-self --proof $R/st/n_forged > $R/st/verify_forged.log 2>&1; say "verify FORGED node under the real key: rc $? :: $(tail -1 $R/st/verify_forged.log)"
fi
# --- C: the core image with the fix
$R/repo/engine/guest/assemble.sh $R/asm-core > $R/asm-core.log 2>&1 || { say ASM_FAIL; tail -5 $R/asm-core.log; exit 1; }
mkd $R/keys-core
env OPENVM_BUILD_LOCKED=1 HZ_BASE=$R/base $T $E build --dir $R/keys-core --guest $R/asm-core/prover/methods/guest > $R/build-core.log 2>&1 \
  && say "core image built: $(python3 -c "import json,hashlib;i=json.load(open('$R/keys-core/image.json'));print(hashlib.sha256(bytes.fromhex(i['exe']+i['vm'])).hexdigest())")" \
  || { say CORE_BUILD_FAIL; sed 's/\x1b\[[0-9;]*m//g' $R/build-core.log | grep -a "error\[\|error:\|panicked" -A6 | head -30; exit 1; }
# --- D: blocks 1..2 from genesis through the product host (b1_agg verifies 1 child in-guest, b2_agg 2)
H=/root/c8w/host_mainnet; rm -rf $R/chain; mkdir -p $R/chain
HAZYNC_ENGINE=$E HAZYNC_ENGINE_KEYS=$R/keys-core $T $H libzync-prove-range 1 2 /root/engine/blocks genesis $R/chain/a > $R/chain/a.log 2>&1; say "honest blocks 1..2: rc $?"
grep -aE "engine:|block [0-9]+:|LZ_PROVE_RANGE_DONE" $R/chain/a.log | head -20
for p in a/block_1.ovm a/block_2.ovm; do echo "== libzync-verify $p"; HAZYNC_ENGINE=$E HAZYNC_ENGINE_KEYS=$R/keys-core $H libzync-verify $R/chain/$p 2>&1 | grep -aE "\[(ok|FAIL)\]|LIBZYNC_VERIFY" | head -12; done
# --- E: the same with an attacker's host (child verified under a different DAG): must be refused in-guest
HZ_R41_FORGE=1 HAZYNC_ENGINE=$E HAZYNC_ENGINE_KEYS=$R/keys-core $T $H libzync-prove-range 1 1 /root/engine/blocks genesis $R/chain/f > $R/chain/f.log 2>&1; say "FORGED block 1 on the fixed image: rc $? (must be non-zero)"
grep -aE "engine:|block [0-9]+:|LZ_PROVE_RANGE_DONE|R41|panicked|rror" $R/chain/f.log | head -20
ls $R/chain/f/engine/s0 2>/dev/null
say R41_DONE
