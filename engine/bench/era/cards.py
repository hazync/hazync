#!/usr/bin/env python3
"""Per-card summary of era benchmark runs (markdown). usage: cards.py <run dir>..."""
import csv, sys
from collections import defaultdict

by = defaultdict(list)
for d in sys.argv[1:]:
    try:
        rows = list(csv.DictReader(open(f"{d}/results.tsv"), delimiter="\t"))
    except FileNotFoundError:
        continue
    if not rows or any(r["rc"] != "0" or r["here_verify"] != "ok" for r in rows):
        continue
    w = lambda h: next(float(r["wall_s"]) for r in rows if int(r["height"]) == h)
    by[rows[0]["card"]].append(dict(
        total=sum(float(r["wall_s"]) for r in rows), usd=sum(float(r["usd_block"]) for r in rows),
        usd_hr=float(rows[0]["usd_hr"]), worst=w(364292), ref=w(976379),
        peak=max(int(r["peak_mib"]) for r in rows), n=len(rows)))

def rng(L, k, f):
    a, b = min(x[k] for x in L), max(x[k] for x in L)
    return f % a if len(L) == 1 or f % a == f % b else f"{f % a} / {f % b}" if len(L) == 2 else f"{f % a}-{f % b}"

print("| card | $/hr | runs | 54 blocks, s | 54 blocks, $ | block 976,379, s | block 364,292, s | peak GPU memory, GiB |")
print("|---|---|---|---|---|---|---|---|")
for card, L in sorted(by.items(), key=lambda kv: min(x["total"] for x in kv[1])):
    L.sort(key=lambda x: x["total"])
    print(f"| {card.replace('NVIDIA ', '')} | {L[0]['usd_hr']:.2f} | {len(L)} | {rng(L, 'total', '%.0f')} | {rng(L, 'usd', '%.2f')} "
          f"| {rng(L, 'ref', '%.0f')} | {rng(L, 'worst', '%.0f')} | {max(x['peak'] for x in L) / 1024:.1f} |")
