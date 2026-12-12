#!/bin/bash
# zync-serve with the engine chain's proof (ROADMAP 3.4), on the engine chain's real history, trie and proof of mainnet
# 1..200 (tests/data/engine200; the trie: zapps/statement/vectors/engine_200.trie). The service verifies the proof under
# the pinned key at start and refuses a history, trie or proof that is not the proven chain at its tip; then serves
# /proof and /key beside the facts, and a fact it serves is checked by swiftsync-verify against the proof it serves.
#   test_serve.sh <dir with swiftsync-verify and zync-serve>      (from the repo root; e.g. swiftsync-verify/target/release)
# Controls: an unpinned or wrongly pinned key, a proof of another image, a flipped proof, a history whose tip block is
# not the proof's, a trie that is not the proven one: each must refuse to start (exit 1, nothing listening).
cd "$(dirname "$0")/.." || exit 1
B=$1; V=$B/swiftsync-verify; Z=$B/zync-serve
D=swiftsync-verify/tests/data/engine200; TRIE=zapps/statement/vectors/engine_200.trie
ID=$(cat $D/image_id); PIN=$(cat $D/vk.sha256)
W=$(mktemp -d); pid=; trap '[ -n "$pid" ] && kill $pid 2>/dev/null; rm -rf "$W"' EXIT
fails=0
t () { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1 (got '$3', want '$2')"; fails=$((fails + 1)); fi; }
PORT=$((20000 + RANDOM % 20000))
K=(--proof "$D/proof.hze" --image "$ID" --vk "$D/vk.bin" --vk-sha256 "$PIN")
# start <log> <args...>: zync-serve in the background; prints "up" once it listens, or its exit code if it stopped
start () { local log=$1; shift; "$Z" "$@" > "$log" 2>&1 & pid=$!
  for _ in $(seq 1 100); do
    if ! kill -0 $pid 2>/dev/null; then wait $pid; echo "exit $?"; pid=; return; fi
    grep -q "listening on" "$log" && { echo up; return; }
    sleep 0.1
  done; echo timeout; }
stop () { [ -n "$pid" ] && { kill $pid 2>/dev/null; wait $pid 2>/dev/null; }; pid=; }
get () { curl -sf --max-time 10 "http://127.0.0.1:$PORT$1"; }

t "serves the history with the engine proof of its tip" up "$(start "$W/ok.log" $D/history.bin 127.0.0.1:$PORT $TRIE "${K[@]}")"
grep -o "serving the engine proof.*" "$W/ok.log"
t "  /proof is the proof file, byte for byte" "$(sha256sum < $D/proof.hze)" "$(get /proof | sha256sum)"
t "  /key is the key file, byte for byte" "$(sha256sum < $D/vk.bin)" "$(get /key | sha256sum)"
t "  /tip names the tip, the image, the key's pin and the proof's sha256" "200 $ID $PIN $(sha256sum $D/proof.hze | cut -c1-64)" \
  "$(get /tip | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["tip"], d["image"], d["key_sha256"], d["proof_sha256"])')"
get /proof > "$W/proof.hze"; get /coin/200/8 > "$W/coin8.json"; get "/trie/balance/$(python3 -c 'import json;print(json.load(open("'$D'/trie_balance_hal.json"))["script_pubkey"])' 2>/dev/null)" > "$W/bal.json"
t "  a served coin fact is zync-path's" "$(python3 -c 'import json,sys; print(json.dumps(json.load(open(sys.argv[1])), sort_keys=True))' $D/coin_spent_8.json)" \
  "$(python3 -c 'import json,sys; print(json.dumps(json.load(open(sys.argv[1])), sort_keys=True))' "$W/coin8.json")"
"$V" --image "$ID" --vk $D/vk.bin --vk-sha256 "$PIN" --expect 200:000000008f1a7008320c16b8402b7f11e82951f44ca2663caf6860ab2eeef320 --coin "$W/coin8.json" "$W/proof.hze" > "$W/v.log" 2>&1
t "  and checks against the served proof under the pinned key (a valid chain: DEMO, below the minimum work: the fact NOT CURRENT, held at 200)" "2 1" "$? $(grep -c '\[NOT CURRENT: holds at block 200\] --coin' "$W/v.log")"
stop

ctl () { local what=$1 want=$2; shift 2
  t "$what" "exit 1 1" "$(start "$W/c.log" "$@") $(grep -c "$want" "$W/c.log")"; stop; }
ctl "a key file that is not the pin's: refused" "not the pin\|does not hash\|pin" $D/history.bin 127.0.0.1:$PORT --proof $D/proof.hze --image "$ID" --vk $D/vk.bin --vk-sha256 "$(printf '00%.0s' $(seq 32))"
ctl "--proof without the key: refused" "go together" $D/history.bin 127.0.0.1:$PORT --proof $D/proof.hze --image "$ID"
ctl "a proof of another image (the headers zAPP's): refused" "does not verify" $D/history.bin 127.0.0.1:$PORT --proof zapps/headers/tests/data/engine4031/proof.hze --image "$ID" --vk $D/vk.bin --vk-sha256 "$PIN"
ctl "a flipped proof: refused" "does not verify" $D/history.bin 127.0.0.1:$PORT --proof swiftsync-verify/vectors/mainnet_1_200_engine_proof_flipped.hze --image "$ID" --vk $D/vk.bin --vk-sha256 "$PIN"
# the history with block 200's hash changed (one byte of its record): the proof's tip is not this history's
python3 - $D/history.bin "$W/hist_bad.bin" <<'PY'
import sys
b = bytearray(open(sys.argv[1], 'rb').read())
h = bytes.fromhex('000000008f1a7008320c16b8402b7f11e82951f44ca2663caf6860ab2eeef320')[::-1]
i = b.rfind(h); assert i > 0; b[i + 5] ^= 1
open(sys.argv[2], 'wb').write(b)
PY
ctl "a history whose tip block is not the proof's: refused" "tip hash is not the history" "$W/hist_bad.bin" 127.0.0.1:$PORT "${K[@]}"
# a trie snapshot with one byte changed (if it still parses, its root is not the proven root)
python3 -c 'import sys; b=bytearray(open(sys.argv[1],"rb").read()); b[-40]^=1; open(sys.argv[2],"wb").write(b)' $TRIE "$W/bad.trie"
r=$(start "$W/c.log" $D/history.bin 127.0.0.1:$PORT "$W/bad.trie" "${K[@]}"); stop
t "a trie that is not the proven one: refused" "refused 1" "$([ "$r" != up ] && echo refused) $(grep -c 'not a trie snapshot\|not the proven trie root' "$W/c.log")"
# control of the controls: without --proof the bad history is served (only the proof check refuses it).
# A fresh port: $PORT held the ok instance, which served requests, so it lingers in TIME_WAIT; this control is the
# only later check that actually binds (the refusals exit before binding), so it must not race that reservation.
t "control: without --proof the same bad history starts (the refusal above is the proof check's)" up "$(start "$W/c.log" "$W/hist_bad.bin" 127.0.0.1:$((PORT + 1)))"; stop

[ "$fails" = 0 ] && echo ZYNC_SERVE_PROOF_TESTS_OK || { echo "ZYNC_SERVE_PROOF_TESTS_FAILED ($fails)"; exit 1; }
