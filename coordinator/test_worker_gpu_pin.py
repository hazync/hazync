#!/usr/bin/env python3
"""Engine workers must spread across the GPUs — one block per card — not pile onto GPU 0 (GPU_POD_TEST.md check 6).

The engine's own multi-GPU is INTRA-block: HAZYNC_ENGINE_GPUS>1 splits one block's segments across that many
cards, which only fills them on a block large enough to have the segments (a late block). A board prover works a
QUEUE of blocks of every size, so the throughput win is DATA-parallel: one worker per card, each proving a
different block on its own GPU.

Measured on a 2-card RunPod pod: the template set HAZYNC_ENGINE_GPUS=all and ran 2 workers with no device set, so
both picked GPU 0 and GPU 1 sat at 0% the whole run. The fix: unless the operator asks for intra-block
(HAZYNC_ENGINE_GPUS>1), run-workers.sh pins worker i to GPU (i-1) mod <#GPUs> with CUDA_VISIBLE_DEVICES and
HAZYNC_ENGINE_GPUS=1, so each card proves its own block.

This drives run-workers.sh with a stub engine + a fake worker that records the GPU env it was handed, and checks
the two workers landed on two different cards.

  python3 test_worker_gpu_pin.py            # must PASS: worker i on GPU i, HAZYNC_ENGINE_GPUS=1 each
  python3 test_worker_gpu_pin.py --control  # pinning disabled (a device preset in the env) — MUST FAIL
"""
import hashlib
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "run-workers.sh")
CONTROL = "--control" in sys.argv
NGPU = 2
fails = []


def check(ok, what):
    print(("  ok   " if ok else "  FAIL ") + what)
    if not ok:
        fails.append(what)


def writ(path, text, x=False):
    with open(path, "w") as f:
        f.write(text)
    if x:
        os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)


work = tempfile.mkdtemp(prefix="hz_gpupin_")
try:
    bindir = os.path.join(work, "bin")
    optdir = os.path.join(work, "opt")
    keys = os.path.join(work, "keys")
    hzhome = os.path.join(work, "home", ".hazync")
    rundir = os.path.join(work, "run")
    logdir = os.path.join(work, "logs")
    for d in (bindir, optdir, keys, hzhome, rundir, logdir):
        os.makedirs(d)
    results = os.path.join(work, "results.txt")

    # fake nvidia-smi: `-L` lists NGPU cards (what the pin decision and the smoke gate read); else a no-op.
    writ(os.path.join(bindir, "nvidia-smi"), """#!/bin/bash
if [ "$1" = -L ]; then for i in $(seq 0 %d); do echo "GPU $i: FAKE (UUID: GPU-fake-$i)"; done; fi
exit 0
""" % (NGPU - 1), x=True)

    # the engine checks run-workers.sh makes before it starts: the key files exist and vk.bin matches the pin.
    for f in ("sdk.pk", "agg.vk", "openvm.toml", "guest.vmexe", "baseline.json", "vk.bin"):
        writ(os.path.join(keys, f), f + "\n")
    vk_pin = hashlib.sha256(open(os.path.join(keys, "vk.bin"), "rb").read()).hexdigest()

    # a stub engine/host: run-workers.sh reads a guest id from it (method-id) before starting, and prints
    # seg-po2. The actual proving is the fake worker below; this only has to satisfy the pre-flight.
    writ(os.path.join(optdir, "hzengine"), """#!/bin/bash
case "$1" in
  method-id) echo "METHOD_ID %s" ;;
  seg-po2)   echo 21 ;;
esac
exit 0
""" % ("a" * 64), x=True)

    # the launcher looks for `hazync-worker` next to run-workers.sh. This fake records the GPU env it was
    # handed, then exits 78 (the one status run-workers does not retry) so each worker writes exactly once.
    shutil.copy(SRC, os.path.join(rundir, "run-workers.sh"))
    writ(os.path.join(rundir, "hazync-worker"), """#!/bin/bash
case "$1" in
  run) printf '%%s|%%s|%%s\\n' "${CUDA_VISIBLE_DEVICES-unset}" "${HAZYNC_ENGINE_GPUS-unset}" "${HAZYNC_GPU_LOCK-unset}" >> "%s"; exit 78 ;;
  notify) exit 0 ;;
  *) exit 0 ;;
esac
""" % results, x=True)

    # a handle, so the launcher does not pause 5 s to point out there is none.
    writ(os.path.join(hzhome, "handle"), "tester\n")

    env = dict(os.environ)
    env["PATH"] = bindir + os.pathsep + env["PATH"]
    env["HOME"] = os.path.join(work, "home")
    env["HAZYNC_HOME"] = hzhome
    env["HAZYNC_ENGINE"] = os.path.join(optdir, "hzengine")
    env["HAZYNC_HOST"] = os.path.join(optdir, "hzengine")
    env["HAZYNC_ENGINE_KEYS"] = keys
    env["HAZYNC_ENGINE_VK_PIN"] = vk_pin
    env["LOG_DIR"] = logdir
    env["SKIP_GPU_SMOKE"] = "1"
    env["MODE"] = "prove"
    # a dead port: the coordinator is unreachable, so run-workers warns and starts anyway (no id to match
    # against) — this test is about GPU assignment, not the id guard, and stays off the network.
    env["COORD_URL"] = "http://127.0.0.1:1"
    env.pop("HAZYNC_ENGINE_GPUS", None)
    if CONTROL:
        # The old code pinned nothing. A device already set in the environment is honoured and disables the
        # pin, so every worker inherits the same card — exactly the collide-on-GPU-0 behaviour being fixed.
        env["CUDA_VISIBLE_DEVICES"] = "0"
    else:
        env.pop("CUDA_VISIBLE_DEVICES", None)

    subprocess.run(["bash", "run-workers.sh", str(NGPU)], cwd=rundir, env=env,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)

    # the workers are backgrounded and outlive the launcher: wait for both one-shot writes.
    deadline = time.time() + 15
    lines = []
    while time.time() < deadline:
        if os.path.exists(results):
            lines = [ln.strip() for ln in open(results) if ln.strip()]
            if len(lines) >= NGPU:
                break
        time.sleep(0.3)

    pairs = [tuple(ln.split("|")) for ln in lines]
    devices = sorted(d for d, _, _ in pairs)
    gpus = sorted(g for _, g, _ in pairs)
    locks = sorted(lk for _, _, lk in pairs)
    print("  workers recorded:", pairs)

    check(len(pairs) >= NGPU, "both workers ran (got %d)" % len(pairs))
    check(devices == [str(i) for i in range(NGPU)],
          "each worker pinned to a distinct GPU (CUDA_VISIBLE_DEVICES %s)" % devices)
    check(all(g == "1" for g in gpus),
          "each worker proves on one card (HAZYNC_ENGINE_GPUS %s)" % gpus)
    # The whole point of pinning: distinct cards must NOT share one GPU lock, or they serialise and the
    # second card sits idle. Each worker gets its own per-device lock path.
    check(len(set(locks)) == NGPU and all(lk == "/tmp/hazync-gpu-%s.lock" % d for d, _, lk in pairs),
          "each card has its own GPU lock (HAZYNC_GPU_LOCK %s)" % locks)
finally:
    shutil.rmtree(work, ignore_errors=True)

print("%s%d failure(s)" % ("CONTROL: " if CONTROL else "", len(fails)))
if CONTROL:
    sys.exit(0 if fails else 1)
sys.exit(1 if fails else 0)
