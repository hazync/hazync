#!/usr/bin/env bash
# The staged verifiers must ACCEPT a real engine proof and REFUSE a tampered one, before a release.
#
#   scripts/check-release-verifiers.sh [dist]          # exit 0 only if every case below holds
#   scripts/check-release-verifiers.sh --cli <binary>  # the CLI cases only, on one binary
#
# --cli is how release-sign.yml checks the aarch64 verifier it cross-builds: CLI_WRAP names a runner
# to put in front of it (there: `qemu-aarch64 -L /usr/aarch64-linux-gnu`).
#
# An embedded id says which image a verifier is pinned to; it does not say the verifier works. This runs the
# artifacts that are about to ship on a REAL engine (OpenVM) proof: the engine chain's proof of mainnet 1..200
# (swiftsync-verify/tests/data/engine200: proof.hze, its image id, the key file and its pin). Block 200 is far below
# Core's minimum chainwork, so the best verdict a correct verifier gives it is PROVEN FROM GENESIS TO 200 (exit 2; DEMO
# before 01.12.2026) with every check passed;
# anything else is a broken verifier. The fixture's image is the published core image (reproduce/engine-release.tsv,
# since the freeze, 01.12.2026): the cases below still give its id, key and pin (and --own-image, which a published
# image ignores), and the WASM case checks the module's built-in record too; --published runs the reader's way, with
# nothing given. Since the cutover (C8, 29.11.2026) RISC Zero receipts are v0.27.1's verifier's,
# and this one refuses them: the earlier gate's receipts are not checked here.
#
# What is run, against the staged files only:
#   hazync-verify-x86_64-linux-gnu   real -> PROVEN FROM GENESIS TO 200, the right tip, the given image under the pinned key;
#                                    one flipped byte in the proof, one in the journal, a wrong --expect tip and a key
#                                    pin that is not the key's -> FAIL (exit 1)
#   hazync-verify.wasm + .js         the same proof through the shipped glue under Node: real -> 'from-genesis', tampered ->
#                                    'fail'; imageId('mainnet') is the fixture's image (the published one), and the
#                                    real proof with no id or key given (its built-in key) is 'from-genesis' too
#   hazync-host-x86_64-linux-gnu*    each host that can execute here: `verify-any` under the pinned key (the board's
#                                    HAZYNC_ENGINE_VK / _PIN) real -> RANGE-OK 1..200 by the image, tampered -> REJECT
#
#   scripts/check-release-verifiers.sh --published <binary>   (Fable f3 #5, 30.11.2026)
#     the PUBLISHED core image, as a reader gets it: reproduce/engine-release.tsv's core mainnet record (image id and key
#     pin) must be the fixture's (image_id, vk.sha256: the fixture is re-made from the published image at the freeze),
#     and <binary> run with NO --image / --vk / --vk-sha256 / --own-image must verify the fixture against exactly that
#     image under exactly that key (PROVEN FROM GENESIS TO 200, no caller-named image note), refuse it with a flipped proof
#     byte, and carry the id and the pin in its bytes. release.sh runs it on the staged verifier, on the aarch64 one
#     it downloads after signing and on what /latest/download/ serves; release-sign.yml on its aarch64 build. CLI_WRAP
#     as for --cli.
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
if [ "${1:-}" = "--published" ]; then
    V="${2:?usage: $0 --published <binary>}"
    read -ra WRAP <<< "${CLI_WRAP:-}"
    D=swiftsync-verify/tests/data/engine200
    REC="${HAZYNC_ENGINE_RELEASE_TSV:-reproduce/engine-release.tsv}"
    [ -s "$REC" ] || { echo "FAIL no $REC: no engine image is published (the Stage 4 freeze writes it)"; exit 1; }
    ID=$(awk '$1=="core" && $2=="mainnet" {print $3}' "$REC"); PIN=$(awk '$1=="core" && $2=="mainnet" {print $4}' "$REC")
    [[ "$ID" =~ ^[0-9a-f]{64}$ && "$PIN" =~ ^[0-9a-f]{64}$ ]] || { echo "FAIL $REC has no core mainnet record"; exit 1; }
    FX_ID=$(cat "$D/image_id" 2>/dev/null); FX_PIN=$(cut -c1-64 "$D/vk.sha256" 2>/dev/null)
    [ "$FX_ID" = "$ID" ] && [ "$FX_PIN" = "$PIN" ] || {
        echo "FAIL $D is a proof by image ${FX_ID:0:8} (key ${FX_PIN:0:8}), not the published core record ${ID:0:8} (key ${PIN:0:8}):"
        echo "     re-make the fixture from the published image (engine/RELEASE_PLAN.md, the published-image case)"; exit 1; }
    [ -x "$V" ] || { echo "FAIL $V is missing or not executable"; exit 1; }
    pf=0
    n=$(python3 -c "import sys;b=open(sys.argv[1],'rb').read();print(sum(b.count(x) for x in (bytes.fromhex(sys.argv[2]),sys.argv[2].encode()))*(sum(b.count(x) for x in (bytes.fromhex(sys.argv[3]),sys.argv[3].encode()))>0))" "$V" "$ID" "$PIN")
    if [ "${n:-0}" -ge 1 ]; then echo "  ok   $(basename "$V") carries the core image ${ID:0:8} and its key pin ${PIN:0:8}"
    else echo "FAIL $(basename "$V") does not carry the core image ${ID:0:8} and its key pin ${PIN:0:8}"; pf=1; fi
    out=$("${WRAP[@]}" "$V" --network mainnet "$D/proof.hze" 2>&1); rc=$?
    if [ "$rc" = 2 ] && printf '%s\n' "$out" | grep -q '^SWIFTSYNC_VERIFY_FROM_GENESIS' \
       && printf '%s\n' "$out" | grep -qF "engine proof verifies against image $ID (mainnet) under the pinned key $PIN" \
       && ! printf '%s\n' "$out" | grep -q 'you named\|you built'; then
        echo "  ok   $(basename "$V") verifies the fixture against the published image ${ID:0:8} under its key ${PIN:0:8}, unprompted"
    else
        echo "FAIL $(basename "$V") with no image given: exit $rc, want 2 with FROM_GENESIS against the published image $ID under $PIN"
        printf '%s\n' "$out" | tail -4 | sed 's/^/       /'; pf=1
    fi
    T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
    python3 -c "import sys
d=bytearray(open(sys.argv[1],'rb').read()); d[len(d)//2]^=1; open(sys.argv[2],'wb').write(d)" "$D/proof.hze" "$T/seal.hze"
    out=$("${WRAP[@]}" "$V" --network mainnet "$T/seal.hze" 2>&1); rc=$?
    if [ "$rc" = 1 ] && printf '%s\n' "$out" | grep -q '^SWIFTSYNC_VERIFY_FAIL'; then echo "  ok   ...and refuses a flipped proof byte"
    else echo "FAIL $(basename "$V") did not refuse a flipped proof byte under the published image (exit $rc)"; pf=1; fi
    exit "$pf"
fi
CLI_ONLY=0
if [ "${1:-}" = "--cli" ]; then CLI_ONLY=1; V="${2:?usage: $0 --cli <binary>}"; DIST=$(dirname "$V"); else DIST="${1:-dist}"; V="$DIST/hazync-verify-x86_64-linux-gnu"; fi
read -ra WRAP <<< "${CLI_WRAP:-}"
D=swiftsync-verify/tests/data/engine200
RCPT=$D/proof.hze
RCPT_SHA=a7666fa1c4b3417eef24783a492cedfe21f59caa6e11d537e0c9da42f5194631
RCPT_HEIGHT=200
RCPT_TIP=000000008f1a7008320c16b8402b7f11e82951f44ca2663caf6860ab2eeef320
IMAGE=$(cat "$D/image_id" 2>/dev/null); VK=$D/vk.bin; PIN=$(cat "$D/vk.sha256" 2>/dev/null)
fails=0; n=0
ok()  { n=$((n+1)); echo "  ok   $*"; }
bad() { n=$((n+1)); fails=$((fails+1)); echo "FAIL $*"; }

[ -f "$RCPT" ] || { echo "FAIL the reference proof $RCPT is missing"; exit 1; }
[ "$(sha256sum "$RCPT" | cut -c1-64)" = "$RCPT_SHA" ] \
    || { echo "FAIL $RCPT is not the pinned proof (sha256 $RCPT_SHA)"; exit 1; }
[[ "$IMAGE" =~ ^[0-9a-f]{64}$ ]] && [[ "$PIN" =~ ^[0-9a-f]{64}$ ]] && [ "$(sha256sum "$VK" | cut -c1-64)" = "$PIN" ] \
    || { echo "FAIL $D's image_id, vk.bin and vk.sha256 are missing or do not agree"; exit 1; }
[ "$CLI_ONLY" = 1 ] || command -v node >/dev/null \
    || { echo "FAIL node is required to run the WebAssembly verifier (it is what a browser runs)"; exit 1; }

T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
# Flip one bit at a fraction of the file. An HZE1 file is the STARK proof, then the journal (the ChainState).
flip() { python3 -c "import sys
d=bytearray(open(sys.argv[1],'rb').read()); o=int(len(d)*float(sys.argv[3])); d[o]^=1
open(sys.argv[2],'wb').write(d)" "$RCPT" "$1" "$2"; }
flip "$T/seal.hze" 0.5
flip "$T/tail.hze" 0.995
OTHERPIN=$(printf '%064d' 0)
K=(--network mainnet --image "$IMAGE" --vk "$VK" --vk-sha256 "$PIN" --own-image)

echo "verifiers in $DIST against $RCPT (mainnet from genesis to $RCPT_HEIGHT, image ${IMAGE:0:8}, key ${PIN:0:8})"

# ---- the CLI ----------------------------------------------------------------------------------
if [ -x "$V" ]; then
    out=$("${WRAP[@]}" "$V" "${K[@]}" "$RCPT" 2>&1); rc=$?
    if [ "$rc" = 2 ] && printf '%s\n' "$out" | grep -q '^SWIFTSYNC_VERIFY_FROM_GENESIS' \
       && printf '%s\n' "$out" | grep -q "engine proof verifies against image $IMAGE (mainnet) under the pinned key $PIN" \
       && printf '%s\n' "$out" | grep -q "tip $RCPT_TIP at height $RCPT_HEIGHT,"; then
        ok "CLI accepts the real proof: PROVEN FROM GENESIS, image ${IMAGE:0:8} under key ${PIN:0:8}, tip of block $RCPT_HEIGHT"
    else
        bad "CLI on the real proof: exit $rc, want 2 with FROM_GENESIS, image $IMAGE under key $PIN and tip $RCPT_TIP"
        printf '%s\n' "$out" | tail -3 | sed 's/^/       /'
    fi
    cli_refuses() {  # <what> <args...>
        local what=$1; shift
        out=$("$@" 2>&1); rc=$?
        if [ "$rc" = 1 ] && printf '%s\n' "$out" | grep -q '^SWIFTSYNC_VERIFY_FAIL'; then
            ok "CLI refuses $what"
        else
            bad "CLI did not refuse $what (exit $rc, want 1 with SWIFTSYNC_VERIFY_FAIL)"
        fi
    }
    cli_refuses "a flipped proof byte" "${WRAP[@]}" "$V" "${K[@]}" "$T/seal.hze"
    cli_refuses "a flipped journal byte" "${WRAP[@]}" "$V" "${K[@]}" "$T/tail.hze"
    cli_refuses "a wrong --expect tip" "${WRAP[@]}" "$V" "${K[@]}" --expect "$RCPT_HEIGHT:$(printf '%064d' 1)@$RCPT_HEIGHT" "$RCPT"
    cli_refuses "a key pin that is not the key's" "${WRAP[@]}" "$V" --network mainnet --image "$IMAGE" --vk "$VK" --vk-sha256 "$OTHERPIN" --own-image "$RCPT"
else
    bad "$V is missing or not executable"
fi

if [ "$CLI_ONLY" = 1 ]; then
    [ "$n" -ge 5 ] || { echo "FAIL only $n check(s) ran"; exit 1; }
    if [ "$fails" = 0 ]; then echo "all $n CLI check(s) passed"; exit 0; fi
    echo "$fails of $n CLI check(s) FAILED"; exit 1
fi

# ---- the WebAssembly module, through the glue that ships with it ------------------------------
if [ -f "$DIST/hazync-verify.wasm" ] && [ -f "$DIST/hazync-verify.js" ]; then
    # .mjs so Node reads the glue as the ES module it is, as a browser does with type="module".
    cp "$DIST/hazync-verify.js" "$T/glue.mjs"
    cat > "$T/run.mjs" <<'JS'
import fs from 'node:fs';
import { loadVerifier } from './glue.mjs';
const [wasm, real, seal, tail, imageHex, vkf, pin] = process.argv.slice(2);
const v = await loadVerifier(fs.readFileSync(wasm));
const vk = new Uint8Array(fs.readFileSync(vkf)), pinb = new Uint8Array(Buffer.from(pin, 'hex'));
const run = (f) => v.verify({ network: 'mainnet', image: 'product', receipt: new Uint8Array(fs.readFileSync(f)), imageHex, vk, pin: pinb, ownImage: true }).verdict;
console.log(`image ${v.imageId('mainnet') === imageHex ? 'published' : 'UNEXPECTED ' + v.imageId('mainnet')}`);
console.log(`real ${run(real)}`);
console.log(`builtin ${v.verify({ network: 'mainnet', image: 'product', receipt: new Uint8Array(fs.readFileSync(real)) }).verdict}`);
console.log(`seal ${run(seal)}`);
console.log(`tail ${run(tail)}`);
JS
    out=$(node "$T/run.mjs" "$DIST/hazync-verify.wasm" "$RCPT" "$T/seal.hze" "$T/tail.hze" "$IMAGE" "$VK" "$PIN" 2>&1); rc=$?
    want=$'image published\nreal from-genesis\nbuiltin from-genesis\nseal fail\ntail fail'
    if [ "$rc" = 0 ] && [ "$out" = "$want" ]; then
        ok "WASM (via hazync-verify.js): imageId is the published image, the real proof 'from-genesis' (given and built-in key), both tampered 'fail'"
    else
        bad "WASM did not give published / from-genesis / from-genesis / fail / fail (node exit $rc):"
        printf '%s\n' "$out" | tail -5 | sed 's/^/       /'
    fi
else
    bad "$DIST/hazync-verify.wasm or $DIST/hazync-verify.js is missing"
fi

# ---- the hosts that can run here --------------------------------------------------------------
# Probe with libzync-genesis-tip, which needs NO engine env. The old probe was `method-id`, which REFUSES (exit 1)
# with no engine set up — its documented contract (reproduce/host-release.sh's smoke relies on it) — so it skipped
# EVERY host and the verify-any accept/refuse checks below never ran (Fable rc.1 review, F6). A host that genuinely
# cannot execute here (a -cuda host on this GPU-less box) is skipped; the plain CPU host must run on any x86_64 box,
# so present-but-unrunnable is a failure, not a silent skip.
for h in "$DIST/hazync-host-x86_64-linux-gnu" "$DIST/hazync-host-x86_64-linux-gnu-cuda"; do
    [ -x "$h" ] || continue
    b=$(basename "$h")
    if ! timeout 120 "$h" libzync-genesis-tip >/dev/null 2>&1; then
        case "$b" in
            hazync-host-x86_64-linux-gnu) bad "$b is present but cannot execute here (libzync-genesis-tip failed): the CPU host must run on any x86_64 box" ;;
            *) echo "  --   $b cannot execute here (e.g. a -cuda host on a GPU-less box): its verify-any checks are skipped" ;;
        esac
        continue
    fi
    out=$(HAZYNC_ENGINE_VK=$VK HAZYNC_ENGINE_VK_PIN=$PIN timeout 300 "$h" verify-any "$RCPT" 1 2>&1)
    if printf '%s\n' "$out" | grep -q "^RANGE-OK lo=1 hi=$RCPT_HEIGHT .* image=$IMAGE "; then
        ok "$b verify-any accepts the real proof (RANGE-OK 1..$RCPT_HEIGHT, image ${IMAGE:0:8})"
    else
        bad "$b verify-any on the real proof: want RANGE-OK lo=1 hi=$RCPT_HEIGHT image=$IMAGE"
    fi
    out=$(HAZYNC_ENGINE_VK=$VK HAZYNC_ENGINE_VK_PIN=$PIN timeout 300 "$h" verify-any "$T/seal.hze" 1 2>&1)
    if printf '%s\n' "$out" | grep -q '^REJECT ' && ! printf '%s\n' "$out" | grep -q '^RANGE-OK'; then
        ok "$b verify-any refuses a flipped proof byte"
    else
        bad "$b verify-any did not refuse a tampered proof"
    fi
done

# Vacuity guard: a run that checked nothing must not read as a pass.
[ "$n" -ge 6 ] || { echo "FAIL only $n check(s) ran; the CLI and WASM cases alone are 6"; exit 1; }
if [ "$fails" = 0 ]; then echo "all $n verifier check(s) passed"; else echo "$fails of $n verifier check(s) FAILED — do not publish"; exit 1; fi
