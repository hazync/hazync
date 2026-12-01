#!/bin/bash
# hazync-headers-follow on the engine, against a fake bitcoin-cli serving REAL mainnet headers (975,278..975,315), with
# the real reader (zapp-headers) under the pinned key, and the base = the engine's proof of the whole chain 0..975,278
# (zapps/headers/tests/data/engine975278: its image id and key pin are that directory's records).
#   test_follow.sh <zapp-headers> <hzengine> <header-chain key dir>     the real prover: two CPU proofs (runs of 22 and 37)
#   test_follow.sh <zapp-headers> --fixtures                            the prover stubbed: `prove` + `pack` answer with
#                                                                        the real proofs in data/ of exactly the input
#                                                                        the follower wrote (by its SHA-256), so a wrong
#                                                                        input has no proof
# SAVE_RUNS=<dir>: keep the real runs' proofs and their inputs' SHA-256 (how data/ was made). Checks: base install (a
# wrong hash and a file that is not HZE1 refused), publish (the pair, the key file and runs.json naming the image and
# the pin), a bare --expect is TIP UNCHECKED, unchanged tip, a moved tip replaces the run, a tip that moves during a
# run is published as BEHIND, a reorg of the run's tip block during the run (Fable f2 #4), a reorg below the base, a run
# that does not verify, a key dir of another image, a key file that is not the pinned one, and a --set-base whose copy
# fails beside a stale base.hze.new: each refused with the published folder (or the base) untouched. CONTROL=1
# runs a copy of the follower with its verify step removed: the "does not verify" checks must then FAIL.
set -uo pipefail
V=$1; MODE=$2
HERE=$(cd "$(dirname "$0")" && pwd); REPO=$(cd "$HERE/../../../.." && pwd); F=$HERE/../hazync-headers-follow
DATA=$REPO/zapps/headers/tests/data/engine975278
W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
if [ "${CONTROL:-0}" = 1 ]; then
  sed 's/^verify_as .CURRENT|BEHIND. "\$T" "\$TX" "\$D\/base.hze" "\$D\/work\/\$RUN" || die .*/: # CONTROL: verify step removed/' "$F" > "$W/follow"
  chmod +x "$W/follow"; ! cmp -s "$F" "$W/follow" || { echo "CONTROL: the verify step was not found"; exit 1; }; F=$W/follow
fi
if [ "$MODE" = --fixtures ]; then
  # the stub engine: `prove` records which input it was given, `pack` writes the real proof of that input (data/)
  cat > "$W/hzengine" <<'S'
#!/bin/bash
cmd=$1; shift; declare -A o; while [ $# -gt 0 ]; do o[$1]=$2; shift 2; done
case $cmd in
  prove) sha256sum "${o[--input]}" | cut -c1-64 > "${o[--out]}.input" ;;
  pack) f=$(awk -v s="$(cat "${o[--proof]}.input")" '$1 == s {print $2}' "$STUB_DATA/runs.tsv")
        [ -n "$f" ] || { echo "stub: no proof of this input" >&2; exit 1; }; cp "$STUB_DATA/$f" "${o[--out]}" ;;
  *) exit 2 ;;
esac
S
  chmod +x "$W/hzengine"; E=$W/hzengine; K=$W/keys; mkdir -p "$K"
  # the stub's key dir: only image.json is read by the follower (the image the keys prove): data/image.json, the real
  # key dir's (keys-hdr29), whose id must be the base's record
  cp "$HERE/data/image.json" "$K/image.json"
  [ "$(python3 -c 'import json,sys,hashlib; j=json.load(open(sys.argv[1])); print(hashlib.sha256(bytes.fromhex(j["exe"] + j["vm"])).hexdigest())' "$K/image.json")" = "$(cat "$DATA/image_id")" ] \
    || { echo "data/image.json is not the image of $DATA (its image_id): re-make data/ (SAVE_RUNS)"; exit 1; }
  export STUB_DATA=$HERE/data
else
  E=$MODE; K=$3
fi
export HEADERS_DIR=$W/d HZENGINE=$E HDR_KEYS=$K VERIFY=$V HDRTOOL="python3 -I $REPO/engine/zapps/headers/hdrtool.py"
export HDR_IMAGE; HDR_IMAGE=$(cat "$DATA/image_id"); export HDR_VK=$DATA/vk.bin HDR_VK_PIN; HDR_VK_PIN=$(cat "$DATA/vk.sha256")
export BITCOIN_CLI=$HERE/fake-bitcoin-cli PUBLISH=$W/www/ FAKE_HEADERS=$HERE/headers_975278_975315.txt
mkdir -p "$W/www"
fails=0
t () { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1 (got '$3', want '$2')"; fails=$((fails + 1)); fi; }
B=975278; BX=00000000000000000001d951592f7a06f0d24697e4f9c362ae173fced55583e3
save () { [ -n "${SAVE_RUNS:-}" ] || return 0; mkdir -p "$SAVE_RUNS"; cp "$W/www/$1" "$SAVE_RUNS/"; cp "$K/image.json" "$SAVE_RUNS/"; echo "$2 $1" >> "$SAVE_RUNS/runs.tsv"; }
insha () { sha256sum "$1" | cut -c1-64; }

FAKE_TIP=975300 "$F" --set-base "$DATA/proof.hze" $B 00000000000000000000000000000000000000000000000000000000000000ff >/dev/null 2>&1
t "a base under the wrong hash is refused" 1 $?
head -c 1000 /dev/urandom > "$W/junk.rcpt"
FAKE_TIP=975300 "$F" --set-base "$W/junk.rcpt" $B $BX >/dev/null 2>&1
t "a base that is not an engine proof file is refused" 1 $?
FAKE_TIP=975300 "$F" --set-base "$DATA/proof.hze" $B $BX > "$W/0.log" 2>&1
t "the base installs" 0 $?

S0=$(date +%s)
FAKE_TIP=975300 "$F" > "$W/1.log" 2>&1; t "first run publishes" 0 $?
echo "     (run 975279..975300: $(( $(date +%s) - S0 )) s; $(grep -o 'proved and verified.*' "$W/1.log"))"
t "published runs" '["base_0_975278.hze", "run_975279_975300.hze"]' "$(python3 -c "import json;print(json.dumps(json.load(open('$W/www/runs.json'))['runs']))")"
t "runs.json names the image and the key's pin" "$HDR_IMAGE $HDR_VK_PIN key.bin HZE1" "$(python3 -c "import json;d=json.load(open('$W/www/runs.json'));print(d['image'],d['key_sha256'],d['key'],d['format'])")"
t "the published key file is the pinned key" "$HDR_VK_PIN" "$(insha "$W/www/key.bin")"
X300=$("$HERE/fake-bitcoin-cli" getblockhash 975300)
# a reader who rebuilt the image and says so (--own-image) gets the tip's verdict
"$V" --image "$HDR_IMAGE" --vk "$W/www/key.bin" --vk-sha256 "$HDR_VK_PIN" --own-image --expect 975300:$X300@975300 "$W/www/base_0_975278.hze" "$W/www/run_975279_975300.hze" \
  | grep -qE '^SWIFTSYNC_VERIFY_(OK|CURRENT): header chain from genesis to 975300 '
t "the published pair verifies to the tip 975300 (a reader's own call, --own-image)" 0 $?
# ... and so does one who only names it, or names nothing: the fixtures' image is the published headers image
# (01.12.2026), never capped, its key built into the reader
named=$("$V" --image "$HDR_IMAGE" --vk "$W/www/key.bin" --vk-sha256 "$HDR_VK_PIN" --expect 975300:$X300@975300 "$W/www/base_0_975278.hze" "$W/www/run_975279_975300.hze"); rc=$?
t "the same call without --own-image is CURRENT, exit 0, the image named published (a reader's own call)" "0 1" "$rc $(grep -c 'is the published one, built into this checker' <<< "$named")"
plain=$("$V" --expect 975300:$X300@975300 "$W/www/base_0_975278.hze" "$W/www/run_975279_975300.hze"); rc=$?
t "the same with no --image or key (the published image, its key built in): CURRENT, exit 0" "0 1" "$rc $(grep -cE '^SWIFTSYNC_VERIFY_CURRENT: header chain from genesis to 975300 ' <<< "$plain")"
# a bare h:hash names a block of the reader's chain, not its tip height (29.11.2026): never CURRENT, TIP UNCHECKED
bare=$("$V" --image "$HDR_IMAGE" --vk "$W/www/key.bin" --vk-sha256 "$HDR_VK_PIN" --own-image --expect 975300:$X300 "$W/www/base_0_975278.hze" "$W/www/run_975279_975300.hze"); rc=$?
t "a bare --expect 975300:hash is TIP UNCHECKED, exit 4 (a reader's own call)" "4 1" "$rc $(grep -cE '^SWIFTSYNC_VERIFY_TIP_UNCHECKED: header chain from genesis to 975300 ' <<< "$bare")"
[ "$MODE" = --fixtures ] || save run_975279_975300.hze "$(python3 -I "$REPO/engine/zapps/headers/hdrtool.py" stream-after "$DATA/proof.hze" <(awk '$1 > 975278 && $1 <= 975300' "$FAKE_HEADERS") "$W/s300.bin" >/dev/null && insha "$W/s300.bin")"

FAKE_TIP=975300 "$F" > "$W/2.log" 2>&1; t "same tip: exit 0" 0 $?
t "same tip: nothing proved" 1 "$(grep -c 'unchanged' "$W/2.log")"

S0=$(date +%s)
FAKE_TIP=975315 "$F" > "$W/3.log" 2>&1; t "moved tip publishes" 0 $?
echo "     (run 975279..975315: $(( $(date +%s) - S0 )) s; $(grep -o 'proved and verified.*' "$W/3.log"))"
t "the old run is gone, the new one is in" "base_0_975278.hze key.bin run_975279_975315.hze runs.json" "$(ls "$W/www" | tr '\n' ' ' | sed 's/ $//')"
t "runs.json tip" 975315 "$(python3 -c "import json;print(json.load(open('$W/www/runs.json'))['tip'])")"
[ "$MODE" = --fixtures ] || save run_975279_975315.hze "$(python3 -I "$REPO/engine/zapps/headers/hdrtool.py" stream-after "$DATA/proof.hze" <(awk '$1 > 975278' "$FAKE_HEADERS") "$W/s315.bin" >/dev/null && insha "$W/s315.bin")"

# the node's tip moves while the run is proved: the run is BEHIND and is still published, said so (exit 0, the next run proves
# to the new tip; 29.11.2026: the claim carries the node's tip height, read again when the run is verified)
before=$(sha256sum "$W/www/runs.json")
FAKE_TIP=975300 FAKE_TIP_MOVES=$W/moves:975315 "$F" > "$W/5.log" 2>&1
t "a tip that moved during the run: exit 0" 0 $?
t "  and says so" 1 "$(grep -c 'moved from 975300 to 975315 while the run was proved: published to 975300 (BEHIND 15)' "$W/5.log")"
t "  and publishes the run to 975300 (an exact proof of the node's chain, BEHIND 15)" 1 "$([ "$before" != "$(sha256sum "$W/www/runs.json")" ] && grep -q 975300 "$W/www/runs.json" && echo 1)"

# Fable f2 #4: the node reorgs the run's tip block away while the run is proved. The follower read 975315's hash before
# proving; the check after proving must read it again and refuse (it used to verify against the old hash and publish)
before=$(sha256sum "$W/www/runs.json")
FAKE_TIP=975315 FAKE_REORG_AT=$W/reorged:975315:00000000000000000000000000000000000000000000000000000000000000ee "$F" > "$W/5r.log" 2>&1
t "a reorg of the run's tip block during the run is not published (Fable f2 #4)" 1 $?
t "  and names it" 1 "$(grep -c 'REORG: the node.s block 975315 is now 0*ee, not ' "$W/5r.log")"
t "  and leaves the published folder alone" "$before" "$(sha256sum "$W/www/runs.json")"
t "  (the fake node did reorg: the follower read 975315 before the run)" yes "$([ -e "$W/reorged" ] && echo yes)"

before=$(sha256sum "$W/www/runs.json")
FAKE_TIP=975315 FAKE_HASH_AT=$B:00000000000000000000000000000000000000000000000000000000000000ee "$F" > "$W/4.log" 2>&1
t "a reorg below the base is refused" 1 $?
t "  and names it" 1 "$(grep -c 'no longer on the node' "$W/4.log")"
t "  and leaves the published folder alone" "$before" "$(sha256sum "$W/www/runs.json")"

# a prover that "proves" by packing the base as the run: a real proof, of the wrong statement
printf '#!/bin/bash\n[ "$1" = pack ] || exit 0\nwhile [ $# -gt 0 ]; do [ "$1" = --out ] && cp "%s" "$2"; shift; done\n' "$DATA/proof.hze" > "$W/lying-engine"; chmod +x "$W/lying-engine"
HZENGINE=$W/lying-engine FAKE_TIP=975310 "$F" > "$W/6.log" 2>&1
t "a run that does not verify is not published" 1 $?
t "  and names it" 1 "$(grep -c 'does not verify' "$W/6.log")"
t "  and leaves the published folder alone" "$before" "$(sha256sum "$W/www/runs.json")"

mkdir -p "$W/other"; echo '{"exe": "00", "vm": "11"}' > "$W/other/image.json"
HDR_KEYS=$W/other FAKE_TIP=975310 "$F" > "$W/7.log" 2>&1
t "a key dir of another image is refused" "1 1" "$? $(grep -c 'proves image' "$W/7.log")"
cp "$DATA/vk.bin" "$W/vk2.bin"; printf '\x00' >> "$W/vk2.bin"
HDR_VK=$W/vk2.bin FAKE_TIP=975310 "$F" > "$W/8.log" 2>&1
t "a key file that is not the pinned one is refused" "1 1" "$? $(grep -c 'is not the pinned key' "$W/8.log")"
t "  and the published folder is untouched" "$before" "$(sha256sum "$W/www/runs.json")"

# --set-base: a copy that fails is an error, never "installed" with a stale base.hze.new left by an earlier attempt (the
# old `cp && printf` went on to rename the stale file into place under set -e: Fable f2, notes)
mkdir -p "$W/shim"; printf '#!/bin/bash\ncase "$*" in *base.hze.new*) echo "cp: write error: No space left on device" >&2; exit 1;; esac\nexec /usr/bin/cp "$@"\n' > "$W/shim/cp"; chmod +x "$W/shim/cp"
bsum=$(sha256sum < "$W/d/base.hze"); msum=$(sha256sum < "$W/d/base.meta")
echo stale > "$W/d/base.hze.new"; echo "1 stale" > "$W/d/base.meta.new"
PATH=$W/shim:$PATH FAKE_TIP=975315 "$F" --set-base "$DATA/proof.hze" $B $BX > "$W/9.log" 2>&1
t "--set-base whose copy fails is refused" "1 1" "$? $(grep -c 'ERROR: cp ' "$W/9.log")"
t "  and the installed base and meta are untouched" "$bsum $msum" "$(sha256sum < "$W/d/base.hze") $(sha256sum < "$W/d/base.meta")"

[ "$fails" -eq 0 ] && echo HEADERS_FOLLOW_TESTS_OK || { echo "HEADERS_FOLLOW_TESTS_FAILED ($fails)"; exit 1; }
