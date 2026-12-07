#!/bin/bash
# The Utreexo zAPP's tests, run from this directory: the library's unit tests, the CLI and the WASM module (through its
# glue) on the engine's real proofs in tests/data/engine (the base: roots after block 100, and a tip step 100 -> 150,
# both over the engine chain's core proof of mainnet 1..200; below minimum work, so DEMO whatever the tip source says,
# and FAIL for a block H or core tip not in the source's chain; the CURRENT / BEHIND / TIP UNCHECKED / NOT ON YOUR CHAIN
# verdicts of a chain past the minimum work are tests/verdict_paths.rs and tests/tip_verdict_paths.rs), and the WASM's sha256
# against the one wasm/README.md publishes. Engine proofs only since the cutover (27.11.2026); no engine image is
# published yet, so every call gives the image ids and the key.
# the key pin a reader gives with every key (review R1-6 #1: a key is never pinned to itself); here the fixture key's own
# SHA-256 stands for "your own build's vk.sha256"
pin() { sha256sum "$1" | cut -c1-64; }
set -euo pipefail
cd "$(dirname "$0")"
. ../../scripts/zapp-checks.sh
T=${CARGO_TARGET_DIR:-$PWD/cli/target}
V=$PWD/tests/data/engine
BASE=c43609d556968a5bddcc0fa5d54f609b4179320b2bc4c954a68a59d59fce0543
TIPI=15b04231f3691f4258f6def4fc8f6492e75b191223784ae5b70aaff7192b92b3
CORE=f59101e1cd98679ece7a9a46b04de150fb7d5e891855b6fa9986869fb8b66ecb
H100=000000007bc154e0fa7ea32218a72fe2c1bb9f86cf8c9ebf9a715ed27fdb229a
H150=000000009ca75733b4cf527fe193b919201a2ed38c9e147a5665fdfade551f4d
H200=000000008f1a7008320c16b8402b7f11e82951f44ca2663caf6860ab2eeef320
B="--image $BASE --vk $V/base100.vk --vk-sha256 $(pin $V/base100.vk) --core-image $CORE"; P=$V/base100.hze
TK="--image $TIPI --vk $V/step150.vk --vk-sha256 $(pin $V/step150.vk) --core-image $CORE --base-image $BASE"; R=$V/step150.hze
AB=$(printf 'ab%.0s' $(seq 32))
cargo test --release --manifest-path ./Cargo.toml --features tip
# the base checks alone (tip off, the crate's default) must build and pass too
cargo test --release --manifest-path ./Cargo.toml
# the tip step's block rules natively (the BIP30 refusal on the real coinbases of 91,722 / 91,812): the guest's step.rs
cargo test --release --manifest-path ./tip-step/Cargo.toml
wasm_crate_test ./wasm
cargo test --release --manifest-path ./cli/Cargo.toml
cargo build --release --manifest-path ./cli/Cargo.toml --bin zapp-utreexo
Z="$T/release/zapp-utreexo"
n=0
want() { # want <exit> <what> -- <args>
    local w=$1 what=$2; shift 3
    set +e; "$Z" "$@" > "$T/out" 2> "$T/err"; local e=$?; set -e
    [ $e = "$w" ] || { cat "$T/out" "$T/err"; echo "::error::$what: exit $e, want $w"; exit 1; }
    n=$((n + 1))
}
want 2 "base: block 100 and the core tip named" -- verify $P $B --expect 100:$H100 --expect-tip 200:$H200
want 1 "base: another block 100" -- verify $P $B --expect 100:$H150 --expect-tip 200:$H200
want 1 "base: another core tip" -- verify $P $B --expect 100:$H100 --expect-tip 200:$H150
# a bare h:hash names a block of your chain, not your tip (29.11.2026): block 100 as the tip source cannot place T = 200
want 2 "base: T = 200 given as block 100's hash (bare: cannot place T, DEMO)" -- verify $P $B --expect 100:$H100 --expect-tip 100:$H100
want 2 "base: the core tip with its tip height (DEMO)" -- verify $P $B --expect 100:$H100 --expect-tip 200:$H200@200
want 1 "another image id" -- verify $P --image $AB --vk $V/base100.vk --vk-sha256 "$(pin $V/base100.vk)" --core-image $CORE --expect 100:$H100
want 1 "another core image" -- verify $P --image $BASE --vk $V/base100.vk --vk-sha256 "$(pin $V/base100.vk)" --core-image $AB --expect 100:$H100
want 1 "the tip image's key for the base proof" -- verify $P --image $BASE --vk $V/step150.vk --vk-sha256 "$(pin $V/step150.vk)" --core-image $CORE --expect 100:$H100
# the published images (01.12.2026): no image named = the published utreexo image, its key built in, and the published
# core image; the published id named alone takes its built-in key; no --core-image = the published core image
want 2 "no image named: the published images (DEMO: low work)" -- verify $P --expect 100:$H100
grep -q "the utreexo image $BASE is the published one, built into this checker" "$T/out" && grep -q "the core image $CORE is the published one" "$T/out" \
  || { cat "$T/out"; echo "::error::the published images' lines"; exit 1; }
want 2 "the published id without --vk: its built-in key (DEMO)" -- verify $P --image $BASE --core-image $CORE --expect 100:$H100
want 2 "no --core-image: the published core image (DEMO)" -- verify $P --image $BASE --vk $V/base100.vk --vk-sha256 "$(pin $V/base100.vk)" --expect 100:$H100
want 1 "an id that is not a published one, without --vk" -- verify $P --image $AB --core-image $CORE --expect 100:$H100
want 1 "--vk without --image" -- verify $P --vk $V/base100.vk --vk-sha256 "$(pin $V/base100.vk)" --expect 100:$H100
# a published id takes only its own key (Fable f2 #3): another key, even pinned to its own hash, is refused
want 1 "the published id with another key" -- verify $P --image $BASE --vk $V/step150.vk --vk-sha256 "$(pin $V/step150.vk)" --expect 100:$H100
grep -q "is a published one, with its own key built in" "$T/out" || { cat "$T/out"; echo "::error::the published key rule"; exit 1; }
want 1 "the key without --vk-sha256 (review R1-6 #1)" -- verify $P --image $BASE --vk $V/base100.vk --core-image $CORE --expect 100:$H100
want 1 "the key with another pin" -- verify $P --image $BASE --vk $V/base100.vk --vk-sha256 0000000000000000000000000000000000000000000000000000000000000000 --core-image $CORE --expect 100:$H100
want 1 "an unknown flag (--expect-at, until 16.11.2026)" -- verify $P $B --expect-at 100:$H100
want 1 "a flag without its value" -- verify $P $B --expect-at
want 1 "two proofs" -- verify $P $R $B
want 1 "a truncated proof" -- verify <(head -c 1000 $P) $B
grep -q "FAIL.*the engine proof verifies" "$T/out" || { cat "$T/out"; echo "::error::the truncated proof is not refused as a proof"; exit 1; }
want 1 "a proof with a trailing byte" -- verify <(cat $P; printf '\0') $B --expect 100:$H100
want 2 "--network mainnet, named" -- verify $P $B --network mainnet --expect 100:$H100
want 1 "a mainnet proof checked as signet" -- verify $P $B --network signet --expect 100:$H100
grep -q "FAIL.*the proof is for signet" "$T/out" || { cat "$T/out"; echo "::error::the network mismatch is not the failed check"; exit 1; }
want 1 "--network regtest (no image)" -- verify $P $B --network regtest --expect 100:$H100
want 1 "--image twice" -- verify $P $B --image $BASE --expect 100:$H100
want 1 "--network twice" -- verify $P $B --network mainnet --network signet --expect 100:$H100
want 2 "--json on DEMO" -- verify $P $B --expect 100:$H100 --json
[ ! -s "$T/out" ] || { cat "$T/out"; echo "::error::--json printed a DEMO value without --allow-demo"; exit 1; }
want 2 "--json --allow-demo" -- verify $P $B --expect 100:$H100 --json --allow-demo
python3 -c "import json,sys; j=json.load(open(sys.argv[1])); assert j['verdict']=='from-genesis' and j['proven_to']==200 and j['network']=='mainnet' and j['identity_checked'] and j['height']==100 and j['image_source']=='builtin-pinned' and j['image_label'] is None and j['image_capped'] is False, j" "$T/out"
want 2 "--floresta --allow-demo" -- verify $P $B --expect 100:$H100 --floresta --allow-demo
head -1 "$T/out" | grep -q '^// mainnet:' && grep -q 'height: 100,' "$T/out" && ! grep -q ZAPP_UTREEXO "$T/out" || { cat "$T/out"; echo "::error::--floresta output"; exit 1; }
mknode() { # mknode <file> <hash at 100> <hash at 200> [the blocks of work it claims at 200, default 201 (genesis + 200)]
    printf '#!/bin/sh\ncase "$1 $2" in\n "getblockcount "*) echo "${COUNT:-200}";;\n "getblockhash 100") echo %s;;\n "getblockhash 200") echo %s;;\n "getblockheader %s") echo "{\\"chainwork\\": \\"%064x\\"}";;\n "getblockheader %s") echo "{\\"chainwork\\": \\"%064x\\"}";;\nesac\n' \
        "$2" "$3" "$2" $((101 * 0x100010001)) "$3" $((${4:-201} * 0x100010001)) > "$1"; chmod +x "$1"
}
mknode "$T/node" $H100 $H200
mknode "$T/wrong200" $H100 "$(printf '%064d' 1)"
mknode "$T/badwork" $H100 $H200 202
want 2 "--bitcoin-cli, H = 100 below the core tip 200: both blocks asked (DEMO)" -- verify $P $B --bitcoin-cli "$T/node"
grep -q "your node's block 100 is $H100" "$T/out" && grep -q "your node's tip is block 200; its block 200 is $H200" "$T/out" || { cat "$T/out"; echo "::error::blocks 100 and 200 were not both asked"; exit 1; }
want 1 "--bitcoin-cli: the node's block 200 is not the core tip" -- verify $P $B --bitcoin-cli "$T/wrong200"
want 1 "--bitcoin-cli: the node's chainwork at block 200 is not the proven one" -- verify $P $B --bitcoin-cli "$T/badwork"
want 2 "--bitcoin-cli and --expect-tip (DEMO)" -- verify $P $B --bitcoin-cli "$T/node" --expect-tip 200:$H200
want 1 "--bitcoin-cli and --expect-tip: the node disagrees with the tip given" -- verify $P $B --bitcoin-cli "$T/wrong200" --expect-tip 200:$H200
# the tip sources' freshness (28.11.2026): under DEMO a core tip in your chain, however far behind, leaves DEMO; a chain
# that ends below it, a malformed source, a node that cannot say its tip height are FAIL
COUNT=212 want 2 "--bitcoin-cli: the node 12 blocks past the core tip (BEHIND under DEMO)" -- verify $P $B --bitcoin-cli "$T/node"
grep -q "BEHIND 12" "$T/out" || { cat "$T/out"; echo "::error::the node's tip height is not judged"; exit 1; }
COUNT=150 want 1 "--bitcoin-cli: the node's chain ends at 150, below the core tip" -- verify $P $B --bitcoin-cli "$T/node"
COUNT=soon want 1 "--bitcoin-cli: a node with no tip height" -- verify $P $B --bitcoin-cli "$T/node"
want 2 "--expect-tip T:hash@212 (BEHIND under DEMO)" -- verify $P $B --expect 100:$H100 --expect-tip 200:$H200@212
want 1 "--expect-tip @150 (a chain ending below T)" -- verify $P $B --expect 100:$H100 --expect-tip @150
want 1 "--expect-tip malformed" -- verify $P $B --expect 100:$H100 --expect-tip 200
want 2 "--expect alone, T > H (TIP UNCHECKED under DEMO)" -- verify $P $B --expect 100:$H100
# tip mode (UTREEXO_ZAPP.md §10): the engine's step 100 -> 150 on the base above, over the core proof of 1..200
want 2 "tip 150: block 150 and the core tip named (DEMO)" -- verify $R $TK --expect 150:$H150 --expect-tip 200:$H200
grep -q "tip mode: 1 steps from the base at 100" "$T/out" || { cat "$T/out"; echo "::error::the tip line"; exit 1; }
want 1 "tip 150, another block 150" -- verify $R $TK --expect 150:$H100 --expect-tip 200:$H200
want 1 "tip 150, another core tip" -- verify $R $TK --expect 150:$H150 --expect-tip 200:$H150
want 1 "tip 150, another tip image" -- verify $R --image $AB --vk $V/step150.vk --vk-sha256 "$(pin $V/step150.vk)" --core-image $CORE --base-image $BASE --expect 150:$H150
want 1 "tip 150, another base image" -- verify $R --image $TIPI --vk $V/step150.vk --vk-sha256 "$(pin $V/step150.vk)" --core-image $CORE --base-image $AB --expect 150:$H150
grep -q "FAIL.*the chain starts from a walk of the trusted base image" "$T/out" || { cat "$T/out"; echo "::error::the base image is not the failed check"; exit 1; }
want 2 "tip 150 without --base-image: the published base image (DEMO)" -- verify $R --image $TIPI --vk $V/step150.vk --vk-sha256 "$(pin $V/step150.vk)" --core-image $CORE --expect 150:$H150
want 2 "tip 150, no image named: the published tip, base and core images (DEMO)" -- verify $R --expect 150:$H150 --expect-tip 200:$H200
grep -q "the utreexo-tip image $TIPI is the published one" "$T/out" && grep -q "the utreexo image (the base) $BASE is the published one" "$T/out" \
  || { cat "$T/out"; echo "::error::the published tip and base lines"; exit 1; }
want 1 "tip 150 checked as signet" -- verify $R $TK --network signet --expect 150:$H150
want 1 "--base-image on a base proof" -- verify $P $B --expect 100:$H100 --base-image $AB
want 1 "tip 150 with a trailing byte" -- verify <(cat $R; printf '\0') $TK --expect 150:$H150
want 2 "tip 150 --json --allow-demo" -- verify $R $TK --expect 150:$H150 --expect-tip 200:$H200 --json --allow-demo
python3 -c "import json,sys; j=json.load(open(sys.argv[1])); assert j['mode']=='tip' and j['steps']==1 and j['from']==100 and j['base_height']==100 and j['height']==150 and j['n_live'] is None and j['core_height']==200 and j['image_source']=='builtin-pinned', j" "$T/out"
want 2 "tip 150 --floresta --allow-demo" -- verify $R $TK --expect 150:$H150 --floresta --allow-demo
grep -q 'height: 150,' "$T/out" && head -1 "$T/out" | grep -q '^// mainnet:' || { cat "$T/out"; echo "::error::--floresta output (tip)"; exit 1; }
# --own-image (29.11.2026): you built the images you name. The fixture's images are the published ones (01.12.2026),
# never capped: the lines say so with or without --own-image, and never "one you named"; DEMO here either way (low
# work), a chain ending below FAIL. The cap on a caller-named id is tests/verdict_paths.rs's (no real proof is of another id)
want 2 "base, --own-image, the core tip 12 behind (DEMO)" -- verify $P $B --own-image --expect 100:$H100 --expect-tip 200:$H200@212
grep -q "the utreexo image $BASE is the published one" "$T/out" && grep -q "the core image $CORE is the published one" "$T/out" \
  || { cat "$T/out"; echo "::error::--own-image's lines"; exit 1; }
want 1 "base, --own-image, a chain ending below T" -- verify $P $B --own-image --expect 100:$H100 --expect-tip @150
want 2 "base, without --own-image (DEMO)" -- verify $P $B --expect 100:$H100 --expect-tip 200:$H200@212
grep -q "the utreexo image $BASE is the published one" "$T/out" && ! grep -q "one you named" "$T/out" || { cat "$T/out"; echo "::error::the published image's line"; exit 1; }
want 2 "tip 150, --own-image (DEMO)" -- verify $R $TK --own-image --expect 150:$H150 --expect-tip 200:$H200 --json --allow-demo
python3 -c "import json,sys; j=json.load(open(sys.argv[1])); assert j['verdict']=='from-genesis' and j['image_capped'] is False, j" "$T/out"
echo "ZAPP_UTREEXO_CLI $n cases"
./wasm/build.sh
wasm_sha_is_the_readmes wasm/target/wasm32-unknown-unknown/release/zapp_utreexo_wasm.wasm wasm/README.md
node wasm/test.mjs "$V"
echo "ZAPP_UTREEXO_TESTS OK"
