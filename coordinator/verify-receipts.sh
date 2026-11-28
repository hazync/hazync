#!/usr/bin/env bash
# Re-verify a tip run's engine proofs on a machine that took no part in producing them.
#
# WHY THIS EXISTS. A run says "verified" because the pod checked its own proof and the runner checked the harvested
# copy (coordinator/tip_engine.py, local_verify). That is a true statement about our own tooling and a weak one to
# publish. The 966,256 milestone did the stronger thing -- "re-verified afterwards on a machine that took no part in
# the run" -- and that is the claim worth making.
#
#   verify-receipts.sh <rundir> [--host <ssh-host>] [--bin <path-to-product-host>]
#
# Every range_<h>.bin in <rundir> (tip_engine.py's harvested proof files) is checked with the product host's
# `verify-any range_<h>.bin <h>` under the release's key file and its pin (HAZYNC_ENGINE_VK + HAZYNC_ENGINE_VK_PIN, both
# REQUIRED: an unpinned key is no check). The state before each block comes from HAZYNC_LZ_STATE_DIR (prep's
# state_<h-1>.json) or HAZYNC_BRIDGE_OUT (leaf_<h>.bin). With --host these are paths ON THAT HOST.
#
# Since CUTOVER C8 (engine/C8_PLAN.md) the product host has no `receipt-digest`: RISC Zero receipts (receipt_*.bin of
# the RISC Zero tip runs) are checked with v0.27.1's released verifier, not with this script.
#
# ⛔ GREEN MUST BE POSITIVE. A proof that fails, a binary that is missing and an ssh that never connected all produce no
# output. This requires `RANGE-OK lo=<h> hi=<h> ` per proof and counts them; absence of failure is not success.
# ⛔ The sha256 of each proof FILE is recorded too, so "verified" names the bytes anyone else downloads.
set -uo pipefail

RUNDIR="${1:?usage: verify-receipts.sh <rundir> [--host H] [--bin PATH]}"
shift || true
HOST=""; BIN=""
while [ $# -gt 0 ]; do
    case "$1" in
        --host) HOST="${2:?--host needs a value}"; shift 2 ;;
        --bin)  BIN="${2:?--bin needs a value}";   shift 2 ;;
        *) echo "unknown argument: $1" >&2; exit 2 ;;
    esac
done

if [ -z "${HAZYNC_ENGINE_VK:-}" ] || ! [[ "${HAZYNC_ENGINE_VK_PIN:-}" =~ ^[0-9a-f]{64}$ ]]; then
    echo "⛔ set HAZYNC_ENGINE_VK (the release's key file) and HAZYNC_ENGINE_VK_PIN (its 64-hex SHA-256): an unpinned" >&2
    echo "   key verifies nothing worth publishing" >&2
    exit 1
fi

shopt -s nullglob
proofs=("$RUNDIR"/range_*.bin)
if [ ${#proofs[@]} -eq 0 ]; then
    echo "⛔ no range_*.bin in $RUNDIR — nothing to verify, and that is a FAILURE for a run" >&2
    echo "   that claims to have proved anything" >&2
    r0=("$RUNDIR"/receipt_*.bin)
    [ ${#r0[@]} -gt 0 ] && echo "   ($RUNDIR holds receipt_*.bin: RISC Zero receipts, checked with v0.27.1's verifier)" >&2
    exit 1
fi

if [ -z "$BIN" ]; then
    for c in /usr/local/bin/hazync-host /workspace/hazync-host; do
        if [ -n "$HOST" ]; then
            ssh -o BatchMode=yes -o ConnectTimeout=15 "$HOST" "test -x $c" 2>/dev/null && { BIN="$c"; break; }
        elif [ -x "$c" ]; then BIN="$c"; break; fi
    done
fi
if [ -z "$BIN" ]; then
    echo "⛔ no product host found${HOST:+ on $HOST} — pass --bin" >&2
    exit 1
fi

# The environment verify-any reads, as one quoted prefix (passed through ssh as words, never re-split).
ENVP="HAZYNC_ENGINE_VK=$(printf %q "$HAZYNC_ENGINE_VK") HAZYNC_ENGINE_VK_PIN=$HAZYNC_ENGINE_VK_PIN"
[ -n "${HAZYNC_LZ_STATE_DIR:-}" ] && ENVP="$ENVP HAZYNC_LZ_STATE_DIR=$(printf %q "$HAZYNC_LZ_STATE_DIR")"
[ -n "${HAZYNC_BRIDGE_OUT:-}" ] && ENVP="$ENVP HAZYNC_BRIDGE_OUT=$(printf %q "$HAZYNC_BRIDGE_OUT")"
on() {   # on <command words...>: run under ENVP here or on $HOST
    if [ -n "$HOST" ]; then
        ssh -o BatchMode=yes -o ConnectTimeout=30 "$HOST" "env $ENVP $(printf '%q ' "$@")" 2>&1
    else
        eval "env $ENVP $(printf '%q ' "$@")" 2>&1
    fi
}

# The image the pinned key names: every RANGE-OK below must carry it.
IMAGE=$(on "$BIN" method-id | grep -oE '[0-9a-f]{64}' | head -1)
if [ -z "$IMAGE" ]; then
    echo "⛔ $BIN would not name the pinned key's image (method-id) — refusing to verify against an unknown image" >&2
    exit 1
fi
echo "[verify] the pinned key's image ${IMAGE:0:16}…"

WHERE="${HOST:-$(hostname -s)}"
OUT="$RUNDIR/verification.json"
echo "[verify] ${#proofs[@]} proof(s), binary $BIN on $WHERE"
echo "[" > "$OUT"
ok=0; bad=0; first=1
for r in "${proofs[@]}"; do
    h=$(basename "$r" .bin); h="${h#range_}"
    sum=$(sha256sum "$r" | awk '{print $1}')
    sz=$(stat -c%s "$r" 2>/dev/null || echo 0)
    if [ -n "$HOST" ]; then
        # ⚠ Copy the artifact to the verifier rather than trusting a path there: the point is that THESE bytes verify,
        # on a machine that did not make them.
        scp -q -o BatchMode=yes -o ConnectTimeout=20 "$r" "$HOST:/tmp/range_$h.bin" 2>/dev/null
        res=$(on "$BIN" verify-any "/tmp/range_$h.bin" "$h"; ssh -o BatchMode=yes "$HOST" "rm -f /tmp/range_$h.bin" 2>/dev/null)
    else
        res=$(on "$BIN" verify-any "$r" "$h")
    fi
    line=$(printf '%s\n' "$res" | grep -E "^RANGE-OK lo=$h hi=$h " | head -1)
    if [ -n "$line" ] && printf '%s' "$line" | grep -q " image=$IMAGE "; then
        verdict="VERIFIED"; ok=$((ok+1))
    else
        verdict="FAILED"; bad=$((bad+1))
    fi
    out_tip=$(printf '%s' "$line" | grep -oE 'out_tip=[0-9a-f]+' | cut -d= -f2)
    [ $first -eq 1 ] || echo "," >> "$OUT"; first=0
    printf ' {"height": %s, "verdict": "%s", "sha256": "%s", "bytes": %s, "image": "%s", "out_tip": "%s", "verified_on": "%s", "binary": "%s"}' \
        "$h" "$verdict" "$sum" "${sz:-0}" "$IMAGE" "${out_tip:-}" "$WHERE" "$BIN" >> "$OUT"
    printf "  %-10s %-9s sha256 %s…\n" "$h" "$verdict" "${sum:0:16}"
done
echo "" >> "$OUT"; echo "]" >> "$OUT"

echo "[verify] $ok VERIFIED, $bad FAILED, on $WHERE -> $OUT"
[ "$bad" -eq 0 ] && [ "$ok" -eq "${#proofs[@]}" ] || exit 1
