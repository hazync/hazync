#!/bin/bash
# short_blockfuzz.sh: the block-level differential at f253f0d1 as its first campaign (engine/fuzz/block/RESULTS.md):
# fuzz.py, 3 workers x 3 hours, one seed (31), the native regtest guest built from f253f0d1 (faithful.sh-checked).
F=/root/evidence-b3; C=/root/rig-core28/core; O=$F/out/blockfuzz; mkdir -p $O
cd $F/repo/engine/fuzz/block || exit 1
for w in 0 1 2; do
  python3 fuzz.py run --host $F/hosts/host_reg --keys $F/nkeys-regtest --bitcoind $C/bitcoin-28.0/bin/bitcoind --core-src $C/core-src \
    --out $O/w$w --worker $((w + 5)) --hours 3 --seed 31 > $O/w$w.log 2>&1 &
done
wait
echo BLOCKFUZZ_DONE >> $O/done
