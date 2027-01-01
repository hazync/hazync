#!/usr/bin/env python3
"""Read-only data for hazync.org's explorer pages: what is inside a block, a transaction, and the board's own work.

It answers on 127.0.0.1 only; the coordinator relays /api/x/* to it (EXPLORER_URL), the same way it relays the
coin-liveness producer. It never writes: the Bitcoin node is read through a login that may only call getblockhash,
getblock, getblockheader, getrawtransaction and getblockcount (hazync-zapp, rpcwhitelist), and the board database is
opened read-only.

  GET /x/blocks?n=8          the newest n blocks (n <= 20): height, hash, time, size, weight, txs, counts by kind
  GET /x/block/<height>      the block's header fields and every transaction as [txid, kind, vsize, value, fee, ins, outs]
  GET /x/tx/<txid>           a transaction: block, kind, fee, inputs (with the block each came from), outputs
  GET /x/engine              claims in progress, and each prover's work per hour for 24 hours
  GET /x/race                blocks proven and mined per day since the board opened; the last 7 days by prover

Kinds are pattern matches, good enough to colour squares, not an ordinals index: coinbase (transaction 0); inscription
(a witness item holds the ord envelope); rune (an output script starts OP_RETURN OP_13); data (any other OP_RETURN);
consolidation (5 or more inputs, at most 2 outputs); batch (5 or more outputs); otherwise payment.

  python3 explorer_api.py serve 127.0.0.1:8606 --bitcoin-cli "bitcoin-cli -conf=/etc/hazync-engine/zapp-rpc.conf" \
      --db /var/lib/hazync-engine-board/coordinator.db
"""
import argparse, collections, datetime, http.server, json, re, shlex, sqlite3, subprocess, sys, threading, time
from decimal import Decimal

ORD_ENVELOPE = "0063036f7264"     # OP_FALSE OP_IF PUSH3 "ord"
KINDS = ("coinbase", "inscription", "rune", "data", "consolidation", "batch", "payment")
BOARD_OPENED = datetime.datetime(2026, 12, 16, tzinfo=datetime.timezone.utc)
MAX_BLOCKS = 20
MAX_EDGE = 2000                    # blocks in one /x/edge window
MAX_HEADERS = 2016                 # raw headers in one /x/headers answer (one difficulty period)
HEADER_CACHE_DEPTH = 100           # headers this far below the tip are cached: a reorg that deep is not expected
TXID = re.compile(r"^[0-9a-f]{64}$")
HEIGHT = re.compile(r"^[0-9]{1,7}$")


def sats(btc):
    return int((Decimal(str(btc)) * 100_000_000).to_integral_value())


def kind(tx, index):
    """The square's colour: see the module docstring. `tx` is getblock verbosity 2 or 3 / getrawtransaction 2."""
    if index == 0 or any("coinbase" in i for i in tx.get("vin", [])):
        return "coinbase"
    for i in tx.get("vin", []):
        if any(ORD_ENVELOPE in w for w in i.get("txinwitness", [])):
            return "inscription"
    scripts = [o.get("scriptPubKey", {}).get("hex", "") for o in tx.get("vout", [])]
    if any(s.startswith("6a5d") for s in scripts):
        return "rune"
    if any(s.startswith("6a") for s in scripts):
        return "data"
    nin, nout = len(tx.get("vin", [])), len(tx.get("vout", []))
    if nin >= 5 and nout <= 2:
        return "consolidation"
    if nout >= 5:
        return "batch"
    return "payment"


def address(spk):
    return spk.get("address") or "(" + spk.get("type", "unknown") + ")"


class Node:
    """bitcoin-cli, nothing else. Every call is one of the five the login allows."""
    ALLOWED = {"getblockhash", "getblock", "getblockheader", "getrawtransaction", "getblockcount"}

    def __init__(self, cli):
        self.cli = shlex.split(cli)

    def __call__(self, method, *args):
        if method not in self.ALLOWED:
            raise ValueError(f"not an allowed call: {method}")
        out = subprocess.run(self.cli + [method] + [str(a) for a in args], capture_output=True, text=True, timeout=60)
        if out.returncode != 0:
            raise LookupError(out.stderr.strip()[:200])
        s = out.stdout.strip()
        if s[:1] in "{[":
            return json.loads(s, parse_float=Decimal)
        return int(s) if method == "getblockcount" else s


class Explorer:
    def __init__(self, rpc, db_path, cache_blocks=48):
        self.rpc, self.db_path = rpc, db_path
        self.cache = collections.OrderedDict()          # block hash -> summary; a reorg changes the hash, not the entry
        self.cache_blocks = cache_blocks
        self.day_tip = {}                               # midnight (unix) -> tip height then; the past never changes
        self.lock = threading.Lock()
        self.hdr = {}                                   # height -> raw header hex, only for heights >= 100 below the tip

    # ---- the node ----
    def block(self, height):
        h = self.rpc("getblockhash", height)
        with self.lock:
            if h in self.cache:
                self.cache.move_to_end(h)
                return self.cache[h]
        b = self.rpc("getblock", h, 3)
        txs, counts = [], dict.fromkeys(KINDS, 0)
        for n, t in enumerate(b["tx"]):
            k = kind(t, n)
            counts[k] += 1
            value = sum(sats(o["value"]) for o in t["vout"])
            fee = 0 if k == "coinbase" else sum(sats(i["prevout"]["value"]) for i in t["vin"]) - value
            txs.append([t["txid"], k, t["vsize"], value, fee, len(t["vin"]), len(t["vout"])])
        s = {"height": b["height"], "hash": b["hash"], "prev": b.get("previousblockhash"), "merkle": b["merkleroot"],
             "time": b["time"], "size": b["size"], "weight": b["weight"], "bits": b["bits"], "nonce": b["nonce"],
             "difficulty": float(b["difficulty"]), "txs": len(txs), "kinds": counts, "tx": txs}
        with self.lock:
            self.cache[h] = s
            while len(self.cache) > self.cache_blocks:
                self.cache.popitem(last=False)
        return s

    def headers(self, lo, n):
        """Raw 80-byte headers lo..lo+n-1 (hex), in height order, and the node's tip. For `hazync headers --to-tip`, which
        proves them after the fixed benchmark's end: the header-chain guest checks every link, proof of work and
        difficulty retarget itself, so these are data to prove, not something the proof trusts."""
        tip = self.rpc("getblockcount")
        if lo > tip:
            raise LookupError(f"the node's tip is {tip}")
        hi = min(lo + n - 1, tip)
        out = []
        for h in range(lo, hi + 1):
            with self.lock:
                x = self.hdr.get(h)
            if x is None:
                x = self.rpc("getblockheader", self.rpc("getblockhash", h), "false")
                if not re.fullmatch(r"[0-9a-f]{160}", x or ""):
                    raise RuntimeError("the node gave a header that is not 80 bytes")
                if h <= tip - HEADER_CACHE_DEPTH:
                    with self.lock:
                        self.hdr[h] = x
            out.append(x)
        return {"tip": tip, "tip_hash": self.rpc("getblockhash", tip), "lo": lo, "headers": out}

    def blocks(self, n):
        tip = self.rpc("getblockcount")
        out = []
        for height in range(tip, max(-1, tip - n), -1):
            s = self.block(height)
            out.append({k: s[k] for k in ("height", "hash", "time", "size", "weight", "txs", "kinds")})
        return {"tip": tip, "blocks": out}

    def tx(self, txid):
        t = self.rpc("getrawtransaction", txid, 2)
        bh = t.get("blockhash")
        height = self.rpc("getblockheader", bh)["height"] if bh else None
        k = kind(t, 1)                                  # kind() spots a coinbase input itself
        ins = []
        for i in t["vin"]:
            if "coinbase" in i:
                ins.append({"coinbase": True})
                continue
            p = i.get("prevout", {})                    # getrawtransaction 2 (Core 25+) carries the spent coin
            ins.append({"txid": i["txid"], "vout": i["vout"], "address": address(p.get("scriptPubKey", {})),
                        "value": sats(p.get("value", 0)), "height": p.get("height")})
        outs = [{"address": address(o["scriptPubKey"]), "value": sats(o["value"]), "type": o["scriptPubKey"].get("type")}
                for o in t["vout"]]
        fee = sats(t["fee"]) if "fee" in t else 0
        return {"txid": t["txid"], "height": height, "blockhash": bh, "time": t.get("blocktime"), "kind": k,
                "vsize": t["vsize"], "fee": fee, "inputs": ins, "outputs": outs}

    def tip_at(self, ts):
        """The highest block mined at or before `ts` (block time; close enough for a daily chart)."""
        if ts in self.day_tip:
            return self.day_tip[ts]
        lo, hi = 0, self.rpc("getblockcount")
        while lo < hi:
            m = (lo + hi + 1) // 2
            if self.rpc("getblockheader", self.rpc("getblockhash", m))["time"] <= ts:
                lo = m
            else:
                hi = m - 1
        if ts < time.time() - 7200:
            self.day_tip[ts] = lo
        return lo

    # ---- the board ----
    def db(self):
        return sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True, timeout=10)

    def engine(self, now=None):
        now = now or time.time()
        c = self.db()
        try:
            claims = [{"lo": lo, "hi": hi, "handle": h or "", "since": cl, "beat": lb}
                      for lo, hi, h, cl, lb in c.execute(
                          "SELECT lo, hi, handle, claimed_at, last_beat FROM ranges WHERE status='claimed' ORDER BY lo LIMIT 200")]
            hourly = collections.defaultdict(lambda: [[0, 0] for _ in range(24)])
            for h, hr, leaves, folds in c.execute(
                    "SELECT handle, CAST((? - ts) / 3600 AS INT), SUM(lo = hi), SUM(lo < hi) FROM vranges "
                    "WHERE ts > ? GROUP BY handle, 2", (now, now - 86400)):
                if 0 <= hr < 24:
                    hourly[h][hr] = [leaves, folds]
            provers = [{"handle": h, "leaves": a, "folds": b, "first": f, "last": l, "widest": w, "hourly": hourly.get(h, [[0, 0]] * 24)}
                       for h, a, b, f, l, w in c.execute(
                           "SELECT handle, SUM(lo = hi), SUM(lo < hi), MIN(ts), MAX(ts), MAX(hi - lo + 1) FROM vranges "
                           "GROUP BY handle ORDER BY MAX(ts) DESC")]
        finally:
            c.close()
        return {"now": now, "claims": claims, "provers": provers}

    def edge(self, lo, n):
        """Who proved each block in [lo, lo+n), the joins that touch it, and the claims in it: the engine page's grid."""
        hi = lo + n - 1
        c = self.db()
        try:
            leaves = {}
            for h, who, ts in c.execute("SELECT lo, handle, ts FROM vranges WHERE lo = hi AND lo BETWEEN ? AND ? ORDER BY ts", (lo, hi)):
                leaves.setdefault(h, [h, who or "", ts])
            folds = [[a, b, who or "", ts] for a, b, who, ts in c.execute(
                "SELECT lo, hi, handle, ts FROM vranges WHERE lo < hi AND hi >= ? AND lo <= ? AND hi - lo < 4096 ORDER BY lo, hi", (lo, hi))]
            claims = [[a, who or "", since] for a, who, since in c.execute(
                "SELECT lo, handle, claimed_at FROM ranges WHERE status='claimed' AND lo = hi AND lo BETWEEN ? AND ?", (lo, hi))]
        finally:
            c.close()
        return {"lo": lo, "hi": hi, "leaves": sorted(leaves.values()), "folds": folds, "claims": claims}

    def race(self, now=None):
        now = now or time.time()
        c = self.db()
        try:
            days = []
            d = BOARD_OPENED
            while d.timestamp() <= now:
                t = d.timestamp()
                leaves, folds = c.execute("SELECT SUM(lo = hi), SUM(lo < hi) FROM vranges WHERE ts <= ?", (t,)).fetchone()
                days.append({"day": d.strftime("%d.%m.%Y"), "t": int(t), "proven": leaves or 0, "folds": folds or 0, "tip": self.tip_at(int(t))})
                d += datetime.timedelta(days=1)
            leaves, folds = c.execute("SELECT SUM(lo = hi), SUM(lo < hi) FROM vranges").fetchone()
            days.append({"day": "now", "t": int(now), "proven": leaves or 0, "folds": folds or 0, "tip": self.rpc("getblockcount")})
            week = [{"handle": h, "leaves": a, "folds": b} for h, a, b in c.execute(
                "SELECT handle, SUM(lo = hi), SUM(lo < hi) FROM vranges WHERE ts > ? GROUP BY handle ORDER BY 2 DESC", (now - 7 * 86400,))]
            best = dict(c.execute("SELECT handle, MAX(n) FROM (SELECT handle, CAST(ts / 3600 AS INT) h, SUM(lo = hi) n "
                                  "FROM vranges WHERE ts > ? GROUP BY handle, h) GROUP BY handle", (now - 7 * 86400,)).fetchall())
        finally:
            c.close()
        for w in week:
            w["best_hour"] = best.get(w["handle"], 0)
        return {"days": days, "week": week}


def handler_for(ex):
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, code, obj, max_age=0):
            body = json.dumps(obj, separators=(",", ":")).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", f"public, max-age={max_age}" if code == 200 else "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path, _, query = self.path.partition("?")
            q = dict(p.split("=", 1) for p in query.split("&") if "=" in p)
            parts = path.strip("/").split("/")
            try:
                if parts == ["x", "blocks"]:
                    n = q.get("n", "8")
                    if not n.isdigit() or not 1 <= int(n) <= MAX_BLOCKS:
                        return self.send(400, {"error": f"n must be 1..{MAX_BLOCKS}"})
                    return self.send(200, ex.blocks(int(n)), 15)
                if len(parts) == 3 and parts[:2] == ["x", "block"]:
                    if not HEIGHT.match(parts[2]):
                        return self.send(400, {"error": "a block height"})
                    return self.send(200, ex.block(int(parts[2])), 60)
                if len(parts) == 3 and parts[:2] == ["x", "tx"]:
                    if not TXID.match(parts[2]):
                        return self.send(400, {"error": "a 64-character lowercase hex txid"})
                    return self.send(200, ex.tx(parts[2]), 60)
                if parts == ["x", "engine"]:
                    return self.send(200, ex.engine(), 10)
                if parts == ["x", "edge"]:
                    lo, n = q.get("lo", ""), q.get("n", "1000")
                    if not HEIGHT.match(lo) or not n.isdigit() or not 1 <= int(n) <= MAX_EDGE:
                        return self.send(400, {"error": f"lo a block height, n 1..{MAX_EDGE}"})
                    return self.send(200, ex.edge(int(lo), int(n)), 10)
                if parts == ["x", "headers"]:
                    lo, n = q.get("lo", ""), q.get("n", str(MAX_HEADERS))
                    if not HEIGHT.match(lo) or not n.isdigit() or not 1 <= int(n) <= MAX_HEADERS:
                        return self.send(400, {"error": f"lo a block height, n 1..{MAX_HEADERS}"})
                    return self.send(200, ex.headers(int(lo), int(n)), 30)
                if parts == ["x", "race"]:
                    return self.send(200, ex.race(), 300)
                return self.send(404, {"error": "not found"})
            except LookupError as e:
                return self.send(404, {"error": str(e) or "not found"})
            except Exception as e:                       # the node or the database misbehaving: say so, do not hang
                return self.send(502, {"error": type(e).__name__})

        def do_POST(self):
            self.send(405, {"error": "read-only"})
        do_PUT = do_DELETE = do_PATCH = do_POST
    return H


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["serve"])
    ap.add_argument("listen")
    ap.add_argument("--bitcoin-cli", required=True)
    ap.add_argument("--db", required=True)
    a = ap.parse_args()
    host, port = a.listen.rsplit(":", 1)
    if host not in ("127.0.0.1", "::1", "localhost"):
        sys.exit("explorer_api listens on this machine only; the coordinator relays it")
    ex = Explorer(Node(a.bitcoin_cli), a.db)
    http.server.ThreadingHTTPServer((host, int(port)), handler_for(ex)).serve_forever()


if __name__ == "__main__":
    main()
