#!/usr/bin/env python3
"""deploy/engine/hazync-engine-check-zapps.py against a fake coordinator (30.12.2026).

  python3 test_check_zapps.py            # every case as expected
  python3 test_check_zapps.py --control  # the lag test switched off; the tests MUST FAIL

It must pass when every zAPP answers near the spine's end, and fail (so OnFailure pages) when one answers 502, gives no
height, or trails by more than ZAPP_MAX_LAG: the 29.12 outage (Coin check 502, liveness and deposit 8,600 behind).
"""
import http.server, importlib.util, io, json, os, sys, threading, contextlib

CONTROL = "--control" in sys.argv
HERE = os.path.dirname(os.path.abspath(__file__))
ANS = {}


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        code, body = ANS.get(self.path, (404, {"error": "no"}))
        b = json.dumps(body).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ["COORD_URL"] = f"http://127.0.0.1:{srv.server_address[1]}"
os.environ["ZAPP_MAX_LAG"] = "2000"
spec = importlib.util.spec_from_file_location("cz", os.path.join(HERE, "deploy/engine/hazync-engine-check-zapps.py"))
cz = importlib.util.module_from_spec(spec); spec.loader.exec_module(cz)
if CONTROL:
    cz.LAG = 10 ** 9

fails = 0


def case(name, zync, live, dep, want_rc, spine=126920):
    global fails
    ANS.clear()
    ANS["/api/state?slim=1"] = (200, {"progress": {"spine_hi": spine}})
    ANS["/api/zync/tip"], ANS["/api/zapp/live/tip"], ANS["/api/zapp/deposit/tip"] = zync, live, dep
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = cz.main()
    ok = rc == want_rc
    fails += not ok
    print(f"  {'ok  ' if ok else 'FAIL'} {name} (rc {rc}) {out.getvalue().strip().splitlines()[-1][:110]}")


OK = (200, {"tip": 126900})
case("all near the spine", (200, [{"height": 126900}, {"height": 126800}]), OK, OK, 0)
case("Coin check 502, as on 29.12", (502, {"error": "the fact service is unreachable"}), OK, OK, 1)
case("liveness 8,629 behind, as on 29.12", (200, {"height": 126900}), (200, {"tip": 118291}), OK, 1)
case("deposit 2,001 behind", OK, OK, (200, {"tip": 124919}), 1)
case("exactly the allowed lag", OK, OK, (200, {"tip": 124920}), 0)
case("no height in the answer", (200, {"what": "x"}), OK, OK, 1)
case("a boolean is not a height", (200, {"tip": True}), OK, OK, 1)
ANS.clear()
with contextlib.redirect_stdout(io.StringIO()):
    rc = cz.main()
fails += rc != 1
print(f"  {'ok  ' if rc == 1 else 'FAIL'} the coordinator itself down (rc {rc})")
print(f"{fails} failure(s)" if not CONTROL else f"CONTROL: {fails} failure(s)")
sys.exit(1 if fails else 0)
