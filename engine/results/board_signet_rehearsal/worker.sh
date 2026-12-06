#!/bin/bash
# signet board rehearsal: one CPU worker (coordinator/hazync from the deployed checkout), N backfill + M tip blocks
cd /root/board-rehearsal || exit 1
export COORD_URL=http://127.0.0.1:8930 HAZYNC_HOME=/root/board-rehearsal/worker HAZYNC_HOST=/opt/hazync-engine-signet/bin/host
export HAZYNC_ENGINE=/root/hz-beta2/dist/hazync-engine-x86_64-linux-gnu HAZYNC_ENGINE_KEYS=/root/board-rehearsal/keys-core-signet-rel
export RAYON_NUM_THREADS=${THREADS:-6} HZ_SEG_MEM_GB=4
HZ="python3 /opt/hazync-engine-signet/coordinator/hazync"
$HZ id
for i in $(seq "${BACKFILL:-2}"); do s=$(date +%s); $HZ run > run_b$i.log 2>&1; echo "RUN backfill $i rc=$? $(( $(date +%s)-s )) s :: $(tail -2 run_b$i.log | tr "\n" " ")"; done
for i in $(seq "${TIP:-1}"); do s=$(date +%s); HAZYNC_TIP=1 $HZ run > run_t$i.log 2>&1; echo "RUN tip $i rc=$? $(( $(date +%s)-s )) s :: $(tail -2 run_t$i.log | tr "\n" " ")"; done
curl -s $COORD_URL/api/meta; echo
echo WORKER_DONE
