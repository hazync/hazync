#!/bin/bash
# watch.sh <pidfile-of-process-group-leader> <log>: every 5 s log this run's memory (RSS summed over its process group),
# the system's used memory (MemTotal-MemAvailable; another agent's jobs share the laptop) and C: free. Kill the run's
# group if the run itself passes 6.5 GB, the system has < 600 MB available, or C: < 25 GB.
PF=$1; L=$2; peak=0
while sleep 5; do
  pg=$(cat "$PF" 2>/dev/null) || exit 0; kill -0 "$pg" 2>/dev/null || { echo "$(date +%T) run gone; peak_run_mb=$peak" >> "$L"; exit 0; }
  run=$(ps -eo pgid=,rss= | awk -v g="$pg" '$1==g{s+=$2}END{print int(s/1024)}')
  read -r used avail < <(awk '/MemTotal/{t=$2}/MemAvailable/{a=$2}END{print int((t-a)/1024), int(a/1024)}' /proc/meminfo)
  c=$(df -BG --output=avail /mnt/c | tail -1 | tr -d ' G')
  [ "$run" -gt "$peak" ] && peak=$run
  echo "$(date +%T) run_mb=$run sys_used_mb=$used sys_avail_mb=$avail c_free_gb=$c peak_run_mb=$peak" >> "$L"
  if [ "$run" -gt 6656 ] || [ "$avail" -lt 600 ] || [ "$c" -lt 25 ]; then echo "$(date +%T) LIMIT HIT run_mb=$run sys_avail_mb=$avail c_free_gb=$c: killing group $pg" >> "$L"; kill -TERM -- -"$pg"; sleep 5; kill -KILL -- -"$pg" 2>/dev/null; exit 1; fi
done
