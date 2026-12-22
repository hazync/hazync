#!/bin/bash
# controls.sh: the comparator controls of engine/fuzz/block/RESULTS.md, on the real-engine path run.sh uses. Each run
# must report findings, or the comparison is not live: FUZZ_CONTROL=verdict inverts Core's first verdict of a case,
# FUZZ_CONTROL=coins drops one of Core's created coins.
#   controls.sh <hosts dir> <bitcoind 28.0> <Core 28.0 tree> <out dir> <cases> [cpus]
set -u
HD=$(readlink -f "${1:?hosts}"); BD=$(readlink -f "${2:?bitcoind}"); CS=$(readlink -f "${3:?Core src}"); O=${4:?out}; N=${5:?cases}; CPUS=${6:-0-7}
F=$(cd "$(dirname "$0")/../../fuzz/block" && pwd)/fuzz.py
mkdir -p "$O"; O=$(readlink -f "$O")
for v in $(compgen -e | grep '^HAZYNC_'); do unset "$v"; done
for c in verdict coins; do
  FUZZ_CONTROL=$c nice -n 10 taskset -c "$CPUS" python3 "$F" run --host "$HD/host_reg" --keys "$HD/keys/core-regtest-meter" \
    --engine "$HD/hzengine" --bitcoind "$BD" --core-src "$CS" --out "$O/$c" --worker 9 --seed 2 --cases "$N" --disk "$O" \
    --min-free-gb 200 > "$O/$c.log" 2>&1
  echo "control $c: $(grep -c . "$O/$c/cases.jsonl") cases, findings: $(cut -d'"' -f8 "$O/$c/findings.jsonl" 2>/dev/null | sort | uniq -c | tr '\n' ' ')"
done
