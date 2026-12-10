#!/bin/bash
# short_rig.sh: the core-rules rig at f253f0d1, exactly as engine/results/rig_core28 (rig.sh unsharded, Core v28.0,
# engine dev mode on the regtest metering image), then rig_reclassify.py as there.
F=/root/evidence-b3; C=/root/rig-core28/core; O=$F/out/rig; mkdir -p $O
cd $F || exit 1
bash repo/scripts/libzync/ci/rig.sh hosts/host_reg hosts/hzengine ids/core-regtest-meter/keys $C/bitcoin-28.0/bin/bitcoind $C/core-src $O/run > $O/rig.out 2>&1
echo "RIG_EXIT $?" >> $O/rig.out
