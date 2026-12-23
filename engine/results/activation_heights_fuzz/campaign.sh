#!/bin/bash
S=/tmp/claude-1000/s/299538488108/scratchpad/actfuzz; H=/tmp/claude-1000/s/299538488108/cm/hosts
BD=/home/defenwycke/libzync-gpu/rig/dl/bitcoin-28.0/bin/bitcoind; CS=/home/defenwycke/.cache/hz-blockfuzz-base/bitcoin-core
cd /home/defenwycke/dev/hz-actfuzz/engine/fuzz/block
run() { # name keys heights worker seed extra...
  local n=$1 k=$2 a=$3 w=$4 sd=$5; shift 5
  nice -n 12 python3 fuzz.py run --host $H/host_reg --keys $S/keys-$k --bitcoind $BD --core-src $CS --out $S/camp/$n --worker $w --seed $sd --act-heights $a "$@" > $S/camp/$n.log 2>&1
}
mkdir -p $S/camp
L=dersig@300,cltv@300,csv@300,segwit@300; E=dersig@234,cltv@234,csv@234,segwit@234
echo "start $(date +%T)"
run late_w0 late $L 0 21 --hours 0.85 & run late_w1 late $L 1 21 --hours 0.85 &
run edge_w2 edge $E 2 21 --hours 0.85 & run edge_w3 edge $E 3 21 --hours 0.85 &
wait; echo "campaign done $(date +%T)"
FUZZ_CONTROL=verdict run ctl_verdict_late late $L 4 2 --cases 30 & FUZZ_CONTROL=coins run ctl_coins_late late $L 5 2 --cases 30 &
FUZZ_CONTROL=verdict run ctl_verdict_edge edge $E 6 2 --cases 30 & FUZZ_CONTROL=coins run ctl_coins_edge edge $E 7 2 --cases 30 &
wait; echo "controls done $(date +%T)"
