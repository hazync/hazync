"""'Also fold while proving' runs a folder beside the prover on the same card (11-13).

Stand-in workers (real child processes, as the window runs them): `run` lands a block and exits 0; `fold` finds
nothing to fold and exits 0. Ticked: Start runs both, on the same card; the prover leads Home; the prover keeps taking
blocks while the folder, which had nothing to do, waits the idle delay instead of restarting every two seconds.
Unticked: only the prover. The choice is saved.

    python test_also_fold.py            # must PASS
    python test_also_fold.py --control  # the tick-box ignored: MUST FAIL
"""
import os, shutil
import sys
import tempfile
import time

CONTROL = "--control" in sys.argv
fails = 0

STAND_IN = r'''
import os, sys
job = sys.argv[1]
# One file per start, not a shared append: on Windows two children appending to one file at once can lose a line
# (append there is seek-then-write), which once read as a folder that never ran (CI 29.11.2026, '7 runs, 0 folds').
d = os.path.join(os.environ["HAZYNC_HOME"], "runs"); os.makedirs(d, exist_ok=True)
open(os.path.join(d, "%d.%d.%s" % (os.getpid(), __import__("time").time_ns(), job)), "w").close()
if job == "run":
    print("claimed block 1500 (yours for 60 min)", flush=True)
    print("✓ range 1500: the coordinator re-verified your proof and put it on the board as 'W'.", flush=True)
else:
    print("nothing to fold — every adjacent pair on the board is already folded.", flush=True)
sys.exit(0)
'''



def _started(app, secs=30):
    """Press Start and wait for its checks, which run off the window's thread (review of c881d582, M2)."""
    import time as _t
    app._start()
    end = _t.time() + secs
    while getattr(app, "_starting", False) and _t.time() < end:
        app.update()
        _t.sleep(0.02)

def check(ok, what):
    global fails
    print(("  ok   " if ok else "  FAIL ") + what)
    fails += 0 if ok else 1


def main():
    tmp = tempfile.mkdtemp()
    os.environ["HAZYNC_HOME"] = tmp
    try:
        import hazync_gui
        import supervisor
        import firstrun
    except Exception as e:                 # noqa: BLE001
        print(f"  SKIP cannot import the window: {e}")
        return 0
    hazync_gui.App.refresh = lambda self: None
    hazync_gui.App.rescan = lambda self: None
    hazync_gui.App.AGAIN_MS = {"done": 150, "idle": 8000, "transient": 8000}
    try:
        app = hazync_gui.App()
    except Exception as e:                 # noqa: BLE001
        if "display" in str(e).lower():
            print(f"  SKIP no display: {e}")
            return 0
        raise
    app.withdraw()
    stand_in = os.path.join(tmp, "stand_in_worker.py")
    open(stand_in, "w", encoding="utf-8").write(STAND_IN)
    supervisor.gpu_cards = lambda: []
    supervisor.preflight = lambda *a, **kw: ([], [])
    app.worker_var.set(stand_in)
    app.ident_var.set(tmp)
    app.mode.set("auto")
    app.nworkers.set(1)
    app._setup_ok, app._steps = True, [object()]
    runs = os.path.join(tmp, "runs")

    def jobs():
        return [f.rsplit(".", 1)[1] for f in os.listdir(runs)] if os.path.isdir(runs) else []

    def spin(secs, until=lambda: False):
        end = time.time() + secs
        while time.time() < end:
            app.update()
            if until():
                return True
            time.sleep(0.02)
        return until()

    spawned = []
    _orig_spawn = app._spawn

    def _spawn(i, base, job, extra, card=None, label=""):
        spawned.append((job, card, label))
        return _orig_spawn(i, base, job, extra, card=card, label=label)
    app._spawn = _spawn
    app.also_fold.set(not CONTROL)
    app._persist()
    check(firstrun.load_config().get("also_fold") is (not CONTROL), "the tick is saved")
    _started(app)
    spin(1.0)
    started = jobs()
    check("run" in started and "fold" in started, f"ticked: Start runs a prover AND a folder ({started})")
    first_run = next((x for x in spawned if x[0] == "run"), None)
    first_fold = next((x for x in spawned if x[0] == "fold"), None)
    check(first_fold is not None and first_run is not None and first_fold[1:] == first_run[1:],
          f"the folder is started on the prover's card ({first_fold} beside {first_run})")
    spin(2.0)
    j = jobs()
    check(j.count("run") >= 4 and j.count("fold") == 1,
          f"the prover keeps taking blocks; the folder, with nothing to fold, waits the idle delay ({j.count('run')} runs, {j.count('fold')} folds)")
    log = app.log.get("1.0", "end")
    check("✓ range 1500" in log and "âœ“" not in log,
          "the worker's ✓ arrives as ✓ in the technical log, not as 'âœ“' (decoded as UTF-8, not the locale's)")
    import re
    lines = [l for l in log.splitlines() if l.strip()]
    check(lines and all(re.match(r"^\d\d:\d\d:\d\d  ", l) for l in lines),
          f"every technical-log line is timestamped ({lines[:1]})")
    from types import SimpleNamespace as W
    real = app.workers
    app.workers = [W(job="run"), W(job="fold")]
    crew = app._crew()
    app.workers = [W(job="run"), W(job="run")]
    crew2 = app._crew()
    app.workers = real
    check(crew == "1 proving, 1 folding" and crew2 == "2 at once",
          f"a prover and a folder read '1 proving, 1 folding', not '2 at once' ({crew!r}; two provers: {crew2!r})")
    app._home_refresh()
    check("ready when you are" not in app.v_head.get().lower(),
          f"while it keeps going, Home never says 'ready when you are', even between blocks: {app.v_head.get()!r}")
    app._stop()
    spin(5, lambda: not app.workers and not app._respawns)

    shutil.rmtree(runs)
    app.also_fold.set(False)
    _started(app)
    spin(1.0)
    check(jobs() and set(jobs()) == {"run"}, f"unticked: only the prover ({jobs()})")
    app._stop()
    spin(5, lambda: not app.workers and not app._respawns)
    app.destroy()

    if CONTROL:
        if fails >= 2:
            print(f"CONTROL OK: {fails} checks fail without the tick-box, as they must")
            return 0
        print(f"CONTROL BROKEN: only {fails} failed")
        return 1
    print("PASS" if fails == 0 else f"FAIL ({fails})")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
