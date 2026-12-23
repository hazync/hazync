#!/bin/bash
# End-to-end test of the deposit-proof zyncAPP CLI zapp-deposit (docs/libzync/DEPOSIT_ZAPP.md) on real ENGINE proofs:
# `zapp-deposit build` builds bundles for block 170's Satoshi-to-Hal transaction against the engine chain's proof of
# mainnet 1..200 (swiftsync-verify/vectors), alone and bound to the engine's header chain 0..4,031
# (zapps/headers/tests/data/engine4031) and to the WHOLE header chain 0..975,278 (engine975278); `zapp-deposit` checks
# them with the caller's expectations. Bound to the whole chain (above Core's minimum work) the verdict is the tip's
# (engine/VERIFIER.md "Verdicts"): CURRENT 0, BEHIND 3, TIP UNCHECKED 4, NOT ON YOUR CHAIN 5; otherwise at best DEMO
# (exit 2; under DEMO a tip source not on the chain is FAIL). The fixtures' images are the published ones (01.12.2026):
# most calls name them with their keys; the published-image cases give none (their keys built in). Usage: test_deposit.sh
# [<zapp-deposit>] (default: cli/target/release). Prints every verdict line and exit code.
# the key pin a reader gives with every key (review R1-6 #1: a key is never pinned to itself); here the fixture key's own
# SHA-256 stands for "your own build's vk.sha256"
pin() { sha256sum "$1" | cut -c1-64; }
Z=$(realpath "${1:-$(dirname "$0")/cli/target/release/zapp-deposit}")
cd "$(dirname "$0")/../.." || exit 1
B=$(dirname "$Z"); D=experimental/libzync-bench/deposit; X=swiftsync-verify/vectors; H=zapps/headers/tests/data/engine4031
CORE=$X/mainnet_1_200_engine.hze; HIST=swiftsync-verify/tests/data/engine200/history.bin
K="--image $(cat $X/mainnet_1_200_engine.image_id) --vk $X/mainnet_1_200_engine.vk --vk-sha256 $(pin $X/mainnet_1_200_engine.vk)"
HK="--headers-image $(cat $H/image_id) --headers-vk $H/vk.bin --headers-vk-sha256 $(pin $H/vk.bin)"
T=f4184fc596403b9d638783cf57adfe4c75c605f6356fbc91338530e9831e9e16
CB=b1fea52486ce0c62bb442b530a3f0132b826c74e473d1f2c220bfa78111c5082 # block 170's coinbase
TIP=4031:00000000f037ad09d0b05ee66b8c1da83030abaf909d2b1bf519c3c7d2cd3fdf
W=$(mktemp -d); trap 'rm -rf $W' EXIT
BAD=0; N=0
run() { local want=$1; shift; echo "== ${*#$B/} (expect exit $want)" | sed "s#$W#<tmp>#g"; "$@" 2>&1 | grep -a 'VERIFY_\|\[FAIL\]\|zapp-deposit' | sed "s#$W#<tmp>#g" | cut -c1-260; local got=${PIPESTATUS[0]}; N=$((N+1)); if [ "$got" = "$want" ]; then echo "exit=$got PASS"; else echo "exit=$got WRONG"; BAD=$((BAD+1)); fi; }
MK="$Z build --core $CORE $K --history $HIST --height 170 --block $D/block_170_raw.txt"
run 0 $MK --txid $T -o $W/core.json
run 0 $MK $HK --txid $T --headers $H/proof.hze --tip-path $H/mmr_path_200_tip4031.txt -o $W/tip.json
run 1 $MK --txid 00${T:2} -o $W/none.json
# --store (ROADMAP 7.7): the block forest from a disk store built from the history, not a replay in memory; the bundle
# must be byte-for-byte the --history one, built fresh and again from the store as it stands
run 0 $MK --store $W/store --txid $T -o $W/core_store.json
run 0 $MK --store $W/store --txid $T -o $W/core_store2.json
N=$((N+1)); if cmp -s $W/core.json $W/core_store.json && cmp -s $W/core.json $W/core_store2.json; then echo "== --store bundle == --history bundle: PASS"; else echo "== --store bundle differs from --history: WRONG"; BAD=$((BAD+1)); fi
run 1 $Z build --core $CORE $K --history $HIST --height 171 --block $D/block_170_raw.txt --txid $T -o $W/none.json
# no --image / --vk: the published core image, its key built in; --vk without --image is refused
run 0 $Z build --core $CORE --history $HIST --height 170 --block $D/block_170_raw.txt --txid $T -o $W/core0.json
run 1 $Z build --core $CORE --vk $X/mainnet_1_200_engine.vk --vk-sha256 "$(pin $X/mainnet_1_200_engine.vk)" --history $HIST --height 170 --block $D/block_170_raw.txt --txid $T -o $W/none.json
V="$Z $K"
run 2 $V --txid $T --vout 0 --amount 1000000000 --min-depth 31 $W/core.json
run 2 $V $HK --txid $T --min-depth 6 $W/tip.json
# DEMO is never accepted and its statement is withheld unless asked for
run 2 $V --txid $T --vout 0 --amount 1000000000 --allow-demo $W/core.json
run 2 $V $HK --txid $T --min-depth 6 --no-require-identity $W/tip.json
run 2 $V $HK --txid $T --vout 0 --amount 1000000000 --min-depth 3862 --expect $TIP $W/tip.json
run 1 $V $HK --txid $T --min-depth 3863 --expect $TIP $W/tip.json
run 2 $V $HK --txid $T --min-validated-depth 31 --expect $TIP $W/tip.json
run 1 $V $HK --txid $T --min-validated-depth 32 $W/tip.json
# header runs with no headers key: the published headers image, its key built in (01.12.2026): DEMO (4,032 headers)
run 2 $V --txid $T --min-depth 6 $W/tip.json
run 1 $V --txid $T --min-depth 32 $W/core.json
run 1 $V --txid $CB $W/core.json
run 1 $V --txid $T --vout 0 --amount 999999999 $W/core.json
run 1 $V --txid $T --vout 1 --script 76a914 $W/core.json
run 1 $V --txid $T --vout 9 $W/core.json
run 1 $V --txid $T --expect 200:${TIP#*:} $W/core.json
# a bare h:hash names a block of your chain, not your tip (29.11.2026): block 199 cannot place the tip 200 (DEMO here)
run 2 $V --txid $T --expect 199:${TIP#*:} $W/core.json
run 2 $V $HK --txid $T --min-depth 6 --expect $TIP@4040 $W/tip.json
run 1 $V $HK --txid $T --min-depth 6 --expect @4000 $W/tip.json
run 1 $V $HK --txid $T --min-depth 6 --expect 4031 $W/tip.json
run 1 $V $HK --txid $T --max-tip-age 60 $W/tip.json
# --own-image (29.11.2026): you built the images you name (one flag for core and header-chain); DEMO here either way (low
# work), a chain ending below FAIL. The images here are the published ones (01.12.2026): the report names both
# published, with or without --own-image, never "one you named"
run 2 $V $HK --own-image --txid $T --min-depth 6 --expect $TIP@4040 $W/tip.json
run 1 $V $HK --own-image --txid $T --min-depth 6 --expect @4000 $W/tip.json
N=$((N+1)); O1=$($V $HK --txid $T --min-depth 6 --allow-demo $W/tip.json 2>&1); O2=$($V $HK --own-image --txid $T --min-depth 6 --allow-demo $W/tip.json 2>&1)
if echo "$O1" | grep -aq "core: the core image .* is the published one, built into this checker" \
   && echo "$O1" | grep -aq "headers: the headers image .* is the published one, built into this checker" \
   && echo "$O2" | grep -aq "core: the core image .* is the published one" && echo "$O2" | grep -aq "headers: the headers image .* is the published one" \
   && ! echo "$O1$O2" | grep -aq "one you named"; then
  echo "== the published image lines, with and without --own-image, for both images: PASS"; else echo "== the published image lines: WRONG"; BAD=$((BAD+1)); fi
# the image ids and keys: none given is the published images (their keys built in); another id needs its key, and every
# key its pin
run 2 $Z --txid $T --allow-demo --no-require-identity $W/core.json
run 2 $Z --txid $T --min-depth 6 --allow-demo $W/tip.json
run 1 $Z --image "$(printf 'ab%.0s' $(seq 32))" --txid $T --allow-demo --no-require-identity $W/core.json
run 1 $Z --headers-image "$(printf 'ab%.0s' $(seq 32))" --txid $T --allow-demo --no-require-identity $W/tip.json
run 1 $Z --image "$(printf 'ab%.0s' $(seq 32))" --vk $X/mainnet_1_200_engine.vk --vk-sha256 "$(pin $X/mainnet_1_200_engine.vk)" --txid $T --allow-demo --no-require-identity $W/core.json
run 1 $Z --image "$(cat $X/mainnet_1_200_engine.image_id)" --vk $X/mainnet_1_200_engine_key_flipped.vk --vk-sha256 "$(pin $X/mainnet_1_200_engine_key_flipped.vk)" --txid $T --allow-demo --no-require-identity $W/core.json
run 1 $Z --image "$(cat $X/mainnet_1_200_engine.image_id)" --vk $X/mainnet_1_200_engine.vk --txid $T --allow-demo --no-require-identity $W/core.json
run 1 $Z --image "$(cat $X/mainnet_1_200_engine.image_id)" --vk $X/mainnet_1_200_engine.vk --vk-sha256 0000000000000000000000000000000000000000000000000000000000000000 --txid $T --allow-demo --no-require-identity $W/core.json
run 1 $V --headers-image "$(cat $H/image_id)" --headers-vk $H/vk.bin --txid $T --allow-demo --no-require-identity $W/tip.json
run 1 $V --headers-image "$(printf 'ab%.0s' $(seq 32))" --headers-vk $H/vk.bin --headers-vk-sha256 "$(pin $H/vk.bin)" --txid $T --allow-demo --no-require-identity $W/tip.json
run 1 $V --txid $T --network signet $W/core.json
run 1 $V $W/core.json
run 1 $V --txid $T /nonexistent.json
# the chain identity through the other sources (zapp-common, every zAPP CLI's flags): a node that names the header tip
# as the bundle does (DEMO: below minimum work), one 9 blocks on (DEMO), one that names another block, gives no
# chainwork or another, or whose chain ends below the tip (FAIL)
printf '#!/bin/sh\ncase "$1" in getblockcount) echo ${COUNT:-4031};; getblockhash) echo %s;; getblockheader) echo '"'"'{"chainwork": "%064x"}'"'"';; esac\n' "${TIP#*:}" $((4032 * 0x100010001)) > $W/node; chmod +x $W/node
printf '#!/bin/sh\ncase "$1" in getblockcount) echo 4031;; getblockhash) echo %s;; esac\nexit 0\n' "${TIP#*:}" > $W/nowork; chmod +x $W/nowork
printf '#!/bin/sh\ncase "$1" in getblockcount) echo 4031;; getblockhash) echo %s;; getblockheader) echo '"'"'{"chainwork": "00ff"}'"'"';; esac\n' "${TIP#*:}" > $W/otherwork; chmod +x $W/otherwork
printf '#!/bin/sh\ncase "$1" in getblockcount) echo 4031;; *) echo %064d;; esac\n' 1 > $W/badnode; chmod +x $W/badnode
run 2 $V $HK --txid $T --min-depth 6 --bitcoin-cli $W/node $W/tip.json
run 2 env COUNT=4040 $V $HK --txid $T --min-depth 6 --bitcoin-cli $W/node $W/tip.json
run 1 env COUNT=4000 $V $HK --txid $T --min-depth 6 --bitcoin-cli $W/node $W/tip.json
run 1 $V $HK --txid $T --min-depth 6 --bitcoin-cli $W/badnode $W/tip.json
run 1 $V $HK --txid $T --min-depth 6 --bitcoin-cli $W/nowork $W/tip.json
run 1 $V $HK --txid $T --min-depth 6 --bitcoin-cli $W/otherwork $W/tip.json
head -c 500 /dev/urandom > $W/junk.json; run 1 $V --txid $T $W/junk.json
# bound to the WHOLE header chain 0..975,278 (zapps/headers/tests/data/engine975278, proved 27.11.2026): above Core's
# minimum work, so CURRENT (accepted) with the tip from a source the caller trusts, BEHIND (accepted, the deposit
# deeper) with a tip past it, TIP UNCHECKED (not accepted) without one, NOT ON YOUR CHAIN for another tip hash or a
# chain that ends below; asking past the burial, the 4,031 chain's key for this proof, the 4,031 chain's path, or a
# malformed source: FAIL; --no-require-identity (the caller compares the tip itself): TIP UNCHECKED and accepted.
# The images are the published ones (01.12.2026): these verdicts with --own-image (GK carries it), the same after them
# without it (GK0), and with no ids or keys at all (their keys built in): never capped.
G=zapps/headers/tests/data/engine975278; GK0="--headers-image $(cat $G/image_id) --headers-vk $G/vk.bin --headers-vk-sha256 $(pin $G/vk.bin)"; GK="$GK0 --own-image"
GTIP=975278:00000000000000000001d951592f7a06f0d24697e4f9c362ae173fced55583e3
run 0 $MK $GK0 --txid $T --headers $G/proof.hze --tip-path $G/mmr_path_200_tip975278.txt -o $W/whole.json
run 0 $V $GK --txid $T --vout 0 --amount 1000000000 --min-depth 975109 --min-validated-depth 31 --expect $GTIP@975278 $W/whole.json
# the bare form names block 975,278 of your chain but not your tip height: TIP UNCHECKED, NOT accepted (29.11.2026)
run 4 $V $GK --txid $T --vout 0 --amount 1000000000 --min-depth 975109 --expect $GTIP $W/whole.json
run 1 $V $GK --txid $T --min-depth 975110 --expect $GTIP $W/whole.json
run 3 $V $GK --txid $T --vout 0 --amount 1000000000 --min-depth 975109 --expect $GTIP@975290 $W/whole.json
run 4 $V $GK --txid $T --min-depth 6 $W/whole.json
run 4 $V $GK --txid $T --min-depth 6 --expect 975279:${GTIP#*:} $W/whole.json
run 5 $V $GK --txid $T --min-depth 6 --expect 975278:${GTIP: -64:63}4 $W/whole.json
run 5 $V $GK --txid $T --min-depth 6 --expect @975000 $W/whole.json
run 1 $V $GK --txid $T --min-depth 6 --expect $GTIP@975000 $W/whole.json
# the whole-chain bundle under another image as its header-chain image (the core's id and key: since 01.12.2026 both
# header fixtures are the freeze headers image's, so engine4031's key is no longer another image's)
run 1 $V --headers-image "$(cat $X/mainnet_1_200_engine.image_id)" --headers-vk $X/mainnet_1_200_engine.vk --headers-vk-sha256 "$(pin $X/mainnet_1_200_engine.vk)" --txid $T --min-depth 6 --expect $GTIP $W/whole.json
run 4 $V $GK --txid $T --min-depth 6 --no-require-identity $W/whole.json   # documented: TIP UNCHECKED, accepted
run 1 $MK $GK0 --txid $T --headers $G/proof.hze --tip-path $H/mmr_path_200_tip4031.txt -o $W/none.json
run 0 $V $GK0 --txid $T --vout 0 --amount 1000000000 --min-depth 975109 --min-validated-depth 31 --expect $GTIP@975278 $W/whole.json
run 3 $V $GK0 --txid $T --min-depth 6 --expect $GTIP@975290 $W/whole.json
run 4 $V $GK0 --txid $T --min-depth 6 --no-require-identity $W/whole.json
run 5 $V $GK0 --txid $T --min-depth 6 --expect 975278:${GTIP: -64:63}4 $W/whole.json
run 1 $V $GK0 --txid $T --min-depth 6 --expect $GTIP@975000 $W/whole.json
run 0 $Z --txid $T --vout 0 --amount 1000000000 --min-depth 975109 --min-validated-depth 31 --expect $GTIP@975278 $W/whole.json
N=$((N+1)); O=$($Z --txid $T --min-depth 6 --expect $GTIP@975278 $W/whole.json 2>&1)
if echo "$O" | grep -aq "HAZYNC_VERIFY_CURRENT: ACCEPTED" && ! echo "$O" | grep -aq "capped at DEMO\|one you named"; then
  echo "== the whole chain with no ids or keys (the published images): CURRENT, never capped: PASS"; else echo "== the published whole chain: WRONG"; echo "$O" | tail -3; BAD=$((BAD+1)); fi
echo "test_deposit.sh: $((N-BAD))/$N as expected"
[ "$N" -gt 0 ] && [ "$BAD" = 0 ]
