#!/usr/bin/env python3
"""The sponsor bot's ENGINE pod boot, run once on a real RunPod GPU (engine/BOARD_ENGINE.md, Open: "the engine pod boot on
a real pod"). Everything the pod gets is made by sponsor_bot.py's own functions; this script only drives them.

  build  (anywhere with gpg and the release key):  pod_boot_real.py build --tag v1.0.0-beta.1 --leaf <leaf_1.bin> --out D
         SshRunner.verify_manifest (gpg, GNUPGHOME), want.txt exactly as SshRunner.prepare cuts it from the verified
         manifest for release_files(engine=True), SshRunner.engine_key_pin (key tarball checked against the manifest, its
         vk.bin hashed; SPONSOR_BOT_ENGINE_VK_PIN must agree) and boot_script(tag, engine=True, vk_pin=...).
         prepare() itself is not called: it needs a live board's /api/meta and its tag check refuses a pre-release
         tag (see RESULTS.md).
  run    (where the RunPod key is):  pod_boot_real.py run --dir D --method-id <engine image id> --live
         sponsor_bot.RunPod (REST v2, SECURE cloud, sponsor_bot.IMAGE): the cheapest in-stock type of --types,
         refused if price x --minutes exceeds --budget-usd. Then SshRunner's own ssh/scp: boot_files() to /workspace/,
         `bash /workspace/boot.sh` (one attempt), output saved, boot_accepted() judged, extra facts harvested
         (nvidia-smi, ldd hzengine, gpu_smoke.log, engine.env), and the pod terminated (terminate_confirmed) in a
         finally, deadline or not. The RunPod key is read from RUNPOD_API_KEY_FILE and never printed.

leaf_1.bin: block 1's leaf bundle, cut by the release's own CPU host:
  HAZYNC_PREP_LEAF_BUNDLES=<dir> hazync-host-x86_64-linux-gnu libzync-prep 1 1 prover/testdata/libzync/mainnet genesis <out>
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
for p in (os.environ.get("SPONSOR_BOT_DIR"), os.path.normpath(os.path.join(HERE, "..", "..", "..", "coordinator"))):
    if p and os.path.isfile(os.path.join(p, "sponsor_bot.py")):
        sys.path.insert(0, p)
        break
os.environ.setdefault("HAZYNC_LIBZYNC", "1")
os.environ.setdefault("HAZYNC_SPONSOR_ENGINE", "1")
import sponsor_bot as sb  # noqa: E402

PREFIX = "hz-podboot-"


def log(m):
    print(f"[{time.strftime('%H:%M:%S', time.gmtime())}Z] {m}", flush=True)


def cmd_build(a):
    os.makedirs(a.out, exist_ok=True)
    r = sb.SshRunner(ssh_key="/nonexistent", bot_home=a.out, meta_url="", release=a.tag, workdir=a.out,
                     gnupghome=a.gnupghome)
    base = f"https://github.com/hazync/hazync/releases/download/{a.tag}/"
    import urllib.request
    for f in ("SHA256SUMS.txt", "SHA256SUMS.txt.asc"):
        sb.http_retry(lambda f=f: urllib.request.urlretrieve(base + f, os.path.join(a.out, f)), f"download {f}")
    if not r.verify_manifest():
        raise SystemExit("the release manifest's signature is not good")
    log("manifest: Good signature")
    files = sb.release_files(True)
    with open(os.path.join(a.out, "SHA256SUMS.txt")) as f:          # SshRunner.prepare's cut, unchanged
        want = [line for line in f if line.split() and line.split()[-1] in files]
    if len(want) != len(files):
        raise SystemExit(f"the manifest does not list all of {files}")
    with open(os.path.join(a.out, "want.txt"), "w") as f:
        f.write("".join(want))
    pin = r.engine_key_pin(a.tag)
    log(f"core key pin from the release: {pin}")
    shutil.copyfile(a.leaf, os.path.join(a.out, "leaf_1.bin"))
    with open(os.path.join(a.out, "boot.sh"), "w") as f:
        f.write(sb.boot_script(a.tag, engine=True, vk_pin=pin))
    for n in ("boot.sh", "want.txt", "leaf_1.bin"):
        log(f"{n} sha256 {hashlib.sha256(open(os.path.join(a.out, n), 'rb').read()).hexdigest()}")


def pick(api, types, budget, minutes):
    cat = api.gpu_catalog(stock=True)
    rows = []
    for g in cat:
        if g.get("id") not in types:
            continue
        avail = str(g.get("availability") or "NONE").upper()
        try:
            price = float((g.get("price") or {}).get("secure") or 0)
        except (TypeError, ValueError):
            price = 0.0
        log(f"catalogue {g.get('id')}: secure ${price}/hr, availability {avail}")
        if avail != "NONE" and price > 0:
            rows.append((price, g["id"]))
    rows.sort()
    ok = [(p, t) for p, t in rows if p * minutes / 60.0 <= budget]
    if not ok:
        raise SystemExit("no in-stock type fits the budget: nothing rented")
    return ok


def cmd_run(a):
    d = a.dir
    for n in ("boot.sh", "want.txt", "leaf_1.bin"):
        if not os.path.isfile(os.path.join(d, n)):
            raise SystemExit(f"{d}/{n} missing (run build first)")
    key = os.path.join(d, "id_ed25519")
    if not os.path.isfile(key):
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key], check=True)
    runner = sb.SshRunner(ssh_key=key, bot_home=d, meta_url="", workdir=d)
    runner.ssh_pubkey = open(key + ".pub").read().strip()
    api = sb.RunPod.from_env()
    choices = pick(api, a.types.split(","), a.budget_usd, a.minutes)
    if not a.live:
        log(f"dry run: would rent the first of {choices}")
        return 0
    t0 = time.monotonic()
    deadline = t0 + a.minutes * 60
    pod_id, gpu, cph = None, None, 0.0
    res = {"started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    try:
        for price, gt in choices:
            try:
                p = api.create_pod(PREFIX + str(int(time.time())), gt, runner.ssh_pubkey)
            except sb.RunPodError as e:
                log(f"{gt}: {e}")
                continue
            if p and p.get("id"):
                pod_id, gpu, cph = p["id"], gt, float(p.get("cost") or price)
                break
        if not pod_id:
            raise SystemExit("no type could be placed: nothing rented")
        res.update(pod=pod_id, gpu=gpu, cost_per_hr=cph)
        log(f"rented {pod_id} {gpu} ${cph}/hr ({sb.IMAGE})")

        class P:
            pass
        pod = P()
        while time.monotonic() < deadline:
            s = api.ssh_of(pod_id)
            if s and runner._ssh(type("X", (), {"ssh": s})(), "true", 30).returncode == 0:
                pod.ssh = s
                break
            time.sleep(15)
        if not getattr(pod, "ssh", None):
            raise SystemExit("no ssh before the deadline")
        res["ssh_ready_s"] = round(time.monotonic() - t0)
        log(f"ssh up after {res['ssh_ready_s']} s")
        ok = (runner._ssh(pod, "mkdir -p /workspace /root/.hazync-ids && chmod 700 /root/.hazync-ids").returncode == 0
              and runner._scp(pod, sb.boot_files(d, libzync=True), "/workspace/").returncode == 0)
        if not ok:
            raise SystemExit("ssh or scp failed")
        stop = threading.Event()

        def watch():
            while not stop.wait(60):
                r = runner._ssh(pod, "cd /workspace; ls; tail -2 gpu_smoke.log 2>/dev/null", 30)
                log("pod: " + " | ".join(r.stdout.split("\n")[-6:]))
                if time.monotonic() > deadline:
                    log("deadline passed during the boot")
        th = threading.Thread(target=watch, daemon=True)
        th.start()
        tb = time.monotonic()
        left = max(60, int(deadline - time.monotonic()) - 120)
        r = runner._run(["ssh", "-n", *runner._opts(), "-p", str(pod.ssh[1]), f"root@{pod.ssh[0]}",
                         "bash /workspace/boot.sh"], min(1200, left))
        stop.set()
        res["boot_s"] = round(time.monotonic() - tb)
        res["boot_rc"] = r.returncode
        open(os.path.join(d, "boot.out"), "w").write(r.stdout)
        open(os.path.join(d, "boot.err"), "w").write(r.stderr)
        log(f"boot rc={r.returncode} in {res['boot_s']} s; stdout:\n{r.stdout}\n--- stderr tail:\n{r.stderr[-2000:]}")
        lines = {x.strip() for x in r.stdout.splitlines()}
        res["markers"] = {m: m in lines for m in sb.BOOT_MARKERS_ENGINE}
        res["mid"] = next((x[4:] for x in lines if x.startswith("MID=")), None)
        res["boot_accepted"] = sb.boot_accepted(r.stdout, a.method_id, engine=True)
        extra = runner._ssh(pod, "cd /workspace; nvidia-smi --query-gpu=name,driver_version,compute_cap --format=csv; "
                                 "echo ---ldd; ldd hazync-engine-x86_64-linux-gnu-cuda; echo ---engine.env; cat engine.env; "
                                 "echo ---gpu_smoke.log; cat gpu_smoke.log; echo ---ls; ls -la /workspace "
                                 "/usr/local/cuda-12.9/targets/x86_64-linux/lib 2>&1", 120)
        open(os.path.join(d, "harvest.txt"), "w").write(extra.stdout + extra.stderr)
        log("harvest:\n" + extra.stdout[-6000:])
    finally:
        if pod_id:
            gone = sb.terminate_confirmed(api, pod_id)
            res["terminated_confirmed"] = gone
            res["wall_s"] = round(time.monotonic() - t0)
            res["cost_usd_est"] = round(cph * res["wall_s"] / 3600.0, 4)
            log(f"terminate {pod_id}: confirmed={gone}; wall {res['wall_s']} s, ~${res['cost_usd_est']}")
        mine = [p for p in api.pods() if p["name"].startswith(PREFIX) and (p.get("status") or "") != "TERMINATED"]
        res["left_pods"] = [p["id"] for p in mine]
        log(f"{PREFIX}* pods left: {res['left_pods']}")
        json.dump(res, open(os.path.join(d, "result.json"), "w"), indent=1)
    log("PASS" if res.get("boot_accepted") else "FAIL")
    return 0 if res.get("boot_accepted") else 1


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--tag", required=True)
    b.add_argument("--leaf", required=True)
    b.add_argument("--out", required=True)
    b.add_argument("--gnupghome", default=os.path.expanduser("~/.gnupg"))
    r = sub.add_parser("run")
    r.add_argument("--dir", required=True)
    r.add_argument("--method-id", required=True)
    r.add_argument("--types", default="NVIDIA A40,NVIDIA RTX A6000,NVIDIA RTX A5000,NVIDIA L40S")
    r.add_argument("--budget-usd", type=float, default=0.50)
    r.add_argument("--minutes", type=float, default=25)
    r.add_argument("--live", action="store_true")
    a = ap.parse_args()
    if a.cmd == "build":
        if not re.fullmatch(r"[0-9a-f]{64}", os.environ.get("SPONSOR_BOT_ENGINE_VK_PIN", "x")):
            raise SystemExit("set SPONSOR_BOT_ENGINE_VK_PIN to the published core pin")
        return cmd_build(a)
    return cmd_run(a)


if __name__ == "__main__":
    sys.exit(main() or 0)
