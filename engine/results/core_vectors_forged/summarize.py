#!/usr/bin/env python3
"""Tables for RESULTS.md from analyze.py's per-case files (<run>.cases.jsonl; libsecp.cases.jsonl the reference).

Per run: cases; agree / differ by the host's own rule (bench.rs core_vectors_cmd: honest = Core's exact verdict,
forged = nothing Core rejects passes); and, per case, the checks the host does not print:
  - Core-rejected cases that PASS (rc 1): must be 0
  - Core-accepted cases: passed / failed by the batch check (-2000) / failed otherwise
  - cases whose batch check PASSED but whose verdict is not libsecp's: must be 0 (a hint the batch accepted changed
    no verdict, either way: no wrong "valid", no wrong "invalid")
  - the hint surface: verifies the collect run saw (recs), deferred to the batch, checked directly (fallback)
usage: summarize.py <dir with *.cases.jsonl>
"""
import json, os, sys

d = sys.argv[1]
load = lambda n: [json.loads(l) for l in open(os.path.join(d, n + ".cases.jsonl"))]
ref = load("libsecp")
ABORT = "ABORT"
print("| run | cases | agree | differ | Core-rejected that pass | Core-accepted: pass / batch-fail / other-fail | "
      "batch ok but verdict != libsecp | verifies seen / deferred / direct | cases with a deferred verify | "
      "Core-rejected with a deferred verify: batch failed / batch ok |")
print("|---|---|---|---|---|---|---|---|---|---|")
for n in ["libsecp", "honest", "forged", "forged-odd", "forged-rn", "forged-mixed"]:
    if not os.path.exists(os.path.join(d, n + ".cases.jsonl")): continue
    r = load(n); assert len(r) == len(ref) and all(a["label"] == b["label"] for a, b in zip(r, ref))
    forged = n.startswith("forged")
    agree = differ = bad_pass = 0; acc = [0, 0, 0]; changed = []; seen = dfr = fb = cdef = rj_bf = rj_bo = 0
    for x, y in zip(r, ref):
        rc, cv, want = x["rc"], x["core_valid"], x["want"]
        if forged: ok = cv or rc != 1
        elif rc == ABORT: ok = (want == -2) if isinstance(want, int) else want == "invalid"
        elif isinstance(want, int): ok = rc == want
        elif want == "valid": ok = rc == 1
        else: ok = rc not in (1, -1000)
        if rc == -2000 and not forged: ok = False
        agree += ok; differ += not ok
        if not ok: print(f"  DIFFER [{n}] {x['label']}: guest {rc}, want {want}", file=sys.stderr)
        if not cv and rc == 1: bad_pass += 1
        if cv: acc[0 if rc == 1 else 1 if rc == -2000 else 2] += 1
        if x.get("batch_ok", rc != ABORT) and rc != y["rc"]: changed.append(f"{x['label']}: {rc} vs libsecp {y['rc']}")
        seen += x.get("recs", 0); dfr += x.get("deferred", 0); fb += x.get("fallback", 0); cdef += x.get("deferred", 0) > 0
        if not cv and x.get("deferred", 0) > 0:
            if x["batch_ok"]: rj_bo += 1
            else: rj_bf += 1
    for c in changed: print(f"  CHANGED [{n}] {c}", file=sys.stderr)
    hs = f"{seen} / {dfr} / {fb}" if n != "libsecp" else "-"
    print(f"| {n} | {len(r)} | {agree} | {differ} | {bad_pass} | {acc[0]} / {acc[1]} / {acc[2]} | {len(changed)} | {hs} | "
          f"{cdef if n != 'libsecp' else '-'} | {f'{rj_bf} / {rj_bo}' if n != 'libsecp' else '-'} |")
