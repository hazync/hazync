#!/usr/bin/env python3
"""API keys, metering and credit on the zApp answer routes (apikeys.py, ROADMAP 7.9):

  1. with the defaults (BILLING=0, no free limit) an answer needs no key and is counted as "anon"; the proof file,
     /tip and every non-answer route are not metered;
  2. the free limit: past ANSWER_FREE_PER_HOUR an IP without a key gets 429, and the request never reaches the fact
     service; a valid key goes on; a wrong or disabled key is 401 whatever BILLING is, before the fact service;
  3. BILLING=1: a credit key pays its price per answer and gets 402 when its credit can't cover the next one; an
     enterprise key is never charged; a failed answer (the service's 404) is neither charged nor counted;
  4. GET /api/key tells the holder its plan, credit and answers; the CORS headers allow X-API-Key;
  5. the admin command creates a key it prints once, stores only its hash, and adds credit.

  python3 test_api_keys.py            # must PASS
  python3 test_api_keys.py --control  # the gate lets everything through; MUST FAIL
"""
import contextlib, http.server, io, json, os, sqlite3, sys, tempfile, threading, urllib.request, urllib.error

CONTROL = "--control" in sys.argv
T = tempfile.mkdtemp(prefix="apikeys_")
for k, v in dict(COORD_DB=f"{T}/c.db", COORD_STATE=f"{T}/st", COORD_PROOFS=f"{T}/p", COORD_SPINE=f"{T}/sp",
                 WITNESS_DIR=f"{T}/w", VERIFY_MODE="mock", COORD_ALLOW_MOCK="1").items():
    os.environ[k] = v
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import server  # noqa: E402
import apikeys  # noqa: E402
server.init_db()
if CONTROL:
    apikeys.gate = lambda c, ip, key, kind, now=None: (None, apikeys.key_sha(key) if key else "anon")
    print("CONTROL: the gate lets everything through -- the checks below MUST fail")

seen = []
class Fake(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        seen.append(self.path)
        if "dead" in self.path:
            self.send_response(404); self.end_headers(); self.wfile.write(b'{"error":"unknown"}'); return
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers()
        self.wfile.write(json.dumps({"path": self.path}).encode())
    def log_message(self, *a): pass
fake = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
threading.Thread(target=fake.serve_forever, daemon=True).start()
F = f"http://127.0.0.1:{fake.server_address[1]}"
server.ZYNC_SERVE = server.ZAPP_LIVE = server.ZAPP_DEPOSIT = F
coord = server.ThreadingHTTPServer(("127.0.0.1", 0), server.H)
threading.Thread(target=coord.serve_forever, daemon=True).start()
C = f"http://127.0.0.1:{coord.server_address[1]}"

def get(path, key=None, method="GET"):
    req = urllib.request.Request(C + path, method=method, headers={"X-API-Key": key} if key else {})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)

fails = 0
def check(cond, what):
    global fails
    print(("  ok   " if cond else "  FAIL ") + what); fails += 0 if cond else 1

def usage(who, kind):
    c = sqlite3.connect(os.environ["COORD_DB"])
    r = c.execute("SELECT COALESCE(SUM(n),0) FROM api_usage WHERE who=? AND kind=?", (who, kind)).fetchone()[0]
    c.close(); return r

def admin(*args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        apikeys.main(["--db", os.environ["COORD_DB"], *args])
    return out.getvalue()

SPK, TX = "76a914" + "ab" * 20 + "88ac", "cd" * 32
LOOK = f"/api/zync/trie/balance/{SPK}"
LIVE = f"/api/zapp/live/live/tip/{TX}/0"
DEP = f"/api/zapp/deposit/deposit/{TX}"

print("== 1. defaults: free, no key needed, counted as anon")
for p in (LOOK, LIVE, DEP):
    code, _, _ = get(p)
    check(code == 200, f"no key, BILLING=0: {p[:34]} answered ({code})")
check(usage("anon", "lookup") == 2 and usage("anon", "deposit") == 1, "counted: 2 anon lookups, 1 anon deposit")
for p in ("/api/zync/tip", "/api/zapp/live/tip", "/api/zapp/deposit/tip"):
    get(p)
check(usage("anon", "lookup") == 2 and usage("anon", "deposit") == 1, "a /tip is not metered")

print("== 2. the free limit, and keys")
out = admin("create", "--label", "Acme")
KEY = out.split("key (shown once, give it to Acme): ")[1].split()[0]
c = sqlite3.connect(os.environ["COORD_DB"])
check(KEY.startswith("hzapi_") and c.execute("SELECT COUNT(*) FROM api_keys WHERE key_sha=?", (apikeys.key_sha(KEY),)).fetchone()[0] == 1
      and KEY not in json.dumps(c.execute("SELECT * FROM api_keys").fetchall()), "create: the key is printed once, only its hash is stored")
c.close()
apikeys.ANSWER_FREE_PER_HOUR = 3
apikeys._free.clear()
codes = [get(LOOK)[0] for _ in range(4)]
check(codes == [200, 200, 200, 429], f"free limit 3/h: the 4th answer without a key is 429 ({codes})")
seen.clear()
get(LOOK)
check(not seen, "a refused answer never reaches the fact service")
code, _, _ = get(LOOK, KEY)
check(code == 200, f"over the free limit, a valid key still gets its answer ({code})")
seen.clear()
code, _, _ = get(LOOK, "hzapi_" + "00" * 24)
check(code == 401 and not seen, f"a wrong key is 401, before the fact service ({code})")
code, _, _ = get("/api/meta")
check(code != 429, f"non-answer routes ignore the answer limit ({code})")
code, _, _ = get("/api/zync/proof")
check(code != 429, f"the proof file is not an answer ({code})")
apikeys.ANSWER_FREE_PER_HOUR = 0

print("== 3. BILLING=1: credit, enterprise, failures")
apikeys.BILLING = True
out = admin("create", "--label", "Payg")
PAY = out.split("give it to Payg): ")[1].split()[0]
admin("credit", apikeys.key_sha(PAY)[:12], "--usd", "0.004")            # two lookups at $0.002
codes = [get(LOOK, PAY)[0] for _ in range(3)]
check(codes == [200, 200, 402], f"$0.004 of credit buys two $0.002 lookups, then 402 ({codes})")
code, _, _ = get(DEP, PAY)
check(code == 402, f"a $0.01 deposit is refused on $0 of credit ({code})")
admin("credit", apikeys.key_sha(PAY)[:12], "--usd", "0.01")
code, _, _ = get(DEP, PAY)
code2, _, _ = get(DEP, PAY)
check(code == 200 and code2 == 402, f"$0.01 buys exactly one deposit bundle ({code}, {code2})")
admin("credit", apikeys.key_sha(PAY)[:12], "--usd", "1")
before = json.loads(get("/api/key", PAY)[1])["credit_usd"]
code, _, _ = get(f"/api/zync/trie/balance/dead{SPK[4:]}", PAY)
after = json.loads(get("/api/key", PAY)[1])["credit_usd"]
check(code == 404 and before == after, f"a failed answer is not charged ({code}, ${before} -> ${after})")
out = admin("create", "--label", "Big", "--plan", "enterprise")
ENT = out.split("give it to Big): ")[1].split()[0]
codes = {get(LOOK, ENT)[0] for _ in range(5)}
check(codes == {200}, f"an enterprise key is never charged or refused ({codes})")
admin("disable", apikeys.key_sha(ENT)[:12])
code, _, _ = get(LOOK, ENT)
check(code == 401, f"a disabled key is 401 ({code})")
apikeys.BILLING = False
code, _, _ = get(LOOK, ENT)
check(code == 401, f"a disabled key is 401 with BILLING=0 too ({code})")

print("== 4. /api/key and CORS")
code, body, _ = get("/api/key", PAY)
st = json.loads(body)
check(code == 200 and st["plan"] == "credit" and st["label"] == "Payg" and st["answers"] == 3,
      f"/api/key: plan, label and answers ({code}, {st.get('answers')})")
code, _, _ = get("/api/key")
check(code == 401, f"/api/key without a key is 401 ({code})")
code, _, h = get("/api/zync/tip", method="OPTIONS")
check("X-API-Key" in h.get("Access-Control-Allow-Headers", ""), "CORS allows the X-API-Key header")

print("== 5. admin")
out = admin("list")
check("Acme" in out and "Payg" in out and "disabled" in out and PAY not in out, "list shows labels and states, never a key")
out = admin("usage")
check("anon" in out and "lookup" in out, "usage prints the daily counts")

print(f"\n{'CONTROL: ' if CONTROL else ''}{fails} failure(s)")
sys.exit((0 if fails else 1) if CONTROL else (1 if fails else 0))
