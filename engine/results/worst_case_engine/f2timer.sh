#!/bin/bash
# f2timer.sh: when the default-path run on full_none prints its first chunk line, or after 45 min, record and stop it.
W=$W; s=$(date +%s)
while sleep 5; do
  if grep -aq "libzync: inputs" $W/r/out/full_none_default.log; then echo "$(date +%T) first chunk line after $(( $(date +%s) - s )) s: $(grep -a -m1 'libzync: inputs' $W/r/out/full_none_default.log)"; break; fi
  if [ $(( $(date +%s) - s )) -ge 2700 ]; then echo "$(date +%T) no chunk line after 2700 s: stopping"; break; fi
done
ps -o pid,etime,time,rss,comm -g "$(cat "$W"/f2.pid)"
kill -TERM -- -"$(cat "$W"/f2.pid)"
