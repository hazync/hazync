#!/usr/bin/env python3
"""The out-of-the-box setup logic, tested without a network and without Windows.

    python3 test_firstrun.py             # the real logic
    python3 test_firstrun.py --control   # naive versions, each of which must break
    python3 test_firstrun.py --live      # additionally download the worker for real

⛔ WHY THESE CONTROLS. Each is a way a setup wizard quietly lies to someone:

  * trusting a download because a file arrived — a GitHub error page is a perfectly valid file
  * running a downloaded worker the release's signed manifest does not name by hash (Fable f3 #3; section 7)
  * offering the CUDA build on a machine with no NVIDIA driver, where Windows cannot load it and
    the error reads like a corrupt download
  * calling `ghost:a1b2c3` a name, so work is credited publicly to a machine-generated label
  * losing settings on restart, which makes a four-path setup a four-path setup every single time
"""

import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import winconsole as _wc  # noqa: E402
_wc.fix()   # ⛔ BEFORE anything prints: a ✅ on a cp1252 console raises, not degrades

import json
import os
import stat
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import firstrun  # noqa: E402
import supervisor  # noqa: E402

fails = 0


def check(ok, what):
    global fails
    print(f"  {'ok  ' if ok else 'FAIL'} {what}")
    if not ok:
        fails += 1


def fake_pe(path, dlls):
    """A minimal PE64 whose import table names `dlls` — enough for classify_host to read it.

    ⚠ Built rather than mocked, because classify_host parses real bytes and a mock would test the
    mock. This is the smallest file that exercises the same code path as a 251 MB host.exe.
    """
    import struct
    names, blob = [], b""
    for d in dlls:
        names.append(len(blob))
        blob += d.encode() + b"\0"
    n = len(dlls)
    # layout: [desc table][name blob], mapped at RVA 0x1000 from file offset 0x200
    desc = b"".join(struct.pack("<IIIII", 0, 0, 0, 0x1000 + 20 * (n + 1) + off, 0)
                    for off in names) + struct.pack("<IIIII", 0, 0, 0, 0, 0)
    section = desc + blob
    # ⛔ The IMPORT table is DataDirectory entry ONE, and the directory starts at offset 112 of a
    # PE32+ optional header — so the import RVA goes at 112 + 8 = 120. The first version wrote it
    # at 112, which is the EXPORT entry, so the reader found zeros and every classification came
    # back "unknown". The reader was right; the fixture was wrong.
    opt = struct.pack("<H", 0x20B) + b"\0" * 118 + struct.pack("<II", 0x1000, len(desc))
    opt += b"\0" * (240 - len(opt))
    coff = struct.pack("<HHIIIHH", 0x8664, 1, 0, 0, 0, len(opt), 0x22)
    sec = (b".text\0\0\0" + struct.pack("<IIII", len(section), 0x1000, len(section), 0x200)
           + b"\0" * 16)
    pe_off = 0x80
    head = b"MZ" + b"\0" * (0x3C - 2) + struct.pack("<I", pe_off)
    head += b"\0" * (pe_off - len(head))
    head += b"PE\0\0" + coff + opt + sec
    head += b"\0" * (0x200 - len(head))
    Path(path).write_bytes(head + section)
    return path


FAKE_WORKER = (b"#!/usr/bin/env python3\nimport sys\n\ndef main():\n"
               b"    print('commands: run fold prove submit id')\n\nif __name__ == '__main__':\n    main()\n")


def fetch_worker_checks(d):
    """⛔ Fable f3 #3: fetch_worker saves and runs ONLY a worker the signed manifest of that tag names by hash."""
    print("── 7. the downloaded worker is verified against the SIGNED manifest before it is saved or run ──")
    import hashlib
    import appupdate
    import test_appupdate as ta       # its throwaway Ed25519 OpenPGP key and signer, the way release-sign.yml signs
    sk, pk = ta.test_key()
    sk2, pk2 = ta.test_key()
    tag = "v1.0.0"

    def release(worker, signer=sk, signer_pk=pk, named_tag=tag, worker_hash=None, files_tag=tag):
        h = worker_hash or hashlib.sha256(worker).hexdigest()
        m = (f"# hazync {named_tag} commit {'0' * 40} image {'1' * 64}\n"
             f"{h}  {firstrun.WORKER_ASSET}\n").encode()
        return {appupdate.asset_url(files_tag, appupdate.MANIFEST): m,
                appupdate.asset_url(files_tag, appupdate.MANIFEST + ".asc"): ta.sign(signer, signer_pk, m).encode(),
                appupdate.asset_url(files_tag, firstrun.WORKER_ASSET): worker}

    n = [0]

    def attempt(files, tg=tag):
        n[0] += 1
        dest = d / f"fw{n[0]}"
        ok, msg = firstrun.fetch_worker(dest_dir=dest, tag=tg, get=ta.getter(files), key_packet=pk)
        return ok, msg, (dest / firstrun.WORKER_ASSET)

    ok, msg, f = attempt(release(FAKE_WORKER))
    check(ok and f.read_bytes() == FAKE_WORKER, f"a worker whose hash the signed manifest gives is saved and runs ({msg[:60]})")

    tampered = FAKE_WORKER.replace(b"run fold", b"run  fold")
    files = release(FAKE_WORKER)
    files[appupdate.asset_url(tag, firstrun.WORKER_ASSET)] = tampered
    ok, msg, f = attempt(files)
    check(not ok and not f.exists() and "sha256" in msg,
          f"⛔ a TAMPERED worker (asset replaced after signing) is refused and nothing is written ({msg[:70]})")

    ok, msg, f = attempt(release(tampered, signer=sk2, signer_pk=pk2))
    check(not ok and not f.exists() and "did not verify" in msg,
          f"⛔ a manifest signed by ANOTHER key is refused, though every hash in it matches ({msg[:70]})")

    files = release(FAKE_WORKER)
    asc_url = appupdate.asset_url(tag, appupdate.MANIFEST + ".asc")
    m_url = appupdate.asset_url(tag, appupdate.MANIFEST)
    files[m_url] = files[m_url].replace(b"commit 0", b"commit 1")
    ok, msg, f = attempt(files)
    check(not ok and not f.exists(), f"⛔ a manifest changed after signing is refused ({msg[:70]})")

    files = release(FAKE_WORKER)
    files[asc_url] = b"-----BEGIN PGP SIGNATURE-----\n\nAAAA\n-----END PGP SIGNATURE-----\n"
    ok, msg, f = attempt(files)
    check(not ok and not f.exists(), f"⛔ a garbage signature is refused ({msg[:70]})")

    files = release(FAKE_WORKER)
    del files[asc_url]
    ok, msg, f = attempt(files)
    check(not ok and not f.exists(), f"⛔ a release with no signature is refused ({msg[:70]})")

    ok, msg, f = attempt(release(FAKE_WORKER, named_tag="v0.9.0", files_tag="v1.0.0"))
    check(not ok and not f.exists() and "v0.9.0" in msg,
          f"⛔ an older signed manifest replayed under a newer tag is refused ({msg[:70]})")

    files = release(FAKE_WORKER)
    m = files[m_url].replace(firstrun.WORKER_ASSET.encode(), b"hazync-coordinator.py")
    files[m_url], files[asc_url] = m, ta.sign(sk, pk, m).encode()
    ok, msg, f = attempt(files)
    check(not ok and not f.exists() and "lists no" in msg,
          f"⛔ a signed manifest that does not name the worker is refused ({msg[:70]})")

    ok, msg, f = attempt(release(FAKE_WORKER), tg="v1.0.0/../../evil")
    check(not ok and not f.exists(), f"⛔ a tag that is not vX.Y.Z is refused before anything is fetched ({msg[:60]})")

    prior = d / "fw-prior"
    prior.mkdir()
    (prior / firstrun.WORKER_ASSET).write_bytes(FAKE_WORKER)
    files = release(FAKE_WORKER)
    files[appupdate.asset_url(tag, firstrun.WORKER_ASSET)] = tampered
    ok, msg = firstrun.fetch_worker(dest_dir=prior, tag=tag, get=ta.getter(files), key_packet=pk)
    check(not ok and (prior / firstrun.WORKER_ASSET).read_bytes() == FAKE_WORKER,
          "⛔ a refused download leaves an already-installed worker untouched")


def main():
    d = Path(tempfile.mkdtemp())

    print("── 1. settings survive a restart, and a corrupt file does not block one ──")
    os.environ["HAZYNC_HOME"] = str(d / "home")
    cfg = firstrun.load_config()
    check(cfg["coord"].startswith("https://"), f"defaults are sensible ({cfg['coord']})")
    cfg["host"] = "C:/x/host.exe"
    cfg["workers"] = 3
    ok, where = firstrun.save_config(cfg)
    check(ok, f"saved to {where}")
    again = firstrun.load_config()
    check(again["host"] == "C:/x/host.exe" and again["workers"] == 3,
          "and comes back after a 'restart'")
    firstrun.config_path().write_text("{ this is not json", encoding="utf-8")
    broken = firstrun.load_config()
    check(broken["coord"].startswith("https://"),
          "⛔ a CORRUPT config falls back to defaults rather than refusing to start")

    print("── 2. a host binary is classified from the FILE, not by running it ──")
    cpu = fake_pe(d / "cpu.exe", ["kernel32.dll", "msvcp140.dll"])
    gpu = fake_pe(d / "gpu.exe", ["kernel32.dll", "nvcuda.dll"])
    ci, gi = supervisor.classify_host(cpu), supervisor.classify_host(gpu)
    check(ci["kind"] == "cpu" and not ci["needs_driver"], f"a build with no nvcuda is cpu ({ci['kind']})")
    check(gi["kind"] == "cuda" and gi["needs_driver"], f"one importing nvcuda is cuda ({gi['kind']})")
    check(ci["startable"] is True, "the CPU build is startable anywhere")
    if not gi["driver_present"]:
        check(gi["startable"] is False, "and the CUDA build is NOT, with no driver present")
        s = supervisor.host_kind_sentence(gi)
        check("nvcuda" in s and "not a bad download" in s,
              "and the sentence says it is not a bad download")
    junk = d / "junk.exe"
    junk.write_bytes(b"not a PE at all")
    check(supervisor.classify_host(junk)["kind"] == "unknown", "a non-PE reads as unknown")
    # ⛔ The engine install: host.exe is the CPU driver, hzengine.exe beside it is the CUDA prover. Reading host.exe
    # called every install "the processor" (Xesktop, 20.12.2026); the prover is what must be read.
    saved = {k: os.environ.pop(k, None) for k in ("HAZYNC_ENGINE", "HAZYNC_ENGINE_KEYS")}
    ed = d / "engine-install"
    ed.mkdir()
    ehost = fake_pe(ed / "host.exe", ["kernel32.dll", "msvcp140.dll"])
    fake_pe(ed / "hzengine.exe", ["kernel32.dll", "nvcuda.dll"])
    check(supervisor.classify_host(ehost)["kind"] == "cpu", "the engine's host.exe alone reads as cpu")
    check(supervisor.classify_prover(ehost)["kind"] == "cuda",
          "⛔ but the PROVER of that install is the CUDA hzengine.exe beside it")
    check(supervisor.classify_prover(cpu)["kind"] == "cpu", "a host with no engine beside it is read as itself")
    for k, v in saved.items():
        if v is not None:
            os.environ[k] = v

    print("── 3. host discovery prefers what can actually START here ──")
    hd = d / "hosts"
    (hd / "cpu").mkdir(parents=True)
    (hd / "hazync-host-windows-x86_64-cuda").mkdir(parents=True)
    fake_pe(hd / "cpu" / "host.exe", ["kernel32.dll"])
    fake_pe(hd / "hazync-host-windows-x86_64-cuda" / "host.exe", ["kernel32.dll", "nvcuda.dll"])
    cwd = os.getcwd()
    try:
        os.chdir(hd)
        found = firstrun.find_hosts()
    finally:
        os.chdir(cwd)
    check(len(found) >= 2, f"found {len(found)} host binaries")
    if found and not found[0].get("driver_present"):
        check(found[0]["kind"] == "cpu",
              "⛔ the FIRST offer is the CPU build — offering an exe Windows cannot load is worse "
              "than offering nothing")

    print("── 4. a machine-generated name is not a name ──")
    check(firstrun.is_default_handle("ghost:a1b2c3"), "ghost:a1b2c3 is a default")
    check(not firstrun.is_default_handle("morning-rig"), "morning-rig is not")
    check(not firstrun.is_default_handle(""), "and an empty handle is not 'a default', it is nothing")

    print("── 5. a download is verified by RUNNING it, not by its size ──")
    errpage = d / "errpage"
    errpage.write_bytes(b"<!DOCTYPE html><html>Not Found</html>" * 400)   # 14 KB of valid file
    chk = supervisor.check_worker(errpage)
    check((not chk.ok) and chk.fatal, f"a 14 KB HTML error page is rejected ({chk.detail[:52]}…)")

    print("── 6. the steps know what they can fix themselves ──")
    steps = firstrun.setup_steps({"host": "", "worker": "", "identity": str(d),
                                  "coord": "https://api.hazync.org"})
    bykey = {s.key: s for s in steps}
    check(set(bykey) == {"crypto", "worker", "host", "identity"},
          f"four steps, in order: {[s.key for s in steps]}")
    check(bykey["worker"].fix is not None, "the client can be downloaded automatically")
    check(bykey["host"].fix is None and bykey["host"].manual,
          "⛔ the prover CANNOT, and says so rather than offering a button that fails")
    check(not firstrun.ready(steps), "and setup is not ready")
    check("step(s) left" in firstrun.summarise(steps), f"summary: {firstrun.summarise(steps)[:48]}…")

    fetch_worker_checks(d)

    print()
    if fails:
        print(f"FAIL: {fails} check(s)")
        return 1
    print("All checks passed.")
    return 0


def control():
    d = Path(tempfile.mkdtemp())
    broke = 0
    print("── control: the naive setup wizard ──")

    # ⛔ naive 1: a file arrived, so the download worked
    errpage = d / "w"
    errpage.write_bytes(b"<html>404</html>" * 500)
    naive_ok = errpage.is_file() and errpage.stat().st_size > 1000
    real = supervisor.check_worker(errpage)
    ok = naive_ok and not real.ok
    print(f"  {'ok  ' if ok else 'FAIL'} ⛔ control: 'the file exists and is big enough' ACCEPTS an "
          f"8 KB HTML error page as the worker; running it rejects it")
    broke += 1 if ok else 0

    # ⛔ naive 2: offer the biggest binary, or the newest
    cpu = fake_pe(d / "c.exe", ["kernel32.dll"])
    gpu = fake_pe(d / "g.exe", ["kernel32.dll", "nvcuda.dll"])
    gi = supervisor.classify_host(gpu)
    if not gi["driver_present"]:
        naive_pick = max([cpu, gpu], key=lambda p: Path(p).stat().st_size)
        ok = supervisor.classify_host(naive_pick)["startable"] is False or naive_pick == gpu
        print(f"  {'ok  ' if ok else 'FAIL'} ⛔ control: picking by size or recency can hand over a "
              f"CUDA build Windows cannot load on this machine")
        broke += 1 if ok else 0
    else:
        print("  ok   (skipped: this machine HAS an NVIDIA driver, so the trap cannot be shown)")
        broke += 1

    # ⛔ naive 3: any handle counts as named
    ok = bool("ghost:a1b2c3") and firstrun.is_default_handle("ghost:a1b2c3")
    print(f"  {'ok  ' if ok else 'FAIL'} ⛔ control: 'a handle exists' treats ghost:a1b2c3 as a "
          f"name, and every block proved gets credited publicly to that")
    broke += 1 if ok else 0

    # ⛔ naive 4: a corrupt config taken at face value
    os.environ["HAZYNC_HOME"] = str(d / "h2")
    firstrun.config_path().parent.mkdir(parents=True, exist_ok=True)
    firstrun.config_path().write_text("not json at all", encoding="utf-8")
    try:
        json.loads(firstrun.config_path().read_text())
        naive_survived = True
    except ValueError:
        naive_survived = False
    real_cfg = firstrun.load_config()
    ok = (not naive_survived) and real_cfg.get("coord", "").startswith("https://")
    print(f"  {'ok  ' if ok else 'FAIL'} ⛔ control: json.loads() on a corrupt config RAISES, which "
          f"on startup is a program that will not open; load_config falls back to defaults")
    broke += 1 if ok else 0

    print()
    if broke < 4:
        print(f"⛔ CONTROL BROKEN: only {broke} of 4 naive versions failed as expected")
        return 1
    print("CONTROL OK: all four naive versions break where the real logic holds")
    return 0


def live():
    print("── live: download the worker from the public release, with no credentials ──")
    d = tempfile.mkdtemp()
    for k in ("GITHUB_TOKEN", "GH_TOKEN"):
        os.environ.pop(k, None)
    ok, msg = firstrun.fetch_worker(dest_dir=d)
    print(f"  {'ok  ' if ok else 'FAIL'} {msg}")
    return 0 if ok else 1


if __name__ == "__main__":
    if "--control" in sys.argv:
        sys.exit(control())
    rc = main()
    if "--live" in sys.argv:
        rc = live() or rc
    sys.exit(rc)
