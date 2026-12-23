#!/usr/bin/env bash
# Run N proof-party workers in parallel against a coordinator, and keep them running.
#
#   ./coordinator/run-workers.sh 4              # start 4 workers, all proving
#   ./coordinator/run-workers.sh 4 --drain      # stop them once each finishes the block it is on (use this one)
#   ./coordinator/run-workers.sh 4 --stop       # stop them now: blocks in flight are abandoned, their claims lapse
#   MODE=fold ./coordinator/run-workers.sh 2    # 2 workers FOLDING instead of proving
#   MODE=mixed ./coordinator/run-workers.sh 4   # N-2 proving, 1 folding, 1 advancing the spine
#   MODE=mixed HAZYNC_FOLD_WORKERS=2 ./coordinator/run-workers.sh 4   # 1 proving, 2 folding, 1 on the spine
#   MODE=spine ./coordinator/run-workers.sh 1   # just the spine (only ever needs ONE)
#   MODE=auto ./coordinator/run-workers.sh 4    # 4 workers that each fold while the board offers pairs, else prove (#890)
#
# ⛔ "only ever needs ONE" is FLEET-WIDE, not per box — and `mixed` is how it gets broken.
#    MODE=mixed allocates one spine worker PER BOX, so running it on N boxes gives N spine
#    workers against one spine. They then race: a worker fetches the head, waits on the GPU
#    lock, and by the time its fold runs the head has moved, so the claim digest no longer
#    matches. It self-heals on the next pass, but it burns GPU time and — until hazync#220 —
#    reported itself as a guest-id mismatch, sending you after a cause that was not there.
#    Run `mixed` on ONE box and `prove` on the rest.
#
# Env:
#   HAZYNC_HOST   path to the prover binary            (required)
#   HAZYNC_ENGINE, HAZYNC_ENGINE_KEYS  the OpenVM prover (hzengine) and its image's key directory: the engine board
#   HAZYNC_ENGINE_VK_PIN  the release's published core key pin (required with HAZYNC_ENGINE); HAZYNC_ENGINE_VK the key
#                 file (default \$HAZYNC_ENGINE_KEYS/vk.bin)
#   COORD_URL     coordinator base URL                 (default https://api.hazync.org)
#   HAZYNC_BASE   Core/secp source root                (default $HOME/hazync-build)
#   LOG_DIR       per-worker logs                      (default $HOME/hazync-workers)
#   MODE          prove | fold | mixed | spine | auto   (default prove; auto never anchors)
#   HAZYNC_FOLD_WORKERS  in `mixed`, how many workers fold (default 1). The rest prove, but for the spine worker
#                 (the last, when N > 2). At least one must prove: 1 to N-1 without a spine worker, 1 to N-2 with one.
#                 Why: the workers on one GPU take turns on it (the GPU lock), so the split of workers is the split of
#                 the card's time. Every proved block needs about one fold before the spine can take it, so a board
#                 whose folding falls behind its proving anchors slowly (ROADMAP 7.2); more fold workers fix that.
#                 Safe with several fold workers on one pod since each has its own scratch folder (#890/#891).
#   NOTIFY_FAIL_STREAK  failures in a row before a worker pushes an alert (default 5; alerts need `hazync notify`)
#
# WHY FOLDING GETS A MODE. Proving is the expensive job; folding is what turns a heap of per-block
# receipts into something a stranger can check in ONE download. It costs seconds where a prove costs
# minutes, and until now it had no runner at all — a contributor who wanted to help that way had to
# re-run `hazync fold` by hand. `MODE=mixed` is the sensible default for a box with spare capacity:
# the folding worker keeps the tree collapsing while the others prove.
#
# Folding needs no allocation and duplicate work is harmless, so any number of people may fold at
# once. It is NOT parallel with itself on one GPU any more than proving is, hence the same loop shape.
#
# One `hazync run` proves one BLOCK and exits, so each worker is a loop. Nothing is claimed, so a
# worker that dies simply stops — there is no lease to expire and nothing to hand back. Several in parallel keeps a
# GPU busy while others are fetching a bundle or waiting on the coordinator.
#
# The PRE-FLIGHT below is the important part. A worker whose guest id differs from the coordinator's
# expected id will prove happily and have every single submission rejected — burning GPU hours to
# produce receipts nothing will accept. That is exactly what happens if you forget to update the
# binary after a re-baseline, so this refuses to start rather than let it run.
set -uo pipefail

N="${1:-4}"
STOP="${2:-}"
COORD_URL="${COORD_URL:-https://api.hazync.org}"
LOG_DIR="${LOG_DIR:-$HOME/hazync-workers}"
MODE="${MODE:-prove}"
job_args=""      # extra CLI arguments (none since MODE=distributed went with CUTOVER C8)
case "$MODE" in
    prove|fold|mixed|spine|auto) ;;
    # Mode 6 (seg-serve / seg-connect, one block's RISC Zero segments over many cards) went with CUTOVER C8: on the
    # engine one host proves a block on every GPU of its box (HAZYNC_ENGINE_GPUS). --stop / --drain still run, so a
    # box upgraded under an old distributed loop can stop it.
    distributed)
        case "$STOP" in --stop|--drain) ;; *)
            echo "MODE=distributed was RISC Zero's mode 6 (seg-serve / seg-connect) and went with CUTOVER C8. On the engine" >&2
            echo "one host proves a block on every GPU of its box: MODE=prove with HAZYNC_ENGINE_GPUS (engine/BOARD_ENGINE.md)." >&2
            exit 2 ;;
        esac ;;
    *) echo "MODE must be prove, fold, mixed, spine or auto (got: $MODE)" >&2; exit 2 ;;
esac
FOLD_N="${HAZYNC_FOLD_WORKERS:-1}"
if [ "$MODE" = mixed ] && [ -z "$STOP" ]; then
    [[ "$N" =~ ^[0-9]+$ ]] || { echo "the worker count must be a number (got: $N)" >&2; exit 2; }
    [[ "$FOLD_N" =~ ^[0-9]+$ ]] && [ "$FOLD_N" -ge 1 ] || { echo "HAZYNC_FOLD_WORKERS must be a number from 1 (got: $FOLD_N)" >&2; exit 2; }
    _spine=0; [ "$N" -gt 2 ] && _spine=1
    if [ "$N" -gt 1 ] && [ "$FOLD_N" -gt $((N - _spine - 1)) ]; then
        echo "HAZYNC_FOLD_WORKERS=$FOLD_N leaves no worker proving: with $N workers in mixed mode at most $((N - _spine - 1)) may fold" >&2
        exit 2
    fi
fi
# The CLI is `hazync` in the repo and `hazync-worker` on the release — `hazync` alone is too generic
# a name to drop into someone's PATH, so packaging renames it. This script only ever looked for the
# repo name, so following CONTRIBUTING literally (which says `chmod +x hazync-worker run-workers.sh`)
# produced "contributor CLI not found next to this script". Accept either.
_here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CLI=""
# ⛔ -f AS WELL AS -x. `[ -x dir ]` is TRUE for a directory, and a checkout of this repo sitting at
# $_here/hazync is exactly that — so this picked the DIRECTORY and every worker span forever on
# "./hazync: Is a directory". Measured 2026-09-06: six workers across two GPU boxes, zero blocks
# proved, and the loop kept restarting so it looked alive. Same collision the comment above
# describes ("hazync alone is too generic a name"), one step further: it collides with a directory.
for _n in hazync-worker hazync; do
    [ -f "$_here/$_n" ] && [ -x "$_here/$_n" ] && { CLI="$_here/$_n"; break; }
done
[ -n "$CLI" ] || CLI="$_here/hazync"      # keep the old path for the error message below

# Push an alert to the prover's phone through the CLI's `notify send` (ntfy; off until `hazync notify` sets it
# up). Never fails this script, and the CLI pushes one problem at most once an hour.
alert() {
    [ -f "$CLI" ] && [ -x "$CLI" ] && "$CLI" notify send "$1" "$2" --key "$3" --priority "${4:-high}" >/dev/null 2>&1
    return 0
}

# --drain: stop the loops, so no worker takes another block, and wait for the jobs already running to finish and
# submit; then fall through to --stop. Killing a loop does not touch its child: the child finishes its block alone.
# --stop on its own abandons every block in flight, and those claims hold their blocks until they lapse. Measured
# 2026-11-12 (the stranger test): two workers stopped mid-prove left 1,337 and 1,338 claimed, and 1,337 was the
# frontier, so the board's frontier sat on a dead claim. Since #725 a worker that gets SIGTERM (which --stop sends)
# hands its claimed block back through POST /api/release before it exits, so --stop no longer strands the block;
# but it still throws the proof away, and --drain does not.
if [ "$STOP" = "--drain" ]; then
    for _pat in 'hazync-worker-loop' 'hazync-distributed-loop' 'hazync-fold-loop' 'hazync-spine-loop'; do
        pkill -f "$_pat" 2>/dev/null
    done
    _wait=${DRAIN_WAIT:-7200}; _t=0
    while :; do
        _busy=$(pgrep -f 'hazync-worker (run|fold|spine|auto)' 2>/dev/null | grep -c . || true)
        [ "${_busy:-0}" -eq 0 ] && break
        [ "$_t" -ge "$_wait" ] && { echo "still $_busy job(s) after ${_wait}s; stopping them now" >&2; break; }
        [ $((_t % 60)) -eq 0 ] && echo "draining: $_busy job(s) finishing their block (no new blocks are taken)"
        sleep 5; _t=$((_t + 5))
    done
    STOP=--stop
fi

if [ "$STOP" = "--stop" ]; then
    # Match the loop names this script sets, AND the worker's own command line. The old patterns
    # 'hazync run' / 'hazync fold' matched neither: the binary is hazync-worker, so a running child
    # is `python3 ./hazync-worker run`. They only ever appeared to work because killing the parent
    # loops stopped new children being spawned — the ones already running were orphaned, not stopped.
    #
    # Spine was missing entirely. MODE=spine and MODE=mixed both start one, and neither the loop nor
    # its child was covered, so every start/stop cycle left another spine worker behind. One observed
    # on a live box had survived a --stop and was still taking its turn on the GPU two hours later,
    # competing with the prove-only fleet the operator had asked for.
    # hazync-distributed-loop was missing: its child was killed and the loop started another.
    for _pat in 'hazync-worker-loop' 'hazync-distributed-loop' 'hazync-fold-loop' 'hazync-spine-loop' \
                'hazync-worker (run|fold|spine|auto)' 'prove-range-bridge' 'extend-spine'; do
        pkill -f "$_pat" 2>/dev/null
    done
    sleep 2
    # Count what is ACTUALLY still running, not what we tried to kill. The old count only looked for
    # 'hazync-worker-loop', so it reported "remaining: 0" while a spine worker was alive — and an
    # operator who reads that has no reason to look.
    # `pgrep -c` PRINTS 0 and EXITS 1 when nothing matches, so `|| echo 0` fires as well and the
    # variable becomes "0\n0" — which then fails `[ -gt ]` with "integer expression expected". Count
    # with wc instead, which always exits 0 and yields one clean integer.
    # ⛔⛔ EXCLUDE OURSELVES AND OUR ANCESTORS (hazync#491). `pgrep -f` matches the whole command
    # LINE, so any shell whose ARGUMENTS mention these patterns matches -- including the shell
    # running --stop. Observed 2026-09-23 switching hz-spine-1 from spine to fold:
    #
    #   stopped (remaining: 1)
    #   WARNING: 1 process(es) survived --stop. They still take the GPU lock.
    #   1108693 bash -c cd /workspace || exit 1 ... ./hazync-run-workers.sh 1 --stop ...
    #
    # 1108693 was the invoking shell. Every loop was gone; --stop exited 1 and sent the operator
    # hunting PIDs that did not exist. The same trap bit a wrapper whose argv merely CONTAINED
    # "hazync-fold-loop" inside a grep, and it is the family that makes `pkill -f` kill its own
    # invoking shell. A process check that can see itself is not a check.
    _mine=" $$ "
    _p=$$
    while [ "${_p:-1}" -gt 1 ]; do
        _p=$(ps -o ppid= -p "$_p" 2>/dev/null | tr -d ' ')
        [ -n "$_p" ] || break
        _mine="$_mine $_p "
    done
    # ⛔ NAME THE LOOPS, DO NOT WILDCARD THEM. This counted a `hazync-<anything>-loop` wildcard,
    # which matches any
    # command line with "hazync-" somewhere and "-loop" later -- it matched an unrelated
    # `collect.py --rundir ~/hazync-flagship-20260923T190410Z/ --loop` purely through its PATH and
    # its flag. Harmless on a worker pod, where nothing else has that shape, and exactly the kind of
    # accident that puts a phantom in a survivor list. The kill loop above already names each
    # process; the count now uses the same names.
    _survivors=$(pgrep -f 'hazync-(worker|distributed|fold|spine)-loop|hazync-worker (run|fold|spine|auto)|prove-range-bridge|extend-spine' 2>/dev/null \
        | while read -r _pid; do case "$_mine" in *" $_pid "*) ;; *) echo "$_pid" ;; esac; done)
    # ⚠ grep -c on a possibly-empty string, not `pgrep -c`, which prints 0 AND exits 1.
    _left=$(printf '%s' "$_survivors" | grep -c . || true)
    _left=${_left:-0}
    echo "stopped (remaining: $_left)"
    if [ "$_left" -gt 0 ]; then
        echo "WARNING: $_left process(es) survived --stop. They still take the GPU lock." >&2
        for _pid in $_survivors; do ps -o pid=,args= -p "$_pid" 2>/dev/null >&2 || true; done
        echo "Kill them by PID before starting a new fleet." >&2
        exit 1
    fi
    exit 0
fi

: "${HAZYNC_HOST:?set HAZYNC_HOST to the prover binary}"
[ -f "$HAZYNC_HOST" ] && [ -x "$HAZYNC_HOST" ] || { echo "HAZYNC_HOST is not an executable file: $HAZYNC_HOST" >&2; exit 1; }
# Make it absolute: the GPU self-test and the workers run in other directories, so a relative path (as the guide's
# `HAZYNC_HOST=./hazync-host-...` gives) was not found there, and the self-test blamed the GPU (2026-11-12).
case "$HAZYNC_HOST" in /*) ;; *) HAZYNC_HOST="$PWD/$HAZYNC_HOST" ;; esac
export HAZYNC_HOST
# The engine (OpenVM, engine/BOARD_ENGINE.md): HAZYNC_ENGINE = the hzengine binary, HAZYNC_ENGINE_KEYS = the image's key
# directory (hazync-keys-core.tar.gz unpacked). The host proves through them; checked here, before anything is claimed,
# because a missing key file otherwise fails each block in turn, and made absolute for the same reason as HAZYNC_HOST.
if [ -n "${HAZYNC_ENGINE:-}" ]; then
    [ -f "$HAZYNC_ENGINE" ] && [ -x "$HAZYNC_ENGINE" ] || { echo "HAZYNC_ENGINE is not an executable file: $HAZYNC_ENGINE" >&2; exit 1; }
    case "$HAZYNC_ENGINE" in /*) ;; *) HAZYNC_ENGINE="$PWD/$HAZYNC_ENGINE" ;; esac
    : "${HAZYNC_ENGINE_KEYS:?HAZYNC_ENGINE is set: set HAZYNC_ENGINE_KEYS to the key directory of the image too}"
    case "$HAZYNC_ENGINE_KEYS" in /*) ;; *) HAZYNC_ENGINE_KEYS="$PWD/$HAZYNC_ENGINE_KEYS" ;; esac
    for f in sdk.pk agg.vk openvm.toml guest.vmexe baseline.json; do
        [ -s "$HAZYNC_ENGINE_KEYS/$f" ] || { echo "HAZYNC_ENGINE_KEYS ($HAZYNC_ENGINE_KEYS) has no $f: unpack the release's hazync-keys-core.tar.gz there" >&2; exit 1; }
    done
    # review R3-6 #4: the GPU smoke's verify-any checks the proof under the PINNED key (engine_backend.rs board_key); there
    # is no unpinned fallback. The key file defaults to the unpacked tarball's vk.bin; the pin is the release's published
    # one (the core record in its notes / reproduce/engine-release.tsv) and must be given.
    HAZYNC_ENGINE_VK="${HAZYNC_ENGINE_VK:-$HAZYNC_ENGINE_KEYS/vk.bin}"
    [ -s "$HAZYNC_ENGINE_VK" ] || { echo "HAZYNC_ENGINE_VK ($HAZYNC_ENGINE_VK) is missing: unpack the release's hazync-keys-core.tar.gz" >&2; exit 1; }
    [[ "${HAZYNC_ENGINE_VK_PIN:-}" =~ ^[0-9a-f]{64}$ ]] || { echo "set HAZYNC_ENGINE_VK_PIN to the release's published core key pin (64 hex digits): proofs are checked under it" >&2; exit 1; }
    [ "$(sha256sum "$HAZYNC_ENGINE_VK" | cut -c1-64)" = "$HAZYNC_ENGINE_VK_PIN" ] || { echo "HAZYNC_ENGINE_VK ($HAZYNC_ENGINE_VK) is not the pinned key (its SHA-256 is not HAZYNC_ENGINE_VK_PIN)" >&2; exit 1; }
    export HAZYNC_ENGINE HAZYNC_ENGINE_KEYS HAZYNC_ENGINE_VK HAZYNC_ENGINE_VK_PIN
    echo "engine          : $HAZYNC_ENGINE (keys $HAZYNC_ENGINE_KEYS, key pin ${HAZYNC_ENGINE_VK_PIN:0:16}...)"
fi
[ -x "$CLI" ] || { echo "contributor CLI not found next to this script: $CLI" >&2; exit 1; }
export HAZYNC_BASE="${HAZYNC_BASE:-$HOME/hazync-build}"
mkdir -p "$LOG_DIR"

mine=$("$HAZYNC_HOST" method-id 2>/dev/null | grep -oE '[0-9a-f]{64}' | head -1)
want=$(curl -s --max-time 20 "$COORD_URL/api/meta" 2>/dev/null \
       | grep -oE '"method_id"[[:space:]]*:[[:space:]]*"[0-9a-f]{64}"' | grep -oE '[0-9a-f]{64}')

echo "worker guest id : ${mine:-<none>}"
echo "coordinator     : ${want:-<unreachable>}  ($COORD_URL)"
echo "seg-po2         : $("$HAZYNC_HOST" seg-po2 2>/dev/null | tail -1)"

if [ -z "$mine" ]; then
    echo "FATAL: could not read a guest id from $HAZYNC_HOST" >&2
    alert "workers not started: no guest id" "Could not read a guest id from $HAZYNC_HOST on $(hostname), so no worker was started." start-no-id urgent
    exit 1
fi
if [ -n "$want" ] && [ "$mine" != "$want" ]; then
    echo >&2
    echo "FATAL: guest id mismatch — every proof this worker makes would be REJECTED." >&2
    echo "Rebuild against the canonical guest (prover/build-release.sh) or download the current" >&2
    echo "release binary; see reproduce/METHOD_ID." >&2
    alert "workers not started: guest id mismatch" "This box's prover ($mine) does not match the coordinator ($want), so every proof would be rejected. Nothing was started. Update the prover binary." start-guest-id urgent
    exit 1
fi
[ -z "$want" ] && echo "WARNING: coordinator unreachable — starting anyway, id NOT confirmed" >&2

# #261: prove something on the GPU BEFORE any loop can claim. `method-id` never touches CUDA, so a box
# with no usable device passed every check above -- then each loop claimed a block, failed in seconds,
# and claimed the next: a RunPod 4090 claimed and abandoned 14 blocks in 15 minutes and froze the board
# frontier. Block 170 proves in ~18 s on a GPU. Only on a box that has one; SKIP_GPU_SMOKE=1 to opt out.
if [ -z "${SKIP_GPU_SMOKE:-}" ] && command -v nvidia-smi >/dev/null && nvidia-smi -L 2>/dev/null | grep -q '^GPU'; then
    smoke_dir=$(mktemp -d)
    # A libzync board serves block 1 as a leaf bundle (LZLEAF magic) and a libzync host has no `prove-block`
    # fixtures: prove that leaf as a worker would and require block 1's RANGE-OK, the receipt verified against
    # genesis. Any other board (or no answer) keeps the original host's fixture prove of block 170.
    if curl -sf --max-time 30 "$COORD_URL/api/witness/1" -o "$smoke_dir/leaf_1.bin" 2>/dev/null \
       && [ "$(head -c 6 "$smoke_dir/leaf_1.bin")" = LZLEAF ]; then
        smoke_ok() {
            (cd "$smoke_dir" && export HAZYNC_BRIDGE_OUT="$smoke_dir" \
             && timeout 600 "$HAZYNC_HOST" prove-range-bridge 1 > smoke.log 2>&1 \
             && "$HAZYNC_HOST" verify-any range_1.bin 1 >> smoke.log 2>&1) && grep -q "^RANGE-OK lo=1 hi=1 " "$smoke_dir/smoke.log"
        }
        smoke_what="proved and verified block 1 (libzync)"
    else
        smoke_ok() {
            (cd "$smoke_dir" && timeout 600 "$HAZYNC_HOST" prove-block > smoke.log 2>&1) && grep -q "VERIFIED" "$smoke_dir/smoke.log"
        }
        smoke_what="$(grep -oE 'PROVED in [0-9.]+s' "$smoke_dir/smoke.log" 2>/dev/null | head -1)"
    fi
    if smoke_ok; then
        [ -n "$smoke_what" ] || smoke_what="$(grep -oE 'PROVED in [0-9.]+s' "$smoke_dir/smoke.log" | head -1)"
        echo "gpu smoke       : ok ($smoke_what)"
    else
        echo >&2
        echo "FATAL: this box has a GPU but cannot prove on it -- nothing was claimed." >&2
        echo "  $(grep -vE '^\s*$' "$smoke_dir/smoke.log" | tail -1 | cut -c1-200)" >&2
        echo "  Fix the GPU/driver (or SKIP_GPU_SMOKE=1 to run anyway). Full log: $smoke_dir/smoke.log" >&2
        alert "workers not started: this GPU cannot prove" "$(grep -vE '^\s*$' "$smoke_dir/smoke.log" | tail -n 5)" start-gpu urgent
        exit 1
    fi
    rm -rf "$smoke_dir"
fi

# An unset handle is not an error, but it IS a decision, and here it is about to be made silently for
# however long this fleet runs. A fleet once proved 29,676 blocks credited to `ghost:<pubkey[:6]>`
# because nobody ran `hazync id` — nothing broke, the handle is only a display label, but the work
# carried a machine-generated name on a public board the whole time. This is the last cheap moment to
# notice: after this line, the next thing that happens is hours of GPU.
if [ ! -f "${HAZYNC_HOME:-$HOME/.hazync}/handle" ]; then
    echo >&2
    echo "NOTE: no handle set — this fleet's work will be credited to a name derived from your" >&2
    echo "      public key (ghost:<first 6 hex>). Set one first if you want your own:" >&2
    echo "          $(dirname "$CLI")/$(basename "$CLI") id <yourname>" >&2
    echo "      Starting in 5s. Only the label is affected; your key and existing proofs are not." >&2
    echo >&2
    sleep 5
fi

# ── spread the workers across the GPUs (data-parallel) ───────────────────────────────────────────
# The engine's own multi-GPU is INTRA-block: HAZYNC_ENGINE_GPUS>1 splits ONE block's segments across
# that many cards, and a block only has enough segments to fill them once it is large (a late block).
# A board prover works a QUEUE of blocks of every size, so the throughput win is DATA-parallel: one
# worker per card, each proving a DIFFERENT block on its own GPU. Without a device set, N engine
# workers all pick GPU 0 and the other cards idle — measured on a 2-card pod, GPU 1 at 0% the whole
# run (GPU_POD_TEST.md check 6). So unless the operator asked for intra-block (HAZYNC_ENGINE_GPUS>1),
# pin worker i to GPU (i-1) mod <#GPUs> and let its engine use that one card. One GPU, or a non-engine
# run, changes nothing. CUDA_VISIBLE_DEVICES already set by the operator is honoured and disables this.
_ngpu=0
# grep -c prints the count and exits 1 when it is 0; `|| true` keeps that clean integer (not "0\n0")
# and stops `set -o pipefail` aborting on it.
if command -v nvidia-smi >/dev/null 2>&1; then _ngpu=$(nvidia-smi -L 2>/dev/null | grep -c '^GPU') || true; fi
_pin_gpu=0
# >1 means intra-block (the engine splits one block across that many cards); 1 or unset means data-parallel
# (pin one card per worker). A non-numeric value is not a valid count, so treat it as data-parallel rather than
# let `-le` print "integer expression expected".
_eg="${HAZYNC_ENGINE_GPUS:-1}"; [[ "$_eg" =~ ^[0-9]+$ ]] || _eg=1
if [ -n "${HAZYNC_ENGINE:-}" ] && [ "${_ngpu:-0}" -gt 1 ] && [ "$_eg" -le 1 ] \
   && [ -z "${CUDA_VISIBLE_DEVICES:-}" ]; then
    _pin_gpu=1
    echo "spreading $N worker(s) across $_ngpu GPUs, one block per card" \
         "(set HAZYNC_ENGINE_GPUS>1 for intra-block proving on fewer, bigger blocks)" >&2
fi

for i in $(seq 1 "$N"); do
    # In `mixed`, HAZYNC_FOLD_WORKERS workers (default 1) fold and the rest prove — so `MODE=mixed run-workers.sh 1` still
    # proves, rather than silently starting a box with nothing generating new proofs.
    # SPINE is the one serial job in the system — only the leftmost range can be anchored, so a
    # second spine worker would just contend for the same absorption. `mixed` therefore allocates
    # exactly one, and only when there are enough workers to spare it.
    #
    # It gets a mode because without one NOTHING drives it: `hazync spine` absorbs what it can and
    # RETURNS, it is not a daemon. After a board reset the spine simply stays empty, and that looks
    # healthy from every angle — /api/state keeps advancing, the board keeps filling, every gate stays
    # green — while /api/spine/proof, the endpoint the README's 30-second demo uses, serves nothing
    # or something stale. Found exactly that way after the v0.14.0 re-baseline (hazync#74).
    if [ "$MODE" = spine ] || { [ "$MODE" = mixed ] && [ "$i" = "$N" ] && [ "$N" -gt 2 ]; }; then
        job="spine"; tag="hazync-spine-loop-$i"
    # The fold workers are the FOLD_N just below the spine worker (or the last FOLD_N without one), so the defaults
    # are unchanged: N=2 is prove + fold, N=3 prove + fold + spine, N=4 two provers + fold + spine.
    elif [ "$MODE" = fold ] || { [ "$MODE" = mixed ] && [ "$N" -gt 1 ] \
            && [ "$i" -le $((N - ( N > 2 ? 1 : 0 ))) ] && [ "$i" -gt $((N - ( N > 2 ? 1 : 0 ) - FOLD_N)) ]; }; then
        job="fold"; tag="hazync-fold-loop-$i"
    elif [ "$MODE" = auto ]; then
        # each round folds if the board offers a free pair, else proves (`hazync auto`, #890). Counted and stopped
        # with the provers: the same loop tag, so --stop, --drain and the start-up count need nothing new.
        job="auto"; tag="hazync-worker-loop-$i"
    else
        job="run";  tag="hazync-worker-loop-$i"
    fi
    (
        if [ "$_pin_gpu" = 1 ]; then
            # This worker proves on exactly one card. CUDA_VISIBLE_DEVICES makes that GPU the only one
            # the engine can see, and HAZYNC_ENGINE_GPUS=1 keeps it from trying to split across cards.
            # PCI_BUS_ID so this bare index matches nvidia-smi's: CUDA's default order is fastest-first,
            # which on a mixed-card box would point the engine's memory probe (nvidia-smi -i) at the
            # wrong card.
            export CUDA_DEVICE_ORDER=PCI_BUS_ID
            export CUDA_VISIBLE_DEVICES=$(( (i - 1) % _ngpu ))
            export HAZYNC_ENGINE_GPUS=1
            # Pinned workers must NOT share the one box-wide GPU lock, or the cards would take turns
            # instead of all proving at once — which would defeat the pinning. Give each card its own
            # lock, keyed by the visible device so workers that wrap onto the same card (N > GPUs) still
            # queue correctly. Honour an operator-set lock.
            export HAZYNC_GPU_LOCK="${HAZYNC_GPU_LOCK:-/tmp/hazync-gpu-$CUDA_VISIBLE_DEVICES.lock}"
        fi
        exec -a "$tag" bash -c '
            export BUNDLE_DIR="'"$LOG_DIR"'/bundles_'"$i"'"
            mkdir -p "$BUNDLE_DIR"
            cd "$(dirname "'"$CLI"'")"
            CLI_NAME="$(basename "'"$CLI"'")"
            # `fold` exits 0 with "nothing to fold" when the tree is fully collapsed, which on a small
            # or freshly re-baselined board is the normal state. Sleep before retrying so an idle
            # folder does not spin on the coordinator.
            # Exit 78 (EX_CONFIG) means the worker established it can never land anything — a guest id
            # that does not match the coordinator (#99). Retrying that is the failure mode this loop
            # once had: three GPUs proving for a day into guaranteed rejection, looking busy the whole
            # time. Every other status is a transient worth retrying.
            # Exit 75 (EX_TEMPFAIL) is "nothing to claim right now", a busy board and not a fault, so it waits
            # longer and is not counted. NOTIFY_FAIL_STREAK failures in a row push one alert (ntfy, set up with
            # `hazync notify`), the first success after that pushes another, and a stopped loop pushes too.
            log="'"$LOG_DIR"'/worker_'"$i"'.log"; fails=0; alerted=0
            while true; do
                "./$CLI_NAME" '"$job"' '"$job_args"' >> "$log" 2>&1
                rc=$?
                if [ "$rc" -eq 78 ]; then
                    echo "worker '"$i"' stopped: unrecoverable (guest id mismatch, or no usable GPU), see $log" >&2
                    "./$CLI_NAME" notify send "worker '"$i"' ('"$job"') stopped" "$(tail -n 15 "$log")" --key worker-stopped --priority urgent >/dev/null 2>&1
                    break
                fi
                if [ "$rc" -eq 75 ]; then sleep 30; continue; fi
                if [ "$rc" -ne 0 ]; then
                    fails=$((fails + 1))
                    if [ "$fails" -eq '"${NOTIFY_FAIL_STREAK:-5}"' ]; then
                        "./$CLI_NAME" notify send "worker '"$i"' ('"$job"') failed $fails times in a row" "$(tail -n 20 "$log")" --key worker-failing >/dev/null 2>&1
                        alerted=1
                    fi
                    sleep 3
                else
                    if [ "$alerted" = 1 ]; then
                        "./$CLI_NAME" notify send "worker '"$i"' ('"$job"') is working again" "It succeeded after $fails failures in a row." --key worker-recovered --priority default >/dev/null 2>&1
                    fi
                    fails=0; alerted=0
                fi
                sleep 2
            done
        '
    ) </dev/null >/dev/null 2>&1 &
    disown
done

sleep 3
# ⛔⛔ COUNT BY argv[0], NOT WITH `pgrep -f` — AND THIS LINE COST THREE DAYS OF A STALLED SPINE.
#
# `--stop` was fixed for exactly this trap (hazync#491, see the block above) and this line was
# missed. `pgrep -f` matches the whole command LINE, so it counts any process whose arguments
# merely MENTION the tag — the invoking shell, its children, a wrapper, this script itself.
#
# 📏 Measured on hz-spine-1, 2026-09-29 22:35. The start report printed:
#
#     started 2 proving + 0 folding + 1 spine worker(s); logs in /root/hazync-workers
#
# There was NO spine worker. No spine process, no spine log, ever. The operator had no reason to
# look, and the spine did not advance for 71.95 h — until check-spine's 72 h ceiling fired. The
# same wrong line printed "3 proving + 2 spine" on 2026-10-02 while the truth was 2 and 1.
#
# ⭐ The loops are started with `exec -a "$tag"`, so the tag IS argv[0]. Matching on argv[0] alone
# cannot see a shell that merely names the tag, which is the whole failure. ⚠ `ps` is captured to a
# file first and the patterns are compared with awk, so this counting code's own argv never enters
# the data it is counting.
_snap="$(mktemp)"
ps -eo pid,args > "$_snap" 2>/dev/null || true
_count_tag() {  # $1 = tag prefix; counts processes whose argv[0] starts with it
    awk -v p="$1" '$2 ~ ("^" p) {c++} END {print c+0}' "$_snap"
}
_n_prove=$(_count_tag "hazync-worker-loop")
_n_fold=$(_count_tag "hazync-fold-loop")
_n_spine=$(_count_tag "hazync-spine-loop")
rm -f "$_snap"
echo "started $_n_prove proving + $_n_fold folding + $_n_spine spine worker(s); logs in $LOG_DIR"
# ⛔ AND SAY SO WHEN THE MODE ASKED FOR A SPINE WORKER AND DID NOT GET ONE. A count that is merely
# correct still reads as fine at a glance; the point of this unit is that a missing spine worker is
# INVISIBLE until a 72 h ceiling trips, so it has to be loud at the moment it happens.
if { [ "$MODE" = spine ] || [ "$MODE" = mixed ]; } && [ "$_n_spine" -eq 0 ]; then
    echo "WARNING: MODE=$MODE asked for a spine worker and NONE is running." >&2
    echo "         The spine will not advance, and nothing else will tell you." >&2
fi
echo "stop with: $0 $N --drain   (each worker finishes its block first; --stop abandons them)"
