#!/usr/bin/env python3
"""tip_engine.py (ROADMAP 3.1): the engine tip path, driven end to end on a SIMULATED pod. No network, no money.

  1. next_bundle: the LOWEST unproven height from --tip-from, and a later bundle never jumps an earlier one (the
     968,984 / 968,986 gap);
  2. the per-block script, RUN on a simulated pod (a local directory, a fake product host that proves only with the
     engine's environment): it loads engine.env, sets HAZYNC_ENGINE_GPUS, proves, checks on the pod, prints TIPDONE;
  3. the kill script stops hzengine and the driver host, carried as base64 (the pattern never in the ssh argv);
  4. a whole live_run against a fake RunPod and a fake ssh runner: blocks proved IN ORDER with a gap in the
     bundles' arrival, every proof checked HERE under the pinned key (a wrong pin refuses it), the ledger written,
     the evidence HARVESTED BEFORE THE RELEASE, and the pod released by the run's prefix;
  5. a SIGUSR1 in the middle of the run still harvests and releases (it once killed tip_smoke with pods billing);
     an unknown price refuses to run and still releases; no capacity rents nothing.
  6. (A1, 30.11.2026) the start height: min(tip - 2, prep's highest bundle), refused when prep is behind or a bundle
     it needs is missing, never the tip itself;
  7. the LINEAR chain on a simulated pod: the first block a base step, each later one a recursive step on the
     previous proof (HAZYNC_LEAF_PREV), every proof checked as <tip-from>..<h>; no previous proof, no block (never a
     second anchor); a whole linear live_run: in order, checked here with --check-end, detection timed from the node,
     results.tsv with each step;
  8. local artefacts: prepare() refuses keys that are not the network's recorded image, a host of another network, a
     wrong pin, a hzengine without the card's sm; the boot script on a simulated pod accepts the uploaded files and
     refuses a changed one (SHA_BAD) before it runs.
  9. (02.12.2026, A1's 333,219) a reorg after proving: ChainWatch against prep's states, REORG markers and records; a
     whole run where 702 is replaced after it was proved (the fetcher's marker, prep's rewind) and 703 while it is proved
     (no marker): the proofs above each fork dropped and kept aside, the new branch proved from the fork, nothing
     checked across it; REORG_TOO_DEEP stops the run (exit 4), harvested and released;
 10. (02.12.2026, A1's ~9.9 h idle) a stalled prep: the node past the next height and no bundle for 45 min ends the run
     (harvest, release, stop.json); two hours with no new block on the node does not.

  python3 test_tip_engine.py            # must PASS
  python3 test_tip_engine.py --control  # each decision broken in turn: EVERY one must make a check fail
"""
import argparse
import base64
import hashlib
import json
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import tip_engine  # noqa: E402

fails = 0


def check(cond, what):
    global fails
    print(("  ok   " if cond else "  FAIL ") + what)
    fails += 0 if cond else 1


FAKE_HOST = r"""#!/bin/bash
# the product host, faked: proves only on the engine (its environment), verifies on the pod (engine env) or here (key+pin)
# A linear-chain proof is one line "CHAIN <lo> <hi>": lo is the chain's first block (HAZYNC_LEAF_PREV's lo), hi this one.
case "$1" in
  libzync-genesis-tip) echo "${FAKE_GENESIS:-@GENESIS@}"; exit 0;;
  method-id) python3 -c "import json,hashlib,sys; j=json.load(open(sys.argv[1])); print(hashlib.sha256(bytes.fromhex(j['exe'])+bytes.fromhex(j['vm'])).hexdigest())" "$HAZYNC_ENGINE_KEYS/image.json"; exit $?;;
  libzync-prove-range)
    [ -n "$HAZYNC_ENGINE" ] && [ -n "$HAZYNC_ENGINE_KEYS" ] && [ -n "$HAZYNC_ENGINE_GPUS" ] || { echo "not on the engine"; exit 3; }
    h=$2; out=$4; [ "$5" = leaf ] && [ -f "$HAZYNC_LEAF_BUNDLE" ] || { echo "no leaf bundle"; exit 4; }
    # a bundle may say which state it was cut on and which it ends at ("bundle<h> prev=<hash> hash=<hash>"): like the
    # real host (lz.rs), a previous proof that ends at another state than the bundle's S(h-1) is refused
    read -r _ bp bh < "$HAZYNC_LEAF_BUNDLE"; bp=${bp#prev=}; bh=${bh#hash=}
    if [ -n "${HAZYNC_LEAF_PREV:-}" ]; then
      read -r tag lo hi pend < "$HAZYNC_LEAF_PREV" || exit 6
      [ "$tag" = CHAIN ] && [ "$hi" = $((h - 1)) ] || { echo "HAZYNC_LEAF_PREV: not the chain before block $h"; exit 7; }
      [ -z "$bp" ] || [ -z "$pend" ] || [ "$bp" = "$pend" ] || { echo "HAZYNC_LEAF_PREV: state at $hi is not the bundle's S($hi) ($pend vs $bp): not the chain prep cut the witnesses on"; exit 8; }
      step=recursive
    else lo=$h; step=base; fi
    mkdir -p "$out" && echo "CHAIN $lo $h $bh" > "$out/block_$h.ovm.journal" && echo proof > "$out/block_$h.ovm.proof.json"
    printf '%s\t1\t0.5\t1.5\t2.5\t6.0\t%s\t1000\n' "$h" "$step" > "$out/times.tsv"; exit 0;;
  prove-range-bridge)
    [ -n "$HAZYNC_ENGINE" ] && [ -n "$HAZYNC_ENGINE_KEYS" ] && [ -n "$HAZYNC_ENGINE_GPUS" ] || { echo "not on the engine"; exit 3; }
    h=$2; [ -f "leaf_$h.bin" ] || { echo "no leaf_$h.bin"; exit 4; }
    { echo "HZE1 gpus=$HAZYNC_ENGINE_GPUS h=$h"; cat "leaf_$h.bin"; } > "$HAZYNC_BRIDGE_OUT/range_$h.bin"; exit 0;;
  verify-any)
    f=$2; h=$3
    # review R3-6 #4: like the real host on an engine board, no proof is checked without the pinned key
    [ -n "$HAZYNC_ENGINE_VK" ] && [ -n "$HAZYNC_ENGINE_VK_PIN" ] || { echo "REJECT no HAZYNC_ENGINE_VK / _PIN"; exit 5; }
    [ "$(sha256sum < "$HAZYNC_ENGINE_VK" | cut -c1-64)" = "$HAZYNC_ENGINE_VK_PIN" ] || { echo "not the pinned key"; exit 5; }
    if read -r tag lo hi end < "$f" && [ "$tag" = CHAIN ]; then
      [ "$lo" = "$h" ] && [ -f "$HAZYNC_BRIDGE_OUT/leaf_$h.bin" ] || { echo "REJECT not anchored on the state before $h"; exit 6; }
      e=""; [ "$4" = --check-end ] && { [ -f "$HAZYNC_LZ_STATE_DIR/state_$hi.json" ] || { echo "REJECT no state at $hi"; exit 6; }; e=" end=board"; }
      if [ "$4" = --check-end ] && [ -n "$end" ]; then
        s=$(python3 -c "import json,sys; print(bytes(json.load(open(sys.argv[1]))['tip_hash'])[::-1].hex())" "$HAZYNC_LZ_STATE_DIR/state_$hi.json" 2>/dev/null)
        [ "$s" = "$end" ] || { echo "REJECT end state $end is not prep's state at $hi ($s)"; exit 6; }
      fi
      echo "RANGE-OK lo=$lo hi=$hi fake$e"; exit 0
    fi
    grep -q "^HZE1 gpus=[0-9]* h=$h$" "$f" && echo "RANGE-OK lo=$h hi=$h fake" || { echo "bad proof"; exit 6; };;
  *) exit 2;;
esac
"""


FAKE_HZENGINE = r"""#!/bin/bash
# hzengine, faked: pack --dir K --proof P --out O writes the proof's journal as the one-file proof
[ "$1" = pack ] || exit 2
shift; while [ $# -gt 0 ]; do case "$1" in --dir) d=$2;; --proof) p=$2;; --out) o=$2;; esac; shift 2; done
[ -d "$d" ] && [ -f "$p.journal" ] && cp "$p.journal" "$o"
"""
SIGNET_TIP = tip_engine.NETWORKS["signet"]["genesis_tip"]


def write_exec(path, body):
    with open(path, "w") as f:
        f.write(body)
    os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)


POD_KEY = b"the release key"
POD_PIN = hashlib.sha256(POD_KEY).hexdigest()


def make_pod(root):
    """A simulated pod's /workspace: the fake host, engine.env as the boot writes it (with the pinned key), a keys dir."""
    os.makedirs(os.path.join(root, "keys-core"), exist_ok=True)
    with open(os.path.join(root, "keys-core", "vk.bin"), "wb") as f:
        f.write(POD_KEY)
    write_exec(os.path.join(root, "hazync-host"), FAKE_HOST.replace("@GENESIS@", SIGNET_TIP))
    write_exec(os.path.join(root, "hzengine"), FAKE_HZENGINE)
    with open(os.path.join(root, "engine.env"), "w") as f:
        f.write(f"export HAZYNC_ENGINE={root}/hzengine HAZYNC_ENGINE_KEYS={root}/keys-core\n"
                f"export HAZYNC_ENGINE_VK={root}/keys-core/vk.bin HAZYNC_ENGINE_VK_PIN={POD_PIN}\n")


class FakePod:
    def __init__(self, info):
        self.id, self.name, self.ssh = info["id"], info["name"], None
        self.cost_per_hr = float(info.get("cost_per_hr") or 0)


class FakeRunner:
    """ssh / scp onto a local directory standing in for the pod. ⛔ The kill script is RECORDED, never run: run here
    it would kill real processes on this machine."""
    def __init__(self, root, events, boot_hook=None):
        self.root, self.events, self.boot_hook, self.ssh_pubkey = root, events, boot_hook, "ssh-ed25519 AAAA test"
        self.vk_pin = POD_PIN                 # what SshRunner.prepare() pins from the verified release
        self.killed = []

    def _opts(self):
        return []

    def _ssh(self, pod, cmd, timeout=60):
        if "base64 -d > /tmp/hzkill.sh" in cmd:
            blob = cmd.split()[1]
            self.killed.append(base64.b64decode(blob).decode())
            self.events.append("kill")
            return subprocess.CompletedProcess([], 0, "KILLED\n", "")
        if "tip-harvest.tgz" in cmd:
            self.events.append("harvest")
        r = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, timeout=timeout)
        if "setsid -f" in cmd:                       # wait for the detached block so the test is deterministic
            subprocess.run(["bash", "-c", "sleep 0.2; while pgrep -f 'tip-[0-9]*.sh' >/dev/null; do sleep 0.1; done"],
                           timeout=60)
        return r

    def _scp(self, pod, paths, dest):
        for p in paths:
            shutil.copy(p, dest)
        return subprocess.CompletedProcess([], 0, "", "")

    def _run(self, argv, timeout):
        if argv[0] == "scp":
            src, dest = argv[-2].split(":", 1)[1], argv[-1]
            if not os.path.isfile(src):
                return subprocess.CompletedProcess(argv, 1, "", "no such file")
            shutil.copy(src, dest)
            return subprocess.CompletedProcess(argv, 0, "", "")
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout)

    def boot(self, pod):
        self.events.append("boot")
        if self.boot_hook:
            self.boot_hook()
        return True, "SHA_OK KEYS_OK CUDART_OK GPU_OK MID ok"


class FakeApi:
    def __init__(self, events, price=6.76, capacity=True):
        self.events, self.price, self.capacity, self.live, self.deploys = events, price, capacity, {}, []

    def deploy(self, name, pubkey, gpu_types=(), gpu_count=1, disk_gb=40):
        self.deploys.append({"name": name, "gpu_types": gpu_types, "gpu_count": gpu_count})
        if not self.capacity:
            return None
        self.live["pod-1"] = name
        return {"id": "pod-1", "name": name, "gpu_type": gpu_types[0], "cost_per_hr": self.price}

    def pod(self, pod_id):
        return {"cost_per_hr": self.price}

    def ssh_of(self, pod_id):
        return ("127.0.0.1", 22)

    def pods(self):
        return [{"id": i, "name": n, "status": "RUNNING"} for i, n in self.live.items()]

    def terminate(self, pod_id):
        self.events.append("terminate")
        self.live.pop(pod_id, None)


def args(bundles, **kw):
    a = argparse.Namespace(gpus=4, gpu_type=list(tip_engine.GPU_TYPES), budget_usd=15.0, minutes=60, tip_from=101,
                           max_blocks=3, bundles=bundles, host=None)
    for k, v in kw.items():
        setattr(a, k, v)
    return a


# Each control breaks ONE decision; with it, at least one check must fail (else that check has no teeth).
def _controls():
    o = {}

    def save(*names):
        for n in names:
            o.setdefault(n, getattr(tip_engine, n))

    def highest_wins():
        save("next_bundle")
        tip_engine.next_bundle = lambda avail, proven, tip_from: max([h for h in avail if h not in proven], default=None)

    def no_engine_env():
        save("block_script")
        tip_engine.block_script = lambda h, g, w="/workspace", timeout_s=1800, **kw: o["block_script"](
            h, g, w, timeout_s, **kw).replace(". ./engine.env\n", "")

    def no_harvest():
        save("harvest")
        tip_engine.harvest = lambda *a, **k: None

    def start_at_tip():
        save("pick_start")
        tip_engine.pick_start = lambda tip, have, lead=2, max_backlog=6: (int(tip), "the tip")

    def no_leaf_prev():
        save("linear_block_script")
        tip_engine.linear_block_script = lambda *a, **k: o["linear_block_script"](*a, **k).replace(
            'export HAZYNC_LEAF_PREV="$P"', "true").replace('[ -s "$P" ] ||', "false &&")

    def any_image():
        save("recorded_image")
        tip_engine.recorded_image = lambda name, path=None: (tip_engine.image_id(_KEYS[0]),
                                                             tip_engine.sha256_file(os.path.join(_KEYS[0], "vk.bin")))

    def any_host_network():
        save("NETWORKS")
        tip_engine.NETWORKS = {k: dict(v) for k, v in o["NETWORKS"].items()}
        tip_engine.NETWORKS["signet"]["genesis_tip"] = MAINNET_TIP

    def boot_no_sha_check():
        save("BOOT_SH_LOCAL")
        tip_engine.BOOT_SH_LOCAL = "\n".join(ln for ln in o["BOOT_SH_LOCAL"].splitlines() if not ln.startswith("ok ")) + "\n"

    def no_check_end():
        save("local_verify")
        tip_engine.local_verify = lambda *a, **k: o["local_verify"](*a, **dict(k, check_end=False))

    def no_detection():
        save("tip_command")
        tip_engine.tip_command = lambda cmd, run=None: None

    def no_reorg_watch():
        # the code before 02.12.2026: nothing compares the proofs with prep's chain (A1's 333,219)
        save("ChainWatch")
        tip_engine.ChainWatch = type("NoWatch", (o["ChainWatch"],), {"on": property(lambda self: False)})

    def no_input_timeout():
        # the code before 02.12.2026: a missing bundle is waited for until the deadline (A1 idled ~9.9 h)
        save("stall_verdict")
        tip_engine.stall_verdict = lambda *a, **k: None

    return o, {f.__name__: f for f in (highest_wins, no_engine_env, no_harvest, start_at_tip, no_leaf_prev, any_image,
                                         any_host_network, boot_no_sha_check, no_check_end, no_detection,
                                         no_reorg_watch, no_input_timeout)}


_KEYS = [None]
MAINNET_TIP = tip_engine.NETWORKS["mainnet"]["genesis_tip"]


def main(argv=None):
    global fails
    argv = sys.argv[1:] if argv is None else argv
    if "--control" not in argv:
        fails = 0
        try:
            run_checks()
        finally:
            _reset_signals()
        print(f"{fails} failure(s)")
        return 1 if fails else 0
    toothless = []
    for name in list(_controls()[1]):
        saved, ctl = _controls()
        print(f"CONTROL {name}: this decision broken -- a check MUST FAIL")
        ctl[name]()
        fails = 0
        try:
            run_checks()
        except Exception as e:                                          # noqa: BLE001
            print(f"  FAIL (raised) {type(e).__name__}: {str(e)[:120]}")
            fails += 1
        finally:
            for k, v in saved.items():
                setattr(tip_engine, k, v)
            _reset_signals()
        print(f"CONTROL {name}: {fails} failure(s)")
        if not fails:
            toothless.append(name)
    if toothless:
        print(f"⛔ controls that made NO check fail: {', '.join(toothless)}")
        return 0
    print("every control made a check fail (as it must)")
    return 1


def _reset_signals():
    for sg in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP, signal.SIGUSR1, signal.SIGUSR2):
        signal.signal(sg, signal.SIG_DFL if sg != signal.SIGINT else signal.default_int_handler)


def run_checks():
    nb = tip_engine.next_bundle
    # 1. selection
    check(nb({101, 102}, set(), 101) == 101, "the lowest unproven height first")
    check(nb({102, 103}, set(), 101) is None, "⛔ a later bundle does not jump a missing earlier one (wait for 101)")
    check(nb({101, 102, 103}, {101}, 101) == 102, "then the next one")
    check(nb({105}, {101, 102, 103, 104}, 101) == 105, "proven heights are passed over")

    tmp = tempfile.mkdtemp(prefix="tipeng-")
    try:
        # 2. the per-block script on a simulated pod
        pod = os.path.join(tmp, "pod1")
        make_pod(pod)
        with open(os.path.join(pod, "leaf_101.bin"), "wb") as f:
            f.write(b"bundle101\n")
        with open(os.path.join(pod, "tip-101.sh"), "w") as f:
            f.write(tip_engine.block_script(101, 4, pod))
        r = subprocess.run(["bash", os.path.join(pod, "tip-101.sh")], capture_output=True, text=True, timeout=60)
        d = tip_engine.parse_tipdone(r.stdout, 101)
        check(d is not None and d["ok"] and d["rc"] == 0 and d["verify"] == 0,
              f"the block script proves on the engine and checks on the pod ({r.stdout.strip()[-120:]})")
        rng = os.path.join(pod, "tip", "101", "range_101.bin")
        check(os.path.isfile(rng) and open(rng).readline().startswith("HZE1 gpus=4 "),
              "every GPU of the pod is used (HAZYNC_ENGINE_GPUS = the pod's count)")
        check(tip_engine.parse_tipdone("TIPDONE 102 rc=0 verify=0 ok=1 prove_ms=1 verify_ms=1", 101) is None,
              "another block's TIPDONE is not this one's")

        # review R3-6 #4: a pod whose engine.env carries no pinned key never passes a block (the old boot wrote none)
        podn = os.path.join(tmp, "pod_nokey")
        make_pod(podn)
        with open(os.path.join(podn, "engine.env"), "w") as f:
            f.write(f"export HAZYNC_ENGINE={podn}/hzengine HAZYNC_ENGINE_KEYS={podn}/keys-core\n")
        with open(os.path.join(podn, "leaf_101.bin"), "wb") as f:
            f.write(b"bundle101\n")
        with open(os.path.join(podn, "tip-101.sh"), "w") as f:
            f.write(tip_engine.block_script(101, 4, podn))
        rn = subprocess.run(["bash", os.path.join(podn, "tip-101.sh")], capture_output=True, text=True, timeout=60)
        dn = tip_engine.parse_tipdone(rn.stdout, 101)
        check(dn is not None and not dn["ok"] and dn["verify"] != 0,
              "⛔ without HAZYNC_ENGINE_VK / _PIN on the pod the per-block check refuses (no unpinned fallback)")
        # and a runner whose pinned release key is not the local pin rents nothing
        rr = FakeRunner(pod, [])
        rr.vk_pin = "00" * 32
        try:
            tip_engine.live_run(args(os.path.join(tmp, "nob")), FakeApi([]), rr, os.path.join(tmp, "run_pin"),
                                os.path.join(tmp, "vk.bin"), POD_PIN, clock=lambda: 0.0, sleep=lambda s: None,
                                workdir=pod)
            check(False, "⛔ a release key that is not HAZYNC_ENGINE_VK_PIN rents nothing")
        except SystemExit as e:
            check("nothing was rented" in str(e), "⛔ a release key that is not HAZYNC_ENGINE_VK_PIN rents nothing")

        # 3. the kill script
        ks = tip_engine.kill_script(True)
        body = base64.b64decode(ks.split()[1]).decode()
        check(all(n in body for n in ("hzengine", "hazync-host")) and "hzengine" not in ks and "hazync-host" not in ks,
              "the kill stops hzengine and the driver host, and neither name is in the ssh argv")

        # 4. a whole run on fakes: 101 and 103 arrive first, 102 later
        events = []
        pod = os.path.join(tmp, "pod2")
        make_pod(pod)
        bundles = os.path.join(tmp, "bundles")
        os.makedirs(bundles)
        for h in (101, 103):
            with open(os.path.join(bundles, f"leaf_{h}.bin"), "wb") as f:
                f.write(f"bundle{h}\n".encode())
        vk = os.path.join(tmp, "vk.bin")
        with open(vk, "wb") as f:
            f.write(b"the release key")
        pin = hashlib.sha256(b"the release key").hexdigest()
        t = [1000.0]
        late = {"done": False}

        def sleep(s):
            t[0] += s
            if t[0] > 1030 and not late["done"]:           # 102 lands after the run has been waiting for it
                with open(os.path.join(bundles, "leaf_102.bin"), "wb") as f:
                    f.write(b"bundle102\n")
                late["done"] = True

        runner = FakeRunner(pod, events)
        api = FakeApi(events)
        rundir = os.path.join(tmp, "run")
        os.makedirs(rundir)
        a = args(bundles, host=os.path.join(pod, "hazync-host"))
        rc = tip_engine.live_run(a, api, runner, rundir, vk, pin, clock=lambda: t[0], sleep=sleep, workdir=pod)
        ledger = open(os.path.join(rundir, tip_engine.tip_stage.LEDGER)).read() if os.path.isfile(
            os.path.join(rundir, tip_engine.tip_stage.LEDGER)) else ""
        order = [int(x.split('"height": ')[1].split(",")[0]) for x in ledger.splitlines() if '"leg": "prove"' in x]
        check(rc == 0, "the run proved its blocks and each passed the pinned check here")
        check(order == [101, 102, 103], f"⛔ blocks proved in height order, 102 waited for, not skipped (got {order})")
        check(api.deploys and api.deploys[0]["gpu_count"] == 4 and api.deploys[0]["name"].startswith(tip_engine.PREFIX),
              "ONE pod of the asked GPU count, named with the run's prefix")
        check('"leg": "verify"' in ledger and '"leg": "push"' in ledger and '"leg": "boot"' in ledger,
              "the ledger has every leg: boot, push, prove, verify")
        check("harvest" in events and "terminate" in events and events.index("harvest") < events.index("terminate"),
              f"⛔ the evidence is harvested BEFORE the pod is released ({events})")
        check(os.path.isfile(os.path.join(rundir, "tip-harvest.tgz")), "the harvest tarball is here")
        check(not api.live, "the pod is gone at the end")

        # a wrong pin: the pinned check here refuses, even though the pod said OK
        ok, detail = tip_engine.local_verify(os.path.join(pod, "hazync-host"), os.path.join(rundir, "range_101.bin"),
                                             101, vk, "00" * 32)
        check(not ok, f"⛔ a proof is refused here under a pin that is not the key's ({detail[-40:]})")
        ok, _ = tip_engine.local_verify(os.path.join(pod, "hazync-host"), os.path.join(rundir, "range_101.bin"),
                                        101, None, None)
        check(not ok, "⛔ no key and pin is a refusal, never a pass")

        # 5. a signal mid-run: still harvested and released
        events2 = []
        pod3 = os.path.join(tmp, "pod3")
        make_pod(pod3)
        runner2 = FakeRunner(pod3, events2, boot_hook=lambda: os.kill(os.getpid(), signal.SIGUSR1))
        api2 = FakeApi(events2)
        rundir2 = os.path.join(tmp, "run2")
        os.makedirs(rundir2)
        raised = None
        try:
            tip_engine.live_run(args(bundles), api2, runner2, rundir2, vk, pin, clock=lambda: t[0],
                                sleep=lambda s: None, workdir=pod3)
        except tip_engine.TeardownSignal as e:
            raised = e
        check(raised is not None, "a SIGUSR1 becomes a teardown, not a silent death")
        check("harvest" in events2 and "terminate" in events2 and events2.index("harvest") < events2.index("terminate")
              and not api2.live, f"⛔ and the pod is still harvested, then released ({events2})")

        # an unknown price: refuse, release
        events3 = []
        api3 = FakeApi(events3, price=0)
        rundir3 = os.path.join(tmp, "run3")
        os.makedirs(rundir3)
        try:
            tip_engine.live_run(args(bundles), api3, FakeRunner(pod3, events3), rundir3, vk, pin, clock=lambda: t[0],
                                sleep=lambda s: None, workdir=pod3)
            refused = False
        except SystemExit as e:
            refused = "no price" in str(e)
        check(refused and not api3.live, "⛔ an unknown price refuses to run unbounded, and the pod is released")

        # no capacity: nothing rented
        api4 = FakeApi([], capacity=False)
        rundir4 = os.path.join(tmp, "run4")
        os.makedirs(rundir4)
        rc4 = tip_engine.live_run(args(bundles), api4, FakeRunner(pod3, []), rundir4, vk, pin, clock=lambda: t[0],
                                  sleep=lambda s: None, workdir=pod3)
        check(rc4 == 0 and not api4.deploys[0].get("rented") and not api4.live, "no capacity of the asked shape: nothing rented, nothing spent (exit 0, as fold_rent)")

        # the plan's quote comes from measured numbers only
        check(abs(tip_engine.cost_quote(6) - 6.76 * (15 * 60 + 6 * 38.6) / 3600) < 1e-9,
              "the quote is the measured price x (15 min setup + the measured 38.6 s per block)")

        start_checks()
        linear_checks(tmp)
        local_checks(tmp)
        reorg_checks(tmp)
        stall_checks(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def start_checks():
    """6. the start height (pick_start)."""
    def have_upto(top, low=900):
        return lambda h: low <= h <= top
    got = _pick(1010, have_upto(1010))
    check(got == 1008, f"start = tip - 2 when prep is at the tip (tip 1010 -> {got})")
    got = _pick(1010, have_upto(1006))
    check(got == 1006, f"⛔ start = prep's highest bundle when prep is a little behind, never a height without one "
                       f"(prep 1006, tip 1010 -> {got})")
    check(_pick(1010, have_upto(1002)) is None, "⛔ refused when prep is more than 6 behind the tip (a backlog run)")
    check(_pick(1010, lambda h: h in (1008, 1009, 1010)) is None,
          "⛔ refused when the GPU smoke's bundle (start - 1) is missing")
    check(_pick(1010, have_upto(1010)) != 1010, "⛔ never the tip itself")


def _pick(tip, have):
    try:
        return tip_engine.pick_start(tip, have)[0]
    except SystemExit:
        return None


def bhash(h, branch="a"):
    """A simulated block hash (display hex) of height h on `branch`."""
    return hashlib.sha256(f"{branch}:{h}".encode()).hexdigest()


def _fake_bundles(d, heights, state_dir=None, branch="a", fork=None, base="a"):
    """leaf_<h>.bin and (with state_dir) prep's state_<h>.json, as prep writes them together: the bundle says the state
    it was cut on (h-1) and the one it ends at (h); the state carries its tip_hash (internal order). Heights above
    `fork` are on `branch`, the rest on `base`."""
    def br(x):
        return branch if fork is None or x > fork else base
    os.makedirs(d, exist_ok=True)
    for h in heights:
        with open(os.path.join(d, f"leaf_{h}.bin"), "wb") as f:
            f.write((f"bundle{h} prev={bhash(h - 1, br(h - 1))} hash={bhash(h, br(h))}\n" if state_dir
                     else f"bundle{h}\n").encode())
        if state_dir:
            _fake_state(state_dir, h, br(h))


def _fake_state(state_dir, h, branch="a"):
    os.makedirs(state_dir, exist_ok=True)
    with open(os.path.join(state_dir, f"state_{h}.json"), "w") as f:
        json.dump({"height": h, "tip_hash": list(bytes.fromhex(bhash(h, branch))[::-1])}, f)


def _run_block(pod, h, first, gpus=1):
    with open(os.path.join(pod, f"tip-{h}.sh"), "w") as f:
        f.write(tip_engine.block_script(h, gpus, pod, chain="linear", first=first))
    r = subprocess.run(["bash", os.path.join(pod, f"tip-{h}.sh")], capture_output=True, text=True, timeout=60)
    return tip_engine.parse_tipdone(r.stdout, h)


def linear_checks(tmp):
    """7. the linear chain: the block scripts on a simulated pod, then a whole linear live_run."""
    pod = os.path.join(tmp, "podL")
    make_pod(pod)
    first = 500
    for h in (500, 501, 503):
        with open(os.path.join(pod, f"leaf_{h}.bin"), "wb") as f:
            f.write(f"bundle{h}\n".encode())
    d0 = _run_block(pod, 500, first)
    p0 = os.path.join(pod, "tip", "500", "chain_500.bin")
    check(d0 is not None and d0["ok"] and "pack_s" in d0 and os.path.isfile(p0)
          and open(p0).read().split() == ["CHAIN", "500", "500"],
          f"the first block is a base step on prep's state, packed, and checked as 500..500 ({d0})")
    t0 = tip_engine.parse_times(open(os.path.join(pod, "tip", "500", "times.tsv")).read(), 500) \
        if os.path.isfile(os.path.join(pod, "tip", "500", "times.tsv")) else None
    check(t0 is not None and t0["step"] == "base" and t0["aggregate_s"] == 1.5,
          f"its times.tsv is kept: hints, exec, chunks + trie, and the aggregate as the rest ({t0})")
    d1 = _run_block(pod, 501, first)
    p1 = os.path.join(pod, "tip", "501", "chain_501.bin")
    check(d1 is not None and d1["ok"] and os.path.isfile(p1) and open(p1).read().split() == ["CHAIN", "500", "501"],
          f"⛔ block 501 is a RECURSIVE step on 500's proof: one proof 500..501, checked as such ({d1})")
    d3 = _run_block(pod, 503, first)
    check(d3 is not None and not d3["ok"] and d3["rc"] == 91 and not os.path.isfile(
        os.path.join(pod, "tip", "503", "chain_503.bin")),
          f"⛔ no proof of 502, no block 503: never a base step in its place (a second anchor) ({d3})")

    # a whole linear run: 600 is the first, 601 arrives during 600's proof, 602 later; the node's tip moves with them
    events = []
    podR = os.path.join(tmp, "podR")
    make_pod(podR)
    bundles, states = os.path.join(tmp, "bundlesL"), os.path.join(tmp, "statesL")
    _fake_bundles(bundles, (599, 600), states)
    tipf = os.path.join(tmp, "node_tip")
    with open(tipf, "w") as f:
        f.write("600\n")
    t = [5000.0]
    arrivals = {5010.0: 601, 5040.0: 602}

    def sleep(sec):
        t[0] += sec
        for at, h in list(arrivals.items()):
            if t[0] >= at:
                with open(tipf, "w") as f:
                    f.write(f"{h}\n")
                _fake_bundles(bundles, (h,), states)
                del arrivals[at]

    a = args(bundles, gpus=1, tip_from=600, max_blocks=3, chain="linear", state_dir=states,
             tip_cmd=f"cat {tipf}", host=os.path.join(podR, "hazync-host"), gpu_type=["NVIDIA RTX A6000"])
    rundir = os.path.join(tmp, "runL")
    os.makedirs(rundir)
    vk = os.path.join(tmp, "vkL.bin")
    with open(vk, "wb") as f:
        f.write(POD_KEY)
    api = FakeApi(events, price=0.69)
    rc = tip_engine.live_run(a, api, FakeRunner(podR, events), rundir, vk, POD_PIN, clock=lambda: t[0], sleep=sleep,
                             workdir=podR)
    path, rows = tip_engine.summarize(rundir)
    by = {int(r["height"]): r for r in rows}
    check(rc == 0 and sorted(by) == [600, 601, 602], f"the linear run proved 600, 601, 602 in order (rc {rc}, {sorted(by)})")
    check(all(by.get(h, {}).get("verified_here") for h in (600, 601, 602))
          and all("end=board" in by.get(h, {}).get("verify_detail", "") for h in (600, 601, 602)),
          "⛔ each proof checked HERE as 600..h under the pin, with --check-end against prep's state at h")
    check([((by.get(h) or {}).get("steps") or {}).get("step") for h in (600, 601, 602)] == ["base", "recursive", "recursive"],
          "the first block a base step, the others recursive steps (the host's own record)")
    check(by.get(600, {}).get("detected_by", "").startswith("bundle") and by.get(601, {}).get("detected_by") == "node"
          and by.get(602, {}).get("detected_by") == "node" and (by.get(602, {}).get("detect_to_verified_s") or -1) >= 0,
          "detection: 600 was there at the start (backlog), 601 and 602 timed from the node's tip moving")
    head = open(path).readline().split("\t") if os.path.isfile(path) else []
    check(all(c in head for c in ("detect_to_verified_s", "hints_s", "chunk_exec_s", "chunk_trie_prove_s", "aggregate_s",
                                  "pack_s", "pod_verify_s", "fetch_s", "here_verify_s")),
          "results.tsv has each step's seconds")
    check("harvest" in events and events.index("harvest") < events.index("terminate"),
          "⛔ harvested before the release (linear run)")


def _fake_keys(d, exe, vm=None):
    os.makedirs(d, exist_ok=True)
    for f in tip_engine.KEY_FILES:
        with open(os.path.join(d, f), "wb") as fh:
            fh.write(f"{f} of {exe}".encode())
    with open(os.path.join(d, "image.json"), "w") as fh:
        fh.write('{"exe": "%s", "vm": "%s"}' % (exe * 64, (vm or "0") * 64))
    return d


def local_checks(tmp):
    """8. local artefacts: prepare()'s refusals, and the boot script on a simulated pod."""
    keys = _fake_keys(os.path.join(tmp, "keysS"), "a")
    other = _fake_keys(os.path.join(tmp, "keysM"), "b")
    _KEYS[0] = other
    ids = os.path.join(tmp, "engine-ids.expected")
    with open(ids, "w") as f:
        for name, k in (("core", other), ("core-signet", keys)):
            f.write(f"{name} {tip_engine.image_id(k)} exe x vm x vmexe x pin "
                    f"{tip_engine.sha256_file(os.path.join(k, 'vk.bin'))}\n")
    bins = os.path.join(tmp, "bins")
    os.makedirs(bins)
    host = os.path.join(bins, "hazync-host")
    write_exec(host, FAKE_HOST.replace("@GENESIS@", SIGNET_TIP))
    mhost = os.path.join(bins, "mainnet-host")
    write_exec(mhost, FAKE_HOST.replace("@GENESIS@", MAINNET_TIP))
    hz = os.path.join(bins, "hzengine")
    write_exec(hz, FAKE_HZENGINE)
    build = os.path.join(bins, "HZENGINE_BUILD")
    with open(build, "w") as f:
        f.write("cuda_arch 80,86,89\n")
    bnoa = os.path.join(bins, "HZENGINE_BUILD_noa")
    with open(bnoa, "w") as f:
        f.write("cuda_arch 89,90\n")
    bundles = os.path.join(tmp, "bundlesS")
    _fake_bundles(bundles, (699, 700))
    sshk = os.path.join(tmp, "id")
    with open(sshk, "w") as f:
        f.write("k")
    with open(sshk + ".pub", "w") as f:
        f.write("ssh-ed25519 AAAA test\n")

    def runner(n, **kw):
        base = dict(engine_bin=hz, keys=keys, host_bin=host, ssh_key=sshk, rundir=os.path.join(tmp, f"lr{n}"),
                    network="signet", smoke_height=699, bundles_dir=bundles, gpu_types=["NVIDIA RTX A6000"],
                    engine_build=build, ids_file=ids)
        base.update(kw)
        os.makedirs(base["rundir"], exist_ok=True)
        return tip_engine.LocalRunner(**base)

    def refused(n, **kw):
        try:
            runner(n, **kw).prepare()
            return None
        except SystemExit as e:
            return str(e)
    ok_r = runner(0)
    try:
        ok_r.prepare()
        good = True
    except SystemExit as e:
        good = str(e)
    check(good is True and ok_r.vk_pin == tip_engine.sha256_file(os.path.join(keys, "vk.bin")),
          f"prepare() accepts the signet image's keys, a signet host and a hzengine with sm_86 ({good})")
    e = refused(1, keys=other)
    check(e is not None and "not the recorded core-signet" in e,
          f"⛔ keys of another image (mainnet's) are refused for --network signet ({e})")
    e = refused(2, host_bin=mhost)
    check(e is not None and "not a signet host" in e, f"⛔ a mainnet host is refused for --network signet ({e})")
    e = refused(3, vk_pin="00" * 32)
    check(e is not None and "--vk-pin" in e, "⛔ keys whose pin is not --vk-pin are refused")
    e = refused(4, engine_build=bnoa)
    check(e is not None and "sm_86" in e, "⛔ a hzengine built without the card's sm_86 is refused")
    e = refused(5, smoke_height=650)
    check(e is not None and "smoke" in e, "⛔ no bundle for the GPU smoke: refused before the rental")

    # the boot script, run on a simulated pod with the uploaded files (nvidia-smi stubbed; the fake hzengine is a script,
    # so it links no CUDA runtime)
    if good is not True:
        return
    stub = os.path.join(tmp, "stub")
    os.makedirs(stub, exist_ok=True)
    write_exec(os.path.join(stub, "nvidia-smi"), "#!/bin/sh\necho 'NVIDIA RTX A6000, 550.0, 49140 MiB, 8.6'\n")

    def boot_on(podb, tamper=False):
        os.makedirs(podb, exist_ok=True)
        for p in ok_r.upload:
            shutil.copy(p, podb)
        if tamper:
            with open(os.path.join(podb, "hazync-host"), "a") as f:
                f.write("# changed\n")
        env = dict(os.environ, WORKSPACE=podb, PATH=stub + os.pathsep + os.environ["PATH"])
        r = subprocess.run(["bash", os.path.join(podb, "boot.sh")], capture_output=True, text=True, timeout=120,
                           env=env)
        return r.stdout
    # LocalRunner wrote boot.sh before the control (if any) changed BOOT_SH_LOCAL: re-run prepare under it
    ok_r.prepare()
    out = boot_on(os.path.join(tmp, "podB"))
    check(tip_engine.sb.boot_accepted(out, ok_r.image, engine=True),
          f"the boot on the pod: SHA_OK KEYS_OK CUDART_OK GPU_OK and MID = the image ({' '.join(out.split())[-160:]})")
    out = boot_on(os.path.join(tmp, "podT"), tamper=True)
    check("SHA_BAD" in out and "GPU_OK" not in out and not tip_engine.sb.boot_accepted(out, ok_r.image, engine=True),
          f"⛔ a host changed after the check here is refused ON THE POD before it runs ({' '.join(out.split())[-100:]})")


def _linear_run(tmp, tag, first, heights, sleep_hook, t0, *, max_blocks, minutes=60, step=5.0, node=None, **kw):
    """A whole linear live_run on a simulated pod. `sleep_hook(t)` is called after each sleep with the fake clock.
    Returns (rc, rundir, pod, events, bundles, states, blocks, t)."""
    events = []
    pod = os.path.join(tmp, f"pod{tag}")
    make_pod(pod)
    root = os.path.join(tmp, f"prep{tag}")
    bundles, states, blocks = (os.path.join(root, n) for n in ("leaves", "out", "blocks"))
    os.makedirs(blocks)
    _fake_bundles(bundles, heights, states)
    tipf = os.path.join(root, "node_tip")
    with open(tipf, "w") as f:
        f.write(f"{node if node is not None else max(heights)}\n")
    t = [t0]

    def sleep(sec):
        t[0] += step if sec == tip_engine.POLL_S else sec
        sleep_hook(t[0])
    a = args(bundles, gpus=1, tip_from=first, max_blocks=max_blocks, chain="linear", state_dir=states,
             tip_cmd=f"cat {tipf}", host=os.path.join(pod, "hazync-host"), gpu_type=["NVIDIA RTX A6000"],
             minutes=minutes, **kw)
    rundir = os.path.join(tmp, f"run{tag}")
    os.makedirs(rundir)
    vk = os.path.join(tmp, f"vk{tag}.bin")
    with open(vk, "wb") as f:
        f.write(POD_KEY)
    rc = tip_engine.live_run(a, FakeApi(events, price=0.69), FakeRunner(pod, events), rundir, vk, POD_PIN,
                             clock=lambda: t[0], sleep=sleep, workdir=pod)
    return rc, rundir, pod, events, bundles, states, blocks, t, tipf


def _ledger(rundir):
    p = os.path.join(rundir, tip_engine.tip_stage.LEDGER)
    return [json.loads(x) for x in open(p)] if os.path.isfile(p) else []


def _stop(rundir):
    p = os.path.join(rundir, tip_engine.STOP_FILE)
    return json.load(open(p)) if os.path.isfile(p) else {}


def reorg_checks(tmp):
    """9. (02.12.2026, A1's 333,219) a reorg after proving: detected against prep's states, markers and records; the
    proofs above the fork dropped (kept aside), the new branch proved from the fork, nothing checked across it; a reorg
    the run cannot follow (REORG_TOO_DEEP, below the anchor) stops it, harvested and released."""
    # the watch alone, on prep's files
    sd, bd = os.path.join(tmp, "wout"), os.path.join(tmp, "wblocks")
    os.makedirs(bd)
    for h in range(699, 704):
        _fake_state(sd, h)
    W = tip_engine.ChainWatch
    w = W(sd, bd, 700)
    ok7, _ = w.ready(700)
    check(ok7, "the watch: the first block may be proved on the anchor's state")
    for h in (700, 701, 702):
        w.hashes[h] = bhash(h)
    p = {700, 701, 702}

    def fork_of():
        try:
            return w.fork(p)
        except tip_engine.ReorgStop as e:
            return f"stop: {e}"
    check(fork_of() is None, "the watch: prep's states are the proved chain's: no reorg")
    _fake_state(sd, 702, "b")
    check(fork_of() == 701, f"⛔ the watch: state_702 replaced: a reorg at 701 ({fork_of()})")
    _fake_state(sd, 701, "b")
    check(fork_of() == 700, "⛔ the watch: 701 and 702 replaced: the fork is the highest proof whose state agrees (700)")
    _fake_state(sd, 700, "b")
    check(fork_of() == 699, "the watch: every proof replaced but the anchor kept: the fork is the anchor (prove again "
                            "from the first block)")
    _fake_state(sd, 699, "b")
    got = fork_of()
    check(isinstance(got, str) and "anchor" in got, f"⛔ the watch: the anchor replaced too: STOP, never a guess ({got})")
    for h in range(699, 704):
        _fake_state(sd, h)
    os.remove(os.path.join(sd, "state_702.json"))
    check(fork_of() is None and not w.ready(703)[0], "the watch: a state moved away (prep mid-rewind) is no verdict, "
                                                     "and nothing is proved on it")
    _fake_state(sd, 702)
    with open(os.path.join(bd, "REORG"), "w") as f:
        json.dump({"fork": 701, "class": "manual"}, f)
    check(fork_of() == 701 and not w.ready(703)[0], "⛔ the watch: the fetcher's REORG marker is the fork before prep "
                                                    "moves a file, and nothing is proved while it is there")
    w.drop(701, p)
    p.discard(702)
    os.remove(os.path.join(bd, "REORG"))
    check(not w.ready(702)[0], "⛔ the watch: a dropped block whose state is still the orphaned branch's is not proved")
    _fake_state(sd, 702, "b")
    check(w.ready(702) == (True, bhash(702, "b")), "the watch: the new branch's block is proved once prep has it")
    os.makedirs(os.path.join(sd, "reorg", "records"))
    w2 = W(sd, bd, 700)
    for h in (700, 701, 702):
        w2.hashes[h] = bhash(h, "b" if h == 702 else "a")
    with open(os.path.join(sd, "reorg", "records", "1.json"), "w") as f:
        json.dump({"epoch": 1, "fork": 700}, f)
    try:
        f2 = w2.fork({700, 701, 702})
    except tip_engine.ReorgStop as e:
        f2 = str(e)
    check(f2 == 700, f"the watch: a rewind record written during the run is a fork too ({f2})")
    with open(os.path.join(bd, "REORG_TOO_DEEP"), "w") as f:
        json.dump({"why": "no agreement within J", "fork": None}, f)
    try:
        w2.fork({700})
        stopped = False
    except tip_engine.ReorgStop as e:
        stopped = "REORG_TOO_DEEP" in str(e)
    check(stopped, "⛔ the watch: REORG_TOO_DEEP (beyond prep's undo window) is a stop")

    # a whole run: 700..702 proved; then a reorg at 701 (the fetcher's marker, prep's rewind 10 minutes later, the new
    # 702 and 703); then, while the new 703 is proved, another at 702 that completes between two looks (no marker)
    ph = {"n": 0}
    box = {}

    def hook(now):
        pod, bundles, states, blocks, tipf = box["pod"], box["bundles"], box["states"], box["blocks"], box["tipf"]
        if ph["n"] == 0 and os.path.isfile(os.path.join(tmp, "runG", "chain_702.bin")):      # 702 proved and checked
            with open(os.path.join(blocks, "REORG"), "w") as f:
                json.dump({"fork": 701, "class": "manual", "orphaned": [[702, bhash(702)]]}, f)
            ph.update(n=1, at=now)
        elif ph["n"] == 1 and now >= ph["at"] + 600:
            od = os.path.join(states, "orphaned", "1")
            os.makedirs(od)
            shutil.move(os.path.join(states, "state_702.json"), od)
            os.makedirs(os.path.join(bundles, "orphaned", "1"))
            shutil.move(os.path.join(bundles, "leaf_702.bin"), os.path.join(bundles, "orphaned", "1"))
            os.makedirs(os.path.join(states, "reorg", "records"), exist_ok=True)
            with open(os.path.join(states, "reorg", "records", "1.json"), "w") as f:
                json.dump({"epoch": 1, "fork": 701}, f)
            _fake_bundles(bundles, (702, 703), states, branch="b", fork=701)
            os.remove(os.path.join(blocks, "REORG"))
            with open(tipf, "w") as f:
                f.write("703\n")
            ph["n"] = 2
        elif ph["n"] == 2:
            c = os.path.join(pod, "tip", "703", "chain_703.bin")
            if os.path.isfile(c) and bhash(703, "b") in open(c).read():
                _fake_bundles(bundles, (703,), states, branch="c", fork=702, base="b")       # an automatic rewind, done
                ph["n"] = 3
    # the hook needs the run's paths before the run starts: build them as _linear_run does
    box.update(pod=os.path.join(tmp, "podG"), bundles=os.path.join(tmp, "prepG", "leaves"),
               states=os.path.join(tmp, "prepG", "out"), blocks=os.path.join(tmp, "prepG", "blocks"),
               tipf=os.path.join(tmp, "prepG", "node_tip"))
    rc, rundir, pod, events, bundles, states, blocks, t, _ = _linear_run(
        tmp, "G", 700, (699, 700, 701, 702), hook, 7000.0, max_blocks=4)
    path, rows = tip_engine.summarize(rundir)
    by = {int(r["height"]): r for r in rows}
    reorgs = tip_engine.read_reorgs(rundir)
    check(rc == 0 and sorted(by) == [700, 701, 702, 703] and all(by[h].get("verified_here") for h in by),
          f"⛔ after a reorg at 701 the run goes on: 702 and 703 of the new branch proved and checked (rc {rc}, "
          f"{sorted(by)}, stop {_stop(rundir).get('why')})")
    last = os.path.join(rundir, "chain_703.bin")
    check(os.path.isfile(last) and open(last).read().split() == ["CHAIN", "700", "703", bhash(703, "c")],
          "⛔ the run's one proof 700..703 ends on the branch prep is on (the second reorg's 703)")
    check([(r["fork"], r["dropped"]) for r in reorgs] == [(701, [702]), (702, [703])],
          f"reorgs.jsonl: fork 701 dropped 702, fork 702 dropped the 703 proved across it ({[(r['fork'], r['dropped']) for r in reorgs]})")
    led = _ledger(rundir)
    v703 = [r for r in led if r["leg"] == "verify" and r["height"] == 703]
    check(len(v703) == 1 and v703[0]["ok"], f"⛔ the 703 proved across the fork is never checked or counted ({len(v703)} checks)")
    check(os.path.isfile(os.path.join(pod, "orphaned", "1", "702", "chain_702.bin"))
          and os.path.isfile(os.path.join(rundir, "orphaned", "1", "chain_702.bin")),
          "the orphaned proof is kept (on the pod for the harvest, and here), not overwritten")
    check("harvest" in events and events.index("harvest") < events.index("terminate"), "harvested before the release")

    # a reorg beyond prep's undo window: stop, harvest, release, say so
    ph2 = {"done": False}
    rcd, rundird, _, eventsd, *_ = _linear_run(
        tmp, "D", 800, (799, 800, 801, 802),
        lambda now: (ph2["done"] or not os.path.isfile(os.path.join(tmp, "podD", "tip", "801", "chain_801.bin"))
                     or _too_deep(os.path.join(tmp, "prepD", "blocks"), ph2)), 8000.0, max_blocks=3)
    st = _stop(rundird)
    _, rowsd = tip_engine.summarize(rundird)
    check(rcd == 4 and st.get("kind") == "reorg-too-deep" and "REORG_TOO_DEEP" in st.get("why", "")
          and sorted(int(r["height"]) for r in rowsd) == [800],
          f"⛔ REORG_TOO_DEEP while 801 is proved: the run stops (exit 4) and says why; 801 is not checked or counted, "
          f"nothing after it is proved ({rcd}, {st.get('kind')}, {sorted(int(r['height']) for r in rowsd)})")
    check("harvest" in eventsd and "terminate" in eventsd and eventsd.index("harvest") < eventsd.index("terminate"),
          "⛔ and the pod is harvested, then released")


def _too_deep(blocks, ph):
    with open(os.path.join(blocks, "REORG_TOO_DEEP"), "w") as f:
        json.dump({"why": "no agreement with prep's states within J", "fork": None}, f)
    ph["done"] = True


def stall_checks(tmp):
    """10. (02.12.2026, A1's ~9.9 h idle) a stalled prep: the node past the next height and no bundle for longer than
    the input timeout ends the run, harvested and released; waiting for a block the node does not have is not a stall."""
    sv = tip_engine.stall_verdict
    check(sv(44 * 60, 44 * 60) is None and sv(45 * 60, 45 * 60) is not None,
          "the input timeout: 45 min of one stall, by default")
    check(sv(10 * 60, 120 * 60) is not None and sv(10 * 60, 100 * 60) is None,
          "the idle budget: 120 min of stalls over the run, by default")
    box = {}

    def hook(now):
        if now >= box["t0"] + 2 * 3600 and not box.get("moved"):
            with open(os.path.join(tmp, "prepS", "node_tip"), "w") as f:
                f.write("902\n")                     # the node has 902; prep never cuts its bundle (prep stopped)
            box.update(moved=True, at=now)
    box["t0"] = 9000.0
    rc, rundir, pod, events, *_rest = _linear_run(tmp, "S", 900, (899, 900, 901), hook, 9000.0, max_blocks=50,
                                                  minutes=240, step=60.0)
    t = _rest[3]
    st = _stop(rundir)
    _, rows = tip_engine.summarize(rundir)
    check(sorted(int(r["height"]) for r in rows) == [900, 901] and all(r.get("verified_here") for r in rows),
          "the blocks prep gave were proved and checked")
    check(box.get("moved") is True, "⛔ two hours with no new block on the node is the tip run's wait, not a stall")
    end = t[0] - box.get("at", 0)
    check(st.get("kind") == "stall" and 45 * 60 <= end <= 50 * 60,
          f"⛔ the node at 902 and no bundle for 45 min: the run stops ({st.get('kind')}, {end / 60:.0f} min after the "
          "node moved; the deadline was 240 min)")
    check("no input for" in st.get("why", ""), f"stop.json says why ({st.get('why', '')[:90]})")
    check("harvest" in events and "terminate" in events and events.index("harvest") < events.index("terminate"),
          "⛔ the stalled run harvests what it proved, then releases the pod")
    check(rc == 0, "a stall is not a failed block: every proof the run made passed")


if __name__ == "__main__":
    raise SystemExit(main())
