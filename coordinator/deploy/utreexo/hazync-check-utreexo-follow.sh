#!/usr/bin/env bash
# Integrity check: the utreexo follower (hazync-utreexo-follow, README.md here) keeps up, and its forest stays below
# the memory it is allowed. Installed as /usr/local/sbin/hazync-check-utreexo-follow, run through hazync-run-check.
#
# WHY. The follower is a oneshot on a timer: a run that fails pages through OnFailure=, but a follower that stops being
# RUN (a disabled timer, a run that hangs until its timeout every time, a lock never released) or that keeps "doing
# nothing" while it should step, pages nobody. This compares what was published with what the follower should have
# reached: H = min(node tip - MARGIN, the core proof's height). A published H below that, last written more than
# UTREEXO_STALL_SECS, is a stall. While the core proof does not move, H = T does not either and nothing is wrong.
# The time behind is kept in a state file ($STATE: "<published H> <since>"), started the first time this check sees the
# published H below the target and kept while H does not move: a later move of the core proof does not restart it (it
# did when the age was recomputed from the core proof's mtime each run, so a dead follower read "ok" for as long as the
# spine kept moving: Fable f2 #7). It starts at the later of the last publish and the core proof's last move (after an
# idle spine the first advance is not hours of stall, review round 2 #3), and goes when H reaches the target or moves.
# Second, the forest's heap at the last step ($D/forest-heap, written by the follower) above FOREST_HEAP_WARN_BYTES:
# the forest grows with the proven height and would hit the unit's MemoryMax hours into a proof (UTREEXO_ZAPP.md
# §10.5.1); this says so while there is time to raise it (a repo change: the unit carries MemoryMax).
#
# EXIT CODES (the integrity-check contract): 0 holds, 1 failing, 2 could not check (says nothing either way).
set -uo pipefail

D=${UTREEXO_DIR:-/var/lib/hazync-utreexo}
ZYNCAPP=${ZYNCAPP:-/opt/hazync-utreexo/bin/zyncapp}
CORE=${CORE:-/var/lib/hazync-lz/spine/spine.bin}
BITCOIN_CLI=${BITCOIN_CLI:-bitcoin-cli -conf=/etc/bitcoin/bitcoin.conf -datadir=/var/lib/bitcoind}
MARGIN=${MARGIN:-6}
# a CPU step of MAX_STEP blocks can take hours; at the tip a step is a few blocks
STALL_SECS=${UTREEXO_STALL_SECS:-21600}
HEAP_WARN=${FOREST_HEAP_WARN_BYTES:-12884901888}
# the unit's StateDirectory (hazync-checks)
STATE=${UTREEXO_CHECK_STATE:-/var/lib/hazync-checks/utreexo-follow.behind}

say() { echo "[utreexo] $*"; }
J=$D/pub/latest.json

heap_bad=0
if [ -s "$D/forest-heap" ]; then
    read -r heap at < "$D/forest-heap"
    if [[ "${heap:-}" =~ ^[0-9]+$ ]] && [ "$heap" -gt "$HEAP_WARN" ]; then
        say "FOREST HEAP: $heap bytes at block ${at:-?}, above FOREST_HEAP_WARN_BYTES $HEAP_WARN: raise the unit's MemoryMax (a repo change) before the forest reaches it"
        heap_bad=1
    fi
fi

if [ ! -s "$J" ]; then
    say "NOTHING PUBLISHED: $J is missing or empty (the follower has not published a proof)"
    exit 1
fi
h=$(python3 -c 'import json,sys; print(int(json.load(open(sys.argv[1]))["height"]))' "$J" 2>/dev/null) \
    || { say "cannot check: $J does not parse"; exit 2; }
nt=$($BITCOIN_CLI getblockcount </dev/null 2>/dev/null) || { say "cannot check: the node did not answer getblockcount"; exit 2; }
[[ "$nt" =~ ^[0-9]+$ ]] || { say "cannot check: getblockcount gave '$nt'"; exit 2; }
# the core proof is an engine proof file (HZE1): zyncapp core-info reads its journal (bytes only: a height to compare)
CJ=$(mktemp); trap 'rm -f "$CJ"' EXIT
python3 -c 'import sys,struct; b=open(sys.argv[1],"rb").read(); n=struct.unpack("<I",b[4:8])[0]; assert b[:4]==b"HZE1" and 0<n<=len(b)-8; open(sys.argv[2],"wb").write(b[8+n:])' "$CORE" "$CJ" 2>/dev/null \
    || { say "cannot check: $CORE is not an engine proof file (HZE1)"; exit 2; }
t=$("$ZYNCAPP" core-info "$CJ" 2>/dev/null | sed -n 's/^CORE height=\([0-9]*\) .*/\1/p')
[[ "$t" =~ ^[0-9]+$ ]] || { say "cannot check: core-info $CORE gave no height"; exit 2; }
target=$(( nt - MARGIN < t ? nt - MARGIN : t ))

# how long the published H has been below the target (the state file, above)
now=$(date +%s)
if [ "$h" -ge "$target" ]; then
    rm -f "$STATE" || { say "cannot check: cannot remove $STATE"; exit 2; }
    age=$(( now - $(stat -c %Y "$J") ))
else
    sh='' since=''
    [ -s "$STATE" ] && read -r sh since < "$STATE"
    if [ "${sh:-}" != "$h" ] || ! [[ "${since:-}" =~ ^[0-9]+$ ]]; then
        # first seen behind at this H: from the LATER of the last publish and the core receipt's last change (while the
        # core proof does not move, H = T does not either, so after an idle spine the first advance must not read as
        # hours of stall: review round 2 #3)
        since=$(stat -c %Y "$J")
        cm=$(stat -c %Y "$CORE" 2>/dev/null) && [ "$cm" -gt "$since" ] && since=$cm
        { printf '%s %s\n' "$h" "$since" > "$STATE.new" && mv "$STATE.new" "$STATE"; } 2>/dev/null \
            || { say "cannot check: cannot write $STATE (the time behind is kept there)"; exit 2; }
    fi
    age=$(( now - since ))
fi

if [ "$h" -lt "$target" ] && [ "$age" -gt "$STALL_SECS" ]; then
    say "STALLED: published block $h, the follower should be at $target (node tip $nt - $MARGIN, core proof $t); nothing published for ${age} s since it was first seen behind at that block (> $STALL_SECS)"
    exit 1
fi
if [ "$h" -ge "$target" ]; then say "ok: published block $h, target $target (node tip $nt, core proof $t), latest.json ${age} s old"
else say "ok: published block $h, target $target (node tip $nt, core proof $t), behind for ${age} s (<= $STALL_SECS)"; fi
[ "$heap_bad" = 0 ] || exit 1
exit 0
