#!/bin/bash
# pod_boot.sh <release TAG | local> <key pin> <bundle sha256> [hzengine sha256]: on the pod, from /workspace (run_card.py
# copies it there with the files it names). Prints one marker per step that passed; run_card.py accepts the boot only
# when every one is there, as whole lines (sponsor_bot.boot_accepted's rule):
#   SHA_OK     the prover binary is the one asked for: release, each file checked against want.txt (the lines of the
#              release manifest whose signature run_card.py verified locally) BEFORE anything downloaded runs, as
#              sponsor_bot's engine boot; local, the uploaded hzengine's SHA-256 is the one run_card.py computed
#   KEYS_OK    the key directory's vk.bin is the pinned key
#   CUDART_OK  the CUDA runtime the binary links is there (a static build needs none; else NVIDIA's cuda-cudart-12-9)
#   BUNDLE_OK  the block bundle arrived whole (its SHA-256) and unpacked
#   GPU_OK     a real proof on this card: the bundle's first block proved and verified (the warm-up; not timed)
# engine.env (HZ, KEYS, LD_LIBRARY_PATH) is what pod_run.sh sources.
W=${WORKSPACE:-/workspace}; cd "$W" || exit 1     # WORKSPACE: test_run_card.py runs this on a simulated pod
SRC=${1:?release TAG or local}; PIN=${2:?key pin}; BSHA=${3:?bundle sha256}; HSHA=${4:-}
# GeForce cards on this image: CUDA's forward-compat libraries break the driver (sponsor_bot BOOT_SH)
nvidia-smi --query-gpu=name --format=csv,noheader | grep -q GeForce && for d in /usr/local/cuda*/compat; do [ -d "$d" ] && mv "$d" "${d}.disabled"; done
ldconfig 2>/dev/null
if [ "$SRC" = local ]; then
  [ -n "$HSHA" ] && [ "$(sha256sum hzengine | cut -c1-64)" = "$HSHA" ] || { echo "SHA_BAD hzengine is not the uploaded binary"; exit 3; }
  rm -rf keys && mkdir keys && tar -xzf keys.tgz -C keys || { echo "KEYS_BAD keys.tgz does not unpack"; exit 4; }
else
  fetch_verified() {
    local f=$1 w _
    w=$(awk -v f="$f" '{n=$2; sub(/^\*/, "", n)} n == f {print $1; exit}' want.txt)
    [ ${#w} = 64 ] || { echo "SHA_BAD $f is not in want.txt"; exit 3; }
    for _ in 1 2 3; do
      [ -s "$f" ] && [ "$(sha256sum "$f" | cut -c1-64)" = "$w" ] && return 0
      rm -f "$f" "$f.tmp"
      curl -fsSL -o "$f.tmp" "https://github.com/hazync/hazync/releases/download/$SRC/$f" && mv "$f.tmp" "$f"
    done
    [ -s "$f" ] && [ "$(sha256sum "$f" | cut -c1-64)" = "$w" ] && return 0
    echo "SHA_BAD $f"; exit 3
  }
  for f in hazync-engine-x86_64-linux-gnu-cuda hazync-keys-core.tar.gz; do fetch_verified "$f"; done
  cp hazync-engine-x86_64-linux-gnu-cuda hzengine
  rm -rf keys && mkdir keys && tar -xzf hazync-keys-core.tar.gz -C keys || { echo "KEYS_BAD the key tarball does not unpack"; exit 4; }
fi
chmod +x hzengine
echo SHA_OK
[ "$(sha256sum keys/vk.bin 2>/dev/null | cut -c1-64)" = "$PIN" ] || { echo "KEYS_BAD keys/vk.bin is not the pinned key"; exit 4; }
echo KEYS_OK
CL=""
if ldd ./hzengine | grep -q 'libcudart.*not found'; then
  CL=/usr/local/cuda-12.9/targets/x86_64-linux/lib
  [ -e $CL/libcudart.so.12 ] || { apt-get install -y -qq cuda-cudart-12-9 >/dev/null 2>&1 || { apt-get update -qq >/dev/null 2>&1 && apt-get install -y -qq cuda-cudart-12-9 >/dev/null 2>&1; }; }
  [ -e $CL/libcudart.so.12 ] || { curl -fsSL -o cuda-keyring.deb https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2204/x86_64/cuda-keyring_1.1-1_all.deb && dpkg -i cuda-keyring.deb >/dev/null 2>&1 && apt-get update -qq >/dev/null 2>&1 && apt-get install -y -qq cuda-cudart-12-9 >/dev/null 2>&1; }
  [ -e $CL/libcudart.so.12 ] || { echo CUDART_BAD; exit 5; }
fi
printf 'HZ=%s\nKEYS=%s\nexport LD_LIBRARY_PATH=%s${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}\n' "$W/hzengine" "$W/keys" "$CL" > engine.env
# shellcheck source=/dev/null
. ./engine.env
ldd ./hzengine | grep -q 'not found' && { echo "CUDART_BAD $(ldd ./hzengine | grep 'not found' | head -1)"; exit 5; }
echo CUDART_OK
[ "$(sha256sum bundle.tgz | cut -c1-64)" = "$BSHA" ] || { echo "BUNDLE_BAD sha256"; exit 6; }
rm -rf bundle && mkdir bundle && tar -xzf bundle.tgz -C bundle && [ -f bundle/blocks.tsv ] || { echo "BUNDLE_BAD does not unpack"; exit 6; }
echo BUNDLE_OK
first=$(awk -F'\t' 'NR == 2 {print $1}' bundle/blocks.tsv)
s=$(date +%s)
timeout 1200 ./hzengine prove-block --dir keys --export "bundle/export/$first" --out warmup > warmup.log 2>&1 \
  && ./hzengine verify --dir keys --proof warmup/block >> warmup.log 2>&1 \
  && echo "GPU_OK" || echo "GPU_BAD $(tail -1 warmup.log | cut -c1-160)"
echo "warmup $first $(( $(date +%s) - s )) s (not a measurement: first CUDA start on this pod)"
rm -rf warmup
