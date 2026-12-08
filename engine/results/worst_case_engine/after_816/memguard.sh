#!/bin/bash
# pause (SIGSTOP) my worst-case chunk executions one at a time while MemAvailable < 8 GiB; resume them above 12 GiB
while systemctl is-active -q hz832-e2e3; do
  a=$(awk "/MemAvailable/ {print int(\$2/1048576)}" /proc/meminfo)
  mine=$(pgrep -f "release/hzengine execute --dir /root/hz832/ids-combo3" | sort -n)
  if [ "$a" -lt 8 ]; then
    p=$(for x in $mine; do [ "$(ps -o stat= -p $x | cut -c1)" != T ] && echo $x; done | tail -1)
    [ -n "$p" ] && kill -STOP "$p" && echo "$(date +%T) avail ${a}G: paused $p"
  elif [ "$a" -gt 12 ]; then
    for x in $mine; do [ "$(ps -o stat= -p $x | cut -c1)" = T ] && kill -CONT "$x" && echo "$(date +%T) avail ${a}G: resumed $x"; done
  fi
  sleep 20
done
