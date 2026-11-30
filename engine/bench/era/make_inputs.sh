#!/bin/bash
# make_inputs.sh <step> ...: the era benchmark's block inputs, made on a box with the mainnet archive node (hazync-coord).
# Nothing here rents anything. Steps (README.md):
#   txcounts                  the getchaintxstats pairs the export's coin-log model reads ($WORK/txcounts.txt)
#   pick                      sample each era window (pick.py stats, resumable) and pick the heaviest + the random draw
#                             ($WORK/stats.tsv, $WORK/picks.tsv)
#   build <list>...           per height: block JSON (prover/tools/mkblock.py + the retarget context), hints and
#                             engine-export on the engine (as engine/results/era_costs/era.sh), one export dir each,
#                             resumable; a list file is "height<TAB>group<TAB>why" lines (blocks.txt, picks.tsv)
#   bundle <out.tgz> <list>...  the built exports + blocks.tsv (fixed order: ascending height) + MANIFEST
#   all <out.tgz>             txcounts, pick, build and bundle with blocks.txt + picks.tsv
# Environment (defaults for hazync-coord):
#   WORK=/root/era-agent  HOST=<product host with engine-export>  HZENGINE=<hzengine, CPU is fine>  KEYS=<image keys dir>
#   CPUS=8-15 (taskset)  NICE=10  STRIDE=144  SEED=30112026  TIP=<tip at the draw; default the node's>
# The exports are executed on the engine (HAZYNC_ENGINE): KEYS must be the image the pods will prove under, or
# prove-block refuses the journals; the bundle records the image id (method_id) and run_card.py checks it before renting.
set -uo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd); REPO=$(cd "$HERE/../../.." && pwd)
WORK=${WORK:-/root/era-agent}; HOST=${HOST:-/root/engine-src/prover/target/release/host}
HZENGINE=${HZENGINE:-/root/hzb28/B/hazync-engine-x86_64-linux-gnu}; KEYS=${KEYS:-}
CPUS=${CPUS:-8-15}; NICE=${NICE:-10}; STRIDE=${STRIDE:-144}; SEED=${SEED:-30112026}
MKBLOCK=$REPO/prover/tools/mkblock.py; PICK=$HERE/pick.py
say(){ echo "[$(date +%H:%M:%S)] $*"; }
die(){ echo "make_inputs: $*" >&2; exit 1; }
run(){ taskset -c "$CPUS" nice -n "$NICE" "$@"; }
nthreads(){ local a b n=0 r; IFS=, read -ra R <<< "$CPUS"; for r in "${R[@]}"; do a=${r%-*}; b=${r#*-}; n=$((n + b - a + 1)); done; echo "$n"; }
mkdir -p "$WORK" || die "cannot make $WORK"

need_engine(){
  [ -x "$HOST" ] || die "HOST=$HOST is not an executable product host"
  [ -x "$HZENGINE" ] || die "HZENGINE=$HZENGINE is not executable"
  [ -n "$KEYS" ] && [ -s "$KEYS/image.json" ] && [ -s "$KEYS/guest.vmexe" ] || die "KEYS=$KEYS is not an image keys dir"
}

cmd_txcounts(){
  local tip; tip=$(bitcoin-cli getblockcount) || die "bitcoin-cli getblockcount failed"
  bash "$REPO/experimental/libzync-bench/cost-curve/txcounts.sh" 5000 "$tip" > "$WORK/txcounts.txt.tmp" \
    && mv "$WORK/txcounts.txt.tmp" "$WORK/txcounts.txt" || die "txcounts failed"
  say "txcounts: $(wc -l < "$WORK/txcounts.txt") pairs to $tip"
}

cmd_pick(){
  local tip=${TIP:-}; [ -n "$tip" ] || tip=$(bitcoin-cli getblockcount) || die "no tip"
  run python3 -I "$PICK" stats --cache "$WORK/stats.tsv" --stride "$STRIDE" || die "stats failed"
  python3 -I "$PICK" pick --cache "$WORK/stats.tsv" --fixed "$HERE/blocks.txt" --seed "$SEED" --tip "$tip" \
    --out "$WORK/picks.tsv" || die "pick failed"
}

heights(){ grep -hv '^#' "$@" | awk -F'\t' 'NF>=3 {print $1}' | sort -nu; }

# build_one <height>: $WORK/x/<h>/ (the export) + $WORK/x/<h>.meta; a finished one is kept (ENGINE_EXPORT_DONE)
build_one(){
  local h=$1 d b=$WORK/blocks t; d=$WORK/x/$h; t=$(nthreads)
  [ -f "$d.meta" ] && { say "$h: done before"; return 0; }
  mkdir -p "$b" "$WORK/x"
  if [ ! -s "$b/block_$h.json" ]; then
    (cd "$b" && run python3 -I "$MKBLOCK" "$h" > "$b/mk_$h.log" 2>&1 && python3 -I "$PICK" fix-block "block_$h.json" >> "$b/mk_$h.log" 2>&1) \
      || { say "$h: MKBLOCK_FAIL $(tail -1 "$b/mk_$h.log")"; rm -f "$b/block_$h.json"; return 1; }
  fi
  rm -rf "$d" "$d.lzb" "$d.lzb.work"
  local s; s=$(date +%s)
  # the engine's own chunking defaults (prover/host main.rs) spelled out, as era.sh ran them
  if ! (cd "$b" && export HAZYNC_BLOCK=$b/block_$h.json HAZYNC_PROFILE_LAYOUT=cost HAZYNC_CHUNKS=16 HAZYNC_CHUNK_TARGET=900000000 \
          HAZYNC_COINLOG_TXCOUNTS=$WORK/txcounts.txt HAZYNC_HINT_THREADS=$t HAZYNC_ENGINE=$HZENGINE HAZYNC_ENGINE_KEYS=$KEYS \
        && run "$HOST" libzync-hints "$d.lzb" > "$WORK/x/h$h.log" 2>&1 \
        && HAZYNC_LZ_HINTS=$d.lzb run "$HOST" engine-export "$d" > "$WORK/x/x$h.log" 2>&1) \
     || ! grep -q ENGINE_EXPORT_DONE "$WORK/x/x$h.log"; then
    say "$h: EXPORT_FAIL $(grep -ah 'panicked\|INVALID\|rror' "$WORK/x/h$h.log" "$WORK/x/x$h.log" 2>/dev/null | head -1 | cut -c1-160)"
    rm -rf "$d.lzb.work"; return 1
  fi
  rm -rf "$d.lzb.work"
  local ins chunks pred cost agg
  ins=$(grep -ao '([0-9]* inputs' "$WORK/x/x$h.log" | head -1 | tr -dc 0-9)
  chunks=$(cat "$d/chunks"); pred=$(cat "$d/predicted_cost" 2>/dev/null)
  # execution cost: the engine's cost of every chunk (chunk_NN.cycles, written by engine-export) and the aggregate's
  # execution as the export reports it ("block validation cycles")
  cost=$(cat "$d"/chunk_*.cycles 2>/dev/null | awk '{s+=$1} END {print s+0}')
  agg=$(sed 's/\x1b\[[0-9;]*m//g' "$WORK/x/x$h.log" | awk '/block validation cycles/ {print $NF; exit}')
  printf 'height\t%s\ninputs\t%s\nchunks\t%s\npredicted_cost\t%s\nchunk_engine_cost\t%s\naggregate_exec_cycles\t%s\nexport_s\t%s\nexport_bytes\t%s\n' \
    "$h" "${ins:-0}" "$chunks" "${pred:-}" "$cost" "${agg:-}" "$(( $(date +%s) - s ))" "$(du -sb "$d" | cut -f1)" > "$d.meta"
  say "$h: $chunks chunks, ${ins:-0} inputs, chunk engine cost $cost, $(( $(date +%s) - s )) s"
}

cmd_build(){
  [ $# -ge 1 ] || die "build <list>..."
  need_engine; [ -s "$WORK/txcounts.txt" ] || die "no $WORK/txcounts.txt (run: make_inputs.sh txcounts)"
  local h fails=0
  for h in $(heights "$@"); do build_one "$h" || fails=$((fails + 1)); done
  say "build: $fails failure(s)"; [ "$fails" = 0 ]
}

cmd_bundle(){
  local out=${1:?bundle <out.tgz> <list>...}; shift; [ $# -ge 1 ] || die "bundle <out.tgz> <list>..."
  need_engine
  local T; T=$(mktemp -d "$WORK/bundle.XXXX") || die "mktemp"
  mkdir -p "$T/export"
  local h n mid img missing=0 ids=""
  img=$(python3 -I -c 'import hashlib,json,sys; j=json.load(open(sys.argv[1])); print(hashlib.sha256(bytes.fromhex(j["exe"])+bytes.fromhex(j["vm"])).hexdigest())' "$KEYS/image.json")
  printf 'name\theight\tgroup\twhy\tinputs\tchunks\tpredicted_cost\tchunk_engine_cost\taggregate_exec_cycles\n' > "$T/blocks.tsv"
  for h in $(heights "$@"); do
    [ -f "$WORK/x/$h.meta" ] || { say "$h: not built, left out"; missing=$((missing + 1)); continue; }
    # the journals were made executing under KEYS (HAZYNC_ENGINE_KEYS); a host from before CUTOVER C8 still writes
    # RISC Zero's METHOD_ID into method_id / agg.in (prove-block replaces it with the proving image's id either way)
    mid=$(od -An -tx1 -v "$WORK/x/$h/method_id" | tr -d ' \n')
    [ "$mid" = "$img" ] || ids="$ids $h:${mid:0:16}"
    n=h$h; mkdir -p "$T/export/$n"
    (cd "$WORK/x/$h" && cp chunks method_id agg.in trie.in trie.r0journal agg.r0journal chunk_*.in chunk_*.r0journal \
       chunk_*.cycles predicted_cost "$T/export/$n/" 2>/dev/null; [ -f "$T/export/$n/agg.in" ]) || die "$h: export incomplete"
    awk -F'\t' -v h="$h" -v n="$n" -v m="$WORK/x/$h.meta" '
      BEGIN { while ((getline l < m) > 0) { split(l, a, "\t"); v[a[1]] = a[2] } }
      $1 == h && !seen++ { printf "%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n", n, h, $2, $3, v["inputs"], v["chunks"], v["predicted_cost"], v["chunk_engine_cost"], v["aggregate_exec_cycles"] }
    ' <(grep -hv '^#' "$@") >> "$T/blocks.tsv"
  done
  {
    echo "made $(date -u +%d.%m.%Y\ %H:%M) UTC on $(hostname)"
    echo "image $img"
    [ -z "$ids" ] || echo "note method_id is not the image id (a host from before CUTOVER C8):$ids"
    echo "host $(sha256sum "$HOST" | cut -c1-64) $HOST"
    echo "hzengine $(sha256sum "$HZENGINE" | cut -c1-64) $HZENGINE"
    echo "keys $KEYS"
    echo "txcounts $(sha256sum "$WORK/txcounts.txt" | cut -c1-64)"
    echo "repo $(git -C "$REPO" rev-parse HEAD 2>/dev/null)"
    echo "blocks $(($(wc -l < "$T/blocks.tsv") - 1)) (missing $missing)"
  } > "$T/MANIFEST"
  tar czf "$out" -C "$T" MANIFEST blocks.tsv export || die "tar failed"
  rm -rf "$T"
  say "bundle $out: $(du -h "$out" | cut -f1), sha256 $(sha256sum "$out" | cut -c1-64), $missing missing"
}

case ${1:-} in
  txcounts) cmd_txcounts ;;
  pick) cmd_pick ;;
  build) shift; cmd_build "$@" ;;
  bundle) shift; cmd_bundle "$@" ;;
  all) out=${2:?all <out.tgz>}; cmd_txcounts && cmd_pick && { cmd_build "$HERE/blocks.txt" "$WORK/picks.tsv"; true; } \
         && cmd_bundle "$out" "$HERE/blocks.txt" "$WORK/picks.tsv" ;;
  *) sed -n '2,18p' "$0"; exit 2 ;;
esac
