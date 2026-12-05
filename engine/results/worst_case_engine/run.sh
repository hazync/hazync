#!/bin/bash
# run.sh <stage dir> : worst.py guest stage on the engine (regtest metering image, dev mode). Env HZ_* passed through.
W=$W; R=${1:?dir}
for v in $(compgen -e | grep '^HAZYNC_'); do unset "$v"; done
export HAZYNC_ENGINE=$W/hosts/hzengine HAZYNC_ENGINE_KEYS=$W/hosts/keys/core-regtest-meter HAZYNC_ENGINE_DEV=1
export BITCOIND=$HOME/.cache/zapp-regtest/bitcoin-28.0/bin/bitcoind HZ_CORE_SRC=$HOME/.cache/hazync/core-v28.0 HZ_TIMED=$W/scripts/timed.py
$W/hosts/host_reg method-id 2>&1 | grep -v GLIBC | head -1
exec nice -n 10 python3 -u $W/scripts/worst.py $W/hosts/host_reg "$R" guest
