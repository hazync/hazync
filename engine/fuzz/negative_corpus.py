#!/usr/bin/env python3
"""negative_corpus.py <product host> <hzengine> <core keys> <metering keys> <block.json> <out dir>: the in-zkVM negative
corpus of history/fuzz-native/negative-corpus.sh, on the ENGINE: every consensus rule it covered violated ONE AT A TIME
in a real block, each of which the engine guest must REFUSE, beside the unmodified block, which must be valid.

How a case runs (no proving; engine/scripts/negatives_engine.py's mechanism): `libzync-hints` then `engine-export`
execute every chunk of the block on the core image; the block's aggregate is then EXECUTED on the metering image
(bench-noverify: it accepts its children without proofs; HAZYNC_ENGINE_DEV's image), from the export's aggregate input
(agg.in), or, when the export stops at the aggregate's collect run, from that run's stream (agg_collect.in).
The violations are the host's own test hooks in build_full (prover/host/src/main.rs, HAZYNC_TEST_*: test-only, inert
unless set), the same seven the RISC Zero corpus used, plus a bad signature, which that corpus lacked
(docs/history/FUZZING.md: "the negative corpus has no bad-signature case"): one byte of an input's DER signature flipped
in the block file.

Refused means: the guest itself said so (a chunk journal with all_valid = 0, or an aggregate that does not finish with
EXECUTE_OK / prints its refusal line, or a guest panic), not that the host failed to build the case: a case whose
export produced no guest execution at all is reported NOT RUN, never refused.
Prints NEGATIVE_CORPUS_OK only if the control is valid and every case is refused."""
import json, os, re, subprocess, sys, time
H, E, K, KM, B, O = (os.path.abspath(a) for a in sys.argv[1:7])
os.makedirs(O, exist_ok=True)
REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))
env = {k: v for k, v in os.environ.items() if not k.startswith("HAZYNC_")}
env.update(HAZYNC_PROFILE_LAYOUT="cost", HAZYNC_CHUNKS="1", HAZYNC_HINT_THREADS=os.environ.get("HAZYNC_HINT_THREADS", "2"),
           HAZYNC_COINLOG_TXCOUNTS=os.path.join(REPO, "experimental/libzync-bench/cost/txcounts.txt"),
           HAZYNC_ENGINE=E, HAZYNC_ENGINE_KEYS=K)
strip = lambda s: re.sub(r"\x1b\[[0-9;]*m", "", s)
bad = 0

def run(cmd, e, log):
    t = time.time()
    r = subprocess.run(cmd, env=e, capture_output=True, text=True, errors="replace")
    out = strip(r.stdout + r.stderr); open(log, "w").write(out)
    return r.returncode, out, time.time() - t

def execute(keys, inp, journal):
    log = journal + ".guest.log"
    r = subprocess.run([E, "execute", "--dir", keys, "--input", inp, "--journal", journal, "--log", log, "--self-id"],
                       capture_output=True, text=True, errors="replace")
    g = open(log, errors="replace").read() if os.path.exists(log) else ""
    return r.returncode, strip(r.stdout + r.stderr + "\n" + g)

def case(name, extra_env, edit=None, chunk_only=False):
    """-> (verdict, detail): verdict 'valid' / 'refused' / 'not run'. chunk_only: only a chunk's all_valid = 0 counts as
    the refusal (the case also breaks the merkle root, which the aggregate would refuse for that reason alone)"""
    global bad
    f = B
    if edit:
        b = json.load(open(B)); edit(b); f = f"{O}/{name}.json"; json.dump(b, open(f, "w"))
    e = dict(env, HAZYNC_BLOCK=f, **extra_env)
    hrc, ho, ht = run([H, "libzync-hints", f"{O}/{name}.lzb"], e, f"{O}/{name}.hints.log")
    x = f"{O}/x_{name}"
    xrc, xo, xt = run([H, "engine-export", x], dict(e, HAZYNC_LZ_HINTS=f"{O}/{name}.lzb"), f"{O}/{name}.export.log")
    words = []
    for c in sorted(p for p in os.listdir(x) if p.endswith(".r0journal") and p.startswith("chunk_")) if os.path.isdir(x) else []:
        j = open(f"{x}/{c}", "rb").read()
        if len(j) >= 8: words.append(int.from_bytes(j[4:8], "little"))
    agg = None
    for inp in ("agg.in", "agg_collect.in"):
        if os.path.exists(f"{x}/{inp}"):
            arc, ao = execute(KM, f"{x}/{inp}", f"{x}/{inp}.j")
            ref = next((l.strip() for l in ao.splitlines() if "aggregate: bv=" in l or "REJECT" in l or "core-reject" in l), None)
            agg = (inp, arc, "EXECUTE_OK" in ao and "INVALID" not in ao and arc == 0, ref, "panicked" in ao)
            break
    chunk_bad = any(w == 0 for w in words)
    guest_ran = bool(words) or agg is not None
    if not guest_ran:
        v = "not run"
    elif chunk_bad or (agg and not agg[2] and not chunk_only):
        v = "refused"
    else:
        v = "valid"
    detail = (f"hints rc {hrc} ({ht:.0f} s), export rc {xrc} ({xt:.0f} s); chunks all_valid {words}; "
              + (f"aggregate {agg[0]} rc {agg[1]} {'EXECUTE_OK' if agg[2] else 'not OK'}: {agg[3] or ('panic' if agg[4] else '-')}" if agg else "no aggregate stream")
              + ("" if v != "not run" else f" | export tail: {xo.strip().splitlines()[-1][:160] if xo.strip() else '-'}"))
    if edit: os.remove(f)
    return v, detail

def verdict(ok, name, what, v, detail):
    global bad
    print(f"{'PASS' if ok else 'WRONG'} {name}: {what} -> {v.upper()} | {detail}", flush=True)
    bad += 0 if ok else 1

v, d = case("control", {})
verdict(v == "valid", "control", "the unmodified block", v, d)
if v != "valid":
    print("the unmodified block is not valid: every refusal below would be meaningless"); print("NEGATIVE_CORPUS_FAILED"); sys.exit(1)

CASES = [   # (host hook, what it corrupts, the rule)
    ("HAZYNC_TEST_BADNBITS", "prev nBits on a non-boundary block", "bad-diffbits"),
    ("HAZYNC_TEST_BADWEIGHT", "+1.1 MB OP_RETURN output on the coinbase", "bad-blk-weight"),
    ("HAZYNC_TEST_BADSIGOPS", "+30,001 OP_CHECKSIG on the coinbase", "bad-blk-sigops"),
    ("HAZYNC_TEST_BADSUBSIDY", "coinbase value +1 satoshi", "bad-cb-amount"),
    ("HAZYNC_TEST_BADMERKLE", "one bit of the header merkle root", "bad-txnmrklroot"),
    ("HAZYNC_TEST_BADPOW", "one bit of the header nonce", "high-hash"),
    ("HAZYNC_TEST_BADBIP34", "the height pushed in the coinbase scriptSig", "bad-cb-height"),
]
for var, what, rule in CASES:
    v, d = case(var.lower(), {var: "1"})
    verdict(v == "refused", var, f"{what} ({rule})", v, d)

def flip_sig(b):
    """flip one byte inside the first DER signature of the first input that carries one (scriptSig push 0x47/0x48 30 ..)"""
    for t in b["txs"]:
        raw = bytearray.fromhex(t["raw"])
        m = re.search(rb"[\x47\x48]\x30[\x44\x45]\x02", bytes(raw))
        if m:
            raw[m.start() + 10] ^= 0x01; t["raw"] = raw.hex(); return
    raise SystemExit("no DER signature found in a scriptSig")
v, d = case("bad_signature", {}, flip_sig, chunk_only=True)
verdict(v == "refused", "bad_signature", "one byte of an input's DER signature: the CHUNK must refuse it (script verification on the engine's signature path)", v, d)
print("NEGATIVE_CORPUS_OK" if bad == 0 else f"NEGATIVE_CORPUS_FAILED ({bad})")
sys.exit(1 if bad else 0)
