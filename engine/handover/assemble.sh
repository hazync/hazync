#!/bin/bash
# assemble.sh <out dir>: the handover verifier guest (HANDOVER.md step 1) with a patched OpenVM v2.1.0 beside it
# (<out>/guest/openvm: engine/wasm-verify/openvm-abi-stable.patch + openvm-verify-nozstd.patch; inside the guest, as
# stark-backend and the engine crate, so every path dependency is relative: engine.rs remap_flags). Build it with
# `hzengine build --dir <keys> --guest <out>/guest`.
set -euo pipefail
OUT=$(readlink -m "$1"); HERE=$(cd "$(dirname "$0")" && pwd); ENGINE=$(cd "$HERE/.." && pwd)
SRC=${OVM_SRC:-$HOME/.cargo/git/checkouts/openvm-e4fe658744a82733/05f3b73}
rm -rf "$OUT"; mkdir -p "$OUT/guest/src"
cp -r "$SRC" "$OUT/guest/openvm"
(cd "$OUT/guest/openvm" && patch -p1 -s < "$ENGINE/wasm-verify/openvm-abi-stable.patch" && patch -p1 -s < "$HERE/openvm-verify-nozstd.patch")
SBK=${SBK_SRC:-$HOME/.cargo/git/checkouts/stark-backend-708f1155344bec0c/a6b4761}
cp -r "$SBK" "$OUT/guest/stark-backend"
(cd "$OUT/guest/stark-backend" && patch -p1 -s < "$HERE/stark-sdk-nologging.patch")
cp "$HERE/verifier-guest/src/main.rs" "$OUT/guest/src/"
cp "$HERE/verifier-guest/Cargo.toml.in" "$OUT/guest/Cargo.toml"
"$ENGINE/platform/copy_into.sh" "$OUT/guest" platform/risc0-zkvm
# every openvm-org/openvm crate from the ONE patched copy (the runtime and the verifier must not be two copies), except
# the crates the graph never uses: cargo writes an unused patch to the lock as [[patch.unused]], in an order that changes
# from run to run, so a --locked build refused the pinned lock now and then ("cannot update the lock file", 28.11 and
# 29.11.2026; the same order effect reproduce/hzengine-release.sh avoids). UNUSED: the crates the pinned lock's graph
# does not take (engine/handover/unused-patches.txt; the image is unchanged, engine/results/c85_heavy).
UNUSED=$(cat "$HERE/unused-patches.txt")
skip() { [ "${HZ_UNPINNED_LOCK:-0}" != 1 ] && /usr/bin/grep -qxF -- "$1" <<< "$UNUSED"; }
# the list must stay the complement of the pinned lock's graph: a listed crate that the graph now takes would be built
# UNPATCHED from git (review round 5): refuse, naming it
if [ "${HZ_UNPINNED_LOCK:-0}" != 1 ]; then
  PINLOCK=$ENGINE/../reproduce/engine-locks/handover-verifier.Cargo.lock
  used=$(sed -n 's/^name = "\(.*\)"$/\1/p' "$PINLOCK" | sort -u | /usr/bin/grep -xF -f <(printf '%s\n' "$UNUSED") || true)
  [ -z "$used" ] || { echo "assemble.sh: unused-patches.txt lists crates the pinned lock uses: $(echo $used)" >&2; exit 1; }
fi
{ echo; echo '[patch."https://github.com/openvm-org/openvm.git"]'
  find "$OUT/guest/openvm/crates" "$OUT/guest/openvm/extensions" "$OUT/guest/openvm/guest-libs" -name Cargo.toml -not -path "*/target/*" \
       -not -path "*/tests/*" -not -path "*/programs/*" -not -path "*/examples/*" -not -path "*/benches/*" -not -path "*/benchmarks/*" | sort |
  while read -r f; do n=$(sed -n '/^\[package\]/,/^\[/{s/^name = "\(.*\)"/\1/p}' "$f" | head -1); if [ -n "$n" ] && ! skip "$n"; then echo "$n = { path = \"$(dirname "$f")\" }"; fi; done
  # and every stark-backend crate from its one patched copy (stark-sdk's logging stack optional: no clock in a guest)
  echo; echo '[patch."https://github.com/openvm-org/stark-backend.git"]'
  find "$OUT/guest/stark-backend/crates" -name Cargo.toml -not -path "*/target/*" -not -path "*/tests/*" -not -path "*/benches/*" | sort |
  while read -r f; do n=$(sed -n '/^\[package\]/,/^\[/{s/^name = "\(.*\)"/\1/p}' "$f" | head -1); if [ -n "$n" ] && ! skip "$n"; then echo "$n = { path = \"$(dirname "$f")\" }"; fi; done
} >> "$OUT/guest/Cargo.toml"
# The pinned lock (reproduce/engine-locks, engine/ROADMAP.md 4.1): without it every build re-resolves crates.io and an
# id can move with a crate release. HZ_UNPINNED_LOCK=1 leaves it out (a manifest change that needs a new lock: make it,
# check the id, and pin it there).
[ "${HZ_UNPINNED_LOCK:-0}" = 1 ] || { cp "$ENGINE/../reproduce/engine-locks/handover-verifier.Cargo.lock" "$OUT/guest/Cargo.lock"; echo "  lock: reproduce/engine-locks/handover-verifier.Cargo.lock (pinned)"; }
echo "assembled $OUT/guest (OpenVM from $SRC, patched; $(grep -c 'path = ' "$OUT/guest/Cargo.toml") path entries)"
