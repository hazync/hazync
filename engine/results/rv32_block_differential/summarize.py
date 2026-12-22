#!/usr/bin/env python3
"""summarize.py <campaign dir> [--json]: totals of an RV32 block-differential campaign (run.sh): every worker's
cases.jsonl, stats.json, findings.jsonl and harness_errors.txt. Prints the numbers RESULTS.md quotes.

Counting is fuzz.py's (engine/fuzz/BLOCK_DIFFERENTIAL.md, engine/fuzz/block/RESULTS.md): a CASE is 1-3 blocks on the
worker's base tip; a BLOCK is one Core verdict compared with the guest (the case stops at Core's first refusal).
A harness error (the generator raised before Core or the guest saw the case) is not a case and not a finding.
The reject REASON is not part of fuzz.py's comparison (accept / reject, then coins and utxo_value); it is tallied
here for information: Core's reason against the guest's `core-reject: <reason>` on the blocks both refused.
"""
import collections, glob, json, os, re, sys

root = sys.argv[1]
W = sorted(d for d in glob.glob(os.path.join(root, "w*")) if os.path.isdir(d))
tot = collections.Counter(); kinds = collections.Counter(); findings = collections.Counter(); muts = collections.Counter()
herr = collections.Counter(); pairs = collections.Counter(); secs = 0.0; first = last = None; per_worker = {}
for d in W:
    st = json.load(open(f"{d}/stats.json")) if os.path.exists(f"{d}/stats.json") else {}
    n = 0
    if os.path.exists(f"{d}/cases.jsonl"):
        for line in open(f"{d}/cases.jsonl"):
            try:
                r = json.loads(line)
            except ValueError:
                continue   # a line cut by a kill
            n += 1
            tot["cases"] += 1; tot["blocks"] += len(r["core"]); secs += r["secs"]
            for i, v in enumerate(r["core"]):
                ok = v in ("accept", "proposal-accepted")
                tot["core_accept" if ok else "core_reject"] += 1
                kinds["accept" if ok else v.split(" ")[0]] += 1
                if "proposal" in v: tot["judged_by_proposal"] += 1
                g = r["guest_accepted"][i] if i < len(r["guest_accepted"]) else None
                if not ok and g is False:
                    m = re.search(r"core-reject: (\S+)", r.get("why", ""))
                    pairs[(v.split(" ")[0], m.group(1) if m else ("(host, before the guest)" if not r.get("in_guest") else "(guest, no named reason)"))] += 1
            for m in r["muts"]: muts[m.split(":")[1]] += 1
            if r["env"].get("HAZYNC_CHUNKS", "1") != "1":
                tot["cases_chunked"] += 1
            if any(":lie:" in m for m in r["muts"]):
                tot["cases_with_lie"] += 1
            for f in r["findings"]: findings[f[0]] += 1
    for k in ("lie_refused", "host_refused_both_reject"):
        tot[k] += st.get(k, 0)
    if os.path.exists(f"{d}/harness_errors.txt"):
        txt = open(f"{d}/harness_errors.txt").read()
        for block in re.split(r"(?m)^case \d+: ", txt)[1:]:
            fr = re.findall(r'File "[^"]*fuzz\.py", line (\d+), in (\w+)', block)
            herr[f"fuzz.py:{fr[-1][0]} ({fr[-1][1]})" if fr else "unknown"] += 1
    per_worker[os.path.basename(d)] = n
    if os.path.exists(f"{d}/cases.jsonl"):
        last = max(last or 0, os.path.getmtime(f"{d}/cases.jsonl"))

ct = os.path.join(root, "campaign.txt")   # run.sh: "started <UTC time> ..."
if os.path.exists(ct):
    import datetime
    m = re.search(r"started (\S+)", open(ct).read())
    first = datetime.datetime.strptime(m.group(1), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc).timestamp() if m else None
same = sum(n for (a, b), n in pairs.items() if a == b)
tot["both_reject_same_reason"] = same; tot["both_reject"] = sum(pairs.values())
out = {"workers": per_worker, "totals": dict(tot), "findings": dict(findings), "harness_errors": dict(herr),
       "core_verdicts": dict(kinds.most_common()), "mutators": dict(muts.most_common()),
       "reason_pairs_both_reject": {f"{a} | {b}": n for (a, b), n in pairs.most_common()},
       "guest_secs_total": round(secs), "wall_hours": round((last - first) / 3600, 2) if first else None}
if "--json" in sys.argv:
    print(json.dumps(out, indent=1)); sys.exit()
print(f"workers {len(W)}: {per_worker}")
print(f"cases {tot['cases']}  blocks {tot['blocks']}  core accept/reject {tot['core_accept']}/{tot['core_reject']}  proposal {tot['judged_by_proposal']}")
print(f"lie_refused {tot['lie_refused']}  host_refused_both_reject {tot['host_refused_both_reject']}  chunked cases {tot['cases_chunked']}")
print(f"FINDINGS {sum(findings.values())}: {dict(findings)}")
print(f"harness errors (generator, before Core / guest) {sum(herr.values())}: {dict(herr)}")
if out["wall_hours"]:
    print(f"wall {out['wall_hours']} h; guest-side seconds {round(secs)}; {tot['cases'] / out['wall_hours']:.0f} cases/h, {tot['blocks'] / out['wall_hours']:.0f} blocks/h")
print("core verdicts:", ", ".join(f"{k} {v}" for k, v in kinds.most_common()))
print(f"both-reject reason pairs (core | guest), same named reason on {same} of {tot['both_reject']}:")
for (a, b), n in pairs.most_common():
    print(f"  {n:6d}  {a} | {b}")
