#!/usr/bin/env bash
# Build the release product host (Linux, CPU): the engine's driver. Since CUTOVER C8 (engine/C8_PLAN.md) it carries no
# guest and no zkVM: prep, the board's commands (prove-range-bridge, fold-range, verify-any, method-id), engine-export,
# reorg / rewind / reforest. Proving is hzengine's (engine/host), which the host drives through HAZYNC_ENGINE.
#
#   ./prover/build-release.sh cpu          # -> $OUT/hazync-host-x86_64-linux-gnu (OUT default: ./dist)
#
# `cuda` is refused: the RISC Zero CUDA backend went with C8, so a CUDA product host would be the CPU one under another
# name (the GPU binary is hzengine's CUDA build, engine/RELEASE_TOOLING.md).
#
# Since 30.11.2026 this is reproduce/host-release.sh plus staging: the build runs from `git archive` of HEAD at fixed
# paths in the pinned image reproduce/host.Dockerfile (ubuntu:22.04 by digest, apt from a dated snapshot, Rust 1.99.1 by
# archive hash), with an empty cargo home and target, then the smoke test in a container with no network (the genesis
# tip, method-id's refusal with no engine and the board key's image with one, prep 1..200 from genesis, verify-any
# --check-end of swiftsync-verify/tests/data/engine200's proof: RANGE-OK ... end=board, two forgeries refused) and the
# glibc floor (2.34, scripts/check-glibc-floor.sh). Its bytes are recorded in reproduce/host.expected; this script says
# whether the build is that record and stages it either way (a development build is not a release: scripts/release.sh
# and scripts/release_records.py refuse a host that is not the record).
#
# What it no longer has: IMAGE (the base image from the shell), HAZYNC_REUSE_TARGET (a warm target kept between builds:
# every build starts empty now, so there is nothing to reuse and no clean-build stamp to write), rustup and the live
# Ubuntu archive. The tree is no longer mounted: a branch switch during a build cannot reach the binary.
# Env: OUT · CARGO_BUILD_JOBS and DOCKER_CPUS (spread the work only).
set -euo pipefail

MODE="${1:-}"
case "$MODE" in
    cpu) ;;
    cuda) echo "$0 cuda: the product host has no CUDA backend since CUTOVER C8 (RISC Zero removed); proving on a GPU" >&2
          echo "is hzengine's CUDA build (engine/RELEASE_TOOLING.md). Build the product host with: $0 cpu" >&2
          exit 2 ;;
    *) echo "usage: $0 cpu" >&2; exit 2 ;;
esac

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="${OUT:-$REPO/dist}"
asset=hazync-host-x86_64-linux-gnu
mkdir -p "$OUT"
B=$(mktemp -d); trap 'rm -rf "$B"' EXIT
echo "== building the product host from $(git -C "$REPO" rev-parse --short HEAD) (git archive) in reproduce/host.Dockerfile =="
"$REPO/reproduce/host-release.sh" --out "$B/out"
# Install atomically: `cp` writes THROUGH an existing file, and the destination may be a binary live processes are
# running (2026-07-31). rename(2) swaps the directory entry and leaves the old inode alone until its last user exits.
# The old clean-build stamp is removed: nothing writes or reads it any more.
rm -f "$OUT/.clean-build-$asset"
install -m 0755 "$B/out/$asset" "$OUT/.$asset.tmp.$$"
mv -f "$OUT/.$asset.tmp.$$" "$OUT/$asset"
echo
if "$REPO/scripts/check-host-expected.sh" "$OUT/$asset"; then
    echo "wrote $OUT/$asset: the recorded build (reproduce/host.expected)"
else
    echo "wrote $OUT/$asset: NOT reproduce/host.expected's (a development build; a release refuses it)" >&2
fi
