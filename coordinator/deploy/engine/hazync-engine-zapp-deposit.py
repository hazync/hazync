#!/usr/bin/env python3
"""The deposit zAPP's producer on the ENGINE board (docs/libzync/DEPOSIT_ZAPP.md, 21.12.2026), local only, behind the
coordinator's /api/zapp/deposit/* (ZAPP_DEPOSIT_URL). `hazync-zapp-deposit build` has no service mode, so this wraps it:

  GET /tip                     {"tip": H}: the height of the proof the bundles are built on (the tip follower's newest)
  GET /deposit/<txid>          the deposit bundle (JSON) for that transaction, built on the board's proof of 1..H and the
                               history.bin of the same run; 404 when the node has no such transaction, or it is in a block
                               above H (not proven yet); 503 while the follower is between heights

The bundle proves nothing by itself being served: the page checks it with the zAPP's own module against the reader's own
question (txid, output, amount). Nothing here is trusted. One build at a time (a build reads a ~0.5 MB proof and the
history in memory), at most BUILD_TIMEOUT_S each; bundles are cached per height and the cache of older heights dropped.

  hazync-engine-zapp-deposit.py <addr> <port>
Env: ZAPP_SERVE_DIR (at.json, proof.rcpt, history.bin; default /var/lib/hazync-engine-board/zapp-tip), ZAPP_DEPOSIT_BIN,
     ZAPP_DEPOSIT_CACHE (a writable directory), ZAPP_BITCOIN_CLI (a bitcoin-cli command, split on spaces; its login needs
     only getrawtransaction, getblockheader and getblock), BUILD_TIMEOUT_S (120).
"""
import http.server, json, os, re, shutil, subprocess, sys, threading

SERVE = os.environ.get("ZAPP_SERVE_DIR", "/var/lib/hazync-engine-board/zapp-tip")
BIN = os.environ.get("ZAPP_DEPOSIT_BIN", "/opt/hazync-engine/bin/hazync-zapp-deposit")
CACHE = os.environ.get("ZAPP_DEPOSIT_CACHE", "/var/lib/hazync-engine-zapp-deposit")
# the block forest on disk (`build --store`, v1.0.4, ROADMAP 7.7): kept across heights, extended from each history copy
STORE = os.environ.get("ZAPP_DEPOSIT_STORE", os.path.join(CACHE, "store"))
CLI = os.environ.get("ZAPP_BITCOIN_CLI", "/usr/local/bin/bitcoin-cli -conf=/etc/hazync-engine/zapp-rpc.conf")
TIMEOUT = int(os.environ.get("BUILD_TIMEOUT_S", "120"))
LOCK = threading.Lock()


def tip():
    """The newest height the tip follower serves, or None (at.json missing or unreadable)."""
    try:
        return max(int(a["height"]) for a in json.load(open(os.path.join(SERVE, "at.json"))))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def node(*args):
    r = subprocess.run(CLI.split() + list(args), capture_output=True, text=True, timeout=30)
    return r.stdout if r.returncode == 0 else None


def height_of(txid):
    """The height of the block holding txid, from the box's node (txindex), or None (no such transaction, or unmined)."""
    out = node("getrawtransaction", txid, "true")
    try:
        bh = json.loads(out)["blockhash"] if out else None
        return int(json.loads(node("getblockheader", bh))["height"]) if bh else None
    except (ValueError, KeyError, TypeError):
        return None


def build(txid):
    """(status, body) for /deposit/<txid>."""
    H = tip()
    if H is None:
        return 503, {"error": "the board serves no proof yet"}
    h = height_of(txid)
    if h is None:
        return 404, {"error": "the board's node has no such transaction in a block"}
    if h > H:
        return 404, {"error": f"the transaction is in block {h}, above the board's proof from genesis ({H}): not proven yet",
                     "height": h, "tip": H}
    d = os.path.join(CACHE, str(H))
    f = os.path.join(d, f"{txid}.json")
    with LOCK:
        if not os.path.exists(f):
            os.makedirs(d, exist_ok=True)
            for old in os.listdir(CACHE):                       # only the current height's bundles are kept
                if old != str(H) and os.path.join(CACHE, old) != STORE:
                    shutil.rmtree(os.path.join(CACHE, old), ignore_errors=True)
            # the proof and history of ONE run: copied together, then checked to be at H (the follower may move on)
            work = os.path.join(d, ".work")
            os.makedirs(work, exist_ok=True)
            for n in ("proof.rcpt", "history.bin"):
                shutil.copyfile(os.path.join(SERVE, n), os.path.join(work, n))
            if tip() != H:
                return 503, {"error": "the board moved to a new height while building: ask again"}
            try:
                r = subprocess.run([BIN, "build", "--core", os.path.join(work, "proof.rcpt"),
                                    "--history", os.path.join(work, "history.bin"), "--store", STORE,
                                    "--height", str(h), "--txid", txid,
                                    "--bitcoin-cli", CLI, "-o", f + ".tmp"], capture_output=True, text=True, timeout=TIMEOUT)
            except subprocess.TimeoutExpired:
                return 503, {"error": f"building the bundle took longer than {TIMEOUT} s"}
            if r.returncode != 0 or not os.path.exists(f + ".tmp"):
                # the builder's own words, last line only (it names what did not fit)
                return 502, {"error": "the bundle could not be built: " + (r.stderr.strip().splitlines() or ["?"])[-1][:300]}
            os.replace(f + ".tmp", f)
    return 200, open(f, "rb").read()


class H(http.server.BaseHTTPRequestHandler):
    def send(self, code, body):
        b = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        p = self.path.split("?")[0]
        if p == "/tip":
            t = tip()
            return self.send(200 if t is not None else 503, {"tip": t})
        m = re.fullmatch(r"/deposit/([0-9a-f]{64})", p)
        if not m:
            return self.send(404, {"error": "routes: /tip, /deposit/<txid>"})
        try:
            return self.send(*build(m.group(1)))
        except Exception as e:                                  # never a traceback to a client
            return self.send(500, {"error": type(e).__name__})

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    http.server.ThreadingHTTPServer((sys.argv[1], int(sys.argv[2])), H).serve_forever()
