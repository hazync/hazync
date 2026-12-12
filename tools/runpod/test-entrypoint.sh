#!/usr/bin/env bash
# The RunPod image's entrypoint (tools/runpod/entrypoint.sh) handles the worker key safely. No docker, no GPU, no
# network: the release files are stubs that record what they were given.
#
#   tools/runpod/test-entrypoint.sh             # must PASS
#   tools/runpod/test-entrypoint.sh --control   # each safety property broken in a copy of the entrypoint: the suite
#                                               # MUST fail on every copy, or it is not testing that property
#
# What it holds the entrypoint to:
#   * no key: a refusal that says how to make one, exit 64, and nothing started (no selftest, no launcher)
#   * a malformed key (too short, not hex, a repeated placeholder digit, RunPod's unfilled {{ RUNPOD_SECRET_... }}):
#     refused, exit 64, the value never printed
#   * a valid key: key.hex holds it, mode 0600 in a 0700 directory; the key appears in NO output, in no child's
#     environment and on no child's command line; pasted whitespace and upper case are normalised
#   * a network volume's key.hex is used; a DIFFERENT key in the secret as well is refused
#   * a failed selftest starts no launcher; SIGTERM drains through the launcher; a pod whose loops all stopped exits 1
#   * the CUDA path runs one worker per GPU (floor 2, cap 4), leaves HAZYNC_ENGINE_GPUS unset so the launcher pins
#     each to its own card; only HAZYNC_ENGINE_GPUS>1 opts into intra-block; new-key prints a key, and refuses on a pod
set -uo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REAL_ENTRY="$HERE/entrypoint.sh"
python3 -c 'import cryptography' 2>/dev/null || { echo "python3-cryptography is needed (the entrypoint uses it)" >&2; exit 2; }

run_suite() {   # $1 = entrypoint to test; prints ok/FAIL lines; returns the number of failures
ENTRY=$1
T=$(mktemp -d)
fails=0
check() { if [ "$1" = 0 ]; then echo "  ok   $2"; else echo "  FAIL $2"; fails=$((fails + 1)); fi; }
ok_if() { "$@" >/dev/null 2>&1; echo $?; }

# -- stubs -------------------------------------------------------------------------------------------------------------
OPT=$T/opt; BIN=$T/bin; REC=$T/rec
mkdir -p "$OPT" "$BIN" "$REC"
touch "$OPT/hazync-engine-x86_64-linux-gnu" "$OPT/hazync-engine-x86_64-linux-gnu-cuda" "$OPT/hazync-host-x86_64-linux-gnu"
# The worker: `selftest` records its environment and command line, and exits STUB_SELFTEST_RC.
cat > "$OPT/hazync-worker" <<'EOF'
#!/usr/bin/env bash
echo "$0 $*" >> "$STUB_REC/worker.argv"
env > "$STUB_REC/worker.env"
cat "/proc/$$/cmdline" | tr '\0' ' ' >> "$STUB_REC/worker.argv"
echo "stub selftest ALL GOOD"
exit "${STUB_SELFTEST_RC:-0}"
EOF
# The launcher: start = N fake loops named as the real ones (argv[0] hazync-worker-loop-i); --drain = record and stop them.
cat > "$OPT/hazync-run-workers.sh" <<'EOF'
#!/usr/bin/env bash
echo "$* DRAIN_WAIT=${DRAIN_WAIT:-unset} SKIP_GPU_SMOKE=${SKIP_GPU_SMOKE:-unset}" >> "$STUB_REC/launcher.calls"
env > "$STUB_REC/launcher.env"
if [ "${2:-}" = --drain ]; then
    pkill -f "^hazync-worker-loop-stub-$STUB_TAG" 2>/dev/null; echo "stub drained"; exit 0
fi
for i in $(seq 1 "$1"); do
    ( exec -a "hazync-worker-loop-stub-$STUB_TAG-$i" sleep "${STUB_LOOP_LIFE:-300}" ) &
    echo "stub worker $i says hello" >> "$LOG_DIR/worker_$i.log"
done
echo "started $1 proving"
exit 0
EOF
cat > "$BIN/nvidia-smi" <<'EOF'
#!/usr/bin/env bash
for i in $(seq 0 $((${STUB_GPUS:-1} - 1))); do echo "GPU $i: NVIDIA RTX A6000 (UUID: GPU-stub-$i)"; done
EOF
cat > "$BIN/ldd" <<'EOF'
#!/usr/bin/env bash
echo "	libcuda.so.1 => /usr/lib/x86_64-linux-gnu/libcuda.so.1 (0x0000)"
EOF
chmod +x "$OPT"/* "$BIN"/*
NOGPU_PATH=$(printf '%s' "$PATH" | tr ':' '\n' | while read -r d; do [ -n "$d" ] && [ ! -x "$d/nvidia-smi" ] && echo "$d"; done | paste -sd:)
GPU_PATH="$BIN:$PATH"

newkey() { python3 -c 'import secrets; print(secrets.token_hex(32))'; }
KEY=$(newkey)

# run_entry <name> [VAR=value ...] -- args : runs the entrypoint, output in $T/<name>.out, status in $T/<name>.rc
run_entry() {
    local name=$1; shift
    local envs=()
    while [ $# -gt 0 ] && [ "$1" != -- ]; do envs+=("$1"); shift; done
    shift
    rm -rf "${REC:?}"/*; mkdir -p "$T/home-$name" "$T/logs-$name"
    env -i PATH="$NOGPU_PATH" HOME="$T" STUB_REC="$REC" STUB_TAG="$$" HAZYNC_OPT="$OPT" \
        HAZYNC_VOLUME_HOME="$T/vol-$name/.hazync" HAZYNC_HOME="$T/home-$name/.hazync" LOG_DIR="$T/logs-$name" \
        HAZYNC_ENGINE_FLAVOUR=cpu HAZYNC_POLL=1 HAZYNC_RELEASE=v0.0.0-test \
        "${envs[@]}" timeout 60 bash "$ENTRY" "$@" > "$T/$name.out" 2>&1
    echo $? > "$T/$name.rc"
}
rc() { cat "$T/$1.rc"; }
has() { grep -qF -- "$2" "$T/$1.out"; echo $?; }
hasnt() { if grep -qF -- "$2" "$T/$1.out"; then echo 1; else echo 0; fi; }

echo "== no key =="
run_entry nokey -- prove
check "$( [ "$(rc nokey)" = 64 ] && echo 0 || echo 1)" "no key: exit 64 (got $(rc nokey))"
check "$(has nokey 'NO WORKER KEY')" "no key: says so"
check "$(has nokey 'new-key')" "no key: says how to make one (new-key)"
check "$(has nokey 'hazync_key')" "no key: names the RunPod secret to create"
check "$( [ ! -e "$REC/worker.argv" ] && [ ! -e "$REC/launcher.calls" ] && echo 0 || echo 1)" "no key: nothing started"
check "$( [ ! -e "$T/home-nokey/.hazync/key.hex" ] && echo 0 || echo 1)" "no key: no key minted"
run_entry emptykey HAZYNC_KEY_HEX= -- prove
check "$( [ "$(rc emptykey)" = 64 ] && [ ! -e "$REC/worker.argv" ] && echo 0 || echo 1)" "an empty secret is no key: exit 64, nothing started"

echo "== malformed keys =="
SHORT=${KEY:0:63}; NONHEX="${KEY:0:63}g"; REPEAT=$(printf '0%.0s' $(seq 64)); PLACE='{{ RUNPOD_SECRET_hazync_key }}'
i=0
for badkey in "$SHORT" "$NONHEX" "$REPEAT" "$PLACE" "0x${KEY:0:62}" "$KEY$KEY"; do
    i=$((i + 1))
    run_entry bad$i "HAZYNC_KEY_HEX=$badkey" -- prove
    check "$( [ "$(rc bad$i)" = 64 ] && echo 0 || echo 1)" "malformed key $i refused with exit 64 (got $(rc bad$i))"
    check "$( [ ! -e "$REC/worker.argv" ] && [ ! -e "$T/home-bad$i/.hazync/key.hex" ] && echo 0 || echo 1)" "malformed key $i: nothing started, nothing written"
    [ "$badkey" = "$PLACE" ] || check "$(hasnt bad$i "${badkey:2:40}")" "malformed key $i: the value is not printed"
done
check "$(has bad4 'does not have')" "the unfilled RunPod placeholder is called a missing secret"

echo "== a valid key =="
run_entry good "HAZYNC_KEY_HEX=$KEY" HAZYNC_HANDLE=tester STUB_LOOP_LIFE=300 -- prove &
GOOD=$!
for _ in $(seq 50); do [ -s "$REC/launcher.calls" ] && break; sleep 0.2; done
sleep 1.5
H="$T/home-good/.hazync"
check "$( [ "$(cat "$H/key.hex" 2>/dev/null)" = "$KEY" ] && echo 0 || echo 1)" "key.hex holds the key"
check "$( [ "$(stat -c %a "$H/key.hex" 2>/dev/null)" = 600 ] && echo 0 || echo 1)" "key.hex is mode 0600 (got $(stat -c %a "$H/key.hex" 2>/dev/null))"
check "$( [ "$(stat -c %a "$H" 2>/dev/null)" = 700 ] && echo 0 || echo 1)" "HAZYNC_HOME is mode 0700"
check "$( [ "$(cat "$H/handle" 2>/dev/null)" = tester ] && echo 0 || echo 1)" "handle written"
check "$( ! grep -qF "$KEY" "$REC/worker.env" "$REC/launcher.env" 2>/dev/null && ! grep -q HAZYNC_KEY_HEX "$REC/worker.env" "$REC/launcher.env" && echo 0 || echo 1)" "the key is in no child's environment"
check "$( [ -s "$REC/worker.argv" ] && ! grep -qF "$KEY" "$REC/worker.argv" && echo 0 || echo 1)" "the key is on no child's command line (selftest ran)"
check "$(grep -q "HAZYNC_HOME=$H\$" "$REC/worker.env" && echo 0 || echo 1)" "selftest runs with HAZYNC_HOME at the key"
check "$(grep -q '^2 DRAIN_WAIT=unset SKIP_GPU_SMOKE=1$' "$REC/launcher.calls" && echo 0 || echo 1)" "launcher started with 2 workers, its GPU smoke skipped after the selftest"
check "$(has good '[worker 1] stub worker 1 says hello')" "worker logs reach stdout"
# run_entry runs the entrypoint under `timeout` in a background subshell: signal the entrypoint itself, as tini would
pkill -TERM -f "^bash $ENTRY prove" 2>/dev/null
wait "$GOOD"
check "$(grep -q '^2 --drain DRAIN_WAIT=0' "$REC/launcher.calls" && echo 0 || echo 1)" "SIGTERM drains through the launcher (DRAIN_WAIT=0)"
check "$( [ "$(rc good)" = 0 ] && echo 0 || echo 1)" "a drained stop exits 0 (got $(rc good))"
pub=$(python3 -c "
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey as K
from cryptography.hazmat.primitives import serialization as s
print(K.from_private_bytes(bytes.fromhex('$KEY')).public_key().public_bytes(s.Encoding.Raw, s.PublicFormat.Raw).hex())")
check "$(has good "$pub")" "the public key is printed"
check "$(hasnt good "$KEY")" "the key is not in the output"

echo "== normalising, tracing =="
KEY2=$(newkey)
run_entry norm "HAZYNC_KEY_HEX=  ${KEY2^^}
" STUB_SELFTEST_RC=3 -- prove
check "$( [ "$(cat "$T/home-norm/.hazync/key.hex" 2>/dev/null)" = "$KEY2" ] && echo 0 || echo 1)" "pasted whitespace and upper case are normalised"
check "$( [ "$(rc norm)" = 1 ] && [ ! -e "$REC/launcher.calls" ] && echo 0 || echo 1)" "a failed selftest: exit 1, no launcher"
check "$( [ "$(hasnt norm "${KEY2^^}")$(hasnt norm "$KEY2")" = 00 ] && echo 0 || echo 1)" "the normalised key is not printed"
run_entry xtrace "HAZYNC_KEY_HEX=$KEY2" SHELLOPTS=xtrace STUB_SELFTEST_RC=3 -- prove
check "$(hasnt xtrace "${KEY2:8:40}")" "SHELLOPTS=xtrace does not print the key"

echo "== network volume =="
V="$T/vol-vol/.hazync"; mkdir -p "$V"; printf '%s\n' "$KEY" > "$V/key.hex"; echo volname > "$V/handle"
run_entry vol STUB_SELFTEST_RC=3 -- prove
check "$(grep -q "HAZYNC_HOME=$V\$" "$REC/worker.env" && echo 0 || echo 1)" "a volume's key.hex is used (HAZYNC_HOME on the volume)"
check "$(has vol 'credited to: volname')" "the volume's handle is kept"
V2="$T/vol-volclash/.hazync"; mkdir -p "$V2"; printf '%s\n' "$KEY" > "$V2/key.hex"
run_entry volclash "HAZYNC_KEY_HEX=$KEY2" -- prove
check "$( [ "$(rc volclash)" = 64 ] && [ ! -e "$REC/worker.argv" ] && echo 0 || echo 1)" "a volume key and a different secret: refused, exit 64"
check "$( [ "$(hasnt volclash "$KEY")$(hasnt volclash "$KEY2")" = 00 ] && echo 0 || echo 1)" "neither key is printed"
V3="$T/vol-volbad/.hazync"; mkdir -p "$V3"; echo nothex > "$V3/key.hex"
run_entry volbad -- prove
check "$( [ "$(rc volbad)" = 64 ] && echo 0 || echo 1)" "a malformed volume key.hex: refused"

echo "== settings =="
run_entry badhandle "HAZYNC_KEY_HEX=$KEY" 'HAZYNC_HANDLE=<script>' -- prove
check "$( [ "$(rc badhandle)" = 64 ] && echo 0 || echo 1)" "a handle with < > is refused"
run_entry phandle "HAZYNC_KEY_HEX=$KEY" 'HAZYNC_HANDLE={{ RUNPOD_SECRET_hazync_handle }}' -- prove
check "$( [ "$(rc phandle)" = 64 ] && echo 0 || echo 1)" "an unfilled handle secret is refused"
run_entry nworkers "HAZYNC_KEY_HEX=$KEY" HAZYNC_WORKERS=5 -- prove
check "$( [ "$(rc nworkers)" = 64 ] && echo 0 || echo 1)" "HAZYNC_WORKERS=5 is refused (4 claims per key)"
run_entry flav "HAZYNC_KEY_HEX=$KEY" HAZYNC_ENGINE_FLAVOUR=rocm -- prove
check "$( [ "$(rc flav)" = 64 ] && echo 0 || echo 1)" "an unknown engine flavour is refused"

echo "== CUDA path =="
run_entry nogpu "HAZYNC_KEY_HEX=$KEY" HAZYNC_ENGINE_FLAVOUR=cuda -- prove
check "$( [ "$(rc nogpu)" = 69 ] && [ ! -e "$REC/worker.argv" ] && echo 0 || echo 1)" "no GPU visible: exit 69, nothing started"
# Default on 2 GPUs: data-parallel, a different block on each card. HAZYNC_ENGINE_GPUS stays unset (the launcher
# pins each worker to its own card and runs one per card); the old default proved one block across all the GPUs.
# STUB_SELFTEST_RC=3 stops after the environment is recorded, before the launcher.
run_entry gpu2 "HAZYNC_KEY_HEX=$KEY" HAZYNC_ENGINE_FLAVOUR=cuda STUB_GPUS=2 "PATH=$GPU_PATH" STUB_SELFTEST_RC=3 -- prove
check "$(grep -q '^HAZYNC_ENGINE_GPUS=' "$REC/worker.env" && echo 1 || echo 0)" "default on 2 GPUs: HAZYNC_ENGINE_GPUS unset (data-parallel)"
check "$(has gpu2 'one block per card (2 worker')" "default on 2 GPUs: 2 workers, one per card"
check "$(grep -q "^HAZYNC_ENGINE=$OPT/hazync-engine-x86_64-linux-gnu-cuda\$" "$REC/worker.env" && echo 0 || echo 1)" "the CUDA engine is the one used"
# 1 GPU: still 2 workers (the floor — the second keeps the card busy during fetch/submit), not 1.
run_entry gpu1 "HAZYNC_KEY_HEX=$KEY" HAZYNC_ENGINE_FLAVOUR=cuda STUB_GPUS=1 "PATH=$GPU_PATH" STUB_SELFTEST_RC=3 -- prove
check "$(has gpu1 'one block per card (2 worker')" "1 GPU: floor of 2 workers (fetch/submit overlap kept)"
# More than 4 GPUs: capped at 4 (one key holds at most 4 open claims).
run_entry gpu6 "HAZYNC_KEY_HEX=$KEY" HAZYNC_ENGINE_FLAVOUR=cuda STUB_GPUS=6 "PATH=$GPU_PATH" STUB_SELFTEST_RC=3 -- prove
check "$(has gpu6 'one block per card (4 worker')" "6 GPUs: capped at 4 workers"
# HAZYNC_ENGINE_GPUS=1 is data-parallel, NOT intra-block (only >1 opts in) — consistent with run-workers.sh.
run_entry gpu1eg "HAZYNC_KEY_HEX=$KEY" HAZYNC_ENGINE_FLAVOUR=cuda STUB_GPUS=2 HAZYNC_ENGINE_GPUS=1 "PATH=$GPU_PATH" STUB_SELFTEST_RC=3 -- prove
check "$(grep -q '^HAZYNC_ENGINE_GPUS=' "$REC/worker.env" && echo 1 || echo 0)" "HAZYNC_ENGINE_GPUS=1: treated as data-parallel (unset), not intra-block"
check "$(has gpu1eg 'one block per card')" "HAZYNC_ENGINE_GPUS=1: one worker per card"
# A blanked HAZYNC_WORKERS (empty string from a cleared template field) is NOT an operator choice: size to GPUs.
run_entry gpuew "HAZYNC_KEY_HEX=$KEY" HAZYNC_ENGINE_FLAVOUR=cuda STUB_GPUS=2 HAZYNC_WORKERS= "PATH=$GPU_PATH" STUB_SELFTEST_RC=3 -- prove
check "$(has gpuew 'one block per card (2 worker')" "empty HAZYNC_WORKERS: sized to the 2 GPUs, not 1"
# An explicit HAZYNC_WORKERS is honoured over the per-GPU default.
run_entry gpuw1 "HAZYNC_KEY_HEX=$KEY" HAZYNC_ENGINE_FLAVOUR=cuda STUB_GPUS=2 HAZYNC_WORKERS=1 "PATH=$GPU_PATH" STUB_SELFTEST_RC=3 -- prove
check "$(has gpuw1 'one block per card (1 worker')" "explicit HAZYNC_WORKERS=1 overrides the per-GPU default"
# Intra-block opt-in: HAZYNC_ENGINE_GPUS=2 asks one host to split each block across the two cards.
run_entry gpu2x "HAZYNC_KEY_HEX=$KEY" HAZYNC_ENGINE_FLAVOUR=cuda STUB_GPUS=2 HAZYNC_ENGINE_GPUS=2 "PATH=$GPU_PATH" STUB_SELFTEST_RC=3 -- prove
check "$(grep -q '^HAZYNC_ENGINE_GPUS=2$' "$REC/worker.env" && echo 0 || echo 1)" "HAZYNC_ENGINE_GPUS=2: intra-block, two GPUs listed"
check "$(has gpu2x 'intra-block')" "HAZYNC_ENGINE_GPUS=2: says intra-block on the two cards"

echo "== loops that all stop =="
run_entry dies "HAZYNC_KEY_HEX=$KEY" HAZYNC_WORKERS=1 STUB_LOOP_LIFE=1 -- prove
check "$( [ "$(rc dies)" = 1 ] && grep -q 'every worker loop has stopped' "$T/dies.out" && echo 0 || echo 1)" "every loop stopped: says so, exit 1"

echo "== new-key =="
run_entry nk -- new-key
nk=$(grep -oE '^  [0-9a-f]{64}$' "$T/nk.out" | tr -d ' ')
check "$( [ "$(rc nk)" = 0 ] && [[ "$nk" =~ ^[0-9a-f]{64}$ ]] && echo 0 || echo 1)" "new-key prints one 64-hex key"
check "$(has nk 'BACK IT UP')" "new-key says to back it up"
run_entry nkpod RUNPOD_POD_ID=abc -- new-key
check "$( [ "$(rc nkpod)" = 64 ] && ! grep -qE '[0-9a-f]{64}' "$T/nkpod.out" && echo 0 || echo 1)" "new-key refuses on a RunPod pod and prints no key"

pkill -f "^hazync-worker-loop-stub-$$" 2>/dev/null
rm -rf "$T"
return "$fails"
}

if [ "${1:-}" != --control ]; then
    run_suite "$REAL_ENTRY"; n=$?
    [ "$n" = 0 ] && { echo "PASS"; exit 0; }
    echo "FAILED: $n check(s)"; exit 1
fi

# --control: each copy breaks one property; the suite must catch every one.
C=$(mktemp -d); bad=0
mutate() {  # $1 = name, $2 = python replacement (old, new)
    python3 - "$REAL_ENTRY" "$C/$1.sh" "$2" "$3" <<'PY'
import sys
src, dst, old, new = sys.argv[1:5]
s = open(src).read()
assert old in s, f"control anchor not found: {old!r}"
open(dst, "w").write(s.replace(old, new, 1))
PY
}
mutate keep-env   'unset HAZYNC_KEY_HEX' ': keep HAZYNC_KEY_HEX'
mutate no-regex   'if ! [[ "$k" =~ ^[0-9a-f]{64}$ ]]; then' 'if false; then'
mutate mint-key   '    say "NO WORKER KEY, so nothing will be proved."' '    HZ_HOME="${HAZYNC_HOME:-/root/.hazync}"; mkdir -p "$HZ_HOME"; python3 -c "import secrets; print(secrets.token_hex(32))" > "$HZ_HOME/key.hex"; export HAZYNC_HOME="$HZ_HOME"; true || say "x"'
mutate echo-key   'say "worker key: from the secret hazync_key, written to $HZ_HOME/key.hex (0600)"' 'say "worker key: $(cat "$HZ_HOME/key.hex")"'
mutate loose-mode '( umask 077; printf '"'"'%s\n'"'"' "$KEY_ENV" > "$tmp" ) && chmod 600 "$tmp"' '( umask 022; printf '"'"'%s\n'"'"' "$KEY_ENV" > "$tmp" ) && chmod 644 "$tmp"'
mutate no-drain   'DRAIN_WAIT="$DRAIN" "$LAUNCHER" "$N" --drain' 'true'
mutate argv-key   '"$WORKER" selftest &' '"$WORKER" selftest "$(cat "$HAZYNC_HOME/key.hex")" &'
for m in "$C"/*.sh; do
    if ( run_suite "$m" ) > "$C/$(basename "$m").log" 2>&1; then
        echo "FAIL control $(basename "$m" .sh): the suite PASSED a broken entrypoint"; bad=1
    else
        echo "  ok   control $(basename "$m" .sh): caught ($(grep -c FAIL "$C/$(basename "$m").log") check(s) failed)"
    fi
done
rm -rf "$C"
[ "$bad" = 0 ] && { echo "PASS (every control caught)"; exit 0; }
exit 1
