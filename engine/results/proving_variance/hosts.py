#!/usr/bin/env python3
"""hosts.py <run dir>...: host-to-host spread. Groups the verified proofs of the runs by host (the pod's public IP from
host.json, or the `host` file beside results.tsv), then per host: n, mean, sd, CV; across hosts: the host means,
min/max, slowest/fastest, CV of the means, and the pooled within-host CV (sqrt of the mean within-host variance over
the grand mean)."""
import csv
import json
import os
import statistics as st
import sys


def host_of(d):
    p = os.path.join(d, "host.json")
    if os.path.isfile(p):
        h = json.load(open(p))
        return h["ssh"][0], h.get("dataCenterId") or ""
    return open(os.path.join(d, "host")).read().split()[0], ""


def main(dirs):
    hosts = {}
    for d in dirs:
        ip, dc = host_of(d)
        rows = [r for r in csv.DictReader(open(os.path.join(d, "results.tsv")), delimiter="\t")
                if r["rc"] == "0" and r["here_verify"] == "ok"]
        card = rows[0]["card"] if rows else "?"
        h = hosts.setdefault(ip, {"dc": dc, "w": [], "p": [], "runs": [], "card": card})
        h["dc"] = h["dc"] or dc
        h["w"] += [float(r["wall_s"]) for r in rows]
        h["p"] += [float(r["leaves_s"]) + float(r["aggregate_s"]) for r in rows]
        h["runs"].append(os.path.basename(d.rstrip("/")))
    print("| host (public IP) | dc | proofs | wall s, each | mean | sd | CV |")
    print("|---|---|---|---|---|---|---|")
    means, var = [], []
    for ip, h in hosts.items():
        w = h["w"]
        m, sd = st.mean(w), st.stdev(w)
        means.append(m)
        var.append(sd * sd)
        print(f"| {ip} | {h['dc'] or '?'} | {len(w)} | {', '.join(f'{x:.1f}' for x in w)} | {m:.2f} | {sd:.2f} | "
              f"{100 * sd / m:.1f}% |")
    g = st.mean(means)
    print(f"\nhosts {len(means)}: means {', '.join(f'{x:.2f}' for x in means)}; min {min(means):.2f}, max {max(means):.2f}, "
          f"slowest/fastest {max(means) / min(means):.3f}, CV of host means "
          f"{100 * st.stdev(means) / g:.1f}%, pooled within-host CV {100 * (st.mean(var) ** 0.5) / g:.1f}%")


if __name__ == "__main__":
    main(sys.argv[1:])
