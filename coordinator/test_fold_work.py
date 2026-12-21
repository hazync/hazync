#!/usr/bin/env python3
"""Fold workers on one box keep their own scratch folders (#890).

Several `hazync fold` workers on one pod (MODE=fold, HAZYNC_WORKERS > 1) shared `.fold-work`, and each cleared it when
it started and when it stopped, so they deleted each other's inputs mid-fold. `fold_work_dir`:
  1. gives each worker its own `.fold-work-<pid>`, empty;
  2. never touches a folder whose process is still alive, so a second worker starting leaves the first one's files;
  3. clears folders whose process has gone, so a crashed worker's scratch does not pile up;
  4. leaves the old shared `.fold-work` alone (a worker from before the change may be using it).

  python3 test_fold_work.py            # must PASS
  python3 test_fold_work.py --control  # one shared folder cleared on start, as before; MUST FAIL
"""
import importlib.machinery, importlib.util, os, pathlib, shutil, subprocess, sys, tempfile

CONTROL = "--control" in sys.argv
HERE = os.path.dirname(os.path.abspath(__file__))
loader = importlib.machinery.SourceFileLoader("hazync_cli", os.path.join(HERE, "hazync"))
spec = importlib.util.spec_from_loader("hazync_cli", loader)
hz = importlib.util.module_from_spec(spec)
loader.exec_module(hz)
if CONTROL:
    def _old(rcptdir, pid=None):
        w = rcptdir / ".fold-work"
        shutil.rmtree(w, ignore_errors=True); w.mkdir(parents=True, exist_ok=True)
        return w
    hz.fold_work_dir = _old
    print("CONTROL: one shared folder, cleared on start -- the checks below MUST fail")

fails = 0
def check(cond, what):
    global fails
    print(("  ok   " if cond else "  FAIL ") + what); fails += 0 if cond else 1

R = pathlib.Path(tempfile.mkdtemp(prefix="foldwork_"))
live = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])      # another worker, alive
dead = subprocess.Popen([sys.executable, "-c", "pass"]); dead.wait()                 # a worker that has gone
try:
    a = hz.fold_work_dir(R, pid=live.pid)
    (a / "l_9361.bin.journal").write_text("first worker's input")
    b = hz.fold_work_dir(R, pid=os.getpid())
    check(a != b, f"two workers get two folders ({a.name}, {b.name})")
    check((a / "l_9361.bin.journal").exists(), "a second worker starting leaves the first one's files")
    check(b.is_dir() and not any(b.iterdir()), "each worker's folder starts empty")

    gone = R / f".fold-work-{dead.pid}"; gone.mkdir(exist_ok=True); (gone / "x").write_text("stale")
    legacy = R / ".fold-work"; legacy.mkdir(exist_ok=True); (legacy / "y").write_text("old worker")
    hz.fold_work_dir(R, pid=os.getpid())
    check(not gone.exists(), "a folder whose worker has gone is cleared")
    check((legacy / "y").exists(), "the old shared .fold-work is left alone")
    check((a / "l_9361.bin.journal").exists(), "and a live worker's folder still is too")
finally:
    live.kill(); live.wait()
    shutil.rmtree(R, ignore_errors=True)

print(f"\n{'CONTROL: ' if CONTROL else ''}{fails} failure(s)")
sys.exit((0 if fails else 1) if CONTROL else (1 if fails else 0))
