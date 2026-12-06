#!/usr/bin/env python3
"""split_prevouts_engine.py <product host> <hzengine> <core keys> <metering keys> <block_962000.json> <out dir>:
hazync#816 on the ENGINE. A chunk holding part of a transaction gets only its own inputs' prevouts (every other input's
amount, an empty script), the spent-scripts state it starts from and the claimed sha_scriptpubkeys (prover/methods/guest
src/agg_lite.rs, the module doc's PREVOUTS). This splits block 962,000 so that transactions straddle chunks, a taproot
one among them and one into three runs or more, and checks:
  - the honest block: every chunk valid, the aggregate valid, and the chunk journals hold split runs (counted here from
    the journals themselves);
  - each wrong or missing prevout costs the block its proof: the host's test hook HAZYNC_TEST_SPLIT_BAD (chunks.rs
    split_run_prevouts) breaks one thing in every split run: `omit` drops another input's entry, `script` keeps another
    input's script, `amount` adds 1 to another input's amount, `state` changes the state a later run starts from,
    `digest` changes the claimed sha_scriptpubkeys. Each must be refused by a chunk (all_valid 0) or by the aggregate.
  - the two breaks only the aggregate can see, each refused by the aggregate by name with every chunk valid:
    `state_mid` (a middle run's start state: the chain breaks between runs) and `digest_one` (the input-0 run's digest,
    when it spends no taproot output: the runs' prevouts slots differ).
Chunks run on the core image (the host's engine-export), the aggregate on the metering image (bench-noverify), as
negatives_engine.py. The honest block's signature hints are reused for every case. Prints SPLIT_PREVOUTS_OK only if
every case is as expected."""
import glob, json, os, re, subprocess, sys
H, E, K, KB, B, O = (os.path.abspath(a) for a in sys.argv[1:7])
os.makedirs(O, exist_ok=True)
REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))
blk = json.load(open(B))
bad = 0

def verdict(ok, name, detail):
    global bad
    print(("PASS" if ok else "WRONG"), name, detail, flush=True)
    bad += 0 if ok else 1

# ---- the split: count packing (chunks.rs chunk_bounds_raw) with a chunk count that cuts a taproot transaction and
# cuts one transaction into three runs or more ----
txin = []   # per input of the block in order: (tx index, input index, taproot coin)
for ti, t in enumerate(blk["txs"]):
    for ii, p in enumerate(t["prevouts"]):
        txin.append((ti, ii, len(p["spk"]) == 68 and p["spk"].startswith("5120")))
n = len(txin)

def runs_for(k):
    sz = -(-n // k)
    cuts = [c * sz for c in range(1, k) if c * sz < n]
    split = {}
    for c in cuts:
        if txin[c][0] == txin[c - 1][0]: split.setdefault(txin[c][0], []).append(c)
    return split

pick = None
for k in range(8, 129):
    s = runs_for(k)
    tap = [t for t in s if any(x[2] for x in txin if x[0] == t)]
    if tap and any(len(v) >= 2 for v in s.values()):
        pick = (k, s, tap); break
if not pick:
    print("SPLIT_PREVOUTS_FAILED (no chunk count splits a taproot transaction and one into three runs)"); sys.exit(1)
k, split, tap = pick
print(f"chunks {k} (count packing): {len(split)} transactions split, {sum(len(v) + 1 for v in split.values())} runs; "
      f"taproot transactions split: {tap}; most runs {max(len(v) + 1 for v in split.values())}", flush=True)

env = {x: v for x, v in os.environ.items() if not x.startswith("HAZYNC_")}
env.update(HAZYNC_PROFILE_LAYOUT="cost", HAZYNC_CHUNK_PACK="count", HAZYNC_CHUNKS=str(k), HAZYNC_ENGINE=E,
           HAZYNC_ENGINE_KEYS=K, HAZYNC_HINT_THREADS=os.environ.get("HAZYNC_HINT_THREADS", "8"),
           HAZYNC_COINLOG_TXCOUNTS=os.environ.get("HAZYNC_COINLOG_TXCOUNTS",
                                                  os.path.join(REPO, "experimental/libzync-bench/cost/txcounts.txt")),
           HAZYNC_BLOCK=B)

def run(cmd, e, log):
    r = subprocess.run(cmd, env=e, capture_output=True, text=True, errors="replace")
    open(log, "w").write(r.stdout + r.stderr)
    return r.returncode, re.sub(r"\x1b\[[0-9;]*m", "", r.stdout + r.stderr)

# ---- a chunk journal's records (agg_lite.rs ChunkCtx::record's layout, with the trie and the coin log) ----
def records(path):
    b = open(path, "rb").read()
    w = [int.from_bytes(b[i:i + 4], "little") for i in range(0, len(b), 4)]
    assert w[0] == 0xC4A10010, f"{path}: not a chunk journal"
    # header: kind all_valid height block_hash[8] mtp block_time n_records (14 words)
    i, out = 14, []
    for _ in range(w[13]):
        start, count, fw = w[i + 24], w[i + 25], w[i + 26]
        i += 27
        if fw & 2: i += 2 * 26 + 2
        if fw & 1:
            nout = w[i + 10]
            i += 11 + nout * 19
        for _ in range(count):
            f = w[i + 8]
            i += 9 + (8 if f & 1 else 0) + 16 + 8
        out.append((start, count, fw))
    assert i == len(w), f"{path}: {len(w) - i} words left over"
    return w[1], out

def chunks_of(x):
    return sorted(f for f in os.listdir(x) if re.fullmatch(r"chunk_\d+\.r0journal", f))

def export(name, extra):
    x = f"{O}/x_{name}"
    rc, out = run([H, "engine-export", x], dict(env, HAZYNC_LZ_HINTS=f"{O}/base.lzb", **extra), f"{O}/{name}.export.log")
    valid, split_runs = [], 0
    for f in chunks_of(x) if os.path.isdir(x) else []:
        av, recs = records(f"{x}/{f}")
        valid.append(av)
        split_runs += sum(1 for r in recs if r[2] & 2)
    arc, ao = None, ""
    if os.path.exists(f"{x}/agg.in"):
        log = f"{x}/agg.guest.log"
        r = subprocess.run([E, "execute", "--dir", KB, "--input", f"{x}/agg.in", "--self-id", "--journal", f"{x}/agg.j",
                            "--log", log], capture_output=True, text=True, errors="replace")
        arc = r.returncode
        ao = re.sub(r"\x1b\[[0-9;]*m", "", r.stdout + r.stderr + (open(log, errors="replace").read() if os.path.exists(log) else ""))
    agg_ok = arc == 0 and "EXECUTE_OK" in ao and "INVALID" not in ao
    logs = "".join(open(f, errors="replace").read() for f in glob.glob(f"{x}/**/*.log", recursive=True)) if os.path.isdir(x) else ""
    why = sorted(set(re.findall(r"agg-lite: (?:REJECT )?[^\n]*", out + ao + logs)))
    return rc, valid, split_runs, agg_ok, why

rc, _ = run([H, "libzync-hints", f"{O}/base.lzb"], env, f"{O}/base.hints.log")
verdict(rc == 0, "hints (honest block)", f"rc {rc}")
rc, valid, split_runs, agg_ok, why = export("base", {})
verdict(rc == 0 and valid and all(v == 1 for v in valid) and agg_ok and split_runs >= sum(len(v) + 1 for v in split.values()),
        "honest block valid with split transactions",
        f"export rc {rc}, {len(valid)} chunks all_valid {set(valid)}, {split_runs} split runs in the journals, aggregate "
        f"{'valid' if agg_ok else 'NOT valid'}")

# CASES=a,b: only these (the aggregate-only cases are what a deleted aggregate check must turn red)
ALL = ["omit", "script", "amount", "state", "digest", "state_mid", "digest_one"]
CASES = [c for c in os.environ.get("CASES", ",".join(ALL)).split(",") if c]
# The two breaks no chunk can see: each must be refused by the AGGREGATE, by name, with every chunk valid.
AGG_ONLY = {"state_mid": "REJECT a split transaction's scripts' stream is not continuous",
            "digest_one": "REJECT a later run of a transaction holds other coins than its first"}
for case in [c for c in CASES if c in AGG_ONLY]:
    rc, valid, _, agg_ok, why = export(case, {"HAZYNC_TEST_SPLIT_BAD": case})
    line = any(AGG_ONLY[case] in x for x in why)
    verdict(bool(valid) and all(v == 1 for v in valid) and not agg_ok and line, f"{case}: refused by the aggregate alone",
            f"export rc {rc}; {len(valid)} chunks, all_valid {set(valid)}; aggregate {'valid' if agg_ok else 'refuses'}; "
            f"the line '{AGG_ONLY[case]}' {'present' if line else 'ABSENT'}; {'; '.join(why)[:300]}")

for case in [c for c in CASES if c not in AGG_ONLY]:
    rc, valid, _, agg_ok, why = export(case, {"HAZYNC_TEST_SPLIT_BAD": case})
    refused_chunks = [i for i, v in enumerate(valid) if v != 1]
    # refused by a chunk (its all_valid 0, which the aggregate refuses: agg_lite.rs), or by the aggregate with its reason
    refused = bool(refused_chunks) or (not agg_ok and any("REJECT" in x for x in why))
    verdict(refused, f"{case}: no proof for the block",
            f"export rc {rc}; chunks refusing (all_valid 0): {refused_chunks or 'none'}; aggregate "
            f"{'valid' if agg_ok else 'refuses'}; {'; '.join(why)[:300] or 'no agg-lite line'}")

print("SPLIT_PREVOUTS_OK" if bad == 0 else f"SPLIT_PREVOUTS_FAILED ({bad})")
sys.exit(1 if bad else 0)
