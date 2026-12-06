#!/bin/bash
# copy the signet prep stores at its save point 333000 (prep stopped) for the reorg replay, then restart it
set -euo pipefail
S=/root/signet-prep; R=/root/signet-replay
[ ! -e $R ] || { echo "$R exists"; exit 1; }
t0=$(date +%s)
systemctl stop signet-prep
mkdir -p $R/out/reorg $R/blocks $R/leaves $R/bin
cp -a $S/bin/host_lz $S/bin/libzync-prep-run.sh $S/bin/fetch_block_rpc.py $R/bin/
for f in coinlog flags forest json smt trie; do cp -a $S/out/state_333000.$f $R/out/; done
for h in $(seq 332990 332999); do cp -a $S/out/state_$h.json $R/out/; done
for h in $(seq 330985 333000); do [ -e $S/out/reorg/u_$h.bin ] && cp -a $S/out/reorg/u_$h.bin $R/out/reorg/; done
cp -a $S/cl $R/cl
cp -a $S/trie $R/trie
echo "COPIED in $(( $(date +%s) - t0 )) s"; du -sh $R
systemctl start signet-prep
echo "signet-prep restarted"
