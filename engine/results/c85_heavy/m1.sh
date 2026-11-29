#!/bin/bash
# C8.5 measurements on hazync-coord (/root/c85, <= 4 cores): the cached-VM hzengine vs the SDK path; the network hosts.
set -uo pipefail
W=/root/c85; cd $W || exit 1; t0=$(date +%s); say(){ echo "[$(( $(date +%s)-t0 )) s] $*"; }
waitload(){ while :; do l=$(cut -d' ' -f1 /proc/loadavg); awk -v l=$l 'BEGIN{exit !(l<10)}' && return; sleep 60; done; }
export CARGO_BUILD_JOBS=4 DOCKER_CPUS=4
git -C repo fetch -q origin c85-heavy && git -C repo checkout -q -f FETCH_HEAD; REV=$(git -C repo rev-parse HEAD)
say "repo $(git -C repo log --oneline -1 | cut -c1-80)"
E0=$W/out-hz/hazync-engine-x86_64-linux-gnu; E1=$W/out-hz1/hazync-engine-x86_64-linux-gnu
waitload
[ -x $E1 ] || { VARIANTS=cpu repo/reproduce/hzengine-release.sh --rev "$REV" --out $W/out-hz1 > hz1.log 2>&1 && say "hzengine (cached VM) built" || { say HZ1_FAIL; grep -a -n 'error' hz1.log | head; exit 1; }; }
source ~/.cargo/env
TC=$(sed -n 's/^channel = "\(.*\)"/\1/p' repo/prover/rust-toolchain.toml)
for net in regtest signet; do
  [ -x hosts/host_$net ] && continue; waitload
  (cd repo/prover && for v in $(compgen -e | grep '^HAZYNC_'); do unset "$v"; done; RUSTUP_TOOLCHAIN=$TC CARGO_TARGET_DIR=$W/tgt-$net HAZYNC_LIBZYNC=1 HAZYNC_NETWORK=$net taskset -c 0-3 nice cargo build --release --locked -p host > $W/host-$net.log 2>&1) \
    && mkdir -p hosts && cp tgt-$net/release/host hosts/host_$net && say "host $net built" || { say "HOST_${net}_FAIL"; grep -a '^error' -A5 host-$net.log | head; exit 1; }
done
H=$W/dist/hazync-host-x86_64-linux-gnu; K=$W/keys/core/keys; KM=$W/keys/core-meter/keys
for v in $(compgen -e | grep '^HAZYNC_'); do unset "$v"; done
# 1. one test-locks run (one-shot hzengine execute) with each engine
for x in 0 1; do Ex=$W/out-hz/hazync-engine-x86_64-linux-gnu; [ $x = 1 ] && Ex=$E1
  s=$(date +%s); out=$(HAZYNC_ENGINE=$Ex HAZYNC_ENGINE_KEYS=$K HAZYNC_LOCK_SEQ=100 HAZYNC_LOCK_COINMTP=1631331088 HAZYNC_LOCK_SPENDMTP=1631394107 HAZYNC_LOCK_COINH=700000 HAZYNC_LOCK_SPENDH=700100 taskset -c 0-3 $H test-locks 2>&1 | grep -a '^LOCKS' ); say "test-locks E$x: $(( $(date +%s)-s )) s :: $out"
done
# 2. core-vectors on a 200-case sample, serve mode, each engine: verdict lines, journals, per-execute times
mkdir -p m1; python3 repo/scripts/libzync/core_vectors.py /dev/null /dev/null > /dev/null 2>&1 || true
if [ ! -s m1/cases.json ]; then repo/scripts/libzync-base.sh $W/base > m1/base.log 2>&1 && python3 repo/scripts/libzync/core_vectors.py $W/base/bitcoin-core m1/cases.json > m1/cases.log 2>&1 && python3 repo/scripts/libzync/core_vectors.py $W/base/bitcoin-core m1/cases_base.json --no-variants >> m1/cases.log 2>&1 || { say CASES_FAIL; tail -5 m1/base.log m1/cases.log; }; fi
say "cases $(python3 -c "import json;print(len(json.load(open('m1/cases.json'))), len(json.load(open('m1/cases_base.json'))))")"
python3 -c "import json;c=json.load(open('m1/cases.json'));json.dump(c[::377],open('m1/s60.json','w'));print(len(c[::377]))"
for x in 0 1; do Ex=$W/out-hz/hazync-engine-x86_64-linux-gnu; [ $x = 1 ] && Ex=$E1; rm -rf m1/cvw$x
  for sig in plain forged; do a=(); [ $sig = forged ] && a=(--sig forged)
    s=$(date +%s); HAZYNC_ENGINE=$Ex HAZYNC_ENGINE_KEYS=$K HAZYNC_CV_WORK=$W/m1/cvw${x}_$sig taskset -c 0-3 $H core-vectors m1/s60.json 500 "${a[@]}" > m1/cv${x}_$sig.out 2>&1
    say "cv E$x $sig: rc $? $(( $(date +%s)-s )) s, $(grep -c '^execute:' m1/cv${x}_$sig.out) executes :: $(grep -a '^CORE_VECTORS' m1/cv${x}_$sig.out)"
  done
done
for sig in plain forged; do
  d=0; n=0; for f in m1/cvw0_$sig/engine/s0/*.journal; do n=$((n+1)); cmp -s $f m1/cvw1_$sig/engine/s0/$(basename $f) || d=$((d+1)); done
  say "cv $sig journals: $n, $d differ; execute lines (cost, instructions, journal sha) $(diff <(grep -ao 'cost [0-9]*, instructions [0-9]*, journal .*' m1/cv0_$sig.out) <(grep -ao 'cost [0-9]*, instructions [0-9]*, journal .*' m1/cv1_$sig.out) > /dev/null && echo IDENTICAL || echo DIFFER)"
done
# 3. the chain: mainnet 1..10 in dev mode on the metering image, each engine
for x in 0 1; do Ex=$W/out-hz/hazync-engine-x86_64-linux-gnu; [ $x = 1 ] && Ex=$E1; rm -rf m1/ch$x
  s=$(date +%s); HAZYNC_ENGINE=$Ex HAZYNC_ENGINE_KEYS=$KM HAZYNC_ENGINE_DEV=1 HAZYNC_PROFILE_LAYOUT=cost HAZYNC_CHUNKS=1 HAZYNC_COINLOG_SAVE_EACH=1 taskset -c 0-3 $H libzync-prove-range 1 10 repo/prover/testdata/libzync/mainnet genesis m1/ch$x > m1/ch$x.log 2>&1
  say "chain 1..10 E$x: rc $? $(( $(date +%s)-s )) s :: $(grep -a LZ_PROVE_RANGE_DONE m1/ch$x.log)"
done
d=0; for f in m1/ch0/*.journal m1/ch0/state_*.json; do cmp -s $f m1/ch1/$(basename $f) || { d=$((d+1)); echo "differs: $f"; }; done; say "chain files differing: $d of $(ls m1/ch0/*.journal m1/ch0/state_*.json | wc -l)"
ls m1/ch1 | head -30
say M1_DONE
