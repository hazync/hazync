# The "Prove Bitcoin on RunPod" image (docs/RUNPOD.md): the released Linux prover files, checked, and an entrypoint.
#
# NOTHING IS COMPILED HERE. Stage `verify` downloads one release's assets, checks SHA256SUMS.txt's PGP signature
# against the release key and every file's SHA-256, and checks the core key file against the published pin. Any
# failure fails the build. The runtime stage copies those exact bytes in, so the image holds the released files and
# nothing rebuilt from them.
#
# Build it with tools/runpod/build.sh, which reads the pins from the tag's reproduce/engine-release.tsv and passes
# scripts/ as the `scripts` build context (for scripts/release-gpg-check.sh):
#
#   tools/runpod/build.sh v1.0.0 [image name]
#
# ubuntu:22.04 (glibc 2.35, above the release binaries' 2.34 floor). The CUDA engine links its CUDA runtime statically
# and needs only the driver's libcuda.so.1, which the NVIDIA container runtime mounts in, so no CUDA base image.
ARG BASE=ubuntu:22.04@sha256:b000e69a50ff940390233025e7a337fb8469b509e2334fa4d018ac30f3e18cdb

FROM ${BASE} AS verify
ARG TAG
ARG RELEASE_URL=https://github.com/hazync/hazync/releases/download/${TAG}
ARG RELEASE_PGP_URL=https://github.com/defenwycke.gpg
ARG RELEASE_FPR=777FE81F8CC077FD3D08055E852C2B3190F5B928
ARG CORE_IMAGE_ID
ARG ENGINE_VK_PIN
RUN apt-get update -qq \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends ca-certificates curl gnupg >/dev/null \
 && rm -rf /var/lib/apt/lists/*
COPY --from=scripts release-gpg-check.sh /usr/local/bin/release-gpg-check.sh
WORKDIR /opt/hazync
SHELL ["/bin/bash", "-o", "pipefail", "-c"]
# The six files the Linux guide installs, plus the CPU engine (HAZYNC_ENGINE_FLAVOUR=cpu, for testing the image on a
# machine with no GPU; the pod proves with the CUDA one).
RUN set -eu; \
    [[ "$TAG" =~ ^v[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.]+)?$ ]] || { echo "TAG is not a release tag: '$TAG'" >&2; exit 1; }; \
    [[ "$CORE_IMAGE_ID" =~ ^[0-9a-f]{64}$ ]] || { echo "CORE_IMAGE_ID must be 64 hex digits" >&2; exit 1; }; \
    [[ "$ENGINE_VK_PIN" =~ ^[0-9a-f]{64}$ ]] || { echo "ENGINE_VK_PIN must be 64 hex digits" >&2; exit 1; }; \
    FILES="hazync-engine-x86_64-linux-gnu-cuda hazync-engine-x86_64-linux-gnu hazync-host-x86_64-linux-gnu hazync-keys-core.tar.gz hazync-worker hazync-run-workers.sh hazync-verify-x86_64-linux-gnu"; \
    for f in $FILES SHA256SUMS.txt SHA256SUMS.txt.asc; do curl -fsSL --retry 3 -o "$f" "$RELEASE_URL/$f"; done; \
    curl -fsSL --retry 3 "$RELEASE_PGP_URL" | gpg --batch --quiet --import; \
    release-gpg-check.sh SHA256SUMS.txt.asc SHA256SUMS.txt "$RELEASE_FPR"; \
    want=$(wc -w <<< "$FILES"); \
    got=$(grep -cE " ($(tr ' ' '|' <<< "$FILES"))\$" SHA256SUMS.txt || true); \
    [ "$got" = "$want" ] || { echo "SHA256SUMS.txt lists $got of the $want files" >&2; exit 1; }; \
    grep -E " ($(tr ' ' '|' <<< "$FILES"))\$" SHA256SUMS.txt | sha256sum -c -; \
    head -1 SHA256SUMS.txt | grep -qE "^# hazync ${TAG//./\\.} commit [0-9a-f]{40} image ${CORE_IMAGE_ID}\$" \
      || { echo "SHA256SUMS.txt's first line is not release $TAG with image $CORE_IMAGE_ID: $(head -1 SHA256SUMS.txt)" >&2; exit 1; }; \
    head -1 SHA256SUMS.txt > RELEASE; \
    mkdir keys-core && tar xzf hazync-keys-core.tar.gz -C keys-core && rm hazync-keys-core.tar.gz; \
    [ "$(sha256sum keys-core/vk.bin | cut -c1-64)" = "$ENGINE_VK_PIN" ] || { echo "keys-core/vk.bin is not the pinned key $ENGINE_VK_PIN" >&2; exit 1; }; \
    chmod 0755 hazync-engine-x86_64-linux-gnu-cuda hazync-engine-x86_64-linux-gnu hazync-host-x86_64-linux-gnu hazync-worker hazync-run-workers.sh hazync-verify-x86_64-linux-gnu; \
    mid=$(HAZYNC_ENGINE=/opt/hazync/hazync-engine-x86_64-linux-gnu HAZYNC_ENGINE_KEYS=/opt/hazync/keys-core \
          ./hazync-host-x86_64-linux-gnu method-id | grep -oE '[0-9a-f]{64}' | head -1); \
    [ "$mid" = "$CORE_IMAGE_ID" ] || { echo "the host reports image '$mid', not the published $CORE_IMAGE_ID" >&2; exit 1; }; \
    ln -s hazync-worker hazync; \
    rm SHA256SUMS.txt.asc; \
    echo "verified $TAG: signature, $want SHA-256 lines, key pin, image $CORE_IMAGE_ID"

FROM ${BASE}
ARG TAG
ARG CORE_IMAGE_ID
ARG ENGINE_VK_PIN
LABEL org.opencontainers.image.source="https://github.com/hazync/hazync" \
      org.opencontainers.image.title="hazync-prover" \
      org.opencontainers.image.description="Proves Bitcoin blocks for the Hazync engine board with the signed release files" \
      org.opencontainers.image.version="${TAG}" \
      org.opencontainers.image.licenses="MIT"
# python3-cryptography: the worker signs with it. curl, procps: the launcher's board check and its process control.
# tini: PID 1, so SIGTERM reaches the entrypoint (which drains) and orphaned children are reaped.
RUN apt-get update -qq \
 && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
      ca-certificates curl procps python3 python3-cryptography tini >/dev/null \
 && rm -rf /var/lib/apt/lists/*
COPY --from=verify /opt/hazync /opt/hazync
COPY entrypoint.sh /usr/local/bin/hazync-pod
ENV PATH=/opt/hazync:$PATH \
    NVIDIA_DRIVER_CAPABILITIES=compute,utility \
    HAZYNC_RELEASE=${TAG} \
    HAZYNC_HOST=/opt/hazync/hazync-host-x86_64-linux-gnu \
    HAZYNC_ENGINE_KEYS=/opt/hazync/keys-core \
    HAZYNC_ENGINE_VK=/opt/hazync/keys-core/vk.bin \
    HAZYNC_ENGINE_VK_PIN=${ENGINE_VK_PIN} \
    HAZYNC_CORE_IMAGE_ID=${CORE_IMAGE_ID}
WORKDIR /opt/hazync
ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/hazync-pod"]
CMD ["prove"]
