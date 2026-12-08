#!/usr/bin/env python3
"""The engine200 fixture (swiftsync-verify/tests/data/engine200): the engine chain's proof of mainnet 1..200, proved
again by a new core image on ONE RunPod GPU pod (CPU would take ~30 h: engine/results/cpu_chain_genesis). Written
01.12.2026 for the freeze (engine/RELEASE_PLAN.md: "the engine200 fixture re-made by the published core image").

    engine200.py --card "NVIDIA A40" --budget-usd 3 --minutes 240 --engine-bin <CUDA hzengine> --keys <core keys dir> \
        --vk-pin <sha256 of vk.bin> --host <product host> --verifier <CPU hzengine> --rundir <new dir> [--live]

The pod runs run_chain.sh's command (the product host's `libzync-prove-range 1 200 <blocks> genesis`, through the
engine) on prover/testdata/libzync/mainnet's blocks. Kept: the last two blocks' proofs, state_200.json, history.bin,
times.tsv, chain.log. The fixture files are then made HERE (hzengine wasm-inputs; README.md in the fixture dir).

The pod handling is run_card.py's, imported, for the reasons listed there: the keys checked against the pin before
anything is rented, a hard budget and deadline, harvest (sha-checked, retried) BEFORE release, release by the run's
unique prefix in a finally, a signal is a teardown.
"""
import argparse
import json
import shutil
import os
import sys
import tarfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ERA = os.path.normpath(os.path.join(HERE, "..", "..", "bench", "era"))
REPO = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, ERA)

import run_card as rc                   # noqa: E402
from run_card import sb, tip_engine, tip_session, log, Refused, sha256_file   # noqa: E402

PREFIX = "hz-e200-"
BLOCKS = os.path.join(REPO, "prover", "testdata", "libzync", "mainnet")
N = 200
POLL_S = 60

# On the pod, from /workspace: the boot checks (pod_boot.sh's SHA / KEYS / CUDART steps), then the chain, detached.
POD_SH = r"""#!/bin/bash
W=/workspace; cd $W || exit 1
HSHA=$1; XSHA=$2; PIN=$3; ISHA=$4
nvidia-smi --query-gpu=name --format=csv,noheader | grep -q GeForce && for d in /usr/local/cuda*/compat; do [ -d "$d" ] && mv "$d" "${d}.disabled"; done
ldconfig 2>/dev/null
[ "$(sha256sum hzengine | cut -c1-64)" = "$HSHA" ] && [ "$(sha256sum hazync-host | cut -c1-64)" = "$XSHA" ] || { echo SHA_BAD; exit 3; }
chmod +x hzengine hazync-host; echo SHA_OK
rm -rf keys && mkdir keys && tar -xzf keys.tgz -C keys && [ "$(sha256sum keys/vk.bin | cut -c1-64)" = "$PIN" ] || { echo KEYS_BAD; exit 4; }
echo KEYS_OK
CL=""
if ldd ./hzengine | grep -q 'libcudart.*not found'; then
  CL=/usr/local/cuda-12.9/targets/x86_64-linux/lib
  [ -e $CL/libcudart.so.12 ] || { apt-get install -y -qq cuda-cudart-12-9 >/dev/null 2>&1 || { apt-get update -qq >/dev/null 2>&1 && apt-get install -y -qq cuda-cudart-12-9 >/dev/null 2>&1; }; }
  [ -e $CL/libcudart.so.12 ] || { curl -fsSL -o cuda-keyring.deb https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2204/x86_64/cuda-keyring_1.1-1_all.deb && dpkg -i cuda-keyring.deb >/dev/null 2>&1 && apt-get update -qq >/dev/null 2>&1 && apt-get install -y -qq cuda-cudart-12-9 >/dev/null 2>&1; }
  [ -e $CL/libcudart.so.12 ] || { echo CUDART_BAD; exit 5; }
fi
export LD_LIBRARY_PATH=$CL${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}
ldd ./hzengine | grep -q 'not found' && { echo CUDART_BAD; exit 5; }
echo CUDART_OK
[ "$(sha256sum inputs.tgz | cut -c1-64)" = "$ISHA" ] && rm -rf blocks && mkdir blocks && tar -xzf inputs.tgz -C blocks || { echo INPUTS_BAD; exit 6; }
echo INPUTS_OK
for v in $(compgen -e | grep '^HAZYNC_'); do unset "$v"; done
export HAZYNC_ENGINE=$W/hzengine HAZYNC_ENGINE_KEYS=$W/keys HAZYNC_ENGINE_GPUS=$(nvidia-smi -L | wc -l)
rm -rf chain out; mkdir -p out
setsid -f bash -c "s=\$(date +%s); ./hazync-host libzync-prove-range 1 NN $W/blocks genesis $W/chain > out/chain.log 2>&1; \
  echo \"rc=\$? \$((\$(date +%s)-s))s\" > out/CHAIN_DONE" < /dev/null > /dev/null 2>&1
echo LAUNCHED
"""


POD_STREAM = r"""setsid -f bash -c "s=\$(date +%s); ./hzengine prove --dir $W/keys --input $W/blocks/stream.bin --out $W/chain/p > out/chain.log 2>&1; \
  echo \"rc=\$? \$((\$(date +%s)-s))s\" > out/CHAIN_DONE" < /dev/null > /dev/null 2>&1
echo LAUNCHED
"""


def make_pod_sh(height, stream):
    """The pod script: the boot checks, then the chain 1..height (the product host), or one stream (--stream)."""
    head, _, _ = POD_SH.partition('setsid -f bash -c "s=')
    if stream:
        return head.replace("rm -rf chain out; mkdir -p out", "rm -rf chain out; mkdir -p out chain") + POD_STREAM
    return POD_SH.replace("NN", str(height))


def keep(n):
    return (f"chain/state_{n}.json chain/history.bin chain/times.tsv chain/anchor_effective.json "
            f"chain/block_{n}.ovm* chain/block_{n - 1}.ovm* out")
BOOT_MARKERS = ("SHA_OK", "KEYS_OK", "CUDART_OK", "INPUTS_OK", "LAUNCHED")


def make_inputs(rundir, blocks):
    p = os.path.join(rundir, "inputs.tgz")
    with tarfile.open(p, "w:gz") as tf:
        for f in sorted(os.listdir(blocks)):
            tf.add(os.path.join(blocks, f), arcname=f)
    return p


def harvest(runner, pod, outdir, n, stream=None, tries=rc.HARVEST_TRIES):
    cmd = f"cd /workspace && tar czf e200.tgz --ignore-failed-read {'chain out' if stream else keep(n)} 2>/dev/null; sha256sum e200.tgz | cut -c1-64"
    os.makedirs(outdir, exist_ok=True)
    dest = os.path.join(outdir, "e200.tgz")
    for t in range(1, tries + 1):
        r = runner.ssh(pod, cmd, 600)
        want = (r.stdout or "").strip().splitlines()[-1:] if r.returncode == 0 else []
        c = runner.get(pod, "/workspace/e200.tgz", dest, 1800)
        if c.returncode == 0 and want and sha256_file(dest) == want[0]:
            # A second, independent copy before the pod is released (07.12.2026: one copy was all a run kept). A
            # failed second copy retries the whole harvest; the first good copy stays in place either way.
            dest2 = dest + ".copy2"
            c2 = runner.get(pod, "/workspace/e200.tgz", dest2, 1800)
            if c2.returncode != 0 or sha256_file(dest2) != want[0]:
                log(f"harvest: second copy FAILED (try {t} of {tries})")
                time.sleep(10)
                continue
            log(f"harvest: two copies, sha256 {want[0]}")
            with tarfile.open(dest, "r:gz") as tf:
                tf.extractall(outdir, members=[m for m in tf.getmembers() if not m.name.startswith("/")
                                               and ".." not in m.name.split("/") and (m.isreg() or m.isdir())])
            return True
        log(f"harvest: FAILED (try {t} of {tries})")
        time.sleep(10)
    return False


def main():
    p = argparse.ArgumentParser()
    for k in ("--card", "--engine-bin", "--keys", "--vk-pin", "--host", "--verifier", "--rundir"):
        p.add_argument(k, required=True)
    p.add_argument("--budget-usd", type=float, required=True)
    p.add_argument("--minutes", type=int, required=True)
    p.add_argument("--ssh-key", default=os.path.expanduser("~/.ssh/id_ed25519"))
    p.add_argument("--runpod-key", default=os.path.expanduser("~/.runpod.key"))
    p.add_argument("--blocks", default=BLOCKS, help="the block files (a regtest host takes regtest blocks)")
    p.add_argument("--height", type=int, default=N, help="prove 1..HEIGHT from genesis")
    p.add_argument("--stream", help="instead: prove this one input stream with hzengine (--keys: its image); "
                                     "--host is uploaded but not run")
    p.add_argument("--live", action="store_true")
    a = p.parse_args()
    os.makedirs(a.rundir, exist_ok=False)
    src = rc.local_source(a.engine_bin, a.keys, a.verifier, a.rundir, vk_pin=a.vk_pin)
    if not (os.path.isfile(a.host) and os.access(a.host, os.X_OK)):
        raise Refused(f"engine200: {a.host} is not an executable product host")
    if a.stream:
        sd = os.path.join(a.rundir, "stream")
        os.makedirs(sd)
        shutil.copyfile(a.stream, os.path.join(sd, "stream.bin"))
        a.blocks = sd
    inputs = make_inputs(a.rundir, a.blocks)
    pod_sh = os.path.join(a.rundir, "e200_pod.sh")
    with open(pod_sh, "w") as f:
        f.write(make_pod_sh(a.height, a.stream))
    hsha, xsha, isha = sha256_file(a.engine_bin), sha256_file(a.host), sha256_file(inputs)
    log(f"checks passed: image {src.image[:16]}, key pin {src.pin[:16]}, hzengine {hsha[:16]}, host {xsha[:16]}, "
        f"1..{a.height}, {len(os.listdir(a.blocks))} block files; card {a.card}, budget ${a.budget_usd}, {a.minutes} min")
    if not a.live:
        log("not --live: nothing rented")
        return 0
    api, runner = rc._api(a.runpod_key), rc.Ssh(a.ssh_key, a.rundir)
    tip_engine.install_signal_teardown()
    prefix = tip_engine.run_prefix().replace(tip_engine.PREFIX, PREFIX)
    state = {"card": a.card, "prefix": prefix, "image": src.image, "key_pin": src.pin, "hzengine": hsha, "host": xsha,
             "events": []}

    def event(what):
        state["events"].append([round(time.time(), 1), what])
        with open(os.path.join(a.rundir, "run.json"), "w") as f:
            json.dump(state, f, indent=1)

    pod_id, pod, outcome = None, None, "not started"
    try:
        event("create")
        info = api.deploy(prefix + "1", runner.pubkey, gpu_types=(a.card,), gpu_count=1, disk_gb=rc.DISK_GB)
        if info is None:
            outcome = "no capacity"
            log(f"no capacity for {a.card}: nothing rented")
            return 3
        pod_id = info["id"]
        if tip_session.is_protected(pod_id):
            raise Refused(f"engine200: the create answered a protected pod id {pod_id}")
        pod = sb.Pod(info, time.time())
        rate = rc.confirm_rate(api, pod_id, info.get("cost_per_hr"), time.sleep)
        run_s = rc.budget_seconds(a.budget_usd, rate, a.minutes)
        if run_s <= 0:
            outcome = "no price"
            raise Refused("engine200: the pod reported no price")
        deadline = pod.created + run_s
        state.update(pod_id=pod_id, usd_hr=rate, created=pod.created, deadline=deadline)
        event(f"rented {pod_id} at ${rate}/hr: {run_s // 60} min")
        log(f"pod {pod_id} at ${rate}/hr: stops by {time.strftime('%H:%M', time.localtime(deadline))}")
        while pod.ssh is None and time.time() < min(deadline, pod.created + rc.SSH_WAIT_S):
            pod.ssh = api.ssh_of(pod_id)
            if pod.ssh is None:
                time.sleep(10)
        if pod.ssh is None:
            outcome = "no ssh"
            raise Refused("engine200: no ssh port in time")
        up = runner.put(pod, [a.engine_bin, a.host, os.path.join(a.rundir, "keys.tgz"), inputs, pod_sh], "/workspace/")
        if up.returncode != 0:
            outcome = "upload failed"
            raise Refused(f"engine200: upload failed: {(up.stderr or '')[-200:]}")
        runner.ssh(pod, f"cd /workspace && mv -f {os.path.basename(a.engine_bin)} hzengine && "
                        f"mv -f {os.path.basename(a.host)} hazync-host; true")
        event("uploaded")
        b = runner.ssh(pod, f"cd /workspace && bash e200_pod.sh {hsha} {xsha} {src.pin} {isha} 2>&1 | tee boot.out",
                       rc.BOOT_TIMEOUT_S)
        lines = {ln.strip() for ln in (b.stdout or "").splitlines()}
        if not all(m in lines for m in BOOT_MARKERS):
            outcome = "boot refused"
            raise Refused(f"engine200: boot not accepted: {' '.join((b.stdout or '').split())[-300:]}")
        event("proving")
        outcome, last_ok, seen = "deadline", time.time(), -1
        while time.time() < deadline:
            time.sleep(POLL_S)
            r = runner.ssh(pod, "cd /workspace; grep -ac 'proved in' out/chain.log 2>/dev/null; "
                                "cat out/CHAIN_DONE 2>/dev/null; true", 30)
            if r.returncode != 0:
                if time.time() - last_ok > rc.LOST_S:
                    outcome = "pod lost"
                    break
                continue
            last_ok = time.time()
            out = (r.stdout or "").split()
            n = int(out[0]) if out and out[0].isdigit() else 0
            if n != seen:
                log(f"'proved in' lines: {n}")
                seen = n
            if any(w.startswith("rc=") for w in out):
                outcome = "chain done: " + " ".join(out[1:])
                break
        event(outcome)
        log(outcome)
        return 0 if outcome.startswith("chain done: rc=0") else 1
    except tip_engine.TeardownSignal as e:
        outcome = f"stopped by {e}"
        return 130
    except Refused as e:
        log(str(e))
        return 2
    finally:
        with rc._Teardown():
            if pod is not None and pod.ssh is not None:
                try:
                    runner.ssh(pod, tip_engine.kill_script(True), 60)
                except Exception as e:                                  # noqa: BLE001
                    log(f"could not stop the provers: {e}")
                try:
                    ok = harvest(runner, pod, os.path.join(a.rundir, "pod"), a.height, a.stream)
                    event("harvested" if ok else "HARVEST FAILED")
                except Exception as e:                                  # noqa: BLE001
                    log(f"harvest raised: {e}")
            rc._release(api, pod_id, prefix, time.sleep, state)
            state["outcome"] = outcome
            event("end")


if __name__ == "__main__":
    sys.exit(main())
