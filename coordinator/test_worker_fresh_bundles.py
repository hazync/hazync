#!/usr/bin/env python3
"""A worker proves the board's CURRENT block inputs, keeps none, and hands back a block a reorg took (beta.1 review,
02.12.2026).

The real HTTP handler on a loopback port and the real worker functions against it. What is checked:
- a leaf already in BUNDLE_DIR (an earlier run's, the orphaned branch's after a reorg) is NOT proved: fetch_bundles
  replaces it with what the board serves now;
- the inputs of a proved range are deleted once it is proved (cmd_prove's finally), so the cache does not grow with
  every block;
- when the board answers a claimed block's proof with 409 reorged, `hazync run` releases that claim, and another key
  is offered the block straight away (it used to be held for CLAIM_TTL with no proof coming);
- a proof that is simply accepted does not release anything.

  python3 test_worker_fresh_bundles.py            # must PASS
  python3 test_worker_fresh_bundles.py --control  # the old worker (cached leaf trusted, never released): MUST FAIL
"""
import importlib.machinery
import importlib.util
import os
import sys
import tempfile
import threading
import time

_tmpdb = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
os.environ["COORD_DB"] = _tmpdb.name
os.environ["COORD_SPINE"] = tempfile.mkdtemp(prefix="spine_")
os.environ["COORD_PROOFS"] = tempfile.mkdtemp(prefix="proofs_")
os.environ["VERIFY_MODE"] = "mock"
os.environ["COORD_ALLOW_MOCK"] = "1"
os.environ["TIP_CACHE_TTL"] = "0"
os.environ["CLAIM_RETAKE_WAIT"] = "0"
os.environ["CLAIM_OPEN_MAX"] = "0"
os.environ["HAZYNC_HOME"] = tempfile.mkdtemp(prefix="hz_worker_")
os.environ["BUNDLE_DIR"] = tempfile.mkdtemp(prefix="hz_bundles_")
os.environ.setdefault("COORD_WEB", os.path.dirname(os.path.abspath(__file__)))
CONTROL = "--control" in sys.argv
HERE = os.path.dirname(os.path.abspath(__file__))

sys.path.insert(0, HERE)
import server  # noqa: E402
server.init_db()
server.provable_tip = lambda: 1_000
server.witness_available = lambda h: True
NEW_LEAF = b"LZLEAF02" + b"the new branch's block"
server.serve_witness = None                     # not used: the worker's get() is answered below

httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.H)
threading.Thread(target=httpd.serve_forever, daemon=True).start()
os.environ["COORD_URL"] = f"http://127.0.0.1:{httpd.server_address[1]}"

src = open(os.path.join(HERE, "hazync")).read()
if CONTROL:
    print("CONTROL: the old worker (a cached leaf is proved as it is; a reorged claim is kept) -- the checks below MUST fail")
    for a, b in (("        for old in (bf, lf):\n            try:\n                os.remove(old)\n",
                  "        for old in ():\n            try:\n                os.remove(old)\n"),
                 ("        if claimed and rng in REORGED:\n", "        if False:\n"),
                 ("        drop_bundles(start, hi)                          # and the inputs", "        pass  # and the inputs")):
        assert src.count(a) == 1, a
        src = src.replace(a, b)
    src = src.replace("        if os.path.exists(bf) or os.path.exists(lf):\n            continue\n", "", 1)
    src = src.replace("    for h in range(lo, hi + 1):\n        bf = os.path.join(BUNDLES, f\"bundle_{h}.json\")\n",
                      "    for h in range(lo, hi + 1):\n        bf = os.path.join(BUNDLES, f\"bundle_{h}.json\")\n"
                      "        if os.path.exists(bf) or os.path.exists(os.path.join(BUNDLES, f\"leaf_{h}.bin\")):\n"
                      "            continue\n", 1)
path = os.path.join(os.environ["HAZYNC_HOME"], "hazync_under_test.py")
open(path, "w").write(src)
loader = importlib.machinery.SourceFileLoader("hz", path)
hz = importlib.util.module_from_spec(importlib.util.spec_from_loader("hz", loader))
loader.exec_module(hz)

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from cryptography.hazmat.primitives import serialization  # noqa: E402

fails = 0


def check(cond, what):
    global fails
    print(("  ok   " if cond else "  FAIL ") + what)
    fails += 0 if cond else 1


def key():
    sk = Ed25519PrivateKey.generate()
    return sk, sk.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()


SK, PK = key()
OTHER_SK, OTHER = key()
hz.identity = lambda: (SK, PK, "tester")
real_get = hz.get
hz.get = lambda p: NEW_LEAF if p.startswith("/api/witness/") else real_get(p)
leaf = lambda h: os.path.join(hz.BUNDLES, f"leaf_{h}.bin")

print("== a cached leaf from before a reorg is not proved ==")
os.makedirs(hz.BUNDLES, exist_ok=True)
with open(leaf(5), "wb") as fh:
    fh.write(b"LZLEAF02" + b"the orphaned block")
ok = hz.fetch_bundles(5, 5)
got = open(leaf(5), "rb").read() if os.path.exists(leaf(5)) else b""
check(ok and got == NEW_LEAF, f"fetch_bundles replaces the cached leaf with the board's current one ({got[8:]!r})")

print("== a proved range's inputs are not kept ==")
with open(leaf(7), "wb") as fh:
    fh.write(b"x")
hz.HOSTBIN = sys.executable                 # exists; never run (the prove loop is stubbed)
hz._run_with_seg_retry = lambda *a, **k: None
hz._prover_out = lambda work, name: type("P", (), {"name": name, "read_bytes": lambda self: b"r"})()
hz._fold_and_save = lambda parts, out, work, env: None
hz.cmd_prove(["7"])
check(not os.path.exists(leaf(7)), "the range's leaf is deleted once it is proved")


def row(rng):
    c = server.db()
    r = c.execute("SELECT status, assignee FROM ranges WHERE id=?", (str(rng),)).fetchone()
    c.close()
    return (r["status"], r["assignee"]) if r else None


def other_claim():
    nonce, ts = os.urandom(8).hex(), int(time.time())
    return server.claim({"pubkey": OTHER, "handle": "other", "nonce": nonce, "ts": ts,
                         "sig": OTHER_SK.sign(f"claim:{nonce}:{ts}".encode()).hex()})[1].get("range")


def run_with_answer(answer):
    c = server.db()
    c.execute("DELETE FROM ranges")
    c.commit()
    c.close()
    server._release_seen.clear()
    seen = {}

    def prove(args, claimed=False, **kw):
        seen["rng"] = args[0]

    def submit(args):
        hz.post = lambda p, body: answer
        ok, _ = hz._post_receipt(args[0], b"r", SK, PK, "tester")
        sys.exit(0 if ok else 1)
    hz.cmd_prove, hz.cmd_submit = prove, submit
    try:
        hz.cmd_run([])
    except SystemExit:
        pass
    hz.post = real_post
    return seen.get("rng")


real_post = hz.post
print("== a reorged answer hands the claimed block back ==")
b = run_with_answer({"error": "reorged: the chain moved under this block", "reorged": True})
st = row(b)
check(b is not None and (st is None or st[0] == "open"), f"block {b} is released after the reorged answer ({st})")
nxt = other_claim()
check(nxt == b, f"another key is offered block {b} straight away (got {nxt})")
print("== an accepted proof releases nothing ==")
b = run_with_answer({"ok": True})
check(row(b) == ("claimed", PK), f"block {b} stays this key's after an accepted proof ({row(b)})")

httpd.shutdown()
if CONTROL:
    if fails >= 3:
        print(f"CONTROL OK: {fails} checks fail on the old worker, as they must")
        sys.exit(0)
    print(f"CONTROL BROKEN: only {fails} failed -- this test proves nothing")
    sys.exit(1)
print("PASS" if not fails else f"FAIL ({fails})")
sys.exit(1 if fails else 0)
