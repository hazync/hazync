#!/usr/bin/env python3
"""Turn harvested era-benchmark runs into one table for the website and the paper. Run with python3 -I.

    collect.py <run dir>... --out <prefix>     # writes <prefix>.csv (long), <prefix>_seconds.csv (block x card),
                                               # <prefix>_usd.csv (block x card) and <prefix>.json

A run dir is either run_card.py's (run.json + results.tsv: a GPU card) or cpu.sh's out dir (times.tsv + device.txt:
CPU only). Every number keeps its source: the file and line it was read from, and the block's REPORT.txt.

What is published: a time only when the block proved (rc 0) AND its proof verified here under the pinned key (GPU
runs: results.tsv here_verify = ok; CPU runs: verified on the same box, verify = 0). Anything else is listed with its
status and no number. Dollars per block = the pod's own $/hr x the block's wall time; CPU rows carry no price.
"""
import csv
import json
import os
import sys


def read_tsv(path):
    with open(path) as f:
        lines = [ln.rstrip("\n").split("\t") for ln in f if ln.strip()]
    return [(i + 2, dict(zip(lines[0], r))) for i, r in enumerate(lines[1:])] if lines else []


def gpu_rows(d):
    with open(os.path.join(d, "run.json")) as f:
        run = json.load(f)
    src = os.path.join(d, "results.tsv")
    out = []
    for line, r in read_tsv(src):
        ok = r.get("rc") == "0" and r.get("here_verify") == "ok"
        out.append({
            "kind": "gpu", "card": r.get("card") or run.get("card", ""), "name": r["name"], "height": r.get("height", ""),
            "group": r.get("group", ""), "status": "ok" if ok else f"rc={r.get('rc')} here_verify={r.get('here_verify')}",
            "seconds": float(r["wall_s"]) if ok else None,
            "leaves_s": float(r["leaves_s"]) if ok and r.get("leaves_s") else None,
            "aggregate_s": float(r["aggregate_s"]) if ok and r.get("aggregate_s") else None,
            "usd_block": float(r["usd_block"]) if ok and r.get("usd_block") else None,
            "usd_hr": float(r["usd_hr"]) if r.get("usd_hr") else None,
            "peak_mib": r.get("peak_mib", ""), "driver": r.get("driver", ""), "cuda": r.get("cuda", ""),
            "chunks": r.get("chunks", ""), "inputs": r.get("inputs", ""),
            "source": f"{src}:{line}", "report": os.path.join(d, "pod", "out", f"{r['name']}.REPORT.txt"),
            "run": d, "image": run.get("image", ""), "key_pin": run.get("key_pin", ""),
        })
    return out


def cpu_rows(d):
    with open(os.path.join(d, "device.txt")) as f:
        dev = f.read().splitlines()
    model = dev[0] if dev else "CPU"
    cores = next((ln.split(" ", 1)[1] for ln in dev if ln.startswith("cpus_allowed ")), "?")
    cores = cores.split(" ")[0] + " cores" + (" " + cores.split(" ", 1)[1] if " " in cores else "")   # "8 cores (8-15)"
    meta = {}
    bt = os.path.join(d, "bundle", "blocks.tsv")
    if os.path.isfile(bt):
        meta = {r["name"]: r for _, r in read_tsv(bt)}
    src = os.path.join(d, "times.tsv")
    out = []
    for line, r in read_tsv(src):
        ok = r.get("rc") == "0" and r.get("verify") == "0"
        m = meta.get(r["name"], {})
        out.append({
            "kind": "cpu", "card": f"CPU: {model}, {cores}", "name": r["name"], "height": m.get("height", ""),
            "group": m.get("group", ""), "status": "ok" if ok else f"rc={r.get('rc')} verify={r.get('verify')}",
            "seconds": float(r["wall_s"]) if ok else None,
            "leaves_s": float(r["leaves_s"]) if ok and r.get("leaves_s") else None,
            "aggregate_s": float(r["aggregate_s"]) if ok and r.get("aggregate_s") else None,
            "usd_block": None, "usd_hr": None, "peak_mib": r.get("peak_mib", ""), "driver": "", "cuda": "",
            "chunks": m.get("chunks", ""), "inputs": m.get("inputs", ""),
            "source": f"{src}:{line}", "report": os.path.join(d, f"{r['name']}.REPORT.txt"), "run": d,
            "image": "", "key_pin": r.get("key_pin", ""),
        })
    return out


def collect(dirs):
    rows = []
    for d in dirs:
        if os.path.isfile(os.path.join(d, "run.json")) and os.path.isfile(os.path.join(d, "results.tsv")):
            rows += gpu_rows(d)
        elif os.path.isfile(os.path.join(d, "times.tsv")) and os.path.isfile(os.path.join(d, "device.txt")):
            rows += cpu_rows(d)
        else:
            raise SystemExit(f"collect: {d} is neither a run_card.py run (run.json + results.tsv) nor a cpu.sh run")
    images = {r["image"] for r in rows if r["image"]}
    if len(images) > 1:
        raise SystemExit(f"collect: the runs are of different images ({', '.join(sorted(images))}): not one table")
    return rows


def pivot(rows, key):
    cards = list(dict.fromkeys(r["card"] for r in rows))
    info = {}
    for r in rows:                      # a CPU run without its bundle has no height / group: another run gives them
        h, g = info.get(r["name"], ("", ""))
        info[r["name"]] = (h or r["height"], g or r["group"])
    blocks = sorted((int(h) if h else 0, n, g) for n, (h, g) in info.items())
    cell = {(r["name"], r["card"]): r for r in rows}
    out = [["block", "height", "group"] + cards]
    for h, n, g in blocks:
        line = [n, h, g]
        for c in cards:
            r = cell.get((n, c))
            v = r.get(key) if r else None
            line.append("" if v is None else (f"{v:.5f}" if key == "usd_block" else f"{v:.1f}"))
        out.append(line)
    return out


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if "--out" not in argv or argv.index("--out") == len(argv) - 1:
        raise SystemExit(__doc__)
    i = argv.index("--out")
    prefix, dirs = argv[i + 1], argv[:i] + argv[i + 2:]
    if not dirs:
        raise SystemExit("collect: no run dirs")
    rows = collect(dirs)
    cols = ["kind", "card", "name", "height", "group", "status", "seconds", "leaves_s", "aggregate_s", "usd_block",
            "usd_hr", "peak_mib", "driver", "cuda", "chunks", "inputs", "source", "report"]
    with open(prefix + ".csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for r in rows:
            w.writerow(["" if r[c] is None else r[c] for c in cols])
    for key, suffix in (("seconds", "_seconds.csv"), ("usd_block", "_usd.csv")):
        with open(prefix + suffix, "w", newline="") as f:
            csv.writer(f).writerows(pivot(rows, key))
    with open(prefix + ".json", "w") as f:
        json.dump({"note": "measured: a number appears only for a block that proved and verified under the pinned key",
                   "image": next((r["image"] for r in rows if r["image"]), ""), "rows": rows}, f, indent=1)
    ok = sum(1 for r in rows if r["status"] == "ok")
    print(f"collect: {len(rows)} rows ({ok} measured and verified) from {len(dirs)} run(s) -> {prefix}.csv, "
          f"{prefix}_seconds.csv, {prefix}_usd.csv, {prefix}.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
