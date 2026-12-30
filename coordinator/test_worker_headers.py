#!/usr/bin/env python3
"""`hazync headers` (menu 6): prove the header chain 0..975,278 on the contributor's machine.

What it must get right is what it trusts. It downloads two things from the release: the header-chain keys and the
78 MB headers file. Each is checked before use: the keys' tarball against the release's SHA256SUMS.txt and its vk.bin
against the published key's pin; the headers file against its pin. A proof is reported only after `verify` passes.

    python3 test_worker_headers.py            # the pins match the repo's records; bad downloads are refused; the flow works
    python3 test_worker_headers.py --control  # a copy that skips the headers file's pin check MUST fail

No network: a local server stands in for the release, and a small shell script stands in for the engine.
"""
import hashlib
import http.server
import io
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(HERE, "hazync")
CONTROL = "--control" in sys.argv
fails = []


def check(ok, what, detail=""):
    print(("  ok   " if ok else "  FAIL ") + what + (f"  ({detail})" if detail and not ok else ""))
    if not ok:
        fails.append(what)


sha = lambda b: hashlib.sha256(b).hexdigest()
src = open(SRC).read()
pin = lambda name: re.search(rf'^{name} = "([0-9a-f]{{64}})"', src, re.M).group(1)

# ---- the pins are the repo's own records ----
tsv = [l.split() for l in open(os.path.join(ROOT, "reproduce/engine-release.tsv")) if l.startswith("headers")]
check(len(tsv) == 1 and tsv[0][2] == pin("HDR_IMAGE"), "HDR_IMAGE is reproduce/engine-release.tsv's headers image")
check(len(tsv) == 1 and tsv[0][3] == pin("HDR_VK_PIN"), "HDR_VK_PIN is reproduce/engine-release.tsv's headers key pin")
sums = {p[1]: p[0] for p in (l.split() for l in open(os.path.join(ROOT, "engine/gpu-gate/SHA256SUMS"))) if len(p) == 2}
check(sums.get("headers_0_975278.stream") == pin("HDR_STREAM_PIN"), "HDR_STREAM_PIN is engine/gpu-gate/SHA256SUMS's headers file")
vk = open(os.path.join(ROOT, "zapps/headers/tests/data/engine975278/vk.bin"), "rb").read()
check(sha(vk) == pin("HDR_VK_PIN"), "the headers zAPP's test key is the pinned key")
check(re.search(r'\("6", "Header chain", .*\["headers"\]\)', src) is not None, "the menu offers it as 6, Header chain")

# ---- a release stand-in ----
work = tempfile.mkdtemp(prefix="hz-hdr-")
rel = os.path.join(work, "release")
os.makedirs(rel)


def tarball(files):
    b = io.BytesIO()
    with tarfile.open(fileobj=b, mode="w:gz") as t:
        for n, data in files.items():
            i = tarfile.TarInfo(n); i.size = len(data); t.addfile(i, io.BytesIO(data))
    return b.getvalue()


STREAM = b"not really 975,279 headers, but the pinned bytes for this test copy\n" * 100
state = {}


def publish(keys_tgz, stream, sums_keys=None):
    open(os.path.join(rel, "hazync-keys-headers.tar.gz"), "wb").write(keys_tgz)
    open(os.path.join(rel, "hazync-headers-0-975278.stream"), "wb").write(stream)
    open(os.path.join(rel, "SHA256SUMS.txt"), "w").write(
        f"{sums_keys or sha(keys_tgz)}  hazync-keys-headers.tar.gz\n{sha(stream)}  hazync-headers-0-975278.stream\n")


class H(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=rel, **k)

    def log_message(self, *a):
        pass


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_address[1]}/"

# The copy under test: the release URL points at the stand-in, and the headers pin is the stand-in's file (the real
# 78 MB file is not in git). The keys pin is NOT changed: the test serves the real published key.
t = src.replace('return f"https://github.com/hazync/hazync/releases/download/{tag}/"', f'return "{base}"')
t = t.replace(pin("HDR_STREAM_PIN"), sha(STREAM))
if CONTROL:   # the headers file used whatever it is: the wrong-file check below must catch it
    t = t.replace("if not stream.exists() or _sha256(stream) != HDR_STREAM_PIN:", "if not stream.exists():", 1)
    t = t.replace("        if _sha256(stream) != HDR_STREAM_PIN:\n", "        if False:\n", 1)
script = os.path.join(work, "hazync")
open(script, "w").write(t)

# A stand-in engine: `prove` writes the proof, `verify` passes unless FAKE_VERIFY_FAIL is set.
eng = os.path.join(work, "hazync-engine-x86_64-linux-gnu")
open(eng, "w").write('''#!/bin/bash
cmd=$1; shift
while [ $# -gt 0 ]; do case $1 in --out) out=$2; shift;; --input) in=$2; shift;; esac; shift; done
case $cmd in
  prove) [ -n "$FAKE_PROVE_FAIL" ] && { echo "segment 3 failed: out of memory"; exit 2; }; cp "$in" "$out"; echo proved;;
  verify) [ -n "$FAKE_VERIFY_FAIL" ] && { echo "proof does not verify"; exit 1; }; echo OK;;
esac
''')
os.chmod(eng, 0o755)


def run(home, **kw):
    e = dict(os.environ, HAZYNC_HOME=home, HAZYNC_ENGINE=eng, HAZYNC_RELEASE="v1.0.3", COORD_URL="http://127.0.0.1:9",
             PATH="/usr/bin:/bin", HAZYNC_PLAIN="1")
    for k in ("HAZYNC_HEADERS_KEYS", "HAZYNC_HEADERS_STREAM"):
        e.pop(k, None)
    e.update(kw)
    r = subprocess.run([sys.executable, script, "headers"], capture_output=True, text=True, env=e, timeout=120)
    return r.returncode, r.stdout + r.stderr


good_keys = tarball({"vk.bin": vk, "image.json": b"{}", "sdk.pk": b"pk"})

# 1. the whole flow
home = tempfile.mkdtemp(dir=work)
publish(good_keys, STREAM)
rc, out = run(home)
check(rc == 0 and "PROVED AND VERIFIED" in out, "downloads both files, proves, verifies and reports", out[-300:])
check("RTX PRO 6000 Blackwell: 277 s" in out and "GTX 1080 Ti: 3,894 s" in out, "shows the measured reference times")
check(os.path.exists(os.path.join(home, "headers", "proof")), "the proof is kept in HAZYNC_HOME/headers")

# 2. a second run downloads nothing (the files are kept and still pass their pins)
os.remove(os.path.join(rel, "hazync-headers-0-975278.stream"))
rc, out = run(home)
check(rc == 0 and "downloading" not in out, "a second run reuses the checked files", out[-300:])

# 3. a wrong headers file is refused, deleted, and nothing is proved
home = tempfile.mkdtemp(dir=work)
publish(good_keys, STREAM[:-1] + b"X")
rc, out = run(home)
check(rc != 0 and "not the pinned file" in out and "PROVED" not in out, "a headers file that is not the pinned one is refused", out[-300:])
check(not os.path.exists(os.path.join(home, "headers", "headers_0_975278.stream")), "and deleted")

# 4. a keys tarball that is not the release's is refused
home = tempfile.mkdtemp(dir=work)
publish(good_keys, STREAM, sums_keys="0" * 64)
rc, out = run(home)
check(rc != 0 and "SHA256SUMS.txt" in out and "PROVED" not in out, "a keys tarball the release's SHA256SUMS.txt does not name is refused", out[-300:])

# 5. keys whose vk.bin is not the published key are refused, even when the release names the tarball
home = tempfile.mkdtemp(dir=work)
publish(tarball({"vk.bin": vk[:-1] + b"\x00", "sdk.pk": b"pk"}), STREAM)
rc, out = run(home)
check(rc != 0 and "not the published header-chain key" in out, "a key that is not the pinned one is refused", out[-300:])

# 6. a tarball with a path in it is refused
home = tempfile.mkdtemp(dir=work)
publish(tarball({"vk.bin": vk, "../evil": b"x"}), STREAM)
rc, out = run(home)
check(rc != 0 and "unexpected entry" in out and not os.path.exists(os.path.join(home, "headers", "evil")), "a tarball entry with a path is refused", out[-300:])

# 7. a proof that does not verify is not reported as proved; a failed prove shows the log's last lines
home = tempfile.mkdtemp(dir=work)
publish(good_keys, STREAM)
rc, out = run(home, FAKE_VERIFY_FAIL="1")
check(rc != 0 and "did not verify" in out and "PROVED" not in out, "a proof that does not verify is not reported", out[-300:])
rc, out = run(home, FAKE_PROVE_FAIL="1")
check(rc != 0 and "out of memory" in out and "PROVED" not in out, "a failed prove shows why", out[-300:])

# 8. no release to download from and no files: a clear message, nothing else
home = tempfile.mkdtemp(dir=work)
rc, out = run(home, HAZYNC_RELEASE="")
check(rc != 0 and "HAZYNC_RELEASE" in out and "Traceback" not in out, "a checkout (VERSION dev) with no files says how to get them", out[-300:])

srv.shutdown()
shutil.rmtree(work, ignore_errors=True)
if CONTROL:
    if fails:
        print(f"CONTROL: {len(fails)} check(s) failed, as they must")
        sys.exit(0)
    print("CONTROL: every check passed: this test cannot tell a wrong headers file from the pinned one")
    sys.exit(1)
print(f"{len(fails)} FAILED" if fails else "all passed")
sys.exit(1 if fails else 0)
