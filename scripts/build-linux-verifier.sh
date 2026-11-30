#!/usr/bin/env bash
# Build one release verifier CLI (the libzync verifier swiftsync-verify, or a zAPP CLI) on the hosts' glibc floor,
# by reproduce/verifiers-release.sh, and stage it only when it is the bytes reproduce/verifiers.expected records.
#
#   scripts/build-linux-verifier.sh x86_64  <out file>    # hazync-verify-x86_64-linux-gnu
#   scripts/build-linux-verifier.sh aarch64 <out file>    # hazync-verify-aarch64, cross-compiled
#   scripts/build-linux-verifier.sh x86_64 <out file> zapps/headers/cli zapp-headers   # a zAPP CLI
#   ... --unrecorded                                      # a development build: stage it whatever its hash
#
# WHY. Every verifier from v0.23.0 to v0.27.0 was built by the build machine's OWN toolchain and needed GLIBC_2.39,
# while the hosts need 2.34 (20.11.2026). Then this script built it in the hosts' ubuntu:22.04 image from the LIVE
# tree mounted read-write, with a target directory kept between releases, two docker volumes holding the toolchain
# and crate sources, and IMAGE / HAZYNC_VERIFIER_TOOLCHAIN from the shell able to change the base image or the
# compiler unseen; no hash was recorded (Fable f3 #4, 30.11.2026). Now reproduce/verifiers-release.sh builds from
# `git archive` of HEAD at fixed paths in a pinned image with an empty cargo home, and its bytes are recorded.
# scripts/package-release.sh calls verifiers-release.sh itself (one run for every x86_64 CLI); this wrapper is the
# one-binary route (release-sign.yml before reproduce/verifiers-release.sh existed called it for aarch64).
#
# Needs docker only (no Rust on the machine). No environment variable changes what is built.
set -euo pipefail
ARCH="${1:-}"; OUT="${2:-}"; CRATE="${3:-swiftsync-verify}"; BINNAME="${4:-swiftsync-verify}"
UNRECORDED=0; for a in "$@"; do [ "$a" = --unrecorded ] && UNRECORDED=1; done
[ "$CRATE" = --unrecorded ] && CRATE=swiftsync-verify && BINNAME=swiftsync-verify
case "$ARCH" in
    x86_64)  TRIPLE=x86_64-unknown-linux-gnu ;;
    aarch64) TRIPLE=aarch64-unknown-linux-gnu ;;
    *) echo "usage: $0 {x86_64|aarch64} <out file> [<crate dir> <bin>] [--unrecorded]" >&2; exit 2 ;;
esac
[ -n "$OUT" ] || { echo "usage: $0 {x86_64|aarch64} <out file> [<crate dir> <bin>] [--unrecorded]" >&2; exit 2; }
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CRATE="${CRATE%/}"
# the asset verifiers-release.sh builds for this triple, crate and binary
ASSET=$(HAZYNC_VERIFIERS_IN_CONTAINER='' "$REPO/reproduce/verifiers-release.sh" --list | while read -r a c b; do
    t=x86_64-unknown-linux-gnu; [[ "$a" == *aarch64* ]] && t=aarch64-unknown-linux-gnu
    if [ "$t" = "$TRIPLE" ] && [ "$c" = "$CRATE" ] && [ "$b" = "$BINNAME" ]; then echo "$a"; fi; done)
[ -n "$ASSET" ] || { echo "$0: no release asset is $CRATE's $BINNAME for $ARCH (reproduce/verifiers-release.sh --list)" >&2; exit 2; }
D=$(mktemp -d); trap 'rm -rf "$D"' EXIT
HAZYNC_VERIFIERS_ASSETS="$ASSET" "$REPO/reproduce/verifiers-release.sh" --out "$D/out" >&2
if [ "$UNRECORDED" = 0 ]; then
    "$REPO/scripts/check-verifiers-expected.sh" "$D/out/$ASSET" >&2 \
        || { echo "$0: $ASSET is not the recorded build -- not staged (--unrecorded stages a development build)" >&2; exit 1; }
fi
install -m 0755 "$D/out/$ASSET" "$OUT.tmp.$$" && mv -f "$OUT.tmp.$$" "$OUT"
echo "staged $OUT ($ASSET, $(sha256sum "$OUT" | cut -c1-16)...)"
