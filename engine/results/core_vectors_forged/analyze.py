#!/usr/bin/env python3
"""Per-case breakdown of one `host core-vectors` run on the engine, from the work files the host leaves
(HAZYNC_CV_WORK: NNNNN_cv.log for every execution, NNNNN_cv.journal for every one that committed).

The host runs each chunk as: libsecp (one execution), or collect (mode 1) then hinted (mode 2); an execution that
aborts makes it split the chunk in halves (bench.rs `solve`). This replays that recursion over the numbered files to
put each case back with its own verdict and, for a hinted run, its own batch line ("batch: deferred=n fallback=f
ok=b", one per case) and its number of BATCHREC records (the verifies the collect run saw).

usage: analyze.py <cases.json> <work dir> <libsecp|hinted> [batch=500] > per-case JSON lines; summary on stderr
"""
import glob, json, os, re, struct, sys

cases = json.load(open(sys.argv[1])); work = sys.argv[2]; kind = sys.argv[3]
batch = int(sys.argv[4]) if len(sys.argv) > 4 else 500
files = sorted(glob.glob(os.path.join(work, "*_cv.log")), key=lambda p: int(os.path.basename(p).split("_")[0]))
pos = 0

def nxt():
    global pos
    log = files[pos]; pos += 1
    j = log[:-4] + ".journal"
    text = open(log, errors="replace").read()
    if not os.path.exists(j): return None, text
    w = open(j, "rb").read()
    n = struct.unpack_from("<I", w, 0)[0]
    return list(struct.unpack_from(f"<{n}i", w, 4)), text

out = [None] * len(cases)

def solve(lo, hi):
    r, text = nxt()
    recs = None
    if r is not None and kind == "hinted":
        per = [0] * (hi - lo); cur = None
        for l in text.splitlines():
            m = re.search(r"CVCASE (\d+)", l)
            if m: cur = int(m.group(1)); continue
            if cur is not None and "BATCHREC" in l: per[cur] += 1
        recs = per
        r, text = nxt()
    if r is None:
        if hi - lo == 1: out[lo] = {"rc": "ABORT"}; return
        mid = lo + (hi - lo) // 2
        solve(lo, mid); solve(mid, hi); return
    assert len(r) == hi - lo, (lo, hi, len(r))
    bl = re.findall(r"batch: deferred=(\d+) fallback=(\d+) ok=(true|false)", text) if kind == "hinted" else []
    if kind == "hinted": assert len(bl) == hi - lo, (lo, hi, len(bl))
    for k in range(hi - lo):
        o = {"rc": r[k]}
        if kind == "hinted":
            o.update(recs=recs[k], deferred=int(bl[k][0]), fallback=int(bl[k][1]), batch_ok=bl[k][2] == "true")
        out[lo + k] = o

# (the host's mode-10 probe is NNNNN_cv-probe: not matched)
for s in range(0, len(cases), batch): solve(s, min(s + batch, len(cases)))
assert pos == len(files), f"replayed {pos} of {len(files)} executions"
for c, o in zip(cases, out):
    core_valid = c["code"] == 1 if c.get("code") is not None else bool(c.get("valid"))
    want = c["code"] if c.get("code") is not None else ("valid" if core_valid else "invalid")
    print(json.dumps({"label": c["label"], "core_valid": core_valid, "want": want, **o}))
print(f"{len(cases)} cases from {len(files)} executions", file=sys.stderr)
