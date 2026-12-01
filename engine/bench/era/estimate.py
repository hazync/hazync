#!/usr/bin/env python3
"""Whole-chain proving estimate from era benchmark runs (engine/bench/era).

usage: estimate.py <chainscan.tsv> <bench_weights.tsv> <run dir>...

Per run (one card, the 54-block bundle): a least-squares fit of each block's wall time on its inputs and weight,
wall = a + b*inputs + c*weight, then the fit summed over the chain sample (chainscan.tsv: every 500th block of the
chain, each row standing for 500 blocks), plus one join per block. A join was measured once, ~8 s on an RTX PRO 6000
Server Edition (signet, 7 GiB); on other cards it is scaled by that card's time for the bundle's empty blocks
(inputs 0) over the SE's. Cost = hours x the run's own listed $/hr (secure cloud). A MODEL: floors before any board
overheads (queueing, retries, idle pods). Runs of the same card are reported as a range.

Block 364,292 (one ~1 MB transaction: its cost is the signature hashing, not inputs or weight) is left out of the fit
and added once at its measured time: one point 2.5x the next heaviest would otherwise set the slope for the chain.
"""
import csv, sys, statistics as st
from collections import defaultdict

JOIN_SE_S = 8.0
OUTLIERS = {364292}
SE = "NVIDIA RTX PRO 6000 Blackwell Server Edition"


def load_run(d, weights):
    rows = list(csv.DictReader(open(f"{d}/results.tsv"), delimiter="\t"))
    if not rows or any(r["rc"] != "0" or r["here_verify"] != "ok" for r in rows):
        return None
    pts = [(float(r["wall_s"]), int(r["inputs"]), weights[int(r["height"])]) for r in rows if int(r["height"]) not in OUTLIERS]
    extra = sum(float(r["wall_s"]) for r in rows if int(r["height"]) in OUTLIERS)
    return dict(dir=d, card=rows[0]["card"], usd_hr=float(rows[0]["usd_hr"]), pts=pts, extra=extra,
                total=sum(float(r["wall_s"]) for r in rows), empty=st.median(p[0] for p in pts if p[1] == 0))


def fit(pts):
    # normal equations for wall = a + b*x + c*y (3x3, solved by Cramer's rule)
    n = len(pts); X = [(1.0, x, y) for _, x, y in pts]; Y = [w for w, _, _ in pts]
    A = [[sum(r[i] * r[j] for r in X) for j in range(3)] for i in range(3)]
    B = [sum(r[i] * y for r, y in zip(X, Y)) for i in range(3)]
    det = lambda m: (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1]) - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
                     + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]))
    D = det(A); coef = []
    for k in range(3):
        M = [row[:] for row in A]
        for i in range(3): M[i][k] = B[i]
        coef.append(det(M) / D)
    pred = [coef[0] + coef[1] * x + coef[2] * y for _, x, y in pts]
    mean = sum(Y) / n
    r2 = 1 - sum((y - p) ** 2 for y, p in zip(Y, pred)) / sum((y - mean) ** 2 for y in Y)
    return coef, r2


def main():
    chain = [(int(r["height"]), int(r["ins"]), int(r["weight"])) for r in csv.DictReader(open(sys.argv[1]), delimiter="\t")]
    weights = {int(a): int(b) for a, b in (l.split() for l in open(sys.argv[2]) if l.strip())}
    runs = [r for r in (load_run(d, weights) for d in sys.argv[3:]) if r]
    se_empty = st.median(r["empty"] for r in runs if r["card"] == SE)
    nblocks = chain[-1][0]
    by = defaultdict(list)
    for r in runs:
        (a, b, c), r2 = fit(r["pts"])
        blocks_s = 500 * sum(max(a + b * i + c * w, 0.0) for _, i, w in chain) + r["extra"]
        join_s = nblocks * JOIN_SE_S * r["empty"] / se_empty
        h = (blocks_s + join_s) / 3600
        by[r["card"]].append(dict(run=r["dir"].rstrip("/").split("/")[-1], total=r["total"], r2=r2, hours=h,
                                  usd=h * r["usd_hr"], usd_hr=r["usd_hr"]))
    print("card\truns\tbundle_s (54 blocks)\tfit R2\tchain GPU-hours\tchain $ (secure)\t$/hr")
    for card, L in sorted(by.items(), key=lambda kv: min(x["usd"] for x in kv[1])):
        rng = lambda k, f: (f % min(x[k] for x in L)) if len(L) == 1 else f"{f % min(x[k] for x in L)}-{f % max(x[k] for x in L)}"
        print(f"{card}\t{len(L)}\t{rng('total', '%.0f')}\t{rng('r2', '%.2f')}\t{rng('hours', '%.0f')}\t{rng('usd', '%.0f')}\t{L[0]['usd_hr']}")


if __name__ == "__main__":
    main()
