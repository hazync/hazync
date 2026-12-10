#!/bin/bash
# The hints zAPP's tests, run from this directory (CI: the zapps job runs every zapps/*/test.sh): the library's unit
# tests, the CLI (cli/), the C ABI alone and beside the core verifier's in one program, and the WASM module (its
# glue, its raw frame, its sha against the README) on the engine's real hints proof in tests/data/engine (H = 200
# over the engine chain's core proof of mainnet 1..200: DEMO, below minimum work, whatever the tip source says; FAIL for a
# block H or core tip not in the source's chain. The CURRENT / BEHIND / TIP UNCHECKED / NOT ON YOUR CHAIN verdicts of a
# chain past the minimum work are tests/engine.rs every_verdict). Engine proofs only since the cutover
# (27.11.2026). The fixture's images are the PUBLISHED ones (01.12.2026): named here (K) as a reader names them, and
# left out (the built-in records) in the cases that say so.
# the key pin a reader gives with every key (review R1-6 #1: a key is never pinned to itself); here the fixture key's own
# SHA-256 stands for "your own build's vk.sha256"
pin() { sha256sum "$1" | cut -c1-64; }
set -euo pipefail
cd "$(dirname "$0")"
. ../../scripts/zapp-checks.sh
CT=${CARGO_TARGET_DIR:-$PWD/cli/target}
FT=${CARGO_TARGET_DIR:-$PWD/ffi/target}
H200=000000008f1a7008320c16b8402b7f11e82951f44ca2663caf6860ab2eeef320
CORE=f59101e1cd98679ece7a9a46b04de150fb7d5e891855b6fa9986869fb8b66ecb
V=$PWD/tests/data/engine
K=(--image "$(cat "$V/image_id")" --vk "$V/vk.bin" --vk-sha256 "$(pin "$V/vk.bin")" --core-image "$CORE")
W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
cargo test --release --manifest-path ./Cargo.toml
wasm_crate_test ./wasm
cargo build --release --manifest-path ./cli/Cargo.toml --bin zapp-hints
Z=$CT/release/zapp-hints
want() { # want <exit> <what> <command...>: the command's exit code is <exit>
    local w=$1 what=$2 e; shift 2
    set +e; "$@" > "$W/out" 2>&1; e=$?; set -e
    if [ "$e" = "$w" ]; then echo "ok   $what (exit $e)"; else cat "$W/out"; echo "::error::$what: exit $e, want $w"; exit 1; fi
}
want 2 "the proven hints file (DEMO)" "$Z" "${K[@]}" --expect 200:$H200 --undo $V/mainnet-200.undo $V/proof.hze $V/mainnet-200.hints
printf 'UTXO\0\377\377\377\377' > "$W/tiny"
want 1 "a 9-byte file claiming H = 2^32 - 1" "$Z" "${K[@]}" --expect 200:$H200 $V/proof.hze "$W/tiny"
want 1 "H = T = 200, a wrong --expect-tip (compared also when T = H)" "$Z" "${K[@]}" --expect 200:$H200 --expect-tip "200:$(printf '%064d' 1)" $V/proof.hze $V/mainnet-200.hints
want 2 "no --core-image: the network's published core image (DEMO)" "$Z" --image "$(cat $V/image_id)" --vk $V/vk.bin --vk-sha256 "$(pin $V/vk.bin)" $V/proof.hze $V/mainnet-200.hints
# the published images (01.12.2026): no image, key or core image named = the built-in records; a key needs its image; an
# image that is not the published one needs its key; the published id takes no other key, even one pinned to itself
want 2 "nothing named: the published hints and core images, the key built in (DEMO)" "$Z" --expect 200:$H200 $V/proof.hze $V/mainnet-200.hints
want 1 "--vk without --image" "$Z" --vk $V/vk.bin --vk-sha256 "$(pin $V/vk.bin)" $V/proof.hze $V/mainnet-200.hints
want 1 "another --image with no --vk" "$Z" --image "$(printf 'ab%.0s' $(seq 32))" $V/proof.hze $V/mainnet-200.hints
cp $V/vk.bin "$W/forged.vk"; printf '\001' | dd of="$W/forged.vk" bs=1 seek=100 conv=notrunc 2>/dev/null
want 1 "the published id with another key pinned to itself" "$Z" --image "$(cat $V/image_id)" --vk "$W/forged.vk" --vk-sha256 "$(pin "$W/forged.vk")" $V/proof.hze $V/mainnet-200.hints
grep -q "is the published one: only its own key" "$W/out" || { cat "$W/out"; echo "::error::the published id took another key"; exit 1; }
want 1 "another core image" "$Z" --image "$(cat $V/image_id)" --vk $V/vk.bin --vk-sha256 "$(pin $V/vk.bin)" --core-image "$(cat $V/image_id)" $V/proof.hze $V/mainnet-200.hints
want 1 "the key without --vk-sha256 (review R1-6 #1)" "$Z" --image "$(cat $V/image_id)" --vk $V/vk.bin --core-image "$(cat $V/image_id)" $V/proof.hze $V/mainnet-200.hints
want 1 "the key with another pin" "$Z" --image "$(cat $V/image_id)" --vk $V/vk.bin --vk-sha256 0000000000000000000000000000000000000000000000000000000000000000 --core-image "$(cat $V/image_id)" $V/proof.hze $V/mainnet-200.hints
# review R3-4 L1, L2: the node's network and format are the caller's. The fixture's format is one of the two: that one
# passes (DEMO, below minimum work) and the other FAILs.
want 1 "--network signet: a mainnet proof is not a signet node's" "$Z" "${K[@]}" --network signet --expect 200:$H200 $V/proof.hze $V/mainnet-200.hints
want 1 "--network testnet3: unknown" "$Z" "${K[@]}" --network testnet3 --expect 200:$H200 $V/proof.hze $V/mainnet-200.hints
want 1 "--format v9: unknown" "$Z" "${K[@]}" --format v9 --expect 200:$H200 $V/proof.hze $V/mainnet-200.hints
fx=""
for f in bip crate; do
    set +e; "$Z" "${K[@]}" --format $f --expect 200:$H200 $V/proof.hze $V/mainnet-200.hints > "$W/out" 2>&1; e=$?; set -e
    fx="$fx$e"
done
[ "$fx" = "21" ] || [ "$fx" = "12" ] || { cat "$W/out"; echo "::error::--format bip / crate gave exits $fx, want one 2 and one 1"; exit 1; }
echo "ok   --format: the file's format passes, the other FAILs (exits $fx)"
"$Z" "${K[@]}" --expect 200:$H200 $V/proof.hze $V/mainnet-200.hints > "$W/out" 2>&1 || true
grep -q "undo hashes not checked" "$W/out" && grep -q "the hints image .* is the published one, built into this checker" "$W/out" \
    && grep -q "the core image .* is the published one, built into this checker" "$W/out" && ! grep -q "one you named" "$W/out" \
    || { cat "$W/out"; echo "::error::the DEMO report does not say the undo hashes were not checked and the images are the published ones"; exit 1; }
echo "ok   no --undo and the published images are said (review R3-4 L3, M1)"
# --own-image (29.11.2026) changes nothing for published images (never capped; the cap on a caller-named image is
# tests/engine.rs every_verdict); DEMO here either way (low work), a chain ending below FAIL
want 2 "--own-image, --expect H:hash@207 (DEMO: low work)" "$Z" "${K[@]}" --own-image --expect 200:$H200@207 $V/proof.hze $V/mainnet-200.hints
grep -q "the hints image .* is the published one" "$W/out" && ! grep -q "one you named" "$W/out" || { cat "$W/out"; echo "::error::--own-image's lines"; exit 1; }
want 1 "--own-image, --expect-tip @199" "$Z" "${K[@]}" --own-image --expect 200:$H200 --expect-tip @199 $V/proof.hze $V/mainnet-200.hints
# the chain identity through the other sources (zapp-common, every zAPP CLI's flags). A fake node answers getblockcount
# ($COUNT, default 200), getblockhash 200, and getblockheader with that block's chainwork (difficulty 1: 0x100010001 per block).
mknode() { # mknode <file> <hash at 200>
    printf '#!/bin/sh\ncase "$1 $2" in\n "getblockcount "*) echo "${COUNT:-200}";;\n "getblockhash 200") echo %s;;\n "getblockheader %s") echo "{\\"chainwork\\": \\"%064x\\"}";;\nesac\n' \
        "$2" "$2" $((201 * 0x100010001)) > "$1"; chmod +x "$1"
}
mknode "$W/node" $H200
mknode "$W/wrong" "$(printf '%064d' 1)"
want 2 "--bitcoin-cli: a node that names block 200 as the proof does (DEMO)" "$Z" "${K[@]}" --bitcoin-cli "$W/node" $V/proof.hze $V/mainnet-200.hints
grep -q "your node's block 200 is $H200" "$W/out" && grep -q "your node's tip is block 200; its block 200 is $H200" "$W/out" \
    || { cat "$W/out"; echo "::error::the node's answers (block H, the core tip) are not named"; exit 1; }
want 1 "--bitcoin-cli: a node that names another block 200" "$Z" "${K[@]}" --bitcoin-cli "$W/wrong" $V/proof.hze $V/mainnet-200.hints
# freshness (28.11.2026): under DEMO a core tip in your chain, however far behind, leaves DEMO; a chain ending below it,
# a malformed tip source, a node with no tip height are FAIL
COUNT=207 want 2 "--bitcoin-cli: the node 7 blocks past the core tip (BEHIND under DEMO)" "$Z" "${K[@]}" --bitcoin-cli "$W/node" $V/proof.hze $V/mainnet-200.hints
grep -q "BEHIND 7" "$W/out" || { cat "$W/out"; echo "::error::the node's tip height is not judged"; exit 1; }
COUNT=150 want 1 "--bitcoin-cli: the node's chain ends at 150" "$Z" "${K[@]}" --bitcoin-cli "$W/node" $V/proof.hze $V/mainnet-200.hints
COUNT=soon want 1 "--bitcoin-cli: a node with no tip height" "$Z" "${K[@]}" --bitcoin-cli "$W/node" $V/proof.hze $V/mainnet-200.hints
want 2 "--expect H:hash@207 (BEHIND under DEMO)" "$Z" "${K[@]}" --expect 200:$H200@207 $V/proof.hze $V/mainnet-200.hints
want 1 "--expect-tip @199" "$Z" "${K[@]}" --expect 200:$H200 --expect-tip @199 $V/proof.hze $V/mainnet-200.hints
want 1 "--expect-tip malformed" "$Z" "${K[@]}" --expect 200:$H200 --expect-tip 200 $V/proof.hze $V/mainnet-200.hints
cargo build --release --manifest-path ./ffi/Cargo.toml
(cd ffi && cc -O2 -Iinclude test_hints.c "$FT/release/libzapp_hints_ffi.a" -lpthread -ldl -lm -o "$W/htest" && "$W/htest" "$V" $H200 $CORE)
c_with_core ffi/test_with_core.c ffi/include "$FT/release" zapp_hints_ffi "$W/both"
"$W/both"
./wasm/build.sh
wasm_sha_is_the_readmes wasm/target/wasm32-unknown-unknown/release/zapp_hints_wasm.wasm wasm/README.md
node wasm/test-hints.mjs "$V" $H200 $CORE
echo "ZAPP_HINTS_TESTS OK"
