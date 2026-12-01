#!/usr/bin/env python3
"""The era benchmark on ONE GPU card: one RunPod pod of that card proves every block of an era bundle, in the bundle's
fixed order, at the engine's defaults; the evidence is harvested, the pod released, every proof verified HERE under the
pinned key. (engine/results/era_benchmark/PLAN.md; README.md beside this file.)

    run_card.py plan [--cards "id|id|..."] [--bundle B] [--blocks N]   # what it would rent + an ESTIMATE; spends nothing
    run_card.py run --card "<RunPod type id>" --bundle B --budget-usd X --minutes M --release vX.Y.Z --live
    run_card.py run --card ... --engine-bin <CUDA hzengine> --keys <keys dir> --verifier <CPU hzengine> --live
    run_card.py selftest                                                 # the decisions, with fakes, no network

What it keeps from the runners before it (coordinator/tip_engine.py, engine/scripts/gpu_block.sh), each for a reason
that cost money once:
  * ⛔ AN UNKNOWN PRICE IS NOT A FREE POD: no catalogue price, no rental; a pod that reports no price after it is made
    is released at once (fold_rent.seconds_for_budget gives 0 seconds).
  * ⛔ A HARD BUDGET AND A DEADLINE: the run stops at the shorter of --minutes and the budget at the pod's own price
    (with fold_rent's margin for the teardown), whatever the blocks are doing.
  * ⛔ HARVEST BEFORE RELEASE, WITH RETRIES AND A SHA CHECK: each block's results are fetched as it finishes, and
    everything again in the teardown before the pod is released.
  * ⛔ RELEASE BY THE RUN'S UNIQUE NAME PREFIX, IN A FINALLY (sponsor_bot.release_until_clean): a pod whose create
    answer was lost is released too; "not confirmed gone" is said loudly, because such a pod keeps billing.
  * ⛔ A SIGNAL IS A TEARDOWN: SIGTERM / SIGINT / SIGHUP / SIGUSR1 / SIGUSR2 raise into the finally, and a second
    signal during the teardown is logged, not obeyed, so it cannot cut the release short.
  * ⛔ THE PROOF IS CHECKED HERE under the pinned key (the key file's SHA-256: an image id does not bind the verifying
    key), not only on the pod.
"""
import argparse
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import tarfile
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
COORD = os.path.normpath(os.path.join(HERE, "..", "..", "..", "coordinator"))
sys.path.insert(0, COORD)

import fold_rent                        # noqa: E402  (seconds_for_budget: the one budget rule)
import sponsor_bot as sb                # noqa: E402  (RunPod client, Pod, release_until_clean)
import tip_engine                       # noqa: E402  (run_prefix, kill_script, TeardownSignal)
import tip_session                      # noqa: E402  (protected pods)

PREFIX = "hz-era-"
DISK_GB = 80                # binaries (~0.3 GB), keys, the bundle (a few GB at most), proofs
POLL_S = 20
SSH_WAIT_S = 600
BOOT_TIMEOUT_S = 1800       # downloads + the CUDA runtime + the warm-up block
LOST_S = 600                # unreachable this long: the pod is given up (gpu_block.sh's POD_LOST)
HARVEST_TRIES = 4
BLOCK_FETCH_TRIES = 2
BOOT_MARKERS = ("SHA_OK", "KEYS_OK", "CUDART_OK", "BUNDLE_OK", "GPU_OK")
RELEASE_FILES = ("hazync-engine-x86_64-linux-gnu-cuda", "hazync-keys-core.tar.gz")
KEY_FILES = ("agg.vk", "baseline.json", "guest.vmexe", "image.json", "openvm.toml", "sdk.pk")

# The user's card list (30.11.2026), with each card's CUDA compute capability (NVIDIA's published values): a prover
# binary built without that architecture (and without PTX it can JIT) cannot run on the card.
CARDS = {
    "NVIDIA RTX PRO 6000 Blackwell Workstation Edition": "12.0",
    "NVIDIA RTX PRO 6000 Blackwell Server Edition": "12.0",
    "NVIDIA H200": "9.0",
    "NVIDIA H100 80GB HBM3": "9.0",
    "NVIDIA A100-SXM4-80GB": "8.0",
    "NVIDIA GeForce RTX 5090": "12.0",
    "NVIDIA L40S": "8.9",
    "NVIDIA GeForce RTX 4090": "8.9",
    "NVIDIA RTX A6000": "8.6",
    "NVIDIA A40": "8.6",
}

# MEASURED, one card, block 976,379 at the engine's defaults (or its best setting), with the source. Only these feed
# the plan's estimate, and the estimate is labelled one.
MEASURED_976379 = {
    "NVIDIA RTX A6000": (183.0, 0.69, "engine/results/gpu_a6000_tuning (24.11.2026): 5 cost-sized chunks, 3 provers"),
    "NVIDIA A40": (160.0, 0.59, "engine/results/gpu_blackwell_hz24 (25.11.2026): 1x A40, whole trie; price "
                                "gpu_a40_block976379 (24.11.2026)"),
    "NVIDIA RTX PRO 6000 Blackwell Server Edition": (65.0, 1.69, "engine/results/gpu_blackwell_hz24 (25.11.2026): 1x "
                                                     "PRO 6000; price tip_engine MEASURED, $6.76/hr for 4 (26.11.2026)"),
}
# 364,292 (the largest legacy transaction) against 976,379 on ONE PRO 6000, same keys: 201 s / 65 s
# (gpu_blackwell_364292, gpu_blackwell_hz24, 25.11.2026). The plan prices each "heaviest" pick at this ratio.
HEAVY_RATIO = 201.0 / 65.0
OVERHEAD_S = 15 * 60        # pod setup measured 8-15 min (gpu_block.sh, a source build); upload + boot not yet measured

_CONTROL = set()            # selftest controls: each breaks one decision, and its checks must then fail


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


class Refused(SystemExit):
    """A refusal before or after the rental: nothing more is spent (the finally still releases)."""


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def image_id(keys_dir):
    """sha256(exe || vm) of keys/image.json: the engine image id (prover/host engine_backend.rs image_id_words)."""
    with open(os.path.join(keys_dir, "image.json")) as f:
        j = json.load(f)
    return hashlib.sha256(bytes.fromhex(j["exe"]) + bytes.fromhex(j["vm"])).hexdigest()


# ---------- the bundle ----------

def read_bundle(path):
    """(blocks [dict per blocks.tsv row], manifest dict, sha256) of an era bundle from make_inputs.sh, read safely."""
    blocks, manifest = [], {}
    with tarfile.open(path, "r:gz") as tf:
        for name in ("blocks.tsv", "MANIFEST"):
            m = tf.getmember(name)
            if not m.isreg():
                raise Refused(f"run_card: {name} in {path} is not a regular file")
            text = tf.extractfile(m).read().decode()
            if name == "blocks.tsv":
                rows = [ln.split("\t") for ln in text.splitlines() if ln.strip()]
                blocks = [dict(zip(rows[0], r)) for r in rows[1:]]
            else:
                for ln in text.splitlines():
                    k, _, v = ln.partition(" ")
                    manifest.setdefault(k, v)
        for m in tf.getmembers():
            if m.name.startswith("/") or ".." in m.name.split("/") or not (m.isreg() or m.isdir()):
                raise Refused(f"run_card: {path} holds an unsafe member {m.name!r}")
    if not blocks:
        raise Refused(f"run_card: {path} has no blocks")
    return blocks, manifest, sha256_file(path)


# ---------- the prover's source: a signed release, or a local build ----------

class Source:
    """What the pod runs and what HERE verifies with. Everything is checked before a cent is spent."""

    def __init__(self, kind, pin, image, keys_dir, verifier, upload=(), want=None, tag=None, hz_sha=None,
                 cuda_arch=None):
        self.kind, self.pin, self.image, self.keys_dir, self.verifier = kind, pin, image, keys_dir, verifier
        self.upload, self.want, self.tag, self.hz_sha, self.cuda_arch = list(upload), want, tag, hz_sha, cuda_arch

    def boot_args(self, bundle_sha):
        return [self.tag if self.kind == "release" else "local", self.pin, bundle_sha] + \
            ([self.hz_sha] if self.kind == "local" else [])


def _arch_of(build_txt):
    m = re.search(r"^cuda_arch ([0-9,]+)", build_txt or "", re.M)
    return m.group(1).split(",") if m else None


def local_source(engine_bin, keys, verifier, rundir, vk_pin=None, build_txt=None, run=subprocess.run):
    """A local CUDA hzengine (e.g. reproduce/hzengine-release.sh's) + an image keys dir. The pin is the keys dir's vk.bin
    (written with `verifier key` when the dir has none); --vk-pin must agree when given."""
    for f in KEY_FILES:
        if not os.path.isfile(os.path.join(keys, f)):
            raise Refused(f"run_card: {keys} has no {f}")
    if not (os.path.isfile(engine_bin) and os.access(engine_bin, os.X_OK)):
        raise Refused(f"run_card: {engine_bin} is not an executable hzengine")
    if not (verifier and os.path.isfile(verifier) and os.access(verifier, os.X_OK)):
        raise Refused("run_card: --verifier (a local hzengine, the CPU build is fine) is needed to check the proofs here")
    stage = os.path.join(rundir, "keys")
    os.makedirs(stage, exist_ok=True)
    for f in KEY_FILES + ("vk.bin",):
        src = os.path.join(keys, f)
        if os.path.isfile(src):
            with open(src, "rb") as a, open(os.path.join(stage, f), "wb") as b:
                b.write(a.read())
    vk = os.path.join(stage, "vk.bin")
    r = run([verifier, "key", "--dir", stage, "--out", vk + ".derived"], capture_output=True, text=True, timeout=600)
    m = re.search(r"^key_pin ([0-9a-f]{64})", r.stdout or "", re.M)
    if r.returncode != 0 or not m:
        raise Refused(f"run_card: `hzengine key` could not derive the key file from {keys}: {(r.stderr or '')[-200:]}")
    if not os.path.isfile(vk):
        os.replace(vk + ".derived", vk)
    elif sha256_file(vk) != m.group(1):
        raise Refused(f"run_card: {keys}/vk.bin is not the key its agg.vk and baseline.json give")
    pin = sha256_file(vk)
    if vk_pin and vk_pin.lower() != pin:
        raise Refused(f"run_card: the keys' pin is {pin[:16]}..., --vk-pin says {vk_pin[:16]}...")
    with tarfile.open(os.path.join(rundir, "keys.tgz"), "w:gz") as tf:
        for f in KEY_FILES + ("vk.bin",):
            tf.add(os.path.join(stage, f), arcname=f)
    arch = None
    if build_txt and os.path.isfile(build_txt):
        with open(build_txt) as f:
            arch = _arch_of(f.read())
    return Source("local", pin, image_id(stage), stage, verifier, upload=[engine_bin, os.path.join(rundir, "keys.tgz")],
                  hz_sha=sha256_file(engine_bin), cuda_arch=arch)


def release_source(tag, rundir, gnupghome, verifier=None, fetch=None, gpg=None):
    """A signed release: SHA256SUMS.txt verified with gpg (GNUPGHOME), the key tarball and the CPU hzengine downloaded
    HERE and checked against it; the pod fetches the CUDA hzengine and the keys itself and checks them against want.txt."""
    if not re.fullmatch(r"v\d+\.\d+\.\d+(-rc\d+)?", tag or ""):
        raise Refused(f"run_card: {tag!r} is not a release tag")
    base = f"https://github.com/hazync/hazync/releases/download/{tag}/"
    fetch = fetch or (lambda name, dest: urllib.request.urlretrieve(base + name, dest))
    for f in ("SHA256SUMS.txt", "SHA256SUMS.txt.asc"):
        fetch(f, os.path.join(rundir, f))
    gpg = gpg or (lambda: subprocess.run(["gpg", "--batch", "--verify", "SHA256SUMS.txt.asc", "SHA256SUMS.txt"],
                                         cwd=rundir, capture_output=True, text=True,
                                         env=dict(os.environ, GNUPGHOME=gnupghome)))
    v = gpg()
    if "Good signature" not in (v.stdout or "") + (v.stderr or ""):
        raise Refused(f"run_card: the {tag} manifest's signature is not good (GNUPGHOME={gnupghome})")
    sums = {}
    with open(os.path.join(rundir, "SHA256SUMS.txt")) as f:
        for ln in f:
            p = ln.split()
            if len(p) == 2 and re.fullmatch(r"[0-9a-f]{64}", p[0]):
                sums[p[1].lstrip("*")] = p[0]
    missing = [n for n in RELEASE_FILES + ("hazync-engine-x86_64-linux-gnu",) if n not in sums]
    if missing:
        raise Refused(f"run_card: the {tag} manifest does not list {', '.join(missing)}")
    with open(os.path.join(rundir, "want.txt"), "w") as f:
        f.write("".join(f"{sums[n]}  {n}\n" for n in RELEASE_FILES))
    got = {}
    for n in ("hazync-keys-core.tar.gz", "hazync-engine-x86_64-linux-gnu", "hazync-engine-build.txt"):
        if n not in sums or (n == "hazync-engine-x86_64-linux-gnu" and verifier):
            continue
        dest = os.path.join(rundir, n)
        fetch(n, dest)
        if sha256_file(dest) != sums[n]:
            raise Refused(f"run_card: {n} does not match the signed manifest")
        got[n] = dest
    keys = os.path.join(rundir, "keys")
    os.makedirs(keys, exist_ok=True)
    with tarfile.open(got["hazync-keys-core.tar.gz"], "r:gz") as tf:
        for m in tf.getmembers():
            if m.name not in KEY_FILES + ("vk.bin",) or not m.isreg():
                raise Refused(f"run_card: the key tarball holds an unexpected member {m.name!r}")
            with open(os.path.join(keys, m.name), "wb") as out:
                out.write(tf.extractfile(m).read())
    if not os.path.isfile(os.path.join(keys, "vk.bin")):
        raise Refused("run_card: the key tarball has no vk.bin")
    if verifier is None:
        verifier = got["hazync-engine-x86_64-linux-gnu"]
        os.chmod(verifier, 0o755)
    arch = None
    if "hazync-engine-build.txt" in got:
        with open(got["hazync-engine-build.txt"]) as f:
            arch = _arch_of(f.read())
    return Source("release", sha256_file(os.path.join(keys, "vk.bin")), image_id(keys), keys, verifier,
                  upload=[os.path.join(rundir, "want.txt")], want=os.path.join(rundir, "want.txt"), tag=tag,
                  cuda_arch=arch)


def arch_ok(card, arch):
    """None when unknown; else whether the binary's architecture list covers the card's compute capability."""
    sm = CARDS.get(card)
    if not sm or not arch:
        return None
    return sm.replace(".", "") in arch


# ---------- ssh to a pod ----------

class Ssh:
    """ssh / scp with one key, host keys recorded in the run directory (fresh pods reuse addresses)."""

    def __init__(self, key, rundir):
        self.key, self.known = key, os.path.join(rundir, "known_hosts")
        with open(key + ".pub") as f:
            self.pubkey = f.read().strip()

    def _opts(self):
        return ["-F", "/dev/null", "-i", self.key, "-o", "IdentitiesOnly=yes", "-o", f"UserKnownHostsFile={self.known}",
                "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=15", "-o", "BatchMode=yes", "-o", "LogLevel=ERROR"]

    @staticmethod
    def _run(argv, timeout):
        try:
            return subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return subprocess.CompletedProcess(argv, 124, "", f"timed out after {timeout}s")

    def ssh(self, pod, cmd, timeout=60):
        ip, port = pod.ssh
        return self._run(["ssh", "-n", *self._opts(), "-p", str(port), f"root@{ip}", cmd], timeout)

    def put(self, pod, paths, dest, timeout=1800):
        ip, port = pod.ssh
        return self._run(["scp", "-q", *self._opts(), "-P", str(port), *paths, f"root@{ip}:{dest}"], timeout)

    def get(self, pod, remote, local, timeout=600):
        ip, port = pod.ssh
        return self._run(["scp", "-q", *self._opts(), "-P", str(port), f"root@{ip}:{remote}", local], timeout)


def boot_accepted(out):
    lines = {ln.strip() for ln in (out or "").splitlines()}
    return all(m in lines for m in BOOT_MARKERS)


def launch_cmd(pin, workdir="/workspace"):
    """prove_loop.sh detached on the pod (only setsid -f in the background, every stream redirected: the ssh returns)."""
    return (f"cd {workdir} && . ./engine.env && EXPECT_PIN={pin} setsid -f bash {workdir}/prove_loop.sh gpu \"$HZ\" "
            f"\"$KEYS\" {workdir}/bundle {workdir}/out >> {workdir}/run.log 2>&1 < /dev/null; exit 0")


def pack_cmd(names=None, workdir="/workspace"):
    """Pack results on the pod (one block's, or everything), print the tarball's sha256 as the last line."""
    if names:
        sel = " ".join(f"out/{n}.*" for n in names) + " out/times.tsv out/device.txt out/pins.tsv"
        tgz = "blk.tgz"
    else:
        sel = "out run.log boot.out warmup.log"
        tgz = "harvest.tgz"
    return (f"cd {workdir} && tar czf {tgz} --ignore-failed-read {sel} 2>/dev/null; "
            f"sha256sum {tgz} | cut -c1-64"), f"{workdir}/{tgz}"


def fetch(runner, pod, outdir, names=None, tries=HARVEST_TRIES, sleep=time.sleep):
    """Pack on the pod, copy here, check the sha256 against the pod's, unpack into outdir. True on success."""
    cmd, remote = pack_cmd(names)
    os.makedirs(outdir, exist_ok=True)
    dest = os.path.join(outdir, os.path.basename(remote))
    if "single_try_harvest" in _CONTROL:
        tries = 1
    for t in range(1, tries + 1):
        r = runner.ssh(pod, cmd, 300)
        want = (r.stdout or "").strip().splitlines()[-1:] if r.returncode == 0 else []
        c = runner.get(pod, remote, dest, 900)
        if c.returncode == 0 and want and os.path.isfile(dest) and sha256_file(dest) == want[0]:
            with tarfile.open(dest, "r:gz") as tf:
                safe = [m for m in tf.getmembers() if not m.name.startswith("/") and ".." not in m.name.split("/")
                        and (m.isreg() or m.isdir())]
                tf.extractall(outdir, members=safe)
            os.remove(dest)
            return True
        log(f"fetch {'blocks ' + ','.join(names) if names else 'everything'}: FAILED (try {t} of {tries})")
        if t < tries:
            sleep(10)
    return False


def parse_times(text):
    """times.tsv rows (prove_loop.sh) as dicts, keyed by name."""
    rows = [ln.split("\t") for ln in (text or "").splitlines() if ln.strip()]
    if not rows or rows[0][0] != "name":
        return {}
    return {r[0]: dict(zip(rows[0], r)) for r in rows[1:]}


# ---------- the run ----------

def catalogue_price(catalogue, card):
    """The card's listed SECURE price, before anything is rented. An unlisted id or no price is a refusal."""
    cat = {g.get("id"): g for g in catalogue or []}
    if card not in cat:
        raise Refused(f"run_card: {card!r} is not a RunPod GPU type id (a typo reads as 'no capacity'). Nothing rented.")
    price = float((cat[card].get("price") or {}).get("secure") or 0)
    if price <= 0 and "free_unknown_price" not in _CONTROL:
        raise Refused(f"run_card: no secure price listed for {card}: an unknown price is not a free pod. Nothing rented.")
    return price


def confirm_rate(api, pod_id, first, sleep):
    """The pod's own price; a provisioning pod may answer 0 at first, so ask it again (tip_engine's rule)."""
    rate = float(first or 0)
    for _ in range(6):
        if rate > 0:
            break
        sleep(10)
        rate = float((api.pod(pod_id) or {}).get("cost_per_hr") or 0)
    return rate


def budget_seconds(budget_usd, rate, minutes):
    """The run's length: the shorter of the budget at the pod's price (fold_rent's margin) and --minutes. 0 = refuse."""
    if "ignore_budget" in _CONTROL:
        return minutes * 60
    if "free_unknown_price" in _CONTROL and rate <= 0:
        return minutes * 60
    s = fold_rent.seconds_for_budget(budget_usd, rate)
    if s <= 0:
        return 0
    return s if "ignore_minutes" in _CONTROL else min(s, minutes * 60)


class _Teardown:
    """During the finally a signal is logged, not raised: a second Ctrl-C must not cut the release short."""

    SIGS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP, signal.SIGUSR1, signal.SIGUSR2)

    def __enter__(self):
        self.saved = {s: signal.getsignal(s) for s in self.SIGS}
        if "obey_signal_in_teardown" not in _CONTROL:
            for s in self.SIGS:
                signal.signal(s, lambda n, _f: log(f"signal {n} during the teardown: finishing the release first"))
        return self

    def __exit__(self, *exc):
        for s, h in self.saved.items():
            signal.signal(s, h)
        return False


def live_run(a, api, runner, src, bundle, rundir, clock=time.time, sleep=time.sleep):
    """Rent, boot, prove, harvest, release, verify here. Everything after the create call is inside the try; the
    finally harvests (retries, sha) BEFORE it releases by the run's prefix. Returns the process exit code."""
    blocks, manifest, bsha = bundle
    tip_engine.install_signal_teardown()
    prefix = tip_engine.run_prefix().replace(tip_engine.PREFIX, PREFIX)
    state = {"card": a.card, "prefix": prefix, "bundle_sha256": bsha, "image": manifest.get("image"),
             "source": src.kind, "tag": src.tag, "key_pin": src.pin, "budget_usd": a.budget_usd,
             "minutes": a.minutes, "events": []}

    def save():
        with open(os.path.join(rundir, "run.json"), "w") as f:
            json.dump(state, f, indent=1)

    def event(what):
        state["events"].append([round(clock(), 1), what])
        save()

    save()
    pod_id, pod, done, outcome = None, None, {}, "not started"
    try:
        event("create")
        info = api.deploy(prefix + "1", runner.pubkey, gpu_types=(a.card,), gpu_count=1, disk_gb=DISK_GB)
        if info is None:
            outcome = "no capacity"
            log(f"no capacity for {a.card}: nothing rented, nothing spent")
            return 3
        pod_id = info["id"]
        if tip_session.is_protected(pod_id):
            raise Refused(f"run_card: the create answered a protected pod id {pod_id}")
        pod = sb.Pod(info, clock())
        state.update(pod_id=pod_id, created=pod.created)
        rate = confirm_rate(api, pod_id, info.get("cost_per_hr"), sleep)
        state["usd_hr"] = rate
        run_s = budget_seconds(a.budget_usd, rate, a.minutes)
        if run_s <= 0:
            outcome = "refused: the pod reported no price"
            raise Refused("run_card: the pod reported no price; an unknown price is not a free pod")
        deadline = pod.created + run_s
        state["deadline"] = deadline
        event(f"rented {pod_id} at ${rate}/hr: {run_s // 60} min")
        log(f"pod {pod_id} ({a.card}) at ${rate}/hr: stops by {time.strftime('%H:%M', time.localtime(deadline))} "
            f"({run_s // 60} min)")
        while pod.ssh is None and clock() < min(deadline, pod.created + SSH_WAIT_S):
            pod.ssh = api.ssh_of(pod_id)
            if pod.ssh is None:
                sleep(10)
        if pod.ssh is None:
            outcome = "no ssh"
            raise Refused("run_card: the pod published no ssh port in time")
        event("ssh")
        files = [os.path.join(HERE, "pod_boot.sh"), os.path.join(HERE, "prove_loop.sh"), a.bundle] + src.upload
        up = runner.put(pod, files, "/workspace/", timeout=max(60, min(1800, int(deadline - clock()))))
        if up.returncode != 0:
            outcome = "upload failed"
            raise Refused(f"run_card: upload failed: {(up.stderr or '')[-200:]}")
        mv = "cd /workspace && mv -f " + os.path.basename(a.bundle) + " bundle.tgz 2>/dev/null; " + \
             ("mv -f " + os.path.basename(src.upload[0]) + " hzengine; " if src.kind == "local" else "") + "true"
        runner.ssh(pod, mv)
        event("uploaded")
        b = runner.ssh(pod, "cd /workspace && bash pod_boot.sh " + " ".join(src.boot_args(bsha)) + " 2>&1 | tee boot.out",
                       min(BOOT_TIMEOUT_S, max(60, int(deadline - clock()))))
        state["boot"] = (b.stdout or "")[-600:]
        if not boot_accepted(b.stdout):
            outcome = "boot refused"
            raise Refused(f"run_card: boot not accepted: {' '.join((b.stdout or '').split())[-300:]}")
        event("booted")
        if runner.ssh(pod, launch_cmd(src.pin)).returncode != 0:
            outcome = "launch failed"
            raise Refused("run_card: could not start the prove loop")
        event("proving")
        names = [r["name"] for r in blocks]
        last_ok, outcome = clock(), "deadline"
        while clock() < deadline:
            sleep(POLL_S)
            # `; true`: a shell answer is rc 0 whether or not RUN_DONE exists yet; only ssh failing (255) is unreachable
            r = runner.ssh(pod, "cat /workspace/out/times.tsv 2>/dev/null; test -f /workspace/out/RUN_DONE && "
                                "echo __RUN_DONE__; true", 30)
            if r.returncode != 0:
                if clock() - last_ok > LOST_S:
                    outcome = "pod lost"
                    log(f"POD_LOST: unreachable for {LOST_S // 60} min")
                    break
                continue
            last_ok = clock()
            rows = parse_times(r.stdout.replace("__RUN_DONE__", ""))
            new = [n for n in names if n in rows and n not in done]
            for n in new:
                done[n] = rows[n]
                log(f"block {n}: rc={rows[n]['rc']} {rows[n]['wall_s']} s (leaves {rows[n]['leaves_s']} + aggregate "
                    f"{rows[n]['aggregate_s']}), peak {rows[n]['peak_mib']} MiB")
            if new and deadline - clock() > 600:
                fetch(runner, pod, os.path.join(rundir, "pod"), names=new, tries=BLOCK_FETCH_TRIES, sleep=sleep)
            if "__RUN_DONE__" in r.stdout:
                outcome = "all blocks done"
                break
        event(outcome)
        return 0
    except tip_engine.TeardownSignal as e:
        outcome = f"stopped by {e}"
        log(f"{outcome}: tearing down")
        return 130
    except Refused as e:
        log(str(e))
        return 2
    finally:
        with _Teardown():
            if "release_before_harvest" in _CONTROL:
                _release(api, pod_id, prefix, sleep, state, clock)
            if pod is not None and pod.ssh is not None and "skip_harvest" not in _CONTROL:
                try:
                    runner.ssh(pod, tip_engine.kill_script(True), 60)
                except Exception as e:                                  # noqa: BLE001
                    log(f"could not stop the provers: {e}")
                try:
                    ok = fetch(runner, pod, os.path.join(rundir, "pod"), sleep=sleep)
                    state["harvest"] = "ok" if ok else "FAILED"
                    event("harvested" if ok else "HARVEST FAILED")
                    if not ok:
                        log("⛔ HARVEST FAILED on every try: what was fetched block by block is kept")
                except Exception as e:                                  # noqa: BLE001
                    log(f"⛔ harvest raised: {e}")
            if "skip_release" not in _CONTROL and "release_before_harvest" not in _CONTROL:
                _release(api, pod_id, prefix, sleep, state, clock)
            state["outcome"] = outcome
            save()


def _release(api, pod_id, prefix, sleep, state, clock=time.time):
    try:
        gone, left, clean = sb.release_until_clean(api, [pod_id] if pod_id else [],
                                                   match=lambda n: n.startswith(prefix),
                                                   skip=tip_session.is_protected, sleep=sleep)
        state["released"] = clock()
        if state.get("created") and state.get("usd_hr"):
            state["usd_spent_est"] = round(state["usd_hr"] * (state["released"] - state["created"]) / 3600, 4)
        if left or not clean:
            state["release"] = f"NOT CONFIRMED GONE: {left or prefix}"
            log(f"⛔⛔ NOT CONFIRMED GONE: {left or prefix + '*'} -- TERMINATE BY HAND")
        else:
            state["release"] = f"released {gone}"
            log(f"released {gone or 'nothing (no pod was listed)'}; account clean of {prefix}*")
    except Exception as e:                                              # noqa: BLE001
        state["release"] = f"ERROR {e}"
        log(f"⛔⛔ could not release {prefix}*: {e} -- CHECK RUNPOD BY HAND")


def verify_here(src, outdir, names, run=subprocess.run):
    """Each harvested <name>.hze verified with the local hzengine under the keys whose key file IS the pin: the keys'
    derived key file must hash to the pin first, else nothing is called verified."""
    out = {}
    k = run([src.verifier, "key", "--dir", src.keys_dir, "--out", os.path.join(outdir, "vk.check")],
            capture_output=True, text=True, timeout=600)
    m = re.search(r"^key_pin ([0-9a-f]{64})", k.stdout or "", re.M)
    if k.returncode != 0 or not m or m.group(1) != src.pin:
        return {n: "key not the pin" for n in names}
    for n in names:
        p = os.path.join(outdir, f"{n}.hze")
        if not os.path.isfile(p):
            out[n] = "no proof"
            continue
        r = run([src.verifier, "verify", "--dir", src.keys_dir, "--proof", p], capture_output=True, text=True,
                timeout=900)
        out[n] = "ok" if r.returncode == 0 and "verify: OK" in (r.stdout or "") + (r.stderr or "") else "FAILED"
    return out


RESULT_COLS = ("name", "height", "group", "rc", "pod_verify", "here_verify", "wall_s", "leaves_s", "aggregate_s",
               "chunks", "inputs", "chunk_engine_cost", "aggregate_exec_cycles", "peak_mib", "util_pct", "usd_block",
               "card", "driver", "cuda", "usd_hr")


def write_results(rundir, blocks, rows, verified, device, rate):
    """results.tsv: one line per block of the bundle (a block not reached says so)."""
    path = os.path.join(rundir, "results.tsv")
    with open(path, "w") as f:
        f.write("\t".join(RESULT_COLS) + "\n")
        for b in blocks:
            r = rows.get(b["name"], {})
            wall = r.get("wall_s") or ""
            usd = f"{rate * float(wall) / 3600:.5f}" if wall and rate and r.get("rc") == "0" else ""
            vals = {"name": b["name"], "height": b.get("height", ""), "group": b.get("group", ""),
                    "rc": r.get("rc", "not reached"), "pod_verify": r.get("verify", ""),
                    "here_verify": verified.get(b["name"], ""), "wall_s": wall, "leaves_s": r.get("leaves_s", ""),
                    "aggregate_s": r.get("aggregate_s", ""), "chunks": b.get("chunks", ""),
                    "inputs": b.get("inputs", ""), "chunk_engine_cost": b.get("chunk_engine_cost", ""),
                    "aggregate_exec_cycles": b.get("aggregate_exec_cycles", ""), "peak_mib": r.get("peak_mib", ""),
                    "util_pct": r.get("util_pct", ""), "usd_block": usd, "card": device.get("card", ""),
                    "driver": device.get("driver", ""), "cuda": device.get("cuda", ""), "usd_hr": rate or ""}
            f.write("\t".join(str(vals[c]) for c in RESULT_COLS) + "\n")
    return path


def read_device(path):
    """device.txt from prove_loop.sh (gpu): card, driver, memory, compute capability; CUDA version."""
    d = {}
    try:
        with open(path) as f:
            lines = f.read().splitlines()
    except OSError:
        return d
    if lines and "," in lines[0]:
        p = [x.strip() for x in lines[0].split(",")]
        d.update(card=p[0], driver=p[1] if len(p) > 1 else "", memory=p[2] if len(p) > 2 else "",
                 compute_cap=p[3] if len(p) > 3 else "")
    for ln in lines:
        if ln.startswith("cuda_driver_api "):
            d["cuda"] = ln.split(" ", 1)[1]
    return d


# ---------- plan ----------

def estimate(card, n_blocks, n_heavy):
    """(seconds, basis) for the bundle on one card: ⚠ AN ESTIMATE from the measured 976,379 times."""
    if card in MEASURED_976379:
        t, _, src = MEASURED_976379[card]
        basis = f"976,379 measured {t:.0f} s ({src})"
    else:
        t = max(v[0] for v in MEASURED_976379.values())
        basis = f"no measurement on this card: priced as the slowest measured card (A6000, {t:.0f} s)"
    return OVERHEAD_S + (n_blocks - n_heavy) * t + n_heavy * t * HEAVY_RATIO, basis


def cmd_plan(a, api=None):
    n, n_heavy, src = a.blocks, a.heavy, "assumed (no --bundle)"
    if a.bundle:
        blocks, manifest, bsha = read_bundle(a.bundle)
        n, n_heavy = len(blocks), sum(1 for b in blocks if b.get("group") == "heaviest")
        src = f"{a.bundle} (sha256 {bsha[:16]}, image {manifest.get('image', '?')[:16]})"
    cards = [c.strip() for c in a.cards.split("|") if c.strip()]
    print("run_card PLAN -- nothing is rented and nothing is spent (the catalogue is read, GET only)")
    print(f"  blocks          {n} ({n_heavy} of them 'heaviest'), {src}")
    print("  per card        ONE pod, 1 GPU, SECURE cloud, the bundle's blocks in its order, then harvest + release")
    cat = {}
    if api is not None:
        try:
            cat = {g["id"]: g for g in api.gpu_catalog(stock=True)}
        except Exception as e:                                          # noqa: BLE001
            print(f"  ⚠ the catalogue could not be read ({e}): every card counts as price unknown (refused)")
    print("  ⚠ ESTIMATE, not a measurement: 15 min pod overhead + every block at its card's MEASURED 976,379 time, the "
          f"'heaviest' at {HEAVY_RATIO:.1f}x (364,292 / 976,379 on one PRO 6000). Most blocks are lighter than 976,379,")
    print("    so it is meant as an upper side; the cap is what bounds the spend.")
    print(f"  {'card':<52} {'sm':>4} {'$/hr':>6} {'stock':>6} {'est. h':>6} {'est. $':>7} {'cap $':>6}  basis")
    total = 0.0
    for c in cards:
        g = cat.get(c)
        price = float(((g or {}).get("price") or {}).get("secure") or 0)
        stock = (g or {}).get("availability") or ("?" if g else ("offline" if not cat else "NOT LISTED"))
        s, basis = estimate(c, n, n_heavy)
        arch = arch_ok(c, a.cuda_arch.split(",") if a.cuda_arch else None)
        warn = "" if arch is not False else f"  ⛔ the binary's cuda_arch has no sm_{CARDS[c].replace('.', '')}"
        if not price:
            print(f"  {c:<52} {CARDS.get(c, '?'):>4} {'?':>6} {stock:>6} {s / 3600:>6.1f} {'-':>7} {'-':>6}  "
                  f"PRICE UNKNOWN: refused, nothing rented{warn}")
            continue
        usd = price * s / 3600
        total += usd
        print(f"  {c:<52} {CARDS.get(c, '?'):>4} {price:>6.2f} {stock:>6} {s / 3600:>6.1f} {usd:>7.2f} "
              f"{1.5 * usd:>6.2f}  {basis}{warn}")
    print(f"  all cards with a price: ~${total:.2f} estimated; suggested caps (1.5x each) ~${1.5 * total:.2f}")
    print("  each run: --budget-usd <cap> --minutes <cap / price x 60>; the run stops at the shorter")
    return 0


# ---------- main ----------

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("plan")
    p.add_argument("--cards", default="|".join(CARDS))
    p.add_argument("--bundle")
    p.add_argument("--blocks", type=int, default=55, help="without --bundle: the plan's ~55 (36 fixed + 9 + 10)")
    p.add_argument("--heavy", type=int, default=9)
    p.add_argument("--cuda-arch", default=None, help="the binary's cuda_arch list (HZENGINE_BUILD), to check the cards")
    p.add_argument("--offline", action="store_true", help="do not read the catalogue")
    r = sub.add_parser("run")
    r.add_argument("--card", required=True, help="the RunPod GPU type id, exactly as the catalogue lists it")
    r.add_argument("--bundle", required=True)
    r.add_argument("--budget-usd", type=float, required=True)
    r.add_argument("--minutes", type=int, required=True)
    r.add_argument("--release", help="a release tag: the CUDA hzengine and keys from its signed manifest")
    r.add_argument("--engine-bin", help="a local CUDA hzengine (until a release exists)")
    r.add_argument("--engine-build", help="its HZENGINE_BUILD record (the cuda_arch list is checked against the card)")
    r.add_argument("--keys", help="the image keys dir for --engine-bin")
    r.add_argument("--vk-pin", help="assert the keys' pin (sha256 of vk.bin)")
    r.add_argument("--verifier", help="local hzengine for the checks here (release: its CPU build by default)")
    r.add_argument("--gnupghome", default=os.environ.get("GNUPGHOME", os.path.expanduser("~/.gnupg")))
    r.add_argument("--ssh-key", default=os.path.expanduser("~/.ssh/id_ed25519"))
    r.add_argument("--runpod-key", default=os.environ.get("RUNPOD_API_KEY_FILE", os.path.expanduser("~/.runpod.key")))
    r.add_argument("--rundir")
    r.add_argument("--live", action="store_true", help="actually rent the pod (without it: the checks, then the plan)")
    sub.add_parser("selftest")
    a = ap.parse_args(argv)
    if a.cmd == "selftest":
        import test_run_card
        return test_run_card.main([])
    if a.cmd in (None, "plan"):
        if a.cmd is None:
            a = ap.parse_args(["plan"])
        api = None if a.offline else _api(os.environ.get("RUNPOD_API_KEY_FILE", os.path.expanduser("~/.runpod.key")))
        return cmd_plan(a, api)
    return cmd_run(a)


def _api(key_file):
    if not os.path.isfile(key_file):
        raise SystemExit(f"run_card: no RunPod key file at {key_file}")
    with open(key_file) as f:
        key = f.read().strip()
    if not key:
        raise SystemExit(f"run_card: the RunPod key file {key_file} is empty")
    return sb.RunPod(key)


def cmd_run(a):
    if bool(a.release) == bool(a.engine_bin):
        raise SystemExit("run_card: give --release TAG or --engine-bin (with --keys and --verifier)")
    if a.budget_usd <= 0 or a.minutes <= 0:
        raise SystemExit("run_card: --budget-usd and --minutes must be positive")
    rundir = a.rundir or os.path.join(os.getcwd(), "era-" + re.sub(r"[^A-Za-z0-9]+", "-", a.card).strip("-") + "-"
                                      + time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(rundir, exist_ok=False)
    bundle = read_bundle(a.bundle)
    blocks, manifest, bsha = bundle
    if a.release:
        src = release_source(a.release, rundir, a.gnupghome, verifier=a.verifier)
    else:
        if not a.keys:
            raise SystemExit("run_card: --engine-bin needs --keys")
        src = local_source(a.engine_bin, a.keys, a.verifier, rundir, vk_pin=a.vk_pin, build_txt=a.engine_build)
    if manifest.get("image") != src.image:
        raise Refused(f"run_card: the bundle was made under image {manifest.get('image', '?')[:16]}..., the prover's "
                      f"keys are {src.image[:16]}...: prove-block would refuse the journals. Nothing rented.")
    if arch_ok(a.card, src.cuda_arch) is False:
        raise Refused(f"run_card: the binary's cuda_arch {','.join(src.cuda_arch)} has no sm for {a.card} "
                      f"({CARDS[a.card]}). Nothing rented.")
    if not (os.path.isfile(a.ssh_key) and os.path.isfile(a.ssh_key + ".pub")):
        raise SystemExit(f"run_card: the ssh key {a.ssh_key} or its .pub is missing")
    api = _api(a.runpod_key)
    price = catalogue_price(api.gpu_catalog(), a.card)
    log(f"checks passed: {len(blocks)} blocks, image {src.image[:16]}, key pin {src.pin[:16]}, {a.card} listed at "
        f"${price}/hr; the run stops by {min(a.minutes, int(fold_rent.seconds_for_budget(a.budget_usd, price) / 60))} min")
    if not a.live:
        print("run_card: dry run (no --live): nothing rented")
        return 0
    runner = Ssh(a.ssh_key, rundir)
    rc = live_run(a, api, runner, src, bundle, rundir)
    pod_out = os.path.join(rundir, "pod", "out")
    rows = {}
    try:
        with open(os.path.join(pod_out, "times.tsv")) as f:
            rows = parse_times(f.read())
    except OSError:
        pass
    verified = verify_here(src, pod_out, [n for n in rows if rows[n].get("rc") == "0"]) if rows else {}
    with open(os.path.join(rundir, "run.json")) as f:
        rate = json.load(f).get("usd_hr") or 0
    path = write_results(rundir, blocks, rows, verified, read_device(os.path.join(pod_out, "device.txt")), rate)
    good = sum(1 for n in verified if verified[n] == "ok")
    log(f"{good} of {len(blocks)} blocks proved and verified here under the pinned key; {path}")
    return rc if rc else (0 if good == len(blocks) else 1)


if __name__ == "__main__":
    raise SystemExit(main())
