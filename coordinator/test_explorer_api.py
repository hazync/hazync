#!/usr/bin/env python3
"""explorer_api.py, the read-only data behind hazync.org's explorer pages, against a fake node and a scratch board:

  1. kind(): each colour from a transaction built for it (coinbase, inscription, rune, data, consolidation, batch, payment);
  2. Node refuses any call but the five the hazync-zapp login allows, before running anything;
  3. /x/block/<h> sums values and fees in whole sats (Decimal, never float), counts kinds, and caches by block hash;
  4. /x/blocks, /x/tx, /x/engine, /x/race answer from the fake node and the scratch board;
  5. bad input is 400 before the node is asked; an unknown path 404; the node's "not found" 404; the node failing 502;
     anything but GET 405.

  python3 test_explorer_api.py            # must PASS
  python3 test_explorer_api.py --control  # kind() calls everything a payment; MUST FAIL
"""
import http.client, json, os, sqlite3, sys, tempfile, threading, time
from decimal import Decimal
import http.server

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import explorer_api as ea  # noqa: E402

CONTROL = "--control" in sys.argv
if CONTROL:
    ea.kind = lambda tx, index: "payment"
    print("CONTROL: kind() calls everything a payment -- the checks below MUST fail")

fails = 0
def check(label, ok, detail=""):
    global fails
    fails += 0 if ok else 1
    print(f"{'ok  ' if ok else 'FAIL'} {label}{('  ' + str(detail)) if detail != '' else ''}")

def out(hexs, value="0.5"):
    return {"value": Decimal(value), "scriptPubKey": {"hex": hexs, "type": "witness_v0_keyhash", "address": "bc1qexample"}}
def vin(witness=(), value="1"):
    return {"txid": "ab" * 32, "vout": 0, "txinwitness": list(witness),
            "prevout": {"value": Decimal(value), "height": 100, "scriptPubKey": {"type": "pubkeyhash", "address": "1Example"}}}

TX = {
    "coinbase": {"txid": "00" * 32, "vsize": 150, "vin": [{"coinbase": "03aa"}], "vout": [out("0014aa", "3.125")]},
    "inscription": {"txid": "01" * 32, "vsize": 200, "vin": [vin(["aa", "20" + "ab" * 32 + "ac0063036f726401"])], "vout": [out("5120aa", "0.00001")]},
    "rune": {"txid": "02" * 32, "vsize": 180, "vin": [vin()], "vout": [out("6a5d0b00", "0"), out("0014aa", "0.9")]},
    "data": {"txid": "03" * 32, "vsize": 170, "vin": [vin()], "vout": [out("6a0568656c6c6f", "0"), out("0014aa", "0.9")]},
    "consolidation": {"txid": "04" * 32, "vsize": 700, "vin": [vin() for _ in range(6)], "vout": [out("0014aa", "5.99")]},
    "batch": {"txid": "05" * 32, "vsize": 400, "vin": [vin()], "vout": [out("0014aa", "0.19") for _ in range(5)]},
    "payment": {"txid": "06" * 32, "vsize": 140, "vin": [vin()], "vout": [out("0014aa", "0.6"), out("0014bb", "0.3999")]},
}

# 1. kind()
for i, (want, tx) in enumerate(TX.items()):
    check(f"kind: {want}", ea.kind(tx, 0 if want == "coinbase" else i) == want, ea.kind(tx, 0 if want == "coinbase" else i))

# 2. Node refuses before running anything
ran = []
n = ea.Node("echo")
orig = ea.subprocess.run
ea.subprocess.run = lambda *a, **k: ran.append(a) or orig(*a, **k)
try:
    n("stop"); check("Node refuses stop", False)
except ValueError:
    check("Node refuses stop, and runs nothing", ran == [])
ea.subprocess.run = orig

# fake node: one block at height 7 holding every kind, tip 7
BLOCK = {"height": 7, "hash": "77" * 32, "previousblockhash": "66" * 32, "merkleroot": "88" * 32, "time": 1798500000,
         "size": 5000, "weight": 20000, "bits": "17034219", "nonce": 42, "difficulty": Decimal("1.5"), "tx": list(TX.values())}
calls = []
def fake(method, *args):
    calls.append(method)
    if method == "getblockcount": return 7
    if method == "getblockhash":
        if int(args[0]) > 7: raise LookupError("Block height out of range")
        return BLOCK["hash"] if int(args[0]) == 7 else f"{int(args[0]):02d}" * 32
    if method == "getblock":
        if args[0] == BLOCK["hash"]: return BLOCK
        h = int(args[0][:2]); return {**BLOCK, "height": h, "hash": args[0], "tx": [TX["coinbase"]]}
    if method == "getblockheader":
        if args[-1:] == ("false",): return args[0][:2] * 80        # the raw header: 80 bytes of its hash's first byte
        return {"height": 7, "time": 1798500000 - (7 - 7) * 600}
    if method == "getrawtransaction":
        if args[0] == "ff" * 32: raise LookupError("No such mempool or blockchain transaction")
        if args[0] == "ee" * 32: raise RuntimeError("node fell over")
        return {**TX["payment"], "blockhash": BLOCK["hash"], "blocktime": 1798500000, "fee": Decimal("0.0001")}
    raise AssertionError(method)

# scratch board
T = tempfile.mkdtemp(prefix="xapi_")
db = f"{T}/c.db"
c = sqlite3.connect(db)
c.execute("CREATE TABLE ranges(id TEXT, lo INT, hi INT, status TEXT, handle TEXT, claimed_at REAL, last_beat REAL)")
c.execute("CREATE TABLE vranges(id TEXT, lo INT, hi INT, handle TEXT, ts REAL)")
now = time.time()
c.execute("INSERT INTO ranges VALUES('r9',9,9,'claimed','alice',?,?)", (now - 30, now - 5))
for i in range(5): c.execute("INSERT INTO vranges VALUES(?,?,?,?,?)", (f"v{i}", i, i, "alice", now - 60 - 1800 * i))
c.execute("INSERT INTO vranges VALUES('f',0,1,'bob',?)", (now - 100,))
c.commit(); c.close()

ex = ea.Explorer(fake, db)
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), ea.handler_for(ex))
threading.Thread(target=srv.serve_forever, daemon=True).start()
def get(path, method="GET"):
    h = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=20)
    h.request(method, path); r = h.getresponse(); body = r.read()
    try: body = json.loads(body)
    except ValueError: pass
    return r.status, body

# 3. block
s, b = get("/x/block/7")
check("block 7: 200", s == 200, s)
if s == 200:
    check("block 7: counts every kind once", b["kinds"] == dict.fromkeys(ea.KINDS, 1), b["kinds"])
    pay = [t for t in b["tx"] if t[1] == "payment"]
    check("payment: value and fee in whole sats", pay and pay[0][3] == 99990000 and pay[0][4] == 10000, pay[:1])
    cb = [t for t in b["tx"] if t[1] == "coinbase"]
    check("coinbase: value 3.125 BTC, no fee", cb and cb[0][3] == 312500000 and cb[0][4] == 0, cb[:1])
n0 = calls.count("getblock"); get("/x/block/7")
check("block 7 again: served from the cache", calls.count("getblock") == n0)

# 4. the other endpoints
s, b = get("/x/blocks?n=3")
check("blocks: newest three, newest first", s == 200 and [x["height"] for x in b["blocks"]] == [7, 6, 5], b if s != 200 else [x["height"] for x in b["blocks"]])
s, b = get("/x/tx/" + "06" * 32)
check("tx: block height, fee, input's source block", s == 200 and b["height"] == 7 and b["fee"] == 10000 and b["inputs"][0]["height"] == 100, b)
s, b = get("/x/engine")
check("engine: alice's claim in progress", s == 200 and [x["lo"] for x in b["claims"]] == [9], b.get("claims") if isinstance(b, dict) else b)
al = [p for p in b.get("provers", []) if p["handle"] == "alice"] if s == 200 else []
check("engine: alice 5 blocks, spread 2/2/1 over the last three hours", al and al[0]["leaves"] == 5 and [x[0] for x in al[0]["hourly"][:3]] == [2, 2, 1], al and al[0]["hourly"][:3])
s, b = get("/x/edge?lo=0&n=10")
check("edge: blocks 0-4 by alice, the 0-1 join by bob, the claim on 9", s == 200 and [x[0] for x in b["leaves"]] == [0, 1, 2, 3, 4]
      and {x[1] for x in b["leaves"]} == {"alice"} and [x[:3] for x in b["folds"]] == [[0, 1, "bob"]] and [x[:2] for x in b["claims"]] == [[9, "alice"]], b)
s, b = get("/x/edge?lo=5&n=3")
check("edge: a window with nothing proven is empty, not an error", s == 200 and b["leaves"] == [] and b["folds"] == [], b)
s, b = get("/x/race")
check("race: a day per day since the board opened, then now", s == 200 and b["days"][0]["day"] == "16.12.2026" and b["days"][-1]["day"] == "now", (s, b["days"][-1] if s == 200 else b))
check("race: the week by prover, alice first", s == 200 and b["week"][0]["handle"] == "alice" and b["week"][0]["leaves"] == 5, b.get("week") if isinstance(b, dict) else b)

# 4b. raw headers, for `hazync headers --to-tip`
s, b = get("/x/headers?lo=5&n=10")
check("headers: 5..7 (the tip ends it), raw hex in height order, with the tip and its hash",
      s == 200 and b["lo"] == 5 and b["tip"] == 7 and b["tip_hash"] == "77" * 32 and b["headers"] == ["05" * 80, "06" * 80, "77" * 80], b)
s, b = get("/x/headers?lo=8&n=1"); check("headers: past the tip is 404", s == 404, (s, b))
ea.HEADER_CACHE_DEPTH = 3                              # heights <= tip - 3 are cached
get("/x/headers?lo=0&n=6"); n0 = calls.count("getblockheader"); s, b = get("/x/headers?lo=0&n=6")
check("headers: deep ones come from the cache, the last few from the node", s == 200 and calls.count("getblockheader") - n0 == 1, calls.count("getblockheader") - n0)
ea.HEADER_CACHE_DEPTH = 100

# 5. refusals
before = len(calls)
for p in ("/x/edge?lo=abc", "/x/edge?lo=1&n=0", "/x/edge?lo=1&n=2001", "/x/blocks?n=0", "/x/blocks?n=21", "/x/blocks?n=abc", "/x/block/abc", "/x/block/-1", "/x/tx/XYZ", "/x/tx/" + "AB" * 32,
          "/x/headers?lo=abc", "/x/headers?lo=1&n=0", "/x/headers?lo=1&n=2017", "/x/headers"):
    s, _ = get(p); check(f"400 {p}", s == 400, s)
s, _ = get("/x/tx/../../etc"); check("refused /x/tx/../../etc (not a path it knows)", s == 404, s)
check("bad input never reached the node", len(calls) == before, calls[before:])
s, _ = get("/x/nope"); check("404 unknown path", s == 404, s)
s, _ = get("/x/block/99"); check("404 a height past the tip", s == 404, s)
s, _ = get("/x/tx/" + "ff" * 32); check("404 an unknown txid", s == 404, s)
s, _ = get("/x/tx/" + "ee" * 32); check("502 the node failing", s == 502, s)
s, _ = get("/x/block/7", "POST"); check("405 POST", s == 405, s)

srv.shutdown()
print(f"\n{'PASS' if fails == 0 else 'FAIL'} ({fails} failed)")
sys.exit(1 if fails else 0)
