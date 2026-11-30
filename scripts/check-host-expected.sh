#!/usr/bin/env bash
# Each file, named as its release asset, must be the bytes reproduce/host.expected records for that asset (the Linux
# product host, built by reproduce/host-release.sh; 30.11.2026). The pattern of scripts/check-verifiers-expected.sh.
#
#   scripts/check-host-expected.sh <file>...    # exit 0 iff every file is its asset's recorded hash
#
# A file whose name has no record fails (no pass by absence). release-sign.yml makes the same comparison itself (it
# runs no tree code in the job that holds the key).
set -uo pipefail
[ "$#" -gt 0 ] || { echo "usage: $0 <file>..." >&2; exit 2; }
REC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/reproduce/host.expected"
[ -s "$REC" ] || { echo "$0: no $REC" >&2; exit 1; }
bad=0
for f in "$@"; do
    a=$(basename "$f")
    want=$(awk -v a="$a" '$1 !~ /^#/ && $1 == a {print $2}' "$REC")
    if [[ ! "$want" =~ ^[0-9a-f]{64}$ ]]; then
        echo "$a: reproduce/host.expected has no hash for it" >&2; bad=1; continue
    fi
    got=$(sha256sum "$f" 2>/dev/null | cut -c1-64)
    if [ "$got" = "$want" ]; then
        echo "$a: ${got:0:16} = reproduce/host.expected"
    else
        echo "$a: ${got:-missing} is not reproduce/host.expected's ${want:0:16} (not reproducible, or the record is stale)" >&2; bad=1
    fi
done
exit "$bad"
