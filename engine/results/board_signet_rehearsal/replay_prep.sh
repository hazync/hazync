#!/bin/bash
# start the replay's tip run (prep + fetcher in follow mode on /root/signet-replay) as transient units, the signet
# prep's settings, its acks to the replay coordinator's tip ack dir, its node = rpc_replay_proxy.py
set -euo pipefail
R=/root/signet-replay; ACK=/var/lib/hazync-engine-signetreplay-board/reorg-acks-tip
systemd-run --unit=signetreplay-fetch -p Nice=10 -p Restart=on-failure -p RestartSec=10 -p "RestartPreventExitStatus=3 4" \
  -p StandardOutput=append:$R/fetch.log -p StandardError=append:$R/fetch.log \
  --setenv=HOME=/root --setenv=HAZYNC_REORG_AUTO=1 \
  --setenv=HAZYNC_RPC_CLI="python3 /root/board-rehearsal/rpc_replay_proxy.py /root/board-rehearsal/world.json" \
  /usr/bin/python3 $R/bin/fetch_block_rpc.py follow 1 $R/blocks --after-saves $R/out --window 3000 --jobs 4
systemd-run --unit=signetreplay-prep -p Nice=10 -p Restart=on-failure -p RestartSec=10 -p "RestartPreventExitStatus=3 4" \
  -p MemoryMax=16G -p StandardOutput=append:$R/prep.log -p StandardError=append:$R/prep.log \
  --setenv=HOME=/root --setenv=LZ_ROOT=$R --setenv=LZ_HI=follow --setenv=HAZYNC_PREP_SAVE_EVERY=1000 \
  --setenv=HAZYNC_PREP_REPORT_EVERY=1000 --setenv=HAZYNC_PREP_MIN_FREE_GB=50 --setenv=HAZYNC_TRIE_CACHE_MB=1024 \
  --setenv=HAZYNC_REORG_AUTO=1 --setenv=HAZYNC_REORG_ACK=1 --setenv=HAZYNC_REORG_ACK_DIR=$ACK \
  /bin/sh -c "exec $R/bin/libzync-prep-run.sh"
