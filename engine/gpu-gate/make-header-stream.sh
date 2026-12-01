#!/bin/bash
# make-header-stream.sh [headers.txt]: the hdr entry's input, headers_0_975278.stream (the whole header chain 0..975,278
# as the headers zAPP's guest reads it: hdrtool.py stream), too large for git (78 MB). It is made here, deterministically,
# from a mainnet node's headers (hdrtool.py fetch: bitcoin-cli, BITCOIN_CLI / BITCOIN_DATADIR) or a "height hex80"
# headers file you already have, and must be the file SHA256SUMS names: anything else is refused and not written. Run it
# once on the machine that runs scripts/release-gpu-gate.sh (the gate checks every fixture against SHA256SUMS before
# renting anything).
set -euo pipefail
cd "$(dirname "$(realpath "${BASH_SOURCE[0]}")")"
T=../zapps/headers/hdrtool.py
OUT=headers_0_975278.stream
want=$(awk -v n="$OUT" '$2 == n {print $1}' SHA256SUMS)
[[ "$want" =~ ^[0-9a-f]{64}$ ]] || { echo "make-header-stream.sh: SHA256SUMS names no $OUT"; exit 1; }
if [ -f "$OUT" ] && [ "$(sha256sum "$OUT" | cut -c1-64)" = "$want" ]; then echo "$OUT is already the pinned file ($want)"; exit 0; fi
W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
H=${1:-}
if [ -z "$H" ]; then
    H=$W/h0_975278.txt
    echo "fetching headers 0..975,278 from the node (bitcoin-cli)..."
    python3 -I "$T" fetch 0 975278 "$H"
fi
python3 -I "$T" stream "$H" "$W/$OUT"
got=$(sha256sum "$W/$OUT" | cut -c1-64)
[ "$got" = "$want" ] || { echo "make-header-stream.sh: the stream made is $got, SHA256SUMS pins $want: not written"; exit 1; }
mv "$W/$OUT" "$OUT"
echo "$OUT written ($got)"
