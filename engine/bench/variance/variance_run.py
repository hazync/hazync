#!/usr/bin/env python3
"""Proving-time variance: ONE block proved N times in a row on ONE pod, with the era runner (engine/bench/era/run_card.py)
doing everything that spends money (rent, boot, prove loop, harvest, release by prefix, verify here under the pin).
engine/results/proving_variance/RESULTS.md is what it was for.

    variance_run.py bundle --export <engine-export dir> --height H --keys <image keys> --out b.tgz
    variance_run.py run --card "<RunPod id>" --bundle b.tgz --reps N --tag vX --keys <keys> --verifier <CPU hzengine> \
        --budget-usd X --minutes M --rundir R [--live]

What differs from run_card.py run, and why:
  * The bundle holds the export ONCE, as r01; the pod copies it to r02..rN before the prove loop starts (the laptop's
    upload is slow, so N copies would bill pod minutes for nothing). blocks.tsv lists r01..rN, so prove_loop.sh proves
    the same inputs N times, one after another, each timed on its own. The warm-up of pod_boot.sh proves r01 once
    before (not timed), as in the era runs.
  * The release (v1.0.0-beta.2) has no signed SHA256SUMS.txt, so run_card's release path (gpg) cannot be used. The pod
    still fetches the CUDA hzengine and the key tarball from the GitHub release and checks each against want.txt; here
    want.txt is the SHA-256 GitHub records for each asset (the release API's `digest`), and the key tarball and the CPU
    verifier downloaded here must match those digests too.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "era"))
import run_card as rc  # noqa: E402

REPO_SLUG = "hazync/hazync"
EXPORT_FILES = ("chunks", "method_id", "agg.in", "trie.in", "trie.r0journal", "agg.r0journal", "predicted_cost")


def names(reps):
    return [f"r{i:02d}" for i in range(1, reps + 1)]


def cmd_bundle(a):
    img = rc.image_id(a.keys)
    with tempfile.TemporaryDirectory() as t:
        d = os.path.join(t, "export", "r01")
        os.makedirs(d)
        for f in sorted(os.listdir(a.export)):
            if f in EXPORT_FILES or (f.startswith("chunk_") and f.endswith((".in", ".r0journal", ".cycles"))):
                shutil.copy(os.path.join(a.export, f), d)
        if not os.path.isfile(os.path.join(d, "agg.in")):
            raise SystemExit("bundle: the export has no agg.in")
        chunks = open(os.path.join(d, "chunks")).read().strip()
        cost = sum(int(open(os.path.join(d, f)).read().split()[0]) for f in os.listdir(d) if f.endswith(".cycles"))
        cols = "name\theight\tgroup\twhy\tinputs\tchunks\tpredicted_cost\tchunk_engine_cost\taggregate_exec_cycles\n"
        with open(os.path.join(t, "blocks.tsv"), "w") as f:
            f.write(cols)
            for n in names(a.reps):
                f.write(f"{n}\t{a.height}\tvariance\tthe same inputs, proved again\t{a.inputs}\t{chunks}\t\t{cost}\t\n")
        mid = open(os.path.join(d, "method_id"), "rb").read().hex()
        with open(os.path.join(t, "MANIFEST"), "w") as f:
            f.write(f"made {time.strftime('%d.%m.%Y %H:%M', time.gmtime())} UTC by variance_run.py\n")
            f.write(f"image {img}\n")
            if mid != img:
                f.write(f"note method_id is not the image id: {mid[:16]}\n")
            f.write(f"export {a.export} height {a.height}, once as r01; rows r01..r{a.reps:02d} (the pod copies it)\n")
        with tarfile.open(a.out, "w:gz") as tf:
            for n in ("MANIFEST", "blocks.tsv", "export"):
                tf.add(os.path.join(t, n), arcname=n)
    print(f"bundle {a.out}: {os.path.getsize(a.out)} bytes, sha256 {rc.sha256_file(a.out)}, image {img[:16]}")


def asset_digests(tag):
    out = subprocess.run(["gh", "api", f"repos/{REPO_SLUG}/releases/tags/{tag}", "-q",
                          '.assets[] | "\\(.digest) \\(.name)"'], capture_output=True, text=True, check=True).stdout
    d = {}
    for ln in out.splitlines():
        dig, _, name = ln.partition(" ")
        if dig.startswith("sha256:"):
            d[name] = dig[7:]
    return d


def release_source(tag, keys, verifier, rundir, build_txt):
    dig = asset_digests(tag)
    for n in rc.RELEASE_FILES + ("hazync-engine-x86_64-linux-gnu",):
        if n not in dig:
            raise rc.Refused(f"variance: {tag} lists no digest for {n}")
    if rc.sha256_file(verifier) != dig["hazync-engine-x86_64-linux-gnu"]:
        raise rc.Refused("variance: the local verifier is not the release's CPU hzengine")
    pin = rc.sha256_file(os.path.join(keys, "vk.bin"))
    with open(os.path.join(rundir, "want.txt"), "w") as f:
        f.write("".join(f"{dig[n]}  {n}\n" for n in rc.RELEASE_FILES))
    stage = os.path.join(rundir, "keys")
    shutil.copytree(keys, stage)
    arch = rc._arch_of(open(build_txt).read()) if build_txt else None
    print(f"source {tag}: CUDA hzengine {dig[rc.RELEASE_FILES[0]]}, keys {dig[rc.RELEASE_FILES[1]]}, pin {pin}")
    return rc.Source("release", pin, rc.image_id(stage), stage, verifier, upload=[os.path.join(rundir, "want.txt")],
                     want=os.path.join(rundir, "want.txt"), tag=tag, cuda_arch=arch)


def cmd_run(a):
    os.makedirs(a.rundir, exist_ok=False)
    blocks, manifest, bsha = rc.read_bundle(a.bundle)
    if [b["name"] for b in blocks] != names(a.reps):
        raise rc.Refused(f"variance: the bundle lists {len(blocks)} rows, --reps is {a.reps}")
    src = release_source(a.tag, a.keys, a.verifier, a.rundir, a.engine_build)
    # the keys tarball the pod fetches must be the keys here (the pin checked on the pod is this one)
    if manifest.get("image") != src.image:
        raise rc.Refused("variance: the bundle's image is not the keys' image. Nothing rented.")
    if rc.arch_ok(a.card, src.cuda_arch) is False:
        raise rc.Refused("variance: the binary has no sm for this card. Nothing rented.")
    api = rc._api(a.runpod_key)
    price = rc.catalogue_price(api.gpu_catalog(), a.card)
    rc.log(f"checks passed: {a.reps} proofs of one block, image {src.image[:16]}, pin {src.pin[:16]}, {a.card} listed "
           f"at ${price}/hr (secure)")
    if not a.live:
        print("variance: dry run (no --live): nothing rented")
        return 0
    copies = " ".join(names(a.reps)[1:])
    base_launch = rc.launch_cmd
    rc.launch_cmd = lambda pin, workdir="/workspace": (
        f"cd {workdir}/bundle/export && for n in {copies}; do rm -rf $n && cp -r r01 $n || exit 1; done; "
        + base_launch(pin, workdir))
    if a.cloud != "SECURE":
        # sponsor_bot always sends SECURE; this run asks for the other pool on purpose (the user's call, 04.12.2026)
        base_create = api.create_pod

        def create_pod(name, gpu_type, ssh_pubkey, ports=("22/tcp",), disk_gb=40, gpu_count=1):
            body = {"name": name, "cloud": "SECURE", "gpu": {"id": gpu_type, "count": int(gpu_count)},
                    "image": rc.sb.IMAGE, "disk": int(disk_gb), "ports": list(ports), "env": {"PUBLIC_KEY": ssh_pubkey}}
            # The deliberate waiver, kept visible (coordinator/test_pod_cloud_type.py checks the literal above): only
            # an explicit --cloud other than SECURE reaches this line.
            body["cloud"] = a.cloud
            return api._req("POST", "/pods", body)
        api.create_pod = create_pod
        rc.log(f"cloud {a.cloud} (secure-only rule waived for this run; base create {base_create.__name__})")
    avoid = set()
    if a.avoid_hosts and os.path.isfile(a.avoid_hosts):
        avoid = {ln.split()[0] for ln in open(a.avoid_hosts) if ln.strip() and not ln.startswith("#")}
    runner = rc.Ssh(a.ssh_key, a.rundir)
    base_put, seen = runner.put, {}

    def put(pod, paths, dest, timeout=1800):
        # the host's identity BEFORE anything is uploaded or timed: an already measured host is released at once
        if not seen:
            raw = api.pod_raw(pod.id) or {}
            ident = {k: raw.get(k) for k in ("machineId", "publicIp", "dataCenterId", "machine", "cloudType",
                                             "costPerHr", "gpu") if k in raw}
            ident["ssh"] = list(pod.ssh)
            ident["keys"] = sorted(raw)
            seen.update(ident)
            with open(os.path.join(a.rundir, "host.json"), "w") as f:
                json.dump(ident, f, indent=1)
            ids = {str(x) for x in (raw.get("machineId"), raw.get("publicIp"), pod.ssh[0]) if x}
            rc.log(f"host: machineId {raw.get('machineId')} ip {pod.ssh[0]} dc {raw.get('dataCenterId')}")
            if ids & avoid:
                raise rc.Refused(f"variance: host already measured ({', '.join(sorted(ids & avoid))}): released")
        return base_put(pod, paths, dest, timeout)
    runner.put = put
    code = rc.live_run(a, api, runner, src, (blocks, manifest, bsha), a.rundir)
    pod_out = os.path.join(a.rundir, "pod", "out")
    rows = {}
    try:
        with open(os.path.join(pod_out, "times.tsv")) as f:
            rows = rc.parse_times(f.read())
    except OSError:
        pass
    verified = rc.verify_here(src, pod_out, [n for n in rows if rows[n].get("rc") == "0"]) if rows else {}
    rate = json.load(open(os.path.join(a.rundir, "run.json"))).get("usd_hr") or 0
    path = rc.write_results(a.rundir, blocks, rows, verified, rc.read_device(os.path.join(pod_out, "device.txt")), rate)
    good = sum(1 for n in verified if verified[n] == "ok")
    rc.log(f"{good} of {a.reps} proofs verified here under the pinned key; {path}")
    return code if code else (0 if good == a.reps else 1)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("bundle")
    b.add_argument("--export", required=True)
    b.add_argument("--height", type=int, required=True)
    b.add_argument("--inputs", default="")
    b.add_argument("--keys", required=True)
    b.add_argument("--reps", type=int, required=True)
    b.add_argument("--out", required=True)
    r = sub.add_parser("run")
    r.add_argument("--card", required=True)
    r.add_argument("--bundle", required=True)
    r.add_argument("--reps", type=int, required=True)
    r.add_argument("--tag", required=True)
    r.add_argument("--keys", required=True)
    r.add_argument("--verifier", required=True)
    r.add_argument("--engine-build")
    r.add_argument("--budget-usd", type=float, required=True)
    r.add_argument("--minutes", type=int, required=True)
    r.add_argument("--rundir", required=True)
    r.add_argument("--ssh-key", default=os.path.expanduser("~/.ssh/id_ed25519"))
    r.add_argument("--runpod-key", default=os.path.expanduser("~/.hazync/runpod.key"))
    r.add_argument("--live", action="store_true")
    r.add_argument("--cloud", default="SECURE", choices=("SECURE", "COMMUNITY"))
    r.add_argument("--avoid-hosts", help="file: one machineId or public IP per line; such a host is released before "
                                         "anything is uploaded")
    a = ap.parse_args()
    return cmd_bundle(a) if a.cmd == "bundle" else cmd_run(a)


if __name__ == "__main__":
    raise SystemExit(main())
