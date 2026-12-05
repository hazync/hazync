#!/bin/bash
# stamp.sh <out dir>: every 5 s, for each case log in <out dir>, print the time and the last non-INFO line when it changes
D=$1; declare -A last
while sleep 5; do
  for f in "$D"/*_c*.log; do
    [ -f "$f" ] || continue
    l=$(grep -av "INFO\|GLIBC" "$f" | tail -1 | cut -c1-140)
    [ "${last[$f]}" != "$l" ] && { echo "$(date +%T) $(basename "$f") $l"; last[$f]=$l; }
  done
done
