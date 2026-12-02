#!/bin/bash
# The signet tip test of 02.12.2026 (approved: ~$2-3, at most 3 h of pod time): coordinator/tip_engine.py's signet
# linear chain (as tip_signet_a1.sh runs it) with the v1.0.0-beta.1 RELEASE artefacts instead of A1's pre-release ones:
# the release CUDA hzengine 5c055f58, the published core-signet image 4d7e85ba (key pin b85307ad, the release's
# hazync-keys-core-signet.tar.gz), and a signet host built from the v1.0.0-beta.1 tag (a signet host is never a release
# asset). Runs on hazync-coord.
#   run_tip_test.sh            # every check + the plan: NOTHING rented
#   run_tip_test.sh --live     # rents ONE pod (the cheapest in stock of A5000 / A40 / A6000 / L40S, secure)
# Caps: --budget-usd 3 (the run stops at the pod's price x 0.85 of it) and --minutes 170. Stop early (harvest, then
# release): systemctl stop sigtip-test.
set -euo pipefail
T=/root/signet-tip-test
SRC=$T/src/coordinator                        # the v1.0.0-beta.1 tree (tip_engine.py = main's)
DIST=/root/hz-beta1/dist
LEAVES=/root/signet-prep/leaves
STATES=/root/signet-prep/out
TIP_CMD="bitcoin-cli -signet -datadir=/root/signet-live getblockcount"
PIN=b85307ad21a9f8270b880b3818102b0500c42c6e841c167d4bd4de5ce9f28956   # core-signet, reproduce/engine-release.tsv
HOST=$T/dist/hazync-host-signet                                       # built from the tag (cpu_one_block.sh's notes)
# the pinned check here: the signet host too. The release's (mainnet) host refuses a signet proof by its profile byte
# ("REJECT profile 0xf5, this coordinator's image commits 0xf1", cpu1.out), as it must.
VERIFY_HOST=$HOST
KEY=/root/a1-agent/runpod.key
SSHK=$T/ssh/id_ed25519
die() { echo "run_tip_test: $*" >&2; exit 1; }
LIVE=""; case "${1:-}" in --live) LIVE=--live ;; "") ;; *) die "usage: $0 [--live]" ;; esac
[ -s "$KEY" ] || die "no RunPod key"
[ "$(sha256sum $DIST/hazync-engine-x86_64-linux-gnu-cuda | cut -c1-64)" = \
  5c055f5839f99fdace651b3873c443595dc3f8bbeb6b71e68ca456cc9d1ff211 ] || die "not the release CUDA hzengine"
systemctl is-active --quiet signet-prep || die "signet-prep is not running"
systemctl is-active --quiet signet-fetch || die "signet-fetch is not running"
! systemctl is-active --quiet sigtip-test || die "sigtip-test is already running"
[ -f "$SSHK" ] || { mkdir -p "$T/ssh" && chmod 700 "$T/ssh" && ssh-keygen -q -t ed25519 -N "" -C sigtip -f "$SSHK"; }
python3 "$SRC/tip_engine.py" start-height --network signet --bundles "$LEAVES" --tip-cmd "$TIP_CMD" | tee "$T/start.txt"
START=$(awk '/^START /{print $2}' "$T/start.txt"); [ -n "$START" ] || die "no start height"
mkdir -p "$T/runs"; RUN="$T/runs/st-$(date +%Y%m%d-%H%M%S)"
CMD=(python3 "$SRC/tip_engine.py" run --network signet --budget-usd 3 --minutes 170 --max-blocks 100
     --gpu-type "NVIDIA RTX A5000" --gpu-type "NVIDIA A40" --gpu-type "NVIDIA RTX A6000" --gpu-type "NVIDIA L40S"
     --tip-from "$START" --bundles "$LEAVES" --state-dir "$STATES" --tip-cmd "$TIP_CMD"
     --engine-bin "$DIST/hazync-engine-x86_64-linux-gnu-cuda" --engine-build "$DIST/hazync-engine-build.txt"
     --keys "$T/keys-core-signet" --vk-pin "$PIN" --host-bin "$HOST" --host "$VERIFY_HOST"
     --ssh-key "$SSHK" --runpod-key "$KEY" --rundir "$RUN")
if [ -z "$LIVE" ]; then "${CMD[@]}"; exit $?; fi
echo "launching sigtip-test: start $START, run directory $RUN, log $RUN.log"
systemd-run --unit=sigtip-test --collect -p TimeoutStopSec=900 -p KillMode=mixed -p Nice=5 \
  -p "StandardOutput=file:$RUN.log" -p "StandardError=file:$RUN.log" --setenv=PYTHONUNBUFFERED=1 "${CMD[@]}" --live
