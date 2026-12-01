#!/bin/bash
# zapp-assume assumevalid / assumeutxo end-to-end (was swiftsync-verify assumevalid / assumeutxo) (docs/libzync/ASSUME_ZAPPS.md): the engine chain's real proof
# of mainnet 1..200 (swiftsync-verify/vectors/mainnet_1_200_engine.*, under its image id and key), Core v31.1.0 dumptxoutset files at 199, 200 and 1003 and the headers 0..200 (vectors/assume/),
# and corrupted copies. Usage: test-assume.sh [<zapp-assume>] (default cli/target/release, after `cargo build --release --manifest-path cli/Cargo.toml`).
# Writes zapps/assume/test-assume.out.
# Every case prints its verdict line and exit code. A proof at 200 is below Core's minimum chainwork, so a passing
# check is DEMO (exit 2) whatever the tip source says, never CURRENT (the other verdicts: tests/verdict_paths.rs
# every_verdict_on_a_valid_chain); the line `... is the proven UTXO set` / `-assumevalid=` says the check itself held.
# the key pin a reader gives with every key (review R1-6 #1: a key is never pinned to itself); here the fixture key's own
# SHA-256 stands for "your own build's vk.sha256"
pin() { sha256sum "$1" | cut -c1-64; }
V=$(realpath "${1:-$(dirname "$0")/cli/target/release/zapp-assume}")
cd "$(dirname "$0")/../.." || exit 1
exec > zapps/assume/test-assume.out 2>&1
BAD=0; N=0
A=zapps/assume/vectors
R=swiftsync-verify/vectors/mainnet_1_200_engine.hze; F=swiftsync-verify/vectors/mainnet_1_200_engine_proof_flipped.hze
ID=$(cat swiftsync-verify/vectors/mainnet_1_200_engine.image_id); K="--image $ID --vk swiftsync-verify/vectors/mainnet_1_200_engine.vk --vk-sha256 $(pin swiftsync-verify/vectors/mainnet_1_200_engine.vk)"
TIP=000000008f1a7008320c16b8402b7f11e82951f44ca2663caf6860ab2eeef320
B170=00000000d1145790a8694403d4063f323d499e655c83426834d4ce2f8dd4a2ee
B1003=$(python3 -c "import sys; print(open(sys.argv[1],'rb').read()[11:43][::-1].hex())" $A/utxo_1003.dat)
T=$(mktemp -d); trap 'rm -rf $T' EXIT
# corrupted copies: byte offsets of Core's snapshot header (magic 0-4, version 5-6, network 7-10, base 11-42, count 43-50, first txid 51-82); the txid flip is its LAST byte, so the order still holds and the hash refuses it
flip() { python3 -c "import sys; b=bytearray(open(sys.argv[1],'rb').read()); b[int(sys.argv[2])]^=1; open(sys.argv[3],'wb').write(b)" "$@"; }
flip $A/utxo_200.dat 82 $T/txid.dat; flip $A/utxo_200.dat 8 $T/net.dat; flip $A/utxo_200.dat 20 $T/base.dat
flip $A/utxo_200.dat 200 $T/body.dat
cp $A/utxo_200.dat $T/trail.dat; printf '\0' >> $T/trail.dat
head -c 14269 $A/utxo_200.dat > $T/short.dat
head -c 16000 $A/headers_0_200.bin > $T/hdr_short.bin
flip $A/headers_0_200.bin $((80*150+68)) $T/hdr_time.bin
tail -c $((80*51)) $A/headers_0_200.bin > $T/hdr_150.bin
# the coinbase of block 1 (unspent at 200) marked BIP30-tracked: a false side input
echo "0e3e2357e806b6cdb1f70b54c3a3a17b6714ee1f0e68bebb44a74b1efd512098:0" > $T/tracked.txt
run() { local want=$1; local grepfor=$2; shift 2; echo "== $* (expect exit $want)"; local out; out=$("$@" 2>&1); local got=$?
        echo "$out" | grep -a 'VERIFY_\|\[FAIL\]\|assumeutxo:.*proven UTXO\|assumevalid: -assumevalid' | sed "s#$T#<tmp>#g"
        N=$((N+1)); if [ "$got" = "$want" ] && { [ -z "$grepfor" ] || echo "$out" | grep -aq -- "$grepfor"; }; then echo "exit=$got PASS"; else echo "exit=$got WRONG"; BAD=$((BAD+1)); fi; }
U="$V assumeutxo $K --headers $A/headers_0_200.bin"
run 2 "is the proven UTXO set at height 200; Core's hash_serialized_3 of it: a51f51ae" $U --expect 200:$TIP $R $A/utxo_200.dat
run 2 "is the proven UTXO set" $U $R $A/utxo_200.dat
run 1 "" $U --expect 200:$B170 $R $A/utxo_200.dat
run 1 "" $U $F $A/utxo_200.dat
run 1 "NOT the proven UTXO set" $U $R $T/txid.dat
# the same coins in another order: the ECMH is the same, the order is not Core's (the printed hash would not be Core's)
python3 - $A/utxo_200.dat $T/perm.dat <<'P'
import sys
b = open(sys.argv[1], "rb").read()
# the first two groups of the real file are single coins: swap them byte for byte
def group(i):
    j = i + 32; n = b[j]; assert n == 1; j += 1
    j += 1                                   # vout (CompactSize < 253)
    def varint(j):
        while b[j] & 0x80: j += 1
        return j + 1
    j = varint(j); j = varint(j)             # code, amount
    k = b[j]; j = varint(j)                  # script size class (a VARINT)
    size = {0: 20, 1: 20, 2: 32, 3: 32, 4: 32, 5: 32}.get(k, k - 6)
    return j + size
a = 51; m = group(a); e = group(m)
open(sys.argv[2], "wb").write(b[:a] + b[m:e] + b[a:m] + b[e:])
P
run 1 "key order" $U $R $T/perm.dat
run 1 "" $U $R $T/body.dat
run 1 "network magic" $U $R $T/net.dat
run 1 "is not the proven tip" $U $R $T/base.dat
run 1 "bytes after" $U $R $T/trail.dat
run 1 "truncated" $U $R $T/short.dat
run 1 "tip only" $U $R $A/utxo_199.dat
run 1 "is not the proven tip" $U $R $A/utxo_1003.dat
run 1 "NOT the proven UTXO set" $U --tracked $T/tracked.txt $R $A/utxo_200.dat
run 1 "required" $V assumeutxo $K $R $A/utxo_200.dat
run 1 "more than\|not a positive\|not the proven tip" $V assumeutxo $K --headers $T/hdr_short.bin $R $A/utxo_200.dat
run 1 "does not link" $V assumeutxo $K --headers $T/hdr_time.bin $R $A/utxo_200.dat
run 1 "from genesis" $V assumeutxo $K --headers $T/hdr_150.bin $R $A/utxo_200.dat
run 1 "" $U $R /nonexistent.dat
run 2 "assumevalid=$TIP" $V assumevalid $K --expect 200:$TIP $R
run 2 "assumevalid=$B170 (height 170" $V assumevalid $K --block $B170 --headers $A/headers_0_200.bin --expect 200:$TIP $R
run 2 "assumevalid=$B170 (height 170" $V assumevalid $K --block $B170 --headers $T/hdr_150.bin $R
run 1 "not in the headers" $V assumevalid $K --block $B1003 --headers $A/headers_0_200.bin $R
run 1 "give the headers" $V assumevalid $K --block $B170 $R
run 1 "" $V assumevalid $K --block $B170 --headers $A/headers_0_200.bin $F
run 1 "not 64 hex" $V assumevalid $K --block xyz $R
run 1 "does not link" $V assumevalid $K --block $B170 --headers $T/hdr_time.bin $R
# the chain identity through the other sources (zapp-common, every zAPP CLI's flags): a node that agrees (hash and
# chainwork; its tip at 200, or 9 blocks on: DEMO either way), one that names another block, one whose chain ends below
printf '#!/bin/sh\n[ "$1" = getblockcount ] && echo ${COUNT:-200}\n[ "$1" = getblockhash ] && echo %s\n[ "$1" = getblockheader ] && echo "{\\"chainwork\\": \\"%s\\"}"\nexit 0\n' $TIP "$(printf '%054d' 0)c900c900c9" > $T/node; chmod +x $T/node
printf '#!/bin/sh\necho %064d\n' 1 > $T/badnode; chmod +x $T/badnode
for c in 199 209; do printf '#!/bin/sh\nCOUNT=%s exec %s "$@"\n' $c $T/node > $T/node$c; chmod +x $T/node$c; done
run 2 "is the proven UTXO set" $U --bitcoin-cli $T/node209 $R $A/utxo_200.dat
run 1 "NOT ON YOUR CHAIN" $U --bitcoin-cli $T/node199 $R $A/utxo_200.dat
run 2 "is the proven UTXO set" $U --expect 200:$TIP@209 $R $A/utxo_200.dat
run 2 "is the proven UTXO set" $U --bitcoin-cli $T/node $R $A/utxo_200.dat
run 1 "" $U --bitcoin-cli $T/badnode $R $A/utxo_200.dat
run 2 "assumevalid=$TIP" $V assumevalid $K --bitcoin-cli $T/node $R
# the image id and key: no id and no key is the published core image, its key built in (since the freeze, 01.12.2026),
# and so is its id named alone; another id with the real key, another id with no key, a key pinned to itself under the
# published record (it takes only its own key: Fable f2 #3), a key that is not the image's
run 2 "the published core image, its key built in" $V assumeutxo --headers $A/headers_0_200.bin $R $A/utxo_200.dat
run 2 "the published core image, its key built in" $V assumeutxo --image $ID --headers $A/headers_0_200.bin $R $A/utxo_200.dat
run 1 "" $V assumeutxo --image "$(printf 'ab%.0s' $(seq 32))" --vk swiftsync-verify/vectors/mainnet_1_200_engine.vk --vk-sha256 "$(pin swiftsync-verify/vectors/mainnet_1_200_engine.vk)" --headers $A/headers_0_200.bin $R $A/utxo_200.dat
run 1 "not a published one" $V assumeutxo --image "$(printf 'ab%.0s' $(seq 32))" --headers $A/headers_0_200.bin $R $A/utxo_200.dat
run 1 "has its own verifying key" $V assumeutxo --vk swiftsync-verify/vectors/mainnet_1_200_engine_key_flipped.vk --vk-sha256 "$(pin swiftsync-verify/vectors/mainnet_1_200_engine_key_flipped.vk)" --headers $A/headers_0_200.bin $R $A/utxo_200.dat
run 1 "" $V assumeutxo --image $ID --vk swiftsync-verify/vectors/mainnet_1_200_engine_key_flipped.vk --vk-sha256 "$(pin swiftsync-verify/vectors/mainnet_1_200_engine_key_flipped.vk)" --headers $A/headers_0_200.bin $R $A/utxo_200.dat
run 1 "needs its pin" $V assumeutxo --image $ID --vk swiftsync-verify/vectors/mainnet_1_200_engine.vk --headers $A/headers_0_200.bin $R $A/utxo_200.dat
run 1 "not the pinned key" $V assumeutxo --image $ID --vk swiftsync-verify/vectors/mainnet_1_200_engine.vk --vk-sha256 0000000000000000000000000000000000000000000000000000000000000000 --headers $A/headers_0_200.bin $R $A/utxo_200.dat
run 2 "is the proven UTXO set" $U $R $A/utxo_200.dat
# the image's source in the report: the fixture's is the published core image, so the line says so with or without
# --own-image (DEMO here either way: low work), and a tip off your chain stays FAIL; the cap on a caller-named id is
# swiftsync-verify's caller_named_images_cap
run 2 "is the published one, built into this checker" $U --expect 200:$TIP@200 $R $A/utxo_200.dat
run 2 "is the published one, built into this checker" $U --own-image --expect 200:$TIP@200 $R $A/utxo_200.dat
run 1 "NOT ON YOUR CHAIN" $U --own-image --bitcoin-cli $T/node199 $R $A/utxo_200.dat
# the independent reference (scripts/libzync/assume_ref.py) must print the hash_serialized_3 and live hash the verifier printed
echo "== assume_ref.py == the verifier's live_hash and hash_serialized_3"
REF=$(python3 -I scripts/libzync/assume_ref.py $A/utxo_200.dat $A/headers_0_200.bin); echo "$REF"
OUT=$($U $R $A/utxo_200.dat)
# each line the reference printed must be there, non-empty and in the expected shape: `grep -F ""` matches anything,
# so a reference that printed no live_hash line passed vacuously before (review 11-16)
LIVE=$(echo "$REF" | grep -E '^live_hash x [0-9a-f]{64} y [0-9a-f]{64}$' || true)
HS3=$(echo "$REF" | grep -E '^hash_serialized_3 [0-9a-f]{64}$' | cut -d' ' -f2 || true)
N=$((N+1)); if [ -n "$LIVE" ] && [ -n "$HS3" ] && echo "$OUT" | grep -aqF "$LIVE" && echo "$OUT" | grep -aqF "$HS3" \
   && [ "$HS3" = a51f51aea7cf42fc9f1ab491532de766675e983fde7166fa6273a6d6a6439d67 ]; then echo "PASS"; else echo "WRONG"; BAD=$((BAD+1)); fi
echo "zapp-assume test-assume.sh: $((N-BAD))/$N as expected"
[ "$N" -gt 0 ] && [ "$BAD" = 0 ]
