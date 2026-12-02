#!/usr/bin/env python3
"""table.py <card dir>...: the blocks table of RESULTS.md from each harvest (out/ovm/times.tsv, out/r0_times.tsv).
A number is printed only for a verified proof: engine verify == 0, RISC Zero agg-chunks' "succinct receipt VERIFIED"."""
import csv, os, sys
rows = []
for d in sys.argv[1:]:
    card = open(os.path.join(d, "out/ovm/device.txt")).readline().split(",")[0].strip()
    eng = {r["name"][1:]: r for r in csv.DictReader(open(os.path.join(d, "out/ovm/times.tsv")), delimiter="\t")}
    for r in csv.DictReader(open(os.path.join(d, "out/r0_times.tsv")), delimiter="\t"):
        h = r["height"]; e = eng.get(h)
        agg = os.path.join(d, f"out/r0_{h}/agg.log")
        r0ok = r["rc"] == "0" and os.path.exists(agg) and "succinct receipt VERIFIED" in open(agg).read()
        eok = e is not None and e["rc"] == "0" and e["verify"] == "0"
        r0 = float(r["wall_s"]) if r0ok else None; en = float(e["wall_s"]) if eok else None
        rows.append((card, int(h), r0, en, r["peak_mib"], e and e["peak_mib"]))
print("| card | block | RISC Zero v0.27.1 | engine (beta) | faster |")
print("|---|---|---|---|---|")
for card, h, r0, en, _, _ in rows:
    f = lambda x: "not verified" if x is None else f"{x:,.1f} s"
    ratio = f"**{r0 / en:.1f}x**" if r0 and en else "-"
    print(f"| {card.replace('NVIDIA ', '')} | {h:,} | {f(r0)} | {f(en)} | {ratio} |")
