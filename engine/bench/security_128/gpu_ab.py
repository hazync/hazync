#!/usr/bin/env python3
"""EXPERIMENT (branch exp/security-128; never a release): ONE GPU pod proves one block under TWO keys sets with the
SAME CUDA hzengine, interleaved, so the host (which moves a PRO 6000 time by up to 1.3-1.4x, proving_variance) cancels:
arm A = production keys (the release's), arm B = exp-max keys (engine/host/src/security.rs). The plan:
~/libzync-gpu/private/SECURITY_128_PLAN_05.12.2026.md and engine/results/security_128/RESULTS.md.

    gpu_ab.py run --cards "<id>|<id>" --engine-bin <CUDA hzengine> --verifier <CPU hzengine of this branch> \
        --keys-a <production keys> --bundle-a <dir: blocks.tsv + export/h<H>> \
        --keys-b <exp-max keys>   --bundle-b <dir> --height H --rounds 5 --budget-usd 3 --minutes 35 --rundir R [--live]

Everything that spends money is engine/bench/era/run_card.py's (imported, not copied): the price from the catalogue
(secure), the pod's own price, the budget/deadline rule (fold_rent), the signal teardown, the prefix release
(sponsor_bot.release_until_clean), the sha-checked fetch, the local verification under each arm's pinned key. The
create is sponsor_bot.RunPod.deploy, the one SECURE deploy path (coordinator/test_pod_cloud_type.py).

What this adds, and only this:
  * two arms: each arm's keys tarball and bundle, staged with run_card.local_source / read_bundle; the pod boots each
    arm with run_card's pod_boot.sh in its own directory (/workspace/A, /workspace/B; the warm-up of each = the
    plan's untimed warm-up), arm B with HZ_SECURITY_PROFILE=exp-max;
  * the timed loop is engine/bench/security_128/cpu_compare.sh with MODE=gpu (A B A B ..., prove_loop.sh per proof);
  * the binary is uploaded gzipped (the laptop's upload is ~0.6 MB/s) and its SHA-256 checked after unpacking;
  * SETUP LIMIT: no ssh 10 min after the create, or both arms not booted 10 min after the upload: given up (released);
  * the teardown is unconditional (try/finally): stop the provers, harvest everything (4 tries, sha-checked), check
    the files are here, THEN release by prefix, then list the account's pods and say what is left.
Without --live: every check, the catalogue price, and the plan; nothing is rented.
"""
import argparse
import base64
import gzip
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ERA = os.path.normpath(os.path.join(HERE, "..", "era"))
sys.path.insert(0, ERA)
import run_card as rc       # noqa: E402  (imports coordinator/: fold_rent, sponsor_bot, tip_engine, tip_session)

sb, tip_engine, tip_session, fold_rent = rc.sb, rc.tip_engine, rc.tip_session, rc.fold_rent

PREFIX = "hz-sec128-"
POLL_S = 30
SETUP_LIMIT_S = 10 * 60             # setup = ssh wait, then (again) layout + both boots after the upload: 10 min each
UPLOAD_TIMEOUT_S = 15 * 60
BOOT_TIMEOUT_S = 12 * 60            # both boots together (each: checks + one untimed warm-up proof)
HARVEST_TRIES = 4
PRO6000 = ("NVIDIA RTX PRO 6000 Blackwell Workstation Edition", "NVIDIA RTX PRO 6000 Blackwell Server Edition")
ARMS = (("A", "production"), ("B", "exp-max"))
EXPORT_FILES = ("chunks", "method_id", "agg.in", "trie.in", "trie.r0journal", "agg.r0journal", "predicted_cost")


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def env_for(profile):
    e = dict(os.environ)
    e.pop("HZ_SECURITY_PROFILE", None)
    if profile != "production":
        e["HZ_SECURITY_PROFILE"] = profile
    return e


def runner_for(profile):
    """subprocess.run with the arm's HZ_SECURITY_PROFILE (the branch's hzengine checks the guest's CHILD_DAG_COMMIT
    of that profile; `key` itself does not need it, `verify` does)."""
    def run(argv, **kw):
        return subprocess.run(argv, env=env_for(profile), **kw)
    return run


def make_bundle(src_dir, keys_dir, height, out):
    """A run_card-readable bundle (MANIFEST with the image, blocks.tsv, export/h<H>) from an unpacked export dir."""
    name = f"h{height}"
    if not os.path.isfile(os.path.join(src_dir, "export", name, "agg.in")):
        raise rc.Refused(f"gpu_ab: {src_dir} has no export/{name}/agg.in")
    img = rc.image_id(keys_dir)
    mid = open(os.path.join(src_dir, "export", name, "method_id"), "rb").read().hex()
    stage = out + ".d"
    shutil.rmtree(stage, ignore_errors=True)
    os.makedirs(stage)
    with open(os.path.join(stage, "MANIFEST"), "w") as f:
        f.write(f"made {time.strftime('%d.%m.%Y %H:%M', time.gmtime())} UTC by gpu_ab.py\nimage {img}\n")
        if mid != img:
            f.write(f"note method_id is not the image id: {mid[:16]}\n")
    with open(os.path.join(stage, "blocks.tsv"), "w") as f:
        f.write(f"name\theight\n{name}\t{height}\n")
    with tarfile.open(out, "w:gz") as tf:
        tf.add(os.path.join(stage, "MANIFEST"), arcname="MANIFEST")
        tf.add(os.path.join(stage, "blocks.tsv"), arcname="blocks.tsv")
        # the export's inputs only (variance_run.py's list), not the export server's work dir
        xd = os.path.join(src_dir, "export", name)
        for f in sorted(os.listdir(xd)):
            if f in EXPORT_FILES or (f.startswith("chunk_") and f.endswith((".in", ".r0journal", ".cycles"))):
                tf.add(os.path.join(xd, f), arcname=f"export/{name}/{f}")
    shutil.rmtree(stage)
    return rc.read_bundle(out)


def stage(a, rundir):
    """Both arms checked and staged: keys (pin derived and checked), bundle (image = keys' image), one binary."""
    arms = {}
    for tag, profile in ARMS:
        d = os.path.join(rundir, tag)
        os.makedirs(d)
        keys, bdir = (a.keys_a, a.bundle_a) if tag == "A" else (a.keys_b, a.bundle_b)
        src = rc.local_source(a.engine_bin, keys, a.verifier, d, build_txt=a.engine_build, run=runner_for(profile))
        blocks, manifest, bsha = make_bundle(bdir, keys, a.height, os.path.join(d, "bundle.tgz"))
        if manifest.get("image") != src.image:
            raise rc.Refused(f"gpu_ab: arm {tag}: the bundle's image is not the keys' image. Nothing rented.")
        # the upload names (keysA.tgz, bundleB.tgz, ...): the pod moves them into its arm's directory
        for f in ("keys", "bundle"):
            shutil.copy(os.path.join(d, f + ".tgz"), os.path.join(d, f + tag + ".tgz"))
        arms[tag] = {"profile": profile, "src": src, "bsha": bsha, "dir": d}
        log(f"arm {tag} ({profile}): image {src.image[:16]}, pin {src.pin[:16]}, bundle {bsha[:16]}")
    if arms["A"]["src"].image == arms["B"]["src"].image:
        raise rc.Refused("gpu_ab: both arms have the same image: that is not an A/B. Nothing rented.")
    want_a = a.expect_pin_a
    if want_a and arms["A"]["src"].pin != want_a:
        raise rc.Refused(f"gpu_ab: arm A's pin is not {want_a[:16]}. Nothing rented.")
    gz = os.path.join(rundir, "hzengine.gz")
    with open(a.engine_bin, "rb") as fi, gzip.open(gz, "wb", compresslevel=6) as fo:
        shutil.copyfileobj(fi, fo, 1 << 20)
    log(f"binary {rc.sha256_file(a.engine_bin)[:16]} gzipped to {os.path.getsize(gz) >> 20} MiB for the upload")
    return arms, gz


def pick_card(api, cards):
    """The cheapest SECURE listing among the cards that RunPod lists with stock (availability not NONE)."""
    cat = {g.get("id"): g for g in api.gpu_catalog(stock=True)}
    best = None
    for c in cards:
        g = cat.get(c)
        if not g:
            log(f"{c}: not listed")
            continue
        price = float((g.get("price") or {}).get("secure") or 0)
        stock = g.get("availability") or "?"
        log(f"{c}: secure ${price}/hr, stock {stock}")
        if price <= 0 or stock == "NONE":
            continue
        if best is None or price < best[1]:
            best = (c, price)
    if best is None:
        raise rc.Refused("gpu_ab: no PRO 6000 listing with a secure price and stock. Nothing rented.")
    return best


def kill_all_cmd():
    """Stop the loop and every prover on the pod (base64, so no pattern is in the remote shell's argv)."""
    body = ("for p in $(pgrep -f cpu_compare.sh) $(pgrep -f prove_loop.sh); do kill -9 $p 2>/dev/null; done\n"
            "for p in $(pgrep -f hzengine); do kill -9 $p 2>/dev/null; done\necho KILLED\n")
    blob = base64.b64encode(body.encode()).decode()
    return f"echo {blob} | base64 -d > /tmp/hzkill.sh && sh /tmp/hzkill.sh; rm -f /tmp/hzkill.sh"


HARVEST_SEL = "out run.log bootA.out bootB.out A/warmup.log B/warmup.log"


def fetch_all(runner, pod, outdir, tries=HARVEST_TRIES, sleep=time.sleep):
    """Pack the evidence on the pod, copy it here, check the sha256 against the pod's, unpack. True on success."""
    cmd = (f"cd /workspace && tar czf harvest.tgz --ignore-failed-read {HARVEST_SEL} 2>/dev/null; "
           "sha256sum harvest.tgz | cut -c1-64")
    os.makedirs(outdir, exist_ok=True)
    dest = os.path.join(outdir, "harvest.tgz")
    for t in range(1, tries + 1):
        r = runner.ssh(pod, cmd, 300)
        want = (r.stdout or "").strip().splitlines()[-1:] if r.returncode == 0 else []
        c = runner.get(pod, "/workspace/harvest.tgz", dest, 900)
        if c.returncode == 0 and want and os.path.isfile(dest) and rc.sha256_file(dest) == want[0]:
            with tarfile.open(dest, "r:gz") as tf:
                safe = [m for m in tf.getmembers() if not m.name.startswith("/") and ".." not in m.name.split("/")
                        and (m.isreg() or m.isdir())]
                tf.extractall(outdir, members=safe)
            return True
        log(f"harvest: FAILED (try {t} of {tries})")
        if t < tries:
            sleep(10)
    return False


def proofs_here(outdir, height):
    """{(profile, round): path} of every .hze harvested."""
    got = {}
    for _, profile in ARMS:
        base = os.path.join(outdir, "out", profile)
        if not os.path.isdir(base):
            continue
        for r in sorted(os.listdir(base)):
            p = os.path.join(base, r, f"h{height}.hze")
            if re.fullmatch(r"r\d+", r) and os.path.isfile(p):
                got[(profile, r)] = p
    return got


def live(a, api, runner, arms, gz, card, rundir, clock=time.time, sleep=time.sleep):
    tip_engine.install_signal_teardown()
    prefix = tip_engine.run_prefix().replace(tip_engine.PREFIX, PREFIX)
    hsha = rc.sha256_file(a.engine_bin)
    state = {"card": card, "prefix": prefix, "budget_usd": a.budget_usd, "minutes": a.minutes, "height": a.height,
             "rounds": a.rounds, "hzengine_sha256": hsha, "events": [],
             "arms": {t: {"profile": v["profile"], "image": v["src"].image, "pin": v["src"].pin,
                          "bundle_sha256": v["bsha"]} for t, v in arms.items()}}
    pod_dir = os.path.join(rundir, "pod")

    def save():
        with open(os.path.join(rundir, "run.json"), "w") as f:
            json.dump(state, f, indent=1)

    def event(what):
        state["events"].append([round(clock(), 1), what])
        save()
        log(what)

    save()
    pod_id, pod, outcome = None, None, "not started"
    try:
        event("create")
        info = api.deploy(prefix + "1", runner.pubkey, gpu_types=(card,), gpu_count=1, disk_gb=rc.DISK_GB)
        if info is None:
            outcome = "no capacity"
            return 3
        pod_id = info["id"]
        if tip_session.is_protected(pod_id):
            raise rc.Refused(f"gpu_ab: the create answered a protected pod id {pod_id}")
        pod = sb.Pod(info, clock())
        state.update(pod_id=pod_id, created=pod.created)
        rate = rc.confirm_rate(api, pod_id, info.get("cost_per_hr"), sleep)
        state["usd_hr"] = rate
        run_s = rc.budget_seconds(a.budget_usd, rate, a.minutes)
        if run_s <= 0:
            outcome = "refused: the pod reported no price"
            raise rc.Refused("gpu_ab: the pod reported no price; an unknown price is not a free pod")
        deadline = pod.created + run_s
        setup_end = min(deadline, pod.created + SETUP_LIMIT_S)
        state["deadline"] = deadline
        event(f"rented {pod_id} ({card}) at ${rate}/hr: stops within {run_s // 60} min, setup limit "
              f"{SETUP_LIMIT_S // 60} min")
        while pod.ssh is None and clock() < setup_end:
            pod.ssh = api.ssh_of(pod_id)
            if pod.ssh is None:
                sleep(10)
        if pod.ssh is None:
            outcome = "no ssh within the setup limit"
            raise rc.Refused("gpu_ab: no ssh port within the setup limit")
        event(f"ssh {pod.ssh[0]}:{pod.ssh[1]}")
        files = [os.path.join(ERA, "pod_boot.sh"), os.path.join(ERA, "prove_loop.sh"),
                 os.path.join(HERE, "cpu_compare.sh"), gz]
        files += [os.path.join(v["dir"], f + t + ".tgz") for t, v in arms.items() for f in ("keys", "bundle")]
        t_up = clock()
        up = runner.put(pod, files, "/workspace/", timeout=int(max(60, min(UPLOAD_TIMEOUT_S, deadline - clock()))))
        if up.returncode != 0:
            outcome = "upload failed"
            raise rc.Refused(f"gpu_ab: upload failed: {(up.stderr or '')[-200:]}")
        # the setup limit counts from the end of the upload (10 min for layout, boots and warm-ups), never past the
        # budget's deadline
        setup_end = min(deadline, clock() + SETUP_LIMIT_S)
        event(f"uploaded in {clock() - t_up:.0f} s")
        lay = ("cd /workspace && mkdir -p engine/bench/era engine/bench/security_128 A B && "
               "mv -f prove_loop.sh engine/bench/era/ && cp -f pod_boot.sh engine/bench/era/ && "
               "mv -f cpu_compare.sh engine/bench/security_128/ && gzip -dc hzengine.gz > hzengine && rm -f hzengine.gz && "
               f"test \"$(sha256sum hzengine | cut -c1-64)\" = {hsha} && "
               "ln -f hzengine A/hzengine && ln -f hzengine B/hzengine && "
               "mv -f keysA.tgz A/keys.tgz && mv -f bundleA.tgz A/bundle.tgz && "
               "mv -f keysB.tgz B/keys.tgz && mv -f bundleB.tgz B/bundle.tgz && echo LAYOUT_OK")
        r = runner.ssh(pod, lay, 300)
        if "LAYOUT_OK" not in (r.stdout or ""):
            outcome = "layout failed"
            raise rc.Refused(f"gpu_ab: pod layout failed: {(r.stdout or '')[-200:]} {(r.stderr or '')[-200:]}")
        for t, v in arms.items():
            prof = "" if v["profile"] == "production" else f"HZ_SECURITY_PROFILE={v['profile']} "
            cmd = (f"cd /workspace && {prof}WORKSPACE=/workspace/{t} bash pod_boot.sh local {v['src'].pin} "
                   f"{v['bsha']} {hsha} 2>&1 | tee boot{t}.out")
            b = runner.ssh(pod, cmd, int(max(60, min(BOOT_TIMEOUT_S, setup_end - clock()))))
            state[f"boot{t}"] = (b.stdout or "")[-600:]
            if not rc.boot_accepted(b.stdout):
                outcome = f"boot {t} refused"
                raise rc.Refused(f"gpu_ab: arm {t} boot not accepted: {' '.join((b.stdout or '').split())[-300:]}")
            event(f"booted {t}: {' '.join(ln for ln in (b.stdout or '').splitlines() if ln.startswith('warmup'))}")
        if clock() > setup_end:
            outcome = "setup over the limit"
            raise rc.Refused("gpu_ab: setup took longer than the limit")
        launch = ("cd /workspace && . A/engine.env && MODE=gpu HZENGINE=/workspace/A/hzengine "
                  "KEYS_PRODUCTION=/workspace/A/keys KEYS_EXP=/workspace/B/keys BUNDLE_PRODUCTION=/workspace/A/bundle "
                  f"BUNDLE_EXP=/workspace/B/bundle setsid -f bash engine/bench/security_128/cpu_compare.sh {a.height} "
                  f"{a.rounds} /workspace/out >> run.log 2>&1 < /dev/null; exit 0")
        if runner.ssh(pod, launch).returncode != 0:
            outcome = "launch failed"
            raise rc.Refused("gpu_ab: could not start the A/B loop")
        event("proving")
        seen, last_ok, outcome = 0, clock(), "deadline"
        total = 2 * a.rounds
        while clock() < deadline:
            sleep(POLL_S)
            q = runner.ssh(pod, "cd /workspace && ls out/*/r*/RUN_DONE 2>/dev/null | wc -l; "
                                "test -f out/summary.tsv && echo __DONE__; tail -1 run.log; true", 30)
            if q.returncode != 0:
                if clock() - last_ok > rc.LOST_S:
                    outcome = "pod lost"
                    break
                continue
            last_ok = clock()
            lines = (q.stdout or "").splitlines()
            n = int(lines[0]) if lines and lines[0].strip().isdigit() else seen
            if n != seen:
                seen = n
                event(f"{n} of {total} proofs done; {lines[-1][:160] if lines else ''}")
                if deadline - clock() > 300:
                    fetch_all(runner, pod, pod_dir, tries=1, sleep=sleep)
            if "__DONE__" in (q.stdout or ""):
                outcome = "all proofs done"
                break
        event(outcome)
        return 0
    except tip_engine.TeardownSignal as e:
        outcome = f"stopped by {e}"
        return 130
    except rc.Refused as e:
        log(str(e))
        return 2
    finally:
        with rc._Teardown():
            if pod is not None and pod.ssh is not None:
                try:
                    runner.ssh(pod, kill_all_cmd(), 60)
                except Exception as e:                                  # noqa: BLE001
                    log(f"could not stop the provers: {e}")
                try:
                    ok = fetch_all(runner, pod, pod_dir, sleep=sleep)
                    got = proofs_here(pod_dir, a.height)
                    state["harvest"] = f"{'ok' if ok else 'FAILED'}; {len(got)} proofs here"
                    event(f"harvest {state['harvest']} ({pod_dir})")
                except Exception as e:                                  # noqa: BLE001
                    log(f"⛔ harvest raised: {e}")
            rc._release(api, pod_id, prefix, sleep, state, clock)
            try:
                left = [p for p in api.pods() if (p.get("status") or "") != "TERMINATED"]
                state["account_pods_after"] = [[p.get("id"), p.get("name"), p.get("status")] for p in left]
                mine = [p for p in left if (p.get("name") or "").startswith(PREFIX)]
                log(f"account after release: {len(left)} pod(s) listed, {len(mine)} of this experiment "
                    f"{'⛔⛔ TERMINATE BY HAND' if mine else '(none)'}")
            except Exception as e:                                      # noqa: BLE001
                log(f"⛔ could not list the account's pods after the release: {e}")
            state["outcome"] = outcome
            save()


def verify_local(arms, pod_dir, height):
    """Every harvested proof verified HERE under its own arm's keys (whose key file is that arm's pin)."""
    out = {}
    for (profile, r), p in sorted(proofs_here(pod_dir, height).items()):
        v = next(x for x in arms.values() if x["profile"] == profile)
        res = rc.verify_here(v["src"], os.path.dirname(p), [f"h{height}"], run=runner_for(profile))
        out[f"{profile}/{r}"] = res.get(f"h{height}")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--cards", default="|".join(PRO6000))
    r.add_argument("--engine-bin", required=True)
    r.add_argument("--engine-build")
    r.add_argument("--verifier", required=True)
    r.add_argument("--keys-a", required=True)
    r.add_argument("--bundle-a", required=True)
    r.add_argument("--keys-b", required=True)
    r.add_argument("--bundle-b", required=True)
    r.add_argument("--expect-pin-a", default="550a26cfe07426f174e07487a736d664f4bf469ea9554b3068c9538e00ade753")
    r.add_argument("--height", type=int, required=True)
    r.add_argument("--rounds", type=int, default=5)
    r.add_argument("--budget-usd", type=float, required=True)
    r.add_argument("--minutes", type=int, required=True)
    r.add_argument("--ssh-key", default=os.path.expanduser("~/.ssh/id_ed25519"))
    r.add_argument("--runpod-key", default=os.environ.get("RUNPOD_API_KEY_FILE", os.path.expanduser("~/.runpod.key")))
    r.add_argument("--rundir", required=True)
    r.add_argument("--live", action="store_true")
    a = ap.parse_args(argv)
    if a.budget_usd <= 0 or a.minutes <= 0 or a.minutes > 35 or a.budget_usd > 3.0:
        raise SystemExit("gpu_ab: --budget-usd in (0, 3] and --minutes in (0, 35] (the approved caps)")
    if not (os.path.isfile(a.ssh_key) and os.path.isfile(a.ssh_key + ".pub")):
        raise SystemExit(f"gpu_ab: the ssh key {a.ssh_key} or its .pub is missing")
    os.makedirs(a.rundir, exist_ok=False)
    arms, gz = stage(a, a.rundir)
    if a.engine_build:
        arch = rc._arch_of(open(a.engine_build).read())
        if arch and "120" not in arch:
            raise rc.Refused("gpu_ab: the binary has no sm_120 (PRO 6000). Nothing rented.")
    api = rc._api(a.runpod_key)
    card, price = pick_card(api, [c.strip() for c in a.cards.split("|") if c.strip()])
    stop = min(a.minutes, int(fold_rent.seconds_for_budget(a.budget_usd, price) / 60))
    log(f"checks passed: {card} at ${price}/hr secure; 2 warm-ups + {2 * a.rounds} timed proofs of h{a.height}; "
        f"the pod stops within {stop} min (~${price * stop / 60:.2f} at most)")
    if not a.live:
        print("gpu_ab: dry run (no --live): nothing rented")
        return 0
    runner = rc.Ssh(a.ssh_key, a.rundir)
    code = live(a, api, runner, arms, gz, card, a.rundir)
    pod_dir = os.path.join(a.rundir, "pod")
    verified = verify_local(arms, pod_dir, a.height)
    with open(os.path.join(a.rundir, "verified_here.json"), "w") as f:
        json.dump(verified, f, indent=1)
    for k, val in sorted(verified.items()):
        log(f"here: {k}: {val}")
    good = sum(1 for x in verified.values() if x == "ok")
    log(f"{good} of {2 * a.rounds} timed proofs verified here under their own pinned key")
    return code if code else (0 if good == 2 * a.rounds else 1)


if __name__ == "__main__":
    raise SystemExit(main())
