#!/usr/bin/env bash
# Build the libzync verifier CLI (swiftsync-verify) for a release, on the hosts' glibc floor.
#
#   scripts/build-linux-verifier.sh x86_64  <out file>    # hazync-verify-x86_64-linux-gnu (scripts/release.sh)
#   scripts/build-linux-verifier.sh aarch64 <out file>    # hazync-verify-aarch64 (release-sign.yml), cross-compiled
#   scripts/build-linux-verifier.sh x86_64 <out file> zapps/headers/cli zapp-headers   # a zAPP CLI (package-release.sh)
#
# The optional crate directory and binary build another verifier-side CLI the same way (the engine release ships every
# zAPP CLI, engine/RELEASE_TOOLING.md): its own Cargo.lock, --locked, its own target directory, the same image,
# toolchain and glibc floor. Default: swiftsync-verify, bin swiftsync-verify.
#
# WHY. Every verifier from v0.23.0 to v0.27.0 was built by the build machine's OWN toolchain (the release box's
# cargo, Ubuntu 24.04; an ubuntu-latest runner for aarch64) and so needs GLIBC_2.39, while the hosts are built in
# ubuntu:22.04 and need 2.34. On Ubuntu 22.04 the v0.26.1 and v0.27.0 verifier does not start at all. Here the
# build runs in the SAME pinned ubuntu:22.04 image as prover/build-release.sh, with the toolchain the wasm build
# pins (1.99.0), and the result is refused unless scripts/check-glibc-floor.sh passes it. Its apt packages come from
# reproduce/hzengine.Dockerfile's dated snapshot and rustup from its pinned rustup-init (review round 5).
#
# Needs docker only (no Rust on the machine). The toolchain and the crate cache live in docker volumes
# (hazync-verifier-rustup, hazync-verifier-cargo), so a re-run downloads nothing. Env: IMAGE, HAZYNC_VERIFIER_TOOLCHAIN.
set -euo pipefail
ARCH="${1:-}"; OUT="${2:-}"; CRATE="${3:-swiftsync-verify}"; BINNAME="${4:-swiftsync-verify}"
case "$ARCH" in
    x86_64)  TRIPLE=x86_64-unknown-linux-gnu;  CROSS="" ;;
    aarch64) TRIPLE=aarch64-unknown-linux-gnu; CROSS="gcc-aarch64-linux-gnu libc6-dev-arm64-cross" ;;
    *) echo "usage: $0 {x86_64|aarch64} <out file>" >&2; exit 2 ;;
esac
[ -n "$OUT" ] || { echo "usage: $0 {x86_64|aarch64} <out file> [<crate dir> <bin>]" >&2; exit 2; }
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CRATE="${CRATE%/}"
[ -f "$REPO/$CRATE/Cargo.toml" ] && [ -f "$REPO/$CRATE/Cargo.lock" ] \
    || { echo "$0: $CRATE has no Cargo.toml and Cargo.lock (a release build is --locked)" >&2; exit 2; }
[[ "$BINNAME" =~ ^[A-Za-z0-9_-]+$ ]] || { echo "$0: bad binary name '$BINNAME'" >&2; exit 2; }
# The same image, by digest, as prover/build-release.sh: one glibc floor for every Linux asset.
IMAGE="${IMAGE:-ubuntu:22.04@sha256:0e0a0fc6d18feda9db1590da249ac93e8d5abfea8f4c3c0c849ce512b5ef8982}"
TOOLCHAIN="${HAZYNC_VERIFIER_TOOLCHAIN:-1.99.0}"
command -v docker >/dev/null || { echo "$0: docker is required" >&2; exit 1; }
# The C toolchain and rustup pinned as the release hzengine's image pins them (review round 5), read from
# reproduce/hzengine.Dockerfile so there is one copy: apt from its dated snapshot (gcc, libc6-dev and the aarch64
# cross gcc compile the cc-crate C code, libsecp among it, so the live archive's gcc-of-the-day moved the bytes), and
# rustup-init by version and SHA-256 (was `curl https://sh.rustup.rs | sh`, unpinned, in a job holding a token).
DF="$REPO/reproduce/hzengine.Dockerfile"
pin() { sed -n "s/^ARG $1=\(.*\)$/\1/p" "$DF"; }
APT_SNAPSHOT=$(pin APT_SNAPSHOT); RUSTUP_VERSION=$(pin RUSTUP_VERSION); RUSTUP_SHA256=$(pin RUSTUP_SHA256)
[[ "$APT_SNAPSHOT" =~ ^[0-9]{8}T[0-9]{6}Z$ && "$RUSTUP_VERSION" =~ ^[0-9.]+$ && "$RUSTUP_SHA256" =~ ^[0-9a-f]{64}$ ]] \
    || { echo "$0: could not read the apt snapshot / rustup pins from $DF" >&2; exit 1; }
# Its own target directory: a target built on the host (another glibc) must never be linked in here.
TGT="$CRATE/target/glibc234"
docker run --rm -v "$REPO:/src" -w /src \
    -v hazync-verifier-rustup:/root/.rustup -v hazync-verifier-cargo:/root/.cargo-cache \
    -e "TOOLCHAIN=$TOOLCHAIN" -e "TRIPLE=$TRIPLE" -e "CROSS=$CROSS" -e "TGT=$TGT" -e "HOST_UID=$(id -u)" -e "HOST_GID=$(id -g)" \
    -e "CRATE=$CRATE" -e "BINNAME=$BINNAME" \
    -e "APT_SNAPSHOT=$APT_SNAPSHOT" -e "RUSTUP_VERSION=$RUSTUP_VERSION" -e "RUSTUP_SHA256=$RUSTUP_SHA256" \
    -e DEBIAN_FRONTEND=noninteractive "$IMAGE" bash -euc '
    printf "Acquire::Retries \"5\";\n" > /etc/apt/apt.conf.d/80-retries
    # ca-certificates from the image'"'"'s own archive, only to reach the snapshot over https (as hzengine.Dockerfile)
    apt-get update -qq >/dev/null
    apt-get install -y -qq --no-install-recommends ca-certificates >/dev/null
    for s in jammy jammy-updates jammy-security; do echo "deb https://snapshot.ubuntu.com/ubuntu/$APT_SNAPSHOT/ $s main universe"; done > /etc/apt/sources.list
    rm -f /etc/apt/sources.list.d/*
    apt-get update -qq >/dev/null
    apt-get install -y -qq --no-install-recommends curl gcc libc6-dev $CROSS >/dev/null
    echo "apt snapshot $APT_SNAPSHOT: $(dpkg-query -W -f "\${Package} \${Version}, " gcc-11 libc6-dev $CROSS 2>/dev/null)"
    export CARGO_HOME=/root/.cargo-cache PATH=/root/.cargo-cache/bin:$PATH
    # rustup: the pinned rustup-init, which installs ITSELF as bin/rustup; one in the cache volume is used only when it
    # is those bytes (an older volume holds the unpinned script'"'"'s), else installed again
    if [ "$(sha256sum /root/.cargo-cache/bin/rustup 2>/dev/null | cut -c1-64)" != "$RUSTUP_SHA256" ]; then
        curl --retry 5 --retry-all-errors -sSfo /tmp/rustup-init "https://static.rust-lang.org/rustup/archive/$RUSTUP_VERSION/x86_64-unknown-linux-gnu/rustup-init"
        echo "$RUSTUP_SHA256  /tmp/rustup-init" | sha256sum -c - >/dev/null
        chmod +x /tmp/rustup-init
        /tmp/rustup-init -y -q --profile minimal --default-toolchain none --no-modify-path
        rm /tmp/rustup-init
    fi
    echo "rustup $(rustup --version 2>/dev/null | head -1)"
    rustup toolchain install "$TOOLCHAIN" --profile minimal
    rustup target add --toolchain "$TOOLCHAIN" "$TRIPLE"
    export CARGO_TARGET_AARCH64_UNKNOWN_LINUX_GNU_LINKER=aarch64-linux-gnu-gcc
    cargo "+$TOOLCHAIN" build --release --locked --manifest-path "$CRATE/Cargo.toml" \
        --bin "$BINNAME" --target "$TRIPLE" --target-dir "$TGT"
    chown -R "$HOST_UID:$HOST_GID" "$TGT"
'
BIN="$REPO/$TGT/$TRIPLE/release/$BINNAME"
"$REPO/scripts/check-glibc-floor.sh" "$BIN" || { echo "$0: the verifier needs a newer glibc than the hosts -- not staged" >&2; exit 1; }
install -m 0755 "$BIN" "$OUT.tmp.$$" && mv -f "$OUT.tmp.$$" "$OUT"
echo "staged $OUT ($ARCH, $(sha256sum "$OUT" | cut -c1-16)…)"
