#!/usr/bin/env python3
"""Tip blocks on the engine (OpenVM): ONE rented multi-GPU pod proves each new block as it arrives. (ROADMAP 3.1)

⛔ WHY THIS IS NOT tip_smoke / tip_runner. The RISC Zero tip path spreads ONE block's segments over a fleet of
single-GPU cards (seg-serve on an aggregator, seg-connect on every worker, chunks moved between pods). The engine does
not need that: the product host's engine backend (prover/host/src/engine_backend.rs) runs every chunk, the trie and
the aggregate on the GPUs of ONE machine (HAZYNC_ENGINE_GPUS x provers per GPU), and that measured 33.9 s for block
969,122 on 4x RTX PRO 6000 Blackwell Server Edition (engine/results/gpu_blackwell_4x_969122, 26.11.2026) against
RISC Zero's 191 s on the same card count. So the engine tip path is one pod, booted exactly as the sponsor bot boots an
engine pod (HAZYNC_SPONSOR_ENGINE=1: the signed release's CPU product host + hzengine CUDA + the core key tarball, the
CUDA 12.9 runtime, engine.env, SHA_OK / KEYS_OK / CUDART_OK / GPU_OK and the engine image id), then fed one leaf
bundle per block. tip_smoke / tip_runner / tip_fleet (the RISC Zero path) were retired with CUTOVER C8
(engine/C8_PLAN.md); what this runner kept from them is listed below.

Kept from the RISC Zero tip path, each for a measured reason:
  * ⛔ NEVER SKIP A BLOCK (tip_selector, 968,984 + 968,986 left unproven: highest-wins skipped one). next_bundle()
    proves the LOWEST unproven height from --tip-from, and waits for it rather than proving a later one.
  * ⛔ HARVEST BEFORE RELEASE (tips destroyed their own evidence: ten days blaming "nobody ran it"). The finally
    fetches every block's logs and proof file, with retries and a sha check, BEFORE the release.
  * ⛔ RELEASE BY THE RUN'S UNIQUE NAME PREFIX (sponsor_bot.release_until_clean): a pod whose create answer was lost
    is released too, however late it appears. Protected pods are never touched (tip_session.is_protected).
  * ⛔ A SIGNAL IS A TEARDOWN, NOT A DEATH (SIGUSR1 killed tip_smoke with its pods billing). SIGTERM / SIGINT / SIGHUP
    / SIGUSR1 / SIGUSR2 all raise into the finally.
  * ⛔ THE GPU COUNT IS WHAT WAS RENTED, NOT A FLOOR TO REACH (tip_run --cards was a target: six launches, ~$45,
    zero blocks). If no listing of the asked shape has capacity, nothing is rented.
  * ⛔ AN UNKNOWN PRICE IS NOT A FREE POD (fold_rent.seconds_for_budget): no price, no run.
  * ⛔ THE PROOF IS CHECKED HERE, UNDER THE PINNED KEY, not only on the pod: the harvested range file is verified
    with the release's key file and its SHA-256 (HAZYNC_ENGINE_VK / HAZYNC_ENGINE_VK_PIN, engine_backend.rs).

    tip_engine.py plan                      # the measurement plan and its quoted cost; spends nothing
    tip_engine.py selftest                  # the decisions and the teardown paths, no network
    tip_engine.py run --live --budget-usd 15 --minutes 60 --tip-from <h> --bundles <dir>

--bundles is a directory where leaf_<h>.bin files appear (the engine prep / bridge's output, synced from the prep box).
Producing those bundles at the tip is the prep box's job (ROADMAP 3.3); this runner only proves and times them.

SIGNET, FROM LOCAL ARTEFACTS (run A1, 30.11.2026). There is no engine release yet, so `--network signet` boots the pod
from files given here, as engine/bench/era/run_card.py does (`--engine-bin` the release CUDA hzengine, `--keys` the
core-signet image's key directory, `--host-bin` the signet product host), each checked HERE before anything is rented
and again ON THE POD by its SHA-256 before it runs. And it proves a LINEAR CHAIN, not loose leaves:

  * the first block (--tip-from) is a leaf: a base step on prep's S(h-1), the run's anchor (a reader says DEMO: the
    chain does not start at genesis);
  * every later block h is a recursive step (HAZYNC_LEAF_PREV, prover/host/src/lz.rs): its aggregate verifies the
    chain's proof up to h-1 in-guest, so after each block there is ONE proof from the anchor to h;
  * every proof is checked on the pod and HERE as `verify-any <proof> <tip-from>` (RANGE-OK lo=<tip-from> hi=<h>, the
    anchor being the state before --tip-from) under the pinned key, and here with --check-end against prep's own state
    at h when --state-dir has it.

    tip_engine.py plan --network signet                       # one A6000 / A40, the day's cap; reads the catalogue
    tip_engine.py start-height --network signet --bundles <dir> --tip-cmd "<prints the node's height>"
    tip_engine.py run --network signet --live --budget-usd 25 --minutes 1440 --tip-from <h> --bundles <dir> \\
        --state-dir <prep out> --tip-cmd "..." --engine-bin <cuda hzengine> --engine-build <HZENGINE_BUILD> \\
        --keys <core-signet keys> --vk-pin <pin> --host-bin <signet host> --host <the same host, for the checks here>
    tip_engine.py summary <rundir>                            # results.tsv: per block, each step's time
"""
import argparse
import base64
import hashlib
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tarfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import fold_rent                        # noqa: E402  (seconds_for_budget: the one budget rule)
import sponsor_bot as sb                # noqa: E402  (RunPod client, SshRunner boot, release_until_clean)
import tip_session                      # noqa: E402  (protected pods)
import tip_stage                        # noqa: E402  (the per-leg ledger)

PREFIX = "hz-tip-eng-"
# The measured reference configuration. ⚠ The RunPod type id must be checked against the live catalogue before a run;
# --gpu-type overrides. One type per entry, tried in order; the count is fixed (--gpus).
GPU_TYPES = ("NVIDIA RTX PRO 6000 Blackwell Server Edition",)
GPU_COUNT = 4
DISK_GB = 80                            # the release binaries, keys (~35 MB), bundles and proofs; 40 is the bot's
POLL_S = 5
BLOCK_TIMEOUT_S = 1800                  # one block on the pod; 976,379 took 38.6 s on 4x PRO 6000, 183 s on 1x A6000
HARVEST_TRIES = 3

# Measured, with their sources (only these may be quoted):
MEASURED = {
    "price_4x_pro6000_se_usd_hr": 6.76,       # pod tz427i5mke6391, secure, 26.11.2026 (gpu_blackwell_4x_969122)
    "prove_969122_s": 33.9,                   # 4x PRO 6000 SE, prove-block, same run
    "prove_976379_s": 38.6,                   # same run (segpar)
    "prove_130000_s": 7.2,                    # same run (10 inputs)
}
# One card, mainnet block 976,379 (engine/bench/era/run_card.py MEASURED_976379, with its sources): the only per-card
# times there are. A signet block is not that block; the plan says so and prices the DAY, which is what the pod bills.
MEASURED_1GPU = {
    "NVIDIA RTX A6000": (183.0, 0.69, "engine/results/gpu_a6000_tuning (24.11.2026)"),
    "NVIDIA A40": (160.0, 0.59, "engine/results/gpu_blackwell_hz24 (25.11.2026); price gpu_a40_block976379"),
}
# CUDA compute capability per card (NVIDIA's published values; run_card.CARDS): a hzengine built without it cannot run.
CARD_SM = {"NVIDIA RTX A6000": "86", "NVIDIA A40": "86", "NVIDIA RTX PRO 6000 Blackwell Server Edition": "120",
           "NVIDIA L40S": "89", "NVIDIA GeForce RTX 4090": "89", "NVIDIA H100 80GB HBM3": "90"}

# Per network: the image line of reproduce/engine-ids.expected the keys must be, the host's genesis tip
# (`libzync-genesis-tip`: a host of another network has another), the default pod, and how blocks are proved:
#   leaves  each block its own leaf proof (prove-range-bridge), the board's shape (the mainnet path above);
#   linear  the first block a leaf on prep's state (the anchor), every later one a recursive step verifying the
#           previous proof in-guest (HAZYNC_LEAF_PREV): one proof from the anchor to the newest block.
# The signet genesis tip: printed by the signet host build-release.sh HOST_NETWORK=signet made, by prep's signet host
# (/root/signet-prep/bin/host_lz) and by CI's signet host on hazync-coord, the same value (30.11.2026).
NETWORKS = {
    "mainnet": {"image": "core", "genesis_tip": "852c5c7e009317c2dd232dcf9b1a9e2babd58df324add461a6ff61824f390167",
                "gpu_types": GPU_TYPES, "gpus": GPU_COUNT, "chain": "leaves"},
    "signet": {"image": "core-signet", "genesis_tip": "3b67ead0618b7786b001525b68c7b088405d6a577292838361cc07e5bb938827",
               "gpu_types": ("NVIDIA A40", "NVIDIA RTX A6000"), "gpus": 1, "chain": "linear"},
}
KEY_FILES = ("agg.vk", "baseline.json", "guest.vmexe", "image.json", "openvm.toml", "sdk.pk", "vk.bin")
REPO = os.path.normpath(os.path.join(HERE, ".."))
START_LEAD = 2          # start-height: this many blocks below the node's tip (the anchored block + one, then the tip)
START_MAX_BACKLOG = 6   # refuse when prep is further behind the tip than this: that would be a backlog run, not a tip run


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def run_prefix(now=None):
    """<PREFIX><base36 seconds><4 random hex>-: unique per run, so the release sweep takes only this run's pods."""
    t, n = int(now if now is not None else time.time()), ""
    while t:
        t, r = divmod(t, 36)
        n = "0123456789abcdefghijklmnopqrstuvwxyz"[r] + n
    return f"{PREFIX}{n}{secrets.token_hex(2)}-"


def next_bundle(available, proven, tip_from):
    """The next height to prove: the LOWEST height >= tip_from not yet proven, if its bundle is here; else None.

    ⛔ NEVER the highest available. A later bundle that lands before an earlier one does not jump the queue: the
    earlier block would be skipped, and nothing downstream notices a gap (968,984 and 968,986)."""
    want = int(tip_from)
    done = {int(h) for h in proven}
    while want in done:
        want += 1
    return want if want in {int(h) for h in available} else None


BUNDLE_RE = re.compile(r"^leaf_(\d+)\.bin$")


def list_bundles(directory):
    """Heights with a leaf_<h>.bin in `directory` (a missing directory is an empty one)."""
    try:
        names = os.listdir(directory)
    except OSError:
        return set()
    return {int(m.group(1)) for m in map(BUNDLE_RE.match, names) if m}


def scan_bundles(directory, start, ahead=64):
    """Heights start..start+ahead with a leaf_<h>.bin in `directory`. A prep box's leaves/ holds every block since its
    start (300,000+ files on signet): listing it every poll is wasted work; only the heights the run can still need
    are looked at."""
    return {h for h in range(int(start), int(start) + ahead + 1)
            if os.path.isfile(os.path.join(directory, f"leaf_{h}.bin"))}


def pick_start(tip, have, lead=START_LEAD, max_backlog=START_MAX_BACKLOG):
    """The first height of a tip run: (start, why), or SystemExit.

    The rule: start = min(tip - lead, the highest height prep has a bundle for), and refused when
      * prep is more than max_backlog blocks behind the tip (the pod would prove a backlog, billed by the hour, or wait
        for prep: launch when prep has caught up), or
      * leaf_<start> or leaf_<start-1> is missing (start's is the anchor; start-1's is the pod's GPU smoke).
    `have(h)`: whether leaf_<h>.bin exists. ⛔ Never the tip itself when its bundle is not there yet: a run must not
    start on a height whose bundle may never come in this form (a reorg) and then wait on it."""
    tip = int(tip)
    high = next((h for h in range(tip, tip - max_backlog - 2, -1) if have(h)), None)
    if high is None:
        raise SystemExit(f"start-height: no bundle within {max_backlog + 1} blocks of the tip {tip}: prep is behind; "
                         "launch when it has caught up")
    start = min(tip - int(lead), high)
    if tip - start > max_backlog:
        raise SystemExit(f"start-height: prep's highest bundle is {high}, {tip - high} behind the tip {tip}")
    for h in (start - 1, start):
        if not have(h):
            raise SystemExit(f"start-height: no leaf_{h}.bin (start {start} needs it: "
                             f"{'the anchor' if h == start else 'the GPU smoke'})")
    return start, (f"tip {tip}, prep's highest bundle {high}: start = min(tip - {lead}, {high}) = {start}; "
                   f"{tip - start} block(s) to prove at once, then each new block as it arrives")


def block_script(height, gpus, workdir="/workspace", timeout_s=BLOCK_TIMEOUT_S, chain="leaves", first=None):
    """The bash the pod runs for one block: prove its leaf bundle on every GPU through the CPU product host + hzengine
    (engine.env), check the proof on the pod, and print one TIPDONE line with the measured milliseconds.

    The host's engine backend sizes segments itself (no po2 knob) and picks provers per GPU from the card
    (`hzengine gpu-share`, 3 on 40 GiB and up; ENGINE.md Defaults); only the GPU count is set here."""
    if chain == "linear":
        return linear_block_script(height, gpus, first, workdir, timeout_s)
    h, w = int(height), workdir
    return "\n".join([
        "#!/bin/bash",
        f"cd {w} || exit 1",
        ". ./engine.env",
        f"export HAZYNC_ENGINE_GPUS={int(gpus)}",
        f"D={w}/tip/{h}; rm -rf \"$D\"; mkdir -p \"$D\" && mv -f {w}/leaf_{h}.bin \"$D\"/ && cd \"$D\" || "
        f"{{ echo \"TIPDONE {h} rc=90 verify=90 ok=0 prove_ms=0 verify_ms=0\"; exit 0; }}",
        "s=$(date +%s%N)",
        f"HAZYNC_BRIDGE_OUT=\"$D\" timeout {int(timeout_s)} {w}/hazync-host prove-range-bridge {h} > prove.log 2>&1; rc=$?",
        "p=$(( ($(date +%s%N) - s) / 1000000 )); s=$(date +%s%N)",
        f"timeout 600 {w}/hazync-host verify-any range_{h}.bin {h} > verify.log 2>&1; v=$?",
        "q=$(( ($(date +%s%N) - s) / 1000000 ))",
        f"grep -q '^RANGE-OK lo={h} hi={h} ' verify.log && ok=1 || ok=0",
        f"echo \"TIPDONE {h} rc=$rc verify=$v ok=$ok prove_ms=$p verify_ms=$q\"",
    ]) + "\n"


def linear_block_script(height, gpus, first, workdir="/workspace", timeout_s=BLOCK_TIMEOUT_S):
    """The pod's script for block `height` of a LINEAR chain anchored at block `first`:

      first block   HAZYNC_LEAF_BUNDLE alone: a base step on prep's S(first-1) (the anchor; its bundle is kept in
                    anchor/ so verify-any can check every later proof starts there);
      later blocks  HAZYNC_LEAF_BUNDLE + HAZYNC_LEAF_PREV=tip/<h-1>/chain_<h-1>.bin: a recursive step, the aggregate
                    verifying the chain's proof up to h-1 in-guest. No previous proof, no block (rc 91): never a base
                    step in its place, which would be a second anchor and a chain nobody asked for.

    then `hzengine pack` (the HZE1 file every reader takes), `verify-any <chain> <first>` on the pod, and one TIPDONE line
    with the milliseconds of each step. The host's times.tsv (hints, chunk executions, chunk + trie proofs, total, step
    kind) is kept beside the proof."""
    h, w, f = int(height), workdir, int(first)
    if h < f:
        raise ValueError(f"block {h} is below the chain's first block {f}")
    lines = [
        "#!/bin/bash",
        f"cd {w} || exit 1",
        ". ./engine.env",
        f"export HAZYNC_ENGINE_GPUS={int(gpus)}",
        f"D={w}/tip/{h}; rm -rf \"$D\"; mkdir -p \"$D\" && mv -f {w}/leaf_{h}.bin \"$D\"/ && cd \"$D\" || "
        f"{{ echo \"TIPDONE {h} rc=90 verify=90 ok=0 prove_ms=0 verify_ms=0 pack_ms=0\"; exit 0; }}",
    ]
    if h == f:
        lines += [f"mkdir -p {w}/anchor && cp -f \"$D\"/leaf_{h}.bin {w}/anchor/ || "
                  f"{{ echo \"TIPDONE {h} rc=92 verify=92 ok=0 prove_ms=0 verify_ms=0 pack_ms=0\"; exit 0; }}",
                  "unset HAZYNC_LEAF_PREV"]
    else:
        lines += [f"P={w}/tip/{h - 1}/chain_{h - 1}.bin",
                  f"[ -s \"$P\" ] || {{ echo \"TIPDONE {h} rc=91 verify=91 ok=0 prove_ms=0 verify_ms=0 pack_ms=0\"; "
                  "exit 0; }",
                  "export HAZYNC_LEAF_PREV=\"$P\""]
    lines += [
        "s=$(date +%s%N)",
        f"HAZYNC_LEAF_BUNDLE=\"$D/leaf_{h}.bin\" timeout {int(timeout_s)} {w}/hazync-host libzync-prove-range {h} {h} "
        f"\"$D/run\" leaf \"$D/run\" > prove.log 2>&1; rc=$?",
        "p=$(( ($(date +%s%N) - s) / 1000000 )); s=$(date +%s%N); k=99",
        f"[ $rc = 0 ] && {{ timeout 600 \"$HAZYNC_ENGINE\" pack --dir \"$HAZYNC_ENGINE_KEYS\" --proof \"$D/run/block_{h}.ovm\" "
        f"--out \"$D/chain_{h}.bin\" > pack.log 2>&1; k=$?; }}",
        "[ $rc = 0 ] && [ $k != 0 ] && rc=80",
        "pk=$(( ($(date +%s%N) - s) / 1000000 )); s=$(date +%s%N)",
        f"HAZYNC_BRIDGE_OUT={w}/anchor timeout 600 {w}/hazync-host verify-any \"$D/chain_{h}.bin\" {f} > verify.log 2>&1; v=$?",
        "q=$(( ($(date +%s%N) - s) / 1000000 ))",
        f"grep -q '^RANGE-OK lo={f} hi={h} ' verify.log && [ $rc = 0 ] && ok=1 || ok=0",
        f"cp -f \"$D/run/times.tsv\" \"$D/times.tsv\" 2>/dev/null; cp -f \"$D/run/state_{h}.json\" \"$D/\" 2>/dev/null",
        "rm -rf \"$D/run\"",
        f"echo \"TIPDONE {h} rc=$rc verify=$v ok=$ok prove_ms=$p verify_ms=$q pack_ms=$pk\"",
    ]
    return "\n".join(lines) + "\n"


TIPDONE_RE = re.compile(r"^TIPDONE (\d+) rc=(\d+) verify=(\d+) ok=([01]) prove_ms=(\d+) verify_ms=(\d+)"
                        r"(?: pack_ms=(\d+))?$")


def parse_tipdone(text, height):
    """The TIPDONE line for `height` in the pod's tip.log, as a dict, or None while the block is still running."""
    for line in (text or "").splitlines():
        m = TIPDONE_RE.match(line.strip())
        if m and int(m.group(1)) == int(height):
            d = {"height": int(height), "rc": int(m.group(2)), "verify": int(m.group(3)), "ok": m.group(4) == "1",
                 "prove_s": int(m.group(5)) / 1000.0, "verify_s": int(m.group(6)) / 1000.0}
            if m.group(7) is not None:
                d["pack_s"] = int(m.group(7)) / 1000.0
            return d
    return None


TIMES_COLS = ("height", "chunks", "hints_s", "chunk_exec_s", "chunk_trie_prove_s", "total_s", "step", "proof_bytes")


def parse_times(text, height):
    """The host's times.tsv row for `height` (lz.rs: height, chunks, sig-hint s, chunk-exec s, chunk+trie prove s,
    total s, step kind, proof bytes) as a dict, with the aggregate's own seconds (total minus the three before it)."""
    for line in (text or "").splitlines():
        p = line.strip().split("\t")
        if len(p) == len(TIMES_COLS) and p[0] == str(int(height)):
            d = dict(zip(TIMES_COLS, p))
            try:
                for k in ("hints_s", "chunk_exec_s", "chunk_trie_prove_s", "total_s"):
                    d[k] = float(d[k])
            except ValueError:
                return None
            d["aggregate_s"] = round(d["total_s"] - d["hints_s"] - d["chunk_exec_s"] - d["chunk_trie_prove_s"], 1)
            return d
    return None


def launch_block(workdir, height):
    """Start the block's script detached (sponsor_bot.launch_command's pattern: only setsid -f goes to the background,
    every stream redirected, so the ssh that starts it returns at once)."""
    return (f"cd {workdir} && setsid -f bash {workdir}/tip-{int(height)}.sh >> {workdir}/tip.log 2>&1 < /dev/null; "
            "exit 0")


def kill_script(engine=True):
    """Stop every prover on the pod, carried as BASE64 so the pattern never appears in the remote shell's argv
    (tip_driver.kill_provers: an inline pgrep -f matched the ssh session itself and killed nothing)."""
    names = ("hzengine", "hazync-engine", "hazync-host") if engine else ("hazync-host-cuda",)
    body = "".join(f"for p in $(pgrep -f {n}); do kill -9 $p 2>/dev/null; done\n" for n in names) + "echo KILLED\n"
    blob = base64.b64encode(body.encode()).decode()
    return f"echo {blob} | base64 -d > /tmp/hzkill.sh && sh /tmp/hzkill.sh; rm -f /tmp/hzkill.sh"


def harvest_cmd(workdir="/workspace"):
    """Pack the run's evidence on the pod: every block's logs and proof file, the tip log, the boot log."""
    return (f"cd {workdir} && tar czf tip-harvest.tgz --ignore-failed-read tip.log boot.log boot.out sponsor-run.log "
            "gpu_smoke.log tip/*/*.log tip/*/times.tsv tip/*/state_*.json tip/*/range_*.bin tip/*/chain_*.bin "
            "2>/dev/null; sha256sum tip-harvest.tgz | cut -c1-64")


def local_verify(host, range_path, height, vk, pin, run=subprocess.run, lo=None, check_end=False, env_extra=None):
    """Verify a harvested proof HERE, under the release's key file and its pin (engine_backend.rs board key).
    Returns (ok, detail). Without a key and pin there is no pinned check, and that is a refusal, not a pass.
    `lo`: the chain's first block (a linear chain's proof runs lo..height; the anchor is the state before lo, from
    HAZYNC_BRIDGE_OUT's leaf_<lo>.bin). `check_end`: the proof's end state must also be prep's own at `height`
    (HAZYNC_LZ_STATE_DIR's state_<height>.json): the line must then say end=board."""
    if not (vk and pin):
        return False, "no HAZYNC_ENGINE_VK / HAZYNC_ENGINE_VK_PIN: no pinned check"
    env = dict(os.environ, HAZYNC_ENGINE_VK=vk, HAZYNC_ENGINE_VK_PIN=pin, **(env_extra or {}))
    lo = int(height) if lo is None else int(lo)
    argv = [host, "verify-any", range_path, str(lo)] + (["--check-end"] if check_end else [])
    try:
        r = run(argv, capture_output=True, text=True, timeout=600, env=env)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, f"verify-any did not run: {e}"
    line = re.search(rf"^RANGE-OK lo={lo} hi={int(height)} .*$", r.stdout or "", re.M)
    ok = line is not None and (not check_end or line.group(0).endswith(" end=board"))
    return ok and r.returncode == 0, ((r.stdout or "") + (r.stderr or "")).strip()[-200:]


class TeardownSignal(Exception):
    """Raised by a signal handler so the run's finally (harvest, release) runs."""


def install_signal_teardown():
    """Every signal an operator or a supervisor might send becomes an exception into the finally."""
    def handler(signum, _frame):
        raise TeardownSignal(f"signal {signum}")
    sigs = [signal.SIGTERM, signal.SIGINT, signal.SIGHUP, signal.SIGUSR1, signal.SIGUSR2]
    for s in sigs:
        signal.signal(s, handler)
    return sigs


def harvest(runner, pod, outdir, tries=HARVEST_TRIES, sleep=time.sleep, workdir="/workspace"):
    """Fetch every block's logs and proof file from the pod BEFORE it is released. Returns the local tarball or None.
    ⚠ A sha256 check against the pod's own sum: a truncated copy is a failed copy."""
    import hashlib
    os.makedirs(outdir, exist_ok=True)
    dest = os.path.join(outdir, "tip-harvest.tgz")
    for t in range(1, tries + 1):
        r = runner._ssh(pod, harvest_cmd(workdir), 300)
        want = (r.stdout or "").strip().splitlines()[-1:] if r.returncode == 0 else []
        ip, port = pod.ssh
        c = runner._run(["scp", "-q", *runner._opts(), "-P", str(port), f"root@{ip}:{workdir}/tip-harvest.tgz", dest],
                        300)
        if c.returncode == 0 and want and os.path.isfile(dest):
            with open(dest, "rb") as fh:
                got = hashlib.sha256(fh.read()).hexdigest()
            if got == want[0]:
                log(f"harvested (try {t}, sha {got[:16]})")
                return dest
        log(f"HARVEST FAILED (try {t})")
        sleep(10)
    return None


def tip_command(cmd, run=subprocess.run):
    """A function giving the node's block count from `cmd` (a shell command printing one integer, e.g. bitcoin-cli
    getblockcount), or None when it fails: detection is measured, never a reason to stop a run."""
    if not cmd:
        return None

    def tip():
        try:
            r = run(["bash", "-c", cmd], capture_output=True, text=True, timeout=30)
            return int((r.stdout or "").strip().splitlines()[-1]) if r.returncode == 0 else None
        except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
            return None
    return tip


BLOCKS_LOG = "blocks.jsonl"


def run_blocks(*, runner, pod, bundles_dir, tip_from, max_blocks, deadline, rundir, gpus, clock, sleep,
               verify_fn=None, workdir="/workspace", chain="leaves", tip_fn=None):
    """Prove bundles in height order until max_blocks are done or the deadline passes. Returns [result dicts]. Each
    leg goes to the run's ledger (tip_stage.record): seen -> staged (push), proved (pod), verified (local).

    Every block's times also go to blocks.jsonl (appended as it finishes): when the node first reported its height
    (`tip_fn`, polled while blocks prove too), when its bundle appeared, push, the pod's prove / pack / verify and the
    host's own step times (times.tsv), the fetch and the pinned check here, and detect-to-verified."""
    proven, results, seen_at, node_at = set(), [], {}, {}
    last_tip = [tip_fn() if tip_fn else None]
    if last_tip[0] is not None:
        log(f"node at {last_tip[0]} when the run starts (blocks up to it count as backlog: no detection time)")

    def observe():
        now = clock()
        start = max([int(tip_from)] + [h + 1 for h in proven])
        for h in scan_bundles(bundles_dir, start):
            seen_at.setdefault(h, now)
        if tip_fn is not None:
            t = tip_fn()
            if t is not None and last_tip[0] is not None and t > last_tip[0]:
                for x in range(last_tip[0] + 1, t + 1):
                    node_at.setdefault(x, now)
            if t is not None and (last_tip[0] is None or t > last_tip[0]):
                last_tip[0] = t

    while len(results) < max_blocks and clock() < deadline:
        observe()
        h = next_bundle(seen_at.keys(), proven, tip_from)
        if h is None:
            sleep(POLL_S)
            continue
        src = os.path.join(bundles_dir, f"leaf_{h}.bin")
        size = os.path.getsize(src)
        script = os.path.join(rundir, f"tip-{h}.sh")
        with open(script, "w") as fh:
            fh.write(block_script(h, gpus, workdir, chain=chain, first=tip_from))
        t0 = clock()
        ok = (runner._scp(pod, [src, script], workdir + "/").returncode == 0
              and runner._ssh(pod, launch_block(workdir, h)).returncode == 0)
        t_push = clock() - t0
        tip_stage.record(rundir, h, "push", t_push, size, ok=ok, note="bundle + script to the pod")
        if not ok:
            raise RuntimeError(f"could not stage block {h} on {pod.name}")
        done = None
        end = min(deadline, clock() + BLOCK_TIMEOUT_S + 120)
        while done is None and clock() < end:
            sleep(POLL_S)
            observe()
            r = runner._ssh(pod, f"grep '^TIPDONE {h} ' {workdir}/tip.log 2>/dev/null", 30)
            done = parse_tipdone(r.stdout, h) if r.returncode == 0 else None
        if done is None:
            results.append({"height": h, "ok": False, "why": "no TIPDONE before the deadline"})
            break
        t_done = clock()
        done["wait_s"] = round(t0 - seen_at.get(h, t0), 3)
        done["push_s"] = round(t_push, 3)
        done["bundle_seen"] = seen_at.get(h)
        done["node_seen"] = node_at.get(h)
        tip_stage.record(rundir, h, "prove", done["prove_s"], 0, ok=done["ok"] and done["rc"] == 0,
                         note=f"pod verify rc={done['verify']}")
        if chain == "linear":
            r = runner._ssh(pod, f"cat {workdir}/tip/{h}/times.tsv 2>/dev/null", 30)
            done["steps"] = parse_times(r.stdout if r.returncode == 0 else "", h)
        if verify_fn is not None and done["ok"]:
            name = f"chain_{h}.bin" if chain == "linear" else f"range_{h}.bin"
            got = os.path.join(rundir, name)
            ip, port = pod.ssh
            t1 = clock()
            c = runner._run(["scp", "-q", *runner._opts(), "-P", str(port),
                             f"root@{ip}:{workdir}/tip/{h}/{name}", got], 120)
            t2 = clock()
            vok, detail = verify_fn(got, h) if c.returncode == 0 else (False, "could not fetch the proof")
            tip_stage.record(rundir, h, "verify", clock() - t1, os.path.getsize(got) if os.path.isfile(got) else 0,
                             ok=vok, note=detail)
            done["verified_here"] = vok
            done["fetch_s"] = round(t2 - t1, 3)
            done["here_verify_s"] = round(clock() - t2, 3)
            done["verify_detail"] = detail[-120:]
        done["verified_at"] = clock()
        since = done["node_seen"] if done["node_seen"] is not None else done["bundle_seen"]
        done["detect_to_verified_s"] = round(done["verified_at"] - since, 3) if since is not None else None
        done["detected_by"] = "node" if done["node_seen"] is not None else "bundle (backlog: before the run's tip)"
        done["pod_wall_s"] = round(t_done - t0, 3)
        results.append(done)
        try:
            with open(os.path.join(rundir, BLOCKS_LOG), "a") as fh:
                fh.write(json.dumps(done) + "\n")
        except OSError as e:
            log(f"could not append {BLOCKS_LOG}: {e}")
        st = done.get("steps") or {}
        log(f"block {h}: {'OK' if done['ok'] else 'FAILED'} prove {done['prove_s']:.1f}s"
            + (f" ({st.get('step')}: hints {st.get('hints_s')} + exec {st.get('chunk_exec_s')} + chunks/trie "
               f"{st.get('chunk_trie_prove_s')} + aggregate {st.get('aggregate_s')})" if st else "")
            + (f", pack {done['pack_s']:.1f}s" if "pack_s" in done else "")
            + f" (queued {done['wait_s']:.0f} s after its bundle landed)"
            + ("" if verify_fn is None else f", pinned check {done.get('verified_here')}")
            + ("" if done["detect_to_verified_s"] is None else
               f"; detect-to-verified {done['detect_to_verified_s']:.0f} s ({done['detected_by']})"))
        proven.add(h)
        if not done["ok"] or (verify_fn is not None and not done.get("verified_here")):
            break                       # ⛔ a failed block stops the run: the next one would leave a gap behind it
    return results


SUMMARY_COLS = ("height", "step", "ok", "verified_here", "detected_by", "detect_to_verified_s", "wait_s", "push_s",
                "hints_s", "chunk_exec_s", "chunk_trie_prove_s", "aggregate_s", "host_total_s", "prove_s", "pack_s",
                "pod_verify_s", "fetch_s", "here_verify_s", "chunks", "proof_bytes", "verify_detail")


def summarize(rundir, out=None):
    """results.tsv from blocks.jsonl: one row per block, each step's seconds. Returns (path, rows)."""
    rows = []
    try:
        with open(os.path.join(rundir, BLOCKS_LOG)) as fh:
            for line in fh:
                if line.strip():
                    rows.append(json.loads(line))
    except OSError:
        pass
    path = out or os.path.join(rundir, "results.tsv")
    with open(path, "w") as fh:
        fh.write("\t".join(SUMMARY_COLS) + "\n")
        for d in rows:
            st = d.get("steps") or {}
            v = {"height": d.get("height"), "step": st.get("step", ""), "ok": d.get("ok"),
                 "verified_here": d.get("verified_here", ""), "detected_by": d.get("detected_by", ""),
                 "detect_to_verified_s": d.get("detect_to_verified_s", ""), "wait_s": d.get("wait_s", ""),
                 "push_s": d.get("push_s", ""), "hints_s": st.get("hints_s", ""),
                 "chunk_exec_s": st.get("chunk_exec_s", ""), "chunk_trie_prove_s": st.get("chunk_trie_prove_s", ""),
                 "aggregate_s": st.get("aggregate_s", ""), "host_total_s": st.get("total_s", ""),
                 "prove_s": d.get("prove_s", ""), "pack_s": d.get("pack_s", ""), "pod_verify_s": d.get("verify_s", ""),
                 "fetch_s": d.get("fetch_s", ""), "here_verify_s": d.get("here_verify_s", ""),
                 "chunks": st.get("chunks", ""), "proof_bytes": st.get("proof_bytes", ""),
                 "verify_detail": str(d.get("verify_detail", "")).replace("\t", " ").replace("\n", " ")[-80:]}
            fh.write("\t".join("" if v[c] is None else str(v[c]) for c in SUMMARY_COLS) + "\n")
    return path, rows


def cmd_summary(rundir):
    path, rows = summarize(rundir)
    good = [r for r in rows if r.get("ok") and r.get("verified_here")]
    chained = [r for r in rows if (r.get("steps") or {}).get("step") == "recursive"]
    print(f"{path}: {len(rows)} block(s), {len(good)} proved and verified here under the pinned key, "
          f"{len(chained)} of them recursive steps on the previous proof")
    d2v = sorted(r["detect_to_verified_s"] for r in rows if r.get("detected_by") == "node"
                 and r.get("detect_to_verified_s") is not None)
    if d2v:
        print(f"  detect-to-verified (node-detected blocks, {len(d2v)}): min {d2v[0]:.0f} s, median "
              f"{d2v[len(d2v) // 2]:.0f} s, max {d2v[-1]:.0f} s")
    if rows:
        hs = sorted(int(r["height"]) for r in rows)
        gaps = [h for h in range(hs[0], hs[-1] + 1) if h not in set(hs)]
        print(f"  heights {hs[0]}..{hs[-1]}, gaps: {gaps or 'none'}")
    return 0 if rows and len(good) == len(rows) else 1


# ---------- a pod booted from LOCAL artefacts (no engine release yet; engine/bench/era/run_card.py's idea) ----------

# The pod's boot from uploaded files. Every file is checked by its SHA-256 (computed HERE before the rental) BEFORE
# anything uploaded runs; the key file must be the pin; the CUDA 12.9 runtime as sponsor_bot's engine boot installs it;
# engine.env with the pinned key (every verify-any on the pod checks under it); the GPU smoke proves the block BELOW the
# run's first one as a leaf and verifies it (a card that does not prove fails here, before any block is claimed).
BOOT_SH_LOCAL = r"""#!/bin/bash
# Written by tip_engine.py (local artefacts): hzengine (CUDA) + the product host + the image's key files, uploaded.
W=${WORKSPACE:-/workspace}; mkdir -p "$W"; cd "$W" || exit 1     # WORKSPACE: test_tip_engine.py's simulated pod
nvidia-smi --query-gpu=name --format=csv,noheader | grep -q GeForce && for d in /usr/local/cuda*/compat; do [ -d "$d" ] && mv "$d" "${d}.disabled"; done
ldconfig 2>/dev/null
ok() { [ -s "$1" ] && [ "$(sha256sum "$1" | cut -c1-64)" = "$2" ]; }
ok hzengine @HZ_SHA@ || { echo "SHA_BAD hzengine is not the uploaded binary"; exit 3; }
ok hazync-host @HOST_SHA@ || { echo "SHA_BAD hazync-host is not the uploaded binary"; exit 3; }
ok keys.tgz @KEYS_SHA@ || { echo "SHA_BAD keys.tgz is not the uploaded key tarball"; exit 3; }
ok leaf_@SMOKE_H@.bin @SMOKE_SHA@ || { echo "SHA_BAD leaf_@SMOKE_H@.bin is not the uploaded bundle"; exit 3; }
chmod +x hzengine hazync-host
echo SHA_OK
rm -rf keys-core && mkdir keys-core && tar -xzf keys.tgz -C keys-core || { echo "KEYS_BAD the key tarball does not unpack"; exit 4; }
[ "$(sha256sum keys-core/vk.bin 2>/dev/null | cut -c1-64)" = "@VK_PIN@" ] || { echo "KEYS_BAD keys-core/vk.bin is not the pinned key"; exit 4; }
echo KEYS_OK
CL=""
if ldd ./hzengine 2>/dev/null | grep -q 'libcudart.*not found'; then
  CL=/usr/local/cuda-12.9/targets/x86_64-linux/lib
  [ -e $CL/libcudart.so.12 ] || { apt-get install -y -qq cuda-cudart-12-9 >/dev/null 2>&1 || { apt-get update -qq >/dev/null 2>&1 && apt-get install -y -qq cuda-cudart-12-9 >/dev/null 2>&1; }; }
  [ -e $CL/libcudart.so.12 ] || { curl -fsSL -o cuda-keyring.deb https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2204/x86_64/cuda-keyring_1.1-1_all.deb && dpkg -i cuda-keyring.deb >/dev/null 2>&1 && apt-get update -qq >/dev/null 2>&1 && apt-get install -y -qq cuda-cudart-12-9 >/dev/null 2>&1; }
  [ -e $CL/libcudart.so.12 ] || { echo CUDART_BAD; exit 5; }
fi
printf 'export HAZYNC_ENGINE=%s HAZYNC_ENGINE_KEYS=%s\nexport HAZYNC_ENGINE_VK=%s HAZYNC_ENGINE_VK_PIN=%s\nexport LD_LIBRARY_PATH=%s${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}\n' "$W/hzengine" "$W/keys-core" "$W/keys-core/vk.bin" "@VK_PIN@" "$CL" > engine.env
# shellcheck source=/dev/null
. ./engine.env
ldd ./hzengine 2>/dev/null | grep -q 'not found' && { echo "CUDART_BAD $(ldd ./hzengine | grep 'not found' | head -1)"; exit 5; }
echo CUDART_OK
nvidia-smi --query-gpu=name,driver_version,memory.total,compute_cap --format=csv,noheader > device.txt 2>&1
s=$(date +%s)
rm -rf smoke && mkdir smoke && cp leaf_@SMOKE_H@.bin smoke/ && (cd smoke && export HAZYNC_BRIDGE_OUT=$W/smoke HAZYNC_ENGINE_GPUS=@GPUS@ \
  && timeout 1800 ../hazync-host prove-range-bridge @SMOKE_H@ > ../gpu_smoke.log 2>&1 \
  && ../hazync-host verify-any range_@SMOKE_H@.bin @SMOKE_H@ >> ../gpu_smoke.log 2>&1) \
  && grep -q "^RANGE-OK lo=@SMOKE_H@ hi=@SMOKE_H@ " gpu_smoke.log && echo GPU_OK || echo "GPU_BAD $(tail -1 gpu_smoke.log | cut -c1-160)"
echo "smoke leaf @SMOKE_H@ $(( $(date +%s) - s )) s (the first CUDA start on this pod: not a block time)"
echo "MID=$(./hazync-host method-id 2>&1 | grep -oE '[0-9a-f]{64}' | head -1)"
"""


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def image_id(keys_dir):
    """sha256(exe || vm) of keys/image.json: the engine image id (engine_backend.rs image_id_words)."""
    with open(os.path.join(keys_dir, "image.json")) as f:
        j = json.load(f)
    return hashlib.sha256(bytes.fromhex(j["exe"]) + bytes.fromhex(j["vm"])).hexdigest()


def recorded_image(name, path=None):
    """(image id, key pin) of `name`'s line in reproduce/engine-ids.expected, or None."""
    path = path or os.path.join(REPO, "reproduce", "engine-ids.expected")
    try:
        with open(path) as f:
            for line in f:
                p = line.split()
                if len(p) >= 10 and p[0] == name and p[8] == "pin":
                    return p[1], p[9]
    except OSError:
        pass
    return None


def cuda_arch(build_txt):
    """The cuda_arch list of a HZENGINE_BUILD record, or None."""
    try:
        with open(build_txt) as f:
            m = re.search(r"^cuda_arch ([0-9,]+)", f.read(), re.M)
    except OSError:
        return None
    return m.group(1).split(",") if m else None


class LocalRunner(sb.SshRunner):
    """sponsor_bot's SshRunner, booting a pod from files given here instead of a signed release. prepare() checks
    everything before a cent is spent and refuses (SystemExit) on the first thing that is not what the run needs."""

    def __init__(self, *, engine_bin, keys, host_bin, ssh_key, rundir, network, smoke_height, bundles_dir, gpu_types,
                 gpus=1, engine_build=None, vk_pin=None, run=subprocess.run, ids_file=None):
        super().__init__(ssh_key, rundir, "", workdir=rundir)
        self.ids_file = ids_file                       # reproduce/engine-ids.expected unless a test gives another
        self.engine_bin, self.keys, self.host_bin, self.network = engine_bin, keys, host_bin, network
        self.smoke_height, self.bundles_dir, self.gpu_types, self.gpus = int(smoke_height), bundles_dir, gpu_types, gpus
        self.engine_build, self.want_pin, self.runcmd = engine_build, vk_pin, run
        self.upload = []

    def prepare(self):
        net = NETWORKS[self.network]
        if not os.path.isfile(self.key) or not os.path.isfile(self.key + ".pub"):
            raise SystemExit(f"tip_engine: the SSH key {self.key} or its .pub is missing")
        with open(self.key + ".pub") as f:
            self.ssh_pubkey = f.read().strip()
        for what, p in (("--engine-bin", self.engine_bin), ("--host-bin", self.host_bin)):
            if not (p and os.path.isfile(p) and os.access(p, os.X_OK)):
                raise SystemExit(f"tip_engine: {what} {p} is not an executable file")
        missing = [f for f in KEY_FILES if not os.path.isfile(os.path.join(self.keys or "", f))]
        if missing:
            raise SystemExit(f"tip_engine: --keys {self.keys} has no {', '.join(missing)}")
        pin, image = sha256_file(os.path.join(self.keys, "vk.bin")), image_id(self.keys)
        if self.want_pin and self.want_pin.lower() != pin:
            raise SystemExit(f"tip_engine: the keys' pin is {pin[:16]}..., --vk-pin says {self.want_pin[:16]}...: "
                             "nothing rented")
        # ⛔ the network is the IMAGE's: a signet run under mainnet keys (or the reverse) proves nothing it claims
        rec = recorded_image(net["image"], self.ids_file)
        if rec is None:
            raise SystemExit(f"tip_engine: reproduce/engine-ids.expected has no {net['image']} line: nothing rented")
        if (image, pin) != rec:
            raise SystemExit(f"tip_engine: the keys are image {image[:16]} pin {pin[:16]}, not the recorded "
                             f"{net['image']} ({rec[0][:16]} pin {rec[1][:16]}): not a {self.network} image. Nothing rented")
        # ⛔ and the host's: a host of another network reads the bundles under the wrong genesis and rules
        try:
            g = self.runcmd([self.host_bin, "libzync-genesis-tip"], capture_output=True, text=True, timeout=60)
            gtip = (g.stdout or "").strip().splitlines()[-1] if g.returncode == 0 and (g.stdout or "").strip() else ""
        except (OSError, subprocess.TimeoutExpired) as e:
            gtip = f"(did not run: {e})"
        if gtip != net["genesis_tip"]:
            raise SystemExit(f"tip_engine: --host-bin's genesis tip is {gtip[:16]}..., {self.network}'s is "
                             f"{net['genesis_tip'][:16]}...: not a {self.network} host. Nothing rented")
        arch = cuda_arch(self.engine_build) if self.engine_build else None
        if self.engine_build and arch is None:
            raise SystemExit(f"tip_engine: {self.engine_build} has no cuda_arch line")
        for t in self.gpu_types:
            if arch is not None and CARD_SM.get(t) and CARD_SM[t] not in arch:
                raise SystemExit(f"tip_engine: the hzengine's cuda_arch {','.join(arch)} has no sm_{CARD_SM[t]} for {t}: "
                                 "nothing rented")
        smoke = os.path.join(self.bundles_dir, f"leaf_{self.smoke_height}.bin")
        if not os.path.isfile(smoke):
            raise SystemExit(f"tip_engine: no {smoke} for the pod's GPU smoke: nothing rented")
        up = os.path.join(self.dir, "upload")
        os.makedirs(up, exist_ok=True)
        tgz = os.path.join(up, "keys.tgz")
        with tarfile.open(tgz, "w:gz") as tf:
            for f in KEY_FILES:
                tf.add(os.path.join(self.keys, f), arcname=f)
        for name, src in (("hzengine", self.engine_bin), ("hazync-host", self.host_bin),
                          (f"leaf_{self.smoke_height}.bin", smoke)):
            dst = os.path.join(up, name)
            if os.path.lexists(dst):
                os.remove(dst)
            os.symlink(os.path.abspath(src), dst)          # scp sends the file a symlink names
        self.vk_pin, self.method_id, self.image = pin, image, image
        self.shas = {"hzengine": sha256_file(self.engine_bin), "hazync-host": sha256_file(self.host_bin),
                     "keys.tgz": sha256_file(tgz), "leaf": sha256_file(smoke)}
        boot = (BOOT_SH_LOCAL.replace("@HZ_SHA@", self.shas["hzengine"]).replace("@HOST_SHA@", self.shas["hazync-host"])
                .replace("@KEYS_SHA@", self.shas["keys.tgz"]).replace("@SMOKE_SHA@", self.shas["leaf"])
                .replace("@SMOKE_H@", str(self.smoke_height)).replace("@VK_PIN@", pin).replace("@GPUS@", str(self.gpus)))
        with open(os.path.join(up, "boot.sh"), "w") as f:
            f.write(boot)
        self.upload = [os.path.join(up, n) for n in ("hzengine", "hazync-host", "keys.tgz",
                                                      f"leaf_{self.smoke_height}.bin", "boot.sh")]
        with open(os.path.join(self.dir, "artefacts.json"), "w") as f:
            json.dump({"network": self.network, "image": image, "key_pin": pin, "engine_bin": self.engine_bin,
                       "host_bin": self.host_bin, "keys": self.keys, "sha256": self.shas, "cuda_arch": arch,
                       "host_genesis_tip": gtip, "smoke_height": self.smoke_height}, f, indent=1)
        log(f"artefacts checked: {self.network} image {image[:16]} (recorded), pin {pin[:16]}, hzengine "
            f"{self.shas['hzengine'][:16]}, host {self.shas['hazync-host'][:16]} (genesis tip {gtip[:16]})")
        return self

    def _put(self, pod, paths, dest, timeout):
        ip, port = pod.ssh
        return self._run(["scp", "-q", *self._opts(), "-P", str(port), *paths, f"root@{ip}:{dest}"], timeout)

    def boot(self, pod):
        """Upload (once per try) and run boot.sh. Accepted only with every marker and MID=<the image> as whole lines."""
        detail = "not attempted"
        for _ in range(2):
            ok = (self._ssh(pod, "mkdir -p /workspace").returncode == 0
                  and self._put(pod, self.upload, "/workspace/", 1800).returncode == 0)
            if not ok:
                detail = "ssh or the upload failed"
            else:
                r = self._ssh(pod, "cd /workspace && bash boot.sh 2>&1 | tee boot.out", 2400)
                out = r.stdout or ""
                with open(os.path.join(self.dir, "boot.out"), "a") as f:
                    f.write(out)
                if sb.boot_accepted(out, self.method_id, engine=True):
                    return True, "SHA_OK KEYS_OK CUDART_OK GPU_OK MID ok; " + " ".join(
                        ln for ln in out.splitlines() if ln.startswith("smoke leaf"))
                detail = " ".join(out.split())[-200:] or "boot printed nothing"
                if "SHA_BAD" in out or "KEYS_BAD" in out:
                    break                   # a wrong file stays wrong: do not upload it again on the clock
            time.sleep(10)
        return False, detail


def cost_quote(blocks, price=MEASURED["price_4x_pro6000_se_usd_hr"], setup_min=15.0, per_block_s=None):
    """A quote from measured numbers only: setup (8-15 min measured for pod setup, gpu_block.sh) plus the measured
    per-block prove time, at the measured pod price. Returns dollars."""
    per = per_block_s if per_block_s is not None else max(MEASURED["prove_969122_s"], MEASURED["prove_976379_s"])
    return price * (setup_min * 60 + blocks * per) / 3600.0


def cmd_plan(a, api=None):
    if getattr(a, "network", "mainnet") != "mainnet":
        return cmd_plan_test_network(a, api)
    print("tip_engine: PLAN -- nothing is rented and nothing is spent")
    print(f"  pod            {a.gpus}x {a.gpu_type[0]} (secure), one pod for the whole run")
    print(f"  measured       4x PRO 6000 SE ${MEASURED['price_4x_pro6000_se_usd_hr']}/hr; 969,122 in "
          f"{MEASURED['prove_969122_s']} s, 976,379 in {MEASURED['prove_976379_s']} s (gpu_blackwell_4x_969122)")
    print("  quote          the measured price x time; the pod bills by the clock, not by the block:")
    for n in (1, 6, 12):
        print(f"    {n:>2} blocks at the tip  ~${cost_quote(n, per_block_s=600):.2f} (15 min setup + {n} x 600 s, "
              "Bitcoin's target interval: the pod waits for each block)")
    for n in (6, 12):
        print(f"    {n:>2} blocks backlog  ~${cost_quote(n):.2f} (15 min setup + {n} x 38.6 s, bundles already there)")
    print("  ⚠ --minutes bounds the run whatever the quote; a slow block or a late bundle costs clock, not blocks.")
    print("  then: boot (SHA_OK KEYS_OK CUDART_OK GPU_OK, engine image id), prove each bundle from --tip-from in order,")
    print("        harvest logs + proofs, release by prefix, verify each proof here under the pinned key")
    return 0


def cmd_plan_test_network(a, api=None):
    """The plan for a test-network tip run (signet A1): one pod, one GPU, the day's cap and the budget's, per card."""
    net = NETWORKS[a.network]
    rec = recorded_image(net["image"])
    minutes, budget = a.minutes or 1440, a.budget_usd or 25.0
    print(f"tip_engine: PLAN ({a.network}) -- nothing is rented and nothing is spent"
          + ("" if api is None else " (the RunPod catalogue is read, GET only)"))
    print(f"  image          {net['image']} {rec[0] if rec else '?'} (reproduce/engine-ids.expected), key pin "
          f"{rec[1] if rec else '?'}")
    print(f"  chain          {net['chain']}: the first block a leaf on prep's state (the anchor; readers say DEMO), every "
          "later block's aggregate verifying the previous proof in-guest")
    print(f"  pod            {a.gpus}x one of {', '.join(a.gpu_type)} (secure, tried in this order), one pod for the run")
    print(f"  caps           --minutes {minutes} and --budget-usd {budget:.2f}: the run stops at the shorter "
          f"(the budget at the pod's own price x fold_rent's {fold_rent.BUDGET_MARGIN} margin for the teardown)")
    cat = {}
    if api is not None:
        try:
            cat = {g["id"]: g for g in api.gpu_catalog(stock=True)}
        except Exception as e:                                          # noqa: BLE001
            print(f"  ⚠ the catalogue could not be read ({e}): the measured prices are shown instead")
    print(f"  {'card':<18} {'$/hr':>6} {'source':<22} {'stock':>6} {'stops after':>12} {'cost at stop':>13}  "
          "one mainnet block 976,379 (measured)")
    for t in a.gpu_type:
        m = MEASURED_1GPU.get(t)
        g = cat.get(t)
        price = float(((g or {}).get("price") or {}).get("secure") or 0)
        src = "catalogue (secure)" if price else ("measured " + (m[2].split(" (")[1].rstrip(")") if m else "?"))
        if not price and m:
            price = m[1]
        stock = (g or {}).get("availability") or ("?" if g else ("offline" if not cat else "NOT LISTED"))
        if not price:
            print(f"  {t:<18} {'?':>6} {'unknown':<22} {stock:>6}  PRICE UNKNOWN: refused, nothing rented")
            continue
        stop_min = min(minutes, fold_rent.seconds_for_budget(budget, price) // 60)
        print(f"  {t:<18} {price:>6.2f} {src:<22} {stock:>6} {stop_min / 60:>10.1f} h {price * stop_min / 60:>12.2f}$  "
              + (f"{m[0]:.0f} s ({m[2]})" if m else "none on this card"))
    print("  blocks         signet's target is one block per 10 minutes, so a day is about 144 blocks; the pod bills by")
    print("                 the clock, not the block, so the day's cost is the price x the hours above whatever the blocks")
    print("                 weigh. The per-block signet times on these cards are what this run measures.")
    print("  then: upload (hzengine, host, keys, the smoke's bundle) and boot (SHA_OK KEYS_OK CUDART_OK GPU_OK, MID = the")
    print("        image), prove from --tip-from in order (never skipping), each proof checked on the pod and here")
    print("        under the pin (+ --check-end against prep's state), harvest, release by prefix, results.tsv")
    return 0


def network_defaults(a):
    """Fill --gpus / --gpu-type / --chain from the network when not given."""
    net = NETWORKS[getattr(a, "network", "mainnet")]
    if getattr(a, "gpu_type", None) is None:
        a.gpu_type = list(net["gpu_types"])
    if getattr(a, "gpus", None) is None:
        a.gpus = net["gpus"]
    if getattr(a, "chain", None) is None:
        a.chain = net["chain"]
    if hasattr(a, "minutes") and a.minutes is None:
        a.minutes = 60 if a.network == "mainnet" else 1440
    return a


def _runpod_api(key_file):
    """The RunPod client from a key file (read, never printed), or None when there is no key file."""
    if not key_file or not os.path.isfile(key_file):
        return None
    with open(key_file) as f:
        key = f.read().strip()
    return sb.RunPod(key) if key else None


def cmd_start_height(a):
    tip_fn = tip_command(a.tip_cmd)
    tip = tip_fn() if tip_fn else None
    if tip is None:
        raise SystemExit("start-height: --tip-cmd gave no height")
    start, why = pick_start(tip, lambda h: os.path.isfile(os.path.join(a.bundles, f"leaf_{h}.bin")), a.lead,
                            a.max_backlog)
    print(f"START {start}")
    print(f"  {why}")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    for name in ("plan", "run", "selftest"):
        p = sub.add_parser(name)
        p.add_argument("--network", choices=sorted(NETWORKS), default="mainnet")
        p.add_argument("--gpus", type=int, default=None, help="GPUs on the pod (default: the network's)")
        p.add_argument("--gpu-type", action="append", default=None, help="RunPod GPU type id (repeat to try several)")
        p.add_argument("--chain", choices=("leaves", "linear"), default=None, help="default: the network's")
        p.add_argument("--minutes", type=int, default=None, help="wall-clock cap (the shorter of this and the budget)")
        p.add_argument("--budget-usd", type=float, default=0.0)
        p.add_argument("--runpod-key", default=os.environ.get("RUNPOD_API_KEY_FILE",
                                                              os.path.expanduser("~/.runpod.key")))
        p.add_argument("--offline", action="store_true", help="plan: do not read the RunPod catalogue")
        if name == "run":
            p.add_argument("--live", action="store_true", help="actually rent the pod")
            p.add_argument("--tip-from", type=int, required=True, help="the first height to prove (never skipped)")
            p.add_argument("--max-blocks", type=int, default=6)
            p.add_argument("--bundles", required=True, help="directory where leaf_<h>.bin bundles appear")
            p.add_argument("--state-dir", default=None, help="prep's state_<h>.json directory: --check-end here")
            p.add_argument("--tip-cmd", default=None, help="a shell command printing the node's height (detection)")
            p.add_argument("--rundir", default=None)
            p.add_argument("--host", default=os.environ.get("HAZYNC_HOST", "hazync-host"),
                           help="local product host for the pinned check (verify-any)")
            p.add_argument("--engine-bin", help="a local CUDA hzengine (no release yet): boots from local artefacts")
            p.add_argument("--engine-build", help="its HZENGINE_BUILD record (cuda_arch is checked against the cards)")
            p.add_argument("--keys", help="the image's key directory for --engine-bin")
            p.add_argument("--vk-pin", help="assert the keys' pin (sha256 of vk.bin)")
            p.add_argument("--host-bin", help="the product host for the pod (the network's)")
            p.add_argument("--ssh-key", default=os.path.expanduser("~/.ssh/id_ed25519"))
    s = sub.add_parser("start-height", help="the first height for a tip run now (see pick_start)")
    s.add_argument("--network", choices=sorted(NETWORKS), default="signet")
    s.add_argument("--bundles", required=True)
    s.add_argument("--tip-cmd", required=True)
    s.add_argument("--lead", type=int, default=START_LEAD)
    s.add_argument("--max-backlog", type=int, default=START_MAX_BACKLOG)
    m = sub.add_parser("summary", help="results.tsv of a run directory")
    m.add_argument("rundir")
    a = ap.parse_args(argv)
    cmd = a.cmd or "plan"
    if cmd == "start-height":
        return cmd_start_height(a)
    if cmd == "summary":
        return cmd_summary(a.rundir)
    if a.cmd is None:
        a = ap.parse_args(["plan"])
    network_defaults(a)
    if cmd == "plan":
        return cmd_plan(a, None if a.offline else _runpod_api(a.runpod_key))
    if cmd == "selftest":
        import test_tip_engine
        rc = test_tip_engine.main([])
        ctl = test_tip_engine.main(["--control"])       # 1 = every control made a check fail, as it must
        print(f"selftest: checks {'PASS' if rc == 0 else 'FAIL'}; controls "
              f"{'each made a check fail (as they must)' if ctl == 1 else 'TOOTHLESS: see above'}")
        return 0 if rc == 0 and ctl == 1 else 1
    local = bool(a.engine_bin)
    if a.network != "mainnet" and not local:
        raise SystemExit(f"tip_engine: --network {a.network} has no release to boot from: give --engine-bin, --keys, "
                         "--host-bin (local artefacts)")
    if a.chain == "linear" and not local:
        raise SystemExit("tip_engine: --chain linear needs a host with HAZYNC_LEAF_PREV (local artefacts, --host-bin)")
    if not a.live and not local:
        print("tip_engine: dry run; add --live with --budget-usd to rent the pod")
        return cmd_plan(a, None if a.offline else _runpod_api(a.runpod_key))
    if a.budget_usd <= 0 or not a.minutes or a.minutes <= 0:
        raise SystemExit("tip_engine: run needs --budget-usd and --minutes")
    rundir = a.rundir or os.path.join(os.getcwd(), time.strftime("tip-engine-%Y%m%d-%H%M%S"))
    os.makedirs(rundir, exist_ok=False)
    tip_stage.use_run_dir(rundir)
    if local:
        if not (a.keys and a.host_bin):
            raise SystemExit("tip_engine: --engine-bin needs --keys and --host-bin")
        runner = LocalRunner(engine_bin=a.engine_bin, keys=a.keys, host_bin=a.host_bin, ssh_key=a.ssh_key,
                             rundir=rundir, network=a.network, smoke_height=a.tip_from - 1, bundles_dir=a.bundles,
                             gpu_types=a.gpu_type, gpus=a.gpus, engine_build=a.engine_build, vk_pin=a.vk_pin)
        runner.prepare()                   # every check before a cent is spent
        vk, pin = os.path.join(a.keys, "vk.bin"), runner.vk_pin
        api = _runpod_api(a.runpod_key)
        if api is None:
            raise SystemExit(f"tip_engine: no RunPod key at {a.runpod_key}")
        if not a.live:
            a.host = shutil.which(a.host) or a.host
            ok = os.path.isfile(a.host) and os.access(a.host, os.X_OK)
            print(f"tip_engine: dry run: the artefacts' checks passed ({rundir}/artefacts.json), --host {a.host} "
                  f"{'is executable' if ok else 'IS NOT EXECUTABLE'}; nothing rented. Add --live to rent the pod.")
            cmd_plan(a, api)
            return 0 if ok else 1
    else:
        if not (sb.ENGINE and sb.LIBZYNC):
            raise SystemExit("tip_engine: needs HAZYNC_SPONSOR_ENGINE=1 and HAZYNC_LIBZYNC=1 (the engine pod's boot)")
        vk, pin = os.environ.get("HAZYNC_ENGINE_VK"), os.environ.get("HAZYNC_ENGINE_VK_PIN")
        if not (vk and pin):
            raise SystemExit("tip_engine: set HAZYNC_ENGINE_VK and HAZYNC_ENGINE_VK_PIN (the release's key file and its "
                             "SHA-256): every proof is checked here under the pinned key")
        api = sb.RunPod.from_env()
        runner = sb.SshRunner.from_env()
        runner.prepare()                   # signed manifest, the engine image id, boot.sh: all before a cent is spent
    # the local pinned check must be able to run before anything is rented
    a.host = shutil.which(a.host) or a.host
    if not (os.path.isfile(a.host) and os.access(a.host, os.X_OK)):
        raise SystemExit(f"tip_engine: --host {a.host} (the pinned check here) is not an executable file")
    with open(os.path.join(rundir, "args.json"), "w") as f:
        json.dump({k: v for k, v in vars(a).items() if k != "runpod_key"}, f, indent=1)
    return live_run(a, api, runner, rundir, vk, pin)


class _Teardown:
    """During the finally a signal is logged, not raised: a second Ctrl-C must not cut the harvest or the release short
    (run_card.py's rule)."""

    SIGS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP, signal.SIGUSR1, signal.SIGUSR2)

    def __enter__(self):
        self.saved = {s: signal.getsignal(s) for s in self.SIGS}
        for s in self.SIGS:
            signal.signal(s, lambda n, _f: log(f"signal {n} during the teardown: finishing the harvest and release"))
        return self

    def __exit__(self, *exc):
        for s, h in self.saved.items():
            signal.signal(s, h)
        return False


def live_run(a, api, runner, rundir, vk, pin, clock=time.time, sleep=time.sleep, workdir="/workspace"):
    """Rent, boot, prove, harvest, release. Everything after the rental is inside the try, and the finally harvests
    before it releases. Injected api / runner / clock / sleep: test_tip_engine drives this with fakes."""
    # review R3-6 #4: the pod checks every proof under the key the runner pinned from the verified release (engine.env);
    # the local check runs under HAZYNC_ENGINE_VK / _PIN. They must be the same key, or the two checks disagree.
    if getattr(runner, "vk_pin", None) != pin:
        raise SystemExit(f"tip_engine: the release's core key ({str(getattr(runner, 'vk_pin', None))[:16]}...) is not "
                         f"HAZYNC_ENGINE_VK_PIN ({pin[:16]}...): nothing was rented")
    chain = getattr(a, "chain", None) or "leaves"
    state_dir = getattr(a, "state_dir", None)
    env_extra = {"HAZYNC_BRIDGE_OUT": a.bundles}
    if state_dir:
        env_extra["HAZYNC_LZ_STATE_DIR"] = state_dir
    lo = a.tip_from if chain == "linear" else None

    def verify_fn(p, h):
        # the end check needs prep's own state at h; prep writes it with the bundle of h, so it is there
        end = bool(state_dir) and os.path.isfile(os.path.join(state_dir, f"state_{int(h)}.json"))
        return local_verify(a.host, p, h, vk, pin, lo=lo, check_end=end, env_extra=env_extra)
    install_signal_teardown()
    prefix = run_prefix()
    with open(os.path.join(rundir, "run_prefix.txt"), "w") as fh:
        fh.write(prefix + "\n")
    name, pod_id, pod, results = prefix + "1", None, None, []
    started = clock()
    try:
        info = api.deploy(name, runner.ssh_pubkey, gpu_types=tuple(a.gpu_type), gpu_count=a.gpus, disk_gb=DISK_GB)
        if info is None:
            log(f"no capacity for {a.gpus}x any of {a.gpu_type}: nothing rented, nothing spent")
            return 0
        pod_id = info["id"]
        if tip_session.is_protected(pod_id):
            raise SystemExit(f"tip_engine: deploy returned a protected pod id {pod_id}")
        pod = sb.Pod(info, clock())
        rate = pod.cost_per_hr
        for _ in range(6):                  # a PROVISIONING pod may answer cost 0: ask the pod itself
            if rate > 0:
                break
            sleep(10)
            rate = float((api.pod(pod_id) or {}).get("cost_per_hr") or 0)
        pod.cost_per_hr = rate
        budget_s = fold_rent.seconds_for_budget(a.budget_usd, rate)
        if budget_s <= 0:
            raise SystemExit("tip_engine: the pod reported no price; refusing to run unbounded")
        run_s = min(budget_s, a.minutes * 60)
        deadline = started + run_s
        log(f"pod {pod.name} {a.gpus}x {info.get('gpu_type')} at ${rate}/hr: {run_s // 60} min")
        with open(os.path.join(rundir, "pod.json"), "w") as fh:
            json.dump({"id": pod_id, "name": name, "gpu_type": info.get("gpu_type"), "usd_hr": rate,
                       "started": started, "deadline": deadline}, fh, indent=1)
        while pod.ssh is None and clock() < started + 300:
            pod.ssh = api.ssh_of(pod_id)
            if pod.ssh is None:
                sleep(10)
        if pod.ssh is None:
            raise SystemExit("tip_engine: no ssh port within 5 minutes")
        ok, detail = runner.boot(pod)
        tip_stage.record(rundir, 0, "boot", clock() - started, 0, ok=ok, note=detail)
        if not ok:
            raise SystemExit(f"tip_engine: boot failed: {detail}")
        log(f"booted in {clock() - started:.0f} s: {detail}")
        results = run_blocks(runner=runner, pod=pod, bundles_dir=a.bundles, tip_from=a.tip_from,
                             max_blocks=a.max_blocks, deadline=deadline, rundir=rundir, gpus=a.gpus, clock=clock,
                             sleep=sleep, verify_fn=verify_fn, workdir=workdir, chain=chain,
                             tip_fn=tip_command(getattr(a, "tip_cmd", None)))
    finally:
        with _Teardown():
            if pod is not None and pod.ssh is not None:
                try:
                    runner._ssh(pod, kill_script(True), 60)
                except Exception as e:                                  # noqa: BLE001
                    log(f"could not stop the provers: {e}")
                try:
                    if harvest(runner, pod, rundir, sleep=sleep, workdir=workdir) is None:
                        log("⛔ HARVEST FAILED on every try: the pod's logs are lost with it")
                except Exception as e:                                  # noqa: BLE001
                    log(f"⛔ harvest raised: {e}")
            try:
                done, left, clean = sb.release_until_clean(api, [pod_id] if pod_id else [],
                                                           match=lambda n: n.startswith(prefix),
                                                           skip=tip_session.is_protected, sleep=sleep)
                if left or not clean:
                    log(f"⛔⛔ NOT CONFIRMED GONE: {left or prefix} -- TERMINATE BY HAND")
                elif done:
                    log(f"released {done}")
                if pod is not None and rate_known(pod):
                    log(f"pod time {(clock() - pod.created) / 3600:.2f} h at ${pod.cost_per_hr}/hr: "
                        f"~${pod.cost_per_hr * (clock() - pod.created) / 3600:.2f} (RunPod's bill is the record)")
            except Exception as e:                                      # noqa: BLE001
                log(f"⛔⛔ could not release {prefix}*: {e} -- CHECK RUNPOD BY HAND")
            try:
                summarize(rundir)
            except Exception as e:                                      # noqa: BLE001
                log(f"could not write results.tsv: {e}")
    good = [r for r in results if r.get("ok") and r.get("verified_here")]
    log(f"{len(good)} of {len(results)} blocks proved and verified under the pinned key")
    return 0 if results and len(good) == len(results) else 1


def rate_known(pod):
    return bool(getattr(pod, "cost_per_hr", 0)) and getattr(pod, "created", None) is not None


if __name__ == "__main__":
    raise SystemExit(main())
