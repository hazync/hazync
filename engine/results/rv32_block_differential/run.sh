#!/bin/bash
# run.sh: the block differential (engine/fuzz/block/fuzz.py) with the blocks decided by the REAL rv32 guest: the product
# regtest host (host_reg) runs in engine dev mode on a real `hzengine` (OpenVM executes the guest's RISC-V ELF on CPU)
# with the core-regtest-meter image of the same libzync-hosts artifact that carries the release image (core f59101e1).
# Nothing in the guest is changed; the native i686 build is not used. RESULTS.md says what this image is and is not.
#
#   run.sh <hosts dir (libzync-hosts artifact)> <bitcoind 28.0> <Core 28.0 tree> <out dir> <workers> <seed0> <hours> [cpus]
#
# Worker k (0..workers-1) gets seed seed0+k and its own bitcoind (ports 19100+10k), base chain and anchor, under
# <out>/w<k>/ (run.log, cases.jsonl, stats.json every 25 cases, findings.jsonl, harness_errors.txt). Each worker runs
# under nice 10, pinned to <cpus> (default 0-7). A worker stops at <hours>, on SIGTERM (after its current case), or
# when <out>'s filesystem has less than MIN_FREE_GB (default: free now - 30 GB) left.
set -u
HD=$(readlink -f "${1:?hosts}"); BD=$(readlink -f "${2:?bitcoind}"); CS=$(readlink -f "${3:?Core src}"); O=${4:?out}
N=${5:?workers}; S0=${6:?seed0}; HRS=${7:?hours}; CPUS=${8:-0-7}
F=$(cd "$(dirname "$0")/../../fuzz/block" && pwd)/fuzz.py
mkdir -p "$O"; O=$(readlink -f "$O")
KR=$HD/keys/core-regtest-meter
[ -e "$KR/BENCH_NOVERIFY" ] || { echo "$KR is not a metering image"; exit 1; }
for v in $(compgen -e | grep '^HAZYNC_'); do unset "$v"; done
free_gb=$(df -BG --output=avail "$O" | tail -1 | tr -d ' G'); MIN=${MIN_FREE_GB:-$((free_gb - 30))}
{ echo "started $(date -u +%FT%TZ) workers=$N seed0=$S0 hours=$HRS cpus=$CPUS min_free_gb=$MIN"
  grep -E '^(core|core-regtest-meter) ' "$HD/ids.txt" | cut -d' ' -f1-2
  sha256sum "$HD/hzengine" "$HD/host_reg" "$BD" "$F"
  git -C "$(dirname "$F")" rev-parse HEAD 2>/dev/null; nproc; } > "$O/campaign.txt"
for k in $(seq 0 $((N - 1))); do
  mkdir -p "$O/w$k"
  setsid nohup nice -n 10 taskset -c "$CPUS" python3 "$F" run --host "$HD/host_reg" --keys "$KR" --engine "$HD/hzengine" \
    --bitcoind "$BD" --core-src "$CS" --out "$O/w$k" --worker "$k" --seed $((S0 + k)) --hours "$HRS" \
    --disk "$O" --min-free-gb "$MIN" > "$O/w$k/run.log" 2>&1 < /dev/null &
  echo $! > "$O/w$k/pid"
done
echo "launched $N workers under $O"
