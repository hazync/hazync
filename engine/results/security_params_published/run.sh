#!/usr/bin/env bash
# ROADMAP 4.4 on the PUBLISHED images: stark-backend's SoundnessCalculator (engine/host/examples/soundness.rs) on
# every key of each released hazync-keys-<image>.tar.gz, after checking the tarball against
# reproduce/engine-release.tsv (key pin = SHA-256 of vk.bin; image id = SHA-256(exe || vm) from image.json).
#   run.sh <hazync checkout at the release commit> <dir holding hazync-keys-*.tar.gz> <work dir>
# Builds the example in the checkout (cargo build --release --locked --example soundness), writes
# <work dir>/soundness_published.out. Run 02.12.2026 on hazync-coord as
#   taskset -c 0-7 nice -n 10 run.sh /root/secparams-published/src /root/hz-beta1/dist /root/secparams-published
set -euo pipefail
src=$1 dist=$2 work=$3
tsv="$src/reproduce/engine-release.tsv"
(cd "$src/engine/host" && cargo build --release --locked --example soundness)
bin="$src/engine/host/target/release/examples/soundness"
out="$work/soundness_published.out"
: > "$out"
while read -r name net id pin; do
    case $name in ''|'#'*) continue ;; esac
    d="$work/keys/$name"; rm -rf "$d"; mkdir -p "$d"
    tar xzf "$dist/hazync-keys-$name.tar.gz" -C "$d"
    got_pin=$(sha256sum "$d/vk.bin" | cut -d' ' -f1)
    got_id=$(python3 -c 'import json,sys,hashlib; j=json.load(open(sys.argv[1])); print(hashlib.sha256(bytes.fromhex(j["exe"])+bytes.fromhex(j["vm"])).hexdigest())' "$d/image.json")
    [ "$got_pin" = "$pin" ] || { echo "$name: vk.bin $got_pin != pin $pin" >&2; exit 1; }
    [ "$got_id" = "$id" ] || { echo "$name: image id $got_id != $id" >&2; exit 1; }
    { echo "\$ soundness hazync-keys-$name.tar.gz ($net, image ${id:0:8}, pin ${pin:0:8}: both match the tsv)"
      "$bin" "$d" "$d/vk.bin"
      echo; } >> "$out"
done < "$tsv"
cat "$out"
