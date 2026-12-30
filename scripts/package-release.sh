#!/bin/bash
# Assemble the release artifacts other than the product host (scripts/release.sh builds that) and the two CI-built
# `sign` assets (release-sign.yml), each in its pinned container where it has one. (Fable f3 #15: this header used to
# say "the artifacts that do NOT need the fixed-path container"; since the engine release it runs both container
# builds, below.)
#
#   hazync-worker       the Proof Party contributor CLI (hint -> prove -> submit; #37 removed claims)
#   hazync-verify.wasm  the browser verifier (swiftsync-verify-wasm, the libzync verifier)
#   hazync-verify.js    the JavaScript glue a page needs to load that module (raw ABI, no wasm-bindgen)
#
# Each belongs on the release and in the signed SHA256SUMS. The worker especially: it holds the
# contributor's ed25519 signing key and decides what is submitted under their name, so shipping it
# unsigned — or, as before, not shipping it at all and telling people to clone — is the worst option
# on the list.
#
# THE ENGINE RELEASE (28.11.2026, engine/RELEASE_TOOLING.md; the user: "full package", every zAPP CLI and wasm
# module ships, in the signed manifest). Also staged here:
#   hazync-verify-x86_64-linux-gnu        the libzync verifier CLI and every zAPP CLI, x86_64, built by
#   hazync-zapp-<name>-x86_64-linux-gnu   reproduce/verifiers-release.sh (the pinned container, `git archive` of HEAD,
#                                         an empty cargo home) into $OUT/.verifiers, or taken from VERIFIERS_DIR=<a
#                                         previous such --out dir>; either way it must name THIS commit, match its
#                                         SHA256SUMS, its VERIFIERS_BUILD's image line the commit's Dockerfile, and
#                                         its bytes reproduce/verifiers.expected (Fable f3 #4); HAZYNC_SKIP_CLIS=1 skips
#   hazync-zapp-<name>.wasm / .js         every zAPP's browser module (its build.sh, the pinned container, clean and
#                                         published required) and its glue
#   hazync-keys-<name>.tar.gz             each published image's key files, exported by reproduce/engine-ids.sh
#                                         (EXPORT_KEYS=1, IMAGES = the record names) into $OUT/.engine-keys, or taken
#                                         from ENGINE_KEYS_ROOT=<a previous such --out dir>; either way checked against
#                                         reproduce/engine-release.tsv and packed by scripts/pack-keys.sh (sorted,
#                                         owner 0, mode 0644, mtime 0, gzip -n)
#   hazync-engine-x86_64-linux-gnu[-cuda] hzengine CPU and CUDA 12.9, built by reproduce/hzengine-release.sh (the
#                                         pinned container) into $OUT/.hzengine, or taken from HZENGINE_DIR=<a previous
#                                         such --out dir>; either way it must name THIS commit and match its SHA256SUMS,
#                                         its HZENGINE_BUILD's image / arch / patch / lock lines the commit's files, and
#                                         its bytes reproduce/hzengine.expected
# Anything this machine cannot make is SKIPPED with a line on stderr naming what is missing; scripts/release.sh's
# exact-set check then refuses the release, so a skip can never ship a short set.
#
# ⛔ NOTHING INHERITED FROM THE OPERATOR'S SHELL CHANGES WHAT IS BUILT (Fable f3 #4, #9, #10, 30.11.2026). Each build
# below honours development knobs from the environment, and a release used to inherit them unseen:
#   IMAGE, HAZYNC_VERIFIER_TOOLCHAIN           the old build-linux-verifier.sh's base image and Rust (gone: the CLIs
#                                              come from reproduce/verifiers-release.sh, which has no such knob; still
#                                              removed: IMAGE was prover/build-release.sh's knob too, until it became
#                                              reproduce/host-release.sh plus staging, 30.11.2026)
#   HZENGINE_BIN, KEEP_KEYS, KEEP_VMEXE        reproduce/engine-ids.sh: HZENGINE_BIN builds the keys with ANY hzengine
#   HAZYNC_WASM_WRITE_LOCK, _DRY_RUN,          the wasm build.sh files: WRITE_LOCK and DRY_RUN exit 0 WITHOUT building,
#   _IN_CONTAINER, _TOOLCHAIN, _WITH_C         so the copy below took whatever an earlier build left in target/;
#                                              IN_CONTAINER builds with the host's own toolchain
# Each build runs with them removed, and every staged wasm module must be the one its README pins
# (wasm_sha_is_the_readmes, scripts/zapp-checks.sh), as CI requires of its own build.
# HAZYNC_WASM_ALLOW_LOCAL_IMAGE=1 stays the one explicit override (a locally built wasm image); the pin check holds
# either way.
NO_DEV_ENV=(env -u IMAGE -u HAZYNC_VERIFIER_TOOLCHAIN -u HZENGINE_BIN -u KEEP_KEYS -u KEEP_VMEXE
            -u HAZYNC_WASM_WRITE_LOCK -u HAZYNC_WASM_DRY_RUN -u HAZYNC_WASM_IN_CONTAINER -u HAZYNC_WASM_TOOLCHAIN
            -u HAZYNC_WASM_WITH_C)
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
# shellcheck source=zapp-checks.sh
. scripts/zapp-checks.sh
OUT="${OUT:-$PWD/dist}"
mkdir -p "$OUT"

# ---- worker -------------------------------------------------------------------------------------
# A single-file Python script with no imports outside the stdlib except `cryptography` (for ed25519),
# so "packaging" is a copy. Renamed to hazync-worker on the release: `hazync` alone is too generic a
# name to drop into someone's PATH, and it must match the `hazync-*` download glob in release-sign.yml.
python3 -c "import ast,sys; ast.parse(open('coordinator/hazync').read())" \
    || { echo "::error::coordinator/hazync does not parse — refusing to ship it"; exit 1; }
cp coordinator/hazync "$OUT/hazync-worker"
chmod +x "$OUT/hazync-worker"

# Stamp the release into the SHIPPED copy (#293). The source keeps VERSION = "dev", because a
# checkout is not a release and saying so is the honest answer; only the artifact claims a version.
# That is what makes drift impossible: nothing to bump by hand, so nothing to forget.
#
# ⛔ ASSERT THE STAMP LANDED. A `sed` that matches nothing exits 0, and the release would then ship a
# binary reporting "dev" for ever — a silent failure of the exact mechanism built to end silent
# failures. TAG is optional: running this script by hand leaves "dev", which is correct.
if [ -n "${TAG:-}" ]; then
    sed -i "s|^VERSION = \"dev\"$|VERSION = \"${TAG#v}\"|" "$OUT/hazync-worker"
    grep -q "^VERSION = \"${TAG#v}\"$" "$OUT/hazync-worker" \
        || { echo "::error::could not stamp VERSION=${TAG#v} into hazync-worker — did the line move?"; exit 1; }
    python3 -c "import ast,sys; ast.parse(open('$OUT/hazync-worker').read())" \
        || { echo "::error::hazync-worker does not parse after stamping"; exit 1; }
fi

# It must run. A syntax check passes on a script whose entry point is broken, and the first thing a
# contributor does is run it — `--help` exercises argument handling and the discovery path without
# touching the network or claiming anything.
"$OUT/hazync-worker" --help >/dev/null 2>&1 \
    || "$OUT/hazync-worker" 2>&1 | head -1 | grep -qi hazync \
    || { echo "::error::hazync-worker does not run"; exit 1; }

# ---- coordinator + fleet launcher -----------------------------------------------------------------
# Everything a person DOWNLOADS AND EXECUTES should be covered by SHA256SUMS.txt.asc, and two things
# were not:
#
#   * `run-workers.sh` — CONTRIBUTING fetched it from raw.githubusercontent, unsigned, on the line
#     immediately after boasting that hazync-worker is "a SIGNED release artifact". HTTPS gives
#     transport security and GitHub's word; it does not give the release signature the same paragraph
#     is selling. This is the script that launches the fleet.
#   * `server.py` — hazync#69 is about third parties running their OWN coordinator, and there was no
#     documented way to get it at all except cloning the repo.
#
# Both are plain scripts, so packaging is a copy — but a copy that lands in the manifest.
python3 -c "import ast,sys; ast.parse(open('coordinator/server.py').read())" \
    || { echo "::error::coordinator/server.py does not parse — refusing to ship it"; exit 1; }
cp coordinator/server.py "$OUT/hazync-coordinator.py"

bash -n coordinator/run-workers.sh \
    || { echo "::error::coordinator/run-workers.sh does not parse — refusing to ship it"; exit 1; }
cp coordinator/run-workers.sh "$OUT/hazync-run-workers.sh"
chmod +x "$OUT/hazync-run-workers.sh"

# ---- sample proof -------------------------------------------------------------------------------
# A real proof BY the published core image (mainnet 1..200, from genesis) — the very fixture release.sh
# itself verifies the staged verifiers against (step 4/7b/8, FX=swiftsync-verify/tests/data/engine200).
# Shipping it lets a stranger verify a proof with ONLY the download, before the public board is live at
# 1.0.0: the engine stranger test's step 3 and the README's "verify a proof" command. release_records.py
# checks it byte-for-byte against the commit's fixture.
cp swiftsync-verify/tests/data/engine200/proof.hze "$OUT/hazync-sample-proof.hze"

# Named `hazync-*` deliberately: release-sign.yml downloads the release assets by that glob, so an
# asset outside it is published and then silently left out of the signed manifest — the exact failure
# step 7 of release.sh exists to catch.

# ---- browser verifier ---------------------------------------------------------------------------
# The libzync verifier (swiftsync-verify-wasm): the same library as the CLI, built byte-reproducibly by
# its build.sh. It has a raw ABI, so a page cannot use the .wasm without the glue that frames the
# input and reads the verdict back: ship it beside the module, under the same `hazync-verify` name, so
# it is in the signed manifest too. The glue takes the module's bytes or a fetch() of any URL, so the
# rename costs a page nothing.
cp swiftsync-verify-wasm/swiftsync-verify.js "$OUT/hazync-verify.js"
# build.sh runs in the pinned container reproduce/wasm.Dockerfile: the host needs docker, cargo (>= 1.78, to read the
# crate graph), python3 and git, and NO wasm32 target of its own (the container brings Rust and its target).
if command -v docker >/dev/null && command -v cargo >/dev/null && command -v python3 >/dev/null && command -v git >/dev/null; then
    # a release builds from the committed sources in the PUBLISHED build image only (reproduce/wasm-image.digests);
    # HAZYNC_WASM_ALLOW_LOCAL_IMAGE=1 in the environment is the explicit override for a locally built image
    "${NO_DEV_ENV[@]}" HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1 ./swiftsync-verify-wasm/build.sh >/dev/null
    cp swiftsync-verify-wasm/target/wasm32-unknown-unknown/release/swiftsync_verify_wasm.wasm "$OUT/hazync-verify.wasm"
    wasm_sha_is_the_readmes "$OUT/hazync-verify.wasm" swiftsync-verify-wasm/README.md >/dev/null \
        || { rm -f "$OUT/hazync-verify.wasm"; echo "::error::the staged hazync-verify.wasm is not the module swiftsync-verify-wasm/README.md pins" >&2; exit 1; }
else
    echo "! skipping hazync-verify.wasm — swiftsync-verify-wasm/build.sh needs docker, cargo, python3 and git on this machine" >&2
fi

# ---- the engine release: zAPP CLIs and wasm modules, key tarballs, hzengine ------------------------------------
skip() { echo "! skipping $1 — $2" >&2; }
# name : CLI crate dir : CLI bin : wasm dir (- when the zAPP has no wasm module yet) : wasm file : glue
ZAPPS="assume:zapps/assume/cli:zapp-assume:zapps/assume/wasm:zapp_assume_wasm.wasm:zapp-assume.js
deposit:zapps/deposit/cli:zapp-deposit:zapps/deposit/wasm:zapp_deposit_wasm.wasm:zapp-deposit.js
headers:zapps/headers/cli:zapp-headers:zapps/headers/wasm:zapp_headers_wasm.wasm:zapp-headers.js
hints:zapps/hints/cli:zapp-hints:zapps/hints/wasm:zapp_hints_wasm.wasm:zapp-hints.js
liveness:zapps/liveness/cli:zapp-liveness:zapps/liveness/wasm:zapp_liveness_wasm.wasm:zapp-liveness.js
statement:zapps/statement/cli:zapp-statement:zapps/statement/wasm:zapp_statement_wasm.wasm:zapp-statement.js
utreexo:zapps/utreexo/cli:zapp-utreexo:zapps/utreexo/wasm:zapp_utreexo_wasm.wasm:zapp-utreexo.js
zeroconf:zapps/zeroconf/cli:zapp-zeroconf:zapps/zeroconf/wasm:zapp_zeroconf_wasm.wasm:zapp-zeroconf.js"
HAVE_WASM_TOOLS=0
command -v docker >/dev/null && command -v cargo >/dev/null && command -v python3 >/dev/null && command -v git >/dev/null && HAVE_WASM_TOOLS=1
# The verifier CLIs (x86_64; the aarch64 verifier is release-sign.yml's): one reproduce/verifiers-release.sh run of
# this commit, or VERIFIERS_DIR=<a previous such --out dir>, checked as hzengine is below.
CLIS=$(./reproduce/verifiers-release.sh --list | awk '$1 ~ /-x86_64-linux-gnu$/ {print $1}' | tr '\n' ' ')
VD="${VERIFIERS_DIR:-}"
if [ "${HAZYNC_SKIP_CLIS:-0}" = 1 ]; then
    for a in $CLIS; do skip "$a" "HAZYNC_SKIP_CLIS=1"; done
elif [ -z "$VD" ] && ! command -v docker >/dev/null; then
    for a in $CLIS; do skip "$a" "reproduce/verifiers-release.sh needs docker (or VERIFIERS_DIR=<its --out dir>)"; done
else
    if [ -z "$VD" ]; then
        VD="$OUT/.verifiers"
        "${NO_DEV_ENV[@]}" HAZYNC_VERIFIERS_ASSETS="$CLIS" ./reproduce/verifiers-release.sh --out "$VD" >/dev/null \
            || { echo "::error::reproduce/verifiers-release.sh did not build the verifier CLIs" >&2; exit 1; }
    fi
    # taken or built, it must be the container route's output for THIS commit, in THIS commit's image, unaltered, and
    # the bytes this tree records
    head=$(git rev-parse HEAD)
    [ "$(sed -n 's/^commit //p' "$VD/VERIFIERS_BUILD" 2>/dev/null)" = "$head" ] \
        || { echo "::error::$VD/VERIFIERS_BUILD does not name this commit (${head:0:12}): not this release's verifier build" >&2; exit 1; }
    want_img="image reproduce/verifiers.Dockerfile $(git show HEAD:reproduce/verifiers.Dockerfile | sha256sum | cut -c1-64)"
    grep -qxF "$want_img" "$VD/VERIFIERS_BUILD" \
        || { echo "::error::$VD/VERIFIERS_BUILD was not built in this commit's reproduce/verifiers.Dockerfile" >&2; exit 1; }
    (cd "$VD" && sha256sum -c --quiet SHA256SUMS) || { echo "::error::$VD does not match its SHA256SUMS" >&2; exit 1; }
    for a in $CLIS; do
        [ -x "$VD/$a" ] || { echo "::error::$VD/$a is missing" >&2; exit 1; }
        ./scripts/check-verifiers-expected.sh "$VD/$a" >/dev/null \
            || { echo "::error::$a is not reproduce/verifiers.expected's: refusing to stage it" >&2; exit 1; }
        ./scripts/check-glibc-floor.sh "$VD/$a" >/dev/null || { echo "::error::$a needs a newer glibc than the hosts" >&2; exit 1; }
        # it must run: the verifier and every zAPP CLI answer no arguments with their usage and exit 1 (a FAIL), never
        # a crash (101, a signal) or a missing loader (126/127); release.sh's step 4 runs the verifier on real proofs
        rc=0; "$VD/$a" >/dev/null 2>&1 < /dev/null || rc=$?
        [ "$rc" = 1 ] || { echo "::error::$a does not run (no arguments: exit $rc, want 1)" >&2; exit 1; }
        install -m 0755 "$VD/$a" "$OUT/$a"
    done
fi
while IFS=: read -r name _crate _bin wdir wfile glue; do
    [ -n "$name" ] || continue
    if [ "$wdir" = - ]; then
        skip "hazync-zapp-$name.wasm" "the $name zAPP has no wasm module yet (engine/RELEASE_TOOLING.md)"
        continue
    fi
    cp "$wdir/$glue" "$OUT/hazync-zapp-$name.js"
    if [ "$HAVE_WASM_TOOLS" = 1 ]; then
        "${NO_DEV_ENV[@]}" HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1 "./$wdir/build.sh" >/dev/null \
            || { echo "::error::the $name zAPP wasm module did not build" >&2; exit 1; }
        cp "$wdir/target/wasm32-unknown-unknown/release/$wfile" "$OUT/hazync-zapp-$name.wasm"
        wasm_sha_is_the_readmes "$OUT/hazync-zapp-$name.wasm" "$wdir/README.md" >/dev/null \
            || { rm -f "$OUT/hazync-zapp-$name.wasm"; echo "::error::the staged hazync-zapp-$name.wasm is not the module $wdir/README.md pins" >&2; exit 1; }
    else
        skip "hazync-zapp-$name.wasm" "its build.sh needs docker, cargo, python3 and git on this machine"
    fi
done <<< "$ZAPPS"

# The key tarballs: one per published record (reproduce/engine-release.tsv, written at the Stage 4 freeze).
REC=reproduce/engine-release.tsv
KEYFILES="sdk.pk agg.vk openvm.toml guest.vmexe baseline.json image.json vk.bin"
KR="${ENGINE_KEYS_ROOT:-}"
if [ ! -f "$REC" ]; then
    skip "hazync-keys-*.tar.gz" "$REC does not exist (no engine image is published yet: Stage 4)"
elif [ -z "$KR" ] && ! command -v docker >/dev/null; then
    skip "hazync-keys-*.tar.gz" "reproduce/engine-ids.sh needs docker (or ENGINE_KEYS_ROOT=<its EXPORT_KEYS=1 --out dir>)"
else
    if [ -z "$KR" ]; then
        # the container route: every record's image built from this commit, its key files exported
        KR="$OUT/.engine-keys"
        names=$(awk '$1 !~ /^#/ && NF {print $1}' "$REC" | tr '\n' ' ')
        # a fresh cargo volume: a kept one's extracted sources are reused without re-hashing (review round 5)
        "${NO_DEV_ENV[@]}" HAZYNC_ENGINE_FRESH=1 IMAGES="$names" EXPORT_KEYS=1 ./reproduce/engine-ids.sh --out "$KR" >/dev/null \
            || { echo "::error::reproduce/engine-ids.sh did not build the images' keys ($names)" >&2; exit 1; }
    fi
    while read -r name _net id pin; do
        case "$name" in ''|\#*) continue ;; esac
        d="$KR/$name"
        for f in $KEYFILES; do [ -s "$d/$f" ] || { echo "::error::$d/$f is missing or empty" >&2; exit 1; }; done
        # the key directory must BE the record: the image id from its image.json, the pin from its vk.bin
        got=$(python3 -c "import json,hashlib,sys;i=json.load(open(sys.argv[1]));print(hashlib.sha256(bytes.fromhex(i['exe']+i['vm'])).hexdigest())" "$d/image.json")
        [ "$got" = "$id" ] || { echo "::error::$d/image.json gives image ${got:0:8}, the $name record is ${id:0:8}" >&2; exit 1; }
        [ "$(sha256sum "$d/vk.bin" | cut -c1-64)" = "$pin" ] || { echo "::error::$d/vk.bin is not the $name record's pinned key" >&2; exit 1; }
        # and the record must be the ids CI reproduces (reproduce/engine-ids.expected): the same image id, and the
        # shipped guest.vmexe the program that id was built from (review round 5)
        exp=$(awk -v n="$name" '$1 == n' reproduce/engine-ids.expected)
        [ -n "$exp" ] || { echo "::error::$name is not in reproduce/engine-ids.expected" >&2; exit 1; }
        [ "$(awk '{print $2}' <<< "$exp")" = "$id" ] || { echo "::error::the $name record's image ${id:0:8} is not reproduce/engine-ids.expected's" >&2; exit 1; }
        want_vmexe=$(awk '{for (i = 3; i < NF; i++) if ($i == "vmexe") print $(i + 1)}' <<< "$exp")
        [ -n "$want_vmexe" ] && [ "$(sha256sum "$d/guest.vmexe" | cut -c1-64)" = "$want_vmexe" ] \
            || { echo "::error::$d/guest.vmexe is not the program reproduce/engine-ids.expected records for $name" >&2; exit 1; }
        # and the record's key pin the one CI reproduces with the id (engine-ids.expected's "pin" field; review round 5)
        want_pin=$(awk '{for (i = 3; i < NF; i++) if ($i == "pin") print $(i + 1)}' <<< "$exp")
        [ -n "$want_pin" ] && [ "$want_pin" = "$pin" ] \
            || { echo "::error::the $name record's key pin ${pin:0:8} is not reproduce/engine-ids.expected's (${want_pin:0:8})" >&2; exit 1; }
        # reproducible: the same files give the same bytes on any machine (scripts/pack-keys.sh)
        ./scripts/pack-keys.sh "$d" "$OUT/hazync-keys-$name.tar.gz" || { echo "::error::could not pack $d" >&2; exit 1; }
    done < "$REC"
fi

# hzengine: the release build of THIS commit (reproduce/hzengine-release.sh, the pinned container), CPU and CUDA 12.9.
HZD="${HZENGINE_DIR:-}"
if [ -z "$HZD" ] && ! command -v docker >/dev/null; then
    skip "hazync-engine-x86_64-linux-gnu[-cuda], hazync-engine-build.txt" "reproduce/hzengine-release.sh needs docker (or HZENGINE_DIR=<its --out dir>)"
else
    if [ -z "$HZD" ]; then
        HZD="$OUT/.hzengine"
        HAZYNC_HZENGINE_FRESH=1 ./reproduce/hzengine-release.sh --out "$HZD" >/dev/null \
            || { echo "::error::reproduce/hzengine-release.sh did not build hzengine" >&2; exit 1; }
    fi
    # taken or built, it must be the container route's output for THIS commit, unaltered
    head=$(git rev-parse HEAD)
    [ "$(sed -n 's/^commit //p' "$HZD/HZENGINE_BUILD" 2>/dev/null)" = "$head" ] \
        || { echo "::error::$HZD/HZENGINE_BUILD does not name this commit (${head:0:12}): not this release's hzengine build" >&2; exit 1; }
    (cd "$HZD" && sha256sum -c --quiet SHA256SUMS) || { echo "::error::$HZD does not match its SHA256SUMS" >&2; exit 1; }
    # ...and built by THIS commit's recipe (review round 5): HZENGINE_BUILD and SHA256SUMS sit in the same directory as
    # the binaries, so a binary from any recipe would pass the two checks above with sidecars written to match. Its
    # image, patch, lock and arch lines must be what the commit's files give (git show HEAD:..., not the working tree).
    hzb_want=$(mktemp); hzb_got=$(mktemp)
    {   echo "image reproduce/hzengine.Dockerfile + hzengine-nvcc.sh $( { git show HEAD:reproduce/hzengine.Dockerfile; git show HEAD:reproduce/hzengine-nvcc.sh; } | sha256sum | cut -c1-64)"
        echo "cuda_arch $(git show HEAD:reproduce/hzengine-release.sh | sed -n 's/^CUDA_ARCH_PIN=//p') nvcc_threads $(git show HEAD:reproduce/hzengine-release.sh | sed -n 's/^NVCC_THREADS_PIN=//p')"
        git ls-tree --name-only HEAD engine/ci/ | grep '\.patch$' | LC_ALL=C sort | while read -r f; do
            echo "patch $(basename "$f") $(git show "HEAD:$f" | sha256sum | cut -c1-64)"; done
        echo "lock $(git show HEAD:reproduce/engine-locks/hzengine-release.Cargo.lock | sha256sum | cut -c1-64)"; } > "$hzb_want"
    grep -E '^(image|cuda_arch|patch|lock) ' "$HZD/HZENGINE_BUILD" > "$hzb_got" || true
    diff "$hzb_want" "$hzb_got" >&2 || { rm -f "$hzb_want" "$hzb_got"; echo "::error::$HZD/HZENGINE_BUILD's image / arch / patch / lock lines are not this commit's (above: < the commit, > the build)" >&2; exit 1; }
    rm -f "$hzb_want" "$hzb_got"
    # ...and the bytes this tree records (reproduce/hzengine.expected): the same binaries on any machine
    for asset in hazync-engine-x86_64-linux-gnu hazync-engine-x86_64-linux-gnu-cuda; do
        want=$(awk -v a="$asset" '$1 == a {print $2}' reproduce/hzengine.expected 2>/dev/null)
        [[ "$want" =~ ^[0-9a-f]{64}$ ]] || { echo "::error::reproduce/hzengine.expected has no hash for $asset" >&2; exit 1; }
        [ "$(sha256sum "$HZD/$asset" 2>/dev/null | cut -c1-64)" = "$want" ] \
            || { echo "::error::$HZD/$asset is not reproduce/hzengine.expected's ${want:0:16} (not reproducible, or the record is stale)" >&2; exit 1; }
    done
    for asset in hazync-engine-x86_64-linux-gnu hazync-engine-x86_64-linux-gnu-cuda; do
        src="$HZD/$asset"
        [ -x "$src" ] || { echo "::error::$src is not an executable" >&2; exit 1; }
        grep -q "  $asset\$" "$HZD/SHA256SUMS" || { echo "::error::$asset is not in $HZD/SHA256SUMS" >&2; exit 1; }
        ./scripts/check-glibc-floor.sh "$src" || { echo "::error::$src needs a newer glibc than the hosts" >&2; exit 1; }
        # the CPU build must run here; a CUDA build needs the driver's libcuda, so only its bytes are checked on a
        # GPU-less box (the container ran it against the driver stub)
        if [ "$asset" = hazync-engine-x86_64-linux-gnu ]; then
            "$src" --help >/dev/null 2>&1 || { echo "::error::$src --help failed" >&2; exit 1; }
        fi
        install -m 0755 "$src" "$OUT/$asset"
    done
    # the recipe record, checked above against this commit's files: shipped (and signed) beside the binaries
    install -m 0644 "$HZD/HZENGINE_BUILD" "$OUT/hazync-engine-build.txt"
fi

# The header chain's input for `hazync headers` (menu 6, 30.12.2026): every header 0..975,278 as the headers zAPP's guest
# reads it, 78 MB. Made from a node by engine/gpu-gate/make-header-stream.sh, which checks it against
# engine/gpu-gate/SHA256SUMS; checked again here, and the worker pins the same hash (HDR_STREAM_PIN).
HS="${HEADERS_STREAM:-engine/gpu-gate/headers_0_975278.stream}"
hs_want=$(awk '$2 == "headers_0_975278.stream" {print $1}' engine/gpu-gate/SHA256SUMS)
hs_pin=$(sed -n 's/^HDR_STREAM_PIN = "\([0-9a-f]\{64\}\)".*/\1/p' coordinator/hazync)
[ "$hs_want" = "$hs_pin" ] || { echo "::error::coordinator/hazync's HDR_STREAM_PIN is not engine/gpu-gate/SHA256SUMS's headers file" >&2; exit 1; }
if [ ! -f "$HS" ]; then
    skip "hazync-headers-0-975278.stream" "no $HS (engine/gpu-gate/make-header-stream.sh makes it from a node, or HEADERS_STREAM=<file>)"
else
    [ "$(sha256sum "$HS" | cut -c1-64)" = "$hs_want" ] || { echo "::error::$HS is not the pinned headers file" >&2; exit 1; }
    install -m 0644 "$HS" "$OUT/hazync-headers-0-975278.stream"
fi

echo "packaged into $OUT:"
# List everything this script stages, not a subset. A summary that under-reports is how an asset gets
# dropped without anyone noticing — the operator reads the summary, not the source.
for f in hazync-worker hazync-coordinator.py hazync-run-workers.sh hazync-sample-proof.hze hazync-verify-x86_64-linux-gnu hazync-verify.wasm hazync-verify.js \
         hazync-zapp-* hazync-keys-* hazync-headers-0-975278.stream hazync-engine-x86_64-linux-gnu hazync-engine-x86_64-linux-gnu-cuda hazync-engine-build.txt; do
    for g in "$OUT"/$f; do
        [ -f "$g" ] && printf '  %-40s %10d bytes  %s\n' "$(basename "$g")" "$(stat -c%s "$g")" "$(sha256sum "$g" | cut -c1-16)"
    done
done
echo
echo "Upload these to the release BEFORE publishing — release-sign.yml signs whatever is attached"
echo "when the release is published, and will not pick up anything added afterwards."
