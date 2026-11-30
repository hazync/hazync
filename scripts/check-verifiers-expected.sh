#!/usr/bin/env bash
# Each file, named as its release asset, must be the bytes reproduce/verifiers.expected records for that asset
# (the verifier CLIs and the zAPP CLIs, built by reproduce/verifiers-release.sh; Fable f3 #4, 30.11.2026).
#
#   scripts/check-verifiers-expected.sh <file>...    # exit 0 iff every file is its asset's recorded hash
#
# A file whose name has no record fails (no pass by absence). release-sign.yml makes the same comparison itself (it
# runs no tree code in the job that holds the key).
set -uo pipefail
[ "$#" -gt 0 ] || { echo "usage: $0 <file>..." >&2; exit 2; }
REC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/reproduce/verifiers.expected"
[ -s "$REC" ] || { echo "$0: no $REC" >&2; exit 1; }
bad=0
for f in "$@"; do
    a=$(basename "$f")
    want=$(awk -v a="$a" '$1 !~ /^#/ && $1 == a {print $2}' "$REC")
    if [[ ! "$want" =~ ^[0-9a-f]{64}$ ]]; then
        echo "$a: reproduce/verifiers.expected has no hash for it" >&2; bad=1; continue
    fi
    got=$(sha256sum "$f" 2>/dev/null | cut -c1-64)
    if [ "$got" = "$want" ]; then
        echo "$a: ${got:0:16} = reproduce/verifiers.expected"
    else
        echo "$a: ${got:-missing} is not reproduce/verifiers.expected's ${want:0:16} (not reproducible, or the record is stale)" >&2; bad=1
    fi
done
exit "$bad"
