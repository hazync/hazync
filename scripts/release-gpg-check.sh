#!/usr/bin/env bash
# Is <sig> a GOOD signature over <file> by the maintainer key? (Fable f3 #5, 30.11.2026)
#
#   scripts/release-gpg-check.sh <file.asc> <file> [fingerprint]
#     exit 0  good: gpg exits 0, GOODSIG, and a VALIDSIG whose signing key or primary key is the pinned fingerprint,
#             and no BADSIG / ERRSIG / EXPSIG / EXPKEYSIG / REVKEYSIG line
#     exit 1  anything else while the key IS in this keyring: a bad signature, a signature by another key, an expired
#             or revoked key, a malformed .asc, a missing file
#     exit 3  the key is NOT in this keyring: nothing was verified (said, not hidden)
#
# The fingerprint defaults to SECURITY.md's 777FE81F8CC077FD3D08055E852C2B3190F5B928. GNUPGHOME is honoured (the tests
# use throwaway keyrings).
#
# Why: release.sh used to run `gpg --verify ... && ok || echo "could not verify PGP locally"`, so a BAD signature and a
# missing key printed the same line and the script went on to "DONE ... signed, verified". Whether the key is present
# is asked separately (gpg --list-keys), not read from the signature's status: a signature by ANOTHER key reads
# NO_PUBKEY too, and that must be a failure when the maintainer key is right here.
set -uo pipefail
ASC="${1:?usage: $0 <file.asc> <file> [fingerprint]}"; F="${2:?usage: $0 <file.asc> <file> [fingerprint]}"
FPR="${3:-777FE81F8CC077FD3D08055E852C2B3190F5B928}"
[[ "$FPR" =~ ^[0-9A-F]{40}$ ]] || { echo "not a fingerprint: '$FPR'" >&2; exit 1; }
command -v gpg >/dev/null || { echo "gpg is not installed: nothing verified" >&2; exit 3; }
if ! gpg --batch --with-colons --list-keys "$FPR" 2>/dev/null | grep -q "^fpr:.*:$FPR:"; then
    echo "the maintainer key $FPR is not in this keyring: the signature was NOT verified here" >&2
    exit 3
fi
[ -s "$ASC" ] && [ -f "$F" ] || { echo "missing: $ASC or $F" >&2; exit 1; }
rc=0
st=$(LC_ALL=C gpg --batch --status-fd 1 --verify "$ASC" "$F" 2>/dev/null) || rc=$?
fields() { awk -v k="$1" '$1 == "[GNUPG:]" && $2 == k' <<< "$st"; }
bad=$(awk '$1 == "[GNUPG:]" && ($2 == "BADSIG" || $2 == "ERRSIG" || $2 == "EXPSIG" || $2 == "EXPKEYSIG" || $2 == "REVKEYSIG")' <<< "$st")
# VALIDSIG <signing key fpr> <date> <timestamp> <expire> <version> <reserved> <algo> <hash> <class> [<primary key fpr>]
valid=$(fields VALIDSIG | awk -v f="$FPR" '$3 == f || $NF == f')
if [ "$rc" = 0 ] && [ -z "$bad" ] && [ -n "$(fields GOODSIG)" ] && [ -n "$valid" ]; then
    echo "good signature by $FPR"
    exit 0
fi
echo "NOT a good signature by $FPR (gpg exit $rc):" >&2
grep '^\[GNUPG:\] \(GOODSIG\|VALIDSIG\|BADSIG\|ERRSIG\|EXPSIG\|EXPKEYSIG\|REVKEYSIG\|NO_PUBKEY\|NODATA\)' <<< "$st" | sed 's/^/       /' >&2
exit 1
