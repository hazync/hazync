#!/bin/bash
# short_vectors.sh: Core's vectors, every case (SAMPLE=1), all 8 shards one after another, on the core-selftest image of
# f253f0d1 (as engine/results/vectors_full on 08f9e2fe), then the self-test modes on the release images f59101e1 / 2834ce59.
F=/root/evidence-b3; O=$F/out/vectors; mkdir -p $O
cd $F || exit 1
for s in 0 1 2 3 4 5 6 7; do
  SAMPLE=1 bash repo/scripts/libzync/ci/vectors.sh hosts/host_m hosts/hzengine ids/core-selftest/keys hosts/core_vectors.json hosts/core_vectors_base.json $O/s$s $s 8 > $O/vout-s$s.log 2>&1
  echo "shard $s exit $?" >> $O/vout-s$s.log
done
bash repo/scripts/libzync/ci/selftest_modes.sh hosts/host_m hosts/hzengine ids/core/keys ids/core-selftest/keys hosts/core_vectors_base.json $O/selftest \
  hosts/host_sig ids/core-signet/keys ids/core-signet-selftest/keys repo/prover/testdata/libzync/signet/block_100.json > $O/selftest_modes.txt 2>&1
echo "EXIT $?" >> $O/selftest_modes.txt
echo VECTORS_DONE >> $O/done
