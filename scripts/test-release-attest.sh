#!/usr/bin/env bash
# scripts/embeds-method-id.sh, the byte check that an id sits in a binary exactly once (#275).
#
# Until 30.11.2026 this also tested release.sh's step 4 CUDA-host attestation (the gate that sat under a staleness
# check and never ran, so v0.21.1 and v0.21.2 shipped only because the operator attested by hand). The engine release
# has no CUDA product host and no RISC Zero id to attest (CUTOVER C8): release.sh's step 4 now checks every staged
# asset against its record (scripts/release_records.py, tested by scripts/test-release-driver.sh), and that half of
# this test went with it. The byte check stays for scripts/check-dist.sh and tools/win-gui/publish_host_asset.sh.
#
#   scripts/test-release-attest.sh            # must PASS
#   scripts/test-release-attest.sh --control  # against a copy that accepts anything; must FAIL
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
CONTROL=0; [ "${1:-}" = "--control" ] && CONTROL=1
CANON=$(printf 'a1%.0s' $(seq 1 32))
OTHER=$(printf '%064d' 7)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
fails=0
check() { if [ "$1" = 1 ]; then echo "  ok   $2"; else echo "  FAIL $2"; fails=$((fails+1)); fi; }
hexfile() { python3 -c "import sys;open(sys.argv[1],'wb').write(bytes.fromhex(sys.argv[2]))" "$1" "$2"; }
E=./scripts/embeds-method-id.sh
if [ "$CONTROL" = 1 ]; then
    printf '#!/bin/sh\nexit 0\n' > "$T/embeds.sh"; chmod +x "$T/embeds.sh"; E="$T/embeds.sh"
    echo "CONTROL: a byte check that accepts anything -- the refusals below MUST fail"
fi

hexfile "$T/good" "deadbeef${CANON}cafe"
hexfile "$T/twice" "${CANON}00${CANON}"
hexfile "$T/wrong" "deadbeef${OTHER}cafe"
: > "$T/empty"
"$E" "$T/good" "$CANON";  check "$([ $? = 0 ] && echo 1)" "a binary carrying the id once: accepted"
"$E" "$T/wrong" "$CANON"; check "$([ $? = 1 ] && echo 1)" "a binary carrying a DIFFERENT id: refused"
"$E" "$T/empty" "$CANON"; check "$([ $? = 1 ] && echo 1)" "a binary carrying no id at all: refused"
"$E" "$T/twice" "$CANON"; check "$([ $? = 1 ] && echo 1)" "the id TWICE is refused, not rounded up to yes"
"$E" "$T/nope" "$CANON";  check "$([ $? = 1 ] && echo 1)" "a missing file: refused (not a pass by absence)"
"$E" "$T/good" "not-hex"; check "$([ $? = 1 ] && echo 1)" "a malformed id: refused"

if [ "$CONTROL" = 1 ]; then echo "CONTROL: $fails failure(s)"; else echo "$fails failure(s)"; fi
if [ "$CONTROL" = 1 ]; then [ "$fails" != 0 ]; else [ "$fails" = 0 ]; fi
