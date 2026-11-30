#!/usr/bin/env bash
# Build the release product host (Linux, CPU): the engine's driver. Since CUTOVER C8 (engine/C8_PLAN.md) it carries no
# guest and no zkVM: prep, the board's commands (prove-range-bridge, fold-range, verify-any, method-id), engine-export,
# reorg / rewind / reforest. Proving is hzengine's (engine/host), which the host drives through HAZYNC_ENGINE.
#
#   ./prover/build-release.sh cpu          # -> hazync-host-x86_64-linux-gnu
#
# `cuda` is refused: the RISC Zero CUDA backend went with C8, so a CUDA product host would be the CPU one under another
# name (the GPU binary is hzengine's CUDA build, engine/RELEASE_TOOLING.md).
#
# Env: REPO (default: this checkout) · OUT (default: ./dist) · IMAGE (default: ubuntu:22.04 by digest)
#      HOST_NETWORK (default mainnet): signet or regtest builds that network's host (HAZYNC_NETWORK), named
#      hazync-host-x86_64-linux-gnu-<network>, for a test run on that network (the signet tip run, coordinator/
#      tip_engine.py --network signet). NOT a release asset: its smoke is the genesis tip (not mainnet's) and method-id
#      (prep 1..200 and the engine200 proof are mainnet's), and no .clean-build stamp is written for it.
#
#   ubuntu:22.04     glibc 2.34, so the binary runs on 22.04+/Debian 12+ (scripts/check-glibc-floor.sh). A 24.04 build
#                    needs glibc 2.39.
#   Rust             prover/rust-toolchain.toml's channel, installed by a rustup-init pinned by version and sha256
#                    (the same pin as provision-vps.sh).
#
# ⛔ A RELEASE BUILD STARTS FROM AN EMPTY TARGET (20.11.2026). v0.26.1 and v0.27.0 shipped a Linux CUDA host built
# against a reused prover/target that linked two layouts of one vendored struct. A release build therefore runs in its
# own target directory, prover/target/clean-<mode>, deleted BEFORE the build and AFTER it.
# HAZYNC_REUSE_TARGET=1 keeps and reuses it for iterating on a build; such a binary is NOT a release artifact: no
# .clean-build-<asset> stamp is written, and scripts/release.sh rebuilds any host without one.
#
# The smoke test (inside the container, no network, no GPU) is windows-prove.yml's on Linux: the genesis tip, method-id's
# refusal with no engine set up and the board key's image with one, prep 1..200 from genesis, verify-any --check-end of
# the engine chain's proof of 1..200 (swiftsync-verify/tests/data/engine200: RANGE-OK ... end=board) and two
# forgeries of it refused.
set -euo pipefail

MODE="${1:-}"
case "$MODE" in
    cpu) ;;
    cuda) echo "$0 cuda: the product host has no CUDA backend since CUTOVER C8 (RISC Zero removed); proving on a GPU" >&2
          echo "is hzengine's CUDA build (engine/RELEASE_TOOLING.md). Build the product host with: $0 cpu" >&2
          exit 2 ;;
    *) echo "usage: $0 cpu" >&2; exit 2 ;;
esac

REPO="${REPO:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
OUT="${OUT:-$REPO/dist}"
# By digest: a tag moves (review 11-12, release #2).
IMAGE="${IMAGE:-ubuntu:22.04@sha256:0e0a0fc6d18feda9db1590da249ac93e8d5abfea8f4c3c0c849ce512b5ef8982}"
# The rustup-init provision-vps.sh pins (bump both together from
# https://static.rust-lang.org/rustup/archive/<version>/x86_64-unknown-linux-gnu/rustup-init.sha256).
RUSTUP_INIT_VERSION=1.28.2
RUSTUP_INIT_SHA256=20a06e644b0d9bd2fbdbfd52d42540bdde820ea7df86e92e533c073da0cdd43c
TOOLCHAIN=$(sed -n 's/^channel = "\(.*\)"/\1/p' "$REPO/prover/rust-toolchain.toml")
[ -n "$TOOLCHAIN" ] || { echo "no channel in $REPO/prover/rust-toolchain.toml" >&2; exit 1; }
[ -d "$REPO/swiftsync-verify/tests/data/engine200" ] || { echo "no swiftsync-verify/tests/data/engine200 under REPO=$REPO (the smoke test's proof)" >&2; exit 1; }

mkdir -p "$OUT"
# One build per mode per checkout at a time: two would share prover/target/clean-<mode> and dist/.host-<mode>.out.
mkdir -p "$REPO/dist"
exec 9>"$REPO/dist/.build-release-$MODE.lock"
flock -n 9 || { echo "another $MODE release build is running in $REPO (dist/.build-release-$MODE.lock)" >&2; exit 1; }
REUSE_TARGET="${HAZYNC_REUSE_TARGET:-0}"
case "$REUSE_TARGET" in 0|1) ;; *) echo "HAZYNC_REUSE_TARGET must be 0 or 1, got '$REUSE_TARGET'" >&2; exit 2 ;; esac
# In-container path of this mode's own target directory (see "A RELEASE BUILD STARTS FROM AN EMPTY TARGET" above).
CLEAN_TARGET="/hazync-zkvm/prover/target/clean-$MODE"
asset=hazync-host-x86_64-linux-gnu
NET="${HOST_NETWORK:-mainnet}"
case "$NET" in
    mainnet) ;;
    signet|regtest) asset="$asset-$NET" ;;
    *) echo "HOST_NETWORK must be mainnet, signet or regtest, got '$NET'" >&2; exit 2 ;;
esac

# ⚠ DO NOT CHECKOUT ANOTHER BRANCH WHILE THIS RUNS. The repo is bind-MOUNTED, not copied, so the container compiles
# whatever is in the working tree when each crate is built: a branch switch mid-build gives a binary that is a mixture
# of both (observed 2026-08-02). Use a separate worktree to keep working.
echo "== building the $MODE product host from $REPO (rustc $TOOLCHAIN, HOME=/root inside $IMAGE) =="
echo "   NOTE: $REPO is mounted live — do not switch branches in it until this finishes."
echo "   HEAD: $(git -C "$REPO" describe --tags --always 2>/dev/null || echo unknown) ($(git -C "$REPO" rev-parse --abbrev-ref HEAD 2>/dev/null || echo unknown))"
docker run --rm -v "$REPO:/hazync-zkvm" -e HOME=/root -e DEBIAN_FRONTEND=noninteractive \
    -e "RUSTUP_INIT_VERSION=$RUSTUP_INIT_VERSION" -e "RUSTUP_INIT_SHA256=$RUSTUP_INIT_SHA256" -e "TOOLCHAIN=$TOOLCHAIN" \
    -e "CARGO_TARGET_DIR=$CLEAN_TARGET-$NET" -e "HAZYNC_REUSE_TARGET=$REUSE_TARGET" -e "BUILD_MODE=$MODE" -e "NET=$NET" \
    ${CARGO_BUILD_JOBS:+-e "CARGO_BUILD_JOBS=$CARGO_BUILD_JOBS"} \
    "$IMAGE" bash -c '
    set -euo pipefail
    apt-get update -qq && apt-get install -y -qq build-essential pkg-config curl ca-certificates binutils python3 >/dev/null
    ri=$(mktemp -d)/rustup-init      # named rustup-init: rustup picks its mode from argv[0]
    curl --proto "=https" --tlsv1.2 -sSfL -o "$ri" \
        "https://static.rust-lang.org/rustup/archive/$RUSTUP_INIT_VERSION/x86_64-unknown-linux-gnu/rustup-init"
    echo "$RUSTUP_INIT_SHA256  $ri" | sha256sum -c --quiet - || { echo "rustup-init $RUSTUP_INIT_VERSION: sha256 mismatch" >&2; exit 1; }
    chmod +x "$ri" && "$ri" -y -q --profile minimal --default-toolchain "$TOOLCHAIN"
    . /root/.cargo/env
    cd /hazync-zkvm/prover
    [ "$(rustc -V | cut -d" " -f2)" = "$TOOLCHAIN" ] || { echo "rustc $(rustc -V) is not prover/rust-toolchain.toml'"'"'s $TOOLCHAIN" >&2; exit 1; }
    # A release build starts from an EMPTY target directory (deleted in here: it is root-owned).
    if [ "$HAZYNC_REUSE_TARGET" != 1 ]; then
      echo "== CLEAN BUILD: removing $CARGO_TARGET_DIR =="
      rm -rf "$CARGO_TARGET_DIR"
    else
      echo "== HAZYNC_REUSE_TARGET=1: reusing $CARGO_TARGET_DIR -- NOT a release artifact (no .clean-build stamp) =="
      # A reused target must have been built by an image with this glibc, or its proc-macro .so files cannot load here
      # (2026-08-04: a misleading GLIBC error naming a proc-macro). Discard it rather than fail hours later.
      HAVE=$(objdump -T /lib/x86_64-linux-gnu/libc.so.6 2>/dev/null | grep -oE "GLIBC_[0-9]+[.][0-9]+" | sort -V | tail -1)
      NEED=$(find "$CARGO_TARGET_DIR" -name "*.so" -type f 2>/dev/null | xargs -r objdump -T 2>/dev/null | grep -oE "GLIBC_[0-9]+[.][0-9]+" | sort -V | tail -1 || true)
      if [ -n "$HAVE" ] && [ -n "$NEED" ] && [ "$(printf "%s\n%s\n" "$HAVE" "$NEED" | sort -V | tail -1)" != "$HAVE" ]; then
        echo "== DISCARDING $CARGO_TARGET_DIR: its artifacts need $NEED, this image has $HAVE =="; rm -rf "$CARGO_TARGET_DIR"
      fi
    fi
    # Only the release profile may shape the host (prover/methods: the guest profile constants, the same env vars the
    # engine guest is assembled with): HAZYNC_LIBZYNC=1, the mainnet libzync profile, as windows-prove.yml builds it.
    # An inherited HAZYNC_* lever must not reach the build.
    for v in $(compgen -e | grep "^HAZYNC_" | grep -vx HAZYNC_REUSE_TARGET); do unset "$v"; done
    if [ "$NET" = mainnet ]; then HAZYNC_LIBZYNC=1 cargo build --release --locked -p host
    else HAZYNC_LIBZYNC=1 HAZYNC_NETWORK=$NET cargo build --release --locked -p host; fi
    H="$CARGO_TARGET_DIR/release/host"
    echo "=== GLIBC ==="; objdump -T "$H" | grep -oE "GLIBC_[0-9]+[.][0-9]+" | sort -V | tail -1
    if [ "$NET" != mainnet ]; then
      # a test network host: its genesis tip must not be mainnet'"'"'s (that would be a mainnet build); method-id as below
      G=$("$H" libzync-genesis-tip)
      [ ${#G} = 64 ] && [ "$G" != 852c5c7e009317c2dd232dcf9b1a9e2babd58df324add461a6ff61824f390167 ] || { echo "=== FAIL: $NET genesis tip $G ===" >&2; exit 1; }
      rc=0; "$H" method-id > /tmp/mid0.log 2>&1 || rc=$?
      [ "$rc" = 1 ] && grep -aq "runs the guest on the OpenVM engine" /tmp/mid0.log || { echo "=== FAIL: method-id with no engine: exit $rc ===" >&2; exit 1; }
      echo "=== SMOKE OK ($NET): genesis tip $G (not mainnet'"'"'s), method-id refuses with no engine ==="
      install -m 0755 "$H" "/hazync-zkvm/dist/.host-$BUILD_MODE-$NET.out"
      if [ "$HAZYNC_REUSE_TARGET" != 1 ]; then rm -rf "$CARGO_TARGET_DIR"; fi
      exit 0
    fi
    # The smoke test: windows-prove.yml'"'"'s checks of the Windows driver, on Linux.
    D=/hazync-zkvm/swiftsync-verify/tests/data/engine200; PIN=$(cut -c1-64 "$D/vk.sha256"); S=$(mktemp -d)
    fail() { echo "=== FAIL: $* ===" >&2; exit 1; }
    G=$("$H" libzync-genesis-tip)
    [ "$G" = 852c5c7e009317c2dd232dcf9b1a9e2babd58df324add461a6ff61824f390167 ] || fail "genesis tip $G"
    rc=0; "$H" method-id > "$S/mid0.log" 2>&1 || rc=$?
    [ "$rc" = 1 ] && grep -aq "runs the guest on the OpenVM engine" "$S/mid0.log" || fail "method-id with no engine: exit $rc"
    M=$(HAZYNC_ENGINE_VK="$D/vk.bin" HAZYNC_ENGINE_VK_PIN=$PIN "$H" method-id | grep -oE "[0-9a-f]{64}" | head -1)
    [ -n "$M" ] || fail "method-id with the board key printed no id"
    echo "=== method-id (board key) $M ==="
    ( cd "$S" && HAZYNC_ENGINE_VK="$D/vk.bin" HAZYNC_ENGINE_VK_PIN=$PIN "$H" libzync-prep 1 200 \
        /hazync-zkvm/prover/testdata/libzync/mainnet genesis prep200 > prep.log 2>&1 ) || { tail -20 "$S/prep.log"; fail "libzync-prep 1..200"; }
    V() { ( cd "$S" && HAZYNC_ENGINE_VK="$D/vk.bin" HAZYNC_ENGINE_VK_PIN=$PIN HAZYNC_LZ_STATE_DIR=prep200 HAZYNC_BRIDGE_OUT=no-bundles "$H" verify-any "$@" ); }
    L=$(V "$D/proof.hze" 1 --check-end) || fail "verify-any refused the engine proof of 1..200"
    echo "$L" | grep -q "^RANGE-OK lo=1 hi=200 in_tip=$G .* image=$M .* anchored=1 end=board$" || fail "not RANGE-OK ... end=board: $L"
    python3 -c "import sys; b=bytearray(open(sys.argv[1],\"rb\").read()); b[-5]^=1; open(sys.argv[2],\"wb\").write(b)" "$D/proof.hze" "$S/bad_journal.hze"
    python3 -c "import sys; b=bytearray(open(sys.argv[1],\"rb\").read()); b[4000]^=1; open(sys.argv[2],\"wb\").write(b)" "$D/proof.hze" "$S/bad_proof.hze"
    for f in bad_journal.hze bad_proof.hze; do
      rc=0; V "$S/$f" 1 > "$S/$f.log" 2>&1 || rc=$?
      [ "$rc" = 1 ] && grep -aq "forged, tampered or corrupt" "$S/$f.log" || fail "$f was not refused as a forgery (exit $rc)"
    done
    echo "=== SMOKE OK: genesis tip, method-id, prep 1..200 == the engine-proved state at 200 (end=board), forgeries refused ==="
    # Copy the binary out, then drop the target (unless reusing): the next release starts from nothing either way.
    install -m 0755 "$H" "/hazync-zkvm/dist/.host-$BUILD_MODE-$NET.out"
    if [ "$HAZYNC_REUSE_TARGET" != 1 ]; then rm -rf "$CARGO_TARGET_DIR"; fi
'

# Install atomically: `cp` writes THROUGH an existing file, and the destination may be a binary live processes are
# running (2026-07-31). rename(2) swaps the directory entry and leaves the old inode alone until its last user exits.
# The stamp scripts/release.sh requires of a release host, "<commit> <sha256>": built from THIS commit in an EMPTY
# target. Removed BEFORE the binary moves (a crash between the two leaves no stamp, never a stale one vouching for a
# new file) and written after, for a clean build only.
rm -f "$OUT/.clean-build-$asset"
install -m 0755 "$REPO/dist/.host-$MODE-$NET.out" "$OUT/.$asset.tmp.$$"
mv -f "$OUT/.$asset.tmp.$$" "$OUT/$asset"
rm -f "$REPO/dist/.host-$MODE-$NET.out"
if [ "$REUSE_TARGET" != 1 ] && [ "$NET" = mainnet ]; then
    echo "$(git -C "$REPO" rev-parse HEAD) $(sha256sum "$OUT/$asset" | cut -c1-64)" > "$OUT/.clean-build-$asset"
fi
echo
echo "wrote $OUT/$asset ($(sha256sum "$OUT/$asset" | cut -c1-64))"
