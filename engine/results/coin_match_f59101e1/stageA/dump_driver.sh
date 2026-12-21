#!/bin/bash
# Stage A coin match, Core side: a throwaway Core v31.1.0 node (own pruned datadir) syncs from this box's node over
# P2P to H+1, goes offline, and dumps its UTXO set at each H (`dumptxoutset <file> rollback=H`), ascending.
# Throttled (nice 19, idle IO, -par=2) unless $W/fast exists (checked before each height's sync).
# Re-run 21.12.2026 (../RESULTS.md): ../../coin_match_stageA's driver with only W (and, for the dump, the RPC port)
# changed; assume_state built at 3c9c5e6d (v1.0.2).
set -uo pipefail
W=/root/coinmatch-f59/a; D=$W/node; RP=28372; mkdir -p "$D" "$W/dumps"
C="bitcoin-cli -datadir=$D -rpcport=$RP"
HS="50000 91880 100000 150000 174000 200000 227931 250000 300000 350000 363725 400000 450000 481824 500000 550000"
COMMON="-datadir=$D -daemon -listen=0 -port=$((RP + 1)) -rpcport=$RP -rpcbind=127.0.0.1 -rpcallowip=127.0.0.1 -dbcache=1500 -prune=4000 -blocksonly=1 -printtoconsole=0"
running() { pgrep -f -- "-datadir=$D " >/dev/null; }
waitstop() { while running; do sleep 5; done; }
# -rpcwait gives up when the cookie is not written yet; retry until the node answers
rpc() { for _ in $(seq 120); do $C -rpcwait "$@" 2>/dev/null && return 0; sleep 2; done; $C "$@"; }
for H in $HS; do
  [ -s "$W/dumps/dump_$H.json" ] && { echo "$(date -Is) $H already dumped"; continue; }
  if [ -f "$W/fast" ]; then PRE=""; PAR=6; else PRE="nice -n 19 ionice -c3"; PAR=2; fi
  t0=$(date +%s)
  have=-1
  if [ -d "$D/blocks" ]; then $PRE bitcoind $COMMON -connect=0 -par=$PAR >/dev/null; have=$(rpc getblockcount); rpc stop >/dev/null; waitstop; fi
  if [ "$have" -le "$H" ]; then
    echo "$(date -Is) sync $have -> $((H + 1)) (par=$PAR ${PRE:+throttled})"
    $PRE bitcoind $COMMON -connect=127.0.0.1 -maxconnections=1 -par=$PAR -stopatheight=$((H + 1)) >/dev/null
    waitstop
  fi
  t1=$(date +%s)
  $PRE bitcoind $COMMON -connect=0 -par=$PAR >/dev/null
  have=$(rpc getblockcount)
  if [ "$have" -lt "$H" ]; then echo "$(date -Is) FAIL node at $have < $H"; $C stop; waitstop; exit 1; fi
  rm -f "$W/dumps/utxo_$H.dat"
  if ! $C -rpcclienttimeout=0 -named dumptxoutset "$W/dumps/utxo_$H.dat" rollback=$H > "$W/dumps/dump_$H.json.tmp" 2> "$W/dumps/dump_$H.err"; then
    echo "$(date -Is) FAIL dumptxoutset $H: $(cat "$W/dumps/dump_$H.err")"; $C stop; waitstop; exit 1
  fi
  mv "$W/dumps/dump_$H.json.tmp" "$W/dumps/dump_$H.json"
  t2=$(date +%s)
  echo "$(date -Is) $H dumped: node at $have, sync $((t1 - t0)) s, dump $((t2 - t1)) s, $(stat -c %s "$W/dumps/utxo_$H.dat") bytes; $(tr -d '\n ' < "$W/dumps/dump_$H.json")"
  rpc stop >/dev/null; waitstop
done
echo "$(date -Is) ALL DUMPED"
