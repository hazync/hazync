#!/bin/bash
# Stage A coin match, our side: for each H (ascending) once its Core dump, headers and tracked list exist, run
# zapps/assume's `assume_state` (prep's state_<H>.json vs the snapshot, ECMH = live_hash), compare the checker's
# hash_serialized_3 with Core's txoutset_hash, delete the snapshot on MATCH, stop on anything else (snapshot kept).
# Re-run 21.12.2026 (../RESULTS.md): ../../coin_match_stageA's driver with only W (and, for the dump, the RPC port)
# changed; assume_state built at 3c9c5e6d (v1.0.2).
set -uo pipefail
W=/root/coinmatch-f59/a; B=$W/src/zapps/assume/target/release/examples/assume_state
HS="50000 91880 100000 150000 174000 200000 227931 250000 300000 350000 363725 400000 450000 481824 500000 550000"
for H in $HS; do
  grep -q "^$H " "$W/check.tsv" 2>/dev/null && continue
  until [ -s "$W/dumps/dump_$H.json" ] && [ -s "$W/inputs/tracked_$H.txt" ] && [ -s "$W/inputs/headers_0_$H.bin" ]; do sleep 30; done
  core=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["txoutset_hash"])' "$W/dumps/dump_$H.json")
  ccoins=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["coins_written"])' "$W/dumps/dump_$H.json")
  sha=$(sha256sum "$W/dumps/utxo_$H.dat" | cut -c1-64); size=$(stat -c %s "$W/dumps/utxo_$H.dat")
  ntr=$(grep -vc '^#' "$W/inputs/tracked_$H.txt")
  out=$("$B" "$W/states/state_$H.json" "$W/inputs/headers_0_$H.bin" "$W/inputs/tracked_$H.txt" "$W/dumps/utxo_$H.dat" 2>&1); rc=$?
  echo "$(date -Is) H=$H rc=$rc snapshot sha256 $sha $size bytes; tracked listed $ntr; core txoutset_hash $core coins_written $ccoins" >> "$W/check.log"
  echo "$out" >> "$W/check.log"
  hs3=$(sed -n 's/.*hash_serialized_3 \([0-9a-f]\{64\}\).*/\1/p' <<<"$out")
  if [ $rc = 0 ] && [[ "$out" == UNPROVEN-STATE-MATCH* ]] && [ "$hs3" = "$core" ]; then
    echo "$H MATCH $(sed -n 's/.*coins \([0-9]*\) value \([0-9]*\) tracked \([0-9]*\) of \([0-9]*\) listed.*; \([0-9.]*\) s, \([0-9.]*\) us\/coin.*/\1 \2 \3 \4 \5 \6/p' <<<"$out") $hs3 $core $ccoins $sha" >> "$W/check.tsv"
    rm -f "$W/dumps/utxo_$H.dat"
  else
    echo "$H STOP rc=$rc hs3=$hs3 core=$core" >> "$W/check.tsv"
    echo "$(date -Is) STOPPED at $H (snapshot kept)" >> "$W/check.log"; exit 1
  fi
done
echo "$(date -Is) ALL CHECKED" >> "$W/check.log"
