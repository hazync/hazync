#!/bin/bash
# Run A1 (approved 30.11.2026): the signet tip followed for a day on ONE cheap GPU pod, as a LINEAR chain on the engine.
# Runs on hazync-coord (prep's leaves and the signet node are there). Every path below is that box's.
#
#   coordinator/tip_signet_a1.sh            # every check + the plan: NOTHING rented
#   coordinator/tip_signet_a1.sh --live     # rents ONE pod (A40, else A6000; secure), as a transient systemd unit
#
# What it does:
#   start height  tip_engine.py start-height: min(node tip - 2, prep's highest bundle); refused when prep is more than
#                 6 blocks behind the tip (launch when prep has caught up) or a bundle it needs is missing. So the
#                 anchored block and one more are proved at once, then each new block as it arrives.
#   caps          --minutes 1440 (a day) and --budget-usd 25: the run stops at the shorter (the budget at the pod's own
#                 price x 0.85, fold_rent's margin for the teardown). At $0.59-0.69/hr the day is the cap (~$14-17).
#   chain         block <start> a leaf on prep's S(start-1) (the anchor: readers say DEMO), every later block a
#                 recursive step verifying the previous proof in-guest; never a skipped block (a failed block stops it).
#   checks        each proof on the pod and here: verify-any <proof> <start> under the core-signet key pin published in
#                 reproduce/engine-release.tsv, here also --check-end against prep's state_<h>.json.
#   reorgs        the proofs are compared with prep's states and its REORG markers / reorg records (tip_engine.py
#                 ChainWatch): a reorg drops the proofs above the fork and proves the new branch from it; REORG_TOO_DEEP
#                 or a fork below the anchor stops the run (exit 4, a person decides: docs/libzync/REORG.md §11).
#   stalls        the node past the next height and no bundle for 45 min (or 120 min of such stalls in all): harvest,
#                 release, <rundir>/stop.json says why (A1 idled ~9.9 h with prep stopped).
#   harvest       logs, times, every chain_<h>.bin, fetched before the pod is released by the run's name prefix;
#                 `systemctl stop tip-a1` is a teardown (harvest, release), given 15 minutes before systemd kills it.
#   results       <rundir>/results.tsv (tip_engine.py summary <rundir>): per block, detect-to-verified (from the node
#                 reporting the height), the bundle wait, push, hints, chunk executions, chunk + trie proofs, the
#                 aggregate, pack, the pod's check, fetch, the check here, and whether it passed.
#
# Needs: the RunPod key in /root/a1-agent/runpod.key (mode 600; copied there by hand, never printed); the release's
# assets in $DIST (the CUDA hzengine, hazync-engine-build.txt, hazync-keys-core-signet.tar.gz); a signet host built
# from the same release tag in $HOST (a signet host is never a release asset).
#
# ⛔ No hash in this file. Run A1 named its pre-release hzengine (eb96f2e9) and key pin (96442cac) here, and the release
# then refused them (engine/results/signet_tip_test/RESULTS.md, finding 3). The values are read from the records of the
# tree this script runs from: the CUDA hzengine's sha256 from reproduce/hzengine.expected, the core-signet key pin
# from reproduce/engine-release.tsv (the published images). tip_engine.py prepare() checks the keys' image against
# reproduce/engine-ids.expected as well, before anything is rented.
set -euo pipefail

A=/root/a1-agent
SRC="${SRC:-$A/src/coordinator}"                      # a checkout of the release tag
REPRO="$SRC/../reproduce"
DIST="${DIST:-/root/hz-beta1/dist}"                   # the release's assets
LEAVES=/root/signet-prep/leaves
STATES=/root/signet-prep/out                          # its ../blocks holds prep's REORG markers (tip_engine.py finds it)
TIP_CMD="bitcoin-cli -signet -datadir=/root/signet-live getblockcount"
HZ="$DIST/hazync-engine-x86_64-linux-gnu-cuda"
HZB="$DIST/hazync-engine-build.txt"
KEYS_TGZ="$DIST/hazync-keys-core-signet.tar.gz"
HOST="${HOST:-$A/dist/hazync-host-x86_64-linux-gnu-signet}"
KEY="${RUNPOD_API_KEY_FILE:-$A/runpod.key}"
SSHK="$A/ssh/id_ed25519"

die() { echo "tip_signet_a1: $*" >&2; exit 1; }
HZ_SHA=$(awk '$1 == "hazync-engine-x86_64-linux-gnu-cuda" {print $2}' "$REPRO/hzengine.expected" 2>/dev/null)
PIN=$(awk '$1 == "core-signet" && $2 == "signet" {print $4}' "$REPRO/engine-release.tsv" 2>/dev/null)
[[ "$HZ_SHA" =~ ^[0-9a-f]{64}$ ]] || die "no CUDA hzengine line in $REPRO/hzengine.expected"
[[ "$PIN" =~ ^[0-9a-f]{64}$ ]] || die "no published core-signet image in $REPRO/engine-release.tsv"
KEYS="$A/keys-core-signet-${PIN:0:16}"
LIVE=""
case "${1:-}" in
  --live) LIVE=--live ;;
  "") ;;
  *) die "usage: $0 [--live]" ;;
esac

[ -s "$KEY" ] || die "no RunPod key at $KEY"
[ "$(stat -c %a "$KEY")" = 600 ] || die "$KEY must be mode 600"
[ "$(sha256sum "$HZ" | cut -c1-64)" = "$HZ_SHA" ] || die "$HZ is not the recorded release CUDA hzengine (${HZ_SHA:0:16})"
[ -s "$HZB" ] || die "no $HZB (the release's hazync-engine-build.txt: cuda_arch is checked against the cards)"
if [ ! -s "$KEYS/vk.bin" ]; then
  [ -s "$KEYS_TGZ" ] || die "no $KEYS_TGZ (the release's core-signet key tarball)"
  rm -rf "$KEYS.tmp" && mkdir -p "$KEYS.tmp" && tar -xzf "$KEYS_TGZ" -C "$KEYS.tmp" && mv "$KEYS.tmp" "$KEYS"
fi
[ "$(sha256sum "$KEYS/vk.bin" | cut -c1-64)" = "$PIN" ] || die "$KEYS/vk.bin is not the published core-signet pin (${PIN:0:16})"
[ -x "$HOST" ] || die "no signet host at $HOST (a development build: (cd prover && HAZYNC_LIBZYNC=1 HAZYNC_NETWORK=signet cargo build --release --locked -p host))"
free_gb=$(df --output=avail -BG / | tail -1 | tr -dc 0-9)
[ "$free_gb" -ge 20 ] || die "only ${free_gb} GB free on /"
systemctl is-active --quiet signet-prep || die "signet-prep is not running: no new bundles would come"
systemctl is-active --quiet signet-fetch || die "signet-fetch is not running: prep would not see new blocks"
! systemctl is-active --quiet tip-a1 || die "tip-a1 is already running"
if [ ! -f "$SSHK" ]; then
  mkdir -p "$A/ssh" && chmod 700 "$A/ssh"
  ssh-keygen -q -t ed25519 -N "" -C tip-a1 -f "$SSHK"
fi

python3 "$SRC/tip_engine.py" start-height --network signet --bundles "$LEAVES" --tip-cmd "$TIP_CMD" | tee "$A/start.txt"
START=$(awk '/^START /{print $2}' "$A/start.txt")
[ -n "$START" ] || die "no start height"
mkdir -p "$A/runs"
RUN="$A/runs/a1-$(date +%Y%m%d-%H%M%S)"
CMD=(python3 "$SRC/tip_engine.py" run --network signet --budget-usd 25 --minutes 1440 --max-blocks 400
     --tip-from "$START" --bundles "$LEAVES" --state-dir "$STATES" --tip-cmd "$TIP_CMD"
     --engine-bin "$HZ" --engine-build "$HZB" --keys "$KEYS" --vk-pin "$PIN" --host-bin "$HOST" --host "$HOST"
     --input-timeout-min 45 --idle-budget-min 120
     --ssh-key "$SSHK" --runpod-key "$KEY" --rundir "$RUN")

if [ -z "$LIVE" ]; then
  "${CMD[@]}"
  exit $?
fi
echo "launching tip-a1: start $START, run directory $RUN, log $RUN.log"
systemd-run --unit=tip-a1 --collect -p TimeoutStopSec=900 -p KillMode=mixed -p CPUAffinity=8-11 -p Nice=5 \
  -p "StandardOutput=file:$RUN.log" -p "StandardError=file:$RUN.log" --setenv=PYTHONUNBUFFERED=1 \
  "${CMD[@]}" --live
echo "follow: tail -f $RUN.log    stop (harvests, then releases): systemctl stop tip-a1"
echo "results: python3 $SRC/tip_engine.py summary $RUN"
