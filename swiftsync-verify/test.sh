#!/bin/bash
# swiftsync-verify end-to-end tests on the engine chain's real proof of mainnet 1..200 (vectors/mainnet_1_200_engine.*,
# from tests/data/engine200): DEMO for the valid proof (below Core's minimum chainwork), FAIL for every broken input,
# the argument rules (--image, --vk and --vk-sha256 together; no published engine image yet), step 7 against a stand-in node
# (its tip at the proof's height, past it, below it, on a fork: DEMO whatever the tip, FAIL for a fork, as any tip not on
# your chain is under DEMO; the CURRENT / BEHIND / TIP UNCHECKED / NOT ON YOUR CHAIN verdicts of a chain past the minimum
# work are tests/engine.rs tip_verdicts_on_the_real_proof, the CLI's lines lib::tip_tests), and
# the retired hints-file arguments. Run from the repo root after `cargo build --release`. Writes swiftsync-verify/test.out.
cd "$(dirname "$0")/.." || exit 1
BAD=0; N=0
V=swiftsync-verify/target/release/swiftsync-verify; D=swiftsync-verify/vectors
P=$D/mainnet_1_200_engine.hze; ID=$(cat $D/mainnet_1_200_engine.image_id); PIN=$(cat swiftsync-verify/tests/data/engine200/vk.sha256); K="--image $ID --vk $D/mainnet_1_200_engine.vk --vk-sha256 $PIN"
TIP=000000008f1a7008320c16b8402b7f11e82951f44ca2663caf6860ab2eeef320
T=$(mktemp -d); trap 'rm -rf $T' EXIT
cat > $T/cli <<S
#!/bin/sh
case "\$1" in
  getblockcount) echo "\${COUNT:-200}" ;;
  getblockhash) [ "\$MODE" = err ] && { echo "error code: -8" >&2; exit 1; }
                [ "\$MODE" = fork ] && echo 0000000000000000000000000000000000000000000000000000000000000abc || echo $TIP ;;
  getblockheader) echo '{"chainwork":"000000000000000000000000000000000000000000000000000000c900c900c9"}' ;;
esac
S
chmod +x $T/cli
head -c 1000 /dev/urandom > $T/junk.hze
run() { local want=$1; shift; echo "== $* (expect exit $want)" | sed "s#$T#<tmp>#g"; "$@" 2>&1 | grep -a 'VERIFY_\|\[FAIL\]' | sed "s#$T#<tmp>#g"; local got=${PIPESTATUS[0]}; N=$((N+1)); if [ "$got" = "$want" ]; then echo "exit=$got PASS"; else echo "exit=$got WRONG"; BAD=$((BAD+1)); fi; }
run 2 $V $K $P
run 2 env MODE=good $V $K --bitcoin-cli $T/cli $P
run 2 env MODE=good COUNT=212 $V $K --bitcoin-cli $T/cli $P
run 1 env MODE=good COUNT=199 $V $K --bitcoin-cli $T/cli $P
run 1 env MODE=good COUNT=soon $V $K --bitcoin-cli $T/cli $P
run 1 env MODE=fork $V $K --bitcoin-cli $T/cli $P
run 1 env MODE=err $V $K --bitcoin-cli $T/cli $P
run 2 env MODE=good $V $K --bitcoin-cli $T/cli --expect 200:$TIP $P
run 1 env MODE=good $V $K --bitcoin-cli $T/cli --expect 200:0000000000000000000000000000000000000000000000000000000000000abc $P
run 2 $V $K --expect 200:$TIP $P
run 2 $V $K --expect 200:$TIP@212 $P
run 2 $V $K --expect 201:$TIP $P
# a bare block below the proof's tip cannot place it (29.11.2026): TIP UNCHECKED, so DEMO here (it was NOT ON YOUR CHAIN)
run 2 $V $K --expect 199:$TIP $P
run 1 $V $K --expect @199 $P
run 1 $V $K --expect 200:$TIP@199 $P
run 1 $V $K --expect 200:0000000000000000000000000000000000000000000000000000000000000abc $P
run 1 $V --network signet $K $P
# no image given: the network's published image, its key built in (since the freeze, 01.12.2026): DEMO (low work);
# the published id named alone takes the built-in key too
run 2 $V $P
run 2 $V --image $ID $P
run 1 $V --vk $D/mainnet_1_200_engine.vk $P
run 1 $V --image xyz --vk $D/mainnet_1_200_engine.vk $P
run 1 $V --image $ID --vk $D/mainnet_1_200_engine_key_flipped.vk --vk-sha256 $PIN $P
# the pin is the caller's (review R1-6 #1): none, or one that is not the key file's SHA-256, is refused; a changed key
# pinned to ITS OWN hash still fails (OpenVM's check under a key that is not the image's)
run 1 $V --image $ID --vk $D/mainnet_1_200_engine.vk $P
run 1 $V --image $ID --vk $D/mainnet_1_200_engine.vk --vk-sha256 "$(printf '00%.0s' $(seq 32))" $P
run 1 $V --image $ID --vk $D/mainnet_1_200_engine_key_flipped.vk --vk-sha256 "$(sha256sum $D/mainnet_1_200_engine_key_flipped.vk | cut -c1-64)" $P
run 1 $V $K $D/mainnet_1_200_engine_proof_flipped.hze
run 1 $V $K $T/junk.hze
run 1 $V $K /nonexistent.hze
run 1 $V $K --now 1231006505 $P
run 1 $V $K --now 99999999999 $P
# the image's source in the report: the fixture's is the published image, so the line says so (with or without
# --own-image) and never "one you named"; the cap on a caller-named id is the library's test (caller_named_images_cap)
run 2 $V $K --own-image $P
run 2 env MODE=good $V $K --own-image --bitcoin-cli $T/cli $P
run 1 env MODE=fork $V $K --own-image --bitcoin-cli $T/cli $P
N=$((N+1))
if $V $K $P 2>&1 | grep -q 'is the published one, built into this checker' \
   && $V $P 2>&1 | grep -q 'is the published one, built into this checker' \
   && ! $V $K --own-image $P 2>&1 | grep -q 'one you named'; then
  echo "== the published image line: PASS"
else
  echo "== the published image line: WRONG"; BAD=$((BAD+1))
fi
# a flag that takes one value, given twice, is refused (Fable f2 #14: the last one won, so a wrapper appending its
# caller's arguments could have its image, pin or tip source overridden)
run 1 $V $K --image $ID $P
run 1 $V $K --expect 200:$TIP@200 --expect 200:$TIP@212 $P
run 1 $V $K --mempool --mempool-url http://127.0.0.1:9 $P
run 1 $V $K $P $D/signet2600.hints
run 1 $V $K $P -
echo "swiftsync-verify test.sh: $((N-BAD))/$N as expected"
[ "$N" -gt 0 ] && [ "$BAD" = 0 ]
