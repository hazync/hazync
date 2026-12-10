#!/bin/bash
# the worst-case block (full_none) end to end, chunk by chunk, execute mode: streams from the host (combo 816+832+833,
# scratch streams-only export), every chunk executed by hzengine on the regtest metering image, 8 at a time
E=/root/hz832/e2e; K=/root/hz832/ids-combo3/core-regtest-meter/keys; HZ=/root/hz832/t-eng/release/hzengine
for v in $(compgen -e | grep "^HAZYNC_"); do unset "$v"; done
export HAZYNC_ENGINE=$HZ HAZYNC_ENGINE_KEYS=$K HAZYNC_PROFILE_LAYOUT=cost HAZYNC_CHUNKS=${N:-2032} HAZYNC_CHUNK_PACK=count \
  HAZYNC_SCRATCH_STREAMS_ONLY=1 HAZYNC_BLOCK=/root/hz832/../hz816/wc/blocks/block_359.json HAZYNC_RIG=1 \
  HAZYNC_COINLOG_TXCOUNTS=/root/hz832/src/experimental/libzync-bench/cost/txcounts.txt
date +%s > $E/t0
[ -f $E/x/chunks.done ] || { nice -n 10 /root/hz832/t-reg/release/host engine-export $E/x > $E/export.log 2>&1 && touch $E/x/chunks.done; }
date +%s > $E/t1
cd $E/x && ls chunk_*.in | sort | xargs -P ${P:-8} -I{} sh -c "[ -s {}.out ] && grep -q EXECUTE_ {}.out || nice -n 10 $HZ execute --dir $K --input {} --journal {}.j --log {}.log > {}.out 2>&1"
date +%s > $E/t2
echo E2E_DONE
