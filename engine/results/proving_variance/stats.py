#!/usr/bin/env python3
"""stats.py <run dir>...: per pod the proof times of results.tsv (only proofs verified here under the pinned key),
mean / min / max / sample standard deviation / coefficient of variation, for the wall time and for the proving step
(leaves + aggregate from REPORT.txt); then the spread across pods. Writes nothing; prints Markdown tables."""
import csv
import json
import os
import statistics as st
import sys


def load(rundir):
    with open(os.path.join(rundir, "results.tsv")) as f:
        rows = [r for r in csv.DictReader(f, delimiter="\t")]
    run = json.load(open(os.path.join(rundir, "run.json")))
    ok = [r for r in rows if r["rc"] == "0" and r["here_verify"] == "ok"]
    return run, rows, ok


def summ(xs):
    m = st.mean(xs)
    sd = st.stdev(xs) if len(xs) > 1 else 0.0
    return m, min(xs), max(xs), sd, 100 * sd / m


def main(dirs):
    print("| pod | card | $/hr | proofs (verified) | wall s: each | mean | min | max | sd | CV % | proving s (leaves+agg): mean | sd | CV % |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    means = []
    for d in dirs:
        run, rows, ok = load(d)
        w = [float(r["wall_s"]) for r in ok]
        p = [float(r["leaves_s"]) + float(r["aggregate_s"]) for r in ok]
        if not w:
            print(f"| {run.get('pod_id')} | {run['card']} | {run.get('usd_hr')} | 0 of {len(rows)} | | | | | | | | | |")
            continue
        m, lo, hi, sd, cv = summ(w)
        pm, _, _, psd, pcv = summ(p)
        means.append((run.get("pod_id"), m, pm))
        print(f"| {run.get('pod_id')} | {run['card'].replace('NVIDIA ', '')} | {run.get('usd_hr')} | {len(ok)} of {len(rows)} | "
              f"{', '.join(f'{x:.1f}' for x in w)} | {m:.2f} | {lo:.2f} | {hi:.2f} | {sd:.2f} | {cv:.1f} | {pm:.2f} | {psd:.2f} | {pcv:.1f} |")
    if len(means) > 1:
        ms = [m for _, m, _ in means]
        m, lo, hi, sd, cv = summ(ms)
        print(f"\npod means (wall): {', '.join(f'{x:.2f}' for x in ms)}; mean {m:.2f}, min {lo:.2f}, max {hi:.2f}, "
              f"sd {sd:.2f}, CV {cv:.1f}%, max/min {hi / lo:.3f}")
        ps = [p for _, _, p in means]
        m, lo, hi, sd, cv = summ(ps)
        print(f"pod means (proving): {', '.join(f'{x:.2f}' for x in ps)}; mean {m:.2f}, min {lo:.2f}, max {hi:.2f}, "
              f"sd {sd:.2f}, CV {cv:.1f}%, max/min {hi / lo:.3f}")


if __name__ == "__main__":
    main(sys.argv[1:])
