#!/bin/bash
# C8.5 on hazync-coord: /root/c85 only, <= 4 cores, waits for load < 10.
set -uo pipefail
W=/root/c85; mkdir -p $W; cd $W; t0=$(date +%s); say(){ echo "[$(( $(date +%s)-t0 )) s] $*"; }
waitload(){ while :; do l=$(cut -d' ' -f1 /proc/loadavg); awk -v l=$l 'BEGIN{exit !(l<10)}' && return; sleep 60; done; }
export CARGO_BUILD_JOBS=4 DOCKER_CPUS=4
[ -d repo ] || git clone -q https://github.com/hazync/hazync.git repo
git -C repo fetch -q origin c85-heavy && git -C repo checkout -q -f FETCH_HEAD
say "repo $(git -C repo log --oneline -1 | cut -c1-80)"
waitload
if [ ! -x out-hz/hazync-engine-x86_64-linux-gnu ]; then
  VARIANTS=cpu repo/reproduce/hzengine-release.sh --out $W/out-hz > hz.log 2>&1 && say "hzengine: $(tail -2 hz.log | head -1)" || { say HZ_FAIL; tail -20 hz.log; exit 1; }
fi
waitload
if [ ! -x dist/hazync-host-x86_64-linux-gnu ]; then
  OUT=$W/dist repo/prover/build-release.sh cpu > host.log 2>&1 && say "host: $(tail -1 host.log)" || { say HOST_FAIL; tail -20 host.log; exit 1; }
fi
waitload
KEEP_KEYS=1 HZENGINE_BIN=$W/out-hz/hazync-engine-x86_64-linux-gnu IMAGES="core core-meter core-regtest-meter core-signet-meter" \
  repo/reproduce/engine-ids.sh --out $W/keys > keys.log 2>&1 && say "keys: $(grep -v '^commit' keys/ENGINE_IDS | cut -c1-90 | tr '\n' ';')" || { say KEYS_FAIL; tail -30 keys.log; exit 1; }
say SETUP_DONE
