#!/bin/bash
# gpu_run.sh [--live]: the GPU half of the signature-batching measurement (engine/results/sig_direct_976379). ONE RTX PRO
# 6000 Blackwell Workstation Edition pod (RunPod, SECURE, 1 GPU) proves pod.tgz (make_bundles.sh: 976,379 batched and
# all-direct, each twice, interleaved b, d, b, d after an untimed warm-up of the batched export) with the v1.0.2 release
# prover (the CUDA hzengine and the core keys from the release's signed SHA256SUMS), at the engine's defaults.
#
# It is the era benchmark's runner unchanged (engine/bench/era/run_card.py: price check, hard budget + deadline, boot
# markers, harvest with retries and sha256 BEFORE the release by the run's prefix, every proof verified here under the
# pinned key). Per proof it records (prove_loop.sh): wall time, leaves and aggregate seconds (REPORT.txt), peak GPU memory
# and mean utilisation (nvidia-smi every 500 ms), the prover's peak resident memory (/usr/bin/time -v, when the pod has
# it). Then summarize.py writes summary.tsv / summary.md in the run dir.
#
# Without --live: every check (bundle, image, signature, card, listed price) and then it stops; nothing is rented.
# ⛔ --live SPENDS MONEY: only when the rental has been agreed. Environment:
#   BUNDLE (default /root/sigdirect/bundles/pod.tgz; its sha256 must equal pod.tgz.sha256 beside it)
#   BUDGET_USD (default 2), MINUTES (default 40): the run stops at the shorter of the two (run_card.py)
#   RUNDIR (default gpu-<UTC time> beside the bundle), REPO (default the checkout this script is in)
#   RUNPOD_API_KEY_FILE (default ~/.runpod.key), GNUPGHOME (the release signing key 852C2B31 must be in it)
# Where: run_card.py needs the RunPod key, which is on the laptop, not on hazync-coord. From a checkout of this branch:
#   scp hazync-coord:/root/sigdirect/bundles/pod.tgz hazync-coord:/root/sigdirect/bundles/pod.tgz.sha256 .
#   BUNDLE=$PWD/pod.tgz bash engine/bench/sig_direct/gpu_run.sh            # the checks only
#   BUNDLE=$PWD/pod.tgz bash engine/bench/sig_direct/gpu_run.sh --live     # rents ONE pod
set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd); REPO=${REPO:-$(cd "$HERE/../../.." && pwd)}
BUNDLE=${BUNDLE:-/root/sigdirect/bundles/pod.tgz}
CARD="NVIDIA RTX PRO 6000 Blackwell Workstation Edition"
TAG=v1.0.2
BUDGET_USD=${BUDGET_USD:-2}; MINUTES=${MINUTES:-40}
RUNDIR=${RUNDIR:-$(dirname "$BUNDLE")/gpu-$(date -u +%Y%m%d-%H%M%S)}
LIVE=; [ "${1:-}" = --live ] && LIVE=--live
[ -s "$BUNDLE" ] || { echo "gpu_run: no bundle $BUNDLE (make_bundles.sh)" >&2; exit 1; }
want=$(cut -c1-64 "$BUNDLE.sha256" 2>/dev/null || true)
[ "$(sha256sum "$BUNDLE" | cut -c1-64)" = "$want" ] || { echo "gpu_run: $BUNDLE is not the bundle of $BUNDLE.sha256" >&2; exit 1; }
echo "gpu_run: $CARD, $TAG, bundle $BUNDLE (${want:0:16}), budget \$$BUDGET_USD, $MINUTES min, run dir $RUNDIR ${LIVE:-(dry: nothing is rented)}"
rc=0
python3 "$REPO/engine/bench/era/run_card.py" run --card "$CARD" --bundle "$BUNDLE" --budget-usd "$BUDGET_USD" \
  --minutes "$MINUTES" --release "$TAG" --rundir "$RUNDIR" $LIVE || rc=$?
if [ -n "$LIVE" ] && [ -d "$RUNDIR/pod/out" ]; then
  python3 -I "$HERE/summarize.py" "$RUNDIR" || echo "gpu_run: summarize.py failed (the harvest is in $RUNDIR/pod)" >&2
fi
exit "$rc"
