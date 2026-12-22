#!/usr/bin/env python3
"""summarize.py <run dir>: the GPU run of gpu_run.sh as one table, batched against all-direct for 976,379.

Reads <run dir>/results.tsv (run_card.py: rc, verify on the pod and here, wall, leaves, aggregate, peak GPU MiB),
<run dir>/pod/out/<name>.REPORT.txt (each chunk's and the trie's proving time) and <name>.rusage (the prover's peak
resident memory, when the pod had /usr/bin/time). Writes <run dir>/summary.tsv and summary.md. A run that did not prove
and verify here is listed with its status and left out of the means."""
import os
import re
import sys


def rows(path):
    with open(path) as f:
        t = [ln.rstrip("\n").split("\t") for ln in f if ln.strip()]
    return [dict(zip(t[0], r)) for r in t[1:]]


def report(path):
    parts = {}
    try:
        text = open(path).read()
    except OSError:
        return parts
    for m in re.finditer(r"^(chunk_\d+|trie): proved ([0-9.]+) s", text, re.M):
        parts[m.group(1)] = float(m.group(2))
    return parts


def rss_mib(path):
    try:
        m = re.search(r"Maximum resident set size \(kbytes\): (\d+)", open(path).read())
    except OSError:
        return ""
    return str(round(int(m.group(1)) / 1024)) if m else ""


def main(rd):
    out = os.path.join(rd, "pod", "out")
    res = rows(os.path.join(rd, "results.tsv"))
    cols = ["name", "variant", "rc", "here_verify", "wall_s", "leaves_s", "aggregate_s", "chunk_prove_s_sum",
            "trie_s", "peak_gpu_mib", "peak_host_rss_mib", "util_pct"]
    lines, by = [], {}
    for r in res:
        n = r["name"]
        v = "direct" if "_direct" in n else "batched"
        p = report(os.path.join(out, n + ".REPORT.txt"))
        cs = sum(s for k, s in p.items() if k.startswith("chunk_"))
        d = {"name": n, "variant": v, "rc": r.get("rc", ""), "here_verify": r.get("here_verify", ""),
             "wall_s": r.get("wall_s", ""), "leaves_s": r.get("leaves_s", ""), "aggregate_s": r.get("aggregate_s", ""),
             "chunk_prove_s_sum": f"{cs:.1f}" if p else "", "trie_s": str(p.get("trie", "")),
             "peak_gpu_mib": r.get("peak_mib", ""), "peak_host_rss_mib": rss_mib(os.path.join(out, n + ".rusage")),
             "util_pct": r.get("util_pct", "")}
        lines.append(d)
        if d["rc"] == "0" and d["here_verify"] == "ok":
            by.setdefault(v, []).append(d)
    with open(os.path.join(rd, "summary.tsv"), "w") as f:
        f.write("\t".join(cols) + "\n")
        for d in lines:
            f.write("\t".join(d[c] for c in cols) + "\n")
    mean = lambda v, c: sum(float(d[c]) for d in by.get(v, []) if d[c]) / max(1, len([d for d in by.get(v, []) if d[c]]))
    md = ["| run | rc | verified here | wall s | leaves s | aggregate s | chunk proofs, sum s | trie s | peak GPU MiB | peak host RSS MiB |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    md += [f"| {d['name']} | {d['rc']} | {d['here_verify']} | {d['wall_s']} | {d['leaves_s']} | {d['aggregate_s']} | "
           f"{d['chunk_prove_s_sum']} | {d['trie_s']} | {d['peak_gpu_mib']} | {d['peak_host_rss_mib']} |" for d in lines]
    if by.get("batched") and by.get("direct"):
        b, x = mean("batched", "wall_s"), mean("direct", "wall_s")
        md.append("")
        md.append(f"Mean wall: batched {b:.1f} s ({len(by['batched'])} runs), all-direct {x:.1f} s ({len(by['direct'])} runs): "
                  f"all-direct / batched = {x / b:.3f}x; batching saves {x - b:.1f} s ({(x - b) / x * 100:.1f}% of the all-direct time).")
    with open(os.path.join(rd, "summary.md"), "w") as f:
        f.write("\n".join(md) + "\n")
    print("\n".join(md))


if __name__ == "__main__":
    main(sys.argv[1])
