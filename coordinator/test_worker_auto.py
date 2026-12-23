#!/usr/bin/env python3
"""`hazync auto` and MODE=auto (#890, ROADMAP 7.2): a pod whose workers balance proving and folding by themselves.

Each round an auto worker folds one pair if the board offers one nobody holds, and otherwise proves one block. So the
board's own backlog sets the split, and no HAZYNC_FOLD_WORKERS guess is needed. It never anchors.

  1. MODE=auto gives every worker the auto job, for 1 to 6 workers, and never a spine worker (the launcher's own
     job-assignment block, cut from run-workers.sh);
  2. a free pair on the board: the worker folds it and does not prove;
  3. every pair held by another folder: it proves at once, without waiting for a fresh list;
  4. no pair on the board: it proves, and does not try to fold;
  5. the board's pair list unreachable: it proves;
  6. `hazync fold` itself is unchanged: with every pair held it waits and asks again.

  python3 test_worker_auto.py            # must PASS
  python3 test_worker_auto.py --control  # auto = run, and the fold attempt waits: 1-3 fail, so the control exits 0
"""
import importlib.machinery
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
os.environ["HAZYNC_HOME"] = tempfile.mkdtemp(prefix="hz_auto_")
CONTROL = "--control" in sys.argv
FAILS = []


def check(ok, what):
    print(("  ok   " if ok else "  FAIL ") + what)
    if not ok:
        FAILS.append(what)


# 1. the launcher
src = open(os.path.join(HERE, "run-workers.sh")).read()
m = re.search(r'\n(    if \[ "\$MODE" = spine \].*?\n    fi\n)', src, re.S)
assert m, "could not find the job-assignment block in run-workers.sh"
block = m.group(1)
if CONTROL:
    block = block.replace('job="auto"', 'job="run"')
for n in range(1, 7):
    script = f'MODE=auto; N={n}; FOLD_N=1\nfor i in $(seq 1 "$N"); do\n{block}    echo "$job $tag"\ndone\n'
    out = subprocess.run(["bash", "-c", script], capture_output=True, text=True).stdout.split("\n")
    jobs = [l.split()[0] for l in out if l.strip()]
    tags = [l.split()[1] for l in out if l.strip()]
    check(jobs == ["auto"] * n and all(t.startswith("hazync-worker-loop-") for t in tags),
          f"MODE=auto with {n} worker(s): all auto, no spine, counted as workers ({' '.join(jobs)})")
r = subprocess.run(["bash", os.path.join(HERE, "run-workers.sh"), "1"], capture_output=True, text=True,
                   env=dict(os.environ, MODE="nonsense", HAZYNC_HOST="/nonexistent"))
check(r.returncode == 2 and "auto" in r.stderr, "an unknown MODE is refused, and the message names auto")

# the worker
loader = importlib.machinery.SourceFileLoader("hazync_cli", os.path.join(HERE, "hazync"))
spec = importlib.util.spec_from_loader("hazync_cli", loader)
hz = importlib.util.module_from_spec(spec)
loader.exec_module(hz)
hz.HOSTBIN = "/bin/true"
calls = []
PAIR = {"left": "1", "right": "2", "result": "1-2"}


def run_auto(pairs, fold_result=None, list_error=False):
    calls.clear()
    real_fold = hz._fold

    def get(path):
        if path == "/api/foldable":
            if list_error:
                raise OSError("connection refused")
            return json.dumps({"pairs": pairs}).encode()
        raise AssertionError(path)

    def fold(want, yield_when_taken=False):
        calls.append(("fold", want, yield_when_taken))
        return fold_result(want, yield_when_taken) if fold_result else 0
    hz.get = get
    hz._fold = fold
    hz.cmd_run = lambda args: calls.append(("run",))
    if CONTROL:
        hz.cmd_auto = lambda args: hz.cmd_run(args)
    try:
        hz.cmd_auto([])
    finally:
        hz._fold = real_fold
    return list(calls)


c = run_auto([PAIR], fold_result=lambda w, y: 1)
check(c == [("fold", 1, True)], f"a free pair: folds one and does not prove ({c})")
c = run_auto([PAIR], fold_result=lambda w, y: 0)
check(c == [("fold", 1, True), ("run",)], f"every pair held: tries once, then proves ({c})")
c = run_auto([])
check(c == [("run",)], f"no pair on the board: proves, no fold attempt ({c})")
c = run_auto([PAIR], list_error=True)
check(c == [("run",)], f"the pair list unreachable: proves ({c})")

# _fold's own yield: every candidate held -> return 0 at once (auto), wait and ask again (fold)
sleeps = []
asked = []
hz.identity = lambda: (None, "pub", "h")
hz.claim_fold_pair = lambda pairs, sk, pub, handle: None


def get2(path):
    asked.append(path)
    if len(asked) > 3:
        return json.dumps({"pairs": []}).encode()
    return json.dumps({"pairs": [PAIR]}).encode()


hz.get = get2
hz.time.sleep = lambda s: sleeps.append(s)
got = hz._fold(1, yield_when_taken=not CONTROL)
check(got == 0 and not sleeps and len(asked) == 1, f"auto's fold attempt with every pair held: gives up at once "
      f"(landed {got}, slept {len(sleeps)} time(s), asked {len(asked)} time(s))")
sleeps.clear(); asked.clear()
got = hz._fold(1)
check(got == 0 and len(sleeps) == 3 and len(asked) == 4, f"`hazync fold` with every pair held: waits and asks again as "
      f"before (slept {len(sleeps)}, asked {len(asked)})")

if CONTROL:
    if len(FAILS) >= 9:
        print(f"control: plain proving and a waiting fold attempt fail {len(FAILS)} check(s), as they must")
        sys.exit(0)
    print(f"control: only {len(FAILS)} check(s) failed: this test cannot tell auto from plain proving")
    sys.exit(1)
if FAILS:
    print(f"FAILED: {len(FAILS)} check(s)")
    sys.exit(1)
print("an auto worker folds while the board offers a free pair and proves otherwise")
