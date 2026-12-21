#!/bin/bash
# Stage B of the whole-chain coin check: each mainnet block with a prep leaf bundle executed in engine DEV MODE
# (HAZYNC_ENGINE_DEV=1 on the core-meter metering image: every guest executed, nothing proved) as a base step on prep's
# S(h-1) from the bundle; the guest's output state_<h>.json must equal prep's state_<h>.json in every field but
# anchor_id / self_id. As engine/results/tip_signet_a1_dev (anchored step) and scripts/libzync/ci/chain.sh step 2.
# hazync-coord copy of ../coin_match_stageB/run.sh (21.12.2026): /usr/bin/time -v -> maxrss.py (not installed there)
# and the free-space check on / instead of the laptop's /mnt/c. Nothing else differs.
# usage: run.sh <hosts dir (libzync-hosts artifact)> <in dir (leaf_<h>.bin + prep state_<h>.json)> <work dir> <h>...
set -u
HD=$(readlink -f "${1:?hosts}"); IN=$(readlink -f "${2:?in}"); W=${3:?work}; shift 3
mkdir -p "$W"; W=$(readlink -f "$W")
for v in $(compgen -e | grep '^HAZYNC_'); do unset "$v"; done
H=$HD/host_m; KM=$HD/keys/core-meter
[ -e "$KM/BENCH_NOVERIFY" ] || { echo "$KM is not a metering image"; exit 1; }
export HAZYNC_ENGINE=$HD/hzengine HAZYNC_ENGINE_KEYS=$KM HAZYNC_ENGINE_DEV=1
$H method-id 2>&1 | head -1
for h in "$@"; do
  rm -rf "$W/o$h"
  s=$(date +%s.%N)
  HAZYNC_LEAF_BUNDLE=$IN/leaf_$h.bin nice -n 10 python3 "$(dirname "$(readlink -f "$0")")/maxrss.py" $H libzync-prove-range "$h" "$h" "$W/o$h" leaf "$W/o$h" > "$W/b$h.log" 2>&1
  rc=$?; t=$(python3 -c "import time;print(round(time.time()-$s,1))")
  cmp=$(python3 - "$W/o$h/state_$h.json" "$IN/state_$h.json" <<'P'
import json, sys
try:
    a, b = (json.load(open(p)) for p in sys.argv[1:])
except Exception as e:
    print(f"NO_STATE ({e.__class__.__name__})"); sys.exit()
keys = sorted(set(a) | set(b)); skip = {"anchor_id", "self_id"}
d = [k for k in keys if k not in skip and a.get(k) != b.get(k)]
print(("MATCH" if not d else "MISMATCH " + ",".join(d)) + f" fields_compared={len([k for k in keys if k not in skip])}"
      + f" anchor_id_differs={a.get('anchor_id') != b.get('anchor_id')} self_id_differs={a.get('self_id') != b.get('self_id')}")
P
)
  echo "BLOCK $h rc=$rc wall=${t}s maxrss_kb=$(grep -a 'Maximum resident' "$W/b$h.log" | grep -oE '[0-9]+$') $cmp"
  df -BG --output=avail / | tail -1 | tr -d ' G' | { read a; [ "$a" -lt 25 ] && { echo "/: below 25 GB ($a): stop"; exit 1; } ; true; } || exit 1
done
echo STAGEB_DONE
