"""A worker's output is read to its end, whatever happens to its log (beta.1 review, 02.12.2026).

_pump is the only reader of a worker's stdout pipe. It used to stop at the first exception, a failed log write included
(a full disk): nobody read the pipe after that, so the worker blocked on its next line with its block claimed, and the
window showed it running. Now a log that cannot be written is no longer saved (said once), a line that cannot be
handled is skipped, and every line is still read and handed on. A big log is rotated to <log>.1.

    python test_pump_keeps_reading.py            # must PASS
    python test_pump_keeps_reading.py --control  # the old pump (stops at a failed write): MUST FAIL
"""
import os
import queue
import sys
import tempfile
import types

CONTROL = "--control" in sys.argv
fails = 0


def check(ok, what):
    global fails
    print(("  ok   " if ok else "  FAIL ") + what)
    fails += 0 if ok else 1


class Lines:
    """A worker's stdout: N lines, counting how many were read."""
    def __init__(self, n):
        self.n, self.read = n, 0

    def __iter__(self):
        for i in range(self.n):
            self.read += 1
            yield f"line {i}\n"


class FullDisk:
    """A log file whose writes fail after `ok` lines (ENOSPC)."""
    def __init__(self, ok):
        self.ok, self.written, self.closed = ok, 0, False

    def write(self, s):
        if self.written >= self.ok:
            raise OSError(28, "No space left on device")
        self.written += 1

    def flush(self):
        pass

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def old_pump(self, w):          # the pump before the fix, reduced to what decides the reading
    try:
        with open(w.log_path, "a", encoding="utf-8", errors="replace") as fh:
            for line in w.popen.stdout:
                fh.write(line)
                fh.flush()
                self.results.put((self._on_worker_line, (w, line)))
    except Exception as e:      # noqa: BLE001
        self.q.put(("sys", f"[{w.job} {w.index}] stopped reading output: {e}"))
    finally:
        self.results.put((self._pump_done, w))


def fake_app():
    peaks = types.SimpleNamespace(on_line=lambda *a, **k: "")
    return types.SimpleNamespace(q=queue.Queue(), results=queue.Queue(), _on_worker_line=object(), _pump_done=object(),
                                 _peaks=peaks, _stats_key=lambda w: 0, _stats_gpu=lambda: False, _explained=set())


def drain(q):
    out = []
    while not q.empty():
        out.append(q.get_nowait())
    return out


def main():
    os.environ["HAZYNC_HOME"] = tempfile.mkdtemp()
    try:
        import hazync_gui
    except Exception as e:      # noqa: BLE001
        print(f"  SKIP cannot import the window: {e}")
        return 0
    pump = old_pump if CONTROL else hazync_gui.App._pump
    if CONTROL:
        print("CONTROL: the old pump (stops at a failed write) -- the checks below MUST fail")
    d = tempfile.mkdtemp()
    real_open = open

    def run(n, opener, log_path=None):
        app = fake_app()
        w = types.SimpleNamespace(job="run", index=1, env={}, saw_cuda_error=False, no_device=False,
                                  log_path=log_path or os.path.join(d, "worker_1.log"), popen=types.SimpleNamespace(stdout=Lines(n)))
        g = pump.__globals__                          # the pump module's open (a global shadows the builtin)
        saved = g.get("open")
        g["open"] = opener
        try:
            pump(app, w)
        finally:
            if saved is None:
                g.pop("open", None)
            else:
                g["open"] = saved
        results = drain(app.results)
        lines = [r for r in results if r[0] is app._on_worker_line]
        return w, lines, results, drain(app.q)

    # the disk fills after 10 lines of 1,000
    disk = FullDisk(10)
    w, lines, results, said = run(1000, lambda *a, **k: disk)
    check(w.popen.stdout.read == 1000, f"every line of the worker's output is read after the log write fails ({w.popen.stdout.read} of 1000)")
    check(len(lines) == 1000, f"every line is still handed to the window ({len(lines)} of 1000)")
    check(sum("no longer saving" in m for _, m in said) == 1, "the failed write is said once")
    check(results and results[-1][0] is not None and results[-1][1] is w, "the pump's end is reported after every line")

    # the log cannot even be opened (a folder in its place)
    def no_open(*a, **k):
        raise OSError(13, "Permission denied")
    w, lines, _, said = run(50, no_open)
    check(w.popen.stdout.read == 50 and len(lines) == 50, "a log that cannot be opened: every line still read and shown")
    check(any("not saved" in m for _, m in said), "... and that is said")

    # a big log is moved to .1 before the worker's output is appended (the real file system)
    if not CONTROL:
        big = os.path.join(d, "big.log")
        with real_open(big, "w") as f:
            f.write("x" * 100)
        keep = hazync_gui.WORKER_LOG_ROTATE_BYTES
        hazync_gui.WORKER_LOG_ROTATE_BYTES = 10
        try:
            run(3, real_open, log_path=big)
        finally:
            hazync_gui.WORKER_LOG_ROTATE_BYTES = keep
        # compared as text: on Windows the log is written in text mode, \n as \r\n, so its size in bytes differs
        with real_open(big, encoding="utf-8") as fh:
            new = fh.read()
        check(os.path.getsize(big + ".1") == 100 and new == "line 0\nline 1\nline 2\n",
              "a log past the limit is rotated to .1, and the new one holds this run's lines")
    else:
        check(False, "rotation (the old pump has none)")

    if CONTROL:
        if fails >= 3:
            print(f"CONTROL OK: {fails} checks fail on the old pump, as they must")
            return 0
        print(f"CONTROL BROKEN: only {fails} failed -- this test proves nothing")
        return 1
    print("PASS" if fails == 0 else f"FAIL ({fails})")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
