#!/bin/bash
# hostrun.sh <name> [VAR=value ...]: the regtest host on a case block (HZ_CASE, default full_none) (height 359, anchor at 358) in engine dev mode,
# with the given HAZYNC_* settings; output r/out/<name>.log (TIMED line at the end), work dir r/out/<name>.
W=$W; N=${1:?name}; shift
for v in $(compgen -e | grep '^HAZYNC_'); do unset "$v"; done
export HAZYNC_ENGINE=$W/hosts/hzengine HAZYNC_ENGINE_KEYS=$W/hosts/keys/core-regtest-meter HAZYNC_ENGINE_DEV=1 HAZYNC_RIG=1 HAZYNC_PROFILE_LAYOUT=cost
# shellcheck disable=SC2163  # each argument is KEY=VALUE, exported as such
for kv in "$@"; do export "$kv"; done
env | grep '^HAZYNC_' | sort > $W/r/out/$N.env
rm -rf $W/r/out/$N $W/r/out/$N.log
exec nice -n 10 python3 -I $W/scripts/timed.py $W/r/out/$N.log -- $W/hosts/host_reg libzync-prove-range 359 359 $W/r/blocks/${HZ_CASE:-full_none} $W/r/blocks/anchor.json $W/r/out/$N
