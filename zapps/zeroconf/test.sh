#!/bin/bash
# The zeroconf zAPP's tests, run from this directory: the library on the real engine proof (tests/engine.rs), then the
# CLI on the same proof (the regtest harness: the dev-profile build with the tests-only regtest-test feature), each
# case with the exit code it must give (0 CURRENT, 3 BEHIND, 4 TIP UNCHECKED, 5 NOT ON YOUR CHAIN, 2 DEMO, 1 FAIL; the
# fixture's core chain is anchored at genesis (since 01.12.2026: the fixture source's regtest core, 1..110 from genesis), so
# images you named cap it at DEMO and --own-image gives the tip's verdict; a tip source not on the chain is NOT ON YOUR
# CHAIN (5) either way; every
# verdict on the statement itself is tests/engine.rs every_verdict_on_the_statement).
# the key pin a reader gives with every key (review R1-6 #1: a key is never pinned to itself); here the fixture key's own
# SHA-256 stands for "your own build's vk.sha256"
pin() { sha256sum "$1" | cut -c1-64; }
set -euo pipefail
cd "$(dirname "$0")"
. ../../scripts/zapp-checks.sh
D=$PWD/tests/data/engine
cargo test --release
wasm_crate_test ./wasm
cargo build --manifest-path ./cli/Cargo.toml --features regtest-test
Z=${CARGO_TARGET_DIR:-$PWD/cli/target}/debug/zapp-zeroconf
ZC=$(cat $D/image_id); CORE=$(cat $D/core_image_id); TXID=$(python3 -c "import json;print(json.load(open('$D/T.json'))['txid'])")
TIP=110:2d5cc9c833f072d2744d26a9354e94111e77d05669b5004f7d68641c42ae9d53
W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
n=0
want() { # want <exit> <what> <args...>
    local w=$1 what=$2 e; shift 2
    set +e; "$Z" "$@" > "$W/out" 2>&1; e=$?; set -e
    if [ "$e" = "$w" ]; then n=$((n+1)); echo "ok   $what (exit $e)"; else cat "$W/out"; echo "::error::$what: exit $e, want $w"; exit 1; fi
}
B=("$D/proof.hze" --vk "$D/vk.bin" --vk-sha256 "$(pin "$D/vk.bin")" --image "$ZC" --core-image "$CORE" --network regtest)
want 2 "T, the tip compared (DEMO: images you named)"          "${B[@]}" --txid $TXID --expect $TIP
want 2 "T, no tip given (DEMO)"                                  "${B[@]}" --txid $TXID
want 1 "another txid"                                            "${B[@]}" --txid "${TXID/6/7}" --expect $TIP
want 5 "another tip (NOT ON YOUR CHAIN)"                       "${B[@]}" --txid $TXID --expect "${TIP/d53/d54}"
want 2 "the tip in your chain, 3 behind (DEMO: images you named)"  "${B[@]}" --txid $TXID --expect "$TIP@113"
want 2 "a tip above the proof's (DEMO; unchecked)"               "${B[@]}" --txid $TXID --expect "111:${TIP#110:}"
want 5 "a chain that ends below the proof's tip (NOT ON YOUR CHAIN)" "${B[@]}" --txid $TXID --expect @105
want 1 "a malformed tip source"                                  "${B[@]}" --txid $TXID --expect 110:xyz
# --own-image (29.11.2026): you built both images you name; the core chain is anchored at genesis (01.12.2026), so with it
# the verdict is the tip's: CURRENT 0, BEHIND 3, TIP UNCHECKED 4; a chain ending below NOT ON YOUR CHAIN 5; the report says the images
# cap the verdict at DEMO without it, and that they are your own builds with it. The zeroconf image is the PUBLISHED
# one (01.12.2026): its line says so either way and it never caps; the regtest core (test-only) is caller-named
want 0 "--own-image, the proof's tip is yours (CURRENT)"         "${B[@]}" --own-image --txid $TXID --expect "$TIP@110"
want 4 "--own-image, a bare tip (TIP UNCHECKED)"                 "${B[@]}" --own-image --txid $TXID --expect $TIP
want 3 "--own-image, 3 behind (BEHIND 3)"                        "${B[@]}" --own-image --txid $TXID --expect "$TIP@113"
grep -q "the zeroconf image $ZC is the published one, built into this checker" "$W/out" && grep -q "the core image $CORE is an image you built yourself (--own-image)" "$W/out" \
  || { cat "$W/out"; echo "::error::--own-image's lines"; exit 1; }
want 5 "--own-image, a chain that ends below the proof's tip"    "${B[@]}" --own-image --txid $TXID --expect @105
want 2 "without --own-image (DEMO: the core image you named)"    "${B[@]}" --txid $TXID --expect "$TIP@113"
grep -q "the zeroconf image $ZC is the published one, built into this checker" "$W/out" && grep -q "the core image $CORE is one you named, not a published one: .*at most DEMO" "$W/out" \
  && ! grep -q "the zeroconf image $ZC is one you named" "$W/out" \
  || { cat "$W/out"; echo "::error::the published / caller-named image lines"; exit 1; }
# the published zeroconf image by default (01.12.2026): no --image, --vk or --vk-sha256, its key built in: the same
# verdicts; another id needs its own key; a pin without its key file, and the published id under another pin, refused
P=("$D/proof.hze" --core-image "$CORE" --network regtest)
want 3 "the published image, no id or key given, --own-image (BEHIND 3)" "${P[@]}" --own-image --txid $TXID --expect "$TIP@113"
want 2 "the published image, no id or key given (DEMO: the core image you named)" "${P[@]}" --txid $TXID --expect "$TIP@113"
want 3 "the published id named, no key given, --own-image (BEHIND 3)" "${P[@]}" --image "$ZC" --own-image --txid $TXID --expect "$TIP@113"
want 1 "another id with no key"                                  "${P[@]}" --image "$(printf 'ab%.0s' $(seq 32))" --txid $TXID
grep -q "not the published zeroconf image, so give its key" "$W/out" || { cat "$W/out"; echo "::error::another id's refusal"; exit 1; }
want 1 "--vk-sha256 without --vk"                                "${P[@]}" --vk-sha256 "$(pin "$D/vk.bin")" --txid $TXID
printf 'not a key' > "$W/k0"
want 1 "the published id under another key and pin"              "${P[@]}" --vk "$W/k0" --vk-sha256 "$(pin "$W/k0")" --txid $TXID
grep -q "is the published one, with its own verifying key" "$W/out" || { cat "$W/out"; echo "::error::the published key's refusal"; exit 1; }
cat > "$W/node" <<NODE
#!/bin/sh
case "\$1" in -regtest) shift;; esac
case "\$1" in getblockcount) echo "\${COUNT:-110}";; getblockhash) echo "\${HASH:-${TIP#110:}}";;
  getblockheader) echo '{"chainwork": "00"}';; *) exit 1;; esac
NODE
want 1 "your node: the proven tip, another chainwork"            "${B[@]}" --txid $TXID --bitcoin-cli "sh $W/node"
CW=$(grep -o 'proven chainwork [0-9a-f]\{64\}' "$W/out" | grep -o '[0-9a-f]\{64\}' || true)
[ -n "$CW" ] || { cat "$W/out"; echo "::error::no proven chainwork named"; exit 1; }
sed -i "s/\"chainwork\": \"00\"/\"chainwork\": \"$CW\"/" "$W/node"
want 2 "your node: the proven tip, its chainwork (DEMO: images you named)"  "${B[@]}" --txid $TXID --bitcoin-cli "sh $W/node"
COUNT=113 want 2 "your node: 3 blocks on (DEMO)"                 "${B[@]}" --txid $TXID --bitcoin-cli "sh $W/node"
HASH=0000000000000000000000000000000000000000000000000000000000000abc want 5 "your node: another block at 110 (NOT ON YOUR CHAIN)" "${B[@]}" --txid $TXID --bitcoin-cli "sh $W/node"
COUNT=105 want 5 "your node: its chain ends at 105 (NOT ON YOUR CHAIN)"              "${B[@]}" --txid $TXID --bitcoin-cli "sh $W/node"
COUNT=soon want 1 "your node: no tip height"                     "${B[@]}" --txid $TXID --bitcoin-cli "sh $W/node"
want 1 "another core image"                                      $D/proof.hze --vk $D/vk.bin --vk-sha256 "$(pin $D/vk.bin)" --image $ZC --core-image $ZC --network regtest --txid $TXID
want 1 "an anchor that is not the proof's (prep's state at 109)"  "${B[@]}" --anchor $D/anchor_state_109.json --txid $TXID --expect $TIP
want 1 "another image id"                                        $D/proof.hze --vk $D/vk.bin --vk-sha256 "$(pin $D/vk.bin)" --image $CORE --core-image $CORE --network regtest --txid $TXID
printf 'x' > "$W/k"; cat $D/vk.bin >> "$W/k"
want 1 "another key file"                                        $D/proof.hze --vk "$W/k" --vk-sha256 "$(pin "$W/k")" --image $ZC --core-image $CORE --network regtest --txid $TXID
want 1 "the key without --vk-sha256 (review R1-6 #1)"            $D/proof.hze --vk $D/vk.bin --image $ZC --core-image $CORE --network regtest --txid $TXID
want 1 "the key with another pin"                                $D/proof.hze --vk $D/vk.bin --vk-sha256 0000000000000000000000000000000000000000000000000000000000000000 --image $ZC --core-image $CORE --network regtest --txid $TXID
want 1 "mainnet asked of a regtest proof"                        $D/proof.hze --vk $D/vk.bin --vk-sha256 "$(pin $D/vk.bin)" --image $ZC --core-image $CORE --network mainnet --txid $TXID
want 1 "no --txid"                                               "${B[@]}"
WTXID=$(python3 -c "import json;print(json.load(open('$D/T.json'))['wtxid'])")
want 2 "T with its wtxid (review R2-6 #3)"                       "${B[@]}" --txid $TXID --wtxid $WTXID --expect $TIP
want 1 "T with another wtxid"                                    "${B[@]}" --txid $TXID --wtxid "${WTXID/a/b}" --expect $TIP
set +e; "$Z" "${B[@]}" --txid $TXID --expect $TIP --json 2> /dev/null > "$W/j"; set -e
# Fable f2 #13: the WASM module's tokens and fields ("demo"; image_capped: DEMO by the images you named; tip_checked);
# a failed assert fails the script
python3 -c "import json,sys;j=json.load(open('$W/j'));assert j['verdict']=='demo' and j['behind'] is None and j['txid']=='$TXID' and j['next_block']==111 and j['image_capped'] is True and j['tip_checked'] is False, j" \
  && { n=$((n+1)); echo "ok   --json: verdict, txid, next block, image_capped, tip_checked"; } || { echo "FAIL --json"; exit 1; }
set +e; "$Z" "${B[@]}" --own-image --txid $TXID --expect "$TIP@113" --json 2> /dev/null > "$W/j"; set -e
python3 -c "import json,sys;j=json.load(open('$W/j'));assert j['verdict']=='behind' and j['behind']==3 and j['image_capped'] is False and j['tip_checked'] is True, j" \
  && { n=$((n+1)); echo "ok   --json: --own-image, the tip placed 3 behind"; } || { echo "FAIL --json --own-image"; exit 1; }
echo "ZAPP_ZEROCONF_CLI: $n cases as expected"
# the browser module (wasm/README.md): its sha against the README, then its 23 cases on the same proof
./wasm/build.sh
wasm_sha_is_the_readmes wasm/target/wasm32-unknown-unknown/release/zapp_zeroconf_wasm.wasm wasm/README.md
node wasm/test-zeroconf.mjs "$D"
