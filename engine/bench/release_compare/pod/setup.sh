#!/bin/bash
# On the pod (launch.sh sends it): unpack the bundle and check every binary and key against its record. Nothing is built.
# These hashes are the ones the recorded study used (engine/results/release_compare/RESULTS.md, 01.12.2026, for the
# v1.0.0-beta.1 notes), pinned so that study reproduces byte-for-byte. They are NOT the current release, and must not be
# bumped to a newer image: the recorded RISC Zero vs engine speed-ups are tied to these exact binaries. A later release's
# comparison is a new RESULTS.md with its own pins, not an edit here.
#   engine:     bundle/hzengine = the beta.1 release CUDA hzengine, HZ_SHA 5c055f58 (reproduce/hzengine.expected as of
#               that study); bundle/keys.tgz = core image b65280b6's keys (vk.bin = PIN 550a26cf, reproduce/engine-release.tsv then)
#   RISC Zero:  v0.27.1's hazync-host-x86_64-linux-gnu-cuda (image 46666b6f), downloaded from the release and checked
#               against the sha in v0.27.1's SHA256SUMS.txt (signature checked off the pod: GOODSIG 777FE81F...B928)
cd /workspace || exit 1
HZ_SHA=5c055f5839f99fdace651b3873c443595dc3f8bbeb6b71e68ca456cc9d1ff211
PIN=550a26cfe07426f174e07487a736d664f4bf469ea9554b3068c9538e00ade753
R0_SHA=5c858a5348d425ce16c51ac02c689361da71fa618e02f9057b00d1d3ff03108c
fail(){ echo "SETUP_FAIL $*"; exit 1; }
rm -rf bundle && mkdir bundle && tar xzf bundle.tgz -C bundle || fail "bundle does not unpack"
[ "$(sha256sum bundle/hzengine | cut -c1-64)" = "$HZ_SHA" ] || fail "hzengine is not the recorded release build"
chmod +x bundle/hzengine bundle/prove_loop.sh
rm -rf keys && mkdir keys && tar xzf bundle/keys.tgz -C keys && [ "$(sha256sum keys/vk.bin | cut -c1-64)" = "$PIN" ] \
  || fail "keys are not the published core record's"
ldd bundle/hzengine | grep -q 'not found' && fail "hzengine: $(ldd bundle/hzengine | grep 'not found' | tr '\n' ' ')"
curl -sSfL -o r0host https://github.com/hazync/hazync/releases/download/v0.27.1/hazync-host-x86_64-linux-gnu-cuda \
  || fail "v0.27.1 host download"
[ "$(sha256sum r0host | cut -c1-64)" = "$R0_SHA" ] || fail "the v0.27.1 host is not the release's"
chmod +x r0host
ldd r0host | grep -q 'not found' && fail "r0host: $(ldd r0host | grep 'not found' | tr '\n' ' ')"
./r0host method-id > r0_method_id.txt 2>&1; grep -q 46666b6f r0_method_id.txt || fail "r0host method id: $(tail -1 r0_method_id.txt)"
[ -x /usr/bin/time ] || { apt-get install -y -qq time >/dev/null 2>&1 || { apt-get update -qq >/dev/null 2>&1 && apt-get install -y -qq time >/dev/null 2>&1; }; }
nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv,noheader
echo "SETUP_OK"
