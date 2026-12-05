#!/usr/bin/env python3
"""summarize.py <out-base/results.tsv> <out-ruben/results.tsv>: per-block cycles (instructions) and OpenVM metered cost,
coin log (base) vs Ruben's layout. EXPERIMENT ONLY (branch exp/ruben-aggregate)."""
import sys, collections
def load(p):
    d = collections.defaultdict(lambda: collections.defaultdict(lambda: [0, 0]))
    for l in open(p).read().splitlines()[1:]:
        f = l.split("\t")
        if len(f) < 4 or not f[2].isdigit(): continue
        k = "agg" if f[1] == "agg" else ("trie" if f[1] == "trie" else "chunks")
        d[int(f[0])][k][0] += int(f[2]); d[int(f[0])][k][1] += int(f[3])
    return d
B, R = load(sys.argv[1]), load(sys.argv[2])
hs = sorted(h for h in B if h in R and "agg" in B[h] and "agg" in R[h])
M = lambda x: f"{x/1e6:,.1f}"
for idx, name in ((1, "INSTRUCTIONS (execute-mode cycles), millions"), (0, "OpenVM METERED COST, millions")):
    print(f"\n## {name}\n")
    print("| block | chunks base | chunks ruben | trie | agg base | agg ruben | block base | block ruben | change | change w/o trie in ruben |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    tb = tr = tr2 = 0
    for h in hs:
        cb, cr = B[h]["chunks"][idx], R[h]["chunks"][idx]; t = B[h]["trie"][idx]; tR = R[h]["trie"][idx]
        ab, ar = B[h]["agg"][idx], R[h]["agg"][idx]
        bb, rr = cb + t + ab, cr + tR + ar; rr2 = cr + ar
        tb += bb; tr += rr; tr2 += rr2
        print(f"| {h:,} | {M(cb)} | {M(cr)} | {M(t)} | {M(ab)} | {M(ar)} | {M(bb)} | {M(rr)} | {100*(rr-bb)/bb:+.2f}% | {100*(rr2-bb)/bb:+.2f}% |")
    print(f"| **{len(hs)} blocks** | | | | | | **{M(tb)}** | **{M(tr)}** | **{100*(tr-tb)/tb:+.2f}%** | **{100*(tr2-tb)/tb:+.2f}%** |")
