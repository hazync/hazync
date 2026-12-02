#!/bin/bash
# One signet block proved on the CPU with the v1.0.0-beta.1 release artefacts, exactly as tip_engine.py's
# linear_block_script proves the chain's FIRST block on the pod (a leaf: a base step on prep's S(h-1)), then
# `hzengine pack` and the pinned check here (`verify-any <chain> <h> --check-end`, the release key + its pin), by the
# release's mainnet host AND the signet host. Runs on hazync-coord before renting (signet tip test, 02.12.2026).
#   cpu_one_block.sh <height> <workdir>
set -u
H=${1:?height}; W=${2:?workdir}
T=/root/signet-tip-test; DIST=/root/hz-beta1/dist; LEAVES=/root/signet-prep/leaves; STATES=/root/signet-prep/out
SIGHOST=$T/dist/hazync-host-signet; RELHOST=$DIST/hazync-host-x86_64-linux-gnu
PIN=b85307ad21a9f8270b880b3818102b0500c42c6e841c167d4bd4de5ce9f28956   # core-signet, reproduce/engine-release.tsv
export HAZYNC_ENGINE=$DIST/hazync-engine-x86_64-linux-gnu HAZYNC_ENGINE_KEYS=$T/keys-core-signet
export HAZYNC_ENGINE_VK=$T/keys-core-signet/vk.bin HAZYNC_ENGINE_VK_PIN=$PIN
unset HAZYNC_ENGINE_GPUS HAZYNC_LEAF_PREV HAZYNC_ENGINE_DEV
rm -rf "$W" && mkdir -p "$W/anchor" && cd "$W" || exit 1
cp "$LEAVES/leaf_$H.bin" . && cp "$LEAVES/leaf_$H.bin" anchor/
s=$(date +%s); HAZYNC_LEAF_BUNDLE=$W/leaf_$H.bin $SIGHOST libzync-prove-range "$H" "$H" "$W/run" leaf "$W/run" > prove.log 2>&1
echo "PROVE $H rc=$? $(( $(date +%s) - s )) s"
s=$(date +%s); "$HAZYNC_ENGINE" pack --dir "$HAZYNC_ENGINE_KEYS" --proof "$W/run/block_$H.ovm" --out "$W/chain_$H.bin" > pack.log 2>&1
echo "PACK rc=$? $(( $(date +%s) - s )) s"
cat run/times.tsv 2>/dev/null
for host in "$SIGHOST" "$RELHOST"; do
  HAZYNC_BRIDGE_OUT=$W/anchor HAZYNC_LZ_STATE_DIR=$STATES "$host" verify-any "$W/chain_$H.bin" "$H" --check-end > "verify-$(basename "$host").log" 2>&1
  echo "VERIFY $(basename "$host") rc=$? $(grep -E '^(RANGE-OK|REJECT)' "verify-$(basename "$host").log" | head -1)"
done
# the release's standalone verifier (swiftsync-verify): the signet network, the image and the pinned key, anchored at
# prep's S(h-1), the chain's hashes checked against the signet node
IMG=4d7e85baa1d32232b518327ad34dbce4a3301f77b43a9844f73fe2184177d48c
"$DIST/hazync-verify-x86_64-linux-gnu" --network signet --image $IMG --vk "$HAZYNC_ENGINE_VK" --vk-sha256 $PIN \
  --anchor "$STATES/state_$((H - 1)).json" --bitcoin-cli "bitcoin-cli -signet -datadir=/root/signet-live" \
  "$W/chain_$H.bin" > verify-standalone.log 2>&1
echo "VERIFY standalone rc=$? $(tail -c 400 verify-standalone.log | tr '\n' ' ')"
