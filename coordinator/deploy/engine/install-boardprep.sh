#!/bin/bash
# install-boardprep.sh <host_lz binary> on hazync-proof: the engine board pass's dirs, scripts and units (PREP proposal
# 02.12.2026, option A1; modelled on install.sh). Makes NEW paths only; never touches hazync-engine-prep, the RISC Zero
# libzync-* runs or their dirs. Also makes the engine coordinator's directory (hazync-owned) with the two reorg-ack
# directories the preps wait in: reorg-acks (this pass) and reorg-acks-tip (hazync-engine-prep, the tip run).
# Starts nothing: `systemctl enable --now hazync-engine-boardfetch hazync-engine-boardprep` after.
# Stop: `systemctl disable --now hazync-engine-boardprep hazync-engine-boardfetch` (resumes from its newest save point).
set -euo pipefail
BIN=$(readlink -f "${1:?usage: install-boardprep.sh <host_lz>}")
HERE=$(cd "$(dirname "$0")" && pwd); REPO=$(cd "$HERE/../../.." && pwd)
R=/srv/bulk/hazync-engine-board; F=/var/lib/hazync-engine-boardprep
for d in "$R" "$F"; do [ ! -e "$d" ] || { echo "$d exists: refusing (an install is for a fresh run)" >&2; exit 1; }; done
mkdir -p "$R/bin" "$R/blocks" "$R/leaves" "$F/cl" "$F/trie" "$F/out"
for d in cl trie out; do ln -s "$F/$d" "$R/$d"; done
install -d -o hazync -g hazync /var/lib/hazync-engine-board /var/lib/hazync-engine-board/reorg-acks /var/lib/hazync-engine-board/reorg-acks-tip
install -m 0755 "$BIN" "$R/bin/host_lz"
install -m 0755 "$REPO/coordinator/deploy/libzync/libzync-prep-run.sh" "$R/bin/libzync-prep-run.sh"
install -m 0644 "$REPO/prover/fetch_block_rpc.py" "$R/bin/fetch_block_rpc.py"
install -m 0644 "$HERE/hazync-engine-boardprep.service" "$HERE/hazync-engine-boardfetch.service" /etc/systemd/system/
systemctl daemon-reload
sha256sum "$R/bin/"* /etc/systemd/system/hazync-engine-board*.service
