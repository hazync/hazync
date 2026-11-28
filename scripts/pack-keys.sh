#!/bin/bash
# pack-keys.sh <key dir> <out.tar.gz>: an engine image's key tarball, the layout release-sign.yml checks
# (engine/RELEASE_TOOLING.md): exactly the seven key files below, plain names, regular files, nothing else.
# Reproducible: the same seven files give the same bytes on any machine and under any umask (sorted names, owner and
# group 0, mode 0644, mtime 0, GNU format, gzip -9 without a name or time). Used by reproduce/engine-ids.sh
# (EXPORT_KEYS=1) and scripts/package-release.sh.
set -euo pipefail
[ $# = 2 ] || { echo "usage: $0 <key dir> <out.tar.gz>" >&2; exit 2; }
D=$1; OUTF=$2
KEYFILES="agg.vk baseline.json guest.vmexe image.json openvm.toml sdk.pk vk.bin"
for f in $KEYFILES; do
    [ -f "$D/$f" ] && [ ! -L "$D/$f" ] && [ -s "$D/$f" ] || { echo "$0: $D/$f is missing, empty or not a regular file" >&2; exit 1; }
done
# shellcheck disable=SC2086  # KEYFILES is a fixed list of plain names
tar --sort=name --owner=0 --group=0 --numeric-owner --mode=0644 --mtime=@0 --format=gnu -cf - -C "$D" $KEYFILES \
    | gzip -9 -n > "$OUTF.tmp"
mv -f "$OUTF.tmp" "$OUTF"
