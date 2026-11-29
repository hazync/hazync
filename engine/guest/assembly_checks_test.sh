#!/bin/bash
# assembly_checks_test.sh: the engine assembly scripts' checks are explicit and cannot be optimised away (review R4-4
# L-2). Each case must be REFUSED (non-zero exit): a missing anchor, edit 4's structural guard, and every script run
# under PYTHONOPTIMIZE=1. Needs only this checkout. Exit 0 when every case is refused and the controls pass.
set -u
HERE=$(cd "$(dirname "$0")" && pwd); E=$(cd "$HERE/.." && pwd); R=$(cd "$E/.." && pwd)
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
fail=0
want() { # <name> <expect: ok|refused> <command...>; a refusal must name its reason (a check of the scripts, not a crash)
    local n=$1 w=$2; shift 2
    out=$("$@" 2>&1); rc=$?
    v=ok; [ $rc = 0 ] || v=refused
    if [ "$v" = refused ] && ! echo "$out" | grep -q "refuses to run under python -O\|anchor not unique / missing\|edit 4: main's closing brace"; then
        v="refused for another reason"
    fi
    [ "$v" = "$w" ] && echo "ok    $n: $v" || { echo "WRONG $n: $v (want $w) :: $(echo "$out" | tail -2)"; fail=1; }
}
fresh() { rm -rf "$T/src"; cp -r "$R/prover/methods/guest/src" "$T/src"; cp "$R/libzync/src/coinlog.rs" "$T/coinlog.rs"; }
G=$R/prover/methods/guest/src/main.rs; C=$R/libzync/src/coinlog.rs
fresh
want "edits.py on the product's main.rs (control)" ok python3 "$HERE/edits.py" "$T/src/main.rs" "$T/coinlog.rs"
fresh
want "edits.py under PYTHONOPTIMIZE=1" refused env PYTHONOPTIMIZE=1 python3 "$HERE/edits.py" "$T/src/main.rs" "$T/coinlog.rs"
cmp -s "$G" "$T/src/main.rs" && echo "ok    (and it wrote nothing)" || { echo "WRONG it wrote main.rs"; fail=1; }
want "edits.py under python3 -O" refused python3 -O "$HERE/edits.py" "$T/src/main.rs" "$T/coinlog.rs"
fresh; sed 's/^mod liftx_hint;$/mod liftx_hint_moved;/' "$G" > "$T/src/main.rs"
want "edits.py, an anchor missing (edit 3)" refused python3 "$HERE/edits.py" "$T/src/main.rs" "$T/coinlog.rs"
fresh; python3 - "$G" "$T/src/main.rs" <<'PY'
import sys
s = open(sys.argv[1]).read(); i = s.index("\nfn main() {"); j = s.index("\n}\n", i)
# a column-0 `}` inside main, followed by indented code: finalize() would land mid-body
open(sys.argv[2], "w").write(s[:j] + "\n}\n    let _hz_after = 0;" + s[j:])
PY
cp "$C" "$T/coinlog.rs"
want "edits.py, main's first column-0 brace mid-body (edit 4)" refused python3 "$HERE/edits.py" "$T/src/main.rs" "$T/coinlog.rs"
cp "$C" "$T/coinlog.rs"
want "coinlog_ovm.py (control)" ok python3 "$HERE/coinlog_ovm.py" "$T/coinlog.rs"
cp "$C" "$T/coinlog.rs"
want "coinlog_ovm.py under PYTHONOPTIMIZE=1" refused env PYTHONOPTIMIZE=1 python3 "$HERE/coinlog_ovm.py" "$T/coinlog.rs"
printf 'fn f() {}\n' > "$T/coinlog.rs"
want "coinlog_ovm.py, its anchors missing" refused python3 "$HERE/coinlog_ovm.py" "$T/coinlog.rs"
want "check_xver_provenance.py under PYTHONOPTIMIZE=1" refused env PYTHONOPTIMIZE=1 python3 "$HERE/check_xver_provenance.py" "$T" "$T" "$T"
want "assemble.sh (core) under PYTHONOPTIMIZE=1" refused env PYTHONOPTIMIZE=1 "$HERE/assemble.sh" "$T/asm"
want "zapps/assemble_guest.sh zeroconf under PYTHONOPTIMIZE=1" refused env PYTHONOPTIMIZE=1 "$E/zapps/assemble_guest.sh" zeroconf "$T/zc"
want "zapps/assemble_guest.sh hints under PYTHONOPTIMIZE=1" refused env PYTHONOPTIMIZE=1 "$E/zapps/assemble_guest.sh" hints "$T/hi"
want "zapps/headers/assemble.sh under PYTHONOPTIMIZE=1" refused env PYTHONOPTIMIZE=1 "$E/zapps/headers/assemble.sh" "$T/hd"
want "zapps/assemble_guest.sh zeroconf (control)" ok "$E/zapps/assemble_guest.sh" zeroconf "$T/zc"
want "zapps/headers/assemble.sh (control)" ok "$E/zapps/headers/assemble.sh" "$T/hd"
[ $fail = 0 ] && echo "ASSEMBLY_CHECKS_PASS" || { echo "ASSEMBLY_CHECKS_FAIL"; exit 1; }
