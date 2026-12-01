#!/usr/bin/env python3
"""run_card.py's decisions, driven end to end against a FAKE RunPod and a FAKE pod. No network, no money.

  1. an unknown price refuses: no catalogue price, nothing is rented; a pod that reports no price is released
     before anything runs on it;
  2. the budget cap and the --minutes deadline each end the run (a pod whose blocks never finish);
  3. the pod is released by the run's prefix on EVERY exit path: done, boot refused, an exception, a signal in the
     middle of the run, a create whose answer was lost (the pod appears under the prefix); other pods and the
     protected ones are never touched;
  4. the harvest runs BEFORE the release, and retries a failed copy (sha256 checked);
  5. a second signal during the teardown is logged, not obeyed: the release still completes;
  6. the proofs are verified HERE only under the pinned key; the plan's estimate is labelled; the binary's CUDA
     architectures are checked against the card; an unsafe bundle is refused.

  python3 test_run_card.py             # every check must PASS, then EVERY control must FAIL (each breaks one decision)
  python3 test_run_card.py --control X # one control alone (X in CONTROLS): must FAIL
"""
import argparse
import hashlib
import io
import os
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import run_card  # noqa: E402

sb = run_card.sb
CONTROLS = ("ignore_budget", "ignore_minutes", "free_unknown_price", "skip_release", "release_before_harvest",
            "skip_harvest", "single_try_harvest", "obey_signal_in_teardown")
fails = 0


def check(cond, what):
    global fails
    print(("  ok   " if cond else "  FAIL ") + what)
    fails += 0 if cond else 1


class Clock:
    def __init__(self):
        self.t = 1_000_000.0
        self.hooks = []          # [(predicate, action)] run on each sleep

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += max(float(s), 0.001)
        for pred, act in list(self.hooks):
            if pred():
                self.hooks.remove((pred, act))
                act()


class FakeApi:
    def __init__(self, events, price=2.0, capacity=True, lose_create=False):
        self.events, self.price, self.capacity, self.lose_create = events, price, capacity, lose_create
        self.live = {"other-9": "someone-else", "hz370-a": "hz370-a"}     # never ours: must survive
        self.n = 0

    def deploy(self, name, pubkey, gpu_types=(), gpu_count=1, disk_gb=40):
        self.events.append("deploy")
        if not self.capacity:
            return None
        self.n += 1
        pid = f"pod-{self.n}"
        self.live[pid] = name
        if self.lose_create:
            raise sb.RunPodError("no answer (the create went through anyway)")
        return {"id": pid, "name": name, "gpu_type": gpu_types[0], "cost_per_hr": self.price}

    def pod(self, pod_id):
        return {"cost_per_hr": self.price}

    def ssh_of(self, pod_id):
        return ("203.0.113.7", 22022)

    def pods(self):
        return [{"id": i, "name": n, "status": "RUNNING"} for i, n in self.live.items()]

    def terminate(self, pod_id):
        self.events.append("terminate")
        self.live.pop(pod_id, None)

    def ours(self, prefix):
        return [i for i, n in self.live.items() if n.startswith(prefix)]


class FakeRunner:
    """A pod in a local directory: boot markers, a prove loop that finishes one block every `per_block` polls, packing
    and copying for the harvest (the first `bad_gets` copies fail)."""

    pubkey = "ssh-ed25519 AAAA test"

    def __init__(self, events, root, names, per_block=1, boot_ok=True, bad_gets=0, signal_at_poll=None,
                 put_raises=False):
        self.events, self.root, self.names, self.per_block = events, root, names, per_block
        self.boot_ok, self.bad_gets, self.signal_at_poll, self.put_raises = boot_ok, bad_gets, signal_at_poll, put_raises
        self.polls, self.launched, self.gets = 0, False, 0
        os.makedirs(os.path.join(root, "out"), exist_ok=True)

    def _cp(self, rc=0, out=""):
        return subprocess.CompletedProcess([], rc, out, "")

    def ssh(self, pod, cmd, timeout=60):
        if "pod_boot.sh" in cmd:
            self.events.append("boot")
            return self._cp(0, "SHA_OK\nKEYS_OK\nCUDART_OK\nBUNDLE_OK\n" + ("GPU_OK\n" if self.boot_ok else "GPU_BAD x\n"))
        if "prove_loop.sh gpu" in cmd:
            self.events.append("launch")
            self.launched = True
            return self._cp()
        if cmd.startswith("cat /workspace/out/times.tsv"):
            self.polls += 1
            if self.signal_at_poll and self.polls == self.signal_at_poll:
                os.kill(os.getpid(), signal.SIGUSR1)
            k = min(len(self.names), self.polls // self.per_block) if self.per_block else 0
            text = "name\trc\tverify\tpack\twall_s\tleaves_s\taggregate_s\tpeak_mib\tutil_pct\tkey_pin\n" + "".join(
                f"{n}\t0\t0\t0\t{10 + i}.5\t8.0\t2.5\t900\t50\t{'ab' * 32}\n" for i, n in enumerate(self.names[:k]))
            with open(os.path.join(self.root, "out", "times.tsv"), "w") as f:
                f.write(text)
            for n in self.names[:k]:
                with open(os.path.join(self.root, "out", f"{n}.hze"), "wb") as f:
                    f.write(b"HZE1" + n.encode())
            done = k == len(self.names)
            # as a real shell answers: the last command's status (`test -f RUN_DONE` fails until the end)
            return self._cp(0 if done or cmd.rstrip().endswith("; true") else 1, text + ("__RUN_DONE__\n" if done else ""))
        if "hzkill" in cmd:
            self.events.append("kill")
            return self._cp()
        if "tar czf" in cmd:
            self.events.append("pack-blk" if "blk.tgz" in cmd else "pack")
            tgz = os.path.join(self.root, "blk.tgz" if "blk.tgz" in cmd else "harvest.tgz")
            with tarfile.open(tgz, "w:gz") as tf:
                tf.add(os.path.join(self.root, "out"), arcname="out")
            with open(tgz, "rb") as f:
                return self._cp(0, hashlib.sha256(f.read()).hexdigest() + "\n")
        return self._cp()

    def put(self, pod, paths, dest, timeout=1800):
        self.events.append("put")
        if self.put_raises:
            raise RuntimeError("scp exploded")
        return self._cp()

    def get(self, pod, remote, local, timeout=600):
        self.gets += 1
        name = os.path.basename(remote)
        self.events.append("get-blk" if name == "blk.tgz" else "get")
        if name == "harvest.tgz" and self.bad_gets > 0:
            self.bad_gets -= 1
            with open(local, "wb") as f:
                f.write(b"truncated")
            return self._cp()
        shutil.copyfile(os.path.join(self.root, name), local)
        return self._cp()


def make_src(tmp):
    return run_card.Source("local", "ab" * 32, "cd" * 32, os.path.join(tmp, "keys"), "/bin/true",
                           upload=[os.path.join(tmp, "hzengine"), os.path.join(tmp, "keys.tgz")], hz_sha="ef" * 32)


def args(**kw):
    a = argparse.Namespace(card="NVIDIA A40", bundle="/nonexistent/bundle.tgz", budget_usd=50.0, minutes=600)
    for k, v in kw.items():
        setattr(a, k, v)
    return a


BLOCKS = [{"name": f"h{h}", "height": str(h), "group": "t"} for h in (1000, 50000, 100000)]


def drive(tmp, tag, api=None, runner=None, a=None, clock=None, **rk):
    events = []
    api = api or FakeApi(events)
    api.events = events
    rd = os.path.join(tmp, tag)
    os.makedirs(rd)
    runner = runner or FakeRunner(events, os.path.join(rd, "podfs"), [b["name"] for b in BLOCKS], **rk)
    runner.events = events
    clock = clock or Clock()
    rc, exc = None, None
    try:
        rc = run_card.live_run(a or args(), api, runner, make_src(tmp), (BLOCKS, {"image": "cd" * 32}, "00" * 32), rd,
                               clock=clock, sleep=clock.sleep)
    except BaseException as e:                                              # noqa: BLE001
        exc = e
    import json
    with open(os.path.join(rd, "run.json")) as f:
        state = json.load(f)
    return rc, exc, events, api, state, rd, clock


def released(api, state):
    return not api.ours(state["prefix"]) and "other-9" in api.live and "hz370-a" in api.live


FAKE_SMI = r"""#!/bin/bash
case "$*" in
  *-lms*) while :; do echo "40, 1200"; sleep 0.2; done;;
  "--query-gpu=name --format=csv,noheader") echo "NVIDIA A40";;
  --query-gpu=name,driver*) echo "NVIDIA A40, 550.54.15, 46068 MiB, 8.6, 00000000:01:00.0";;
  -L) echo "GPU 0: NVIDIA A40 (UUID: x)";;
  "") echo "| NVIDIA-SMI 550.54.15   Driver Version: 550.54.15   CUDA Version: 12.4 |";;
esac
"""
# hzengine, faked: prove-block refuses an export without agg.in and fails for an export named *bad*; verify and pack
# need the proof files; pack prints the key pin as the real one does (here the sha256 of the keys' vk.bin)
FAKE_HZ = r"""#!/bin/bash
cmd=$1; shift
while [ $# -gt 0 ]; do case $1 in --dir) K=$2;; --export) X=$2;; --out) O=$2;; --proof) P=$2;; esac; shift 2; done
case $cmd in
  prove-block) [ -f "$X/agg.in" ] || exit 2; case $X in *bad*) echo "panicked"; exit 101;; esac
    mkdir -p "$O"; echo "{}" > "$O/block.proof.json"; echo j > "$O/block.journal"
    printf 'chunk_00: proved 1.0 s\nblock: leaves 1.5 s + aggregate 0.5 s = 2.0 s; final proof verified in 0.01 s\n' > "$O/REPORT.txt";;
  verify) [ -f "$P.proof.json" ] && echo "verify: OK" >&2;;
  pack) [ -f "$P.proof.json" ] || exit 3; echo HZE1 > "$O"; echo "image x"; echo "key_pin $(sha256sum "$K/vk.bin" | cut -c1-64)";;
  *) exit 2;;
esac
"""


def write_exec(path, body):
    with open(path, "w") as f:
        f.write(body)
    os.chmod(path, 0o755)


def pod_script_checks(tmp):
    """pod_boot.sh (local mode) and prove_loop.sh gpu, RUN on a simulated pod: fake nvidia-smi and hzengine."""
    w, bin_, kd, bd = (os.path.join(tmp, x) for x in ("workspace", "bin", "k", "b"))
    for d in (w, bin_, kd):
        os.makedirs(d)
    write_exec(os.path.join(bin_, "nvidia-smi"), FAKE_SMI)
    write_exec(os.path.join(w, "hzengine"), FAKE_HZ)
    with open(os.path.join(kd, "vk.bin"), "wb") as f:
        f.write(b"the key")
    pin = hashlib.sha256(b"the key").hexdigest()
    with tarfile.open(os.path.join(w, "keys.tgz"), "w:gz") as tf:
        tf.add(os.path.join(kd, "vk.bin"), arcname="vk.bin")
    for n in ("h1", "h2", "hbad"):
        os.makedirs(os.path.join(bd, "export", n))
        with open(os.path.join(bd, "export", n, "agg.in"), "w") as f:
            f.write("x")
    with open(os.path.join(bd, "blocks.tsv"), "w") as f:
        f.write("name\theight\nh1\t1\nh2\t2\nhbad\t3\nhmissing\t4\n")
    with tarfile.open(os.path.join(w, "bundle.tgz"), "w:gz") as tf:
        tf.add(os.path.join(bd, "blocks.tsv"), arcname="blocks.tsv")
        tf.add(os.path.join(bd, "export"), arcname="export")
    for f in ("pod_boot.sh", "prove_loop.sh"):
        shutil.copy(os.path.join(HERE, f), w)
    env = dict(os.environ, PATH=bin_ + ":" + os.environ["PATH"], WORKSPACE=w)
    hsha = run_card.sha256_file(os.path.join(w, "hzengine"))
    bsha = run_card.sha256_file(os.path.join(w, "bundle.tgz"))

    def boot(p, b, h):
        return subprocess.run(["bash", os.path.join(w, "pod_boot.sh"), "local", p, b, h], cwd=w, env=env,
                              capture_output=True, text=True, timeout=120).stdout

    def loop(extra=""):
        return subprocess.run(["bash", "-c", f". ./engine.env && {extra} bash prove_loop.sh gpu \"$HZ\" \"$KEYS\" "
                               "bundle out"], cwd=w, env=env, capture_output=True, text=True, timeout=120).stdout
    check(not run_card.boot_accepted(boot("00" * 32, bsha, hsha)), "⛔ pod_boot.sh: a key that is not the pin stops it")
    check(not run_card.boot_accepted(boot(pin, "00" * 32, hsha)), "⛔ pod_boot.sh: a bundle that is not the one sent stops it")
    check(not run_card.boot_accepted(boot(pin, bsha, "00" * 32)), "⛔ pod_boot.sh: a binary that is not the one sent stops it")
    out = boot(pin, bsha, hsha)
    check(run_card.boot_accepted(out), f"pod_boot.sh on a simulated pod: every marker ({' '.join(out.split()[:5])})")
    loop(f"EXPECT_PIN={pin}")
    with open(os.path.join(w, "out", "times.tsv")) as f:
        rows = run_card.parse_times(f.read())
    check(set(rows) == {"h1", "h2", "hbad", "hmissing"} and os.path.isfile(os.path.join(w, "out", "RUN_DONE")),
          "prove_loop.sh: every block of blocks.tsv gets a line, then RUN_DONE")
    h1 = rows.get("h1", {})
    check(h1.get("rc") == "0" and h1.get("verify") == "0" and h1.get("pack") == "0" and h1.get("leaves_s") == "1.5"
          and h1.get("aggregate_s") == "0.5" and h1.get("peak_mib") == "1200" and h1.get("key_pin") == pin,
          "prove_loop.sh: rc, verify, pack, leaves / aggregate, peak GPU memory, the key pin")
    check(rows.get("hbad", {}).get("rc") == "101" and rows.get("h2", {}).get("rc") == "0",
          "prove_loop.sh: a failing block is recorded and the loop goes on")
    check(rows.get("hmissing", {}).get("rc") == "no-export", "prove_loop.sh: a block without its export says so")
    with open(os.path.join(w, "out", "pins.tsv")) as f:
        check("h1\tpin_ok" in f.read(), "prove_loop.sh: pack's key pin compared with the pinned one")
    dev = run_card.read_device(os.path.join(w, "out", "device.txt"))
    check(dev.get("card") == "NVIDIA A40" and dev.get("driver") == "550.54.15" and dev.get("cuda") == "12.4",
          f"device.txt: card, driver, CUDA ({dev})")
    check(os.path.isfile(os.path.join(w, "out", "h1.hze")) and not os.path.exists(os.path.join(w, "out", "h1")),
          "prove_loop.sh: the block proof kept as .hze, the proof JSONs removed")
    check("BLOCKDONE" not in loop(), "prove_loop.sh: a re-run skips the blocks already in times.tsv")


def run_checks(tmp):
    pod_script_checks(tmp)
    # 1. unknown price
    cat = [{"id": "NVIDIA A40", "price": {"secure": 0.59}}, {"id": "NVIDIA A100-SXM4-40GB", "price": {"secure": 0}}]
    check(run_card.catalogue_price(cat, "NVIDIA A40") == 0.59, "a listed price is the catalogue's secure price")
    for card, why in (("NVIDIA A100-SXM4-40GB", "a listed card with no price"), ("NVIDIA A4O", "an unlisted id (typo)")):
        try:
            run_card.catalogue_price(cat, card)
            refused = False
        except run_card.Refused:
            refused = True
        check(refused, f"⛔ refused before renting: {why}")
    rc, exc, ev, api, st, rd, ck = drive(tmp, "noprice", api=FakeApi([], price=0.0))
    check("launch" not in ev and "boot" not in ev, "⛔ a pod that reports no price: nothing runs on it")
    check(released(api, st) and "terminate" in ev, "⛔ ... and it is released")

    # 2. budget and deadline
    rc, exc, ev, api, st, rd, ck = drive(tmp, "budget", api=FakeApi([], price=2.0), a=args(budget_usd=0.5, minutes=600),
                                         per_block=0)
    limit = 0.5 / 2.0 * 3600 * run_card.fold_rent.BUDGET_MARGIN
    check(st.get("outcome") == "deadline" and ck.t - st["created"] <= limit + 2 * run_card.POLL_S,
          f"⛔ the budget ends the run: $0.50 at $2/hr stops within {limit:.0f} s (ran {ck.t - st['created']:.0f} s)")
    check(released(api, st), "   ... and the pod is released")
    rc, exc, ev, api, st, rd, ck = drive(tmp, "minutes", api=FakeApi([], price=0.5), a=args(budget_usd=100.0, minutes=10),
                                         per_block=0)
    check(ck.t - st["created"] <= 600 + 2 * run_card.POLL_S,
          f"⛔ --minutes ends the run: 10 min (ran {ck.t - st['created']:.0f} s)")

    # 3. release on every exit path
    rc, exc, ev, api, st, rd, ck = drive(tmp, "done")
    check(rc == 0 and st.get("outcome") == "all blocks done", "a normal run: every block done")
    check(released(api, st), "⛔ normal end: released by prefix; other and protected pods untouched")
    check(os.path.isfile(os.path.join(rd, "pod", "out", "h100000.hze")), "the proofs are harvested")
    check(ev.count("get-blk") >= 1, "each block's results are fetched as it finishes")
    rc, exc, ev, api, st, rd, ck = drive(tmp, "slow", per_block=40)
    check(st.get("outcome") == "all blocks done" and ev.count("get-blk") == 3,
          f"blocks slower than the lost-pod limit (13 min each) are not a lost pod ({st.get('outcome')})")
    rc, exc, ev, api, st, rd, ck = drive(tmp, "bootbad", boot_ok=False)
    check("launch" not in ev and released(api, st), "⛔ boot refused (no GPU_OK): nothing proved, released")
    rc, exc, ev, api, st, rd, ck = drive(tmp, "raise", put_raises=True)
    check(isinstance(exc, RuntimeError) and released(api, st), "⛔ an exception mid-run: released, the error still raised")
    rc, exc, ev, api, st, rd, ck = drive(tmp, "signal", signal_at_poll=2, per_block=5)
    check(rc == 130 and "stopped by signal" in st.get("outcome", ""), "a SIGUSR1 mid-run is a teardown")
    check(released(api, st) and "pack" in ev, "⛔ ... harvested and released")
    rc, exc, ev, api, st, rd, ck = drive(tmp, "lost", api=FakeApi([], lose_create=True))
    check(released(api, st) and "terminate" in ev, "⛔ a create whose answer was lost: the pod is released by prefix")
    rc, exc, ev, api, st, rd, ck = drive(tmp, "nocap", api=FakeApi([], capacity=False))
    check(rc == 3 and "terminate" not in ev, "no capacity: nothing rented, nothing terminated")

    # results.tsv and collect.py on what a run harvested
    import collect
    rc, exc, ev, api, st, rd, ck = drive(tmp, "collect")
    with open(os.path.join(rd, "pod", "out", "times.tsv")) as f:
        rows = run_card.parse_times(f.read())
    with open(os.path.join(rd, "pod", "out", "device.txt"), "w") as f:
        f.write("NVIDIA A40, 550.54.15, 46068 MiB, 8.6, 00000000:01:00.0\ncuda_driver_api 12.4\ngpu_count 1\n")
    run_card.write_results(rd, BLOCKS, rows, {"h1000": "ok", "h50000": "FAILED"},
                           run_card.read_device(os.path.join(rd, "pod", "out", "device.txt")), 2.0)
    cpu = os.path.join(tmp, "cpu")
    os.makedirs(cpu)
    with open(os.path.join(cpu, "device.txt"), "w") as f:
        f.write("AMD EPYC 9645 96-Core Processor\ncpus_allowed 8 (8-15)\n")
    with open(os.path.join(cpu, "times.tsv"), "w") as f:
        f.write("name\trc\tverify\tpack\twall_s\tleaves_s\taggregate_s\tpeak_mib\tutil_pct\tkey_pin\n"
                "h100000\t0\t0\t0\t400.0\t300.0\t100.0\t9000\t780\t\n")
    got = {(r["card"], r["name"]): r for r in collect.collect([rd, cpu])}
    a40 = got[("NVIDIA A40", "h1000")]
    check(a40["seconds"] == 10.5 and abs(a40["usd_block"] - 2.0 * 10.5 / 3600) < 1e-5 and a40["source"].endswith(":2"),
          "collect: a verified block's seconds and $ (the pod's $/hr x its time), with the file and line")
    check(got[("NVIDIA A40", "h50000")]["seconds"] is None and got[("NVIDIA A40", "h100000")]["seconds"] is None,
          "⛔ collect: no number for a proof that failed here or was not checked here")
    c = got[("CPU: AMD EPYC 9645 96-Core Processor, 8 cores (8-15)", "h100000")]
    check(c["seconds"] == 400.0 and c["usd_block"] is None, "collect: a CPU row has its time and no price")
    pv = collect.pivot(list(got.values()), "seconds")
    check(pv[0][:3] == ["block", "height", "group"] and len(pv) == 4, "collect: the block x card table")

    # 4. harvest before release, retries
    rc, exc, ev, api, st, rd, ck = drive(tmp, "order")
    hv = max((i for i, e in enumerate(ev) if e == "get"), default=None)
    tm = min((i for i, e in enumerate(ev) if e == "terminate"), default=None)
    check(hv is not None and tm is not None and hv < tm, "⛔ the full harvest runs BEFORE the release")
    rc, exc, ev, api, st, rd, ck = drive(tmp, "retry", bad_gets=2)
    check(st.get("harvest") == "ok" and ev.count("get") == 3, "⛔ a truncated copy is retried (sha256): ok on try 3")
    rc, exc, ev, api, st, rd, ck = drive(tmp, "retryfail", bad_gets=99)
    check(st.get("harvest") == "FAILED" and released(api, st), "every copy failing: said so, and STILL released")

    # 5. a second signal during the teardown
    ck2 = Clock()
    teardown = {"on": False}
    events = []
    api2 = FakeApi(events)
    orig_terminate = api2.terminate

    def terminate_then_signal(pid):
        orig_terminate(pid)
        if not teardown["on"]:
            teardown["on"] = True
            ck2.hooks.append((lambda: True, lambda: os.kill(os.getpid(), signal.SIGINT)))
    api2.terminate = terminate_then_signal
    # the SIGINT lands in release_until_clean's sleep, between the DELETE and the confirming listings
    rc, exc, ev, api2, st, rd, ck2 = drive(tmp, "sig2b", api=api2, clock=ck2)
    check(released(api2, st) and st.get("release", "").startswith("released"),
          "⛔ a second signal during the release is logged, not obeyed: the release completes")

    # 6. verify here, plan, arch, bundle
    src = make_src(tmp)
    od = os.path.join(tmp, "ver")
    os.makedirs(od)
    for n in ("a", "b"):
        with open(os.path.join(od, f"{n}.hze"), "wb") as f:
            f.write(b"x")

    def fake_run(argv, **_kw):
        if argv[1] == "key":
            return subprocess.CompletedProcess(argv, 0, f"image {'cd' * 32}\nkey_pin {fake_run.pin} (x)\n", "")
        return subprocess.CompletedProcess(argv, 0 if argv[-1].endswith("a.hze") else 1,
                                           "", "verify: OK" if argv[-1].endswith("a.hze") else "bad")
    fake_run.pin = src.pin
    v = run_card.verify_here(src, od, ["a", "b", "c"], run=fake_run)
    check(v == {"a": "ok", "b": "FAILED", "c": "no proof"}, "here: a good proof ok, a bad one FAILED, a missing one said")
    fake_run.pin = "00" * 32
    v = run_card.verify_here(src, od, ["a"], run=fake_run)
    check(v == {"a": "key not the pin"}, "⛔ keys that are not the pin: nothing is called verified")
    s, basis = run_card.estimate("NVIDIA A40", 10, 2)
    check(abs(s - (run_card.OVERHEAD_S + 8 * 160 + 2 * 160 * run_card.HEAVY_RATIO)) < 1e-6 and "measured" in basis,
          "the estimate: overhead + measured 976,379 time per block, heaviest at the measured ratio")
    s, basis = run_card.estimate("NVIDIA H200", 10, 0)
    check("no measurement" in basis, "a card with no measurement says so")
    arch = "61,70,75,80,86,89,120".split(",")
    check(run_card.arch_ok("NVIDIA H100 80GB HBM3", arch) is False and run_card.arch_ok("NVIDIA A40", arch) is True,
          "⛔ a binary without sm_90 is refused for an H100; sm_86 covers the A40")
    bad = os.path.join(tmp, "bad.tgz")
    with tarfile.open(bad, "w:gz") as tf:
        for name, data in (("blocks.tsv", b"name\theight\nh1\t1\n"), ("MANIFEST", b"image x\n"), ("../evil", b"x")):
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
    try:
        run_card.read_bundle(bad)
        ok = False
    except run_card.Refused:
        ok = True
    check(ok, "a bundle with an unsafe member is refused")


def one(control):
    import pick
    global fails
    fails = 0
    run_card._CONTROL.clear()
    if control:
        run_card._CONTROL.add(control)
    saved = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP, signal.SIGUSR1,
                                               signal.SIGUSR2)}
    tmp = tempfile.mkdtemp(prefix="era-selftest-")
    import contextlib
    try:
        with contextlib.redirect_stdout(io.StringIO()) if control else contextlib.nullcontext():
            run_checks(tmp)
            if not control:
                print("pick.py (the sigop counter and the draw):")
                fails += pick.selftest()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        run_card._CONTROL.clear()
        for s, h in saved.items():
            signal.signal(s, h)
    return fails


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if "--control" in argv:
        c = argv[argv.index("--control") + 1]
        n = one(c)
        print(f"CONTROL {c}: {n} failure(s) -- {'FAILS as it must' if n else 'DID NOT FAIL'}")
        return 1 if n else 0
    n = one(None)
    print(f"{n} failure(s)")
    bad = []
    for c in CONTROLS:
        k = one(c)
        print(f"  control {c:<24} {k} failure(s) {'(fails, as it must)' if k else '<-- DID NOT FAIL'}")
        if not k:
            bad.append(c)
    if bad:
        print(f"⛔ controls that did not fail: {', '.join(bad)}")
    return 1 if n or bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
