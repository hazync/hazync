#!/usr/bin/env python3
"""The Windows supervisor's logic, tested headlessly — no display, no GPU, no Windows.

    python3 test_supervisor.py             # the real logic
    python3 test_supervisor.py --control   # naive versions, each of which must break

⛔ WHY THESE PARTICULAR CONTROLS. Each one is a mistake that has already cost this project:

  * treating a non-canonical METHOD_ID as acceptable — proofs are rejected with exit 78 and the GPU
    burns for nothing; `run-workers.sh` once had three GPUs proving for a day into guaranteed
    rejection, looking busy the whole time.
  * retrying every non-zero exit — that is the same bug: EX_CONFIG means retrying CANNOT help.
  * putting winshim on PYTHONPATH outside Windows. ⚠ I first asserted this SHADOWS the stdlib
    module and misread an AttributeError as proof; measured, `fcntl` is BUILT-IN on this Python and
    cannot be shadowed. It is a real hazard only where fcntl ships as a path-found extension, so the
    gate stays as cheap defence and the control asserts what is actually observable.
  * reading a CUDA failure out of a log without looking for `CUDA ERROR:` — the line only exists
    because of #631, and without it every Windows CUDA failure looks identical.
"""

import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import winconsole as _wc  # noqa: E402
_wc.fix()   # ⛔ BEFORE anything prints: a ✅ on a cp1252 console raises, not degrades

import os
import stat
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import supervisor  # noqa: E402

fails = 0


def check(ok, what):
    global fails
    print(f"  {'ok  ' if ok else 'FAIL'} {what}")
    if not ok:
        fails += 1


def fake_host(dirpath, name, printed):
    """A stand-in for `host method-id`. ⚠ A .bat on Windows, a shell script on POSIX.

    ⛔ The first version wrote `#!/bin/sh` everywhere, which Windows cannot execute — so five
    checks "failed" on Windows against code that was perfectly fine. A fixture that only works on
    one platform turns a portability test into noise.
    """
    if os.name == "nt":
        p = Path(dirpath) / (name + ".bat")
        body = "@echo off\r\n" + "".join(f"echo {ln}\r\n" for ln in printed.splitlines())
        p.write_text(body, encoding="utf-8")
        return p
    p = Path(dirpath) / name
    p.write_text(f'#!/bin/sh\ncat <<\'EOF\'\n{printed}\nEOF\n', encoding="utf-8")
    p.chmod(p.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)
    return p


def fake_worker(dirpath, name="hazync-worker", body='import sys; sys.exit(1)'):
    p = Path(dirpath) / name
    p.write_text(f"#!/usr/bin/env python3\n{body}\n", encoding="utf-8")
    p.chmod(p.stat().st_mode | stat.S_IEXEC)
    return p


def main():
    d = tempfile.mkdtemp()
    CANON = supervisor.CANONICAL_METHOD_ID

    print("── 1. the METHOD_ID check, which is the one that must never be wrong ──")
    good = fake_host(d, "good", f"METHOD_ID {CANON}\n  u32x8   [1, 2, 3]")
    r = supervisor.check_host_binary(good)
    check(r.ok and not r.fatal, f"a canonical id passes ({r.detail})")

    # ⚠ the real output carries a u32x8 line too; a looser parse could pick up those numbers
    r2 = supervisor.check_host_binary(fake_host(d, "withwords", f"METHOD_ID {CANON}\n  u32x8 [2239469623]"))
    check(r2.ok, "the u32x8 decomposition does not confuse the parse")

    bad = fake_host(d, "bad", "METHOD_ID " + "de" * 32)
    rb = supervisor.check_host_binary(bad)
    check((not rb.ok) and rb.fatal, "a NON-canonical id is FATAL, not a warning")
    check(str(supervisor.EX_CONFIG) in rb.detail, "and it names exit 78, so the consequence is explicit")

    rm = supervisor.check_host_binary(Path(d) / "nope")
    check((not rm.ok) and rm.fatal, "a missing binary is fatal")

    noid = supervisor.check_host_binary(fake_host(d, "noid", "hello"))
    check((not noid.ok) and noid.fatal, "output with no image id at all is fatal, not 'probably fine'")

    print("── 1b. the BOARD's image decides, when the board answers (/api/meta) ──")
    OTHER = "88" * 32
    rbm = supervisor.check_host_binary(fake_host(d, "old", f"METHOD_ID {OTHER}"), board_id=OTHER)
    check(rbm.ok and "matches the board" in rbm.detail and "built for" in rbm.detail,
          f"a prover matching the board passes though the app's pin differs, and says so ({rbm.detail[:70]})")
    rnew = supervisor.check_host_binary(good, board_id=OTHER)
    check((not rnew.ok) and rnew.fatal and "install the latest Hazync" in rnew.detail,
          "the app's own image is FATAL when the board has moved on, and the fix is to update Hazync")
    rboth = supervisor.check_host_binary(fake_host(d, "third", "METHOD_ID " + "ab" * 32), board_id=OTHER)
    check((not rboth.ok) and rboth.fatal and "prover from the latest release" in rboth.detail,
          "a prover matching neither is fatal and points at the release's prover")
    check(supervisor.check_host_binary(good, board_id=None).ok, "board unknown: the app's pin stands in (unchanged)")
    ok_, v_ = supervisor.diagnostic_verdict("method-id", 0, f"METHOD_ID {OTHER}", board_id=OTHER)
    check(ok_ and "board" in v_, f"the method-id check reads the board's image too ({v_})")
    ok_, v_ = supervisor.diagnostic_verdict("method-id", 0, f"METHOD_ID {CANON}", board_id=OTHER)
    check(not ok_, "and fails the app's image when the board's differs")
    # ⭐ a REAL board on this machine: the same urllib path, deadline and size cap the window uses
    import http.server as _hs
    import threading as _th
    import time as _time
    reply = {"body": b"", "code": 200, "sleep": 0}

    class _H(_hs.BaseHTTPRequestHandler):
        def do_GET(self):
            _time.sleep(reply["sleep"])
            self.send_response(reply["code"])
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            try:
                self.wfile.write(reply["body"])
            except OSError:
                pass

        def log_message(self, *a):
            pass
    srv = _hs.ThreadingHTTPServer(("127.0.0.1", 0), _H)
    srv.daemon_threads = True
    _th.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        import json as _json
        for body, code, want, says in (
                (_json.dumps({"method_id": OTHER.upper()}).encode(), 200, OTHER, ""),
                (b'{"method_id": "nope"}', 200, None, "without a valid method_id"),
                (b"<html>busy</html>", 200, None, "not with JSON"),
                (b"{}", 503, None, "HTTP 503"),
                (b'{"pad": "' + b"x" * (supervisor.BOARD_BODY_CAP + 10) + b'"}', 200, None, "was not read")):
            reply.update(body=body, code=code, sleep=0)
            got, why = supervisor.board_image(url, deadline=5)
            check(got == want and says in why, f"board {code} {body[:28]!r}… -> {got and got[:8]} / {why[:60]!r}")
        reply.update(body=b"{}", code=200, sleep=4)
        t0 = _time.monotonic()
        got, why = supervisor.board_image(url, deadline=1)
        took = _time.monotonic() - t0
        check(got is None and took < 3.5 and ("within" in why or "timed out" in why),
              f"⛔ a board that stalls is given up on at the deadline ({took:.1f} s: {why[:50]!r})")
        reply.update(sleep=0)
        check(supervisor.board_image("")[1] == "no board address set", "no coordinator: no question asked")
        check("not an http(s) address" in supervisor.board_image("file:///etc/passwd")[1],
              "⛔ only http(s) is ever asked (review L2)")
        check("plain http" in (supervisor.board_address_problem("http://board.example") or "")
              and supervisor.board_address_problem(url) is None
              and supervisor.board_address_problem("https://api.hazync.org") is None,
              "plain http to another machine is flagged; this machine and https are not")
        reply.update(body=_json.dumps({"method_id": OTHER}).encode(), code=200)
        hostb = fake_host(d, "pfb", f"METHOD_ID {CANON}")
        checks_, fatal_ = supervisor.preflight(hostb, fake_worker(d, "pfwb"), identity_dir=d, coord=url)
        check(any(c.name == "host binary" for c in fatal_) and str(hostb) in fatal_[0].detail,
              "preflight with a coordinator asks the board, stops a prover the board would reject, and names its path")
        reply.update(code=500)
        checks_, fatal_ = supervisor.preflight(hostb, fake_worker(d, "pfwb"), identity_dir=d, coord=url)
        hb = [c for c in checks_ if c.name == "host binary"][0]
        bw = [c for c in checks_ if c.name == "board"]
        check(hb.ok and "board's image is unknown" in hb.detail and "HTTP 500" in hb.detail,
              f"⛔ board unreachable: the pin stands in, and the detail says WHY (review M3): {hb.detail[:90]!r}")
        check(bw and not bw[0].ok and not bw[0].fatal, "and a non-fatal 'board' warning row says so")
        ok_, v_ = supervisor.diagnostic_verdict("method-id", 0, f"METHOD_ID {CANON}", board_why="HTTP 500")
        check(ok_ and "board's image unknown: HTTP 500" in v_, f"the method-id check carries the reason too ({v_})")
    finally:
        srv.shutdown()

    print("── 1c. Stop names whatever of the worker's tree survived (review of a04038ce, M3) ──")
    if not supervisor.IS_WINDOWS:
        import subprocess as _sp
        import time as _t2
        p1 = _sp.Popen(["sleep", "30"])
        surv, err = supervisor.stop_tree(p1, wait_s=5)
        check(surv == [] and not err and p1.poll() is not None, f"a worker with no children: stopped, nothing left ({surv})")
        # a "worker" whose child (the prover) outlives a stop that reaches only the parent — the orphan case
        p2 = _sp.Popen(["bash", "-c", "sleep 30 & wait"])
        _t2.sleep(0.5)
        kids = supervisor.descendants(p2.pid, supervisor.process_table())
        surv, err = supervisor.stop_tree(p2, wait_s=5)
        live = {p for p, _, _ in supervisor.process_table()}
        # ⛔ the child a stop of the parent alone would leave (hzengine.exe on Xesktop, 20.12.2026) is ended too
        check(kids and surv == [] and kids[0][0] not in live,
              f"⛔ the child the tree stop missed is ended by PID, not left holding the card ({surv})")
        # and one that cannot be ended is still named by PID and name
        real_run = supervisor.subprocess.run
        supervisor.subprocess.run = lambda cmd, **k: real_run(["true"], **k) if "-KILL" in cmd else real_run(cmd, **k)
        try:
            p3 = _sp.Popen(["bash", "-c", "sleep 30 & wait"])
            _t2.sleep(0.5)
            kids3 = supervisor.descendants(p3.pid, supervisor.process_table())
            surv, err = supervisor.stop_tree(p3, wait_s=5)
        finally:
            supervisor.subprocess.run = real_run
        check(kids3 and surv and surv[0][0] == kids3[0][0] and "sleep" in surv[0][1],
              f"a child that will not end is named by PID and name ({surv}), not silently left holding the card")
        for pid, _ in surv:
            try:
                os.kill(pid, 9)
            except OSError:
                pass
        check(supervisor.descendants(1, [(5, 1, "a"), (6, 5, "b"), (7, 6, "c"), (8, 2, "x")]) == [(5, "a"), (6, "b"), (7, "c")],
              "descendants walks the whole tree, and only that tree")

    print("── 2. exit codes are three different things ──")
    for rc, kind in ((0, "done"), (supervisor.EX_CONFIG, "config"),
                     (supervisor.EX_TEMPFAIL, "idle"), (3, "transient")):
        k, msg = supervisor.classify_exit(rc)
        check(k == kind, f"exit {rc} -> {k}  ({msg[:58]})")
    _, cfg = supervisor.classify_exit(supervisor.EX_CONFIG)
    check("CANNOT help" in cfg, "and EX_CONFIG says retrying cannot help, in those words")

    print("── 3. ⛔ the shim is Windows-only, because it SHADOWS stdlib fcntl ──")
    env_posix = supervisor.worker_env("h", "w", None, None, force_shim=False, base_env={})
    check("PYTHONPATH" not in env_posix,
          "force_shim=False leaves PYTHONPATH alone — real flock stays real")
    env_win = supervisor.worker_env("h", "w", None, None, force_shim=True, base_env={})
    check(supervisor.shim_dir() in env_win.get("PYTHONPATH", ""),
          "force_shim=True puts winshim first on PYTHONPATH")
    env_keep = supervisor.worker_env("h", "w", None, None, force_shim=True,
                                     base_env={"PYTHONPATH": "/already/here"})
    check(env_keep["PYTHONPATH"].endswith("/already/here"),
          "an existing PYTHONPATH is preserved, not replaced")
    check(env_keep["PYTHONPATH"].startswith(supervisor.shim_dir()),
          "and the shim comes FIRST, or the stdlib would win")

    print("── 4. the environment the worker actually needs ──")
    env = supervisor.worker_env("/h/host.exe", "/w/hazync-worker", "/id", "/b",
                                coord_url="https://api.hazync.org", seg_po2=18, base_env={})
    for k, v in (("HAZYNC_HOST", "/h/host.exe"), ("HAZYNC_HOME", "/id"),
                 ("BUNDLE_DIR", "/b"), ("COORD_URL", "https://api.hazync.org"),
                 ("HAZYNC_SEG_PO2", "18"), ("PYTHONUNBUFFERED", "1")):
        check(env.get(k) == v, f"{k}={v}")
    check("HAZYNC_GPU_LOCK" in env and "/tmp/hazync-gpu.lock" != env["HAZYNC_GPU_LOCK"]
          or os.name != "nt",
          "HAZYNC_GPU_LOCK is always set — the worker's default is a POSIX /tmp path")

    print("── 5. the lines a person must not miss ──")
    cases = [
        ('CUDA ERROR: cudaMalloc@ntt.cuh:12 failed: "out of memory"', "cuda-error"),
        ("fatal runtime error: Rust cannot catch foreign exceptions, aborting", "abort"),
        ("PROVED in 2875.1s — receipt VERIFIED against METHOD_ID", "proved"),
        ("claimed block 140125 (yours for 60 min)", "claimed"),
        ("   Compiling serde v1.0", None),
    ]
    for line, want in cases:
        got = supervisor.interesting_line(line)
        check(got == want, f"{str(want):<11} <- {line[:52]}")

    print("── 6. stopping takes the TREE, without os.killpg ──")
    cmd = supervisor.stop_command(1234)
    check("1234" in " ".join(cmd), f"names the pid ({' '.join(cmd)})")
    check("killpg" not in " ".join(cmd), "and does not use os.killpg, which Windows lacks")
    if supervisor.IS_WINDOWS:
        check("/T" in cmd, "on Windows it uses taskkill /T so a prove is not orphaned")

    print("── 7. known failures are translated, not echoed ──")
    # ⛔ Every one of these is a string this project actually hit. A newcomer meeting the same text
    # has none of the context that made it diagnosable.
    for text, must in [
        ("fatal runtime error: Rust cannot catch foreign exceptions, aborting", "discarded"),
        # ⚠ Was pinned to the phrase "real GPU error". explain() now QUOTES the GPU's own text
        # instead of describing it, which is more useful and is what this should assert: the
        # verbatim error, including where in the kernel it came from.
        ('CUDA ERROR: cudaMalloc@ntt.cuh:12 failed: "out of memory"', "cudaMalloc@ntt.cuh:12"),
        ("thread panicked: out of memory", "75 GB"),
        ("No module named 'fcntl'", "bug in this program"),
        ("FATAL: guest id mismatch — every proof this worker makes will be REJECTED.", "different image"),
    ]:
        got = supervisor.explain(text)
        check(bool(got) and must in got, f"{text[:44]:46} -> mentions {must!r}")
    check(supervisor.explain("   Compiling serde v1.0") is None,
          "and ordinary output gets no invented explanation")
    # ⛔ (31.12.2026) a line that only MENTIONS method_id is not a mismatch: a PC anchoring fine was told it was
    check(supervisor.explain('board /api/meta answered {"method_id": "f59101e1..."}') is None,
          "a line that only mentions method_id is not called a mismatch")

    print("── 8. a diagnostic verdict reads the OUTPUT, not the exit code ──")
    cases = [
        ("method-id", 0, "METHOD_ID " + supervisor.CANONICAL_METHOD_ID, True),
        ("method-id", 0, "METHOD_ID " + "de" * 32, False),
        ("method-id", 0, "", False),
        ("selftest", 0, "✓ proved a real block end to end — your prover works\nALL GOOD — you're ready.", True),
        # ⛔ THE ONE THAT MATTERS: exit 0 with no pass line must FAIL. A check that passes on
        # silence is not a check, and this project has been bitten by exactly that shape.
        ("selftest", 0, "started, then nothing", False),
        # a selftest that verified a board proof but never proved anything is not a pass either
        ("selftest", 0, "ALL GOOD — you're ready.", False),
        ("selftest", 134, "fatal runtime error: Rust cannot catch foreign exceptions", False),
        # the CORE host's checks are gone: a name with no verdict must never pass on exit 0
        ("regress", 0, ">>> REGRESSION PASS ✓", False),
    ]
    for name, rc, out, want in cases:
        ok, msg = supervisor.diagnostic_verdict(name, rc, out)
        check(ok == want, f"{name:12} rc={rc:<4} -> {'pass' if ok else 'FAIL'}  ({msg[:44]})")
    # ⛔ (31.12.2026) board slow to answer: an engine prover making the engine image must still PASS, not be compared
    # with the RISC Zero image and called wrong; and with the engine stand-in the old image fails
    ENG = supervisor.CANONICAL_ENGINE_IMAGE_ID
    ok, msg = supervisor.diagnostic_verdict("method-id", 0, "METHOD_ID " + ENG, board_why="timed out", canonical=ENG)
    check(ok, f"board unknown: the engine prover is checked against the engine image ({msg[:60]})")
    ok, msg = supervisor.diagnostic_verdict("method-id", 0, "METHOD_ID " + supervisor.CANONICAL_METHOD_ID,
                                            board_why="timed out", canonical=ENG)
    check(not ok, "and the old image fails against it")
    check(supervisor.diagnostic_command("C:/h/host.exe", "selftest", "C:/h/hazync-worker", "py.exe")[-1]
          == "selftest" and supervisor.diagnostic_command("C:/h/host.exe", "method-id") == ["C:/h/host.exe", "method-id"],
          "selftest runs the client's `selftest`; method-id runs the host")

    print("── 9. the verdict line ──")
    check(supervisor.summarise([r]) == "ready", "all-ok reads 'ready'")
    check("cannot start" in supervisor.summarise([rb]), "a fatal check blocks starting")
    warn = supervisor.CheckResult("GPU", False, "no nvidia-smi", fatal=False)
    check("warning" in supervisor.summarise([r, warn]), "a non-fatal failure is a warning, not a block")

    print("── the worker must be able to PRINT ITS OWN HELP on a cp1252 machine ──")
    # ⛔⛔ MEASURED ON WINDOWS 2026-10-05. The client downloaded correctly and was then rejected as "it
    # does not run", because the first thing check_worker asks it to do is print its help -- and the
    # worker's docstring contains ⛔ (U+26D4), which cp1252 cannot encode. It died with
    # UnicodeEncodeError before doing anything. The worker is a release asset used exactly as it ships,
    # so the only place to fix it is the environment we hand it.
    env = supervisor.worker_env(host_path=None, worker_path=None, identity_dir=None, bundle_dir=None)
    check(env.get("PYTHONIOENCODING") == "utf-8",
          f"worker_env sets PYTHONIOENCODING=utf-8 (got {env.get('PYTHONIOENCODING')!r})")

    # ⭐ PROVE THE PREMISE rather than assert it: cp1252 really cannot encode that character, and utf-8
    # really can. If a future Windows defaults to utf-8, this stops being load-bearing and should say so.
    try:
        "\u26d4".encode("cp1252")
        check(False, "cp1252 unexpectedly encoded U+26D4 — this assertion is no longer load-bearing")
    except UnicodeEncodeError:
        check(True, "cp1252 genuinely cannot encode U+26D4, which is why the variable is needed")
    check("\u26d4".encode("utf-8") == b"\xe2\x9b\x94", "and utf-8 can")

    # and the decode side must match, or the fix turns into mojibake
    import inspect
    rsrc = inspect.getsource(supervisor._run)
    check('encoding="utf-8"' in rsrc,
          "_run decodes as utf-8 too — text=True alone uses the LOCALE encoding, i.e. cp1252 on Windows")

    print("── a failing --help must report the END of the traceback ──")
    # ⛔ A Python traceback puts the EXCEPTION last; its first 160 characters are the word "Traceback"
    # and a file path. Showing the head is showing everything except the answer.
    csrc = inspect.getsource(supervisor.check_worker)
    check("[-6:]" in csrc or "splitlines()[-" in csrc,
          "check_worker reports the LAST lines of the output, not the first")
    check("[:160]" not in csrc,
          "and no longer truncates to the first 160 characters, which hid the real error")

    print("── which checks may run themselves ──")
    # ⭐ Asked directly: "all of these checks should be automatic surely on startup?" -- and for two
    # of the three the answer is yes. The distinction is COST, so it is asserted rather than left to
    # whoever edits the list next.
    auto = supervisor.AUTO_DIAGNOSTICS
    check("method-id" in auto,
          f"the cheap check runs automatically ({auto})")
    check("selftest" not in auto,
          "⛔ the selftest, which proves a real block, does NOT — starting it uninvited pins the machine")
    # ⚠ A timeout is the honest measure of what a check costs. Anything allowed to run at startup
    # must be bounded by something a person would not notice; this catches a future check being
    # flagged auto= with an hour-long budget.
    slow = [d[0] for d in supervisor.DIAGNOSTICS if d[4] and d[3] > 600]
    check(not slow, f"nothing automatic has a timeout over 10 minutes{f' — {slow}' if slow else ''}")
    check(all(len(d) == 5 for d in supervisor.DIAGNOSTICS),
          "every diagnostic declares (name, title, note, timeout, auto)")

    print("── ⛔⛔ a real CUDA ERROR line must outrank the abort that follows it ──")
    # The 2026-10-04 build prints the GPU's own error AND THEN still aborts, so BOTH strings appear
    # in one output. First-match ordering explained the abort — "if there is none, you are on an
    # older binary" — which is exactly backwards when the line IS there. It would have told the one
    # person running the new build that they were on the old one, and discarded the only evidence
    # hazync#631 has ever produced.
    both = ("=== PROVING block 170 chain_step (real STARK receipt) ===\n"
            "CUDA ERROR: out of memory\n"
            "fatal runtime error: Rust cannot catch foreign exceptions, aborting")
    check(supervisor.cuda_error_text(both) == "out of memory",
          f"the GPU's own message is extracted ({supervisor.cuda_error_text(both)!r})")
    why = supervisor.explain(both) or ""
    check("out of memory" in why, "explain() quotes the real error")
    check("older binary" not in why,
          "⛔ and does NOT claim they are on an older binary when the line is present")
    check("75 GB" in why and "SEG_PO2" not in why, "and gives the engine's memory advice, not RISC Zero's knob")

    # an unknown CUDA error must still be reported verbatim rather than guessed at
    odd = "CUDA ERROR: unspecified launch failure\nfatal runtime error: Rust cannot catch foreign exceptions"
    why2 = supervisor.explain(odd) or ""
    check("unspecified launch failure" in why2, "an unfamiliar GPU error is quoted, not swallowed")

    # ⚠ and the OLD build, which prints no such line, must keep its original explanation
    old_only = "fatal runtime error: Rust cannot catch foreign exceptions, aborting"
    check(supervisor.cuda_error_text(old_only) is None, "no CUDA line in old output")
    check("older binary" in (supervisor.explain(old_only) or ""),
          "the old build is still told it is the old build")

    print("── ⛔⛔ hazync#631: an unsupported GPU is not a broken driver ──")
    # 📏 Measured 2026-10-05, GTX 1050 Ti, with the build that finally prints the GPU's own error:
    #   cudaErrorNoDevice@sppark/util/all_gpus.cpp:43 — "no CUDA-capable device is detected"
    # on a machine where nvidia-smi lists the card. all_gpus.cpp keeps only prop.major >= 7, sppark
    # sets that to "Volta and forward", and a 1050 Ti is 6.1 — filtered out, list empty, synthetic
    # error. ⭐ The same card fails identically on Linux: this was never a Windows bug.
    nodev = ('CUDA ERROR: cudaErrorNoDevice@sppark/util/all_gpus.cpp:43 failed: '
             '"no CUDA-capable device is detected"')
    why = supervisor.explain(nodev) or ""
    check("compute capability" in why, "explain() names compute capability, not a driver fault")
    check("7.0" in why or "7" in why, "and the floor that applies")
    check("CPU build" in why, "and what to do instead")
    check("out of memory" not in why.lower(),
          "⛔ and does NOT send someone to lower HAZYNC_SEG_PO2 — VRAM is irrelevant here")

    print("── a long check must show progress while it runs ──")
    # ⛔⛔ Reported from a real machine: "trying to prove via cpu but there isn't any form of
    # progress being shown". _run returns everything only when the process EXITS, so a 2,875 s
    # prove showed nothing for forty minutes — and the prover is not silent, it prints
    # "0/2 segments  10s elapsed, ~0s left" as it goes. A long job that shows nothing is
    # indistinguishable from a hung one.
    import time as _t
    seen = []
    t0 = _t.time()
    rc, out = supervisor.run_stream(
        [sys.executable, "-u", "-c",
         "import time,sys\nfor i in range(3):\n print(f'  {i}/3 segments', flush=True)\n"
         " time.sleep(0.1)"],
        timeout=30, on_line=lambda l: seen.append((_t.time() - t0, l)))
    check(rc == 0, f"run_stream returns the exit code (rc={rc})")
    check(len(seen) == 3, f"every line is delivered ({len(seen)})")
    check(all(l in out for _, l in seen), "and the full output is still returned for the verdict")

    # ⭐ The point is WHEN a line arrives, not that it arrives -- buffered output lands only at exit.
    # ⛔⛔ BUT THE OLD VERSION MEASURED THE SPREAD BETWEEN LINES 0.3 s APART, AND THAT IS THE
    # PARENT'S READ TIMING, NOT THE CHILD'S WRITE TIMING. If the reader is descheduled for a moment
    # -- an ordinary thing on a loaded box -- all three lines are already in the pipe and arrive in
    # one burst, collapsing the spread and failing a correct implementation. It flaked roughly one
    # run in six here, and I twice blamed something else for it.
    # ⇒ One line, then a LONG silence before exit. Streaming delivers it almost immediately;
    # buffering could not deliver it until the process ended. The margin is the whole tail sleep,
    # so scheduling noise cannot close it.
    first = []
    t1 = _t.time()
    rc2, _ = supervisor.run_stream(
        [sys.executable, "-u", "-c",
         "import time\nprint('  0/1 segments', flush=True)\ntime.sleep(2.0)"],
        timeout=30, on_line=lambda l: first.append(_t.time() - t1))
    total = _t.time() - t1
    check(rc2 == 0 and len(first) == 1, f"the long-running process delivered its line (rc={rc2})")
    check(total > 1.5, f"and really did run for its full {total:.1f}s")
    check(first and first[0] < total / 2,
          f"⭐ the line arrived at {first[0]:.2f}s of a {total:.1f}s run — streamed, not buffered")

    # ⚠ The timeout must fire on a SILENT process — the case a timeout exists for. A check in the
    # read loop cannot, because the loop is blocked waiting for a line that never comes.
    t1 = _t.time()
    rc2, _ = supervisor.run_stream([sys.executable, "-u", "-c", "import time; time.sleep(30)"],
                                   timeout=2)
    took = _t.time() - t1
    check(took < 10, f"a silent process is killed by the watchdog ({took:.1f}s, not 30s)")
    check(rc2 != 0, f"and that is reported as a failure (rc={rc2})")

    print("── the GPU check must honour a lowered sppark floor ──")
    # ⚠ Seen on a real machine: after pointing at a build that CAN lower the floor, the check still
    # said "use the CPU build". Telling someone to undo the thing they just did is how a check
    # stops being read.
    _real_run, _real_env = supervisor._run, dict(os.environ)
    try:
        supervisor._run = lambda *a, **k: (0, "NVIDIA GeForce GTX 1050 Ti, 4096 MiB, 566.14, 6.1")
        os.environ.pop("HAZYNC_SPPARK_MIN_MAJOR", None)
        r = supervisor.check_gpu()
        check(not r.ok and "compute capability 6.1" in r.detail,
              "a 6.1 card fails by default, naming the capability")
        check("below the supported floor" in r.detail,
              "and says what could change that (the Setup tab's opt-in, by its label)")

        os.environ["HAZYNC_SPPARK_MIN_MAJOR"] = "6"
        r2 = supervisor.check_gpu()
        check(r2.ok, "with the floor lowered it is accepted")
        check("unproven" in r2.detail and "1050 Ti" in r2.detail,
              "⛔ but says what is proved (one GTX 1050 Ti, hazync#727) and that other cards are UNPROVEN")

        os.environ["HAZYNC_SPPARK_MIN_MAJOR"] = "7"
        check(not supervisor.check_gpu().ok, "an override that does not help still fails")
        os.environ["HAZYNC_SPPARK_MIN_MAJOR"] = "5"
        check(not supervisor.check_gpu().ok, "a floor below 6 is ignored, as sppark ignores it (hazync#727)")
        os.environ["HAZYNC_SPPARK_MIN_MAJOR"] = "nonsense"
        check(not supervisor.check_gpu().ok, "and a nonsense value is ignored, not trusted")
    finally:
        supervisor._run = _real_run
        os.environ.clear(); os.environ.update(_real_env)

    print("── the floor override is opt-in, and absent unless asked for ──")
    base = {"PATH": "/usr/bin"}
    e_off = supervisor.worker_env("h", "w", None, d, base_env=dict(base))
    check("HAZYNC_SPPARK_MIN_MAJOR" not in e_off,
          "⛔ the override is ABSENT by default — sppark's floor stands unless someone asks")
    e_on = supervisor.worker_env("h", "w", None, d, base_env=dict(base), spark_min_major=6)
    check(e_on.get("HAZYNC_SPPARK_MIN_MAJOR") == "6", "and set when it is asked for")
    # ⚠ It must reach the worker as a STRING; an int in the environment raises on Popen.
    check(isinstance(e_on.get("HAZYNC_SPPARK_MIN_MAJOR"), str), "as a string, which os.environ requires")
    e_zero = supervisor.worker_env("h", "w", None, d, base_env=dict(base), spark_min_major=0)
    check("HAZYNC_SPPARK_MIN_MAJOR" not in e_zero,
          "⚠ and a falsy value does not set an empty override, which sppark would ignore anyway")

    print("── a GPU problem must NEVER stop someone starting ──")
    # ⛔⛔ THE WHOLE POINT OF THE APP IS THAT NOBODY IS TURNED AWAY FOR THEIR HARDWARE. The CPU build
    # works everywhere, so no GPU finding -- missing, too old, undriveable, nvidia-smi absent -- may
    # ever be fatal. Nothing asserted this, and one `fatal=True` added to a GPU check would lock out
    # every CPU-only contributor silently: Start simply stays greyed out with a GPU complaint beside
    # it, which reads as "your machine is not good enough".
    import inspect as _inspect
    _src = _inspect.getsource(supervisor)
    _gpu_calls = [b for b in _src.split("CheckResult(")[1:] if b.startswith('"GPU"')]
    check(len(_gpu_calls) >= 3, f"found the GPU checks to inspect ({len(_gpu_calls)})")
    check(all("fatal=True" not in b.split("\n\n")[0] for b in _gpu_calls),
          "⛔ no GPU CheckResult is fatal — a card problem never blocks Start")

    # ⚠ And behaviourally, not just structurally: a machine with NO GPU at all must still be allowed
    # to start, provided the things that genuinely matter are present.
    _gf, _run_real = supervisor.gpu_facts, supervisor._run
    try:
        supervisor.gpu_facts = lambda: None
        supervisor._run = lambda cmd, **kw: (1, "nvidia-smi: not found")
        host = fake_host(d, "pf", f"METHOD_ID {CANON}\n  u32x8   [1]")
        checks, fatal = supervisor.preflight(host, fake_worker(d, "pfw"), identity_dir=d)
        gpu_bad = [c for c in checks if c.name == "GPU" and not c.ok]
        check(bool(gpu_bad), "with no GPU the GPU check does report a problem")
        check(not any(c.name == "GPU" for c in fatal),
              "⛔ but it is NOT among the fatal ones, so Start stays available")
    finally:
        supervisor.gpu_facts, supervisor._run = _gf, _run_real

    print("── several GPUs: judge by the best card, not by enumeration order ──")
    # ⛔ AN ORDINARY UPGRADE PATH BREAKS THIS. Someone who adds an RTX 3080 beside an old GTX 1060
    # has both listed, and nvidia-smi's order is not theirs to control. Reading line one could send
    # that machine to the CPU build while sppark -- which keeps every card over its floor -- would
    # have used the 3080 quite happily.
    _real = supervisor._run
    try:
        def two_cards(cmd, **kw):
            return 0, ("NVIDIA GeForce GTX 1060, 6144 MiB, 566.14, 6.1\n"
                       "NVIDIA GeForce RTX 3080, 10240 MiB, 566.14, 8.6\n")
        supervisor._run = two_cards
        g = supervisor.gpu_facts()
        check(g and g["name"].endswith("3080"), f"the 3080 is chosen over the 1060 listed first ({g and g['name']})")
        check(g.get("gpu_count") == 2, "and both cards are counted")
        r = supervisor.recommend(g)
        check(r["build"] == "cuda", "⛔ so the machine is NOT sent to the CPU build")
        check("2 GPUs found" in r["why"], "⚠ and the advice says which card it is talking about")

        # ⚠ COMPUTE BEATS MEMORY. A big old card must not outrank a usable newer one, or the
        # ordering fix just moves the same failure somewhere less obvious.
        def big_old_first(cmd, **kw):
            return 0, ("NVIDIA TITAN Xp, 12288 MiB, 566.14, 6.1\n"
                       "NVIDIA GeForce RTX 2060, 6144 MiB, 566.14, 7.5\n")
        supervisor._run = big_old_first
        g2 = supervisor.gpu_facts()
        check(g2 and g2["name"].endswith("2060"),
              f"⛔ a 6 GB compute-7.5 card beats a 12 GB compute-6.1 one ({g2 and g2['name']})")

        def one_card(cmd, **kw):
            return 0, "NVIDIA GeForce RTX 4090, 24576 MiB, 566.14, 8.9\n"
        supervisor._run = one_card
        g3 = supervisor.gpu_facts()
        check(g3.get("gpu_count") == 1 and "GPUs found" not in supervisor.recommend(g3)["why"],
              "a single card is unchanged, and says nothing about multiples")
    finally:
        supervisor._run = _real

    print("── \"nvidia-smi is not on PATH\" is not \"you have no GPU\" ──")
    # ⛔ THE FAILURE THIS PREVENTS IS SILENT AND EXPENSIVE. nvidia-smi normally lives in System32,
    # but older and some OEM driver installs leave it only under Program Files\NVIDIA
    # Corporation\NVSMI, which is not on PATH. The window then said "No NVIDIA driver was found"
    # and sent a perfectly good card to the CPU build -- a measured ~13x slowdown the owner would
    # never understand. Nothing errors, nothing looks wrong; they just quietly get the slow path.
    # ⛔⛔ PATCH DATA, NOT os.path. My first version did
    #     supervisor.os.path.isfile = lambda p: "System32" in p
    # and `supervisor.os` IS the os module, so that replaced os.path.isfile PROCESS-WIDE while
    # recommend() -> gpu_facts() -> subprocess ran underneath it. The suite then failed
    # intermittently and I blamed a file-copy race. Pointing the FALLBACK LIST at a real temp file
    # tests the same logic without mutating anything global.
    _which, _fallbacks = supervisor.shutil.which, supervisor._NVSMI_FALLBACKS
    try:
        supervisor.shutil.which = lambda _n: None               # never on PATH, for both cases
        supervisor._NVSMI_FALLBACKS = (os.path.join(d, "definitely-not-here.exe"),)
        r = supervisor.recommend(None)
        check(r["build"] == "cpu", "with no way to ask, it still recommends something that works")
        check("could not be found" in r["why"],
              "⛔ and says nvidia-smi could not be FOUND, not that there is no GPU")
        check("not the same as not having one" in r["why"].lower(),
              "⭐ explicitly: this is not a verdict on their hardware")
        check("path" in r["why"].lower(), "and tells them how to fix it")
        check("works anywhere" in r["why"], "⚠ and still says the CPU build works anywhere")

        planted = os.path.join(d, "nvidia-smi.exe")             # present, just not on PATH
        open(planted, "w").close()
        supervisor._NVSMI_FALLBACKS = (planted,)
        check(supervisor.nvidia_smi() == planted,
              "⚠ a card whose nvidia-smi is off PATH is found via the known locations")
        check("could not be found" not in supervisor.recommend(None)["why"],
              "and that machine is no longer told the tool is missing")
    finally:
        supervisor.shutil.which, supervisor._NVSMI_FALLBACKS = _which, _fallbacks

    print("── a hard GPU error must not be sold as worth retrying ──")
    k, msg = supervisor.classify_exit(1, saw_cuda_error=True)
    check(k == "gpu", f"exit 1 after a CUDA error is 'gpu', not 'transient' (got {k})")
    check("same wall" in msg.lower(), "⛔ and says a retry changes nothing")
    check("cpu build" in msg.lower(), "⭐ and names what to do instead")
    k2, msg2 = supervisor.classify_exit(1, saw_cuda_error=False)
    check(k2 == "transient", "⚠ the same exit WITHOUT a GPU error is still transient")
    check("retried" not in msg2, "and no longer claims it was retried, because nothing retries")
    check(supervisor.classify_exit(0)[0] == "done", "a clean exit is unaffected")
    check(supervisor.classify_exit(supervisor.EX_CONFIG)[0] == "config",
          "and EX_CONFIG still stops, GPU error or not")

    print("── the worker's own advice must never be read as evidence (hazync#631) ──")
    # ⛔ THIS IS THE ACTUAL OUTPUT FROM A REAL GTX 1050 Ti, 2026-10-07. The worker prints that hint
    # on EVERY CUDA failure, and it contains the words "out of memory", so a substring match told a
    # card failing with cudaErrorNotSupported that it had run out of VRAM. That answer is confident
    # and actionable and WRONG: a newcomer lowers HAZYNC_SEG_PO2, fails identically, and gives up.
    REAL = (
        'CUDA ERROR: cudaStreamCreateWithFlags(&stream, cudaStreamNonBlocking)'
        '@sppark\\sppark\\util\\gpu_t.cuh:62 failed: "operation not supported"\n'
        "  (the abort that follows is this error crossing C++ -> Rust on MSVC;\n"
        "   if it mentions out of memory, retry with a lower HAZYNC_SEG_PO2)\n"
        "fatal runtime error: Rust cannot catch foreign exceptions, aborting\n"
    )
    said = supervisor.explain(REAL) or ""
    check("ran out of memory" not in said.lower(),
          "⛔ a cudaErrorNotSupported failure is NOT reported as out of memory")
    check("operation not supported" in said.lower(),
          "and the real GPU error is quoted back instead")

    # ⛔⛔ AND THE LINE ON ITS OWN, WHICH IS HOW THE WINDOW ACTUALLY SEES IT. The GUI streams worker
    # output and explains it LINE BY LINE, so the hint arrives with no CUDA ERROR beside it and the
    # early return in explain() never fires. My first version of this test passed the whole block,
    # took that early return, and therefore PASSED AGAINST THE BUG -- it proved nothing.
    HINT = "   if it mentions out of memory, retry with a lower HAZYNC_SEG_PO2)"
    alone = supervisor.explain(HINT)
    check(not (alone and "ran out of memory" in alone.lower()),
          "⛔⛔ the hint line ALONE does not produce out-of-memory advice (the real bug)")
    check(supervisor.interesting_line(HINT) != "oom",
          "⛔ nor is it flagged as an OOM event in the log pane")
    # ⚠ NOT a `CUDA ERROR:` line here — interesting_line classifies those as "cuda-error" first,
    # which is right: that is the more prominent category. The OOM branch is for the plainer forms.
    check(supervisor.interesting_line("memory allocation failed: out of memory") == "oom",
          "⚠ while a plain out-of-memory line still is")
    check(supervisor.interesting_line('CUDA ERROR: x failed: "out of memory"') == "cuda-error",
          "and a CUDA ERROR line is flagged as that, not demoted to oom")

    # ⚠ AND THE FIX MUST NOT BREAK THE TRUE CASE. A genuine OOM still has to say so, or this trade
    # has only moved the wrong answer somewhere else.
    TRUE_OOM = ('CUDA ERROR: cudaMalloc@x.cuh:1 failed: "out of memory"\n'
                "   if it mentions out of memory, retry with a lower HAZYNC_SEG_PO2)\n")
    said2 = supervisor.explain(TRUE_OOM) or ""
    check("75 GB" in said2,
          "⚠ a REAL out-of-memory error still gets the memory advice")

    # ⭐ AND IT MUST BE ACTIONABLE, NOT MERELY TRUE. "that is the cause" is correct and leaves a
    # newcomer with nothing to do. The point of this app is that people can contribute from the
    # machine they own, so a card that cannot drive CUDA must be told what DOES work and what it
    # costs them -- 13x slower is a decision someone can make; silence is not.
    said3 = supervisor.explain(
        'CUDA ERROR: cudaStreamCreateWithFlags@gpu_t.cuh:62 failed: "operation not supported"') or ""
    check("cpu build" in said3.lower(), "a card the prover cannot drive is pointed at the CPU build")
    check("13x" in said3.lower(), "⭐ and told what that costs, from the measured figure")
    check("727" in said3, "and the issue is named, so it is findable (hazync#727, which resolved #631's Pascal failure)")

    check(supervisor.is_worker_hint("   if it mentions out of memory, retry with a lower HAZYNC_SEG_PO2)"),
          "the hint line is recognised as the worker's own boilerplate")
    check(not supervisor.is_worker_hint('CUDA ERROR: x failed: "out of memory"'),
          "and a real error line is not mistaken for it")

    print("── every card a newcomer might actually own gets a sane answer ──")
    # ⭐ THE APP'S PURPOSE IS THAT PEOPLE CAN PROVE ON THE MACHINE THEY HAVE, so "what does it say
    # to THIS card" has to hold across the whole range, not just the one laptop that was handy.
    # (name, cc_major, cc_minor, vram_mb, expected build)
    CARDS = [
        ("GTX 980",        5, 2,  4096, "cpu"),    # Maxwell
        ("GTX 1050 Ti",    6, 1,  4096, "cpu"),    # the measured one
        ("GTX 1080 Ti",    6, 1, 11264, "cpu"),    # ⚠ plenty of VRAM, still below the floor
        ("Tesla P100",     6, 0, 16384, "cpu"),    # ⛔ 16 GB and a datacentre card — compute still decides
        ("GTX 1660 Super", 7, 5,  6144, "cuda"),   # Turing, the cheapest card that clears the floor
        ("RTX 2060",       7, 5,  6144, "cuda"),
        ("RTX 3060",       8, 6, 12288, "cuda"),
        ("RTX 3090",       8, 6, 24576, "cuda"),
        ("RTX 4090",       8, 9, 24576, "cuda"),
        ("A40",            8, 6, 46080, "cuda"),
    ]
    for name, maj, minr, vram, want in CARDS:
        r = supervisor.recommend({"name": name, "cc_major": maj, "cc_minor": minr, "vram_mb": vram})
        ok = r["build"] == want and name in r["why"] and f"{maj}.{minr}" in r["why"]
        check(ok, f"{name:<14} compute {maj}.{minr}, {vram:>5} MiB -> {r['build']}")
        if want == "cuda":
            # ⚠ A CUDA recommendation without a segment size is not a recommendation; the user is
            # left to discover HAZYNC_SEG_PO2 by running out of memory.
            check(r["seg_po2"] is not None, f"  and {name} is given a HAZYNC_SEG_PO2 ({r['seg_po2']})")

    # ⛔ VRAM MUST NOT RESCUE A CARD BELOW THE FLOOR. A 16 GB P100 and a 4 GB 1050 Ti are both CPU,
    # and if that ever flips, somebody with a big old card is sent down a path that cannot work.
    big_old = supervisor.recommend({"name": "Tesla P100", "cc_major": 6, "cc_minor": 0, "vram_mb": 16384})
    check(big_old["build"] == "cpu", "⛔ 16 GB of VRAM does not lift a compute-6.0 card over the floor")
    # ⚠ And a small modern card is still CUDA, with the honest caveat rather than a refusal.
    small_new = supervisor.recommend({"name": "RTX 2060", "cc_major": 7, "cc_minor": 5, "vram_mb": 6144})
    check(small_new["build"] == "cuda" and "not a promise" in small_new["why"],
          "⚠ a 6 GB modern card is CUDA, and told the segment size is a starting point")
    check(supervisor.recommend(None if supervisor.gpu_facts() else {})["build"] in ("cpu", "cuda"),
          "a machine with no readable GPU still gets a decision, not an exception")

    print()
    if fails:
        print(f"FAIL: {fails} check(s)")
        return 1
    print("All checks passed.")
    return 0


def control():
    """Naive versions, each of which must BREAK. Exits 0 when they all do."""
    d = tempfile.mkdtemp()
    CANON = supervisor.CANONICAL_METHOD_ID
    broke = 0
    print("── control: the naive supervisor ──")

    # ⛔ naive 1: "it printed an id, good enough"
    bad = fake_host(d, "bad", "METHOD_ID " + "de" * 32)
    rc, out = supervisor._run([str(bad), "method-id"])
    naive_ok = rc == 0 and supervisor.HEX64.search(out) is not None
    real = supervisor.check_host_binary(bad)
    ok = naive_ok and not real.ok
    print(f"  {'ok  ' if ok else 'FAIL'} ⛔ control: 'exit 0 and some 64-hex' ACCEPTS a non-canonical "
          f"binary; the real check calls it fatal")
    broke += 1 if ok else 0

    # ⛔ naive 2: every non-zero exit is transient
    naive = {rc: "retry" for rc in (1, 3, supervisor.EX_CONFIG, supervisor.EX_TEMPFAIL)}
    kinds = {rc: supervisor.classify_exit(rc)[0] for rc in naive}
    ok = naive[supervisor.EX_CONFIG] == "retry" and kinds[supervisor.EX_CONFIG] == "config"
    print(f"  {'ok  ' if ok else 'FAIL'} ⛔ control: 'non-zero = retry' would retry EX_CONFIG for "
          f"ever — three GPUs once did exactly that for a day")
    broke += 1 if ok else 0

    # ⛔ naive 3: always add the shim
    always = supervisor.worker_env("h", "w", None, None, force_shim=True, base_env={})
    gated = supervisor.worker_env("h", "w", None, None, force_shim=False, base_env={})
    ok = "PYTHONPATH" in always and "PYTHONPATH" not in gated
    print(f"  {'ok  ' if ok else 'FAIL'} ⛔ control: the gate is what keeps winshim off POSIX "
          f"PYTHONPATH at all — whether it COULD shadow depends on the Python build, see below")
    broke += 1 if ok else 0
    # and prove the shadowing is real, not theoretical
    # ⛔⛔ AND HERE IS WHAT I GOT WRONG ABOUT THAT. I claimed winshim on PYTHONPATH would shadow
    # the stdlib `fcntl` on POSIX, and "demonstrated" it by reading an AttributeError. Measured:
    #
    #   fcntl.__file__ : <built-in>
    #
    # On this Python `fcntl` is a BUILT-IN module, so `BuiltinImporter` resolves it from
    # sys.meta_path BEFORE the path finder ever looks at PYTHONPATH — the shim cannot win. The
    # AttributeError I read as proof was just the built-in module having no __file__.
    #
    # ⚠ The hazard is BUILD-DEPENDENT, not imaginary: where `fcntl` ships as a shared extension in
    # lib-dynload it IS found via sys.path and PYTHONPATH would shadow it. ⇒ Keep the Windows-only
    # gate as cheap defence, and assert the thing that is actually TRUE here rather than a story.
    import subprocess
    probe = subprocess.run(
        [sys.executable, "-c",
         "import fcntl, sys\n"
         "print('builtin' if 'fcntl' in sys.builtin_module_names else getattr(fcntl, '__file__', '?'))"],
        env={"PYTHONPATH": supervisor.shim_dir(), "PATH": "/usr/bin:/bin"},
        capture_output=True, text=True)
    where = (probe.stdout or "").strip()
    builtin = where == "builtin" or where == "<built-in>"
    shadowed = supervisor.shim_dir() in where
    ok = builtin or shadowed          # one of the two must be observably true
    print(f"  {'ok  ' if ok else 'FAIL'} ⛔ control: with winshim on PYTHONPATH, POSIX `fcntl` "
          f"resolves to {where!r} — "
          + ("BUILT-IN, so the shim cannot shadow it here and the gate is defence, not a fix"
             if builtin else "the SHIM, so the gate is load-bearing on this build"))
    broke += 1 if ok else 0

    # ⛔ naive 4: scan a log for "error" instead of the specific marker
    log = ['   Compiling thiserror v2.0.18',
           'CUDA ERROR: cudaMalloc@ntt.cuh:12 failed: "out of memory"']
    naive_hits = [l for l in log if "error" in l.lower()]
    real_hits = [l for l in log if supervisor.interesting_line(l) == "cuda-error"]
    ok = len(naive_hits) == 2 and len(real_hits) == 1
    print(f"  {'ok  ' if ok else 'FAIL'} ⛔ control: a bare 'error' scan matches `thiserror` "
          f"({len(naive_hits)} hits); the marker match finds {len(real_hits)}")
    broke += 1 if ok else 0

    # ⛔ naive 5: judge a diagnostic by its exit code
    out = "started, then nothing"
    naive = (0 == 0)                       # "exit 0, so it passed"
    real, _ = supervisor.diagnostic_verdict("selftest", 0, out)
    ok = naive and not real
    print(f"  {'ok  ' if ok else 'FAIL'} ⛔ control: 'exit 0 means it passed' calls a selftest that "
          f"printed NO pass line a success — a check that passes on silence is not a check")
    broke += 1 if ok else 0

    print()
    if broke < 6:
        print(f"⛔ CONTROL BROKEN: only {broke} of 6 naive versions failed as expected")
        return 1
    print("CONTROL OK: all six naive versions break where the real logic holds")
    return 0


if __name__ == "__main__":
    sys.exit(control() if "--control" in sys.argv else main())
