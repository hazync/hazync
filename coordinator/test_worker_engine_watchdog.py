#!/usr/bin/env python3
"""An ENGINE prove is watched for activity, not segment lines, and keeps its claim while it works.

The engine host (HAZYNC_ENGINE, OpenVM) prints no "segment k/n" line, so the #256 watchdog killed every engine prove
at HAZYNC_FIRST_PROGRESS (1,800 s) and never beat its claim (signet board rehearsal, 05.12.2026: a CPU prove of block
333,900 killed at 1,800 s). Now any output line (stdout or stderr) or the prover's process group using CPU keeps it
alive and beaten; a prove with none of them for HAZYNC_STALL_MIN is still killed, and so is one that completes no proof
(the host's "engine: ... proved in" line) for HAZYNC_ENGINE_PROOF_MAX, whatever else it prints (#844). Fake hosts stand in for the engine:
one silent but busy on the CPU (a long execute), one printing only the host's "engine: ... proved in" lines, one
printing only the SDK's stderr spans, one asleep (stuck).

  python3 test_worker_engine_watchdog.py            # must PASS
  python3 test_worker_engine_watchdog.py --control  # the worker does not recognise an engine prove; MUST FAIL
"""
import contextlib
import importlib.machinery
import io
import importlib.util
import os
import stat
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
os.environ["HAZYNC_HOME"] = tempfile.mkdtemp(prefix="hz_engwd_")
os.environ.update(HAZYNC_STALL_MIN="1.5", HAZYNC_FIRST_PROGRESS="2", HAZYNC_TICK="0.3", HAZYNC_CPU_SAMPLE="0.2")
os.environ.pop("HAZYNC_PROVE_TIMEOUT", None)
os.environ.pop("HAZYNC_ENGINE", None)
CONTROL = "--control" in sys.argv

loader = importlib.machinery.SourceFileLoader("hazync_cli", os.path.join(HERE, "hazync"))
spec = importlib.util.spec_from_loader("hazync_cli", loader)
hz = importlib.util.module_from_spec(spec)
loader.exec_module(hz)
hz._seg_ladder = lambda env: (None,)                 # an engine host: one attempt (a stall still gets its one retry)
if CONTROL:
    print("CONTROL: the worker is not told the host is an engine (the pre-fix watchdog) -- the checks below MUST fail")

T = tempfile.mkdtemp(prefix="hz_fakeeng_")
beats = []
REAL_POST = hz.post
hz.post = lambda path, body: beats.append((path, body)) or {"ok": True}
HAS_PROC = os.path.isdir("/proc/self")


class _Sk:
    def sign(self, m):
        return b"\x00" * 64


def fake(name, body):
    """A stand-in host. Appends one line to <name>.runs per invocation."""
    p = os.path.join(T, name)
    with open(p, "w") as f:
        f.write(f"#!/bin/bash\necho run >> {p}.runs\n{body}\n")
    os.chmod(p, os.stat(p).st_mode | stat.S_IEXEC)
    return p


def runs(p):
    return len(open(p + ".runs").readlines()) if os.path.exists(p + ".runs") else 0


BUSY = 'end=$(( $(date +%s) + {s} )); while [ "$(date +%s)" -lt "$end" ]; do :; done'


def attempt(host, beat=None, engine=True):
    hz.HOSTBIN = host
    env = dict(os.environ)
    if engine and not CONTROL:
        env["HAZYNC_ENGINE"] = "/nonexistent/hzengine"   # the worker only reads whether it is set
    work = tempfile.mkdtemp(prefix="hz_w_")
    t = time.time()
    try:
        hz._run_with_seg_retry(["prove-range-bridge", "5"], env, work, "block 5",
                               _beat_range=beat, _beat_pk="ab" * 32, _beat_sk=_Sk())
        return None, time.time() - t
    except SystemExit as e:
        return e.code, time.time() - t


fails = 0


@contextlib.contextmanager
def capture():
    o, e = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(o), contextlib.redirect_stderr(e):
        yield o, e


def check(cond, what):
    global fails
    print(("  ok   " if cond else "  FAIL ") + what)
    fails += 0 if cond else 1


print("== an engine prove that is working is not killed ==")
h = fake("quiet_busy", BUSY.format(s=5) + "\nexit 0")
if HAS_PROC:
    beats.clear()
    code, secs = attempt(h, beat="5")
    check(code is None and runs(h) == 1,
          f"silent but busy on the CPU for 5 s (window 1.5 s): a long execute -- not killed (code={code!r}, runs={runs(h)})")
    check(len(beats) >= 3, f"...and its claim is beaten while it works (beats={len(beats)})")
    check(all(p == "/api/beat" and b["range"] == "5" and isinstance(b["ts"], int) and len(b["sig"]) == 128
              for p, b in beats), "...signed beats on /api/beat with integer ts")
else:
    print("  skip CPU-only activity: no /proc here")

h = fake("engine_lines", 'for k in 1 2 3 4 5; do sleep 0.9; echo "  engine: b5_c$k proved in 0.9 s (0 children verified in-guest)"; done; exit 0')
code, _ = attempt(h)
check(code is None and runs(h) == 1, f"asleep between the host's 'engine: ... proved in' lines -- not killed (code={code!r})")

h = fake("stderr_spans", 'for k in 1 2 3 4 5; do sleep 0.9; echo "INFO trace_commit_cpu [ 5.12s ]" >&2; done; exit 0')
code, _ = attempt(h)
check(code is None and runs(h) == 1, f"only the SDK's stderr spans, nothing on stdout -- not killed (code={code!r})")

print("== a stuck engine prove is still killed ==")
h = fake("stuck", "sleep 1000")
code, secs = attempt(h)
check(isinstance(code, str) and "gave up after one retry" in code and runs(h) == 2,
      f"no output and no CPU -> killed, retried once, gave up ({str(code)[:120]!r}, runs={runs(h)})")
check(isinstance(code, str) and ("did nothing for" in code or CONTROL), "...naming what it saw (no output, no CPU)")

h = fake("works_then_hangs", 'for k in 1 2 3; do sleep 0.4; echo "  engine: b5_c$k proved in 0.4 s"; done; sleep 1000')
beats.clear()
code, _ = attempt(h, beat="5")
n_beats = len(beats)
check(isinstance(code, str) and "gave up after one retry" in code, f"works, then hangs -> killed ({str(code)[:90]!r})")
# Timer-driven beats would give ~7 per attempt here (2 s of hang / 0.3 s ticks) on top of the working ones.
check(0 < n_beats <= 12, f"...beaten while it worked, NOT while it hung: the claim lapses as designed (beats={n_beats})")

print("== where CPU cannot be read, silence alone decides (the Windows app) ==")
_real_cpu = hz._group_cpu_s
hz._group_cpu_s = lambda pgid: None
h = fake("quiet_busy_nocpu", BUSY.format(s=1) + "\nexit 0")
code, _ = attempt(h)
check(code is None, f"a 1 s silent phase fits the first-progress window (code={code!r})")
h = fake("stuck_nocpu", "sleep 1000")
code, secs = attempt(h)
check(isinstance(code, str) and ("CPU not readable" in code or CONTROL) and secs >= 2 * 2,
      f"silent for longer than max(STALL_MIN, FIRST_PROGRESS) -> killed, saying CPU was not readable ({str(code)[:110]!r})")
h = fake("note_nocpu", "exit 0")
with capture() as (out, err):
    attempt(h)
check("cannot be read here" in out.getvalue() and "only the prover's output is watched" in out.getvalue(),
      "...and the worker says so when the prove starts, with the window")
hz._group_cpu_s = _real_cpu

print("== a beat that fails does not stop the ticker ==")
calls = []


def _unreachable(path, body):
    calls.append(path)
    raise SystemExit("coordinator http://x unreachable after 4 tries: refused")


hz.post = _unreachable
h = fake("beat_unreachable", 'for k in $(seq 1 8); do sleep 0.4; echo "  engine: b5_c$k proved in 0.4 s"; done; exit 0')
with capture() as (out, err):
    code, _ = attempt(h, beat="5")
ticks = out.getvalue().count("still proving,")
check(code is None and len(calls) >= 3 and ticks >= 5,
      f"post() raising SystemExit (coordinator unreachable): beats and progress lines go on (beats tried {len(calls)}, ticks {ticks})")

print("== a 409 on a beat stops the beating, not the prove ==")
calls.clear()
hz.post = lambda path, body: calls.append(path) or {"error": "not your claim (or it has expired and been handed on)",
                                                     "http_status": 409}
h = fake("beat_409", 'for k in $(seq 1 6); do sleep 0.4; echo "  engine: b5_c$k proved in 0.4 s"; done; exit 0')
with capture() as (out, err):
    code, _ = attempt(h, beat="5")
check(code is None and len(calls) == 1 and out.getvalue().count("no longer holds this block") == 1,
      f"one beat answered 409 -> said once, no more beats, the prove completes (beats {len(calls)}, code={code!r})")
hz.post = lambda path, body: beats.append((path, body)) or {"ok": True}

print("== post() keeps the HTTP status of a JSON error reply ==")
import http.server
import threading


class _H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        b = b'{"error": "claim held past CLAIM_MAX \\u2014 release it and re-claim"}'
        self.send_response(409); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def log_message(self, *a):
        pass


srv = http.server.HTTPServer(("127.0.0.1", 0), _H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
_coord = hz.COORD
hz.COORD = f"http://127.0.0.1:{srv.server_address[1]}"
r = REAL_POST("/api/beat", {"range": "5"})
hz.COORD = _coord
srv.shutdown()
check(isinstance(r, dict) and r.get("http_status") == 409 and "CLAIM_MAX" in r.get("error", ""),
      f"a 409 from the coordinator comes back with http_status 409 ({r!r})")

print("== an engine prove that spins without output, completes no proof, or runs out the outer bound, is killed and NOT retried ==")
if HAS_PROC:
    os.environ["HAZYNC_ENGINE_QUIET_MAX"] = "2"
    h = fake("spinning", BUSY.format(s=8) + "\nexit 0")
    beats.clear()
    code, secs = attempt(h, beat="5")
    del os.environ["HAZYNC_ENGINE_QUIET_MAX"]
    check(isinstance(code, str) and "printed nothing" in code and "HAZYNC_ENGINE_QUIET_MAX" in code and runs(h) == 1
          and secs < 6, f"CPU rising, no output past HAZYNC_ENGINE_QUIET_MAX -> killed once, not retried ({str(code)[:120]!r}, runs={runs(h)})")
# #844: output (or CPU) only says the prover is running; a proof completed says it got somewhere
os.environ["HAZYNC_ENGINE_PROOF_MAX"] = "2"
h = fake("logs_never_proves", 'for k in $(seq 1 20); do sleep 0.3; echo "INFO span $k" >&2; echo "  engine: serving"; done; exit 0')
beats.clear()
code, secs = attempt(h, beat="5")
check(isinstance(code, str) and "completed no proof" in code and "HAZYNC_ENGINE_PROOF_MAX" in code and runs(h) == 1
      and secs < 5, f"output all along but no proof completed past HAZYNC_ENGINE_PROOF_MAX -> killed once, not retried "
                    f"({str(code)[:120]!r}, runs={runs(h)}, {secs:.1f} s)")
h = fake("proves_steadily", 'for k in $(seq 1 6); do sleep 0.9; echo "  engine: b5_c$k proved in 0.9 s"; done; exit 0')
code, _ = attempt(h)
check(code is None and runs(h) == 1, f"a proof every 0.9 s for 5.4 s (HAZYNC_ENGINE_PROOF_MAX 2 s) -- not killed (code={code!r})")
h = fake("dev_executes", 'for k in $(seq 1 6); do sleep 0.9; echo "  engine: b5_c$k EXECUTED (dev mode: no proof)"; done; exit 0')
code, _ = attempt(h)
check(code is None and runs(h) == 1, f"dev mode's 'EXECUTED' lines count as completed proofs -- not killed (code={code!r})")
del os.environ["HAZYNC_ENGINE_PROOF_MAX"]
os.environ["HAZYNC_PROVE_TIMEOUT"] = "2"
h = fake("outer_cap", 'for k in $(seq 1 12); do sleep 0.4; echo "  engine: b5_c$k proved in 0.4 s"; done; exit 0')
code, secs = attempt(h)
del os.environ["HAZYNC_PROVE_TIMEOUT"]
check(isinstance(code, str) and "HAZYNC_PROVE_TIMEOUT" in code and "not retried" in code and runs(h) == 1,
      f"active past HAZYNC_PROVE_TIMEOUT -> killed once, not retried ({str(code)[:100]!r}, runs={runs(h)})")

print("== the prover's last stderr lines reach the log when it is killed ==")
h = fake("stuck_says", 'for k in 1 2 3; do echo "INFO span $k" >&2; done; echo "LAST-WORDS-MARKER" >&2; sleep 1000')
with capture() as (out, err):
    code, _ = attempt(h)
check("LAST-WORDS-MARKER" in err.getvalue() and "before the kill" in err.getvalue(),
      "a stall kill writes the tail of the prover's stderr before retrying or giving up")
check(hz._ERR_KEEP <= 10000, f"the kept stderr is capped ({hz._ERR_KEEP} lines)")

print("== a segment-reporting (RISC Zero) prove keeps its #256 watchdog ==")
if HAS_PROC:
    h = fake("r0_quiet_busy", BUSY.format(s=4) + "\nexit 0")
    code, _ = attempt(h, engine=False)
    check(isinstance(code, str) and "no segment finished within" in code,
          f"no HAZYNC_ENGINE: CPU use is not progress, still killed at HAZYNC_FIRST_PROGRESS ({str(code)[:80]!r})")

print("== _group_cpu_s reads a process group's CPU ==")
if HAS_PROC:
    p = subprocess.Popen(["bash", "-c", BUSY.format(s=2) + " & wait"], start_new_session=True)
    time.sleep(0.3)
    a = _real_cpu(p.pid)
    time.sleep(1.0)
    b = _real_cpu(p.pid)
    p.wait()
    check(a is not None and b is not None and b > a, f"a busy group's CPU seconds rise ({a} -> {b}), its child included")
    check(_real_cpu(2 ** 22 + 12345) is None, "a group with no live process reads as None")

print(f"{'CONTROL: ' if CONTROL else ''}{fails} failure(s)")
if CONTROL:
    sys.exit(0 if fails else 1)
sys.exit(1 if fails else 0)
