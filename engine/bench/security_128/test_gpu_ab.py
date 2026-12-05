#!/usr/bin/env python3
"""gpu_ab.py's money path with fakes (no network, no money): every exit releases the pod by its prefix AFTER the
harvest, and someone else's pods survive. Run: python3 test_gpu_ab.py (must print ALL PASS)."""
import hashlib
import os
import signal
import subprocess
import sys
import tarfile
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "era"))
import gpu_ab                                   # noqa: E402
from test_run_card import FakeApi               # noqa: E402

fails = []


def check(ok, what):
    print(f"  {'ok  ' if ok else 'FAIL'} {what}")
    if not ok:
        fails.append(what)


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class Runner:
    pubkey = "ssh-ed25519 AAAA test"

    def __init__(self, events, root, clock, boot_b_ok=True, put_raises=False, signal_at_poll=None, per_poll=1,
                 bad_gets=0, boot_s=0):
        self.events, self.root, self.clock = events, root, clock
        self.boot_b_ok, self.put_raises, self.signal_at_poll, self.per_poll = boot_b_ok, put_raises, signal_at_poll, per_poll
        self.bad_gets, self.boot_s, self.polls, self.done = bad_gets, boot_s, 0, 0
        os.makedirs(os.path.join(root, "out"), exist_ok=True)

    @staticmethod
    def _cp(rc=0, out=""):
        return subprocess.CompletedProcess([], rc, out, "")

    def ssh(self, pod, cmd, timeout=60):
        if "LAYOUT_OK" in cmd:
            self.events.append("layout")
            return self._cp(0, "LAYOUT_OK\n")
        if "pod_boot.sh" in cmd:
            arm = "B" if "/workspace/B" in cmd else "A"
            self.events.append(f"boot{arm}")
            self.clock.t += self.boot_s
            ok = arm == "A" or self.boot_b_ok
            if arm == "B" and "HZ_SECURITY_PROFILE=exp-max" not in cmd:
                ok = False
            return self._cp(0, "SHA_OK\nKEYS_OK\nCUDART_OK\nBUNDLE_OK\n" + ("GPU_OK\n" if ok else "GPU_BAD x\n")
                            + "warmup h1 60 s\n")
        if "cpu_compare.sh" in cmd and "setsid" in cmd:
            self.events.append("launch")
            return self._cp()
        if "RUN_DONE" in cmd:
            self.polls += 1
            if self.signal_at_poll and self.polls == self.signal_at_poll:
                os.kill(os.getpid(), signal.SIGUSR1)
            self.done = min(10, self.polls * self.per_poll)
            for i in range(self.done):
                prof, r = ("production", "exp-max")[i % 2], f"r{i // 2 + 1}"
                d = os.path.join(self.root, "out", prof, r)
                os.makedirs(d, exist_ok=True)
                open(os.path.join(d, "h1.hze"), "wb").write(b"HZE1")
                open(os.path.join(d, "RUN_DONE"), "w").write("1")
            fin = self.done == 10
            if fin:
                open(os.path.join(self.root, "out", "summary.tsv"), "w").write("profile\n")
            return self._cp(0, f"{self.done}\n" + ("__DONE__\n" if fin else "") + "[x] round\n")
        if "hzkill" in cmd:
            self.events.append("kill")
            return self._cp()
        if "tar czf harvest.tgz" in cmd:
            self.events.append("pack")
            tgz = os.path.join(self.root, "harvest.tgz")
            with tarfile.open(tgz, "w:gz") as tf:
                tf.add(os.path.join(self.root, "out"), arcname="out")
            return self._cp(0, hashlib.sha256(open(tgz, "rb").read()).hexdigest() + "\n")
        return self._cp()

    def put(self, pod, paths, dest, timeout=1800):
        self.events.append("put")
        if self.put_raises:
            raise RuntimeError("scp exploded")
        return self._cp()

    def get(self, pod, remote, local, timeout=600):
        self.events.append("get")
        if self.bad_gets > 0:
            self.bad_gets -= 1
            open(local, "wb").write(b"truncated")
            return self._cp()
        with open(os.path.join(self.root, "harvest.tgz"), "rb") as fi, open(local, "wb") as fo:
            fo.write(fi.read())
        return self._cp()


def arms():
    def src(img, pin):
        return types.SimpleNamespace(image=img, pin=pin)
    return {"A": {"profile": "production", "src": src("aa" * 32, "11" * 32), "bsha": "33" * 32, "dir": "/x/A"},
            "B": {"profile": "exp-max", "src": src("bb" * 32, "22" * 32), "bsha": "44" * 32, "dir": "/x/B"}}


def scenario(name, ssh_never=False, **kw):
    print(name)
    with tempfile.TemporaryDirectory() as t:
        ev, clock = [], Clock()
        api = FakeApi(ev, price=2.79)
        if ssh_never:
            api.ssh_of = lambda _pid: None
        pod_root, rundir = os.path.join(t, "pod"), os.path.join(t, "run")
        os.makedirs(rundir)
        runner = Runner(ev, pod_root, clock, **kw)
        a = types.SimpleNamespace(budget_usd=3.0, minutes=35, height=1, rounds=5, engine_bin=__file__)
        old = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP, signal.SIGUSR1,
                                                 signal.SIGUSR2)}
        try:
            code = gpu_ab.live(a, api, runner, arms(), __file__, "NVIDIA RTX PRO 6000 Blackwell Server Edition",
                               rundir, clock=clock, sleep=clock.sleep)
        except RuntimeError as e:
            code = f"raised {e}"
        finally:
            for s, h in old.items():
                signal.signal(s, h)
        got = gpu_ab.proofs_here(os.path.join(rundir, "pod"), 1)
        ours = api.ours(gpu_ab.PREFIX)
        return code, ev, got, ours, api, clock


def released_after_harvest(ev):
    if "terminate" not in ev:
        return False
    return "get" not in ev or max(i for i, e in enumerate(ev) if e == "get") < ev.index("terminate")


c, ev, got, ours, api, _ = scenario("happy path")
check(c == 0 and len(got) == 10, f"10 proofs harvested, exit 0 (code {c}, {len(got)})")
check(ev.index("bootA") < ev.index("bootB") < ev.index("launch"), "boot A, boot B (exp-max), then the loop")
check(not ours and released_after_harvest(ev), "released after the harvest; nothing of ours left")
check("other-9" in api.live and "hz370-a" in api.live, "someone else's pods survive")

c, ev, got, ours, _, _ = scenario("arm B boot refused", boot_b_ok=False)
check(c == 2 and "launch" not in ev and not ours and "terminate" in ev, f"refused, never launched, released ({c})")

c, ev, got, ours, _, _ = scenario("upload raises", put_raises=True)
check(str(c).startswith("raised") and not ours and "terminate" in ev, "an unexpected exception still releases (and is raised)")

c, ev, got, ours, _, _ = scenario("signal while proving", signal_at_poll=3)
check(c == 130 and not ours and released_after_harvest(ev) and len(got) >= 2,
      f"a signal tears down: harvest ({len(got)} proofs) then release ({c})")

c, ev, got, ours, _, clock = scenario("no ssh ever (setup stall)", ssh_never=True)
check(c == 2 and "put" not in ev and not ours and "terminate" in ev, f"given up at the setup limit, released ({c})")

c, ev, got, ours, _, _ = scenario("boots too slow (setup over the limit)", boot_s=400)
check(c == 2 and "launch" not in ev and not ours, f"setup > 10 min after the upload: released, no launch ({c})")

c, ev, got, ours, _, _ = scenario("first harvest copies truncated", bad_gets=2, per_poll=10)
check(c == 0 and len(got) == 10 and not ours, "the sha check retries the harvest")

c, ev, got, ours, _, _ = scenario("slow pod hits the deadline", per_poll=0)
check(not ours and "kill" in ev and released_after_harvest(ev), "the deadline stops, harvests and releases")

print("ALL PASS" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
