#!/bin/bash
# copy_into.sh <guest dir> <crate>...: copy engine crates (Cargo.toml and src/ only) into <guest dir>/hz-platform/, for a
# guest manifest that names them by RELATIVE paths (hz-platform/<crate>). Each <crate> is a directory under engine/:
# platform/risc0-zkvm, platform/risc0-crypto, platform/sha2, verify-core. Cargo hashes a path dependency's location into
# its -C metadata (symbol names), relative to the workspace root only when the dependency is inside it; one outside put
# the engine kit's absolute path in the image id (engine/results/reproduce_engine, 27.11.2026). Inside the guest, the id
# does not depend on where the guest is assembled (engine.rs remap_flags; ROADMAP 4.1, 30.11.2026).
set -euo pipefail
G=${1:?usage: copy_into.sh <guest dir> <crate>...}; shift
E=$(cd "$(dirname "$0")/.." && pwd)
for c in "$@"; do
    [ -f "$E/$c/Cargo.toml" ] || { echo "copy_into.sh: no crate engine/$c" >&2; exit 1; }
    d=$G/hz-platform/$(basename "$c"); rm -rf "$d"; mkdir -p "$d"
    cp "$E/$c/Cargo.toml" "$d/"; cp -r "$E/$c/src" "$d/src"
done
