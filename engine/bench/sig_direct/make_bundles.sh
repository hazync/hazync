#!/bin/bash
# make_bundles.sh <batched export dir> <direct export dir> <out dir>: the GPU inputs of the signature-batching
# measurement for 976,379 (engine/results/sig_direct_976379), in the era bundle format (engine/bench/era/make_inputs.sh
# bundle: MANIFEST, blocks.tsv, export/<name>/), so engine/bench/era/run_card.py + pod_boot.sh + prove_loop.sh prove them
# unchanged. Nothing here rents anything. Writes into <out dir>:
#   batched.tgz   one entry, h976379_batched: the export as the release host writes it (every valid hint batched)
#   direct.tgz    one entry, h976379_direct: the same block exported with HAZYNC_BENCH_SIG_DIRECT=1 (every hint
#                 invalid: each signature verified directly on the curve chip)
#   pod.tgz       what the pod proves: four entries, batched_r1, direct_r1, batched_r2, direct_r2 (interleaved, so a
#                 drift over the pod's life falls on both). prove_loop.sh proves blocks.tsv in its order, and
#                 pod_boot.sh's untimed warm-up proves the first entry once before any of them.
# Environment: KEYS (the image keys dir the exports were executed under), HOST, HOST_DIRECT, HZENGINE, TXCOUNTS, INPUTS
# (recorded only).
set -euo pipefail
B=${1:?batched export dir}; D=${2:?direct export dir}; O=${3:?out dir}
KEYS=${KEYS:?KEYS}; HOST=${HOST:?HOST}; HZENGINE=${HZENGINE:?HZENGINE}; TXCOUNTS=${TXCOUNTS:?TXCOUNTS}
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)
mkdir -p "$O"
B=$(cd "$B" && pwd); D=$(cd "$D" && pwd); O=$(cd "$O" && pwd)
img=$(python3 -I -c 'import hashlib,json,sys; j=json.load(open(sys.argv[1])); print(hashlib.sha256(bytes.fromhex(j["exe"])+bytes.fromhex(j["vm"])).hexdigest())' "$KEYS/image.json")
for x in "$B" "$D"; do
  [ -f "$x/agg.in" ] || { echo "make_bundles: $x is not a finished export" >&2; exit 1; }
  [ "$(od -An -tx1 -v "$x/method_id" | tr -d ' \n')" = "$img" ] || { echo "make_bundles: $x was not made under $img" >&2; exit 1; }
done
# the two exports must be the same block, cut the same way: same chunk count, same chunk journals, same aggregate stream
cmp -s "$B/chunks" "$D/chunks" || { echo "make_bundles: the chunk layouts differ" >&2; exit 1; }
for j in "$B"/chunk_*.r0journal "$B"/trie.r0journal "$B"/agg.in; do
  cmp -s "$j" "$D/$(basename "$j")" || { echo "make_bundles: $(basename "$j") differs between the exports" >&2; exit 1; }
done
cost(){ cat "$1"/chunk_*.cycles | awk '{s+=$1} END {print s+0}'; }
inputs=${INPUTS:-}   # the block's non-coinbase inputs, from the export log ("(N inputs"); recorded only
# bundle <out.tgz> <name>=<export dir>...
bundle(){
  local out=$1 T n x; shift
  T=$(mktemp -d "$O/bundle.XXXX"); mkdir -p "$T/export"
  printf 'name\theight\tgroup\twhy\tinputs\tchunks\tpredicted_cost\tchunk_engine_cost\taggregate_exec_cycles\n' > "$T/blocks.tsv"
  for a in "$@"; do
    n=${a%%=*}; x=${a#*=}; mkdir -p "$T/export/$n"
    (cd "$x" && cp chunks method_id agg.in trie.in trie.r0journal chunk_*.in chunk_*.r0journal chunk_*.cycles predicted_cost "$T/export/$n/")
    printf '%s\t976379\t%s\tsignature batching measurement\t%s\t%s\t%s\t%s\t\n' "$n" "${n#h976379_}" "${inputs:-}" \
      "$(cat "$x/chunks")" "$(cat "$x/predicted_cost")" "$(cost "$x")" >> "$T/blocks.tsv"
  done
  {
    echo "made $(date -u +%d.%m.%Y\ %H:%M) UTC on $(hostname)"
    echo "image $img"
    echo "host $(sha256sum "$HOST" | cut -c1-64) $HOST"
    [ -z "${HOST_DIRECT:-}" ] || echo "host_direct $(sha256sum "$HOST_DIRECT" | cut -c1-64) $HOST_DIRECT (the direct export's host)"
    echo "hzengine $(sha256sum "$HZENGINE" | cut -c1-64) $HZENGINE"
    echo "keys $KEYS"
    echo "txcounts $(sha256sum "$TXCOUNTS" | cut -c1-64)"
    echo "repo $(git -C "$REPO" rev-parse HEAD 2>/dev/null || echo "${REPO_COMMIT:-unknown}")"
    echo "blocks $(($(wc -l < "$T/blocks.tsv") - 1)) (missing 0)"
    echo "sig_direct batched = release hints; direct = HAZYNC_BENCH_SIG_DIRECT=1 (exp/sig-direct-bench)"
  } > "$T/MANIFEST"
  tar czf "$out" -C "$T" MANIFEST blocks.tsv export
  rm -rf "$T"
  echo "$out: $(du -h "$out" | cut -f1) ($(stat -c %s "$out") bytes), sha256 $(sha256sum "$out" | cut -c1-64)"
}
bundle "$O/batched.tgz" h976379_batched="$B"
bundle "$O/direct.tgz" h976379_direct="$D"
bundle "$O/pod.tgz" h976379_batched_r1="$B" h976379_direct_r1="$D" h976379_batched_r2="$B" h976379_direct_r2="$D"
