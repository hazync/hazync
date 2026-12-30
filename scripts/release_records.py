#!/usr/bin/env python3
"""Every staged release asset against its record, before anything is published (Fable f3 #5, 30.11.2026).

  python3 scripts/release_records.py --dist DIST --commit SHA --tag vX.Y.Z

Each `release` line of scripts/release-assets.txt (read at COMMIT) has a rule below, and the file in DIST must satisfy
it; an asset with NO rule is refused, so a new asset cannot ship until someone says what it is checked against. The
records are COMMIT's files (`git show COMMIT:<path>`), not the working tree's:

  hazync-engine-x86_64-linux-gnu[-cuda]   reproduce/hzengine.expected (the bytes CI rebuilds)
  hazync-engine-build.txt                 names COMMIT; its image / cuda_arch / patch / lock lines are COMMIT's files
  hazync-verify-x86_64-linux-gnu,         reproduce/verifiers.expected
  hazync-zapp-<n>-x86_64-linux-gnu
  hazync-verify.wasm, hazync-zapp-<n>.wasm   the pin in its README (`sha256 (this commit, ./build.sh)`)
  hazync-verify.js, hazync-zapp-<n>.js    the tree's glue, byte for byte
  hazync-coordinator.py, -run-workers.sh  the tree's coordinator/server.py, coordinator/run-workers.sh, byte for byte
  hazync-worker                           coordinator/hazync with only VERSION = "<tag without v>" stamped
  hazync-keys-<n>.tar.gz                  its reproduce/engine-release.tsv record (image.json's id, vk.bin's pin), that
                                          record = reproduce/engine-ids.expected's line (id, pin, guest.vmexe), and
                                          exactly the seven key files, plain names (release-sign.yml's rules)
  hazync-engine-x86_64-windows-cuda.zip,  the BUILD-INFO.txt of the engine-windows run it was fetched from, for COMMIT
  hazync-engine-x86_64-windows-cpu.zip    with the release inputs (scripts/windows-engine.sh check)
  hazync-host-x86_64-windows-cpu.zip      host.exe of the windows-prove RELEASE BUILD of COMMIT it was fetched from
                                          (scripts/windows-host.sh check)   [no tree record: provenance only]
  hazync-host-x86_64-linux-gnu            reproduce/host.expected (the bytes CI rebuilds: reproduce/host-release.sh;
                                          until 30.11.2026 a provenance stamp of prover/build-release.sh)

The one marked "provenance only" has no hash in the tree that a second build reproduces; it is checked against how it
was made. Exit 0 only when every asset passes; each line says what it was checked against.
"""
import argparse
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
KEYFILES = {"sdk.pk", "agg.vk", "openvm.toml", "guest.vmexe", "baseline.json", "image.json", "vk.bin"}
PIN = re.compile(rb"sha256 \(this commit, `\./build\.sh`\) \| `([0-9a-f]{64})`")


def sha(b):
    return hashlib.sha256(b).hexdigest()


class Tree:
    def __init__(self, commit):
        self.commit = commit

    def get(self, path):
        r = subprocess.run(["git", "-C", ROOT, "show", f"{self.commit}:{path}"], capture_output=True)
        return r.stdout if r.returncode == 0 else None

    def ls(self, path):
        r = subprocess.run(["git", "-C", ROOT, "ls-tree", "--name-only", self.commit, path + "/"], capture_output=True, text=True)
        return r.stdout.split() if r.returncode == 0 else []


def table(text):
    """<name> <hex64> lines (hzengine.expected, verifiers.expected)."""
    out = {}
    for line in (text or b"").decode().splitlines():
        p = line.split()
        if len(p) == 2 and not p[0].startswith("#") and re.fullmatch(r"[0-9a-f]{64}", p[1]):
            out[p[0]] = p[1]
    return out


def run_script(args):
    r = subprocess.run(args, cwd=ROOT, capture_output=True, text=True)
    return r.returncode == 0, (r.stdout + r.stderr).strip().splitlines()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dist", required=True)
    ap.add_argument("--commit", required=True)
    ap.add_argument("--tag", required=True)
    a = ap.parse_args()
    if not re.fullmatch(r"[0-9a-f]{40}", a.commit):
        sys.exit(f"want a full commit, got {a.commit!r}")
    t = Tree(a.commit)
    lst = t.get("scripts/release-assets.txt")
    if lst is None:
        sys.exit(f"no scripts/release-assets.txt at {a.commit[:12]}")
    # Fable rc.1 review (F7): a `release` line that is not exactly `release <name>` (e.g. a trailing comment) would be
    # shipped by release.sh (which takes field 2) but silently dropped here, so the asset would ship UNCHECKED. Refuse
    # it instead, so release.sh and release_records.py cannot disagree on the asset set.
    rel_lines = [l for l in lst.decode().splitlines() if l.split()[:1] == ["release"]]
    malformed = [l for l in rel_lines if len(l.split()) != 2]
    if malformed:
        sys.exit("release-assets.txt has release line(s) that are not exactly `release <name>` "
                 "(a trailing comment would make release.sh and release_records.py disagree on the asset set): "
                 + "; ".join(repr(l.strip()) for l in malformed))
    assets = [l.split()[1] for l in rel_lines]
    D = a.dist
    rd = lambda n: open(os.path.join(D, n), "rb").read()
    results = []

    hz = table(t.get("reproduce/hzengine.expected"))
    ver = table(t.get("reproduce/verifiers.expected"))
    hst = table(t.get("reproduce/host.expected"))
    ids = {}
    for line in (t.get("reproduce/engine-ids.expected") or b"").decode().splitlines():
        p = line.split()
        if p and not p[0].startswith("#"):
            f = dict(zip(p[2::2], p[3::2]))
            ids[p[0]] = (p[1], f.get("vmexe"), f.get("pin"))
    recs, rec_err = {}, None
    rtsv = t.get("reproduce/engine-release.tsv")
    if rtsv is None:
        rec_err = "COMMIT has no reproduce/engine-release.tsv (no engine image published: the Stage 4 freeze)"
    else:
        for line in rtsv.decode().splitlines():
            p = line.split()
            if not p or p[0].startswith("#"):
                continue
            if len(p) != 4 or not all(re.fullmatch(r"[0-9a-f]{64}", x) for x in p[2:]) or p[0] in recs:
                rec_err = f"a malformed or repeated record in engine-release.tsv: {line.strip()!r}"
                break
            recs[p[0]] = (p[1], p[2], p[3])

    def rule(n):
        """-> (what it is checked against, [problems]) or None when no rule names this asset."""
        if n in ("hazync-engine-x86_64-linux-gnu", "hazync-engine-x86_64-linux-gnu-cuda"):
            w = hz.get(n)
            return "reproduce/hzengine.expected", [] if w and sha(rd(n)) == w else [f"not reproduce/hzengine.expected's {str(w)[:16]}"]
        if n == "hazync-engine-build.txt":
            rel = (t.get("reproduce/hzengine-release.sh") or b"").decode()
            pin = lambda k: (re.search(rf"(?m)^{k}=(\S*)$", rel) or [None, ""])[1]
            want = [f"image reproduce/hzengine.Dockerfile + hzengine-nvcc.sh "
                    f"{sha((t.get('reproduce/hzengine.Dockerfile') or b'') + (t.get('reproduce/hzengine-nvcc.sh') or b''))}",
                    f"cuda_arch {pin('CUDA_ARCH_PIN')} nvcc_threads {pin('NVCC_THREADS_PIN')}"]
            want += [f"patch {p} {sha(t.get('engine/ci/' + p) or b'')}"
                     for p in sorted(os.path.basename(x) for x in t.ls("engine/ci") if x.endswith(".patch"))]
            want += [f"lock {sha(t.get('reproduce/engine-locks/hzengine-release.Cargo.lock') or b'')}"]
            lines = rd(n).decode("utf-8", "replace").splitlines()
            got = [l for l in lines if re.match(r"(image|cuda_arch|patch|lock) ", l)]
            bad = [] if f"commit {a.commit}" in lines else [f"does not name commit {a.commit[:12]}"]
            bad += [] if got == want else ["its image / cuda_arch / patch / lock lines are not COMMIT's files: "
                                           + "; ".join(sorted(set(got) ^ set(want)))[:300]]
            return "COMMIT and its recipe files", bad
        if n == "hazync-verify-x86_64-linux-gnu" or re.fullmatch(r"hazync-zapp-[a-z0-9]+-x86_64-linux-gnu", n):
            w = ver.get(n)
            return "reproduce/verifiers.expected", [] if w and sha(rd(n)) == w else [f"not reproduce/verifiers.expected's {str(w)[:16]}"]
        m = re.fullmatch(r"hazync-zapp-([a-z0-9]+)\.(wasm|js)", n)
        if n in ("hazync-verify.wasm", "hazync-verify.js") or m:
            base = "swiftsync-verify-wasm" if not m else f"zapps/{m.group(1)}/wasm"
            if n.endswith(".wasm"):
                pm = PIN.search(t.get(base + "/README.md") or b"")
                return f"{base}/README.md's pin", [] if pm and pm.group(1).decode() == sha(rd(n)) else ["not the module its README pins"]
            src = base + ("/swiftsync-verify.js" if not m else f"/zapp-{m.group(1)}.js")
            return src, [] if t.get(src) == rd(n) else [f"not COMMIT's {src}"]
        if n in ("hazync-coordinator.py", "hazync-run-workers.sh"):
            src = {"hazync-coordinator.py": "coordinator/server.py", "hazync-run-workers.sh": "coordinator/run-workers.sh"}[n]
            return src, [] if t.get(src) == rd(n) else [f"not COMMIT's {src}"]
        if n == "hazync-sample-proof.hze":
            # The sample proof a stranger verifies with only the download: byte-for-byte the commit's fixture, the same
            # proof BY the published core image that release.sh verifies the staged verifiers against (step 4/7b/8).
            src = "swiftsync-verify/tests/data/engine200/proof.hze"
            return src, [] if t.get(src) == rd(n) else [f"not COMMIT's {src}"]
        if n == "hazync-headers-0-975278.stream":
            # `hazync headers`' input: the hash engine/gpu-gate/SHA256SUMS records, which the worker pins (HDR_STREAM_PIN).
            src = "engine/gpu-gate/SHA256SUMS"
            want = [l.split()[0] for l in (t.get(src) or b"").decode().splitlines()
                    if len(l.split()) == 2 and l.split()[1] == "headers_0_975278.stream"]
            return src, [] if len(want) == 1 and sha(rd(n)) == want[0] else [f"not {src}'s headers_0_975278.stream"]
        if n == "hazync-worker":
            stamped, k = re.subn(rb'(?m)^VERSION = "dev"$', b'VERSION = "' + a.tag[1:].encode() + b'"', t.get("coordinator/hazync") or b"")
            return "coordinator/hazync, VERSION stamped", [] if k == 1 and rd(n) == stamped else [f'not coordinator/hazync with VERSION = "{a.tag[1:]}"']
        m = re.fullmatch(r"hazync-keys-([a-z0-9-]+)\.tar\.gz", n)
        if m:
            name = m.group(1)
            if rec_err:
                return "reproduce/engine-release.tsv", [rec_err]
            if name not in recs:
                return "reproduce/engine-release.tsv", [f"no {name} record"]
            _net, img, pin = recs[name]
            bad = []
            e = ids.get(name)
            if e is None:
                bad.append(f"the {name} record is not in reproduce/engine-ids.expected")
            else:
                bad += [] if e[0] == img else [f"the record's image {img[:8]} is not engine-ids.expected's {e[0][:8]}"]
                bad += [] if e[2] == pin else [f"the record's key pin {pin[:8]} is not engine-ids.expected's"]
            try:
                with tarfile.open(fileobj=io.BytesIO(rd(n)), mode="r:gz") as tf:
                    ms = tf.getmembers()
                    names = [x.name for x in ms]
                    if any(not x.isreg() for x in ms) or len(names) != len(set(names)) or set(names) != KEYFILES:
                        return "reproduce/engine-release.tsv", bad + [f"members must be exactly the seven key files, plain names ({names[:8]})"]
                    get = lambda k: tf.extractfile(tf.getmember(k)).read()
                    im, vk, vmexe = json.loads(get("image.json")), get("vk.bin"), get("guest.vmexe")
            except (OSError, KeyError, ValueError, tarfile.TarError) as x:
                return "reproduce/engine-release.tsv", bad + [repr(x)]
            got = sha(bytes.fromhex(im.get("exe", "") + im.get("vm", "")))
            bad += [] if got == img else [f"image.json gives {got[:8]}, the record {img[:8]}"]
            bad += [] if sha(vk) == pin else ["vk.bin is not the record's pinned key"]
            bad += [] if e is not None and e[1] == sha(vmexe) else ["guest.vmexe is not the program engine-ids.expected records"]
            return "reproduce/engine-release.tsv + engine-ids.expected", bad
        if n in ("hazync-engine-x86_64-windows-cuda.zip", "hazync-engine-x86_64-windows-cpu.zip"):
            ok, out = run_script(["bash", "scripts/windows-engine.sh", "check", os.path.join(os.path.abspath(D), n), a.commit])
            return "its engine-windows run's BUILD-INFO.txt", [] if ok else out[-3:]
        if n == "hazync-host-x86_64-windows-cpu.zip":
            ok, out = run_script(["bash", "scripts/windows-host.sh", "check", os.path.join(os.path.abspath(D), n), a.commit])
            return "its windows-prove RELEASE BUILD (provenance only)", [] if ok else out[-3:]
        if n == "hazync-host-x86_64-linux-gnu":
            w = hst.get(n)
            return "reproduce/host.expected", [] if w and sha(rd(n)) == w else [f"not reproduce/host.expected's {str(w)[:16]}"]
        return None

    for n in assets:
        if not os.path.isfile(os.path.join(D, n)):
            results.append((n, "-", [f"not staged in {D}"]))
            continue
        try:
            r = rule(n)
        except OSError as x:
            r = ("-", [repr(x)])
        if r is None:
            results.append((n, "-", ["no record rule names this asset: refused (scripts/release_records.py)"]))
        else:
            results.append((n, r[0], r[1]))
    # every published record ships its key tarball
    if not rec_err:
        results += [(f"hazync-keys-{k}.tar.gz", "scripts/release-assets.txt", ["the record has no key tarball in the asset list"])
                    for k in sorted(recs) if f"hazync-keys-{k}.tar.gz" not in assets]
    fails = 0
    for n, what, bad in results:
        if bad:
            fails += 1
            print(f"FAIL {n}: " + "; ".join(bad))
        else:
            print(f"  ok   {n} = {what}")
    print(f"{len(results) - fails} of {len(results)} asset(s) match their records" + (f"; {fails} do NOT" if fails else ""))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
