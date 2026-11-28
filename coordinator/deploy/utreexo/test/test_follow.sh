#!/bin/bash
# hazync-utreexo-follow on the ENGINE against a fake bitcoin-cli over REAL mainnet block files 1..200
# (prover/testdata/libzync/mainnet), with the real zAPP host (zyncapp --stream), prover (hzengine), checker
# (zapp-utreexo) and the engine chain's proofs: the base = zapps/utreexo/tests/data/engine/base100.hze (roots after block
# 100, under the utreexo image 340f6675...), the core = swiftsync-verify/tests/data/engine200/proof.hze (mainnet 1..200,
# image c7fe0eb8...). Image ids and pins come from those directories' records (ids.txt, image_id, the key files).
#   test_follow.sh <zyncapp> <zapp-utreexo> <hzengine> <tip keys> <base keys> <core keys> <tip key file>
# The key dirs: the utreexo-tip image's (proves the steps), the utreexo base image's and the core image's (their
# baselines check the children). <tip key file>: the tip image's vk.bin (`hzengine key` or `pack --key`); its SHA-256 is
# the pin given to the follower. Three real CPU step proofs (minutes each). Every proof here is DEMO (the core proof is far
# below minimum work), so the follower runs with ALLOW_DEMO=1. Checks: base install (a wrong hash and a file that is
# not HZE1 refused), the first step (100 -> 150, the base as its child) published and checked by a reader's own call
# under the pinned key, its statement checked and the forest cache committed, an unchanged tip, a step from a step
# (150 -> 170, the saved forest used), a step that does not verify (the folder untouched), a reorg below the published
# height (fall back to 150, step forward to 165), a reorg below the base (stop).
set -uo pipefail
Z=$1; V=$2; E=$3; KT=$4; KB=$5; KC=$6; TVK=$7
HERE=$(cd "$(dirname "$0")" && pwd); REPO=$(cd "$HERE/../../../.." && pwd); F=$HERE/../hazync-utreexo-follow
UD=$REPO/zapps/utreexo/tests/data/engine; CD=$REPO/swiftsync-verify/tests/data/engine200
export FAKE_BLOCKS=$REPO/prover/testdata/libzync/mainnet
W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
idof () { python3 -c 'import json,sys,hashlib; j=json.load(open(sys.argv[1])); print(hashlib.sha256(bytes.fromhex(j["exe"] + j["vm"])).hexdigest())' "$1/image.json"; }
export TIP_KEYS=$KT BASE_KEYS=$KB CORE_KEYS=$KC TIP_VK=$TVK BASE_VK=$UD/base100.vk HZENGINE=$E STMT="python3 -I $REPO/scripts/libzync/utreexo_stmt.py"
TIP_IMAGE=$(idof "$KT"); BASE_ID=$(awk '$1 == "keys-z-utreexo" {print $2}' "$UD/ids.txt"); CORE_IMAGE=$(cat "$CD/image_id")
TIP_VK_PIN=$(sha256sum "$TVK" | cut -c1-64); BASE_VK_PIN=$(sha256sum "$UD/base100.vk" | cut -c1-64)
export TIP_IMAGE BASE_ID CORE_IMAGE TIP_VK_PIN BASE_VK_PIN
[ "$(idof "$KB")" = "$BASE_ID" ] && [ "$(idof "$KC")" = "$CORE_IMAGE" ] || { echo "FAIL the base / core key dirs are not of the records' images"; exit 1; }
UTREEXO_DIR=$W/d BLOCKS=$W/blocks "$F" --init >/dev/null 2>&1 || { echo "FAIL --init"; exit 1; }   # the ownership marker
for h in $(seq 1 200); do ln "$FAKE_BLOCKS/block_$h.json" "$W/blocks/" 2>/dev/null || cp "$FAKE_BLOCKS/block_$h.json" "$W/blocks/"; done
printf '#!/bin/bash\nfor h in $(seq "$1" "$2"); do cp "%s/block_$h.json" "$3/" || exit 1; done\n' "$FAKE_BLOCKS" > "$W/fetch"; chmod +x "$W/fetch"
export UTREEXO_DIR=$W/d ZYNCAPP=$Z VERIFY=$V CORE=$CD/proof.hze BLOCKS=$W/blocks BITCOIN_CLI=$HERE/fake-bitcoin-cli PUBLISH=$W/www/ \
       ALLOW_DEMO=1 MARGIN=6 FETCH=$W/fetch FAKE_TIP=200
mkdir -p "$W/www"
fails=0
t () { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1 (got '$3', want '$2')"; fails=$((fails + 1)); fi; }
js () { python3 -c "import json,sys; print(json.load(open('$W/www/latest.json'))[sys.argv[1]])" "$1"; }
cli () { "$HERE/fake-bitcoin-cli" "$@"; }
reader () {  # reader <proof> <H>: a reader's own call, under the tip image's pinned key; prints its exit code
  "$V" verify "$1" --image "$TIP_IMAGE" --vk "$W/www/tip-key.bin" --vk-sha256 "$TIP_VK_PIN" --base-image "$BASE_ID" --core-image "$CORE_IMAGE" \
    --expect "$2:$(cli getblockhash "$2")" > "$W/reader.log" 2>&1; echo $?; }
X100=$(cli getblockhash 100)

"$F" --set-base "$UD/base100.hze" 100 "$(printf 'f%.0s' $(seq 64))" >/dev/null 2>&1; t "a base under the wrong hash is refused" 1 $?
head -c 1000 /dev/urandom > "$W/junk"
"$F" --set-base "$W/junk" 100 "$X100" >/dev/null 2>&1; t "a base that is not an engine proof file is refused" 1 $?
"$F" --set-base "$UD/base100.hze" 100 "$X100" > "$W/0.log" 2>&1; t "the base installs" 0 $?

S0=$(date +%s); MAX_STEP=50 "$F" > "$W/1.log" 2>&1; t "first step (100 -> 150, the base as its child) publishes" 0 $?
echo "     ($(( $(date +%s) - S0 )) s: $(grep -o 'proved and verified.*' "$W/1.log"))"
t "  latest.json: height, mode, steps, format" "150 tip 1 HZE1" "$(js height) $(js mode) $(js steps) $(js format)"
t "  latest.json names the tip image and its key's pin" "$TIP_IMAGE $TIP_VK_PIN tip-key.bin" "$(js image) $(js key_sha256) $(js key)"
t "  the published key files are the pinned keys" "$TIP_VK_PIN $BASE_VK_PIN" "$(sha256sum < "$W/www/tip-key.bin" | cut -c1-64) $(sha256sum < "$W/www/base-key.bin" | cut -c1-64)"
t "  a reader's own call: valid, DEMO (below the minimum work)" 2 "$(reader "$W/www/latest.hze" 150)"
cmp -s "$W/www/latest.hze" "$W/www/utreexo-150.hze"; t "  latest.hze is utreexo-150.hze" 0 $?
t "  the statement was checked and the forest cache at 150 committed" "1 1 0" \
  "$(grep -c 'the statement is the replay.s: the cache at 150 committed' "$W/1.log") $(find "$W/d" -maxdepth 1 -name 'forest-150-*.bin' | wc -l) $(find "$W/d/work" -name '*.pending' | wc -l)"

MAX_STEP=0 "$F" > "$W/2.log" 2>&1; t "no new height: exit 0, nothing proved" "0 1" "$? $(grep -c 'nothing to do' "$W/2.log")"

S0=$(date +%s); MAX_STEP=20 "$F" > "$W/3.log" 2>&1; t "a step from the step (150 -> 170) publishes" 0 $?
echo "     ($(( $(date +%s) - S0 )) s: $(grep -o 'proved and verified.*' "$W/3.log"))"
t "  latest.json height, steps" "170 2" "$(js height) $(js steps)"
t "  the step started from the saved forest of 150 (no replay)" 1 "$(grep -c 'UTREEXO_TIP_CACHE hit at 150 (forest' "$W/d/work/prove.log")"
t "  a reader's own call: DEMO" 2 "$(reader "$W/www/latest.hze" 170)"
before=$(sha256sum "$W/www/latest.json")

# a prover that "proves" by packing the base as the step: a real proof, of another image and statement
printf '#!/bin/bash\n[ "$1" = pack ] || exit 0\nwhile [ $# -gt 0 ]; do [ "$1" = --out ] && cp %q "$2"; shift; done\n' "$UD/base100.hze" > "$W/lying-engine"; chmod +x "$W/lying-engine"
HZENGINE=$W/lying-engine MAX_STEP=10 "$F" > "$W/4.log" 2>&1; t "a step that does not verify is not published" "1 1" "$? $(grep -c 'does not verify' "$W/4.log")"
t "  and leaves the published folder alone" "$before" "$(sha256sum "$W/www/latest.json")"

# a reorg: the node's block 170 is another one. The follower falls back to the kept proof of 150 and steps forward on
# the node's branch, to 165 (the block files are the node's chain below 170)
S0=$(date +%s); MAX_STEP=15 FAKE_HASH_AT=170:$(printf 'e%.0s' $(seq 64)) "$F" > "$W/6.log" 2>&1
t "a reorg below the published height recovers" 0 $?
echo "     ($(( $(date +%s) - S0 )) s: $(grep -o 'proved and verified.*' "$W/6.log"))"
t "  and names it, falling back to 150" "1 1" "$(grep -c 'REORG: the proven block 170' "$W/6.log") $(grep -c 'fell back to the kept proof of block 150' "$W/6.log")"
t "  latest.json height, steps (base, 150, 165)" "165 2" "$(js height) $(js steps)"
t "  the step from 150 started from the KEPT forest of 150" 1 "$(grep -c 'UTREEXO_TIP_CACHE hit at 150 (forest' "$W/d/work/prove.log")"

MAX_STEP=20 FAKE_HASH_AT=100:$(printf 'e%.0s' $(seq 64)) "$F" > "$W/7.log" 2>&1
t "a reorg below the base stops" "1 1" "$? $(grep -c 'no longer on the node' "$W/7.log")"

[ "$fails" -eq 0 ] && echo UTREEXO_FOLLOW_TESTS_OK || { echo "UTREEXO_FOLLOW_TESTS_FAILED ($fails)"; exit 1; }
