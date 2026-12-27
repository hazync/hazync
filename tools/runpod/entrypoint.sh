#!/usr/bin/env bash
# The RunPod prover image's entrypoint (tools/runpod/Dockerfile, docs/RUNPOD.md).
#
#   hazync-pod [prove]     take the worker key, check the setup (selftest), prove for the board until stopped
#   hazync-pod new-key     print a NEW worker key once, for you to back up and store as a RunPod secret
#   hazync-pod help
#
# ⛔ THE KEY. A worker key is who gets the credit, and losing it cannot be undone (it has happened once). A pod's disk
# is wiped when the pod is terminated, so a key made inside a pod dies with it: this script NEVER makes one up. It
# takes the key from:
#   1. /workspace/.hazync/key.hex on a network volume, if that file exists; else
#   2. HAZYNC_KEY_HEX, which the template fills from the RunPod secret hazync_key ({{ RUNPOD_SECRET_hazync_key }}).
#      A template's own env values are public, so the key is only ever a secret reference there.
# No key: it refuses, says how to make one, and exits 64. The key is never printed, never put on a command line, and
# never passed on in the environment: HAZYNC_KEY_HEX is dropped before anything else starts, and the key reaches
# $HAZYNC_HOME/key.hex (mode 0600) through the shell's own printf. Only the public key is printed.
#
# Env (all optional except the key):
#   HAZYNC_KEY_HEX         the worker key, 64 hex digits (the worker's key.hex format: the raw ed25519 secret)
#   HAZYNC_HANDLE          the name the board credits (the template fills it from the secret hazync_handle)
#   COORD_URL              the board (default https://api.hazync.org, as the worker and the launcher)
#   HAZYNC_WORKERS         workers on this pod, 1 to 4 (default: one per GPU, capped at 4 — the open claims one key
#                          holds; each proves its own block on its own card). Set it to override the per-GPU default.
#   HAZYNC_ENGINE_GPUS     set this to prove ONE block at a time across this many cards (intra-block), instead of the
#                          default of a different block on each card. Only faster on blocks big enough to fill them.
#   HAZYNC_DRAIN_WAIT      seconds a stop waits for blocks in flight before stopping the workers (default 0, below)
#   HAZYNC_ENGINE_FLAVOUR  cuda (default) | cpu: the release's CPU engine, ONLY for testing the image without a GPU
#   MODE                   the launcher's job: prove (default) | fold | spine | mixed | auto (fold if the board offers a
#                          free pair, else prove; never anchors)
#   HAZYNC_FOLD_WORKERS    in mixed, how many of the workers fold (default 1; the rest prove, and with 3 or more
#                          workers the last one anchors): MODE=mixed HAZYNC_WORKERS=4 HAZYNC_FOLD_WORKERS=2 is 1 prove,
#                          2 fold, 1 anchor. Only ONE pod fleet-wide may run mixed with 3+ workers (one anchoring worker).
#   HAZYNC_SPINE_MIN_WIDTH on the one anchoring pod: wait for a folded piece this wide before anchoring it (default 1,
#                          at once; 64 gives most of the card to folding). HAZYNC_SPINE_MAX_WAIT caps the wait (1800 s)
set -uo pipefail
set +x                      # the key passes through this shell: never trace it, whatever SHELLOPTS said
exec 2>&1                   # one ordered stream: RunPod's log view shows stdout

OPT="${HAZYNC_OPT:-/opt/hazync}"                           # the release files (the tests point it at stubs)
VOLUME_HOME="${HAZYNC_VOLUME_HOME:-/workspace/.hazync}"    # a network volume's identity, used when key.hex is there
WORKER="$OPT/hazync-worker"
LAUNCHER="$OPT/hazync-run-workers.sh"
IMAGE_REF="${HAZYNC_IMAGE_REF:-ghcr.io/hazync/hazync-prover:${HAZYNC_RELEASE:-latest}}"
EX_CONFIG=64

# The key leaves the environment first, before any child process can inherit it.
KEY_IN="${HAZYNC_KEY_HEX-}"
KEY_SET="${HAZYNC_KEY_HEX+1}"
unset HAZYNC_KEY_HEX

say() { printf '[hazync-pod %s] %s\n' "$(date -u +%H:%M:%SZ)" "$*"; }
die() { local rc=$1; shift; say "STOPPED: $*"; exit "$rc"; }

usage() {
    cat <<EOF
hazync-pod: proves Bitcoin blocks for the Hazync engine board with the signed release files.

  prove     (default) take the worker key, run the selftest, then prove until the pod is stopped
  new-key   print a new worker key ONCE. Run it on your own machine, never on a pod:
              docker run --rm $IMAGE_REF new-key
  help      this text

Set up: docs/RUNPOD.md (https://github.com/hazync/hazync/blob/main/docs/RUNPOD.md).
EOF
}

how_to_get_a_key() {
    cat <<EOF

  Make a key on your own machine, once, with either:
      docker run --rm $IMAGE_REF new-key
      ./hazync id <yourname> && cat ~/.hazync/key.hex      (the release's worker, hazync-worker)
  BACK IT UP before anything else (a password manager, or offline). Lose it and the blocks proved under it stay
  under a name nobody can sign for again.

  Then in RunPod: Settings > Secrets > Create Secret
      name  hazync_key       value  the 64 hex digits of key.hex
      name  hazync_handle    value  the name the board should credit
  and deploy the template again: it reads them as {{ RUNPOD_SECRET_hazync_key }} and {{ RUNPOD_SECRET_hazync_handle }}.
  Or keep key.hex (and handle) at /workspace/.hazync/ on a network volume attached to the pod.

  This pod is still running and RunPod still bills it: stop or terminate it now.
  Full guide: https://github.com/hazync/hazync/blob/main/docs/RUNPOD.md
EOF
}

# check_key <value> <where it came from>: refuse anything but 64 hex digits, never echoing the value.
check_key() {
    local k=$1 what=$2
    if [[ "${k^^}" == *RUNPOD_SECRET* ]]; then
        say "the template asks for a RunPod secret that your account does not have, so $what holds the placeholder"
        say "itself, not a key. Create the secret named hazync_key (exactly) and deploy again."
        how_to_get_a_key; exit "$EX_CONFIG"
    fi
    if ! [[ "$k" =~ ^[0-9a-f]{64}$ ]]; then
        local why="it is ${#k} characters long, not 64"
        [ "${#k}" = 64 ] && why="it has characters that are not hex digits"
        say "$what is not a worker key: $why. A key is the 64 hex digits of key.hex (the key itself is not shown here)."
        how_to_get_a_key; exit "$EX_CONFIG"
    fi
    if [ -z "${k//"${k:0:1}"/}" ]; then
        say "$what is one digit repeated 64 times: that is a placeholder, not a key."
        how_to_get_a_key; exit "$EX_CONFIG"
    fi
}

norm() { local k=${1//[[:space:]]/}; printf '%s' "${k,,}"; }   # pasted secrets carry newlines and spaces

new_key() {
    if [ -n "${RUNPOD_POD_ID:-}" ]; then
        say "new-key refused on a RunPod pod: RunPod keeps the pod's log, so a key printed here is a key in their log,"
        say "and it is gone with the pod if you miss it. Run it on your own machine:"
        say "    docker run --rm $IMAGE_REF new-key"
        exit "$EX_CONFIG"
    fi
    python3 - <<'PY'
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization as s
k = Ed25519PrivateKey.generate()
sec = k.private_bytes(s.Encoding.Raw, s.PrivateFormat.Raw, s.NoEncryption()).hex()
pub = k.public_key().public_bytes(s.Encoding.Raw, s.PublicFormat.Raw).hex()
bar = "=" * 78
print(f"""{bar}
  YOUR NEW HAZYNC WORKER KEY. It is shown once and stored nowhere.

  {sec}

  public key (safe to share): {pub}

  BACK IT UP NOW, before you close this window: a password manager, or written down
  offline. Lose it and the blocks you prove stay under a name nobody can sign for again.
  Anyone who has it can submit work as you: never paste it into a public field.

  Next: RunPod > Settings > Secrets > Create Secret, name hazync_key, value the 64 digits
  above. To use it outside RunPod as well, save it as ~/.hazync/key.hex (chmod 600).
{bar}""")
PY
}

# ---------------------------------------------------------------------------------------------------------------------
case "${1:-prove}" in
    prove) ;;
    new-key) new_key; exit $? ;;
    help|-h|--help) usage; exit 0 ;;
    *) usage; exit "$EX_CONFIG" ;;
esac

say "hazync prover pod, release ${HAZYNC_RELEASE:-unknown}"
[ -f "$OPT/RELEASE" ] && say "release files: $(cat "$OPT/RELEASE")"

# -- the identity ----------------------------------------------------------------------------------------------------
KEY_ENV=""
[ -n "$KEY_SET" ] && KEY_ENV=$(norm "$KEY_IN")
KEY_IN=""
HANDLE_IN=$(printf '%s' "${HAZYNC_HANDLE-}" | sed 's/^[[:space:]]*//; s/[[:space:]]*$//')
unset HAZYNC_HANDLE

if [ -f "$VOLUME_HOME/key.hex" ]; then
    vol_key=$(norm "$(cat "$VOLUME_HOME/key.hex")")
    check_key "$vol_key" "$VOLUME_HOME/key.hex"
    if [ -n "$KEY_ENV" ] && [ "$KEY_ENV" != "$vol_key" ]; then
        KEY_ENV=""; vol_key=""
        die "$EX_CONFIG" "two DIFFERENT keys: $VOLUME_HOME/key.hex and the secret hazync_key. Remove one, so the credit goes where you mean it to."
    fi
    vol_key=""; KEY_ENV=""
    HZ_HOME="$VOLUME_HOME"
    chmod 600 "$HZ_HOME/key.hex" 2>/dev/null || true
    say "worker key: $HZ_HOME/key.hex (network volume)"
elif [ -n "$KEY_ENV" ]; then
    check_key "$KEY_ENV" "the secret hazync_key (HAZYNC_KEY_HEX)"
    HZ_HOME="${HAZYNC_HOME:-/root/.hazync}"
    ( umask 077; mkdir -p "$HZ_HOME" ) || die 1 "cannot make $HZ_HOME"
    chmod 700 "$HZ_HOME"
    tmp="$HZ_HOME/.key.hex.$$"
    ( umask 077; printf '%s\n' "$KEY_ENV" > "$tmp" ) && chmod 600 "$tmp" && mv -f "$tmp" "$HZ_HOME/key.hex" \
        || { KEY_ENV=""; rm -f "$tmp"; die 1 "cannot write $HZ_HOME/key.hex"; }
    KEY_ENV=""
    say "worker key: from the secret hazync_key, written to $HZ_HOME/key.hex (0600)"
else
    say "NO WORKER KEY, so nothing will be proved."
    say "Neither the secret hazync_key (HAZYNC_KEY_HEX) nor $VOLUME_HOME/key.hex was found. A key is never made up"
    say "here: a key made inside a pod is lost when the pod is terminated, and every block proved with it too."
    how_to_get_a_key
    exit "$EX_CONFIG"
fi
export HAZYNC_HOME="$HZ_HOME"

if [ -n "$HANDLE_IN" ]; then
    if [[ "$HANDLE_IN" == *RUNPOD_SECRET* ]]; then
        die "$EX_CONFIG" "the template asks for the RunPod secret hazync_handle and your account has none. Create it (your name on the board) and deploy again."
    fi
    if [ "${#HANDLE_IN}" -gt 48 ] || [[ "$HANDLE_IN" == *[\<\>\&\"\']* ]] || [[ "$HANDLE_IN" =~ [[:cntrl:]] ]]; then
        die "$EX_CONFIG" "the handle must be 1 to 48 printable characters without < > & \" ' (the board refuses the rest)."
    fi
    ( umask 077; printf '%s\n' "$HANDLE_IN" > "$HZ_HOME/handle" ) || die 1 "cannot write $HZ_HOME/handle"
elif [ ! -f "$HZ_HOME/handle" ]; then
    say "no handle (the secret hazync_handle): the board will credit ghost:<first 6 digits of your public key>."
fi

pub=$(python3 - "$HZ_HOME/key.hex" <<'PY'
import sys
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization as s
k = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(open(sys.argv[1]).read().strip()))
print(k.public_key().public_bytes(s.Encoding.Raw, s.PublicFormat.Raw).hex())
PY
) || die 1 "could not read the key with python3-cryptography"
handle_now=$(cat "$HZ_HOME/handle" 2>/dev/null || echo "ghost:${pub:0:6}")
say "credited to: $handle_now   public key: $pub"

# -- the engine and the board ----------------------------------------------------------------------------------------
export COORD_URL="${COORD_URL:-https://api.hazync.org}"
[[ "$COORD_URL" =~ ^https?://[^[:space:]]+$ ]] || die "$EX_CONFIG" "COORD_URL is not a URL: $COORD_URL"
WORKERS_SET="${HAZYNC_WORKERS:+1}"   # distinguish "operator chose a count" from default/blank, which sizes to the GPUs
N="${HAZYNC_WORKERS:-2}"
[[ "$N" =~ ^[1-4]$ ]] || die "$EX_CONFIG" "HAZYNC_WORKERS must be 1 to 4 (one key holds at most 4 open claims), got: $N"
DRAIN="${HAZYNC_DRAIN_WAIT:-0}"
[[ "$DRAIN" =~ ^[0-9]+$ ]] || die "$EX_CONFIG" "HAZYNC_DRAIN_WAIT must be whole seconds, got: $DRAIN"

case "${HAZYNC_ENGINE_FLAVOUR:-cuda}" in
    cuda)
        export HAZYNC_ENGINE="$OPT/hazync-engine-x86_64-linux-gnu-cuda"
        command -v nvidia-smi >/dev/null || die 69 "no nvidia-smi: this pod has no NVIDIA GPU visible (pick a GPU pod)."
        ngpu=$(nvidia-smi -L 2>/dev/null | grep -c '^GPU' || true)
        [ "${ngpu:-0}" -ge 1 ] || die 69 "nvidia-smi lists no GPU: $(nvidia-smi -L 2>&1 | head -1)"
        nvidia-smi -L | sed 's/ (UUID.*//' | while read -r l; do say "  $l"; done
        if ! ldd "$HAZYNC_ENGINE" 2>/dev/null | grep -q 'libcuda.so.1 => /'; then
            die 69 "the CUDA engine cannot find the driver's libcuda.so.1 (the pod's NVIDIA driver is not mounted)."
        fi
        if [ -n "${HAZYNC_ENGINE_GPUS:-}" ]; then
            [[ "$HAZYNC_ENGINE_GPUS" =~ ^[1-9][0-9]*$ ]] && [ "$HAZYNC_ENGINE_GPUS" -le "$ngpu" ] \
                || die "$EX_CONFIG" "HAZYNC_ENGINE_GPUS must be 1 to $ngpu (the GPUs nvidia-smi lists), got: $HAZYNC_ENGINE_GPUS"
        fi
        if [ "${HAZYNC_ENGINE_GPUS:-1}" -gt 1 ]; then
            # Intra-block: the operator asked one host to split each block across this many cards. Worth
            # it only for blocks large enough to fill them (a late block); on small blocks the extra
            # cards idle. Left to the operator because it is the exception, not the board-prover default.
            # Only >1 opts in; =1 (or unset) is data-parallel, matching run-workers.sh's own threshold.
            export HAZYNC_ENGINE_GPUS
            say "engine: CUDA, $ngpu GPU(s); intra-block proving on $HAZYNC_ENGINE_GPUS of them (HAZYNC_ENGINE_GPUS set)"
        else
            # Default: data-parallel, one block per card. Leave HAZYNC_ENGINE_GPUS unset so the launcher
            # pins each worker to its own GPU (run-workers.sh), and — unless the operator fixed the count —
            # run one worker per card, but never fewer than 2 (a second worker keeps the card busy during
            # fetch and submit, which is why the single-GPU pod has always run 2), capped at 4 (the open
            # claims one key holds). This keeps every card busy on blocks of any size; intra-block above
            # only wins on big blocks.
            unset HAZYNC_ENGINE_GPUS
            [ -n "$WORKERS_SET" ] || N=$(( ngpu >= 4 ? 4 : (ngpu <= 2 ? 2 : ngpu) ))
            say "engine: CUDA, $ngpu GPU(s), one block per card ($N worker(s))"
        fi
        ;;
    cpu)
        export HAZYNC_ENGINE="$OPT/hazync-engine-x86_64-linux-gnu"
        unset HAZYNC_ENGINE_GPUS
        say "engine: CPU. FOR TESTING THE IMAGE ONLY: block 1 alone takes minutes on a CPU, a GPU proves it in seconds."
        ;;
    *) die "$EX_CONFIG" "HAZYNC_ENGINE_FLAVOUR must be cuda or cpu, got: ${HAZYNC_ENGINE_FLAVOUR}" ;;
esac
export HAZYNC_HOST="${HAZYNC_HOST:-$OPT/hazync-host-x86_64-linux-gnu}"
say "board: $COORD_URL   workers: $N   mode: ${MODE:-prove}"

# -- stopping --------------------------------------------------------------------------------------------------------
# A stop is SIGTERM to this script (tini forwards it). Before any worker runs there is nothing to hand back. After,
# the launcher's --drain stops the loops (no new block is taken), gives the blocks in flight HAZYNC_DRAIN_WAIT seconds,
# then sends each worker SIGTERM, and a worker that gets it hands its claimed block back to the board (#725) instead
# of leaving the claim open for an hour. The default wait is 0 because a platform's stop grace is short and not ours
# to set: what must happen inside it is the hand-back, not the end of a proof. Raise it if your pods get more time.
PHASE=setup
CHILD=""
on_stop() {
    trap '' TERM INT
    if [ "$PHASE" = setup ]; then
        say "stop requested before any block was claimed: exiting"
        [ -n "$CHILD" ] && kill "$CHILD" 2>/dev/null
        exit 143
    fi
    say "stop requested: draining (blocks in flight get ${DRAIN}s, then each worker hands its claim back)"
    DRAIN_WAIT="$DRAIN" "$LAUNCHER" "$N" --drain
    local t=0
    while pgrep -f 'hazync-worker (run|fold|spine)' >/dev/null 2>&1 && [ "$t" -lt 20 ]; do sleep 1; t=$((t + 1)); done
    say "stopped"
    exit 0
}
trap on_stop TERM INT

# -- selftest, then the workers ----------------------------------------------------------------------------------------
say "selftest: the image matches the board, a real proof verifies, and this pod proves block 1"
"$WORKER" selftest &
CHILD=$!
wait "$CHILD"; rc=$?
CHILD=""
[ "$rc" = 0 ] || die 1 "the selftest failed (exit $rc), so no worker was started and nothing was claimed. The lines above say why."

export LOG_DIR="${LOG_DIR:-/root/hazync-workers}"
mkdir -p "$LOG_DIR"
for i in $(seq 1 "$N"); do : >> "$LOG_DIR/worker_$i.log"; done
# The selftest has just proved block 1 with this engine on these GPUs: the launcher's own GPU smoke would prove it again.
export SKIP_GPU_SMOKE=1
PHASE=running
"$LAUNCHER" "$N" || die 1 "the launcher refused to start (exit $?): the lines above say why."
for i in $(seq 1 "$N"); do
    tail -n +1 -F --pid=$$ "$LOG_DIR/worker_$i.log" 2>/dev/null | sed -u "s/^/[worker $i] /" &
done

# Stay up while the workers do. A loop the launcher gave up on (an image the board does not accept, a GPU that
# cannot prove) stops for good; when none is left this pod has nothing to do and says so.
POLL="${HAZYNC_POLL:-30}"
while :; do
    sleep "$POLL" & wait $!
    loops=$(ps -eo args= 2>/dev/null | awk '$1 ~ /^hazync-(worker|fold|spine)-loop-/ {c++} END {print c+0}')
    if [ "$loops" = 0 ]; then
        die 1 "every worker loop has stopped (their last lines are above). Nothing is being proved: stop this pod."
    fi
done
