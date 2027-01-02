#!/usr/bin/env python3
"""The coordinator's zyncAPP relay (/api/zync/*) passes only read-only fact paths to the local zync-serve.

  1. with no ZYNC_SERVE_URL the endpoint is 404 and nothing is contacted;
  2. a fact path (/tip, /trie/balance|history/<spk>, /trie/coin/<spk>/<txid>/<vout>) is relayed, body unchanged;
  3. anything else (other paths, traversal, non-hex) is 400 and never reaches zync-serve; a query string is dropped,
     but for `at=<height>` (ZAPP_FOLLOWER Z4), passed on as a height and nothing else;
  4. the fact service's 404 stays a 404; it being down is a 502, not a hang or a 500;
  5. /api/zync/proof serves ZYNC_PROOF's bytes from the coordinator (404 unset or missing), never relayed;
  6. /api/zapp/live/* (the liveness producer, ZAPP_LIVE_URL): 404 unset; /tip, /live/<h|tip>/<txid>/<vout> and
     /supply/<tip>/<h> relayed
     unchanged, anything else 400 before the service, a query string dropped;
  7. /api/zapp/deposit/* (the deposit builder, ZAPP_DEPOSIT_URL): the same, for /tip and /deposit/<txid>; its 404 stays
     a 404 with the builder's reason;
  8. /api/x/* (the explorer data service, EXPLORER_URL): 404 unset; its six paths relayed, the query rebuilt from whole
     numbers (n, lo) and nothing else; anything else 400 before the service.

  python3 test_zync_relay.py            # must PASS
  python3 test_zync_relay.py --control  # the path filter accepts anything; MUST FAIL
"""
import http.server, json, os, re, sys, tempfile, threading, urllib.request, urllib.error

CONTROL = "--control" in sys.argv
T = tempfile.mkdtemp(prefix="zync_")
for k, v in dict(COORD_DB=f"{T}/c.db", COORD_STATE=f"{T}/st", COORD_PROOFS=f"{T}/p", COORD_SPINE=f"{T}/sp",
                 WITNESS_DIR=f"{T}/w", VERIFY_MODE="mock", COORD_ALLOW_MOCK="1").items():
    os.environ[k] = v
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import server  # noqa: E402
server.init_db()
if CONTROL:
    server._ZYNC_PATH = re.compile(r".*")
    server._LIVE_PATH = re.compile(r".*")
    server._DEPOSIT_PATH = re.compile(r".*")
    server._X_PATH = re.compile(r".*")
    print("CONTROL: the relay's path filter accepts anything -- the checks below MUST fail")

seen = []
class Fake(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        seen.append(self.path)
        if self.path.startswith("/trie/balance/dead") or self.path.startswith("/deposit/dede"):
            self.send_response(404); self.end_headers(); self.wfile.write(b'{"error":"unknown"}'); return
        body = json.dumps({"path": self.path, "tip": 200}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(body)
    def log_message(self, *a): pass
fake = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
threading.Thread(target=fake.serve_forever, daemon=True).start()
coord = server.ThreadingHTTPServer(("127.0.0.1", 0), server.H)
threading.Thread(target=coord.serve_forever, daemon=True).start()
C = f"http://127.0.0.1:{coord.server_address[1]}"

def get(path):
    try:
        with urllib.request.urlopen(C + path, timeout=30) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()

fails = 0
def check(cond, what):
    global fails
    print(("  ok   " if cond else "  FAIL ") + what); fails += 0 if cond else 1

server.ZYNC_SERVE = ""
code, _ = get("/api/zync/tip")
check(code == 404 and not seen, "no ZYNC_SERVE_URL: 404, nothing contacted")

server.ZYNC_SERVE = f"http://127.0.0.1:{fake.server_address[1]}"
SPK, TX = "76a914" + "ab" * 20 + "88ac", "cd" * 32
for p in ("/tip", f"/trie/balance/{SPK}", f"/trie/history/{SPK}", f"/trie/coin/{SPK}/{TX}/0"):
    code, body = get("/api/zync" + p)
    check(code == 200 and json.loads(body).get("path") == p, f"relayed unchanged: {p[:40]}")
seen.clear()
code, _ = get(f"/api/zync/trie/balance/{SPK}?x=1&y=/admin")
check(code == 200 and seen == [f"/trie/balance/{SPK}"], f"a query string never reaches zync-serve (it saw {seen})")
# Z4 (ZAPP_FOLLOWER §5): the proof's height the page holds, `?at=<h>`, is passed on (ZYNC_RELAY_AT=1, zync-serve's tip
# mode), and only as a height; without ZYNC_RELAY_AT (an older zync-serve) it is dropped like any query
seen.clear()
code, _ = get(f"/api/zync/trie/balance/{SPK}?at=976500")
check(code == 200 and seen == [f"/trie/balance/{SPK}"], f"ZYNC_RELAY_AT unset: at dropped (it saw {seen})")
server.ZYNC_RELAY_AT = True
seen.clear()
code, _ = get(f"/api/zync/trie/balance/{SPK}?at=976500&x=1")
check(code == 200 and seen == [f"/trie/balance/{SPK}?at=976500"], f"at=<h> passed on, nothing else (it saw {seen})")
seen.clear()
for bad in ("97x", "-1", "1/../../admin", "1%26y%3D2", "1234567890"):
    code, _ = get(f"/api/zync/trie/balance/{SPK}?at={bad}")
    check(code == 400 and not seen, f"at={bad}: refused before zync-serve ({code})")
    seen.clear()
server.ZYNC_RELAY_AT = False
seen.clear()
for p in ("/coin/tip/5", "/trie/balance/xyz", "/trie/../tip", "/trie/history/",
          f"/trie/coin/{SPK}/{TX}/0/extra", "/find/" + "ab" * 32, "/admin"):
    code, _ = get("/api/zync" + p)
    check(code in (400, 404) and not seen, f"refused before zync-serve: {p[:40]} ({code})")
    seen.clear()
code, _ = get("/api/zync/trie/balance/dead")
check(code == 404, "the fact service's 404 stays 404")
# /api/zync/proof: the receipt the facts are at, served from ZYNC_PROOF by the coordinator itself (never relayed)
seen.clear()
server.ZYNC_PROOF = ""
code, _ = get("/api/zync/proof")
check(code == 404 and not seen, "no ZYNC_PROOF: /api/zync/proof is 404 and zync-serve is not asked")
pf = os.path.join(T, "zapp-proof.rcpt"); open(pf, "wb").write(b"\x00receipt bytes\xff" * 3)
server.ZYNC_PROOF = pf
code, body = get("/api/zync/proof")
check(code == 200 and body == open(pf, "rb").read() and not seen, "ZYNC_PROOF set: its bytes, unchanged, not relayed")
server.ZYNC_PROOF = pf + ".missing"
code, _ = get("/api/zync/proof")
check(code == 404, "ZYNC_PROOF names a missing file: 404")
# 6. the liveness relay
seen.clear()
server.ZAPP_LIVE = ""
code, _ = get(f"/api/zapp/live/live/tip/{TX}/0")
check(code == 404 and not seen, "no ZAPP_LIVE_URL: 404, nothing contacted")
server.ZAPP_LIVE = f"http://127.0.0.1:{fake.server_address[1]}"
for p in ("/tip", f"/live/tip/{TX}/0", f"/live/8668/{TX}/12", "/supply/126368/120000", "/supply/200/0"):
    seen.clear()
    code, body = get("/api/zapp/live" + p + "?x=1")
    check(code == 200 and json.loads(body).get("path") == p and seen == [p], f"liveness relayed unchanged: {p[:30]}")
for p in ("/live/tip/" + TX, f"/live/x/{TX}/0", f"/live/tip/{TX[:-2]}/0", f"/live/tip/{TX}/0/x", "/admin", "/", "/live/../tip",
          f"/live/12345678901/{TX}/0", f"/live/tip/{TX.upper()}/0", "/supply/tip/170", "/supply/200", "/supply/200/170/1",
          "/supply/1234567890/1", "/supply/-1/1", "/supply/200/17a"):
    seen.clear()
    code, _ = get("/api/zapp/live" + p)
    check(code in (400, 404) and not seen, f"liveness refused before the service: {p[:34]} ({code})")
# 7. the deposit relay
seen.clear()
server.ZAPP_DEPOSIT = ""
code, _ = get(f"/api/zapp/deposit/deposit/{TX}")
check(code == 404 and not seen, "no ZAPP_DEPOSIT_URL: 404, nothing contacted")
server.ZAPP_DEPOSIT = f"http://127.0.0.1:{fake.server_address[1]}"
for p in ("/tip", f"/deposit/{TX}"):
    seen.clear()
    code, body = get("/api/zapp/deposit" + p + "?x=1")
    check(code == 200 and json.loads(body).get("path") == p and seen == [p], f"deposit relayed unchanged: {p[:30]}")
for p in (f"/deposit/{TX}/0", f"/deposit/{TX[:-2]}", f"/deposit/{TX.upper()}", "/deposit/", "/admin", "/deposit/../tip",
          f"/live/tip/{TX}/0"):
    seen.clear()
    code, _ = get("/api/zapp/deposit" + p)
    check(code in (400, 404) and not seen, f"deposit refused before the service: {p[:34]} ({code})")
seen.clear()
code, body = get("/api/zapp/deposit/deposit/" + "de" * 32)
check(code == 404 and "unknown" in body.decode(), f"the builder's 404 stays a 404, with its reason ({code} {body[:60]!r})")
# 8. the explorer data relay
seen.clear()
server.EXPLORER = ""
code, _ = get("/api/x/engine")
check(code == 404 and not seen, "no EXPLORER_URL: 404, nothing contacted")
server.EXPLORER = f"http://127.0.0.1:{fake.server_address[1]}"
for p, want in (("/blocks?n=5", "/x/blocks?n=5"), ("/blocks", "/x/blocks?n=8"), ("/block/120000", "/x/block/120000"),
                (f"/tx/{TX}", f"/x/tx/{TX}"), ("/engine?x=1", "/x/engine"), ("/race", "/x/race"),
                ("/edge?lo=121100&n=2000&evil=1", "/x/edge?lo=121100&n=2000"),
                ("/headers?lo=975279&n=2016", "/x/headers?lo=975279&n=2016"), ("/headers?lo=975279", "/x/headers?lo=975279&n=2016")):
    seen.clear()
    code, body = get("/api/x" + p)
    check(code == 200 and seen == [want], f"explorer relayed as {want[:40]} ({code} {seen})")
for p in ("/admin", "/block/abc", "/block/12345678", f"/tx/{TX.upper()}", f"/tx/{TX[:-2]}", "/blocks?n=abc", "/blocks?n=100",
          "/edge?lo=x&n=5", "/edge?n=5", "/headers?lo=x", "/headers?n=5", "/headers?lo=1&n=20000", "/block/../engine", "/x/engine", "/blocks?n=5%26lo=1"):
    seen.clear()
    code, _ = get("/api/x" + p)
    check(code in (400, 404) and not seen, f"explorer refused before the service: {p[:34]} ({code})")
fake.shutdown(); fake.server_close()
code, _ = get("/api/zync/tip")
check(code == 502, f"the fact service down: 502 ({code})")

print(f"{'CONTROL: ' if CONTROL else ''}{fails} failure(s)")
coord.shutdown()
if CONTROL:
    sys.exit(0 if fails else 1)
sys.exit(1 if fails else 0)
