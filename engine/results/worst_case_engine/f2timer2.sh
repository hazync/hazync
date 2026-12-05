#!/bin/bash
# f2timer2.sh: replaces f2timer.sh (cap raised from 45 min to 2 h, from the run's start 20:50:14): when the default-path
# run on full_none prints its first chunk line, or at the cap, record and stop it.
W=/tmp/claude-1000/-home-defenwycke/f147bdbf-99f0-470e-9c35-542d7912e8e0/scratchpad/worstcase; s=$(date -d 20:50:14 +%s)
while sleep 5; do
  if grep -aq "libzync: inputs" $W/r/out/full_none_default.log; then echo "$(date +%T) first chunk line after $(( $(date +%s) - s )) s: $(grep -a -m1 'libzync: inputs' $W/r/out/full_none_default.log)"; break; fi
  if [ $(( $(date +%s) - s )) -ge 7200 ]; then echo "$(date +%T) no chunk line after 7200 s: stopping"; break; fi
done
ps -o pid,etime,time,rss,comm -g "$(cat "$W"/f2.pid)"
kill -TERM -- -"$(cat "$W"/f2.pid)"
