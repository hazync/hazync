#!/bin/bash
# hazync-check-utreexo-follow on every path, with a stub node and a stub zyncapp (seconds, no block files):
#   test_check.sh                      the check's verdicts (0 holds, 1 failing, 2 could not check)
#   test_check.sh --control            the same check with its stall comparison removed: the stalled case must be MISSED
#                                      (exit 0), which shows the stall case below can tell a check that has the guard
#                                      from one that has not
#   test_check.sh --control-core-age   the age from latest.json alone (round 1): the idle-spine case must page
#   test_check.sh --control-state      the time behind recomputed every run (before Fable f2 #7): a dead follower while
#                                      the core proof keeps moving must be MISSED (exit 0)
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); C=$HERE/../hazync-check-utreexo-follow.sh
W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
mkdir -p "$W/d/pub" "$W/bin"
# control <name> <text in the check> <its replacement>
control () {
  python3 - "$C" "$W/check" "$2" "$3" <<'PY'
import sys
s = open(sys.argv[1]).read()
assert s.count(sys.argv[3]) == 1, sys.argv[3]
open(sys.argv[2], 'w').write(s.replace(sys.argv[3], sys.argv[4]))
PY
  chmod +x "$W/check"; C=$W/check; CONTROL=$1
}
case "${1:-}" in
  # control: the age from latest.json alone (round 1): the idle-spine case must page (a false alarm)
  --control-core-age) control core-age 'cm=$(stat -c %Y "$CORE" 2>/dev/null) && [ "$cm" -gt "$since" ] && since=$cm' ':' ;;
  --control) control stall 'if [ "$h" -lt "$target" ] && [ "$age" -gt "$STALL_SECS" ]; then' 'if false; then' ;;
  --control-state) control state 'if [ "${sh:-}" != "$h" ] || ! [[ "${since:-}" =~ ^[0-9]+$ ]]; then' 'if true; then' ;;
esac
printf '#!/bin/bash\n[ -n "${STUB_RPC_FAIL:-}" ] && exit 28\n[ "$1" = getblockcount ] && echo "$STUB_TIP"\n' > "$W/bin/cli"
printf '#!/bin/bash\n[ -n "${STUB_CORE_FAIL:-}" ] && exit 1\necho "CORE height=$STUB_T tip=%s image=%s"\n' "$(printf 'a%.0s' $(seq 64))" "$(printf '0%.0s' $(seq 64))" > "$W/bin/zyncapp"
chmod +x "$W/bin"/*
printf 'HZE1\001\000\000\000xjournal' > "$W/core.hze"   # an engine proof file (the stub core-info reads no journal)
touch -d "@$(( $(date +%s) - 86400 ))" "$W/core.hze"   # the core proof last moved a day ago
ST=$W/state/utreexo-follow.behind; mkdir -p "$W/state"
export UTREEXO_DIR=$W/d ZYNCAPP=$W/bin/zyncapp CORE=$W/core.hze BITCOIN_CLI=$W/bin/cli MARGIN=6 UTREEXO_STALL_SECS=3600 \
       FOREST_HEAP_WARN_BYTES=1000 STUB_TIP=1000 STUB_T=500 UTREEXO_CHECK_STATE=$ST
fails=0
t () { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1 (got '$3', want '$2')"; fails=$((fails + 1)); fi; }
pub () { echo "{\"height\": $1}" > "$W/d/pub/latest.json"; touch -d "@$(( $(date +%s) - $2 ))" "$W/d/pub/latest.json"; }
run () { "$C" > "$W/out" 2>&1; echo $?; }
# new: a case the check has not seen before (no time behind kept); aged <s>: the kept time behind is <s> seconds older
# (time passing between two runs of the check, without waiting for it)
new () { rm -f "$ST"; }
aged () { local a='' b=''; [ -s "$ST" ] && read -r a b < "$ST"; [[ "$b" =~ ^[0-9]+$ ]] && echo "$a $((b - $1))" > "$ST"; return 0; }
# a dead follower while the spine keeps moving: published 400 two hours ago, the core proof moved a minute ago when the
# check first sees it, and moves again after two more hours in which nothing was published
dead_follower () { new; pub 400 7200; touch "$W/core.hze"; run > /dev/null; aged 7200; touch "$W/core.hze"; run; }

case "${CONTROL:-}" in
  core-age)
    pub 400 7200; touch "$W/core.hze"
    t "control: the check measuring from latest.json alone pages on the first advance after an idle spine" 1 "$(run)" ;;
  stall)
    pub 400 7200
    t "control: the check WITHOUT its stall comparison misses a stall (published 400 of 500, 2 h old)" 0 "$(run)" ;;
  state)
    t "control: the check recomputing the time behind every run misses a dead follower while the spine moves" 0 "$(dead_follower)" ;;
esac
if [ -n "${CONTROL:-}" ]; then
  [ "$fails" -eq 0 ] && echo UTREEXO_CHECK_CONTROL_OK || { echo "UTREEXO_CHECK_CONTROL_FAILED"; exit 1; }
  exit 0
fi

t "nothing published is failing" 1 "$(run)"
pub 500 7200; t "caught up with the core proof (500), however old latest.json is" 0 "$(run)"
t "  and keeps no time behind" no "$([ -e "$ST" ] && echo yes || echo no)"
new; pub 400 60;   t "behind (400 of 500) but published a minute ago" 0 "$(run)"
new; pub 400 7200; t "behind (400 of 500) and 2 h old: STALLED" 1 "$(run)"
t "  says so" 1 "$(grep -c 'STALLED: published block 400, the follower should be at 500' "$W/out")"
# an idle spine: caught up for 2 h (the core proof at 400), then the core proof moves (its receipt is new): not a stall
# yet (round 2 #3)
new; pub 400 7200; t "  (caught up while the core proof is at 400)" 0 "$(STUB_T=400 run)"
touch "$W/core.hze"; t "behind and 2 h since the last publish, but the core proof moved a minute ago: no alarm" 0 "$(run)"
aged 7200; t "  and 2 h later, nothing published: STALLED" 1 "$(run)"
# Fable f2 #7: the core proof moving more often than UTREEXO_STALL_SECS used to restart the age every run
t "a dead follower while the core proof keeps moving: STALLED (Fable f2 #7)" 1 "$(dead_follower)"
t "  says so" 1 "$(grep -c 'STALLED: published block 400, .*since it was first seen behind at that block' "$W/out")"
pub 450 60; t "  a publish (the follower moved, still behind) starts the time behind again" 0 "$(run)"
t "  kept for the new block" "450" "$(cut -d' ' -f1 "$ST")"
touch -d "@$(( $(date +%s) - 86400 ))" "$W/core.hze"
new; pub 400 7200
t "the margin bounds the target (tip 503 - 6 = 497 > 400): still stalled" 1 "$(STUB_TIP=503 run)"
pub 497 7200; t "at tip - margin (497 of tip 503) is caught up" 0 "$(STUB_TIP=503 run)"
new; pub 400 7200
t "a node RPC failure: could not check" 2 "$(STUB_RPC_FAIL=1 run)"
t "a core-info failure: could not check" 2 "$(STUB_CORE_FAIL=1 run)"
t "a state file that cannot be written: could not check" 2 "$(UTREEXO_CHECK_STATE=$W/no-such-dir/x run)"
echo '{"height": "x"}' > "$W/d/pub/latest.json"; t "an unreadable latest.json: could not check" 2 "$(run)"
pub 500 60
echo "999 500" > "$W/d/forest-heap"; t "the forest heap below FOREST_HEAP_WARN_BYTES" 0 "$(run)"
echo "1001 500" > "$W/d/forest-heap"; t "the forest heap above FOREST_HEAP_WARN_BYTES is failing" 1 "$(run)"
t "  says so" 1 "$(grep -c 'FOREST HEAP: 1001 bytes at block 500' "$W/out")"
[ "$fails" -eq 0 ] && echo UTREEXO_CHECK_OK || { echo "UTREEXO_CHECK_FAILED ($fails)"; exit 1; }
