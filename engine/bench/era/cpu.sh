#!/bin/bash
# cpu.sh <bundle.tgz | unpacked bundle dir> <out dir> [name...]: CPU-only proving of a few era-benchmark blocks, timed as
# on the GPU pods (prove_loop.sh, same columns), with the CPU build of hzengine: the Windows app's no-GPU path (its
# prover-cpu\ is the CPU hzengine; one prover, the engine's default without a GPU). Runs on our own box; spends nothing.
# Without names: three blocks picked from blocks.tsv by the export's chunk engine cost: the lightest with any chunk,
# the median and the heaviest (light / medium / heavy). HEAVY=0 drops the heavy one.
# Environment: HZENGINE (the CPU build; refused if it links libcuda), KEYS (the image's keys, as the bundle's MANIFEST),
#   CPUS=8-15 (taskset), NICE=10, BLOCK_TIMEOUT_S (default 6 h).
# ⚠ hazync-coord is shared (CI on cores 0-3, other jobs): a time taken there while other work runs on the same cores is
# a smoke test, not a number to publish. device.txt records the cores and load at the start (load_at_start).
set -uo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
SRC=${1:?bundle.tgz or dir}; O=${2:?out dir}; shift 2
HZENGINE=${HZENGINE:-/root/hzb28/B/hazync-engine-x86_64-linux-gnu}; KEYS=${KEYS:?KEYS (the image keys dir)}
CPUS=${CPUS:-8-15}; NICE=${NICE:-10}; export BLOCK_TIMEOUT_S=${BLOCK_TIMEOUT_S:-21600}
die(){ echo "cpu.sh: $*" >&2; exit 1; }
[ -x "$HZENGINE" ] || die "HZENGINE=$HZENGINE is not executable"
ldd "$HZENGINE" 2>/dev/null | grep -q 'libcuda\.so' && die "$HZENGINE links libcuda: that is the CUDA build; the no-GPU path is the CPU build"
mkdir -p "$O" || die "cannot make $O"
if [ -d "$SRC" ]; then B=$SRC; else B=$O/bundle; [ -f "$B/blocks.tsv" ] || { mkdir -p "$B" && tar xzf "$SRC" -C "$B"; } || die "cannot unpack $SRC"; fi
[ -f "$B/blocks.tsv" ] || die "no blocks.tsv in $B"
IMG=$(python3 -I -c 'import hashlib,json,sys; j=json.load(open(sys.argv[1])); print(hashlib.sha256(bytes.fromhex(j["exe"])+bytes.fromhex(j["vm"])).hexdigest())' "$KEYS/image.json") \
  || die "KEYS=$KEYS has no readable image.json"
grep -q "^image $IMG$" "$B/MANIFEST" 2>/dev/null || die "the bundle was not made under KEYS's image ($IMG): see $B/MANIFEST"
if [ $# -eq 0 ]; then
  # light / medium / heavy by chunk_engine_cost (column 8), among blocks with at least one chunk
  mapfile -t P < <(awk -F'\t' 'NR > 1 && $8 + 0 > 0 {print $8 "\t" $1}' "$B/blocks.tsv" | sort -n | cut -f2)
  [ ${#P[@]} -gt 0 ] || die "no block with a chunk in blocks.tsv"
  set -- "${P[0]}" "${P[$(( ${#P[@]} / 2 ))]}"
  [ "${HEAVY:-1}" = 1 ] && set -- "$@" "${P[$(( ${#P[@]} - 1 ))]}"
  mapfile -t U < <(printf '%s\n' "$@" | awk '!s[$0]++'); set -- "${U[@]}"
fi
echo "cpu.sh: blocks $*; cores $CPUS, nice $NICE; load $(cut -d' ' -f1-3 /proc/loadavg)"
echo "load_at_start $(cut -d' ' -f1-3 /proc/loadavg)" > "$O/load.txt"
taskset -c "$CPUS" nice -n "$NICE" bash "$HERE/prove_loop.sh" cpu "$HZENGINE" "$KEYS" "$B" "$O" "$@"
cat "$O/load.txt" >> "$O/device.txt"
echo "cpu.sh: results in $O/times.tsv"
column -t -s $'\t' "$O/times.tsv" 2>/dev/null || cat "$O/times.tsv"
