#!/bin/bash
# check_xver_provenance_test.sh [script]: the provenance check's refusals (review R1-5 #1, R4-2 F3), on synthetic
# lineage / keys / records dirs. Default script: ./check_xver_provenance.py beside this file; pass another (e.g. an
# older revision's copy) to see what it accepts. Exit 0 when every case gives the expected verdict.
set -u
HERE=$(cd "$(dirname "$0")" && pwd)
S=${1:-$HERE/check_xver_provenance.py}
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
IMG=00112233445566778899aabbccddeeff00112233445566778899aabbccddeeff
PIN=e2519a33fb7193e64596e6b2ec1904ae13d35f7b9dcf33d9a84907afeff405ba
words=$(python3 -c "import struct;print(', '.join(hex(w) for w in struct.unpack('<8I', bytes.fromhex('$IMG'))))")
pinb=$(python3 -c "print(', '.join(hex(b) for b in bytes.fromhex('$PIN')))")
keyat() { # <"" | v2.0.2 | both>: where the carried key file sits
    rm -rf "$T/keys"; mkdir -p "$T/keys/v2.0.2"
    case $1 in both) touch "$T/keys/$PIN.vk" "$T/keys/v2.0.2/$PIN.vk";; *) touch "$T/keys/$1/$PIN.vk";; esac
}
keyat ""
lineage() { # <file name>: one lineage file handing over across versions from IMG under PIN
    rm -rf "$T/lin"; mkdir -p "$T/lin"
    printf 'pub const LINEAGE: &[crate::handover_pin::Handover] = &[Handover { image: [%s], first_height: 100, verifier: [%s] }];\n' "$words" "$pinb" > "$T/lin/$1"
}
record() { # <openvm field json> <test true|false>
    rm -rf "$T/rec"; mkdir -p "$T/rec"
    printf '{"image": "%s", "key_pin": "%s"%s, "test": %s}\n' "$IMG" "$PIN" "$1" "$2" > "$T/rec/$IMG.json"
}
fail=0
case_() { # <name> <expect 0|1>
    out=$(python3 "$S" "$T/lin" "$T/keys" "$T/rec" 2>&1); rc=$?
    v=accepted; [ $rc = 0 ] || v=refused
    w=accepted; [ "$2" = 0 ] || w=refused
    [ "$v" = "$w" ] && echo "ok    $1: $v" || { echo "WRONG $1: $v (want $w) :: $out"; fail=1; }
}
lineage main.rs; record ', "openvm": "v2.1.0", "deferral_fold": true' false;  case_ "a released v2.1.0 predecessor"  0
lineage main.rs; record ', "openvm": "v2.1.0"' false;  case_ "a released record without deferral_fold (Fable L6)" 1
lineage main.rs; record ', "openvm": "v2.1.0", "deferral_fold": false' false;  case_ "deferral_fold false (Fable L6)" 1
lineage main.rs; record ', "openvm": "v2.0.2"' false;  case_ "a NON-test v2.0.2 record (R4-2 F3)"               1
lineage main.rs; record ', "openvm": "v2.0.0"' false;  case_ "a NON-test v2.0.0 record"                         1
lineage main.rs; record '' false;                      case_ "a NON-test record without an openvm version"      1
lineage main.rs; record ', "openvm": "2.1"' false;     case_ "a NON-test record with an unparseable version"    1
keyat v2.0.2
lineage test.rs; record ', "openvm": "v2.0.2"' true;   case_ "a test v2.0.2 record, used by lineage/test.rs"    0
lineage main.rs; record ', "openvm": "v2.1.0", "deferral_fold": true' false;  case_ "a v2.1.0 record whose key sits under v2.0.2/ (R5)" 1
keyat ""
lineage test.rs; record ', "openvm": "v2.0.2"' true;   case_ "a v2.0.2 record whose key sits at the top (R5)"   1
keyat both
lineage main.rs; record ', "openvm": "v2.1.0", "deferral_fold": true' false;  case_ "the key in both places (R5)"                      1
keyat ""
lineage main.rs; record ', "openvm": "v2.0.2"' true;   case_ "a test record used by a published lineage"        1
lineage main.rs; record ', "openvm": "v3.0.0", "deferral_fold": true' false;  case_ "a released v3.0.0 predecessor"  0
# SAME_ZKVM pins (Fable f1 L6, 30.11.2026): checked on every assembly, keys dir "-" when none are carried
same() { # <file name> <verifier text>
    rm -rf "$T/lin"; mkdir -p "$T/lin"
    printf 'pub const LINEAGE: &[crate::handover_pin::Handover] = &[crate::handover_pin::Handover { image: [%s], first_height: 974_000, verifier: %s }];\n' "$words" "$2" > "$T/lin/$1"
}
case_k() { # <name> <expect 0|1> <keys dir>
    out=$(python3 "$S" "$T/lin" "$3" "$T/rec" 2>&1); rc=$?
    v=accepted; [ $rc = 0 ] || v=refused
    w=accepted; [ "$2" = 0 ] || w=refused
    [ "$v" = "$w" ] && echo "ok    $1: $v" || { echo "WRONG $1: $v (want $w) :: $out"; fail=1; }
}
same main.rs crate::handover_pin::SAME_ZKVM; record ', "openvm": "v2.1.0", "deferral_fold": true' false; case_k "SAME_ZKVM from a released image with the fold" 0 -
same main.rs crate::handover_pin::SAME_ZKVM; record ', "openvm": "v2.1.0"' false;    case_k "SAME_ZKVM from a released image without deferral_fold (L6)" 1 -
same main.rs crate::handover_pin::SAME_ZKVM; rm -rf "$T/rec"; mkdir -p "$T/rec";      case_k "SAME_ZKVM from an image with no record (L6)" 1 -
same main.rs "[$(python3 -c "print(', '.join(['0']*32))")]";                           case_k "SAME_ZKVM written as 32 zero bytes, no record (L6)" 1 -
same test.rs SAME_ZKVM;                                                                case_k "SAME_ZKVM in lineage/test.rs with no record (a rehearsal)" 0 -
same main.rs SAME_ZKVM; record ', "openvm": "v2.1.0"' true;                            case_k "SAME_ZKVM from a TEST record in a published lineage" 1 -
same main.rs crate::handover_pin::OTHER;                                               case_k "a verifier form the check cannot parse" 1 -
lineage main.rs; record ', "openvm": "v2.1.0", "deferral_fold": true' false;           case_k "a cross-version pin with no keys dir (-)" 1 -
rm -rf "$T/lin"; mkdir -p "$T/lin"; printf 'pub const LINEAGE: &[crate::handover_pin::Handover] = &[];\n' > "$T/lin/main.rs"
case_k "empty lineages, no keys (every plain assembly)" 0 -
case_k "empty lineages with a keys dir (keys carried for nothing)" 1 "$T/keys"
# under -O the script refuses to run at all (review R4-4 L-2)
lineage main.rs; record ', "openvm": "v2.1.0"' false
PYTHONOPTIMIZE=1 python3 "$S" "$T/lin" "$T/keys" "$T/rec" > /dev/null 2>&1 && { echo "WRONG under PYTHONOPTIMIZE=1: ran"; fail=1; } || echo "ok    under PYTHONOPTIMIZE=1: refused to run"
[ $fail = 0 ] && echo "PROVENANCE_TEST_PASS" || { echo "PROVENANCE_TEST_FAIL"; exit 1; }
