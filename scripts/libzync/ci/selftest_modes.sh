#!/bin/bash
# libzync CI (hazync#793): the self-test modes 8 (Core's lock check), 9 (the merkle root), 10 (Core's vectors) and, on
# signet, 16 (the block-solution check alone) exist only in the self-test images (guest feature selftest,
# reproduce/engine-ids.sh core-selftest, core-signet-selftest). The RELEASE core and core-signet images must refuse each
# with the guest's own refusal ("mode N is not available"), so they commit only tagged journals; the self-test images,
# the controls, must run each and get the known answers. Executed on the engine (`hzengine serve` through the product
# host), nothing proved.
# usage: selftest_modes.sh <host> <hzengine> <core image keys dir> <core-selftest keys dir> <core_vectors_base.json> <out dir>
#                          <signet host> <core-signet keys dir> <core-signet-selftest keys dir> <signet block json>
. "$(dirname "$0")/lib.sh"
H=$(readlink -f "${1:?mainnet host}")
E=$(readlink -f "${2:?hzengine}")
REL=$(readlink -f "${3:?core image keys dir}")
ST=$(readlink -f "${4:?core-selftest keys dir}")
CVB=$(readlink -f "${5:?base vectors}")
O=${6:?out dir}; mkdir -p "$O"; O=$(readlink -f "$O")
HS=$(readlink -f "${7:?signet host}")
SREL=$(readlink -f "${8:?core-signet keys dir}")
SST=$(readlink -f "${9:?core-signet-selftest keys dir}")
SBLK=$(readlink -f "${10:?signet block json}")
for v in $(compgen -e | grep '^HAZYNC_'); do unset "$v"; done
for x in "$H" "$E" "$HS"; do [ -x "$x" ] || { echo "selftest_modes.sh: $x is not an executable"; exit 1; }; done
for f in "$REL/image.json" "$ST/image.json" "$SREL/image.json" "$SST/image.json" "$CVB" "$SBLK"; do
  [ -s "$f" ] || { echo "selftest_modes.sh: $f is missing or empty"; exit 1; }; done
id() { python3 -c "import json,hashlib,sys;i=json.load(open(sys.argv[1]));print(hashlib.sha256(bytes.fromhex(i['exe']+i['vm'])).hexdigest())" "$1/image.json"; }

step "0. the two images"
[ ! -e "$REL/SELFTEST" ] && [ ! -e "$REL/BENCH_NOVERIFY" ] && pass "release core image $(id "$REL")" || fail "$REL is not a release image (SELFTEST or BENCH_NOVERIFY marker)"
[ -e "$ST/SELFTEST" ] && [ ! -e "$ST/BENCH_NOVERIFY" ] && pass "self-test image $(id "$ST")" || fail "$ST is not the self-test image (no SELFTEST marker)"
[ "$(id "$REL")" != "$(id "$ST")" ] && pass "the images differ" || fail "the release and self-test images have one id"
[ ! -e "$SREL/SELFTEST" ] && [ ! -e "$SREL/BENCH_NOVERIFY" ] && pass "release core-signet image $(id "$SREL")" || fail "$SREL is not a release image"
[ -e "$SST/SELFTEST" ] && [ ! -e "$SST/BENCH_NOVERIFY" ] && pass "signet self-test image $(id "$SST")" || fail "$SST is not the signet self-test image"
python3 -c "import json,sys; json.dump(json.load(open(sys.argv[1]))[:40], open(sys.argv[2], 'w'))" "$CVB" "$O/cases40.json"

# run <image keys> <name> <host args...>: one host command on that image, its output (and exit code) in $O/<name>.log
# (HOST=<another host> for the signet runs)
run() { local k=$1 n=$2; shift 2
  (cd "$O" && HAZYNC_ENGINE=$E HAZYNC_ENGINE_KEYS=$k HAZYNC_ENGINE_WORK=$O/w_$n HAZYNC_CV_WORK=$O/cv_$n "${HOST:-$H}" "$@") > "$O/$n.log" 2>&1
  echo "EXIT $?" >> "$O/$n.log"; rm -rf "$O/w_$n" "$O/cv_$n"; }

step "1. the release image refuses modes 8, 9 and 10"
HAZYNC_LOCK_SEQ=0 run "$REL" rel_locks test-locks
want "$O/rel_locks.log" "mode 8 is not available" "release: mode 8 (test-locks) refused by the guest"
none "$O/rel_locks.log" "LOCKS rc=" "release: mode 8 committed nothing"
run "$REL" rel_merkle test-merkle
want "$O/rel_merkle.log" "mode 9 is not available" "release: mode 9 (test-merkle) refused by the guest"
none "$O/rel_merkle.log" "mutated=" "release: mode 9 committed nothing"
run "$REL" rel_vectors core-vectors "$O/cases40.json" 500 --sig forged
want "$O/rel_vectors.log" "mode 10 is not available" "release: mode 10 (core-vectors) refused by the guest"
want "$O/rel_vectors.log" "EXIT 2" "release: core-vectors stops (exit 2) instead of counting refusals as rejections"
none "$O/rel_vectors.log" "CORE_VECTORS" "release: no vector total reported"

step "2. control: the self-test image runs them"
HAZYNC_LOCK_SEQ=0 run "$ST" st_locks test-locks
want "$O/st_locks.log" "LOCKS rc=1 (VALID)" "self-test: mode 8 answers (a final input: VALID)"
HAZYNC_LOCK_SEQ=200 HAZYNC_LOCK_COINH=700000 HAZYNC_LOCK_SPENDH=700100 run "$ST" st_locks2 test-locks
want "$O/st_locks2.log" "LOCKS rc=-41" "self-test: mode 8 answers (a 200-block lock after 100 blocks: height-lock unmet)"
run "$ST" st_merkle test-merkle
want "$O/st_merkle.log" "mutated [A,B,C,C] : merkle" "self-test: mode 9 answers"
want "$O/st_merkle.log" "mutated=1" "self-test: mode 9 flags the CVE-2012-2459 duplicate"
want "$O/st_merkle.log" "SAME root (CVE collision): true" "self-test: mode 9 the colliding roots"
run "$ST" st_vectors core-vectors "$O/cases40.json" 500
want "$O/st_vectors.log" ", 0 differ, of 40 " "self-test: mode 10 runs Core's vectors (40 base cases, libsecp)"
run "$ST" st_vectors_f core-vectors "$O/cases40.json" 500 --sig forged
want "$O/st_vectors_f.log" ", 0 differ, of 40 " "self-test: mode 10 batched path (forged hints, 40 base cases)"

step "3. signet: the release core-signet image refuses mode 16; the signet self-test image runs it"
HOST=$HS run "$SREL" rel_signet signet-check-test "$SBLK"
want "$O/rel_signet.log" "mode 16 is not available" "release core-signet: mode 16 (signet-check-test) refused by the guest"
none "$O/rel_signet.log" "SIGNET_CHECK_" "release core-signet: mode 16 committed nothing"
HOST=$HS run "$SST" st_signet signet-check-test "$SBLK"
want "$O/st_signet.log" "real block -> 1" "signet self-test: the real block's solution passes"
want "$O/st_signet.log" "one txid changed -> 0" "signet self-test: one changed txid fails it"
want "$O/st_signet.log" "SIGNET_CHECK_OK" "signet self-test: mode 16 answers"
finish "selftest modes"
