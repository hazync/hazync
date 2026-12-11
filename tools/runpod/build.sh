#!/usr/bin/env bash
# Build the RunPod prover image from one release's signed assets (tools/runpod/Dockerfile, docs/RUNPOD.md).
#
#   tools/runpod/build.sh <tag> [image]          # image defaults to ghcr.io/hazync/hazync-prover:<tag>
#
# The core image id and key pin come from THE TAG's reproduce/engine-release.tsv (git show <tag>:...), never from the
# working tree, so the image is checked against what that release published. The build downloads the assets itself
# and fails on a bad signature, a bad SHA-256, a key that is not the pin, or a host that reports another image.
#
# Env:
#   RELEASE_URL   where the assets are fetched (default https://github.com/hazync/hazync/releases/download/<tag>);
#                 the tests point it at a local copy, which is still checked against the signature and the sums
#   NETWORK       docker build --network (default: docker's own; the tests use host to reach a local server)
set -euo pipefail
TAG="${1:?usage: $0 <tag> [image]}"
IMAGE="${2:-ghcr.io/hazync/hazync-prover:$TAG}"
cd "$(dirname "${BASH_SOURCE[0]}")/../.."

[[ "$TAG" =~ ^v[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.]+)?$ ]] || { echo "not a release tag: '$TAG'" >&2; exit 1; }
tsv=$(git show "$TAG:reproduce/engine-release.tsv" 2>/dev/null) \
  || { echo "cannot read reproduce/engine-release.tsv at $TAG (git fetch origin tag $TAG?)" >&2; exit 1; }
read -r _ net mid pin < <(awk '$1 == "core" {print; exit}' <<< "$tsv") || true
[ "${net:-}" = mainnet ] && [[ "${mid:-}" =~ ^[0-9a-f]{64}$ ]] && [[ "${pin:-}" =~ ^[0-9a-f]{64}$ ]] \
  || { echo "no 'core mainnet <image id> <key pin>' line in $TAG's reproduce/engine-release.tsv" >&2; exit 1; }

args=(--build-arg "TAG=$TAG" --build-arg "CORE_IMAGE_ID=$mid" --build-arg "ENGINE_VK_PIN=$pin"
      --build-context "scripts=scripts" -t "$IMAGE" -f tools/runpod/Dockerfile)
[ -n "${RELEASE_URL:-}" ] && args+=(--build-arg "RELEASE_URL=$RELEASE_URL")
[ -n "${NETWORK:-}" ] && args+=(--network "$NETWORK")
echo "building $IMAGE from $TAG (core image ${mid:0:16}..., key pin ${pin:0:16}...)"
DOCKER_BUILDKIT=1 docker build "${args[@]}" tools/runpod
