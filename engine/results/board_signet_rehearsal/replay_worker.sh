#!/bin/bash
# a CPU worker on the REPLAY board (:8931): `hazync run` once with HAZYNC_TIP=1 (tip blocks first). WHO = its own
# HAZYNC_HOME (two can run at once: each claims the next free tip block).
cd /root/board-rehearsal || exit 1
W=${WHO:-r1}
export COORD_URL=http://127.0.0.1:8931 HAZYNC_HOME=/root/board-rehearsal/worker-$W HAZYNC_HOST=/opt/hazync-engine-signet/bin/host
export HAZYNC_ENGINE=/root/hz-beta2/dist/hazync-engine-x86_64-linux-gnu HAZYNC_ENGINE_KEYS=/root/board-rehearsal/keys-core-signet-rel
export RAYON_NUM_THREADS=${THREADS:-5} HZ_SEG_MEM_GB=4 HAZYNC_TIP=1
HZ="python3 /opt/hazync-engine-signet/coordinator/hazync"
$HZ id > /dev/null
s=$(date +%s); $HZ run > replay_run_$W.log 2>&1; echo "RUN $W rc=$? $(( $(date +%s)-s )) s :: $(grep -E 'claimed block|board|accepted|rejected|409' replay_run_$W.log | tail -3 | tr '\n' ' ')"
