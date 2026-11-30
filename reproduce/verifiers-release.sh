#!/bin/bash
# verifiers-release.sh [--out DIR] [--rev REV]: the RELEASE verifier CLIs of a COMMIT, built in
# reproduce/verifiers.Dockerfile (Fable f3 #4, 30.11.2026):
#   DIR/hazync-verify-x86_64-linux-gnu            the libzync verifier (swiftsync-verify), x86_64
#   DIR/hazync-verify-aarch64                     the same, cross-compiled for aarch64 (release-sign.yml builds this one)
#   DIR/hazync-zapp-<name>-x86_64-linux-gnu       every zAPP CLI (zapps/<name>/cli), x86_64
#   DIR/SHA256SUMS, DIR/VERIFIERS_BUILD           their hashes; what built them (commit, image, rustc, apt packages)
# (default DIR reproduce/out-verifiers). HAZYNC_VERIFIERS_ASSETS="<asset> ..." (default: every one above) builds a subset; each asset
# is built on its own (its own target directory), so a subset gives the same bytes as the whole set.
# The result must be reproduce/verifiers.expected's: scripts/package-release.sh, scripts/release.sh and
# release-sign.yml refuse anything else; CI's verifiers-reproducible job rebuilds them all and compares.
#
# What fixes the bytes (the pattern of reproduce/hzengine-release.sh):
#   - the commit's tracked files (`git archive`: uncommitted edits never reach a binary) at /root/verifiers-kit,
#     CARGO_HOME /root/.cargo, every target directory under /root/verifiers-target: every path a binary records
#     (panic locations of the crate sources, the registry's and OpenVM's checkouts among them) is the same on every
#     machine;
#   - the image (reproduce/verifiers.Dockerfile): ubuntu:22.04 by digest, apt from a dated snapshot, Rust 1.99.0's
#     component archives by SHA-256. Nothing from the environment changes it: there is no IMAGE or toolchain knob
#     (build-linux-verifier.sh's IMAGE and HAZYNC_VERIFIER_TOOLCHAIN are gone);
#   - each crate's Cargo.lock (--locked; the build refuses a run that changed it), in a container with an EMPTY cargo
#     home and target: no volume, no cache, nothing kept from an earlier build (the old route kept the toolchain and
#     the extracted crate sources in two docker volumes and the target in the working tree, mounted read-write);
#   - every crate's release profile: one codegen unit, fat LTO, stripped, panic=abort.
# CARGO_BUILD_JOBS (passed through) and DOCKER_CPUS (docker run --cpus) only spread the work. Needs docker and the
# network (crates, OpenVM's git sources).
set -euo pipefail
SELF=$(realpath "${BASH_SOURCE[0]}")
REPO=$(cd "$(dirname "$SELF")/.." && pwd)
# <asset> <target triple> <crate dir> <bin>: the one list of what this builds (package-release.sh reads it with --list)
SPECS="hazync-verify-x86_64-linux-gnu x86_64-unknown-linux-gnu swiftsync-verify swiftsync-verify
hazync-verify-aarch64 aarch64-unknown-linux-gnu swiftsync-verify swiftsync-verify
hazync-zapp-assume-x86_64-linux-gnu x86_64-unknown-linux-gnu zapps/assume/cli zapp-assume
hazync-zapp-deposit-x86_64-linux-gnu x86_64-unknown-linux-gnu zapps/deposit/cli zapp-deposit
hazync-zapp-headers-x86_64-linux-gnu x86_64-unknown-linux-gnu zapps/headers/cli zapp-headers
hazync-zapp-hints-x86_64-linux-gnu x86_64-unknown-linux-gnu zapps/hints/cli zapp-hints
hazync-zapp-liveness-x86_64-linux-gnu x86_64-unknown-linux-gnu zapps/liveness/cli zapp-liveness
hazync-zapp-statement-x86_64-linux-gnu x86_64-unknown-linux-gnu zapps/statement/cli zapp-statement
hazync-zapp-utreexo-x86_64-linux-gnu x86_64-unknown-linux-gnu zapps/utreexo/cli zapp-utreexo
hazync-zapp-zeroconf-x86_64-linux-gnu x86_64-unknown-linux-gnu zapps/zeroconf/cli zapp-zeroconf"
if [ -n "${HAZYNC_VERIFIERS_IN_CONTAINER:-}" ]; then
    [ -f /etc/hazync-verifiers-build-container ] || { echo "$0: not the build container" >&2; exit 1; }
    t0=$(date +%s); say(){ echo "[$(( $(date +%s)-t0 )) s] $*"; }
    K=/root/verifiers-kit; T=/root/verifiers-target
    rm -rf "$K" "$T" /out/*; mkdir -p "$K" "$T" /out
    tar -x -f /in/src.tar -C "$K"
    say "commit $COMMIT (git archive); $(rustc --version)"
    export CARGO_TARGET_AARCH64_UNKNOWN_LINUX_GNU_LINKER=aarch64-linux-gnu-gcc
    for a in $ASSETS; do
        spec=$(awk -v a="$a" '$1 == a' <<< "$SPECS")
        [ -n "$spec" ] || { echo "'$a' is not a verifier asset of this commit" >&2; exit 1; }
        read -r _ triple crate bin <<< "$spec"
        lock=$(sha256sum "$K/$crate/Cargo.lock" | cut -c1-64)
        (cd "$K" && cargo build --release --locked --manifest-path "$crate/Cargo.toml" --bin "$bin" --target "$triple" \
             --target-dir "$T/$a" > "/root/build-$a.log" 2>&1) || {
            sed 's/\x1b\[[0-9;]*m//g' "/root/build-$a.log" | grep -n -E '^error|error:|fatal|Killed' | head -40 >&2
            echo "$a build failed (log /root/build-$a.log in the container)" >&2; exit 1; }
        [ "$(sha256sum "$K/$crate/Cargo.lock" | cut -c1-64)" = "$lock" ] || { echo "$a build changed $crate/Cargo.lock" >&2; exit 1; }
        install -m 0755 "$T/$a/$triple/release/$bin" "/out/$a"
        echo "lock $crate/Cargo.lock $lock" >> /root/locks
        say "$a built: $(sha256sum "/out/$a" | cut -c1-16) ($(stat -c%s "/out/$a") B)"
    done
    { echo "commit $COMMIT"
      echo "image reproduce/verifiers.Dockerfile $DOCKERFILE_SHA256"
      echo "rustc $(rustc --version)"
      echo "apt $(dpkg-query -W -f '${Package} ${Version}, ' gcc-11 libc6-dev gcc-11-aarch64-linux-gnu libc6-dev-arm64-cross)"
      sort -u /root/locks; } > /out/VERIFIERS_BUILD
    (cd /out && for a in $ASSETS; do sha256sum "$a"; done > SHA256SUMS)
    chown -R "${OUT_UID:-0}:${OUT_GID:-0}" /out
    exit 0
fi
OUT=$REPO/reproduce/out-verifiers; REV=HEAD
while [ $# -gt 0 ]; do case $1 in
    --out) OUT=$(realpath -m "$2"); shift 2;; --rev) REV=$2; shift 2;;
    --list) awk '{print $1, $3, $4}' <<< "$SPECS"; exit 0;;
    *) echo "usage: $0 [--out DIR] [--rev REV] | --list" >&2; exit 1;; esac; done
ASSETS=${HAZYNC_VERIFIERS_ASSETS:-$(awk '{print $1}' <<< "$SPECS" | tr '\n' ' ')}
for a in $ASSETS; do awk -v a="$a" '$1 == a {f=1} END {exit !f}' <<< "$SPECS" || { echo "$0: '$a' is not a verifier asset (--list)" >&2; exit 1; }; done
command -v docker >/dev/null || { echo "$0: docker is required" >&2; exit 1; }
[ -z "$(git -C "$REPO" status --porcelain --untracked-files=no)" ] || echo "note: the checkout has uncommitted changes; the build uses the commit ($REV, git archive)" >&2
COMMIT=$(git -C "$REPO" rev-parse --verify "$REV^{commit}")
IN=$(mktemp -d); trap 'rm -rf "$IN"' EXIT
git -C "$REPO" archive --format=tar "$COMMIT" > "$IN/src.tar"
# the image of the COMMIT's Dockerfile (the one VERIFIERS_BUILD names), not the working tree's
git -C "$REPO" show "$COMMIT:reproduce/verifiers.Dockerfile" > "$IN/verifiers.Dockerfile"
DSHA=$(sha256sum "$IN/verifiers.Dockerfile" | cut -c1-64)
TAG=hazync-verifiers-build:${DSHA:0:16}
docker image inspect "$TAG" > /dev/null 2>&1 || docker build -t "$TAG" -f "$IN/verifiers.Dockerfile" "$IN" >&2
mkdir -p "$OUT" && rm -rf "${OUT:?}"/*
# the container's script is the COMMIT's too (as hzengine-release.sh): no volumes, an empty cargo home and target
docker run --rm -e HAZYNC_VERIFIERS_IN_CONTAINER=1 -e COMMIT="$COMMIT" -e DOCKERFILE_SHA256="$DSHA" -e ASSETS="$ASSETS" \
    -e OUT_UID="$(id -u)" -e OUT_GID="$(id -g)" \
    ${CARGO_BUILD_JOBS:+-e "CARGO_BUILD_JOBS=$CARGO_BUILD_JOBS"} ${DOCKER_CPUS:+--cpus "$DOCKER_CPUS"} \
    -v "$IN":/in:ro -v "$OUT":/out \
    "$TAG" bash -c 'tar -x -O -f /in/src.tar reproduce/verifiers-release.sh > /root/verifiers-release.sh && bash /root/verifiers-release.sh'
# the hosts' glibc floor, checked here (the checker is the checkout's; it reads aarch64 ELFs too)
for a in $ASSETS; do "$REPO/scripts/check-glibc-floor.sh" "$OUT/$a"; done
cat "$OUT/VERIFIERS_BUILD" "$OUT/SHA256SUMS"
