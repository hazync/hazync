#!/usr/bin/env python3
"""release_gpu_gate.py: the release's REAL-GPU gate. ⚠ `run` SPENDS MONEY (about $0.40-0.80, capped).

v0.26.1 and v0.27.0 published a Linux CUDA host that segfaulted on its first GPU step: the release box has no GPU,
so every check before publishing read BYTES (ids, imports, sizes) and none of them ran a kernel. This gate runs the
EXACT staged binary (by sha256) on real cards, proves real blocks, verifies the proofs with the EXACT staged
verifiers, and writes a marker that scripts/release.sh requires before it publishes.

THE ENGINE (OpenVM) RELEASE (28.11.2026, engine/RELEASE_TOOLING.md). The staged CUDA prover is hzengine
(hazync-engine-x86_64-linux-gnu-cuda); each pod also gets the staged key tarballs (hazync-keys-<image>.tar.gz) the
gate entries name. The entries (engine/gpu-gate/GATE) are whole blocks from an engine export (`hzengine prove-block`,
then `hzengine pack` to the HZE1 file a reader verifies) and the header chain from genesis (`hzengine prove` on the
headers zAPP's stream). The laptop verifies each HZE1 file with the staged verifier for its kind (hazync-verify for a
block, hazync-zapp-headers for the header chain) under the PUBLISHED record (reproduce/engine-release.tsv: image id
and key pin), with the key read from the staged tarball and checked against that pin. Times are compared with the
measured reference for the same card where one exists (REFERENCE_S), as information: the gate fails on a wrong
answer, not on a slow one. Until Stage 4 publishes the records and the fixtures are made from the frozen image, the
gate refuses to start (no records, no fixtures): that is the intended state, not a bug.

Commands (scripts/release-gpu-gate.sh is the wrapper; docs/BUILD_AND_RELEASE.md "The real-GPU gate" is the procedure):

  run --source BOX:DIST --host-sha256 <sha>   from the MAINTAINER'S LAPTOP, at the release commit. Refuses while an
        hz-relgate-* pod is listed (--sweep-first), names other pods, checks SECURE stock; rents a pre-Blackwell card
        (A40, else A5000/A6000/L40S) and a Blackwell one (PRO 4500, else PRO 6000) in parallel; arms each pod's own
        dead-man; the release box pushes the staged prover and key tarballs; each pod proves the GATE entries;
        harvest, ALWAYS terminate, reap lost creates, sweep; the staged verifiers must accept every proof and refuse
        a tampered one. Fail-fast; caps on this run's own spend (--max-usd 2) and time (--max-min 60).
        PASS => DIST/.gpu-gate-linux-cuda.json on the release box.
  record-windows --source BOX:DIST --report gate-windows.json --receipt block_170.hze --log prove.log --zip <zip>
        After scripts/release-gpu-gate-windows.ps1 ran the STAGED zip's hzengine.exe on a real card: checks the report
        against the staged zip's hzengine.exe, the proof file and the log, refuses a proof ever used as evidence before,
        verifies it, and writes DIST/.gpu-gate-windows-cuda.json, result ATTESTED (the maintainer's word, bound).
  sweep [--terminate]                          list (and release) every hz-relgate-* pod: after ANY abnormal exit.
  check --dist DIST [--image <id>] --commit <sha>   what scripts/release.sh runs. No network.

The markers catch mistakes; they are not tamper-proof (anyone who can write dist/ can write one).

Env: RUNPOD_API_KEY_FILE (default ~/.hazync/runpod.key), read in-process by coordinator/sponsor_bot.py, never
printed. The balance read is the one GraphQL call (v2 has none); every pod call is REST v2 through sponsor_bot.
"""
import argparse
import datetime
import getpass
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(REPO, "coordinator"))
import sponsor_bot  # noqa: E402

# HAZYNC_TEST_* : scripts/test-release-gpu-gate.sh only (it runs release.sh's step 4b against its own records/fixtures)
FIXTURES = os.environ.get("HAZYNC_TEST_GPU_GATE_FIXTURES") or os.path.join(REPO, "engine", "gpu-gate")
POD_SCRIPT = os.path.join(HERE, "release-gpu-gate-pod.sh")
CUDA_ASSET = "hazync-engine-x86_64-linux-gnu-cuda"          # hzengine, CUDA (scripts/release-assets.txt)
VERIFIER_ASSET = "hazync-verify-x86_64-linux-gnu"           # the core chain verifier (swiftsync-verify)
HEADERS_VERIFIER_ASSET = "hazync-zapp-headers-x86_64-linux-gnu"
WIN_ASSET = "hazync-engine-x86_64-windows-cuda.zip"         # hzengine.exe + its CUDA runtime (engine-windows.yml)
WIN_EXE = "hzengine.exe"
# The published engine records a release ships (engine/RELEASE_TOOLING.md): "<name> <network> <image id> <key pin>".
# Written at the Stage 4 freeze; until then it does not exist and every command that needs an image refuses.
RELEASE_RECORDS = os.environ.get("HAZYNC_TEST_ENGINE_RELEASE_TSV") or os.path.join(REPO, "reproduce", "engine-release.tsv")
# The verifier asset for each kind of gate entry, and the image record whose key and id it is checked under.
KIND_VERIFIER = {"block": VERIFIER_ASSET, "headers": HEADERS_VERIFIER_ASSET}


def keys_asset(name):
    """The staged key tarball of a published image: sdk.pk agg.vk openvm.toml guest.vmexe baseline.json image.json vk.bin."""
    return f"hazync-keys-{name}.tar.gz"


# Measured references (only measured numbers; engine/results): the same work on the same card. Information only.
REFERENCE_S = {("headers", "NVIDIA RTX PRO 6000 Blackwell Workstation Edition"): 268.0,   # zapp_headers, 26.11.2026 re-run
               ("headers", "NVIDIA RTX A6000"): 722.0}                                     # zapp_headers, 27.11.2026
MARKER_LINUX = ".gpu-gate-linux-cuda.json"
MARKER_WIN = ".gpu-gate-windows-cuda.json"
SCHEMA = 1
POD_PREFIX = "hz-relgate-"
# (role, RunPod GPU type ids in preference order). Cheapest card that proves each architecture family: a
# pre-Blackwell card -- the A40 (sm_86, $0.49/hr), else an RTX A5000 / A6000 (sm_86) or an L40S (sm_89) -- and a
# Blackwell sm_120 card -- the PRO 4500 ($0.72/hr), else the PRO 6000 ($2.09/hr, the board's card and the one v0.26.1
# crashed on). Prices: docs/OPERATIONS.md 4.1 (measured 2026-09). Only types with SECURE stock are tried (in_stock).
# The engine gate (28.11.2026) puts the cards with a measured reference first (the RTX A6000, 722.0 s for the header
# chain; the RTX PRO 6000 Blackwell Workstation Edition, 268.0 s), so its times can be compared like for like; the
# cheaper cards stay as fallbacks.
CARDS = (("pre-blackwell", ("NVIDIA RTX A6000", "NVIDIA A40", "NVIDIA RTX A5000", "NVIDIA L40S")),
         ("blackwell", ("NVIDIA RTX PRO 6000 Blackwell Workstation Edition",
                        "NVIDIA RTX PRO 4500 Blackwell Server Edition",
                        "NVIDIA RTX PRO 6000 Blackwell Server Edition")))
# What a pod is assumed to cost when RunPod's answer carries no (or a zero) $/hr: the cap must never count a pod as
# free. Above the measured prices (docs/OPERATIONS.md 4.1); UNKNOWN_PRICE for a type not listed.
PRICE_CEILING = {"NVIDIA A40": 0.60, "NVIDIA RTX A5000": 0.60, "NVIDIA RTX A6000": 0.90, "NVIDIA L40S": 1.20,
                 "NVIDIA RTX PRO 4500 Blackwell Server Edition": 1.00,
                 "NVIDIA RTX PRO 6000 Blackwell Server Edition": 2.60,
                 # 26.11.2026: $1.03 for a 22-minute pod (zapp_headers), $2.81/hr including boot: ceiling above it
                 "NVIDIA RTX PRO 6000 Blackwell Workstation Edition": 3.00}
UNKNOWN_PRICE = 3.00
TERMINATE_BUDGET_S = 360     # sponsor_bot.TERMINATE_BUDGET_S: what one terminate may take after the cap fires
SPEND_MARGIN = 1.15          # on the run's own $/hr x time estimate (billing granularity, a pod's last seconds)
HARVEST_OK_S = 900           # the harvest deadline of a card that PROVED (a failed one gets harvest_abort_s)
DEADMAN_MARGIN_S = 1500      # the pod-side dead-man fires this long after the time cap: more than a harvest (900 s)
                             # plus a terminate (360 s), so it never races the laptop's own release of the pod
STOP_SIGNALS = (signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT)   # all handled like Ctrl-C: release the pods first
HISTORY = ".gpu-gate-history.txt"   # on the release box's dist/: every proof file's sha256 a marker ever recorded
LOCAL_HISTORY = os.path.expanduser("~/.hazync/gpu-gate-receipts.txt")
GRAPHQL = "https://api.runpod.io/graphql"   # gqlbal: the account balance, the one allowed GraphQL call (v2 has none)
UA = "hazync-release-gpu-gate/1 (+https://github.com/hazync/hazync)"
SSH_OPTS = ["-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR",
            "-o", "ConnectTimeout=20", "-o", "ServerAliveInterval=30", "-o", "BatchMode=yes"]
BOX_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=20"]     # the release box: its host key IS checked
# test_release_gpu_gate.py only: each turns off one of the two independent ways pods are released (per-pod
# terminate; the sweep + lost-create reaper), so the tests can show each works alone and that both off fails.
_CONTROL_NO_TERMINATE = False
_CONTROL_NO_SWEEP = False


def say(*a, **k):
    """print that cannot raise: after SIGHUP the terminal is gone and a bare print raises OSError (EIO), which used
    to kill the very thread that was about to harvest and terminate a pod."""
    try:
        print(*a, **k)
    except (OSError, ValueError):
        pass


def now_utc():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def release_records(path=None):
    """{name: (network, image id, key pin)} from reproduce/engine-release.tsv; SystemExit when there is none yet."""
    path = path or RELEASE_RECORDS
    if not os.path.isfile(path):
        raise SystemExit(f"{os.path.relpath(path, REPO)} does not exist: no engine image is published yet (Stage 4 "
                         "writes it at the freeze; engine/RELEASE_TOOLING.md). Nothing to gate.")
    out = {}
    for line in open(path):
        p = line.split()
        if not p or p[0].startswith("#"):
            continue
        if len(p) != 4 or not all(re.fullmatch(r"[0-9a-f]{64}", x) for x in p[2:]):
            raise SystemExit(f"{path}: bad line {line.strip()!r} (want <name> <network> <image id> <key pin>)")
        if p[0] in out:
            raise SystemExit(f"{path}: {p[0]} is listed twice")
        out[p[0]] = (p[1], p[2], p[3])
    if "core" not in out:
        raise SystemExit(f"{path} has no core record")
    return out


def canon_image():
    """The release's core image id (the chain proof's), from its published record."""
    return release_records()["core"][1]


def gate_blocks(fixtures=None):
    """The gate entries from GATE, after checking every fixture against SHA256SUMS. Each line:
    <label> <kind> <keys> <input> <height> <hash> <anchor|-> <want>
      kind   block (an engine export, a .tgz, proved with prove-block) | headers (the headers zAPP's stream)
      keys   the published record it proves under (reproduce/engine-release.tsv; staged as hazync-keys-<keys>.tar.gz)
      anchor the state the block's proof starts from (a base step), or - (from genesis)
      want   the verdict the staged verifier must give: DEMO (exit 2) or OK (exit 0)"""
    fixtures = fixtures or FIXTURES
    out, labels = [], set()
    gate = os.path.join(fixtures, "GATE")
    if not os.path.isfile(gate):
        raise SystemExit(f"{gate} does not exist: the engine gate's fixtures are made from the frozen image "
                         "(engine/RELEASE_TOOLING.md). Nothing to gate.")
    for line in open(gate):
        p = line.split()
        if not p or p[0].startswith("#"):
            continue
        if (len(p) != 8 or p[1] not in KIND_VERIFIER or not p[4].isdigit() or not re.fullmatch(r"[0-9a-f]{64}", p[5])
                or p[7] not in ("DEMO", "OK") or not re.fullmatch(r"[A-Za-z0-9_.-]+", p[0]) or p[0] in labels):
            raise SystemExit(f"{gate}: bad line {line.strip()!r}")
        labels.add(p[0])
        out.append({"label": p[0], "kind": p[1], "keys": p[2], "input": p[3], "height": int(p[4]), "hash": p[5],
                    "anchor": None if p[6] == "-" else p[6], "want": p[7]})
    if not out:
        raise SystemExit(f"{gate} lists no entries")
    want = {}
    for line in open(os.path.join(fixtures, "SHA256SUMS")):
        sh, n = line.split()
        want[n] = sh
    for e in out:
        for n in [e["input"]] + ([e["anchor"]] if e["anchor"] else []):
            f = os.path.join(fixtures, n)
            if not os.path.isfile(f) or want.get(n) != sha256_file(f):
                # the header chain's stream (78 MB) is not in git: made from a node by the fixtures' own script
                how = (f" (make it: {fixtures}/make-header-stream.sh)"
                       if e["kind"] == "headers" and os.path.isfile(os.path.join(fixtures, "make-header-stream.sh")) else "")
                raise SystemExit(f"fixture {n} is missing or does not match {fixtures}/SHA256SUMS{how}")
    return out


def is_blackwell(gpu_name, compute_cap=""):
    try:
        if int(str(compute_cap).split(".")[0]) >= 10:
            return True
    except ValueError:
        pass
    return bool(re.search(r"Blackwell|\bB[12]00\b|\bGB[12]00\b|RTX 50[0-9]0", gpu_name or ""))


# ---------------------------------------------------------------------------------------------------------------
# verification: the STAGED verifiers (fetched by sha256), on the maintainer's machine
#
# Both are built in the hosts' ubuntu:22.04 image (scripts/build-linux-verifier.sh) and check-dist.sh refuses any Linux
# asset needing more than glibc 2.34, so they run on a 22.04+ laptop. Each HZE1 file is checked under the PUBLISHED
# record: --image <the record's id> --vk <vk.bin from the staged key tarball> --vk-sha256 <the record's pin>; a key
# that is not the pinned one is refused by the verifier itself (read_pinned_key), before it reads the proof.

class LocalVerifier:
    def __init__(self, path):
        self.path = path

    def run(self, args, proof):
        r = subprocess.run([self.path, *args, proof], capture_output=True, text=True, timeout=600)
        return r.returncode, r.stdout, r.stderr


class KeySet:
    """A published record with its key file: (image id, pin, path of vk.bin) for one gate entry's keys name."""
    def __init__(self, name, image, pin, vk_path):
        self.name, self.image, self.pin, self.vk = name, image, pin, vk_path


def unpack_keys(tar_path, name, record, workdir):
    """Extract vk.bin and image.json from a staged key tarball and check both against the published record.
    Returns (KeySet, None) or (None, reason)."""
    import tarfile
    _net, image, pin = record
    d = os.path.join(workdir, f"keys-{name}")
    os.makedirs(d, exist_ok=True)
    try:
        with tarfile.open(tar_path) as t:
            members = {m.name.lstrip("./"): m for m in t.getmembers() if m.isfile()}
            for n in ("vk.bin", "image.json"):
                if n not in members:
                    return None, f"{os.path.basename(tar_path)} has no {n}"
                with t.extractfile(members[n]) as f, open(os.path.join(d, n), "wb") as o:
                    o.write(f.read())
    except (OSError, tarfile.TarError) as e:
        return None, f"{os.path.basename(tar_path)}: {e}"
    vk = os.path.join(d, "vk.bin")
    if sha256_file(vk) != pin:
        return None, f"{os.path.basename(tar_path)}: vk.bin is {sha256_file(vk)[:16]}..., the record pins {pin[:16]}..."
    try:
        im = json.load(open(os.path.join(d, "image.json")))
        got = hashlib.sha256(bytes.fromhex(im["exe"] + im["vm"])).hexdigest()
    except (OSError, ValueError, KeyError, TypeError) as e:
        return None, f"{os.path.basename(tar_path)}: image.json unreadable ({e})"
    if got != image:
        return None, f"{os.path.basename(tar_path)}: image.json gives {got[:8]}, the record is {image[:8]}"
    return KeySet(name, image, pin, vk), None


def verify_receipt(verifier, proof, entry, keys, fixtures=None):
    """(ok, verdict line) for one HZE1 file. DEMO entries (a block from a given anchor): exit 2, a DEMO verdict, no
    failed check, the --expect check present and passed. OK entries (the header chain from genesis): exit 0 and an OK
    verdict, which the headers CLI gives only with the tip compared (--expect)."""
    if isinstance(verifier, str):
        verifier = LocalVerifier(verifier)
    # --own-image: the record's images are this release's own builds (the gate checks the release it is about to sign);
    # until the Stage 4 freeze embeds the records in the verifiers an id named on the command line caps the verdict at
    # DEMO without it (decided 29.11.2026), and once they are embedded it changes nothing
    args = ["--image", keys.image, "--vk", keys.vk, "--vk-sha256", keys.pin, "--own-image"]
    if entry.get("anchor"):
        args += ["--anchor", os.path.join(fixtures or FIXTURES, entry["anchor"])]
    # the fixture's block AND its tip height (h:hash@h): a bare h:hash names a block, not the tip height, and is TIP
    # UNCHECKED since 29.11.2026 (engine/VERIFIER.md "The tip source grammar")
    args += ["--expect", f"{entry['height']}:{entry['hash']}@{entry['height']}"]
    try:
        rc, out, err = verifier.run(args, proof)
    except (OSError, subprocess.SubprocessError, RuntimeError) as e:
        return False, f"verifier did not run: {e}"
    lines = out.splitlines()
    verdict = next((x for x in reversed(lines) if x.startswith("SWIFTSYNC_VERIFY_")), "(no verdict)")
    if "GLIBC_" in (err or ""):
        verdict += " -- the staged verifier cannot run on this machine's glibc (it must need <= 2.34: check-dist.sh)"
    no_fail = not any(x.lstrip().startswith("[FAIL]") for x in lines)
    if entry["want"] == "DEMO":
        ok = (rc == 2 and verdict.startswith("SWIFTSYNC_VERIFY_DEMO:") and no_fail
              # the tip compared: "--expect: ..." before 28.11.2026, the tip verdict's line since (swiftsync_verify::judge_tip)
              and any(x.lstrip().startswith(("[ok] --expect", "[ok] CURRENT:", "[ok] BEHIND", "[ ok ] CURRENT:", "[ ok ] BEHIND")) for x in lines))
    else:
        # --expect <height>:<hash>@<height> names the fixture's tip as the current one: CURRENT, exit 0 (engine/VERIFIER.md
        # "Verdicts"; SWIFTSYNC_VERIFY_OK before 28.11.2026)
        ok = rc == 0 and verdict.startswith("SWIFTSYNC_VERIFY_CURRENT:") and no_fail
    return ok, f"exit {rc}: {verdict}"


def tamper_refused(verifier, proof, entry, keys, workdir, fixtures=None):
    """The control: the same proof file with one byte flipped in the middle (inside the proof, past the HZE1 header)
    must NOT verify. A verifier that accepts it is not checking anything, and the gate must not believe its other
    answers."""
    data = bytearray(open(proof, "rb").read())
    if len(data) < 64:
        return False, "proof file too small to tamper"
    data[len(data) // 2] ^= 0x01
    bad = os.path.join(workdir, f"tampered_{entry['label']}.hze")
    open(bad, "wb").write(bytes(data))
    ok, verdict = verify_receipt(verifier, bad, entry, keys, fixtures)
    return (not ok), verdict


# ---------------------------------------------------------------------------------------------------------------
# sources: where the staged files are (the release box over ssh, or a local directory)

class Source:
    def __init__(self, spec):
        self.remote = ":" in spec and not os.path.exists(spec)
        self.box, self.dist = (spec.split(":", 1) if self.remote else (None, os.path.abspath(spec)))

    def path(self, name):
        return f"{self.dist.rstrip('/')}/{name}"

    def sha256(self, name):
        if not self.remote:
            p = self.path(name)
            return sha256_file(p) if os.path.isfile(p) else None
        r = subprocess.run(["ssh", *BOX_OPTS, self.box, "sha256sum " + shlex.quote(self.path(name))],
                           capture_output=True, text=True, timeout=300)
        m = re.match(r"([0-9a-f]{64})\s", r.stdout)
        return m.group(1) if (r.returncode == 0 and m) else None

    def fetch(self, name, dest):
        if not self.remote:
            shutil.copyfile(self.path(name), dest)
        else:
            subprocess.run(["scp", "-q", *BOX_OPTS, f"{self.box}:{self.path(name)}", dest], check=True, timeout=1800)
        os.chmod(dest, 0o755)
        return dest

    def read_text(self, name):
        """A small file from the dist; None ONLY when it is not there. Any other failure (ssh down, unreadable)
        raises: "could not look" must never read as "nothing there" to a check that refuses on what it finds."""
        if not self.remote:
            p = self.path(name)
            return open(p).read() if os.path.exists(p) else None
        q = shlex.quote(self.path(name))
        r = subprocess.run(["ssh", *BOX_OPTS, self.box, f"test -e {q} || exit 3; cat {q}"],
                           capture_output=True, text=True, timeout=300)
        if r.returncode == 3:
            return None
        if r.returncode != 0:
            raise RuntimeError(f"could not read {name} on {self.box} (ssh rc {r.returncode}): {r.stderr.strip()[:200]}")
        return r.stdout

    def append_text(self, name, text):
        if not self.remote:
            with open(self.path(name), "a") as f:
                f.write(text)
        else:
            subprocess.run(["ssh", *BOX_OPTS, self.box, "cat >> " + shlex.quote(self.path(name))], input=text,
                           text=True, check=True, timeout=300)

    def put_marker(self, local, name):
        if not self.remote:
            shutil.copyfile(local, self.path(name))
        else:
            subprocess.run(["scp", "-q", *BOX_OPTS, local, f"{self.box}:{self.path(name)}"], check=True, timeout=300)


# ---------------------------------------------------------------------------------------------------------------
# the pod transport (ssh). The tests replace this with a fake; everything that decides lifecycle is in Gate.

def run_cmd(cmd, timeout, stop=None, input_text=None):
    """subprocess.run that a set `stop` Event (or the timeout) kills: a cap must be able to interrupt a 400 MB push.
    Returns (rc, stdout, stderr); rc is -9 when stopped, -15 on timeout."""
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         stdin=subprocess.PIPE if input_text is not None else subprocess.DEVNULL, text=True)
    end, first = time.monotonic() + timeout, True
    while True:
        try:
            out, err = p.communicate(input=input_text if first else None, timeout=0.5)
            return p.returncode, out, err
        except subprocess.TimeoutExpired:
            first = False
            stopped = stop is not None and stop.is_set()
            if stopped or time.monotonic() > end:
                p.kill()
                out, err = p.communicate()
                return (-9 if stopped else -15), out, err


class SshTransport:
    """`stop` (set by Gate) kills any running step; harvest takes its own deadline and ignores `stop`."""

    def __init__(self, key, source, workdir, log):
        self.key, self.source, self.workdir, self.log = key, source, workdir, log
        self.box_dir, self.stop = None, None
        self.keys = []      # [(asset, sha256)]: the staged key tarballs the gate entries need (set by cmd_run)

    def _pod(self, ip, port, cmd, timeout=600, stop=True):
        return run_cmd(["ssh", "-i", self.key, *SSH_OPTS, "-p", str(port), f"root@{ip}", cmd], timeout,
                       self.stop if stop else None)

    def _scp(self, ip, port, files, dest, timeout=1800, stop=True):
        rc, _o, err = run_cmd(["scp", "-q", "-i", self.key, *SSH_OPTS, "-P", str(port), *files, f"root@{ip}:{dest}"],
                              timeout, self.stop if stop else None)
        if rc:
            raise RuntimeError(f"scp to the pod failed (rc {rc}): {err.strip()[:200]}")

    def ready(self, ip, port):
        return self._pod(ip, port, "true", timeout=60)[0] == 0

    def setup(self):
        """Before any pod: give the release box this run's throwaway pod key, so IT pushes the prover and the key
        tarballs straight to each pod (a datacenter link) instead of through the laptop's uplink."""
        if not self.source.remote:
            return
        self.box_dir = f"/tmp/hz-relgate-{os.getpid()}-{int(time.time())}"
        b = self.source.box
        subprocess.run(["ssh", *BOX_OPTS, b, f"umask 077 && mkdir -p {self.box_dir}"], check=True, timeout=120)
        subprocess.run(["scp", "-q", *BOX_OPTS, self.key, f"{b}:{self.box_dir}/key"], check=True, timeout=120)

    def teardown(self):
        if self.box_dir:
            subprocess.run(["ssh", *BOX_OPTS, self.source.box, f"rm -rf {self.box_dir}"], timeout=120)
            self.box_dir = None

    def arm(self, ip, port, seconds, pod_id):
        """The POD-SIDE dead-man, first thing after SSH: the pod deletes (else stops, else powers off) itself after
        `seconds`, whatever happens to the laptop. scripts/release-gpu-gate-pod.sh --deadman."""
        self._scp(ip, port, [POD_SCRIPT], "/workspace/", timeout=300)
        rc, _o, err = self._pod(ip, port, f"cd /workspace && (setsid nohup bash release-gpu-gate-pod.sh --deadman "
                                          f"{int(seconds)} {shlex.quote(str(pod_id))} > deadman.out 2>&1 < /dev/null &)",
                                timeout=120)
        if rc:
            raise RuntimeError(f"could not arm the pod's dead-man: {err.strip()[:200]}")

    def push(self, ip, port, host_sha):
        tmp = os.path.join(self.workdir, f"push-{port}")
        os.makedirs(tmp, exist_ok=True)
        open(os.path.join(tmp, "want_host_sha256"), "w").write(host_sha + "\n")
        # "<sha256> <asset>" per key tarball: the pod checks each before it extracts it (KEYS_SHA_BAD otherwise)
        open(os.path.join(tmp, "want_keys_sha256"), "w").write("".join(f"{h}  {n}\n" for n, h in self.keys))
        rc, _o, err = self._pod(ip, port, "mkdir -p /workspace/gate /workspace/keys", timeout=120)
        if rc:
            raise RuntimeError(f"pod mkdir failed: {err.strip()[:200]}")
        self._scp(ip, port, [os.path.join(FIXTURES, n) for n in sorted(os.listdir(FIXTURES))], "/workspace/gate/")
        self._scp(ip, port, [os.path.join(tmp, "want_host_sha256"), os.path.join(tmp, "want_keys_sha256")],
                  "/workspace/", timeout=300)
        for name, dest in [(CUDA_ASSET, "/workspace/hzengine")] + [(n, f"/workspace/keys/{n}") for n, _h in self.keys]:
            if self.source.remote:
                cmd = (f"scp -q -i {self.box_dir}/key -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null "
                       f"-o LogLevel=ERROR -P {int(port)} {shlex.quote(self.source.path(name))} root@{ip}:{dest}")
                rc, _o, err = run_cmd(["ssh", *BOX_OPTS, self.source.box, cmd], 3600, self.stop)
                if rc:
                    raise RuntimeError(f"the release box could not push {name} (rc {rc}): {err.strip()[:200]}")
            else:
                rc, _o, err = run_cmd(["scp", "-q", "-C", "-i", self.key, *SSH_OPTS, "-P", str(port),
                                       self.source.path(name), f"root@{ip}:{dest}"], 7200, self.stop)
                if rc:
                    raise RuntimeError(f"could not push {name} (rc {rc}): {err.strip()[:200]}")

    def start(self, ip, port):
        rc, _o, err = self._pod(ip, port, "cd /workspace && (setsid nohup bash release-gpu-gate-pod.sh > run.out 2>&1 "
                                          "< /dev/null & echo $! > script.pid)", timeout=120)
        if rc:
            raise RuntimeError(f"could not start the pod script: {err.strip()[:200]}")

    def result(self, ip, port):
        """RESULT's word; POD_SCRIPT_DIED when the script is gone without writing one; "" while it runs."""
        # RESULT is read AGAIN after the liveness check: the script may write it and exit between the two.
        rc, out, _e = self._pod(ip, port, "cd /workspace && { cat out/RESULT 2>/dev/null || "
                                          "{ kill -0 \"$(cat script.pid 2>/dev/null)\" 2>/dev/null || "
                                          "cat out/RESULT 2>/dev/null || echo POD_SCRIPT_DIED; }; }", timeout=120)
        return out.strip() if rc == 0 else ""

    def harvest(self, ip, port, dest, deadline_s=900):
        """out/ and run.out into dest; the tarball's sha256 checked against the pod's own. Retries until deadline_s
        (wall clock): on an abort path the pod is billing, so the gate gives this 5 minutes, not hours."""
        end = time.monotonic() + deadline_s
        t = 0
        while time.monotonic() < end:
            t += 1
            left = max(10, int(end - time.monotonic()))
            rc, out, _e = self._pod(ip, port, "cd /workspace && tar czf out.tgz out run.out deadman.log deadman.out 2>/dev/null; "
                                              "sha256sum out.tgz | cut -c1-64", timeout=min(300, left), stop=False)
            want = out.strip()
            tgz = os.path.join(self.workdir, f"out-{port}.tgz")
            rc2, _o, _e = run_cmd(["scp", "-q", "-i", self.key, *SSH_OPTS, "-P", str(port),
                                   f"root@{ip}:/workspace/out.tgz", tgz], max(10, int(end - time.monotonic())))
            if rc == 0 and rc2 == 0 and re.fullmatch(r"[0-9a-f]{64}", want) and sha256_file(tgz) == want:
                os.makedirs(dest, exist_ok=True)
                subprocess.run(["tar", "xzf", tgz, "-C", dest], check=True, timeout=600)
                return True
            self.log(f"harvest try {t} failed")
            time.sleep(min(10, max(0, end - time.monotonic())))
        return False


def runpod_balance(api):
    """clientBalance: the one GraphQL call (REST v2 has no balance). Needs a User-Agent (Cloudflare 1010)."""
    req = urllib.request.Request(GRAPHQL, method="POST",
                                 data=json.dumps({"query": "query { myself { clientBalance } }"}).encode(),
                                 headers={"Content-Type": "application/json", "User-Agent": UA,
                                          "Authorization": f"Bearer {api.key}"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return float(json.load(r)["data"]["myself"]["clientBalance"])


def price(cph, gpu_type):
    """$/hr to count for a pod: RunPod's figure, else (absent or zero) the type's ceiling."""
    try:
        v = float(cph or 0)
    except (TypeError, ValueError):
        v = 0.0
    return v if v > 0 else PRICE_CEILING.get(gpu_type or "", UNKNOWN_PRICE)


def worst_overshoot(cards):
    """The most the run can spend AFTER its cap fires: each role's dearest in-stock type at its ceiling price, for a
    full harvest plus a terminate, x SPEND_MARGIN."""
    cph = sum(max(PRICE_CEILING.get(t, UNKNOWN_PRICE) for t in types) for _r, types in cards)
    return cph * (HARVEST_OK_S + TERMINATE_BUDGET_S) / 3600.0 * SPEND_MARGIN


def live_pods(api):
    return [p for p in api.pods() if (p.get("status") or "") != "TERMINATED"]


def in_stock(api, cards):
    """Each role's GPU types, keeping only those RunPod shows SECURE stock for (catalogue availability not NONE).
    Refuses (SystemExit) before anything is rented if a role has none: renting one card and not the other only
    spends money on a gate that cannot pass."""
    cat = api.gpu_catalog(stock=True)
    avail = {g.get("id"): str(g.get("availability") or "NONE").upper() for g in cat}
    out = []
    for role, types in cards:
        ok = tuple(t for t in types if avail.get(t, "NONE") != "NONE")
        if not ok:
            seen = ", ".join(f"{t}: {avail.get(t, 'unlisted')}" for t in types)
            raise SystemExit(f"no SECURE stock for {role} ({seen}): nothing rented; try later")
        out.append((role, ok))
    return tuple(out)


# ---------------------------------------------------------------------------------------------------------------
# the gate

class Abort(Exception):
    pass


class Gate:
    """Rents, runs, harvests and ALWAYS terminates. api: sponsor_bot.RunPod (or a fake); transport: SshTransport (or a
    fake); balance: a function of api returning the account balance, or None to skip balance reads.

    The spend cap is THIS RUN's spend, estimated from its own pods' $/hr x their time alive (lost creates included)
    x SPEND_MARGIN: the account balance also moves with every other pod on the key (the sponsor bot, a fleet), so its
    delta is reported, never acted on."""

    def __init__(self, api, transport, host_sha, workdir, blocks, cards=CARDS, max_usd=4.0, max_min=60.0,
                 boot_s=900, deploy_tries=3, poll_s=30.0, balance=runpod_balance, sleep=time.sleep,
                 clock=time.monotonic, log=say, harvest_abort_s=300, reap_every_s=120):
        self.api, self.t, self.host_sha, self.workdir, self.blocks = api, transport, host_sha, workdir, blocks
        self.cards, self.max_usd, self.max_s = cards, max_usd, max_min * 60
        self.boot_s, self.deploy_tries, self.poll_s = boot_s, deploy_tries, poll_s
        self.balance, self.sleep, self.clock, self._log = balance, sleep, clock, log
        self.harvest_abort_s, self.reap_every_s = harvest_abort_s, reap_every_s
        self.prefix = f"{POD_PREFIX}{host_sha[:8]}-{os.getpid()}-{int(time.time()) % 100000}-"
        self.stop = threading.Event()
        self.t.stop = self.stop
        self.stop_reason = ""
        self.lock = threading.Lock()
        self.created = []           # every pod id we were given, for the final sweep
        self.inflight = set()       # pod NAMES whose create call has not returned: the reaper must not touch them
        self.live = {}              # pod id -> (t_deploy, $/hr) while it may bill (lost creates too)
        self.spent_est = 0.0        # $ of pods already terminated
        self.runs = []
        self.b0 = None
        self.sweep_clean = False
        self.t_start = self.clock()

    def log(self, msg):
        """Never raises: to the terminal if there still is one, and always to <work>/gate.log."""
        line = f"[{datetime.datetime.now().strftime('%H:%M:%S')}] {msg}"
        try:
            self._log(line)
        except Exception:  # noqa: BLE001 -- a hung-up terminal must not stop a pod being released
            pass
        try:
            with open(os.path.join(self.workdir, "gate.log"), "a") as f:
                f.write(line + "\n")
        except OSError:
            pass

    def halt(self, why):
        if not self.stop.is_set():
            self.stop_reason = why
            self.stop.set()             # FIRST: nothing below may keep the caps from taking effect
            self.log(f"STOPPING: {why}")

    def est_spend(self):
        with self.lock:
            t = self.clock()
            raw = self.spent_est + sum((t - t0) * cph / 3600.0 for t0, cph in self.live.values())
        return raw * SPEND_MARGIN

    def overshoot(self):
        """What the live pods can still cost AFTER the cap fires (harvest deadline + terminate budget each): the cap
        fires this much early, so the run's total stays under --max-usd."""
        with self.lock:
            cph = sum(c for _t0, c in self.live.values())
        return cph * (max(HARVEST_OK_S, self.harvest_abort_s) + TERMINATE_BUDGET_S) / 3600.0 * SPEND_MARGIN

    def deadman_s(self):
        """What the pod's own dead-man waits: the rest of the time cap plus a margin for the harvest."""
        return max(300, int(self.max_s - (self.clock() - self.t_start)) + DEADMAN_MARGIN_S)

    def _wait(self, seconds):
        if self.stop.wait(0):
            raise Abort(self.stop_reason)
        end = self.clock() + seconds
        while self.clock() < end:
            if self.stop.is_set():
                raise Abort(self.stop_reason)
            self.sleep(min(1.0, max(0.0, end - self.clock())))
        if self.stop.is_set():
            raise Abort(self.stop_reason)

    def _forget(self, pid):
        with self.lock:
            t0, cph = self.live.pop(pid, (self.clock(), 0.0))
            self.spent_est += (self.clock() - t0) * cph / 3600.0

    # -- one card --
    def card(self, role, gpu_types):
        run = {"role": role, "gpu_types": list(gpu_types), "pod_id": None, "result": "NOT_STARTED",
               "harvested": False, "terminated": None, "error": ""}
        self.runs.append(run)
        pod, ip_port = None, None
        try:
            for attempt in range(self.deploy_tries):
                if self.stop.is_set():
                    raise Abort(self.stop_reason)
                name = f"{self.prefix}{role}"
                with self.lock:
                    self.inflight.add(name)
                try:
                    pod = self.api.deploy(name, self.t.pubkey, gpu_types=tuple(gpu_types))
                except sponsor_bot.RunPodError as e:
                    self.log(f"{role}: deploy refused: {e}")
                    pod = None
                finally:
                    with self.lock:     # created and no longer in flight in ONE step: the reaper never sees a gap
                        if pod and pod.get("id"):
                            self.created.append(str(pod["id"]))
                            self.live[str(pod["id"])] = (self.clock(), price(pod.get("cost_per_hr"), pod.get("gpu_type")))
                        self.inflight.discard(name)
                if pod and pod.get("id"):
                    break
                self.log(f"{role}: no capacity for {list(gpu_types)} (try {attempt + 1}/{self.deploy_tries})")
                pod = None
                if attempt + 1 < self.deploy_tries:
                    self._wait(60)
            if not pod:
                raise RuntimeError(f"no {role} card could be rented")
            pid = str(pod["id"])
            run.update(pod_id=pid, gpu_type=pod.get("gpu_type"), cost_per_hr=price(pod.get("cost_per_hr"), pod.get("gpu_type")))
            self.log(f"{role}: pod {pid} {pod.get('gpu_type')} ${run['cost_per_hr']:.2f}/hr")
            t0 = self.clock()
            while self.clock() - t0 < self.boot_s:
                try:
                    s = self.api.ssh_of(pid)
                except sponsor_bot.RunPodError as e:     # one unanswered GET is not a dead pod; keep waiting
                    self.log(f"{role}: pod lookup failed ({e}); retrying")
                    s = None
                if s and self.t.ready(*s):
                    ip_port = tuple(s)
                    break
                self._wait(15)
            if not ip_port:
                raise RuntimeError(f"{role}: no SSH within {self.boot_s} s")
            run["boot_s"] = round(self.clock() - t0, 1)
            run["deadman_s"] = self.deadman_s()
            self.t.arm(*ip_port, run["deadman_s"], pid)  # before anything long: the laptop may die from here on
            self.log(f"{role}: ssh {ip_port[0]}:{ip_port[1]} after {run['boot_s']} s; dead-man {run['deadman_s']} s; pushing")
            self.t.push(*ip_port, self.host_sha)
            self.t.start(*ip_port)
            run["result"] = "RUNNING"
            t_run = self.clock()
            while True:
                self._wait(self.poll_s)
                res = self.t.result(*ip_port)
                if res:
                    run["result"] = res
                    break
            run["run_s"] = round(self.clock() - t_run, 1)
            self.log(f"{role}: pod says {run['result']} after {run['run_s']} s")
        except Abort as e:
            run["error"] = f"aborted: {e}"
        except Exception as e:          # noqa: BLE001 -- any failure still harvests and terminates below
            run["error"] = f"{type(e).__name__}: {e}"
            self.log(f"{role}: {run['error']}")
        finally:
            if run["result"] != "PROVED":   # FAIL FAST: the gate cannot pass now, so stop the other card's bill too
                self.halt(f"the {role} card ended without PROVED ({run['result']}{'; ' + run['error'] if run['error'] else ''})")
            pid = run["pod_id"]
            if pid:
                if ip_port:         # HARVEST FIRST: a terminated pod's evidence is gone for good -- but bounded
                    try:
                        run["harvested"] = bool(self.t.harvest(*ip_port, os.path.join(self.workdir, role),
                                                               HARVEST_OK_S if run["result"] == "PROVED" else self.harvest_abort_s))
                    except Exception as e:  # noqa: BLE001
                        run["error"] += f"; harvest: {e}"
                if not _CONTROL_NO_TERMINATE:
                    try:
                        run["terminated"] = bool(sponsor_bot.terminate_confirmed(self.api, pid, sleep=self.sleep))
                    except Exception as e:  # noqa: BLE001 -- the sweep in run() tries again
                        run["terminated"] = False
                        run["error"] += f"; terminate: {e}"
                if run["terminated"]:   # an unconfirmed pod keeps counting until the sweep confirms it
                    self._forget(pid)
                self.log(f"{role}: pod {pid} terminated={run['terminated']}")
        return run

    def reap_lost(self):
        """A pod carrying this run's prefix that no deploy call handed back (a lost create) bills from the moment it
        exists: count it in the spend estimate and release it, during the run, not only at the end."""
        if _CONTROL_NO_SWEEP:
            return
        try:
            rows = live_pods(self.api)
        except Exception as e:  # noqa: BLE001
            self.log(f"listing for lost creates failed: {e}")
            return
        with self.lock:
            lost = [p for p in rows if (p.get("name") or "").startswith(self.prefix) and str(p["id"]) not in self.created
                    and (p.get("name") or "") not in self.inflight]
            for p in lost:
                pid = str(p["id"])
                self.created.append(pid)
                self.live.setdefault(pid, (self.clock(), price(p.get("cost_per_hr"), p.get("gpu_type"))))
        for p in lost:
            self.log(f"lost create {p['id']} ({p.get('name')}): releasing it")
            try:
                done, _left = sponsor_bot.terminate_many(self.api, [str(p["id"])], self.sleep)
                for pid in done:
                    self._forget(pid)
            except Exception as e:  # noqa: BLE001 -- the final sweep tries again
                self.log(f"could not release lost create {p['id']}: {e}")

    # -- the whole gate --
    def run(self):
        self.t_start = self.clock()
        threads = [threading.Thread(target=self.card, args=c, name=c[0]) for c in self.cards]
        interrupted = False
        try:
            if self.balance:
                self.b0 = self.balance(self.api)
                self.log(f"balance ${self.b0:.2f}")
                if self.b0 < self.max_usd:
                    raise SystemExit(f"balance ${self.b0:.2f} is below the spend cap ${self.max_usd:.2f}: top up first")
            for th in threads:
                th.start()
            last_bal = last_reap = self.clock()
            while any(th.is_alive() for th in threads):
                for th in threads:
                    th.join(timeout=1.0)
                if self.est_spend() + self.overshoot() >= self.max_usd:
                    self.halt(f"spend cap: this run's estimated ${self.est_spend():.2f} + ${self.overshoot():.2f} still to "
                              f"come (harvest + terminate) >= ${self.max_usd:.2f}")
                if self.clock() - self.t_start >= self.max_s:
                    self.halt(f"time cap: {self.max_s / 60:.0f} min")
                if self.clock() - last_reap >= self.reap_every_s:
                    last_reap = self.clock()
                    self.reap_lost()
                if self.balance and self.clock() - last_bal >= 300:
                    last_bal = self.clock()
                    try:
                        b = self.balance(self.api)
                        if self.b0 - b > max(self.est_spend() * 2, 0.5):
                            self.log(f"⚠ the balance fell ${self.b0 - b:.2f}, more than this run's own estimate "
                                     f"${self.est_spend():.2f}: other pods on this key are spending (not acted on)")
                    except Exception as e:  # noqa: BLE001
                        self.log(f"balance read failed: {e}")
        except KeyboardInterrupt:
            interrupted = True
            self.halt("interrupted")
            for th in threads:
                while th.is_alive():
                    try:
                        th.join()
                    except KeyboardInterrupt:
                        self.log("still releasing pods -- wait")
        finally:
            while True:     # a Ctrl-C between the joins and the sweep must not skip the sweep
                try:
                    for th in threads:
                        while th.is_alive():
                            th.join(timeout=1.0)
                    self.sweep()
                    break
                except KeyboardInterrupt:
                    self.log("still releasing pods -- wait")
        if interrupted:
            raise KeyboardInterrupt
        return self.runs

    def sweep(self):
        """THE backstop: every pod this run created, and any pod carrying this run's name prefix (a lost create that
        RunPod made although the call failed), released until two listings show none. Signals that would stop the
        process are ignored while it runs: a second Ctrl-C must not leave pods billing."""
        if _CONTROL_NO_SWEEP:
            self.sweep_clean = not any(r["pod_id"] and r["terminated"] is not True for r in self.runs)
            return
        main = threading.current_thread() is threading.main_thread()
        old = {}
        if main:
            for s in STOP_SIGNALS + (signal.SIGINT,):
                old[s] = signal.signal(s, signal.SIG_IGN)
        try:
            try:
                done, left, clean = sponsor_bot.release_until_clean(
                    self.api, list(self.created), match=lambda n: n.startswith(self.prefix), sleep=self.sleep)
            except Exception as e:  # noqa: BLE001
                done, left, clean = [], list(self.created), False
                self.log(f"SWEEP FAILED: {e}")
        finally:
            for s, h in old.items():
                signal.signal(s, h)
        for pid in done:
            self._forget(pid)
        self.sweep_clean = bool(clean) and not left
        if left or not clean:
            self.log(f"⛔ PODS MAY STILL BE BILLING: {left} -- run: scripts/release-gpu-gate.sh sweep --terminate")
        for r in self.runs:
            if r["pod_id"] and r["pod_id"] in done and r["terminated"] is not True:
                r["terminated"] = True


def judge(gate, runs, verifiers, blocks, keysets, workdir, key_shas=None):
    """Verify every harvested HZE1 file with the staged verifier for its kind. True only if every card proved and
    verified every entry, ran the staged prover and key tarballs, and each verifier refused a tampered proof.
    verifiers: {kind: path or LocalVerifier}; keysets: {keys name: KeySet}; key_shas: {asset: sha256} staged."""
    ok, tampered = True, set()
    for r in runs:
        d = os.path.join(workdir, r["role"], "out")
        r["blocks"] = []
        if r["result"] != "PROVED" or not r["harvested"] or r["terminated"] is not True:
            ok = False
            continue

        def read(name):
            p = os.path.join(d, name)
            return open(p).read() if os.path.isfile(p) else ""
        # nvidia-smi: "<name>, <compute_cap>, <driver>, <memory>"
        parts = [x.strip() for x in (read("gpu.txt").strip().splitlines() or [""])[0].split(",")]
        r["gpu_name"], r["compute_cap"] = (parts + ["", ""])[:2]
        r["host_sha256_on_pod"] = read("host_sha256").strip()
        on_pod = {}
        for line in read("keys_sha256.txt").splitlines():
            q = line.split()
            if len(q) == 2:
                on_pod[q[1]] = q[0]
        r["keys_sha256_on_pod"] = on_pod
        r["keys_ok"] = bool(key_shas) and all(on_pod.get(n) == h for n, h in key_shas.items())
        if r["host_sha256_on_pod"] != gate.host_sha or not r["keys_ok"]:
            ok = False
        times = {}
        for line in read("proves.tsv").splitlines():
            q = line.split()
            if len(q) == 3:
                times[q[0]] = float(q[2])
        for e in blocks:
            pf = os.path.join(d, f"{e['label']}.hze")
            b = {"label": e["label"], "kind": e["kind"], "height": e["height"], "block_hash": e["hash"],
                 "prove_s": times.get(e["label"])}
            ref = REFERENCE_S.get((e["kind"], r.get("gpu_name")))
            if ref and b["prove_s"]:
                b["reference_s"], b["vs_reference"] = ref, round(b["prove_s"] / ref, 3)
            ks = keysets.get(e["keys"])
            if ks is None:
                b.update(verified=False, verdict=f"no published record / key for {e['keys']}")
                ok = False
            elif not os.path.isfile(pf):
                b.update(verified=False, verdict="no proof file harvested")
                ok = False
            else:
                ver = verifiers[e["kind"]]
                v, verdict = verify_receipt(ver, pf, e, ks)
                b.update(verified=v, verdict=verdict, receipt_sha256=sha256_file(pf), image=ks.image)
                if v and e["kind"] not in tampered:
                    refused, tv = tamper_refused(ver, pf, e, ks, workdir)
                    b["tamper_control"] = ("refused: " if refused else "ACCEPTED: ") + tv
                    tampered.add(e["kind"])
                    if not refused:
                        ok = False
                if not v:
                    ok = False
            r["blocks"].append(b)
            gate.log(f"{r['role']} {r.get('gpu_name')}: {e['label']}: {b['verdict']}"
                     + (f" ({b['prove_s']} s, {b['vs_reference']}x the reference)" if b.get("vs_reference") else ""))
    roles = [is_blackwell(r.get("gpu_name"), r.get("compute_cap")) for r in runs if r.get("blocks")]
    if not (True in roles and False in roles):
        ok = False
    if tampered != {e["kind"] for e in blocks}:
        ok = False
    return ok


def marker_ok_linux(m, host_sha, verifier_shas, image, labels, commit=None, fixtures_sha=None):
    """Reasons a Linux CUDA marker does NOT clear the staged files ([] = it does). A mistake-catcher, not a
    signature: anyone who can write dist/ can write a marker (docs/BUILD_AND_RELEASE.md).
    verifier_shas: {asset: sha256} of every staged verifier the gate used (and, for the key tarballs, their sha)."""
    why = []
    if not isinstance(m, dict):
        return ["not a JSON object"]
    if m.get("schema") != SCHEMA or m.get("kind") != "linux-cuda":
        why.append(f"schema/kind {m.get('schema')}/{m.get('kind')!r}, want {SCHEMA}/'linux-cuda'")
    if m.get("result") != "PASS":
        why.append(f"result is {m.get('result')!r}, not PASS")
    if m.get("asset") != CUDA_ASSET:
        why.append(f"asset {m.get('asset')!r}")
    if m.get("host_sha256") != host_sha:
        why.append(f"it is for host {str(m.get('host_sha256'))[:16]}..., the staged host is {str(host_sha)[:16]}...")
    if VERIFIER_ASSET in verifier_shas and m.get("verifier_sha256") != verifier_shas[VERIFIER_ASSET]:
        why.append(f"proofs were verified by {str(m.get('verifier_sha256'))[:16]}..., the staged verifier is "
                   f"{str(verifier_shas[VERIFIER_ASSET])[:16]}...")
    got = m.get("staged_sha256") if isinstance(m.get("staged_sha256"), dict) else {}
    for n, h in sorted(verifier_shas.items()):
        if got.get(n) != h:
            why.append(f"{n}: the gate used {str(got.get(n))[:16]}..., the staged one is {str(h)[:16]}...")
    if m.get("image") != image:
        why.append(f"image {str(m.get('image'))[:8]}, the release ships {image[:8]}")
    if not re.fullmatch(r"[0-9a-f]{40}", str(m.get("repo_commit") or "")):
        why.append(f"no commit recorded (repo_commit {m.get('repo_commit')!r})")
    elif commit and m.get("repo_commit") != commit:
        why.append(f"the gate ran from commit {str(m.get('repo_commit'))[:8]}, the release is {commit[:8]}")
    if m.get("repo_dirty") is not False:
        why.append("the gate ran from a checkout with uncommitted changes")
    if fixtures_sha and m.get("fixtures_sha256") != fixtures_sha:
        why.append("the gate proved other fixtures than this tree's engine/gpu-gate")
    runs = m.get("runs") if isinstance(m.get("runs"), list) else []
    kinds = set()
    for r in runs:
        if not isinstance(r, dict):
            why.append("a run is not an object")
            continue
        got_l = {b.get("label") for b in r.get("blocks") or [] if isinstance(b, dict) and b.get("verified") is True
                 and re.fullmatch(r"[0-9a-f]{64}", str(b.get("receipt_sha256", "")))}
        if not set(labels) <= got_l:
            why.append(f"{r.get('gpu_name')!r}: verified {sorted(got_l)}, the gate needs {sorted(labels)}")
            continue
        if r.get("host_sha256_on_pod") != host_sha or r.get("terminated") is not True or r.get("keys_ok") is not True:
            why.append(f"{r.get('gpu_name')!r}: host on the pod {str(r.get('host_sha256_on_pod'))[:16]}..., "
                       f"keys_ok={r.get('keys_ok')}, terminated={r.get('terminated')}")
            continue
        kinds.add(is_blackwell(r.get("gpu_name"), r.get("compute_cap")))
    if True not in kinds:
        why.append("no Blackwell card proved and verified every gate entry")
    if False not in kinds:
        why.append("no pre-Blackwell card proved and verified every gate entry")
    return why


WIN_LABEL = "b170"     # the gate entry the Windows run proves (block 170): GATE must hold it


def zip_host_exe_sha(zip_path):
    """sha256 of the prover (hzengine.exe) inside the Windows zip, or None."""
    import zipfile
    try:
        with zipfile.ZipFile(zip_path) as z:
            names = [n for n in z.namelist() if n.replace("\\", "/").split("/")[-1].lower() == WIN_EXE]
            if len(names) != 1:
                return None
            return hashlib.sha256(z.read(names[0])).hexdigest()
    except (OSError, zipfile.BadZipFile):
        return None


def marker_ok_windows(m, zip_sha, verifier_sha, image, host_exe_sha=None, commit=None):
    why = []
    if not isinstance(m, dict):
        return ["not a JSON object"]
    if m.get("schema") != SCHEMA or m.get("kind") != "windows-cuda":
        why.append(f"schema/kind {m.get('schema')}/{m.get('kind')!r}, want {SCHEMA}/'windows-cuda'")
    if m.get("result") != "ATTESTED":
        why.append(f"result is {m.get('result')!r}, not ATTESTED")
    if m.get("asset") != WIN_ASSET:
        why.append(f"asset {m.get('asset')!r}")
    if m.get("zip_sha256") != zip_sha:
        why.append(f"it is for zip {str(m.get('zip_sha256'))[:16]}..., the staged zip is {str(zip_sha)[:16]}...")
    if host_exe_sha is not None and m.get("host_exe_sha256") != host_exe_sha:
        why.append(f"the run hashed {WIN_EXE} {str(m.get('host_exe_sha256'))[:16]}..., the staged zip's is {str(host_exe_sha)[:16]}...")
    if m.get("verifier_sha256") != verifier_sha:
        why.append("the proof was verified by a different verifier than the staged one")
    if m.get("image") != image:
        why.append(f"image {str(m.get('image'))[:8]}, the release ships {image[:8]}")
    if not re.fullmatch(r"[0-9a-f]{40}", str(m.get("repo_commit") or "")):
        why.append(f"no commit recorded (repo_commit {m.get('repo_commit')!r})")
    elif commit and m.get("repo_commit") != commit:
        why.append(f"recorded from commit {str(m.get('repo_commit'))[:8]}, the release is {commit[:8]}")
    if m.get("repo_dirty") is not False:
        why.append("recorded from a checkout with uncommitted changes")
    if not str(m.get("gpu_name") or "").strip():
        why.append("no GPU named")
    blocks = m.get("blocks") if isinstance(m.get("blocks"), list) else []
    if not any(isinstance(b, dict) and b.get("height") == 170 and b.get("verified") is True
               and re.fullmatch(r"[0-9a-f]{64}", str(b.get("receipt_sha256", ""))) for b in blocks):
        why.append("no verified proof of block 170")
    return why


def staged_needs(blocks):
    """Every staged asset the Linux gate depends on: the CUDA prover, the verifier for each entry kind, the key
    tarball of each record an entry names."""
    kinds = sorted({e["kind"] for e in blocks})
    keys = sorted({e["keys"] for e in blocks})
    return [KIND_VERIFIER[k] for k in kinds], [keys_asset(k) for k in keys]


def cmd_check(a):
    dist = a.dist
    image = a.image or canon_image()
    blocks = gate_blocks()
    labels = [e["label"] for e in blocks]
    fsha = sha256_file(os.path.join(FIXTURES, "SHA256SUMS"))
    fails = []

    def sha(n):
        p = os.path.join(dist, n)
        return sha256_file(p) if os.path.isfile(p) else None

    vers, keys = staged_needs(blocks)
    host, ver, z = sha(CUDA_ASSET), sha(VERIFIER_ASSET), sha(WIN_ASSET)
    staged = {n: sha(n) for n in vers + keys}
    for n, s_ in [(CUDA_ASSET, host), (VERIFIER_ASSET, ver), (WIN_ASSET, z)] + list(staged.items()):
        if not s_:
            fails.append(f"{n} is not staged in {dist}")

    def load(n):
        p = os.path.join(dist, n)
        if not os.path.isfile(p):
            return None, f"no {n} in {dist}"
        try:
            return json.load(open(p)), None
        except ValueError as e:
            return None, f"{n} is not JSON ({e})"

    m, err = load(MARKER_LINUX)
    if err:
        fails.append(f"Linux CUDA prover: {err} -- run the real-GPU gate (scripts/release-gpu-gate.sh run ...)")
    elif host and all(staged.values()):
        fails += [f"Linux CUDA prover: {w}" for w in marker_ok_linux(m, host, staged, image, labels, a.commit, fsha)]
    w, err = load(MARKER_WIN)
    win_untested = False
    if err and getattr(a, "beta_no_windows", False) and not os.path.isfile(os.path.join(dist, MARKER_WIN)):
        # the beta exception (decided 01.12.2026): a -beta.N pre-release may ship a Windows CUDA prover no real card ran,
        # said aloud here and in its notes; a marker that IS present is checked in full; rc and final tags never pass this
        win_untested = True
    elif err:
        fails.append(f"Windows CUDA prover: {err} -- prove block 170 on a real card (scripts/release-gpu-gate-windows.ps1) "
                     "and run scripts/release-gpu-gate.sh record-windows")
    elif z and ver:
        hx = zip_host_exe_sha(os.path.join(dist, WIN_ASSET))
        if not hx:
            fails.append(f"Windows CUDA prover: {WIN_ASSET} does not hold exactly one {WIN_EXE}")
        fails += [f"Windows CUDA prover: {x}" for x in marker_ok_windows(w, z, ver, image, hx, a.commit)]
        if isinstance(m, dict) and isinstance(w, dict):
            lin = {b.get("receipt_sha256") for r in m.get("runs") or [] if isinstance(r, dict)
                   for b in r.get("blocks") or [] if isinstance(b, dict)}
            if any(isinstance(b, dict) and b.get("receipt_sha256") in lin for b in w.get("blocks") or []):
                fails.append("Windows CUDA prover: its proof is one of the Linux gate's: not a Windows run")
    if fails:
        for f in fails:
            say(f"  REFUSED  {f}")
        return 1
    say(f"  ok   real-GPU gate: the staged Linux CUDA prover {host[:16]}... PROVED {labels} on "
          + ", ".join(f"{r.get('gpu_name')}" for r in m["runs"]) + f" ({m.get('finished')})")
    if win_untested:
        say(f"  WARNING  the staged Windows CUDA prover {(z or '?')[:16]}... is NOT gated: no real card proved block 170 "
            "with it (the -beta.N exception, decided 01.12.2026). The release notes MUST say the Windows GPU prover is "
            "untested; rc and final tags refuse this.")
        return 0
    say(f"  ok   the staged Windows CUDA prover {z[:16]}... is ATTESTED by {w.get('recorded_by')} to have proved block "
          f"170 on {w.get('gpu_name')} ({w.get('recorded_at')}): the maintainer's word, bound to {WIN_EXE}'s sha256")
    return 0


def who():
    try:
        n = subprocess.run(["git", "-C", REPO, "config", "user.name"], capture_output=True, text=True).stdout.strip()
    except OSError:
        n = ""
    return n or getpass.getuser()


def repo_commit():
    """(HEAD of this checkout, [porcelain lines of uncommitted changes]). The marker carries the commit; release.sh
    requires it to be the release commit. ANY git failure is a refusal (SystemExit): an unreadable state must never
    pass as "clean at commit ''"."""
    try:
        h = subprocess.run(["git", "-C", REPO, "rev-parse", "HEAD"], capture_output=True, text=True, timeout=60)
        st = subprocess.run(["git", "-C", REPO, "status", "--porcelain"], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError) as e:
        raise SystemExit(f"cannot read this checkout's git state ({e}): refused")
    c = h.stdout.strip()
    if h.returncode != 0 or st.returncode != 0 or not re.fullmatch(r"[0-9a-f]{40}", c):
        raise SystemExit(f"cannot read this checkout's git state (rev-parse rc {h.returncode} {c[:12]!r}, "
                         f"status rc {st.returncode}): refused")
    return c, [ln for ln in st.stdout.splitlines() if ln.strip()]


def dirty_msg(dirty, what):
    lines = dirty if isinstance(dirty, list) else []
    return (f"this checkout has uncommitted changes: {what} from a clean checkout of the release commit"
            + ("".join(f"\n      {ln}" for ln in lines[:20]) + (f"\n      ... {len(lines) - 20} more" if len(lines) > 20 else "")))


def reuse_of(src, rsha, host_exe_sha):
    """Where receipt `rsha` was already used as evidence, other than a Windows record of THIS host.exe (re-recording
    the same run is allowed). [] = never. A proof is randomised, so the same receipt bytes elsewhere means REUSE."""
    hits = []
    lm = src.read_text(MARKER_LINUX)
    if lm and rsha in lm:
        hits.append("the Linux gate's marker")
    for where, text in (("dist/" + HISTORY, src.read_text(HISTORY)),
                        (LOCAL_HISTORY, open(LOCAL_HISTORY).read() if os.path.isfile(LOCAL_HISTORY) else None)):
        for line in (text or "").splitlines():
            p = line.split()
            if p and p[0] == rsha and not (len(p) >= 3 and p[1] == "windows-cuda" and p[2] == host_exe_sha):
                hits.append(f"{where}: {line.strip()[:120]}")
    return hits


def remember(src, shas, what):
    line = "".join(f"{s} {what} {now_utc()}\n" for s in shas)
    os.makedirs(os.path.dirname(LOCAL_HISTORY), exist_ok=True)
    with open(LOCAL_HISTORY, "a") as f:
        f.write(line)
    try:
        src.append_text(HISTORY, line)
    except (subprocess.SubprocessError, OSError) as e:
        say(f"could not append to {HISTORY} at the source: {e}")


def gate_pods(api, prefix=POD_PREFIX):
    return [p for p in live_pods(api) if (p.get("name") or "").startswith(prefix)]


def preflight_pods(api, sweep_first, log=print):
    """Before renting: a leftover gate pod (a crashed laptop, a SIGKILL) is refused or swept; any other pod on the
    key is named loudly (it does not move this run's cap, which counts only this run's pods)."""
    rows = live_pods(api)
    stale = [p for p in rows if (p.get("name") or "").startswith(POD_PREFIX)]
    others = [p for p in rows if not (p.get("name") or "").startswith(POD_PREFIX)]
    if stale:
        names = ", ".join(f"{p['id']} {p.get('name')} ${float(p.get('cost_per_hr') or 0):.2f}/hr" for p in stale)
        if not sweep_first:
            raise SystemExit(f"⛔ gate pods from an earlier run are still billing: {names}\n"
                             "   run: scripts/release-gpu-gate.sh sweep --terminate   (or pass --sweep-first)")
        log(f"sweeping {len(stale)} leftover gate pod(s): {names}")
        _d, left, clean = sponsor_bot.release_until_clean(api, [p["id"] for p in stale],
                                                          match=lambda n: n.startswith(POD_PREFIX))
        if left or not clean:
            raise SystemExit(f"could not release the leftover gate pods {left}: nothing rented")
    if others:
        log(f"⚠ {len(others)} other pod(s) on this RunPod key (not counted in this run's cap): "
            + "; ".join(f"{p['id']} {p.get('name')} ${float(p.get('cost_per_hr') or 0):.2f}/hr" for p in others))
    return others


def cmd_sweep(a, api=None):
    if api is None:
        os.environ.setdefault("RUNPOD_API_KEY_FILE", os.path.expanduser("~/.hazync/runpod.key"))
        api = sponsor_bot.RunPod.from_env()
    pods = gate_pods(api)
    for p in pods:
        say(f"  {p['id']}  {p.get('name')}  {p.get('status')}  ${float(p.get('cost_per_hr') or 0):.2f}/hr")
    if not pods:
        say("no hz-relgate-* pods")
        return 0
    if not a.terminate:
        say(f"{len(pods)} gate pod(s) listed; --terminate releases them")
        return 3
    done, left, clean = sponsor_bot.release_until_clean(api, [p["id"] for p in pods],
                                                        match=lambda n: n.startswith(POD_PREFIX))
    say(f"released {done}; still listed {left}; clean={clean}")
    return 0 if (clean and not left) else 1


def cmd_run(a, api=None, transport=None, balance=runpod_balance, sleep=time.sleep, clock=time.monotonic, **gate_kw):
    host_sha = a.host_sha256.lower()
    if not re.fullmatch(r"[0-9a-f]{64}", host_sha):
        raise SystemExit("--host-sha256 must be 64 hex digits (release.sh prints the staged files' sha256s in step 4)")
    records = release_records()
    image = records["core"][1]
    blocks = gate_blocks()
    commit, dirty = repo_commit()
    if dirty and not a.dry_run:
        raise SystemExit(dirty_msg(dirty, "run the gate") + "\n   (the marker names the commit it ran): nothing rented")
    work = os.path.abspath(a.work or tempfile.mkdtemp(prefix="hz-relgate-"))
    if os.path.commonpath([work, REPO]) == REPO:
        raise SystemExit(f"--work {work} is inside the checkout: keep evidence outside it (it would make the tree "
                         "dirty for the next run): nothing rented")
    os.makedirs(work, exist_ok=True)
    src = Source(a.source)
    got = src.sha256(CUDA_ASSET)
    if got != host_sha:
        raise SystemExit(f"the staged {CUDA_ASSET} at {a.source} is {got}, not {host_sha}: nothing rented")
    vers, keys = staged_needs(blocks)
    staged = {}
    for n in vers + keys:
        h = src.sha256(n)
        if not h:
            raise SystemExit(f"no staged {n} at {a.source}: nothing rented")
        local = src.fetch(n, os.path.join(work, n))
        if sha256_file(local) != h:
            raise SystemExit(f"the fetched {n} is not the staged one: nothing rented")
        staged[n] = h
    verifiers = {k: LocalVerifier(os.path.join(work, v)) for k, v in KIND_VERIFIER.items() if v in staged}
    keysets = {}
    for e in blocks:
        if e["keys"] in keysets:
            continue
        if e["keys"] not in records:
            raise SystemExit(f"gate entry {e['label']} proves under {e['keys']}, which has no published record: nothing rented")
        ks, why = unpack_keys(os.path.join(work, keys_asset(e["keys"])), e["keys"], records[e["keys"]], work)
        if not ks:
            raise SystemExit(f"{why}: nothing rented")
        keysets[e["keys"]] = ks
    key_shas = {n: staged[n] for n in keys}
    vsha = staged[VERIFIER_ASSET] if VERIFIER_ASSET in staged else None
    say(f"gate: prover {host_sha[:16]}..., verifiers {[n for n in vers]}, keys {[n for n in keys]}, image {image[:8]}, "
        f"entries {[e['label'] for e in blocks]}, "
          f"caps ${a.max_usd:.2f} / {a.max_min:.0f} min, commit {commit[:8]}{' (DIRTY)' if dirty else ''}, work {work}")
    if a.dry_run:
        say("DRY RUN: nothing rented")
        return 0
    if api is None:
        os.environ.setdefault("RUNPOD_API_KEY_FILE", os.path.expanduser("~/.hazync/runpod.key"))
        api = sponsor_bot.RunPod.from_env()
    others = preflight_pods(api, a.sweep_first)
    cards = in_stock(api, CARDS)
    say("cards: " + "; ".join(f"{r}: {', '.join(t)}" for r, t in cards))
    worst = worst_overshoot(cards)
    if worst >= a.max_usd:
        raise SystemExit(f"--max-usd ${a.max_usd:.2f} is not above what the in-stock cards can cost after the cap fires "
                         f"(${worst:.2f}: harvest + terminate at ceiling prices): the cap could never hold. Nothing rented")
    if transport is None:
        key = os.path.join(work, "podkey")
        if not os.path.exists(key):
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "hazync-release-gpu-gate", "-f", key],
                           check=True)
        transport = SshTransport(key, src, work, print)
        transport.pubkey = open(key + ".pub").read().strip()
    transport.keys = sorted(key_shas.items())
    gate = Gate(api, transport, host_sha, work, blocks, cards=cards, max_usd=a.max_usd, max_min=a.max_min,
                balance=balance, sleep=sleep, clock=clock, **gate_kw)
    started = now_utc()
    rc_interrupt = False

    def _stop(*_):
        raise KeyboardInterrupt
    old = {s: signal.signal(s, _stop) for s in STOP_SIGNALS}
    try:
        if hasattr(transport, "setup"):
            transport.setup()
        runs = gate.run()
    except KeyboardInterrupt:
        runs, rc_interrupt = gate.runs, True
    finally:
        for s, h in old.items():
            signal.signal(s, h)
        if hasattr(transport, "teardown"):
            try:
                transport.teardown()
            except Exception as e:  # noqa: BLE001
                say(f"could not remove the pod key from the release box: {e}")
    spent = None
    if balance and gate.b0 is not None:
        try:
            spent = round(gate.b0 - balance(api), 2)
        except Exception:  # noqa: BLE001
            spent = None
    ok = (not rc_interrupt) and gate.sweep_clean and judge(gate, runs, verifiers, blocks, keysets, work, key_shas)
    if ok and any(src.sha256(n) != h for n, h in staged.items()):
        say("a staged verifier or key tarball changed during the gate")
        ok = False
    report = {"schema": SCHEMA, "kind": "linux-cuda", "result": "PASS" if ok else "FAIL", "asset": CUDA_ASSET,
              "host_sha256": host_sha, "verifier_sha256": vsha, "staged_sha256": staged, "image": image,
              "records": {k: {"image": v.image, "key_pin": v.pin} for k, v in keysets.items()},
              "fixtures_sha256": sha256_file(os.path.join(FIXTURES, "SHA256SUMS")),
              "repo_commit": commit, "repo_dirty": bool(dirty),
              "started": started, "finished": now_utc(), "spent_usd_estimate": round(gate.est_spend(), 2),
              "balance_delta_usd": spent, "other_pods_at_start": len(others), "stop_reason": gate.stop_reason,
              "signed_off_by": who(), "runs": runs}
    rp = os.path.join(work, "gate-report.json")
    json.dump(report, open(rp, "w"), indent=1)
    say(f"report: {rp}")
    if not ok:
        say("GATE FAIL: no marker written. Do NOT publish this CUDA prover." + (" (interrupted)" if rc_interrupt else ""))
        if not gate.sweep_clean:
            say("⛔ some pods may still bill: scripts/release-gpu-gate.sh sweep --terminate")
        return 130 if rc_interrupt else 1
    mp = os.path.join(work, MARKER_LINUX)
    json.dump(report, open(mp, "w"), indent=1)
    src.put_marker(mp, MARKER_LINUX)
    remember(src, [b["receipt_sha256"] for r in runs for b in r.get("blocks", []) if b.get("receipt_sha256")],
             f"linux-cuda {host_sha[:16]}")
    say(f"GATE PASS: {MARKER_LINUX} written to {a.source}; scripts/release.sh can publish this exact prover.")
    return 0


def cmd_record_windows(a):
    """The Windows CUDA prover: the maintainer ran scripts/release-gpu-gate-windows.ps1 with the STAGED zip's
    hzengine.exe on a real card (gate entry WIN_LABEL, block 170). Its JSON report binds the run to hzengine.exe's
    sha256; this checks that against the staged zip, the proof file and log against the report, refuses a proof
    already used as evidence, and verifies it under the published record."""
    records = release_records()
    image = records["core"][1]
    blocks = {e["label"]: e for e in gate_blocks()}
    if WIN_LABEL not in blocks or blocks[WIN_LABEL]["height"] != 170:
        raise SystemExit(f"engine/gpu-gate/GATE has no {WIN_LABEL} entry (block 170): the Windows run proves it")
    e = blocks[WIN_LABEL]
    src = Source(a.source)
    zsha = src.sha256(WIN_ASSET)
    if not zsha:
        raise SystemExit(f"no staged {WIN_ASSET} at {a.source}")
    if sha256_file(a.zip) != zsha:
        raise SystemExit(f"{a.zip} is not the staged {WIN_ASSET} ({zsha[:16]}...): prove with the STAGED zip")
    hx = zip_host_exe_sha(a.zip)
    if not hx:
        raise SystemExit(f"{a.zip} does not hold exactly one {WIN_EXE}")
    try:
        rep = json.load(open(a.report))
    except (OSError, ValueError) as ex:
        raise SystemExit(f"{a.report}: {ex}")
    if not isinstance(rep, dict):
        say(f"  REFUSED  {a.report} is not a JSON object")
        return 1

    def field(k):       # a report field as lower-case text; anything that is not a string reads as absent
        v = rep.get(k)
        return v.strip().lower() if isinstance(v, str) else ""
    commit, dirty = repo_commit()
    rsha, lsha = sha256_file(a.receipt), sha256_file(a.log)
    why = []
    if dirty:
        why.append(dirty_msg(dirty, "record"))
    if field("host_exe_sha256") != hx:
        why.append(f"the run hashed {WIN_EXE} {field('host_exe_sha256')[:16] or '(none)'}..., the staged zip's is {hx[:16]}...")
    if field("zip_sha256") != zsha:
        why.append(f"the run names zip {field('zip_sha256')[:16] or '(none)'}..., the staged zip is {zsha[:16]}...")
    if field("receipt_sha256") != rsha:
        why.append(f"{a.receipt} is not the proof file the run wrote")
    if field("log_sha256") != lsha:
        why.append(f"{a.log} is not the log the run wrote")
    if rep.get("exit_code") != 0 or isinstance(rep.get("exit_code"), bool):
        why.append(f"the prove exited {rep.get('exit_code')!r}")
    if not field("gpu_name"):
        why.append("the run names no GPU (nvidia-smi)")
    if records[e["keys"]][1] not in field("image"):
        why.append(f"the run's proof is not of image {records[e['keys']][1][:8]} (hzengine pack prints it)")
    try:
        used = reuse_of(src, rsha, hx)
    except (RuntimeError, OSError, subprocess.SubprocessError) as ex:
        used = [f"could not read the evidence history: {ex}"]
    if used:
        why.append("this proof was already used as evidence (" + "; ".join(used) + "): a proof is randomised, so a "
                   "fresh run never repeats one")
    if why:
        for w in why:
            say(f"  REFUSED  {w}")
        return 1
    vsha = src.sha256(VERIFIER_ASSET)
    ksha = src.sha256(keys_asset(e["keys"]))
    if not vsha or not ksha:
        raise SystemExit(f"no staged {VERIFIER_ASSET} / {keys_asset(e['keys'])} at {a.source}")
    with tempfile.TemporaryDirectory(prefix="hz-relgate-win-") as work:
        return _record_windows(a, src, image, e, records, zsha, hx, rep, rsha, lsha, vsha, ksha, work)


def _record_windows(a, src, image, e, records, zsha, hx, rep, rsha, lsha, vsha, ksha, work):
    vpath = src.fetch(VERIFIER_ASSET, os.path.join(work, VERIFIER_ASSET))
    kpath = src.fetch(keys_asset(e["keys"]), os.path.join(work, keys_asset(e["keys"])))
    if sha256_file(vpath) != vsha or sha256_file(kpath) != ksha:
        raise SystemExit("the fetched verifier or key tarball is not the staged one")
    ks, why = unpack_keys(kpath, e["keys"], records[e["keys"]], work)
    if not ks:
        raise SystemExit(why)
    verifier = LocalVerifier(vpath)
    ok, verdict = verify_receipt(verifier, a.receipt, e, ks)
    refused, tv = tamper_refused(verifier, a.receipt, e, ks, work) if ok else (False, "")
    say(f"block 170 proof: {verdict}" + (f"; tampered copy: {tv}" if ok else ""))
    if not (ok and refused):
        say("NOT RECORDED: the proof did not verify (or the verifier accepted a tampered copy).")
        return 1
    commit, dirty = repo_commit()
    m = {"schema": SCHEMA, "kind": "windows-cuda", "result": "ATTESTED", "asset": WIN_ASSET, "zip_sha256": zsha,
         "host_exe_sha256": hx, "verifier_sha256": vsha, "keys_sha256": ksha, "image": image,
         "gpu_name": rep.get("gpu_name"), "compute_cap": rep.get("compute_cap"), "driver": rep.get("driver"),
         "prove_s": rep.get("prove_s"),
         "blocks": [{"label": e["label"], "height": 170, "block_hash": e["hash"], "receipt_sha256": rsha,
                     "verified": True, "verdict": verdict, "tamper_control": "refused: " + tv}],
         "prove_log_sha256": lsha, "report": rep, "repo_commit": commit, "repo_dirty": bool(dirty),
         "recorded_by": who(), "recorded_at": now_utc(),
         "attestation": f"the maintainer ran scripts/release-gpu-gate-windows.ps1 with the staged zip's {WIN_EXE} on "
                        "this GPU; the proof verifies and was never used before, the run is the maintainer's word"}
    mp = os.path.join(work, MARKER_WIN)
    json.dump(m, open(mp, "w"), indent=1)
    src.put_marker(mp, MARKER_WIN)
    remember(src, [rsha], f"windows-cuda {hx}")
    say(f"RECORDED (ATTESTED): {MARKER_WIN} written to {a.source}")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--source", required=True, help="BOX:DIST (the release box's dist/) or a local dist directory")
    r.add_argument("--host-sha256", required=True)
    # The default: a normal run at CEILING prices must finish under it (docs/BUILD_AND_RELEASE.md, "Cost"):
    # pre-Blackwell (worst L40S $1.20) 28 min + Blackwell (worst PRO 6000 $2.60) 22 min = $1.51 x 1.15 = $1.74
    # spent, plus the $1.53 the cap holds back for harvest + terminate = $3.27, so $4.
    r.add_argument("--max-usd", type=float, default=4.0)
    r.add_argument("--max-min", type=float, default=60.0)
    r.add_argument("--work", help="local work directory (default: a new temp dir); evidence is kept there")
    r.add_argument("--dry-run", action="store_true", help="check the inputs and print the plan; rent nothing")
    r.add_argument("--sweep-first", action="store_true", help="release leftover hz-relgate-* pods instead of refusing")
    w = sub.add_parser("record-windows")
    w.add_argument("--source", required=True)
    w.add_argument("--report", required=True, help="the JSON scripts/release-gpu-gate-windows.ps1 wrote")
    w.add_argument("--receipt", required=True, help="block_170.hze (the HZE1 proof file) that run wrote")
    w.add_argument("--log", required=True, help="the prove log that run wrote")
    w.add_argument("--zip", required=True, help="your local copy of the staged zip (checked against the staged sha256)")
    s = sub.add_parser("sweep", help="list (and with --terminate release) every hz-relgate-* pod on the key")
    s.add_argument("--terminate", action="store_true")
    c = sub.add_parser("check")
    c.add_argument("--dist", required=True)
    c.add_argument("--image", help="the core image id (default: reproduce/engine-release.tsv's core record)")
    c.add_argument("--commit", help="the release commit: each marker must have been made from it")
    c.add_argument("--beta-no-windows", action="store_true",
                   help="a -beta.N pre-release only (release.sh passes it for those tags): a MISSING Windows marker is a "
                        "warning, not a refusal; a present one is checked in full")
    a = p.parse_args(argv)
    try:
        if a.cmd == "check":
            return cmd_check(a)
        if a.cmd == "record-windows":
            return cmd_record_windows(a)
        if a.cmd == "sweep":
            return cmd_sweep(a)
        return cmd_run(a)
    except sponsor_bot.RunPodError as e:
        say(f"RunPodError: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
