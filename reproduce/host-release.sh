#!/bin/bash
# host-release.sh [--out DIR] [--rev REV]: the RELEASE product host of a COMMIT, built in reproduce/host.Dockerfile
# (30.11.2026; the pattern of reproduce/verifiers-release.sh):
#   DIR/hazync-host-x86_64-linux-gnu   prover/host, the engine's driver (prep, engine-export, the board's commands)
#   DIR/SHA256SUMS, DIR/HOST_BUILD     its hash; what built it (commit, image, rustc, apt packages, the lock, the smoke)
# (default DIR reproduce/out-host). The result must be reproduce/host.expected's: scripts/release.sh and
# scripts/release_records.py refuse anything else, release-sign.yml checks the signed asset against it, and CI's
# host-reproducible job rebuilds it from scratch and compares. prover/build-release.sh cpu is this script plus staging.
#
# What fixes the bytes:
#   - the commit's tracked files (`git archive`: uncommitted edits never reach the binary) at /root/host-kit,
#     CARGO_HOME /root/.cargo, the target at /root/host-target: every path the binary records (panic locations, the
#     line tables of the release profile's debug = 1, CARGO_MANIFEST_DIR) is the same on every machine;
#   - the image (reproduce/host.Dockerfile): ubuntu:22.04 by digest, apt from a dated snapshot, Rust 1.99.1's component
#     archives by SHA-256. Nothing from the environment changes it: there is no IMAGE or toolchain knob (the old
#     build-release.sh's IMAGE and HAZYNC_REUSE_TARGET are gone), and every HAZYNC_* variable is cleared in the
#     container before the build, which sets only HAZYNC_LIBZYNC=1 (the mainnet libzync profile);
#   - prover/Cargo.lock (--locked; the build refuses a run that changed it), in a container with an EMPTY cargo home and
#     target: no volume, no cache, nothing kept from an earlier build.
# The smoke test (windows-prove.yml's on Linux, as build-release.sh ran it) runs on the built binary in a SECOND
# container with no network: the genesis tip, method-id's refusal with no engine set up and the board key's image with
# one, prep 1..200 from genesis, verify-any --check-end of the engine chain's proof of 1..200
# (swiftsync-verify/tests/data/engine200: RANGE-OK ... end=board) and two forgeries of it refused. Then the glibc floor.
# CARGO_BUILD_JOBS (passed through) and DOCKER_CPUS (docker run --cpus) only spread the work. Needs docker and the
# network (crates, OpenVM's git sources).
set -euo pipefail
SELF=$(realpath "${BASH_SOURCE[0]}")
REPO=$(cd "$(dirname "$SELF")/.." && pwd)
ASSET=hazync-host-x86_64-linux-gnu
K=/root/host-kit; T=/root/host-target
if [ -n "${HAZYNC_HOST_IN_CONTAINER:-}" ]; then
    [ -f /etc/hazync-host-build-container ] || { echo "$0: not the build container" >&2; exit 1; }
    t0=$(date +%s); say(){ echo "[$(( $(date +%s)-t0 )) s] $*"; }
    rm -rf "$K" "$T" /out/*; mkdir -p "$K" "$T" /out
    tar -x -f /in/src.tar -C "$K"
    say "commit $COMMIT (git archive); $(rustc --version)"
    # Only the release profile shapes the host (prover/methods/build.rs: the guest profile constants): HAZYNC_LIBZYNC=1,
    # the mainnet libzync profile, as windows-prove.yml builds it. No inherited HAZYNC_* lever reaches the build.
    for v in $(compgen -e | grep '^HAZYNC_'); do unset "$v"; done
    lock=$(sha256sum "$K/prover/Cargo.lock" | cut -c1-64)
    (cd "$K/prover" && HAZYNC_LIBZYNC=1 cargo build --release --locked -p host --target-dir "$T" > /root/build.log 2>&1) || {
        sed 's/\x1b\[[0-9;]*m//g' /root/build.log | grep -n -E '^error|error:|fatal|Killed' | head -40 >&2
        echo "the host build failed (log /root/build.log in the container)" >&2; exit 1; }
    [ "$(sha256sum "$K/prover/Cargo.lock" | cut -c1-64)" = "$lock" ] || { echo "the build changed prover/Cargo.lock" >&2; exit 1; }
    install -m 0755 "$T/release/host" "/out/$ASSET"
    say "$ASSET built: $(sha256sum "/out/$ASSET" | cut -c1-16) ($(stat -c%s "/out/$ASSET") B)"
    { echo "commit $COMMIT"
      echo "image reproduce/host.Dockerfile $DOCKERFILE_SHA256"
      echo "rustc $(rustc --version)"
      echo "apt $(dpkg-query -W -f '${Package} ${Version}, ' gcc-11 libc6-dev binutils)"
      echo "profile HAZYNC_LIBZYNC=1 cargo build --release --locked -p host"
      echo "lock prover/Cargo.lock $lock"; } > /out/HOST_BUILD
    (cd /out && sha256sum "$ASSET" > SHA256SUMS)
    chown -R "${OUT_UID:-0}:${OUT_GID:-0}" /out
    exit 0
fi
if [ -n "${HAZYNC_HOST_SMOKE:-}" ]; then
    # the smoke test, in its own container with no network; the tree's test data from the same `git archive`
    [ -f /etc/hazync-host-build-container ] || { echo "$0: not the build container" >&2; exit 1; }
    mkdir -p "$K" && tar -x -f /in/src.tar -C "$K" swiftsync-verify/tests/data/engine200 prover/testdata/libzync/mainnet
    H=/out/$ASSET
    echo "=== GLIBC $(objdump -T "$H" | grep -oE "GLIBC_[0-9]+[.][0-9]+" | sort -V | tail -1) ==="
    D=$K/swiftsync-verify/tests/data/engine200; PIN=$(cut -c1-64 "$D/vk.sha256"); S=$(mktemp -d)
    fail() { echo "=== FAIL: $* ===" >&2; exit 1; }
    G=$("$H" libzync-genesis-tip)
    [ "$G" = 852c5c7e009317c2dd232dcf9b1a9e2babd58df324add461a6ff61824f390167 ] || fail "genesis tip $G"
    rc=0; "$H" method-id > "$S/mid0.log" 2>&1 || rc=$?
    [ "$rc" = 1 ] && grep -aq "runs the guest on the OpenVM engine" "$S/mid0.log" || fail "method-id with no engine: exit $rc"
    M=$(HAZYNC_ENGINE_VK="$D/vk.bin" HAZYNC_ENGINE_VK_PIN=$PIN "$H" method-id | grep -oE "[0-9a-f]{64}" | head -1)
    [ -n "$M" ] || fail "method-id with the board key printed no id"
    echo "=== method-id (board key) $M ==="
    ( cd "$S" && HAZYNC_ENGINE_VK="$D/vk.bin" HAZYNC_ENGINE_VK_PIN=$PIN "$H" libzync-prep 1 200 \
        "$K/prover/testdata/libzync/mainnet" genesis prep200 > prep.log 2>&1 ) || { tail -20 "$S/prep.log"; fail "libzync-prep 1..200"; }
    V() { ( cd "$S" && HAZYNC_ENGINE_VK="$D/vk.bin" HAZYNC_ENGINE_VK_PIN=$PIN HAZYNC_LZ_STATE_DIR=prep200 HAZYNC_BRIDGE_OUT=no-bundles "$H" verify-any "$@" ); }
    L=$(V "$D/proof.hze" 1 --check-end) || fail "verify-any refused the engine proof of 1..200"
    echo "$L" | grep -q "^RANGE-OK lo=1 hi=200 in_tip=$G .* image=$M .* anchored=1 end=board$" || fail "not RANGE-OK ... end=board: $L"
    python3 -c "import sys; b=bytearray(open(sys.argv[1],'rb').read()); b[-5]^=1; open(sys.argv[2],'wb').write(b)" "$D/proof.hze" "$S/bad_journal.hze"
    python3 -c "import sys; b=bytearray(open(sys.argv[1],'rb').read()); b[4000]^=1; open(sys.argv[2],'wb').write(b)" "$D/proof.hze" "$S/bad_proof.hze"
    for f in bad_journal.hze bad_proof.hze; do
        rc=0; V "$S/$f" 1 > "$S/$f.log" 2>&1 || rc=$?
        [ "$rc" = 1 ] && grep -aq "forged, tampered or corrupt" "$S/$f.log" || fail "$f was not refused as a forgery (exit $rc)"
    done
    echo "=== SMOKE OK: genesis tip, method-id, prep 1..200 == the engine-proved state at 200 (end=board), forgeries refused ==="
    exit 0
fi
OUT=$REPO/reproduce/out-host; REV=HEAD
while [ $# -gt 0 ]; do case $1 in
    --out) OUT=$(realpath -m "$2"); shift 2;; --rev) REV=$2; shift 2;;
    *) echo "usage: $0 [--out DIR] [--rev REV]" >&2; exit 1;; esac; done
command -v docker >/dev/null || { echo "$0: docker is required" >&2; exit 1; }
[ -z "$(git -C "$REPO" status --porcelain --untracked-files=no)" ] || echo "note: the checkout has uncommitted changes; the build uses the commit ($REV, git archive)" >&2
COMMIT=$(git -C "$REPO" rev-parse --verify "$REV^{commit}")
IN=$(mktemp -d); trap 'rm -rf "$IN"' EXIT
git -C "$REPO" archive --format=tar "$COMMIT" > "$IN/src.tar"
# the image of the COMMIT's Dockerfile (the one HOST_BUILD names), not the working tree's
git -C "$REPO" show "$COMMIT:reproduce/host.Dockerfile" > "$IN/host.Dockerfile"
DSHA=$(sha256sum "$IN/host.Dockerfile" | cut -c1-64)
TAG=hazync-host-build:${DSHA:0:16}
docker image inspect "$TAG" > /dev/null 2>&1 || docker build -t "$TAG" -f "$IN/host.Dockerfile" "$IN" >&2
mkdir -p "$OUT" && rm -rf "${OUT:?}"/*
# the container's script is the COMMIT's too: no volumes, an empty cargo home and target
docker run --rm -e HAZYNC_HOST_IN_CONTAINER=1 -e COMMIT="$COMMIT" -e DOCKERFILE_SHA256="$DSHA" \
    -e OUT_UID="$(id -u)" -e OUT_GID="$(id -g)" \
    ${CARGO_BUILD_JOBS:+-e "CARGO_BUILD_JOBS=$CARGO_BUILD_JOBS"} ${DOCKER_CPUS:+--cpus "$DOCKER_CPUS"} \
    -v "$IN":/in:ro -v "$OUT":/out \
    "$TAG" bash -c 'tar -x -O -f /in/src.tar reproduce/host-release.sh > /root/host-release.sh && bash /root/host-release.sh'
docker run --rm --network none -e HAZYNC_HOST_SMOKE=1 ${DOCKER_CPUS:+--cpus "$DOCKER_CPUS"} \
    -v "$IN":/in:ro -v "$OUT":/out:ro \
    "$TAG" bash -c 'tar -x -O -f /in/src.tar reproduce/host-release.sh > /root/host-release.sh && bash /root/host-release.sh' \
    | tee "$IN/smoke.log"
grep -q '^=== SMOKE OK' "$IN/smoke.log" || { echo "$0: the smoke test did not pass" >&2; exit 1; }
# the hosts' glibc floor, checked here (the checker is the checkout's)
"$REPO/scripts/check-glibc-floor.sh" "$OUT/$ASSET"
echo "smoke $(grep -oE 'method-id \(board key\) [0-9a-f]{64}' "$IN/smoke.log") ok" >> "$OUT/HOST_BUILD"
cat "$OUT/HOST_BUILD" "$OUT/SHA256SUMS"
