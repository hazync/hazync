#!/bin/bash
# The header-chain zAPP's tests, run from this directory (CI: the zapps job runs every zapps/*/test.sh): the library's
# unit tests (the engine proof 0..4,031, MMR paths, transaction inclusion), the WASM crate's frame tests (natively), the
# CLI on that proof (test_headers_verify.sh) with every chain-identity source, and the WASM module through its glue
# (wasm/test-headers.mjs). Engine proofs only since the cutover (27.11.2026).
# the key pin a reader gives with every key (review R1-6 #1: a key is never pinned to itself); here the fixture key's own
# SHA-256 stands for "your own build's vk.sha256"
pin() { sha256sum "$1" | cut -c1-64; }
set -euo pipefail
cd "$(dirname "$0")"
. ../../scripts/zapp-checks.sh
T=${CARGO_TARGET_DIR:-$PWD/cli/target}
cargo test --release --manifest-path ./Cargo.toml
wasm_crate_test ./wasm
cargo build --release --manifest-path ./cli/Cargo.toml --bin zapp-headers
bash test_headers_verify.sh "$T/release/zapp-headers"
# the chain identity through the other sources (zapp-common, every zAPP CLI's flags): a node whose tip is block 4,031 as
# the proof's (DEMO: valid, below minimum work), one 9 blocks on (DEMO), one that gives no chainwork, one that names
# another block, one whose chain ends below (FAIL: under DEMO a tip not on your chain is FAIL)
D=tests/data/engine4031; K=(--image "$(cat "$D/image_id")" --vk "$D/vk.bin" --vk-sha256 "$(pin "$D/vk.bin")")
TIP=00000000f037ad09d0b05ee66b8c1da83030abaf909d2b1bf519c3c7d2cd3fdf
# (block 4,031's chainwork: 4,032 blocks of difficulty 1, 0x100010001 each)
printf '#!/bin/sh
case "$1" in getblockcount) echo ${COUNT:-4031};; getblockhash) echo ${HASH:-%s};; getblockheader) echo '"'"'{"chainwork": "%064x"}'"'"';; esac
' $TIP $((4032 * 0x100010001)) > "$T/node"; chmod +x "$T/node"
printf '#!/bin/sh
case "$1" in getblockcount) echo 4031;; getblockhash) echo %s;; esac
exit 0
' $TIP > "$T/nowork"; chmod +x "$T/nowork"
hid() { # hid <exit> <what> <env...> -- <args...>: zapp-headers with env set, its exit code checked
    local w=$1 what=$2 e; shift 2; local ev=(); while [ "$1" != -- ]; do ev+=("$1"); shift; done; shift
    set +e; env "${ev[@]}" "$T/release/zapp-headers" "$@" > "$T/id.out"; e=$?; set -e
    [ "$e" = "$w" ] || { cat "$T/id.out"; echo "::error::$what: exit $e, want $w"; exit 1; }
    echo "ok   $what (exit $e)"
}
hid 2 "--bitcoin-cli, an agreeing node (DEMO)" X=1 -- "${K[@]}" --bitcoin-cli "$T/node" $D/proof.hze
grep -q "your node's tip is block 4031; its block 4031 is $TIP" "$T/id.out" || { cat "$T/id.out"; echo "::error::the node's line"; exit 1; }
hid 2 "--bitcoin-cli, a node 9 blocks on (DEMO)" COUNT=4040 -- "${K[@]}" --bitcoin-cli "$T/node" $D/proof.hze
hid 1 "--bitcoin-cli, a node that gives no chainwork" X=1 -- "${K[@]}" --bitcoin-cli "$T/nowork" $D/proof.hze
hid 1 "--bitcoin-cli, a node naming another block" "HASH=$(printf '%064d' 1)" -- "${K[@]}" --bitcoin-cli "$T/node" $D/proof.hze
hid 1 "--bitcoin-cli, a node whose chain ends at 4,000" COUNT=4000 -- "${K[@]}" --bitcoin-cli "$T/node" $D/proof.hze
hid 1 "--bitcoin-cli, a node with no tip height" COUNT=soon -- "${K[@]}" --bitcoin-cli "$T/node" $D/proof.hze
# the whole chain 0..975,278 (tests/data/engine975278, proved 27.11.2026): above Core's minimum work, so every verdict
# (engine/VERIFIER.md "Verdicts"): CURRENT with the tip from a source, BEHIND, TIP UNCHECKED, NOT ON YOUR CHAIN; a
# malformed source FAIL. A follower reads "SWIFTSYNC_VERIFY_CURRENT: header chain from genesis to <h> <hash> " (its
# --expect <h>:<hash>@<the node's tip height>). The image is the published headers image (since the freeze, 01.12.2026),
# never capped: the same verdicts with --own-image, without it, and with no id or key given (its key built in).
D=tests/data/engine975278; K0=(--image "$(cat "$D/image_id")" --vk "$D/vk.bin" --vk-sha256 "$(pin "$D/vk.bin")"); K=("${K0[@]}" --own-image)
TIP=00000000000000000001d951592f7a06f0d24697e4f9c362ae173fced55583e3
hid 0 "the whole chain, its tip your current tip: CURRENT" X=1 -- "${K[@]}" --expect 975278:$TIP@975278 $D/proof.hze
grep -q "SWIFTSYNC_VERIFY_CURRENT: header chain from genesis to 975278 $TIP " "$T/id.out" \
  && grep -q "MMR root bb22154abf3cf886ebcb512fc0901401fb9ae8362b9f40e6c7b09711a8ceb29a" "$T/id.out" \
  || { cat "$T/id.out"; echo "::error::the whole chain with its tip: not CURRENT with RISC Zero's MMR root"; exit 1; }
hid 3 "the whole chain, 12 blocks behind your tip: BEHIND" X=1 -- "${K[@]}" --expect 975278:$TIP@975290 $D/proof.hze
grep -q "SWIFTSYNC_VERIFY_BEHIND: header chain from genesis to 975278 $TIP .*12 block(s) further on" "$T/id.out" || { cat "$T/id.out"; echo "::error::BEHIND's line"; exit 1; }
hid 4 "the whole chain, no source: TIP UNCHECKED" X=1 -- "${K[@]}" $D/proof.hze
# a bare h:hash names a block of your chain, not your tip height (29.11.2026): never CURRENT
hid 4 "the whole chain, its tip named bare (no tip height): TIP UNCHECKED" X=1 -- "${K[@]}" --expect 975278:$TIP $D/proof.hze
grep -q "TIP UNCHECKED: block 975278 $TIP, the proof's tip, is on your chain" "$T/id.out" || { cat "$T/id.out"; echo "::error::the bare form's TIP UNCHECKED line"; exit 1; }
grep -q "SWIFTSYNC_VERIFY_TIP_UNCHECKED: header chain from genesis to 975278 $TIP " "$T/id.out" || { cat "$T/id.out"; echo "::error::TIP UNCHECKED's line"; exit 1; }
hid 4 "the whole chain, your tip above it (--expect alone cannot place it): TIP UNCHECKED" X=1 -- "${K[@]}" --expect 975279:$TIP $D/proof.hze
hid 5 "the whole chain, another tip hash: NOT ON YOUR CHAIN" X=1 -- "${K[@]}" --expect 975278:${TIP%3}4 $D/proof.hze
hid 5 "the whole chain, your chain ends at 975,000: NOT ON YOUR CHAIN" X=1 -- "${K[@]}" --expect @975000 $D/proof.hze
hid 1 "the whole chain, a malformed source: FAIL" X=1 -- "${K[@]}" --expect 975278:$TIP@975000 $D/proof.hze
# the same published image without --own-image, and with no id or key at all: the same verdicts, the line naming it
# published, never capped
hid 0 "the whole chain, its tip your current tip, without --own-image: CURRENT" X=1 -- "${K0[@]}" --expect 975278:$TIP@975278 $D/proof.hze
grep -q "the headers image $(cat "$D/image_id") is the published one, built into this checker" "$T/id.out" \
  && ! grep -q "one you named" "$T/id.out" && grep -q "SWIFTSYNC_VERIFY_CURRENT: header chain from genesis to 975278 $TIP " "$T/id.out" \
  || { cat "$T/id.out"; echo "::error::the published image's lines"; exit 1; }
hid 0 "the whole chain, no id or key given (the published image): CURRENT" X=1 -- --expect 975278:$TIP@975278 $D/proof.hze
grep -q "the published headers image $(cat "$D/image_id"), its key built in" "$T/id.out" || { cat "$T/id.out"; echo "::error::the built-in key's line"; exit 1; }
hid 3 "the whole chain, 12 behind, without --own-image: BEHIND" X=1 -- "${K0[@]}" --expect 975278:$TIP@975290 $D/proof.hze
hid 4 "the whole chain, no source, without --own-image: TIP UNCHECKED" X=1 -- "${K0[@]}" $D/proof.hze
hid 5 "the whole chain, another tip hash, without --own-image: NOT ON YOUR CHAIN" X=1 -- "${K0[@]}" --expect 975278:${TIP%3}4 $D/proof.hze
hid 1 "the whole chain, a malformed source, without --own-image: FAIL" X=1 -- "${K0[@]}" --expect 975278:$TIP@975000 $D/proof.hze
# the published id with a key under another pin is refused, even a key pinned to its own hash (Fable f2 #3)
head -c 96424 "$D/vk.bin" > "$T/k2"; printf 'x' >> "$T/k2"
hid 1 "the published id with another key, pinned to itself: FAIL" X=1 -- --image "$(cat "$D/image_id")" --vk "$T/k2" --vk-sha256 "$(pin "$T/k2")" $D/proof.hze
grep -q "is the published headers image, with its own verifying key" "$T/id.out" || { cat "$T/id.out"; echo "::error::the published key's refusal"; exit 1; }
./wasm/build.sh
wasm_sha_is_the_readmes wasm/target/wasm32-unknown-unknown/release/zapp_headers_wasm.wasm wasm/README.md
node wasm/test-headers.mjs
echo "ZAPP_HEADERS_TESTS OK"
