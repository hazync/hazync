#!/usr/bin/env bash
# The pieces of the engine release driver that can be tested without publishing (Fable f3 #5, 30.11.2026):
#   A. scripts/release-gpg-check.sh on real signatures from throwaway keys: good, tampered, another key's, a revoked
#      key's, garbage, and the maintainer key absent (exit 3, never 0);
#   B. scripts/ci_artifacts.py select on fake GitHub API answers: which engine-windows / windows-prove run a release may
#      take (conclusion, head SHA, workflow file, repository, event, title, job, *-nonrelease, each artifact once,
#      unexpired, this run's, with a digest);
#   C. scripts/windows-engine.sh fetch / check end to end against a fake API: the artifact's digest, its BUILD-INFO.txt
#      (commit, run, inputs, every file's sha256), the zip it writes, and a swapped exe found later;
#   D. scripts/release_records.py in a throwaway repository with synthetic records: every rule passes on the right
#      bytes and refuses one change of each kind, an asset with no rule, a missing asset and a record without its key
#      tarball;
#   E. scripts/release.sh's shape: the gate runs before publishing, step 7's signature check is fatal, no tag is moved,
#      no gh call the release box's gh 2.4 lacks;
#   F. pre-releases: which tags are one, created with --prerelease, never made latest;
#   G. the documented current release must be the release being cut, before the tag is made.
#
#   scripts/test-release-driver.sh            # must PASS
#   scripts/test-release-driver.sh --control  # the same cases against copies with the checks cut out: MUST FAIL
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
CONTROL=0; [ "${1:-}" = "--control" ] && CONTROL=1
T=$(mktemp -d); trap 'gpgconf --homedir "$T/g1" --kill gpg-agent 2>/dev/null; gpgconf --homedir "$T/g2" --kill gpg-agent 2>/dev/null; rm -rf "$T"' EXIT
fails=0
check() { if [ "$1" = 1 ]; then echo "  ok   $2"; else echo "  FAIL $2"; fails=$((fails+1)); fi; }
rc() { "$@" >/dev/null 2>&1; echo $?; }
SRC=$PWD
mkdir -p "$T/s"; cp scripts/release-gpg-check.sh scripts/ci_artifacts.py scripts/windows-engine.sh scripts/release_records.py "$T/s/"
if [ "$CONTROL" = 1 ]; then
    echo "CONTROL: the checks cut out of copies -- the refusals below MUST fail"
    # A: the old line, `gpg --verify && ok || echo "could not verify PGP locally"`, which never failed
    printf '#!/bin/bash\ngpg --batch --verify "$1" "$2" >/dev/null 2>&1 && echo good || echo "could not verify PGP locally"\nexit 0\n' > "$T/s/release-gpg-check.sh"
    # B/C: run-level and artifact-level conditions and BUILD-INFO's checks cut
    python3 - "$T/s/ci_artifacts.py" <<'PY'
import sys
p = sys.argv[1]; s = open(p).read()
for a, b in [('if r.get("status") != "completed" or r.get("conclusion") != "success":', 'if False:'),
             ('if a.forbid_suffix and any(', 'if False and any('),
             ("if len(m) != 1:", "if not m:"),
             ('if x.get("expired"):', 'if False:'),
             ("if run is not None and info.get(\"run\") != str(run):", "if False:"),
             ("if info.get(\"commit\") != commit:", "if False:"),
             ("            if inp.get(k) not in allowed:", "            if False:"),
             ("        elif info[\"sha256\"][f] != h:", "        elif False:"),
             ("if got != a.digest:", "if False:")]:
        assert a in s, a
        s = s.replace(a, b)
open(p, "w").write(s)
PY
    # D: every rule answers "fine"
    python3 - "$T/s/release_records.py" <<'PY'
import sys
p = sys.argv[1]; s = open(p).read()
a = '        """-> (what it is checked against, [problems]) or None when no rule names this asset."""\n'
assert a in s
s = s.replace(a, a + '        return "nothing", []\n')
open(p, "w").write(s)
PY
fi

# ---- A. the signature check --------------------------------------------------------------------------------------------
if command -v gpg >/dev/null; then
    mkdir -m 700 "$T/g1" "$T/g2"
    gk() { GNUPGHOME="$1" gpg --batch --pinentry-mode loopback --passphrase '' --quick-gen-key "$2" ed25519 sign 0 >/dev/null 2>&1
           GNUPGHOME="$1" gpg --batch --with-colons --list-keys "$2" 2>/dev/null | awk -F: '$1=="fpr" {print $10; exit}'; }
    MF=$(gk "$T/g1" "maint <m@test>"); OF=$(gk "$T/g1" "other <o@test>"); RF=$(gk "$T/g1" "revoked <r@test>")
    echo "release manifest" > "$T/m.txt"
    sg() { GNUPGHOME="$T/g1" gpg --batch --yes --pinentry-mode loopback --passphrase '' -u "$1" --armor --detach-sign -o "$2" "$T/m.txt" 2>/dev/null; }
    sg "$MF" "$T/good.asc"; sg "$OF" "$T/other.asc"; sg "$RF" "$T/rev.asc"
    cp "$T/m.txt" "$T/m-bad.txt"; echo tampered >> "$T/m-bad.txt"
    echo "-----BEGIN PGP SIGNATURE-----" > "$T/garbage.asc"; echo "AAAA" >> "$T/garbage.asc"
    # revoke one key AFTER it signed (the revocation certificate gpg wrote for it, its guard ':' removed)
    sed 's/^:-----BEGIN/-----BEGIN/' "$T/g1/openpgp-revocs.d/$RF.rev" > "$T/rev.cert"
    GNUPGHOME="$T/g1" gpg --batch --import "$T/rev.cert" >/dev/null 2>&1
    # a keyring holding only the other key
    GNUPGHOME="$T/g1" gpg --batch --export "$OF" | GNUPGHOME="$T/g2" gpg --batch --import >/dev/null 2>&1
    G="$T/s/release-gpg-check.sh"
    v() { GNUPGHOME="$1" rc bash "$G" "$2" "$3" "$4"; }
    check "$([ "$(v "$T/g1" "$T/good.asc" "$T/m.txt" "$MF")" = 0 ] && echo 1)" "gpg: a good signature by the pinned key passes (exit 0)"
    check "$([ "$(v "$T/g1" "$T/good.asc" "$T/m-bad.txt" "$MF")" = 1 ] && echo 1)" "gpg: the same signature over a changed manifest is fatal (BADSIG)"
    check "$([ "$(v "$T/g1" "$T/other.asc" "$T/m.txt" "$MF")" = 1 ] && echo 1)" "gpg: a good signature by ANOTHER key in the keyring is fatal"
    check "$([ "$(v "$T/g1" "$T/rev.asc" "$T/m.txt" "$RF")" = 1 ] && echo 1)" "gpg: a signature by the pinned key after it was revoked is fatal (REVKEYSIG)"
    check "$([ "$(v "$T/g1" "$T/garbage.asc" "$T/m.txt" "$MF")" = 1 ] && echo 1)" "gpg: a malformed signature file is fatal"
    check "$([ "$(v "$T/g1" "$T/nothing.asc" "$T/m.txt" "$MF")" = 1 ] && echo 1)" "gpg: a missing signature file is fatal"
    check "$([ "$(v "$T/g2" "$T/good.asc" "$T/m.txt" "$MF")" = 3 ] && echo 1)" "gpg: the pinned key absent from the keyring: exit 3 (not verified), never 0"
    check "$([ "$(v "$T/g2" "$T/other.asc" "$T/m.txt" "$MF")" = 3 ] && echo 1)" "  ...even when the signature is good by a key that IS there"
else
    echo "  --   no gpg: part A skipped"
fi

# ---- B. which CI run a release takes --------------------------------------------------------------------------------
C40=$(printf 'c%.0s' $(seq 1 40)); O40=$(printf 'd%.0s' $(seq 1 40)); R=hazync/hazync
mkdir -p "$T/b"
# fake <dir> <python edits...>: runs 100 and 200, both good engine-windows runs of C40, then the edits
fake() {
    local d=$1; shift; rm -rf "$d"; mkdir -p "$d/arts"
    python3 - "$d" "$C40" "$R" "$@" <<'PY'
import json, sys
d, c, repo, *edits = sys.argv[1:]
def run(i): return {"id": i, "head_sha": c, "path": ".github/workflows/engine-windows.yml", "event": "push",
                    "status": "completed", "conclusion": "success", "display_title": "engine-windows",
                    "repository": {"full_name": repo}, "head_repository": {"full_name": repo}}
def art(i, n, k): return {"id": i * 10 + k, "name": n, "expired": False, "digest": "sha256:" + f"{i * 10 + k:064x}",
                          "workflow_run": {"id": i, "head_sha": c}}
runs = [run(100), run(200)]
arts = {i: [art(i, "hzengine-windows-x86_64-cuda", 1), art(i, "hzengine-windows-x86_64-cpu", 2)] for i in (100, 200)}
jobs = {i: [{"name": "prove", "conclusion": "success"}] for i in (100, 200)}
for e in edits:
    exec(e)
open(f"{d}/runs.json", "w").write("\n".join(json.dumps(r) for r in runs))
for i, a in arts.items():
    json.dump({"artifacts": a}, open(f"{d}/arts/{i}.json", "w"))
    json.dump({"jobs": jobs.get(i, [])}, open(f"{d}/arts/{i}.jobs.json", "w"))
PY
}
sel() {   # sel <dir> [extra args] -> the chosen run id, or "refused"
    local d=$1; shift
    python3 "$T/s/ci_artifacts.py" select --runs "$d/runs.json" --artifacts-dir "$d/arts" --commit "$C40" --repo "$R" \
        --workflow .github/workflows/engine-windows.yml --want hzengine-windows-x86_64-cuda,hzengine-windows-x86_64-cpu \
        --forbid-suffix=-nonrelease "$@" 2>/dev/null | awk '$1=="RUN" {print $2; f=1} END {if (!f) print "refused"}'
}
pick() {   # pick <want> <title> <edits...>
    local want=$1 title=$2; shift 2
    fake "$T/b" "$@"; check "$([ "$(sel "$T/b")" = "$want" ] && echo 1)" "select: $title -> $want"
}
pick 200 "two good runs: the newest"
pick 100 "the newest uploaded a -nonrelease artifact (non-default inputs)" 'arts[200].append(art(200, "hzengine-windows-x86_64-cuda-nonrelease", 3))'
pick 100 "the newest failed" 'runs[1]["conclusion"] = "failure"'
pick 100 "the newest is still running" 'runs[1].update(status="in_progress", conclusion=None)'
pick 100 "the newest is another workflow's run" 'runs[1]["path"] = ".github/workflows/windows-prove.yml"'
pick 100 "the newest ran in a fork" 'runs[1]["head_repository"] = {"full_name": "evil/hazync"}'
pick 100 "the newest is a pull_request run" 'runs[1]["event"] = "pull_request"'
pick 100 "the newest lacks the CPU artifact" 'arts[200] = arts[200][:1]'
pick 100 "the newest has the CUDA artifact twice" 'arts[200].append(art(200, "hzengine-windows-x86_64-cuda", 4))'
pick 100 "the newest's CUDA artifact expired" 'arts[200][0]["expired"] = True'
pick 100 "the newest's artifact has no digest" 'arts[200][1]["digest"] = None'
pick 100 "the newest's artifact belongs to another run" 'arts[200][0]["workflow_run"]["id"] = 999'
pick refused "only runs of another commit" 'runs[0]["head_sha"] = runs[1]["head_sha"] = "'"$O40"'"'
pick refused "both failed" 'runs[0]["conclusion"] = runs[1]["conclusion"] = "failure"'
pick refused "both non-release" 'arts[100].append(art(100, "x-nonrelease", 5)); arts[200].append(art(200, "y-nonrelease", 5))'
echo 'not json {' > "$T/b/broken.json"
out=$(python3 "$T/s/ci_artifacts.py" select --runs "$T/b/broken.json" --artifacts-dir "$T/b/arts" --commit "$C40" --repo "$R" \
      --workflow .github/workflows/engine-windows.yml --want x 2>&1); r=$?
check "$([ "$r" = 1 ] && grep -q unreadable <<< "$out" && echo 1)" "select: an unreadable runs answer is refused, not read as empty"
# windows-prove: a dispatched RELEASE BUILD whose prove job passed
WPE='runs[0].update(path=".github/workflows/windows-prove.yml", event="workflow_dispatch", display_title="windows-prove RELEASE BUILD (no caches, --locked)"); runs[1].update(path=".github/workflows/windows-prove.yml", event="workflow_dispatch", display_title="windows-prove RELEASE BUILD (no caches, --locked)")'
wpick() { local want=$1 title=$2; shift 2; fake "$T/b" "$WPE" "$@"
          check "$([ "$(python3 "$T/s/ci_artifacts.py" select --runs "$T/b/runs.json" --artifacts-dir "$T/b/arts" --commit "$C40" --repo "$R" \
                    --workflow .github/workflows/windows-prove.yml --want hzengine-windows-x86_64-cpu --events workflow_dispatch \
                    --title-contains "RELEASE BUILD" --job prove 2>/dev/null | awk '$1=="RUN" {print $2}')" = "$want" ] && echo 1)" "select (windows-prove): $title -> ${want:-refused}"; }
wpick 200 "two release builds: the newest"
wpick 100 "the newest is not a RELEASE BUILD" 'runs[1]["display_title"] = "windows-prove"'
wpick 100 "the newest's prove job failed" 'jobs[200] = [{"name": "prove", "conclusion": "failure"}]'
wpick 100 "the newest was a push" 'runs[1]["event"] = "push"'

# ---- C. windows-engine.sh fetch / check end to end (the CPU zip; fake API) ------------------------------------------
E="$T/e"; mkdir -p "$E/api/arts" "$E/zips" "$E/dist"
cp scripts/gpu_code_archs.py "$T/s/" 2>/dev/null
# mkart <edits...>: an artifact zip as engine-windows uploads it (out-cpu/ + build-cpu.log), then the API for runs 300
mkart() {
    python3 - "$E" "$C40" "$R" "$@" <<'PY'
import hashlib, io, json, os, sys, zipfile
e, c, repo, *edits = sys.argv[1:]
exe = b"MZ" + os.urandom(4000)
files = {"hzengine.exe": exe}
info = None
inputs = "inputs cuda_arch='61,70,75,80,86,89,90,120' toolset='' cuda='' artifact suffix=''"
commit, run_line = c, "run 300 attempt 1 event push ref refs/heads/main"
members = {}
extra = {}
for ed in edits:
    if ed.startswith("pre:"):
        exec(ed[4:])
lst = "".join(f"sha256 {hashlib.sha256(b).hexdigest()} {n}\n" for n, b in sorted(files.items()))
info = f"commit {commit}\n{run_line}\nimage win22 1\n{inputs}\n{lst}"
members = {f"out-cpu/{n}": b for n, b in files.items()}
members["out-cpu/BUILD-INFO.txt"] = info.encode()
members["build-cpu.log"] = b"log"
members.update(extra)
for ed in edits:
    if ed.startswith("post:"):
        exec(ed[5:])
buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as z:
    for n, b in members.items():
        z.writestr(n, b)
data = buf.getvalue()
digest = hashlib.sha256(data).hexdigest()
for ed in edits:
    if ed.startswith("digest:"):
        exec(ed[7:])
open(f"{e}/zips/3002.zip", "wb").write(data)
open(f"{e}/zips/3001.zip", "wb").write(data)
run = {"id": 300, "head_sha": c, "path": ".github/workflows/engine-windows.yml", "event": "push", "status": "completed",
       "conclusion": "success", "repository": {"full_name": repo}, "head_repository": {"full_name": repo}}
open(f"{e}/api/runs.json", "w").write(json.dumps(run))
arts = [{"id": 3001, "name": "hzengine-windows-x86_64-cuda", "expired": False, "digest": "sha256:" + "0" * 64,
         "workflow_run": {"id": 300, "head_sha": c}},
        {"id": 3002, "name": "hzengine-windows-x86_64-cpu", "expired": False, "digest": "sha256:" + digest,
         "workflow_run": {"id": 300, "head_sha": c}}]
json.dump({"artifacts": arts}, open(f"{e}/api/arts/300.json", "w"))
PY
}
# windows-engine.sh runs from its own repository root (cd "$(dirname $0)/.."): give it one
mkdir -p "$T/wr/scripts"; cp "$T/s/windows-engine.sh" "$T/s/ci_artifacts.py" "$T/wr/scripts/"
WE() { CI_RUNS_JSON="$E/api/runs.json" CI_ARTIFACTS_DIR="$E/api/arts" CI_ARTIFACT_ZIPS="$E/zips" bash "$T/wr/scripts/windows-engine.sh" "$@"; }
Z="$E/dist/hazync-engine-x86_64-windows-cpu.zip"
fetch_is() {   # fetch_is <0|1> <title> <mkart edits...>
    local want=$1 title=$2; shift 2
    rm -f "$E/dist/"*.zip "$E/dist/".hazync*; mkart "$@"
    local r; r=$(WE fetch "$C40" "$Z" >/dev/null 2>&1; echo $?)
    if [ "$want" = 0 ]; then check "$([ "$r" = 0 ] && [ -f "$Z" ] && echo 1)" "fetch: $title -> staged"
    else check "$([ "$r" != 0 ] && [ ! -f "$Z" ] && echo 1)" "fetch: $title -> refused, nothing staged"; fi
}
fetch_is 0 "an artifact matching its BUILD-INFO.txt, this commit and run, the release inputs"
check "$([ "$(python3 -c "import zipfile,sys;print(zipfile.ZipFile(sys.argv[1]).namelist())" "$Z")" = "['hzengine.exe']" ] && echo 1)" "  ...the zip holds hzengine.exe alone"
check "$([ "$(WE check "$Z" "$C40" >/dev/null 2>&1; echo $?)" = 0 ] && echo 1)" "  ...and checks against its recorded BUILD-INFO.txt"
s1=$(sha256sum "$Z" | cut -c1-64); WE fetch "$C40" "$Z" >/dev/null 2>&1
check "$([ "$(sha256sum "$Z" | cut -c1-64)" = "$s1" ] && echo 1)" "  ...and a second fetch of the same artifact gives the same zip bytes"
check "$([ "$(WE check "$Z" "$O40" >/dev/null 2>&1; echo $?)" != 0 ] && echo 1)" "  ...it is refused for another commit"
python3 -c "import zipfile,sys,os; z=zipfile.ZipFile(sys.argv[1],'w'); z.writestr('hzengine.exe', b'MZ'+os.urandom(100)); z.close()" "$Z"
check "$([ "$(WE check "$Z" "$C40" >/dev/null 2>&1; echo $?)" != 0 ] && echo 1)" "  ...a staged zip whose exe was swapped later is refused"
fetch_is 1 "BUILD-INFO.txt names another commit" "pre:commit = '$O40'"
fetch_is 1 "BUILD-INFO.txt names another run" "pre:run_line = 'run 299 attempt 1'"
fetch_is 1 "a non-default toolset input" "pre:inputs = inputs.replace(\"toolset=''\", \"toolset='newest-supported'\")"
fetch_is 1 "fewer GPU architectures" "pre:inputs = inputs.replace('61,70,75,80,86,89,90,120', '86')"
fetch_is 1 "an exe that is not the one BUILD-INFO.txt lists" "post:members['out-cpu/hzengine.exe'] = b'MZ' + os.urandom(10)"
fetch_is 1 "a file BUILD-INFO.txt does not list" "post:members['out-cpu/evil.dll'] = b'x'"
fetch_is 1 "a member outside out-cpu/ and the log" "post:members['other.txt'] = b'x'"
fetch_is 1 "a member with ../ in its path" "post:members['../escape'] = b'x'"
fetch_is 1 "a download that is not the artifact GitHub recorded (digest)" "digest:digest = '0' * 64"

# ---- D. every staged asset against its record (a throwaway repository) ----------------------------------------------
RP="$T/repo"; mkdir -p "$RP/scripts" "$RP/reproduce/engine-locks" "$RP/engine/ci" "$RP/swiftsync-verify-wasm" "$RP/zapps/headers/wasm" "$RP/coordinator"
cp "$T/s/release_records.py" "$T/s/windows-engine.sh" "$T/s/ci_artifacts.py" "$RP/scripts/"
cp "$SRC/scripts/windows-host.sh" "$SRC/scripts/pe_imports.py" "$RP/scripts/"
DD="$T/dd"; mkdir -p "$DD"
python3 - "$RP" "$DD" <<'PY'
import hashlib, io, json, os, sys, tarfile
rp, dd = sys.argv[1:]
sha = lambda b: hashlib.sha256(b).hexdigest()
W = lambda p, b: (os.makedirs(os.path.dirname(os.path.join(rp, p)), exist_ok=True), open(os.path.join(rp, p), "wb").write(b if isinstance(b, bytes) else b.encode()))
S = lambda n, b: open(os.path.join(dd, n), "wb").write(b)
bins = {n: os.urandom(64) for n in ("hazync-engine-x86_64-linux-gnu", "hazync-verify-x86_64-linux-gnu",
                                    "hazync-zapp-headers-x86_64-linux-gnu", "hazync-verify.wasm", "hazync-zapp-headers.wasm",
                                    "hazync-host-x86_64-linux-gnu")}
for n, b in bins.items():
    S(n, b)
W("reproduce/hzengine.expected", f"# x\nhazync-engine-x86_64-linux-gnu {sha(bins['hazync-engine-x86_64-linux-gnu'])}\n")
W("reproduce/verifiers.expected", "".join(f"{n} {sha(bins[n])}\n" for n in ("hazync-verify-x86_64-linux-gnu", "hazync-zapp-headers-x86_64-linux-gnu")))
W("reproduce/host.expected", f"# x\nhazync-host-x86_64-linux-gnu {sha(bins['hazync-host-x86_64-linux-gnu'])}\n")
W("swiftsync-verify-wasm/README.md", f"| sha256 (this commit, `./build.sh`) | `{sha(bins['hazync-verify.wasm'])}` |\n")
W("zapps/headers/wasm/README.md", f"| sha256 (this commit, `./build.sh`) | `{sha(bins['hazync-zapp-headers.wasm'])}` |\n")
for p, n in (("swiftsync-verify-wasm/swiftsync-verify.js", "hazync-verify.js"), ("zapps/headers/wasm/zapp-headers.js", "hazync-zapp-headers.js"),
             ("coordinator/server.py", "hazync-coordinator.py"), ("coordinator/run-workers.sh", "hazync-run-workers.sh")):
    b = os.urandom(32).hex().encode(); W(p, b); S(n, b)
W("coordinator/hazync", 'x = 1\nVERSION = "dev"\n'); S("hazync-worker", b'x = 1\nVERSION = "1.0.0"\n')
for p in ("reproduce/hzengine.Dockerfile", "reproduce/hzengine-nvcc.sh", "reproduce/engine-locks/hzengine-release.Cargo.lock", "engine/ci/a.patch"):
    W(p, os.urandom(16).hex())
W("reproduce/hzengine-release.sh", "CUDA_ARCH_PIN=61,120\nNVCC_THREADS_PIN=4\n")
# the key tarball and its records
keys = {k: os.urandom(16) for k in ("sdk.pk", "agg.vk", "openvm.toml", "guest.vmexe", "baseline.json", "vk.bin")}
exe, vm = "ab" * 32, "cd" * 32
keys["image.json"] = json.dumps({"exe": exe, "vm": vm}).encode()
img = sha(bytes.fromhex(exe + vm)); pin = sha(keys["vk.bin"])
buf = io.BytesIO()
with tarfile.open(fileobj=buf, mode="w:gz") as t:
    for k in sorted(keys):
        i = tarfile.TarInfo(k); i.size = len(keys[k]); t.addfile(i, io.BytesIO(keys[k]))
S("hazync-keys-core.tar.gz", buf.getvalue())
W("reproduce/engine-release.tsv", f"# r\ncore mainnet {img} {pin}\n")
W("reproduce/engine-ids.expected", f"core {img} exe {exe} vm {vm} vmexe {sha(keys['guest.vmexe'])} pin {pin}\n")
W("scripts/release-assets.txt", "# list\n" + "".join(f"release {n}\n" for n in sorted(
    list(bins) + ["hazync-verify.js", "hazync-zapp-headers.js", "hazync-coordinator.py", "hazync-run-workers.sh", "hazync-worker",
                  "hazync-engine-build.txt", "hazync-keys-core.tar.gz", "hazync-engine-x86_64-windows-cpu.zip"])) + "sign SHA256SUMS.txt\n")
PY
git -C "$RP" init -q && git -C "$RP" add -A && git -C "$RP" -c user.email=t@t -c user.name=t commit -qm records
RC=$(git -C "$RP" rev-parse HEAD)
python3 - "$RP" "$DD" "$RC" <<'PY'
import hashlib, os, sys
rp, dd, c = sys.argv[1:]
sha = lambda p: hashlib.sha256(open(os.path.join(rp, p), "rb").read()).hexdigest()
lines = [f"commit {c}", "rustc 1.97.1",
         f"image reproduce/hzengine.Dockerfile + hzengine-nvcc.sh {hashlib.sha256(open(rp + '/reproduce/hzengine.Dockerfile','rb').read() + open(rp + '/reproduce/hzengine-nvcc.sh','rb').read()).hexdigest()}",
         "cuda_arch 61,120 nvcc_threads 4", f"patch a.patch {sha('engine/ci/a.patch')}",
         f"lock {sha('reproduce/engine-locks/hzengine-release.Cargo.lock')}"]
open(os.path.join(dd, "hazync-engine-build.txt"), "w").write("\n".join(lines) + "\n")
PY
# the Windows CPU engine zip and its records, as fetch leaves them
printf 'MZ%s' "$(head -c 64 /dev/urandom | od -An -tx1 | tr -d ' \n')" > "$T/hzengine.exe"
mkdir -p "$T/wz"; cp "$T/hzengine.exe" "$T/wz/"
python3 "$RP/scripts/ci_artifacts.py" zip --src "$T/wz" --out "$DD/hazync-engine-x86_64-windows-cpu.zip" hzengine.exe >/dev/null
printf "commit %s\nrun 300 attempt 1\ninputs cuda_arch='61,70,75,80,86,89,90,120' toolset='' cuda='' artifact suffix=''\nsha256 %s hzengine.exe\n" \
    "$RC" "$(sha256sum "$T/hzengine.exe" | cut -c1-64)" > "$DD/.hazync-engine-x86_64-windows-cpu.zip.build-info"
echo "300 $RC" > "$DD/.hazync-engine-x86_64-windows-cpu.zip.run"
RR() { python3 "$RP/scripts/release_records.py" --dist "$1" --commit "$RC" --tag v1.0.0 2>&1; }
out=$(RR "$DD"); r=$?
check "$([ "$r" = 0 ] && echo 1)" "records: every synthetic asset is its record (exit $r)"
[ "$r" = 0 ] || printf '%s\n' "$out" | grep FAIL | sed 's/^/         /'
check "$(grep -q 'ok   hazync-keys-core.tar.gz' <<< "$out" && grep -q 'ok   hazync-engine-x86_64-windows-cpu.zip' <<< "$out" && echo 1)" "records: the key tarball and the Windows zip are among them"
mut() {   # mut <asset whose FAIL is expected> <title> <shell code run in a copy of the dist ($X)>
    local a=$1 title=$2 code=$3 X="$T/dm"; rm -rf "$X"; cp -a "$DD" "$X"
    (cd "$X" && eval "$code")
    local o; o=$(RR "$X"); local r=$?
    check "$([ "$r" = 1 ] && grep -q "^FAIL $a" <<< "$o" && echo 1)" "records refuse: $title"
}
flip='python3 -c "import sys;p=sys.argv[1];b=bytearray(open(p,\"rb\").read());b[-1]^=1;open(p,\"wb\").write(b)"'
mut hazync-engine-x86_64-linux-gnu "hzengine is not reproduce/hzengine.expected's" "$flip hazync-engine-x86_64-linux-gnu"
mut hazync-verify-x86_64-linux-gnu "a verifier CLI is not reproduce/verifiers.expected's" "$flip hazync-verify-x86_64-linux-gnu"
mut hazync-zapp-headers-x86_64-linux-gnu "a zAPP CLI is not reproduce/verifiers.expected's" "$flip hazync-zapp-headers-x86_64-linux-gnu"
mut hazync-zapp-headers.wasm "a wasm module is not its README's pin" "$flip hazync-zapp-headers.wasm"
mut hazync-verify.js "glue that is not the tree's" "echo x >> hazync-verify.js"
mut hazync-run-workers.sh "a script that is not the tree's" "echo x >> hazync-run-workers.sh"
mut hazync-worker "a worker stamped with another version" "sed -i 's/1.0.0/1.0.1/' hazync-worker"
mut hazync-engine-build.txt "a build record naming another commit" "sed -i 's/^commit .*/commit $(printf '%040d' 1)/' hazync-engine-build.txt"
mut hazync-engine-build.txt "a build record with another lock" "sed -i 's/^lock .*/lock $(printf '%064d' 1)/' hazync-engine-build.txt"
mut hazync-host-x86_64-linux-gnu "a host that is not reproduce/host.expected's" "$flip hazync-host-x86_64-linux-gnu"
mut hazync-engine-x86_64-windows-cpu.zip "a Windows zip whose exe is not its BUILD-INFO's" "python3 -c \"import zipfile,sys; z=zipfile.ZipFile(sys.argv[1],'w'); z.writestr('hzengine.exe', b'MZ0'); z.close()\" hazync-engine-x86_64-windows-cpu.zip"
mut hazync-engine-x86_64-windows-cpu.zip "a Windows zip fetched for another commit" "echo '300 $(printf '%040d' 2)' > .hazync-engine-x86_64-windows-cpu.zip.run"
mut hazync-keys-core.tar.gz "a key tarball whose vk.bin is not the record's pin" "python3 - <<'PY'
import io, tarfile
src = tarfile.open('hazync-keys-core.tar.gz'); m = {x.name: src.extractfile(x).read() for x in src.getmembers()}
m['vk.bin'] = b'forged'; buf = io.BytesIO(); t = tarfile.open(fileobj=buf, mode='w:gz')
for k, v in sorted(m.items()):
    i = tarfile.TarInfo(k); i.size = len(v); t.addfile(i, io.BytesIO(v))
t.close(); open('hazync-keys-core.tar.gz', 'wb').write(buf.getvalue())
PY"
mut hazync-keys-core.tar.gz "a key tarball with an extra member" "python3 - <<'PY'
import io, tarfile
src = tarfile.open('hazync-keys-core.tar.gz'); m = {x.name: src.extractfile(x).read() for x in src.getmembers()}
m['../x'] = b'x'; buf = io.BytesIO(); t = tarfile.open(fileobj=buf, mode='w:gz')
for k, v in sorted(m.items()):
    i = tarfile.TarInfo(k); i.size = len(v); t.addfile(i, io.BytesIO(v))
t.close(); open('hazync-keys-core.tar.gz', 'wb').write(buf.getvalue())
PY"
mut hazync-engine-x86_64-linux-gnu "a staged asset missing" "rm hazync-engine-x86_64-linux-gnu"
# the records themselves, changed in a new commit of the throwaway repository
recmut() {   # recmut <asset> <title> <shell code in $RP>
    local a=$1 title=$2 code=$3 o r
    (cd "$RP" && eval "$code" && git add -A && git -c user.email=t@t -c user.name=t commit -qm m)
    local c2; c2=$(git -C "$RP" rev-parse HEAD)
    o=$(python3 "$RP/scripts/release_records.py" --dist "$DD" --commit "$c2" --tag v1.0.0 2>&1); r=$?
    check "$([ "$r" = 1 ] && grep -q "^FAIL $a" <<< "$o" && echo 1)" "records refuse: $title"
    git -C "$RP" reset -q --hard "$RC"
}
recmut hazync-newthing "an asset in the list that no rule names" "echo 'release hazync-newthing' >> scripts/release-assets.txt && echo x > '$DD/hazync-newthing'"
rm -f "$DD/hazync-newthing"
recmut hazync-keys-core.tar.gz "a record that is not reproduce/engine-ids.expected's" "sed -i 's/ pin [0-9a-f]*/ pin $(printf '%064d' 3)/' reproduce/engine-ids.expected"
recmut hazync-keys-signet.tar.gz "a published record with no key tarball in the list" "echo 'signet signet $(printf '%064d' 4) $(printf '%064d' 5)' >> reproduce/engine-release.tsv"

# ---- E. release.sh's shape ------------------------------------------------------------------------------------------
RS="$T/release.sh"; cp scripts/release.sh "$RS"
if [ "$CONTROL" = 1 ]; then
    python3 - "$RS" <<'PY'
import sys
p = sys.argv[1]; s = open(p).read()
a = s.index('./scripts/release-gpg-check.sh "$A" "$M"'); b = s.index('esac', a)
s = s[:a] + 'gpg --verify "$A" "$M" && ok "PGP verified" || echo "  --   could not verify PGP locally"\n' + s[b + 4:]
s = s.replace('if python3 scripts/release_records.py', 'if true || python3 scripts/release_records.py')
# F: the old behaviour, every tag a full release made latest
s = s.replace("PRE=1\nelif", "PRE=0\nelif").replace("PREFLAG=(--prerelease)", "PREFLAG=()")
s = s.replace('if [ "$PRE" = 1 ]; then\n    step "8. a pre-release', 'if false; then\n    step "8. a pre-release')
# G: the old behaviour, any current-release line passes
s = s.replace('if [ "$CLAIMED" = "$TAG" ]; then ok "docs/OPERATIONS.md names', 'if true; then ok "docs/OPERATIONS.md names')
open(p, "w").write(s)
PY
fi
lno() { grep -n -m1 -F -- "$1" "$RS" | cut -d: -f1; }
l_rec=$(lno 'python3 scripts/release_records.py --dist'); l_create=$(lno 'gh release create'); l_7b=$(lno 'step "7b.'); l_8=$(lno 'step "8.')
check "$([ -n "$l_rec" ] && [ "$l_rec" -lt "$l_create" ] && echo 1)" "release.sh: the record check runs before the release is created"
check "$(! grep -q 'if true || python3 scripts/release_records.py' "$RS" && echo 1)" "release.sh: the record check's result is not ignored"
check "$(grep -q '\./scripts/release-gpg-check.sh "\$A" "\$M"' "$RS" && ! grep -q 'could not verify PGP locally' "$RS" && echo 1)" \
      "release.sh: step 7 asks release-gpg-check.sh, and no 'could not verify' fallback is left"
check "$(sed -n '/release-gpg-check.sh "\$A" "\$M"/,/esac/p' "$RS" | grep -q '\*) die' && echo 1)" "release.sh: anything but good (0) or no key (3) dies"
check "$([ -n "$l_7b" ] && [ "$l_7b" -lt "$l_8" ] && sed -n "${l_7b},${l_8}p" "$RS" | grep -q 'check-verifiers-expected.sh "\$C/hazync-verify-aarch64"' \
        && sed -n "${l_7b},${l_8}p" "$RS" | grep -q 'hazync-setup-x86_64-windows.exe.sha256' && echo 1)" \
      "release.sh: step 7b downloads and checks the aarch64 verifier and the installer before step 8"
check "$(sed -n "${l_8},\$p" "$RS" | grep -q 'check-release-verifiers.sh --published "\$V"' && ! grep -q 'grep -aq "\${CANON' "$RS" && echo 1)" \
      "release.sh: step 8 runs the served verifier on the published image (no grep for an id)"
nf=$(grep -rnE 'push (--force|-f)|push origin \+|git tag (-f|--force)|tag -d .*&& git push' "$RS" scripts/*.sh docs/BUILD_AND_RELEASE.md engine/RELEASE_PLAN.md engine/RELEASE_TOOLING.md 2>/dev/null | grep -v '^scripts/test-release-driver.sh' | head -3)
check "$([ -z "$nf" ] && echo 1)" "no force-push or moved tag advised anywhere (${nf:-none})"
old=$(grep -nE 'gh run (list|download|view)[^|]*--json|gh run download|gh release view [^|]*--json' "$RS" scripts/windows-engine.sh scripts/windows-host.sh | grep -v ':[0-9]*: *#' | grep -v 'gh 2.4 has no' | head -3)
check "$([ -z "$old" ] && echo 1)" "release.sh and the fetch scripts use no gh call gh 2.4 lacks (${old:-none})"
check "$(grep -q '^die "steps 2, 2b and 4' "$RS" && echo 0 || echo 1)" "release.sh no longer dies unconditionally"
check "$(! grep -q 'LIBZYNC_IDS\|check-dist.sh\|method-id' <(grep -v '^ *#' "$RS") && echo 1)" "release.sh runs no RISC Zero-era step (LIBZYNC_IDS, check-dist.sh, method-id)"
# F. pre-releases (decided 30.11.2026): -beta.N and -rc.N publish as a GitHub pre-release and never become latest
sed -n '/^PRE=0$/,/^fi$/p' "$RS" > "$T/pre.sh"
# shellcheck disable=SC2034  # TAG: read by the sourced snippet
pre() { ( die() { echo REFUSED; exit 0; }; TAG=$1; . "$T/pre.sh"; echo "$PRE" ) 2>/dev/null; }
check "$([ "$(pre v1.0.0)" = 0 ] && [ "$(pre v1.0.0-beta.1)" = 1 ] && [ "$(pre v1.0.0-rc.12)" = 1 ] \
        && [ "$(pre v1.0.0-dev.1)" = REFUSED ] && [ "$(pre v1.0.0-beta)" = REFUSED ] && [ "$(pre v1.0.0-RC.1)" = REFUSED ] && echo 1)" \
      "release.sh: v1.0.0 is a full release, -beta.N and -rc.N pre-releases, any other suffix refused"
check "$(grep -q 'PREFLAG=(--prerelease)' "$RS" && grep -q 'gh release create "$TAG" --title "$TAG" "${PREFLAG\[@\]}"' "$RS" && echo 1)" \
      "release.sh: a pre-release is created with --prerelease, and the flag is read back"
l_p8=$(lno 'step "8. a pre-release'); l_ml=$(lno 'make_latest=true')
check "$([ -n "$l_p8" ] && [ "$l_p8" -lt "$l_ml" ] && [ "$(sed -n "$((l_p8-1))p" "$RS")" = 'if [ "$PRE" = 1 ]; then' ] && sed -n "${l_p8},${l_ml}p" "$RS" | grep -q '^    exit 0' \
        && sed -n "${l_p8},${l_ml}p" "$RS" | grep -q 'a pre-release must never be latest' && echo 1)" \
      "release.sh: step 8 for a pre-release checks it is not latest and exits before make_latest"

# G. the documented current release is THIS release before anything is tagged (21.12.2026: v1.0.2 was tagged while
#    docs/OPERATIONS.md still said v1.0.1, which check-versions only catches once the tag exists, so main went red)
sed -n '/^CLAIMED=/,/^fi$/p' "$RS" > "$T/claimed.sh"
cur() {   # cur <tag> <the doc's line> -> ok | REFUSED
    mkdir -p "$T/g/docs"; printf '%s\n' "$2" > "$T/g/docs/OPERATIONS.md"
    # shellcheck disable=SC2034  # TAG: read by the sourced snippet
    ( cd "$T/g" && ok() { echo ok; }; refuse() { echo REFUSED; exit 0; }; TAG=$1; . "$T/claimed.sh" ) 2>/dev/null; }
check "$([ "$(cur v1.0.2 'The current release is **v1.0.2** (fixes).')" = ok ] \
        && [ "$(cur v1.0.0-rc.2 'The current release is **v1.0.0-rc.2**.')" = ok ] && echo 1)" \
      "release.sh: the doc naming the release being cut passes"
check "$([ "$(cur v1.0.2 'The current release is **v1.0.1** (the first full release).')" = REFUSED ] \
        && [ "$(cur v1.0.2 'The current release is **v1.0.3**.')" = REFUSED ] \
        && [ "$(cur v1.0.2 'No such line here.')" = REFUSED ] \
        && [ "$(cur v1.0.0 'The current release is **v1.0.0-rc.1**.')" = REFUSED ] && echo 1)" \
      "release.sh: the doc naming the previous release, another one, or none is refused before tagging"
l_cl=$(lno 'CLAIMED=$(grep'); l_tag=$(lno 'git tag -a'); [ -z "$l_tag" ] && l_tag=$(lno 'git tag ')
check "$([ -n "$l_cl" ] && [ -n "$l_tag" ] && [ "$l_cl" -lt "$l_tag" ] && echo 1)" "release.sh: the current-release check runs before the tag is made"

if [ "$CONTROL" = 1 ]; then echo "CONTROL: $fails failure(s)"; else echo "$fails failure(s)"; fi
if [ "$CONTROL" = 1 ]; then [ "$fails" != 0 ]; else [ "$fails" = 0 ]; fi
