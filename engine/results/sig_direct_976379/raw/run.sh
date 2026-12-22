#!/bin/bash
# run.sh <name> <host> <direct 0|1>: libzync-hints + engine-export for 976,379 (the era route), then execute every
# chunk, the trie and the aggregate on the CPU hzengine under the v1.0.2 core keys (f59101e1). Results: out-<name>/results.tsv
set -uo pipefail
N=$1; HOST=$2; D=$3; H=976379; W=/root/sigdirect; R=$W/rel; E=$R/hazync-engine-x86_64-linux-gnu; K=$R/keys-core
O=$W/out-$N; mkdir -p $O; T=$O/results.tsv
run(){ taskset -c 8-15 nice -n 10 "$@"; }
for v in $(compgen -e | grep "^HAZYNC_\|^HZ_"); do unset "$v"; done
d=$O/$H; rm -rf $d $d.lzb $d.lzb.work
s=$(date +%s)
( cd $W/blocks && export HAZYNC_BLOCK=$W/blocks/block_$H.json HAZYNC_PROFILE_LAYOUT=cost HAZYNC_CHUNKS=16 HAZYNC_CHUNK_TARGET=900000000 \
    HAZYNC_COINLOG_TXCOUNTS=$W/txcounts.txt HAZYNC_HINT_THREADS=8 HAZYNC_ENGINE=$E HAZYNC_ENGINE_KEYS=$K
  [ "$D" = 1 ] && export HAZYNC_BENCH_SIG_DIRECT=1
  run $HOST libzync-hints $d.lzb > $O/hints.log 2>&1 && HAZYNC_LZ_HINTS=$d.lzb run $HOST engine-export $d > $O/export.log 2>&1 ) \
  || { echo EXPORT_FAIL; exit 1; }
grep -q ENGINE_EXPORT_DONE $O/export.log || { echo EXPORT_FAIL; exit 1; }
rm -rf $d.lzb.work $d/engine
echo "export_s $(( $(date +%s) - s ))" > $O/times.txt
printf "part\tcost\tinstructions\texec_s\tjournal\tbatch\n" > $T
for f in $d/chunk_*.in $d/trie.in $d/agg.in; do b=${f%.in}; p=$(basename $b); a=; [ $p = agg ] && a=--self-id
  l=$(run $E execute --dir $K --input $f --journal $b.j --log $b.log $a 2>&1 | grep -a "execute:" | sed "s/.*execute:/execute:/" | head -1)
  c=$(echo "$l" | sed -nE "s/.*cost ([0-9]+).*/\1/p"); i=$(echo "$l" | sed -nE "s/.*instructions ([0-9]+).*/\1/p"); x=$(echo "$l" | sed -nE "s/.*execute: ([0-9.]+) s.*/\1/p")
  j=-; [ -f $b.r0journal ] && { cmp -s $b.j $b.r0journal && j=identical || j=DIFF; }
  bt=$(grep -a "batch: deferred" $b.log | tail -1 | sed "s/.*batch: //; s/ /,/g"); bad=$(grep -ac "INVALID\|REJECT" $b.log)
  printf "%s\t%s\t%s\t%s\t%s\t%s\n" $p "${c:-?}" "${i:-?}" "${x:-?}" "$j" "${bt:--} rej=$bad" >> $T
done
echo "RUN_DONE $N"
