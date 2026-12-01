#!/usr/bin/env bash
# release.sh will not publish a CUDA host that has not proved real blocks on real GPUs (20.11.2026).
#
# v0.26.1 and v0.27.0 shipped a Linux CUDA host that segfaulted on its first GPU step; every release check was a
# BYTE check on a box with no GPU. Step 4b now requires the real-GPU gate's markers (scripts/release_gpu_gate.py)
# for EXACTLY the staged files. This runs release.sh's OWN step 4b (cut out of the script, as test-release-attest.sh
# does for step 4) against a fake dist/ -- no network, no GPU, no build:
#   refused: no marker; a marker for another prover sha256 (incl. a prover rebuilt after the gate); another verifier or
#            key tarball; another image; result FAIL; no Blackwell card; no pre-Blackwell card; no Windows marker; a
#            Windows marker for another zip.   proceeds: both markers right.   dry run: reports, does not die.
# The engine release (28.11.2026): the gate reads reproduce/engine-release.tsv and engine/gpu-gate, which exist only
# after the Stage 4 freeze; this test gives it its own (HAZYNC_TEST_ENGINE_RELEASE_TSV, HAZYNC_TEST_GPU_GATE_FIXTURES).
# Plus the recorded host: release.sh stages a product host only when it is reproduce/host.expected's bytes
# (scripts/check-host-expected.sh), built by reproduce/host-release.sh (it replaced the clean-build stamp, 30.11.2026).
#
#   scripts/test-release-gpu-gate.sh            # must PASS
#   scripts/test-release-gpu-gate.sh --control  # step 4b's refusal made non-fatal in a COPY: must FAIL
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
CONTROL=0; [ "${1:-}" = "--control" ] && CONTROL=1
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
# the engine records and gate fixtures of this test (synthetic; only their shape and sha256s matter to step 4b)
CANON=$(printf '%064d' 3); HPIN=$(printf '%064d' 4)
printf 'core mainnet %s %s\nheaders mainnet %s %s\n' "$CANON" "$HPIN" "$(printf '%064d' 5)" "$(printf '%064d' 6)" > "$T/engine-release.tsv"
mkdir -p "$T/gate"; echo x > "$T/gate/export_170.tgz"; echo y > "$T/gate/state_169.json"; echo z > "$T/gate/hdr.stream.gz"
printf 'b170 block core export_170.tgz 170 %s state_169.json DEMO\nhdr headers headers hdr.stream.gz 975278 %s - OK\n' \
    "$(printf '%064d' 1)" "$(printf '%064d' 2)" > "$T/gate/GATE"
(cd "$T/gate" && sha256sum export_170.tgz state_169.json hdr.stream.gz > SHA256SUMS)
export HAZYNC_TEST_ENGINE_RELEASE_TSV="$T/engine-release.tsv" HAZYNC_TEST_GPU_GATE_FIXTURES="$T/gate"
fails=0
check() { if [ "$1" = 1 ]; then echo "  ok   $2"; else echo "  FAIL $2"; fails=$((fails+1)); fi; }

R="$T/release.sh"; cp scripts/release.sh "$R"
if [ "$CONTROL" = 1 ]; then
    python3 - "$R" <<'PY'
import sys
p = sys.argv[1]; s = open(p).read()
a = s.index('step "4b.'); b = s.index('DRY RUN COMPLETE')
blk = s[a:b].replace('    die "no real-GPU evidence', '    echo "no real-GPU evidence')
open(p, "w").write(s[:a] + blk + s[b:])
PY
    echo "CONTROL: step 4b's refusal made non-fatal -- the refusal checks below MUST fail"
fi

# ---- structure: 4b sits between the artifact checks and publishing, on the path every publish takes --------------
lno() { grep -n -m1 -F -- "$1" "$R" | cut -d: -f1; }
l_ver=$(lno './scripts/check-release-verifiers.sh "$DIST"'); l_4b=$(lno 'step "4b.'); l_dry=$(lno 'DRY RUN COMPLETE')
l_5=$(lno 'step "5. tag and publish"'); l_create=$(lno 'gh release create')
check "$([ -n "$l_4b" ] && [ "$l_ver" -lt "$l_4b" ] && [ "$l_4b" -lt "$l_dry" ] && [ "$l_dry" -lt "$l_5" ] && [ "$l_5" -lt "$l_create" ] && echo 1)" \
      "step 4b runs after the verifier checks and before the dry-run exit, the tag and the upload"
check "$(sed -n "${l_4b},${l_dry}p" "$R" | grep -q 'release_gpu_gate.py check --dist "$DIST" --image "$ENGINE_CANON"' && echo 1)" \
      "step 4b asks release_gpu_gate.py check about \$DIST and the release's engine core image"

# ---- release.sh's own step 4b, against a fake dist ----------------------------------------------------------------
BLOCK=$(sed -n "/^step \"4b\./,/DRY RUN COMPLETE/p" "$R" | sed '$d')
D="$T/dist"; mkdir -p "$D"
head -c 8192 /dev/urandom > "$D/hazync-engine-x86_64-linux-gnu-cuda"
head -c 4096 /dev/urandom > "$D/hazync-verify-x86_64-linux-gnu"
head -c 4096 /dev/urandom > "$D/hazync-zapp-headers-x86_64-linux-gnu"
head -c 2048 /dev/urandom > "$D/hazync-keys-core.tar.gz"
head -c 2048 /dev/urandom > "$D/hazync-keys-headers.tar.gz"
python3 -c "import zipfile,os,sys; z=zipfile.ZipFile(sys.argv[1],'w'); z.writestr('hzengine.exe', os.urandom(2048)); z.writestr('cudart64_12.dll', b'd'); z.close()" "$D/hazync-engine-x86_64-windows-cuda.zip"
HEAD_SHA=$(printf '%040d' 7)
run4b() {   # run4b <dry 0|1> [tag] -> output; REACHED_PUBLISH printed only if 4b let it through
    {   echo 'die() { echo "FAIL  $*" >&2; exit 1; }; ok() { echo "  ok   $*"; }; step() { echo "=== $* ==="; }'
        echo "DIST='$D'; ENGINE_CANON='$CANON'; DRY=$1; TAG=${2:-v0.0.0-test}; HEAD_SHA='$HEAD_SHA'"
        printf '%s\n' "$BLOCK"
        echo 'echo REACHED_PUBLISH'
    } > "$T/step4b.sh"
    bash "$T/step4b.sh" 2>&1
}
mk() {   # mk <linux|windows> <python dict edits...>: write a marker that is right for the fake dist, then edit it
    python3 - "$D" "$CANON" "$HEAD_SHA" "$@" <<'PY'
import hashlib, json, os, sys
sys.path.insert(0, "scripts")
import release_gpu_gate as g
d, canon, commit, kind, *edits = sys.argv[1:]
sha = lambda n: hashlib.sha256(open(os.path.join(d, n), "rb").read()).hexdigest()
gb = g.gate_blocks()
blocks = [{"label": e["label"], "height": e["height"], "verified": True, "receipt_sha256": "ab" * 32} for e in gb]
staged = {n: sha(n) for n in sum(g.staged_needs(gb), [])}
run = lambda name, cc: {"gpu_name": name, "compute_cap": cc, "host_sha256_on_pod": sha(g.CUDA_ASSET),
                        "keys_ok": True, "terminated": True, "blocks": blocks}
if kind == "linux":
    m = {"schema": 1, "kind": "linux-cuda", "result": "PASS", "asset": g.CUDA_ASSET, "host_sha256": sha(g.CUDA_ASSET),
         "verifier_sha256": sha(g.VERIFIER_ASSET), "staged_sha256": staged, "image": canon, "finished": "test",
         "repo_commit": commit, "repo_dirty": False,
         "fixtures_sha256": g.sha256_file(os.path.join(g.FIXTURES, "SHA256SUMS")),
         "runs": [run("NVIDIA A40", "8.6"), run("NVIDIA RTX PRO 4500 Blackwell Server Edition", "12.0")]}
    path = os.path.join(d, g.MARKER_LINUX)
else:
    m = {"schema": 1, "kind": "windows-cuda", "result": "ATTESTED", "asset": g.WIN_ASSET, "zip_sha256": sha(g.WIN_ASSET),
         "host_exe_sha256": g.zip_host_exe_sha(os.path.join(d, g.WIN_ASSET)), "repo_commit": commit, "repo_dirty": False, "recorded_by": "test",
         "verifier_sha256": sha(g.VERIFIER_ASSET), "image": canon, "gpu_name": "NVIDIA GeForce GTX 1050 Ti",
         "recorded_at": "test", "blocks": [{"height": 170, "verified": True, "receipt_sha256": "cd" * 32}]}
    path = os.path.join(d, g.MARKER_WIN)
for e in edits:
    exec(e)
json.dump(m, open(path, "w"))
PY
}
clear() { rm -f "$D/.gpu-gate-linux-cuda.json" "$D/.gpu-gate-windows-cuda.json"; }
refused() {   # refused <title>
    local out; out=$(run4b 0)
    check "$(! printf '%s' "$out" | grep -q REACHED_PUBLISH && printf '%s' "$out" | grep -q 'no real-GPU evidence' && echo 1)" "refused: $1"
}

clear;                                                      refused "no markers at all"
clear; mk windows;                                          refused "no Linux CUDA marker"
clear; mk linux;                                            refused "no Windows CUDA marker"
clear; mk linux 'm["host_sha256"] = "0" * 64'; mk windows;  refused "a Linux marker for a different host sha256"
clear; mk linux 'm["verifier_sha256"] = "0" * 64'; mk windows; refused "proofs verified by a different verifier"
clear; mk linux 'm["image"] = "1" * 64'; mk windows;        refused "a marker for another image"
clear; mk linux 'm["result"] = "FAIL"'; mk windows;         refused "a marker whose result is FAIL"
clear; mk linux 'm["runs"] = m["runs"][:1]'; mk windows;    refused "no Blackwell card in the marker"
clear; mk linux 'm["runs"] = m["runs"][1:]'; mk windows;    refused "no pre-Blackwell card in the marker"
clear; mk linux 'm["runs"][1]["blocks"] = m["runs"][1]["blocks"][:1]'; mk windows; refused "a card that did not verify every gate block"
clear; mk linux 'm["runs"][0]["terminated"] = False'; mk windows; refused "a run whose pod was not confirmed terminated"
clear; mk linux 'm["repo_commit"] = "0" * 40'; mk windows;  refused "a Linux marker made from another commit than the release's"
clear; mk linux 'm["fixtures_sha256"] = "0" * 64'; mk windows; refused "a Linux marker that proved other fixtures"
clear; mk linux 'm["staged_sha256"]["hazync-keys-core.tar.gz"] = "0" * 64'; mk windows; refused "a Linux marker for another key tarball"
clear; mk linux 'm["staged_sha256"]["hazync-zapp-headers-x86_64-linux-gnu"] = "0" * 64'; mk windows; refused "a Linux marker whose header chain was verified by another headers verifier"
clear; mk linux 'm["runs"][0]["keys_ok"] = False'; mk windows; refused "a run whose pod held other key tarballs"
clear; mk linux; mk windows 'm["host_exe_sha256"] = "0" * 64'; refused "a Windows run of another hzengine.exe than the staged zip's"
clear; mk linux; mk windows 'm["result"] = "PASS"';         refused "a Windows marker that claims more than ATTESTED"
clear; mk linux; mk windows 'm["repo_commit"] = "0" * 40';  refused "a Windows marker recorded from another commit"
clear; mk linux 'del m["repo_commit"]'; mk windows;          refused "a Linux marker with no commit recorded"
clear; mk linux; mk windows 'm["repo_commit"] = ""';        refused "a Windows marker with an empty commit"
clear; mk linux 'm["repo_dirty"] = True'; mk windows;        refused "a Linux marker from a checkout with uncommitted changes"
clear; mk linux; mk windows 'm["repo_dirty"] = True';        refused "a Windows marker from a checkout with uncommitted changes"
clear; mk linux; mk windows 'm["blocks"][0]["receipt_sha256"] = "ab" * 32'; refused "a Windows marker whose receipt is the Linux gate's"
clear; mk linux; mk windows 'm["zip_sha256"] = "0" * 64';   refused "a Windows marker for a different zip"
clear; mk linux; mk windows 'm["blocks"] = []';             refused "a Windows marker with no verified block 170"
# the -beta.N exception (01.12.2026): no Windows marker is a WARNING for a beta tag only; rc and final tags refuse it,
# and a beta with a WRONG Windows marker is still refused (a present marker is checked in full)
clear; mk linux
out=$(run4b 0 v1.0.0-beta.1)
check "$(printf '%s' "$out" | grep -q REACHED_PUBLISH && printf '%s' "$out" | grep -q 'WARNING .*Windows CUDA prover .*NOT gated' && echo 1)" \
      "a -beta.N tag proceeds without a Windows marker, with the warning"
for tg in v1.0.0-rc.1 v1.0.0; do
    out=$(run4b 0 "$tg")
    check "$(! printf '%s' "$out" | grep -q REACHED_PUBLISH && printf '%s' "$out" | grep -q 'no real-GPU evidence' && echo 1)" \
          "refused: $tg without a Windows marker (the exception is for -beta.N only)"
done
clear; mk linux; mk windows 'm["zip_sha256"] = "0" * 64'
out=$(run4b 0 v1.0.0-beta.1)
check "$(! printf '%s' "$out" | grep -q REACHED_PUBLISH && echo 1)" "refused: a -beta.N tag with a Windows marker for a different zip"
clear; mk linux
out=$(run4b 0 v1.0.0-beta.1x)
check "$(! printf '%s' "$out" | grep -q REACHED_PUBLISH && echo 1)" "refused: a tag that only looks like a beta (v1.0.0-beta.1x)"
clear; mk linux; mk windows
out=$(run4b 0)
check "$(printf '%s' "$out" | grep -q REACHED_PUBLISH && echo 1)" "proceeds: both markers name exactly the staged files"
check "$(printf '%s' "$out" | grep -q 'Linux CUDA prover .* PROVED' && printf '%s' "$out" | grep -q 'Windows CUDA prover .* is ATTESTED' && echo 1)" \
      "  ...and says PROVED for Linux, ATTESTED (not proved) for Windows"
head -c 8192 /dev/urandom > "$D/hazync-engine-x86_64-linux-gnu-cuda"   # the CUDA prover rebuilt after the gate ran
refused "the CUDA prover was rebuilt after the gate (its marker names the old sha256)"
clear
out=$(run4b 1)
check "$(printf '%s' "$out" | grep -q REACHED_PUBLISH && printf '%s' "$out" | grep -q 'would REFUSE' && echo 1)" \
      "dry run: reports that the publish would be refused, and does not die"

# ---- the recorded host (30.11.2026): release.sh stages a product host only as reproduce/host.expected's bytes ------
# (it replaced the clean-build stamp: the host is rebuilt from `git archive` in a pinned image and compared)
mkdir -p "$T/rt/scripts" "$T/rt/reproduce" "$T/hd"
cp scripts/check-host-expected.sh "$T/rt/scripts/"; CH="$T/rt/scripts/check-host-expected.sh"
HB="$T/hd/hazync-host-x86_64-linux-gnu"; head -c 4096 /dev/urandom > "$HB"
printf '# a comment line\nhazync-host-x86_64-linux-gnu %s\n' "$(sha256sum "$HB" | cut -c1-64)" > "$T/rt/reproduce/host.expected"
"$CH" "$HB" >/dev/null 2>&1; check "$([ $? = 0 ] && echo 1)" "check-host-expected: the record's bytes pass"
cp "$HB" "$T/hd/hazync-host-other"
"$CH" "$T/hd/hazync-host-other" >/dev/null 2>&1; check "$([ $? = 1 ] && echo 1)" "  ...a file no record names is refused (no pass by absence)"
echo x >> "$HB"
"$CH" "$HB" >/dev/null 2>&1; check "$([ $? = 1 ] && echo 1)" "  ...a host with other bytes (rebuilt elsewhere, swapped) is refused"
printf '# hazync-host-x86_64-linux-gnu %s\n' "$(sha256sum "$HB" | cut -c1-64)" > "$T/rt/reproduce/host.expected"
"$CH" "$HB" >/dev/null 2>&1; check "$([ $? = 1 ] && echo 1)" "  ...a commented-out line is no record"
S2=$(sed -n '/^step "2\. the Linux product host/,/^step "2b\./p' "$R")
check "$(grep -q 'reproduce/host-release.sh --out' <<< "$S2" && grep -qF 'check-host-expected.sh "$HB/$asset"' <<< "$S2" \
         && grep -qF 'check-host-expected.sh "$DIST/$asset"' <<< "$S2" && ! grep -q 'build-release.sh' <<< "$S2" && echo 1)" \
      "release.sh step 2 builds with reproduce/host-release.sh and stages only the record's bytes"
check "$(grep -q 'reproduce/host-release.sh" --out' prover/build-release.sh && ! grep -qE '\$\{?(IMAGE|HAZYNC_REUSE_TARGET)' prover/build-release.sh \
         && grep -qF 'mv -f "$OUT/.$asset.tmp' prover/build-release.sh && echo 1)" \
      "build-release.sh is host-release.sh plus an atomic install; no IMAGE or HAZYNC_REUSE_TARGET knob"
check "$(grep -qF 'git -C "$REPO" archive' reproduce/host-release.sh && grep -q 'cargo build --release --locked -p host' reproduce/host-release.sh \
         && grep -q -- '--network none' reproduce/host-release.sh && ! grep -qE '\$\{?IMAGE' reproduce/host-release.sh \
         && grep -q '^FROM ubuntu:22.04@sha256:' reproduce/host.Dockerfile && echo 1)" \
      "host-release.sh: git archive, --locked, the smoke test with no network, the image by digest, no IMAGE knob"

POD=scripts/release-gpu-gate-pod.sh
if [ "$CONTROL" = 1 ]; then         # the old last resort: the process GROUP, which `timeout` escapes
    POD="$T/pod-control.sh"
    python3 - scripts/release-gpu-gate-pod.sh "$POD" <<'PY'
import sys
s = open(sys.argv[1]).read()
o = 'pkill -TERM -s "$pid"; sleep "${DEADMAN_KILL_WAIT:-5}"; pkill -KILL -s "$pid"'
assert o in s
open(sys.argv[2], "w").write(s.replace(o, 'kill -TERM -- "-$pid"'))
PY
fi
# ---- the pod-side dead-man (scripts/release-gpu-gate-pod.sh --deadman <s> <pod id>), stub runpodctl/curl ----------
mkdir -p "$T/bin" "$T/wd"
printf '#!/bin/sh\necho "runpodctl $*" >> "%s"\nexit "${STUB_RC:-0}"\n' "$T/calls" > "$T/bin/runpodctl"
printf '#!/bin/sh\necho "curl $*" >> "%s"\nexit 22\n' "$T/calls" > "$T/bin/curl"
chmod +x "$T/bin/runpodctl" "$T/bin/curl"
printf 'PATH=/usr/bin\0RUNPOD_POD_ID=abc123xyz\0RUNPOD_API_KEY=podscopedkey\0HOME=/root\0' > "$T/environ"
printf 'PATH=/usr/bin\0HOME=/root\0' > "$T/environ-nopod"
dm() {   # dm <environ> <expected id> [STUB_RC]: one dead-man run; calls and log are fresh each time
    rm -f "$T/calls" "$T/deadman.log"
    PATH="$T/bin:$PATH" STUB_RC="${3:-0}" DEADMAN_ENVIRON="$1" DEADMAN_WAIT=0 DEADMAN_LOG="$T/deadman.log" \
        DEADMAN_WORKDIR="$T/wd" bash "$POD" --deadman 0 "$2"
}
dm "$T/environ" abc123xyz
check "$(grep -q '^runpodctl pod delete abc123xyz$' "$T/calls" && grep -q 'runpodctl pod delete answered OK' "$T/deadman.log" && echo 1)" \
      "dead-man: deletes its OWN pod with runpodctl (id from PID 1's environment) and logs which step answered"
check "$(grep -q 'curl .*-X DELETE .*Bearer podscopedkey.*/pods/abc123xyz' "$T/calls" && echo 1)" \
      "dead-man: and through the REST API with the pod-scoped key"
dm "$T/environ" otherpod
check "$([ ! -s "$T/calls" ] && grep -q REFUSING "$T/deadman.log" && echo 1)" "dead-man: armed for another pod id: refuses, calls nothing"
dm "$T/environ-nopod" abc123xyz
check "$([ ! -s "$T/calls" ] && grep -q REFUSING "$T/deadman.log" && echo 1)" "dead-man: no RUNPOD_POD_ID (not on a pod): refuses, calls nothing"
# A stand-in workload shaped like the real one: the pod script, started with setsid, running the prover under GNU
# timeout -- which puts it in a process group of its own, so only a SESSION kill reaches it.
printf '#!/bin/bash\ntimeout 300 sleep 299 &\nwait\n' > "$T/wd/release-gpu-gate-pod.sh"
setsid bash "$T/wd/release-gpu-gate-pod.sh" & spid=$!
sleep 0.5; echo "$spid" > "$T/wd/script.pid"
kid=$(pgrep -s "$spid" -x sleep | head -1)
DEADMAN_KILL_WAIT=1 dm "$T/environ" abc123xyz 1
sleep 0.5
check "$(grep -q 'COULD NOT REMOVE THIS POD' "$T/deadman.log" && [ -n "$kid" ] && ! kill -0 "$kid" 2>/dev/null && ! kill -0 "$spid" 2>/dev/null && echo 1)" \
      "dead-man: when nothing removes the pod it says so and kills the gate's workload, the prover under timeout too"
pkill -KILL -s "$spid" 2>/dev/null
echo 1 > "$T/wd/script.pid"; dm "$T/environ" abc123xyz 1
check "$(grep -q "no live gate workload to kill (script.pid '1')" "$T/deadman.log" && echo 1)" "dead-man: never signals PID 1 (or a pid that is not the pod script)"

if [ "$CONTROL" = 1 ]; then echo "CONTROL: $fails failure(s)"; else echo "$fails failure(s)"; fi
if [ "$CONTROL" = 1 ]; then [ "$fails" != 0 ]; else [ "$fails" = 0 ]; fi
