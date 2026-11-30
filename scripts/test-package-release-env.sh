#!/usr/bin/env bash
# scripts/package-release.sh builds what the tree pins, whatever the operator's shell exports (Fable f3 #4, #9, #10).
#
# Runs the real package-release.sh in a scratch tree where every build it calls is a stub that records the environment
# it was given and behaves like the real one: a wasm build.sh given HAZYNC_WASM_WRITE_LOCK (or _DRY_RUN) exits 0
# WITHOUT building, so the copy that follows takes a stale module from target/. Checks:
#   - with the development knobs exported (IMAGE, HAZYNC_VERIFIER_TOOLCHAIN, HZENGINE_BIN, KEEP_KEYS, KEEP_VMEXE,
#     HAZYNC_WASM_WRITE_LOCK, _DRY_RUN, _IN_CONTAINER, _TOOLCHAIN, _WITH_C) no build sees any of them, and the staged
#     modules are the freshly built, pinned ones;
#   - a build whose module is not its README's pin is refused and nothing of it is staged.
#
#   scripts/test-package-release-env.sh             # must PASS
#   scripts/test-package-release-env.sh --control   # the script with the scrub and the pin check taken out: MUST FAIL
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
CONTROL=0; [ "${1:-}" = "--control" ] && CONTROL=1
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
fails=0
check() { if [ "$1" = 1 ]; then echo "  ok   $2"; else echo "  FAIL $2"; fails=$((fails+1)); fi; }
KNOBS="IMAGE HAZYNC_VERIFIER_TOOLCHAIN HZENGINE_BIN KEEP_KEYS KEEP_VMEXE HAZYNC_WASM_WRITE_LOCK HAZYNC_WASM_DRY_RUN HAZYNC_WASM_IN_CONTAINER HAZYNC_WASM_TOOLCHAIN HAZYNC_WASM_WITH_C"

R=$T/repo; mkdir -p "$R/scripts" "$R/coordinator" "$R/reproduce" "$T/bin"
if [ "$CONTROL" = 1 ]; then
    # the script as it was: no scrub, no pin check
    sed -e 's/"\${NO_DEV_ENV\[@\]}" //' -e 's/^    wasm_sha_is_the_readmes .*\\$/    true \\/' -e 's/^        wasm_sha_is_the_readmes .*\\$/        true \\/' \
        scripts/package-release.sh > "$R/scripts/package-release.sh"
    echo "CONTROL: package-release.sh without the environment scrub and the pin check -- the checks below MUST fail"
else
    cp scripts/package-release.sh "$R/scripts/"
fi
cp scripts/zapp-checks.sh "$R/scripts/"
printf '#!/usr/bin/env python3\nVERSION = "dev"\ndef main():\n    print("hazync worker")\nmain()\n' > "$R/coordinator/hazync"
chmod +x "$R/coordinator/hazync"
echo 'print("coordinator")' > "$R/coordinator/server.py"; printf '#!/bin/sh\n' > "$R/coordinator/run-workers.sh"
# the stubs: each records the knobs it can see (one "NAME=value" per line) in $T/env.<who>
record() { cat <<SH
for k in $KNOBS; do [ -z "\${!k+x}" ] || echo "\$k=\${!k}"; done >> "$T/env.$1"
SH
}
{ echo '#!/bin/bash'; record verifier; echo 'printf "#!/bin/sh\nexit 1\n" > "$2"; chmod +x "$2"'; } > "$R/scripts/build-linux-verifier.sh"
# a wasm build.sh: <dir> <file>: WRITE_LOCK / DRY_RUN exit 0 without building (as the real ones); otherwise write the
# module, the pinned bytes unless the dir has a BREAK file
wasm_stub() {
    local dir=$1 file=$2 who=$3
    mkdir -p "$R/$dir/target/wasm32-unknown-unknown/release"
    { echo '#!/bin/bash'; record "$who"
      echo '[ -z "${HAZYNC_WASM_WRITE_LOCK:-}${HAZYNC_WASM_DRY_RUN:-}" ] || exit 0'
      echo 'cd "$(dirname "$0")"'
      echo "if [ -f BREAK ]; then echo unpinned > target/wasm32-unknown-unknown/release/$file; else echo fresh-$who > target/wasm32-unknown-unknown/release/$file; fi"
    } > "$R/$dir/build.sh"; chmod +x "$R/$dir/build.sh"
    echo "stale-$who" > "$R/$dir/target/wasm32-unknown-unknown/release/$file"      # an earlier build's leftover
    printf '| sha256 (this commit, `./build.sh`) | `%s` |\n' "$(echo "fresh-$who" | sha256sum | cut -c1-64)" > "$R/$dir/README.md"
}
wasm_stub swiftsync-verify-wasm swiftsync_verify_wasm.wasm verify
echo '// glue' > "$R/swiftsync-verify-wasm/swiftsync-verify.js"
for n in assume deposit headers hints liveness statement utreexo zeroconf; do
    wasm_stub "zapps/$n/wasm" "zapp_${n}_wasm.wasm" "$n"; echo "// $n glue" > "$R/zapps/$n/wasm/zapp-$n.js"
done
# engine-ids.sh: records, then exports nothing (package-release then stops at the missing key files, after the call)
echo 'core mainnet 00 00' > "$R/reproduce/engine-release.tsv"
{ echo '#!/bin/bash'; record engine-ids; echo 'exit 0'; } > "$R/reproduce/engine-ids.sh"; chmod +x "$R"/reproduce/*.sh "$R"/scripts/*.sh
for c in docker cargo; do printf '#!/bin/sh\nexit 0\n' > "$T/bin/$c"; chmod +x "$T/bin/$c"; done

run() {   # run [VAR=value...]: package-release.sh with the knobs exported
    rm -f "$T"/env.*; rm -rf "$R/dist"
    (cd "$R" && env PATH="$T/bin:$PATH" IMAGE=evil:latest HAZYNC_VERIFIER_TOOLCHAIN=nightly HZENGINE_BIN=/tmp/evil-hzengine \
        KEEP_KEYS=1 KEEP_VMEXE=1 HAZYNC_WASM_WRITE_LOCK=1 HAZYNC_WASM_DRY_RUN=1 HAZYNC_WASM_IN_CONTAINER=1 \
        HAZYNC_WASM_TOOLCHAIN=nightly HAZYNC_WASM_WITH_C=1 "$@" bash scripts/package-release.sh) > "$T/log" 2>&1
}
run
seen=$(cat "$T"/env.* 2>/dev/null)
check "$([ -f "$T/env.verifier" ] && [ -f "$T/env.engine-ids" ] && [ -f "$T/env.hints" ] && echo 1)" "every build stub ran"
check "$([ -z "$seen" ] && echo 1)" "no build saw an exported development knob (seen: $(echo $seen | cut -c1-120))"
check "$([ "$(cat "$R/dist/hazync-verify.wasm" 2>/dev/null)" = fresh-verify ] && echo 1)" "hazync-verify.wasm is the freshly built module, not target/'s leftover"
check "$([ "$(cat "$R/dist/hazync-zapp-hints.wasm" 2>/dev/null)" = fresh-hints ] && echo 1)" "hazync-zapp-hints.wasm is the freshly built module, not target/'s leftover"
touch "$R/zapps/deposit/wasm/BREAK"
run HAZYNC_WASM_WRITE_LOCK= HAZYNC_WASM_DRY_RUN=
check "$([ ! -e "$R/dist/hazync-zapp-deposit.wasm" ] && grep -q "hazync-zapp-deposit.wasm is not the module" "$T/log" && echo 1)" "a zAPP module that is not its README's pin is refused, and not staged"
rm "$R/zapps/deposit/wasm/BREAK"; touch "$R/swiftsync-verify-wasm/BREAK"
run HAZYNC_WASM_WRITE_LOCK= HAZYNC_WASM_DRY_RUN=
check "$([ ! -e "$R/dist/hazync-verify.wasm" ] && grep -q "hazync-verify.wasm is not the module" "$T/log" && echo 1)" "a core verifier module that is not its README's pin is refused, and not staged"

if [ "$CONTROL" = 1 ]; then
    if [ "$fails" -ge 4 ]; then echo "CONTROL OK: $fails checks fail without the fix, as they must"; exit 0; fi
    echo "CONTROL BROKEN: only $fails failed -- this test proves nothing"; exit 1
fi
[ "$fails" = 0 ] && echo PASS || { echo "FAIL ($fails)"; tail -20 "$T/log"; }
[ "$fails" = 0 ] || exit 1
exit 0
