#!/usr/bin/env python3
"""`hazync headers --to-tip` (#932, v1.0.4): after the fixed benchmark (0..975,278), prove the newer headers to the tip
as a second proof that starts where the first ended, and report it only when the two verify together.

What it must get right:
  - the first proof's end is read from the real engine proof of 0..975,278 (zapps/headers/tests/data/engine975278), and
    the second proof's input is byte for byte what hdrtool.py stream-after writes from it;
  - headers from the board are checked link by link before anything is proved (the guest checks them again); a broken
    link is refused;
  - the claim is read after proving: a tip that moved is BEHIND, a reorg of the proved tip is refused;
  - a verifier the release's SHA256SUMS.txt does not name is refused; a pair that does not verify is not reported;
  - without --to-tip nothing changes: one proof, the pinned file, no second proof.

    python3 test_worker_headers_tip.py            # must PASS
    python3 test_worker_headers_tip.py --control  # a copy that skips the link check MUST fail

No network and no GPU: local servers stand in for the release and the board, small scripts for the engine, the
verifier and bitcoin-cli, over real mainnet headers 975,278..975,315 (coordinator/deploy/headers/test).
"""
import hashlib, http.server, io, json, os, re, struct, subprocess, sys, tarfile, tempfile, threading
from urllib.parse import urlparse, parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(HERE, "hazync")
CONTROL = "--control" in sys.argv
fails = []


def check(ok, what, detail=""):
    print(("  ok   " if ok else "  FAIL ") + what + (f"  ({detail})" if detail and not ok else ""))
    if not ok:
        fails.append(what)


sha = lambda b: hashlib.sha256(b).hexdigest()
dsha = lambda b: hashlib.sha256(hashlib.sha256(b).digest()).digest()
src = open(SRC).read()
pin = lambda name: re.search(rf'^{name} = "([0-9a-f]{{64}})"', src, re.M).group(1)
HDRS = os.path.join(HERE, "deploy/headers/test/headers_975278_975315.txt")
ROWS = {int(h): x for h, x in (l.split() for l in open(HDRS) if l.strip())}
BASE_HZE = os.path.join(ROOT, "zapps/headers/tests/data/engine975278/proof.hze")
VK = open(os.path.join(ROOT, "zapps/headers/tests/data/engine975278/vk.bin"), "rb").read()
TIP = max(ROWS); TIPHASH = dsha(bytes.fromhex(ROWS[TIP]))[::-1].hex()

work = tempfile.mkdtemp(prefix="hz-hdrtip-")
rel = os.path.join(work, "release"); os.makedirs(rel)
STREAM = b"the pinned bytes for this test copy\n" * 100


def tarball(files):
    b = io.BytesIO()
    with tarfile.open(fileobj=b, mode="w:gz") as t:
        for n, data in files.items():
            i = tarfile.TarInfo(n); i.size = len(data); t.addfile(i, io.BytesIO(data))
    return b.getvalue()


# the verifier the release would ship: a stand-in that reads the run's end and answers like zapp-headers
VERIFIER = os.path.join(work, "zapp-headers-fake")
open(VERIFIER, "w").write(f'''#!{sys.executable}
import os, struct, sys
a = sys.argv[1:]; exp = a[a.index("--expect") + 1]; base, run = a[-2], a[-1]
open(os.environ.get("FAKE_ZV_LOG", "/dev/null"), "a").write(" ".join(a) + "\\n")
if os.environ.get("FAKE_ZV_FAIL"): print("HAZYNC_VERIFY_REFUSED: the run does not start where the base ends"); sys.exit(1)
t, rest = exp.split(":", 1); x, now = rest.split("@")
b = open(run, "rb").read(); n = struct.unpack("<I", b[4:8])[0]; w = struct.unpack("<%dI" % ((len(b) - 8 - n) // 4), b[8 + n:])
h = w[32] | (w[33] << 32); hx = bytes(v & 255 for v in w[34:66])[::-1].hex()
if (h, hx) != (int(t), x): print("HAZYNC_VERIFY_REFUSED: not that tip"); sys.exit(1)
if int(now) > h: print(f"HAZYNC_VERIFY_BEHIND: header chain from genesis to {{h}} {{hx}}; your source's chain is {{int(now) - h}} block(s) further on"); sys.exit(3)
print(f"HAZYNC_VERIFY_CURRENT: header chain from genesis to {{h}} {{hx}}; its tip is your source's current tip")
''')
os.chmod(VERIFIER, 0o755)
VBYTES = open(VERIFIER, "rb").read()


def publish(vsum=None):
    keys = tarball({"vk.bin": VK, "sdk.pk": b"pk"})
    open(os.path.join(rel, "hazync-keys-headers.tar.gz"), "wb").write(keys)
    open(os.path.join(rel, "hazync-headers-0-975278.stream"), "wb").write(STREAM)
    open(os.path.join(rel, "hazync-zapp-headers-x86_64-linux-gnu"), "wb").write(VBYTES)
    open(os.path.join(rel, "SHA256SUMS.txt"), "w").write(
        f"{sha(keys)}  hazync-keys-headers.tar.gz\n{sha(STREAM)}  hazync-headers-0-975278.stream\n"
        f"{vsum or sha(VBYTES)}  hazync-zapp-headers-x86_64-linux-gnu\n")


class Rel(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=rel, **k)

    def log_message(self, *a):
        pass


board = {"tamper": None, "asked": []}


class Board(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        u = urlparse(self.path); q = parse_qs(u.query)
        if u.path != "/api/x/headers":
            self.send_response(404); self.end_headers(); return
        lo, n = int(q["lo"][0]), int(q["n"][0]); board["asked"].append((lo, n))
        hs = [ROWS[h] for h in range(lo, min(lo + n - 1, TIP) + 1)]
        if board["tamper"] is not None and lo <= board["tamper"] <= lo + len(hs) - 1:
            i = board["tamper"] - lo; hs[i] = hs[i][:8] + "00" * 32 + hs[i][72:]     # a broken prev-hash link
        body = json.dumps({"tip": TIP, "tip_hash": TIPHASH, "lo": lo, "headers": hs}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(body)


rs = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Rel); threading.Thread(target=rs.serve_forever, daemon=True).start()
bs = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Board); threading.Thread(target=bs.serve_forever, daemon=True).start()

t = src.replace('return f"https://github.com/hazync/hazync/releases/download/{tag}/"', f'return "http://127.0.0.1:{rs.server_address[1]}/"')
t = t.replace(pin("HDR_STREAM_PIN"), sha(STREAM))
t = t.replace("HDR_PAGE = 2016 ", "HDR_PAGE = 10   ")                 # several pages from the board, over 37 headers
if CONTROL:
    t = t.replace("        if raw[4:36] != prev:\n", "        if False:\n", 1)
script = os.path.join(work, "hazync"); open(script, "w").write(t)

# A stand-in engine. prove copies its input; pack writes an HZE1 file: for the fixed proof the REAL engine proof of
# 0..975,278, for a run one whose journal ends where the run's headers end (height, hash), as the guest's would.
eng = os.path.join(work, "hazync-engine-x86_64-linux-gnu")
open(eng, "w").write(f'''#!{sys.executable}
import hashlib, shutil, struct, sys
a = sys.argv[1:]; cmd = a[0]; o = {{a[i]: a[i + 1] for i in range(1, len(a) - 1, 2)}}
if cmd == "prove": shutil.copy(o["--input"], o["--out"]); print("proved")
elif cmd == "verify": print("OK")
elif cmd == "pack":
    b = open(o["--proof"], "rb").read()
    if b == {STREAM!r}: shutil.copy({BASE_HZE!r}, o["--out"]); sys.exit(0)
    base = open({BASE_HZE!r}, "rb").read(); n = struct.unpack("<I", base[4:8])[0]; state = base[8 + n + 128:]
    assert b[:len(state)] == state, "the run does not start from the base's end state"
    k = struct.unpack("<I", b[len(state):len(state) + 4])[0]; hs = b[len(state) + 4:]
    assert len(hs) == 80 * k, "header count"
    end = hashlib.sha256(hashlib.sha256(hs[-80:]).digest()).digest()
    h0 = struct.unpack("<I", state[:4])[0] | (struct.unpack("<I", state[4:8])[0] << 32)
    j = b"\\0" * 128 + struct.pack("<II", h0 + k, 0) + b"".join(struct.pack("<I", x) for x in end) + b"\\0" * 40
    open(o["--out"], "wb").write(b"HZE1" + struct.pack("<I", 4) + b"prf!" + j)
''')
os.chmod(eng, 0o755)
CLI = [sys.executable, os.path.join(HERE, "deploy/headers/test/fake-bitcoin-cli")]


def run(home, *args, node=True, **kw):
    e = dict(os.environ, HAZYNC_HOME=home, HAZYNC_ENGINE=eng, HAZYNC_RELEASE="v1.0.4",
             COORD_URL=f"http://127.0.0.1:{bs.server_address[1]}", PATH="/usr/bin:/bin", HAZYNC_PLAIN="1",
             FAKE_HEADERS=HDRS, BITCOIN_CLI=" ".join(CLI) if node else "/nonexistent/bitcoin-cli")
    for k in ("HAZYNC_HEADERS_KEYS", "HAZYNC_HEADERS_STREAM", "HAZYNC_ZAPP_HEADERS"):
        e.pop(k, None)
    e.update(kw)
    r = subprocess.run([sys.executable, script, "headers", *args], capture_output=True, text=True, env=e, timeout=300)
    return r.returncode, r.stdout + r.stderr


# 0. the end of the real proof of 0..975,278, read by the worker's own code
import runpy
ns = runpy.run_path(SRC, run_name="hazync_under_test")
h, x = ns["_hdr_end"](BASE_HZE)
check(h == 975278 and x == dsha(bytes.fromhex(ROWS[975278])), "the real proof of 0..975,278 ends at 975,278, on that header's hash", (h, x and x[::-1].hex()))

publish()
# 1. own node: the whole flow, and the run's input is what hdrtool.py stream-after writes
home = tempfile.mkdtemp(dir=work)
rc, out = run(home, "--to-tip")
check(rc == 0 and "every Bitcoin header, block 0 to 975,315, in two proofs" in out, "proves the fixed chain, then 975,279..975,315, and verifies the two together", out[-400:])
check("your own node" in out and "which is at that tip" in out, "names the source and says the proof is at its tip", out[-300:])
check("277 s" in out and out.rindex("277 s") < out.index("in two proofs"), "the benchmark's times are shown for the fixed proof only, not the to-tip one")
inp = os.path.join(home, "headers", "run_975279_975315.bin")
ht = os.path.join(ROOT, "engine/zapps/headers/hdrtool.py")
hx = os.path.join(work, "hdrtool_run.bin"); hdrs = os.path.join(work, "h.txt")
open(hdrs, "w").write("".join(f"{k} {v}\n" for k, v in sorted(ROWS.items()) if k > 975278))
subprocess.run([sys.executable, "-I", ht, "stream-after", BASE_HZE, hdrs, hx], check=True, capture_output=True)
check(os.path.exists(inp) and open(inp, "rb").read() == open(hx, "rb").read(), "the run's input is byte for byte hdrtool.py stream-after's")

# 2. a second --to-tip reuses the fixed proof
rc, out = run(home, "--to-tip")
check(rc == 0 and "not proved again" in out and "in two proofs" in out, "a second run reuses the verified fixed proof", out[-300:])

# 3. no node: the board, several pages, link-checked, and the reader told to compare the hash
home = tempfile.mkdtemp(dir=work); board["asked"].clear()
rc, out = run(home, "--to-tip", node=False)
check(rc == 0 and "the board's node" in out and "compare that hash" in out, "without a node it uses the board's headers and says so", out[-400:])
check([lo for lo, _ in board["asked"]][:4] == [975279, 975289, 975299, 975309], "in pages, from 975,279", board["asked"])

# 4. a broken link from the board is refused before proving
home = tempfile.mkdtemp(dir=work); board["tamper"] = 975300
rc, out = run(home, "--to-tip", "--source", "board")
check(rc != 0 and "does not link" in out and "PROVED AND VERIFIED" not in out.split("in two proofs")[0][-50:] and "in two proofs" not in out,
      "a header that does not link to the one before is refused", out[-300:])
board["tamper"] = None

# 5. the node's tip moved while the run was proved: verified, BEHIND
home = tempfile.mkdtemp(dir=work)
rc, out = run(home, "--to-tip", "--source", "node", FAKE_TIP="975300", FAKE_TIP_MOVES=os.path.join(work, "moved") + ":975310")
check(rc == 0 and "to 975,300, in two proofs" in out and "10 blocks have come since" in out, "a tip that moved while proving is reported as behind", out[-300:])

# 6. the proved tip reorged away during the run: refused
home = tempfile.mkdtemp(dir=work)
rc, out = run(home, "--to-tip", FAKE_REORG_AT=os.path.join(work, "reorg") + ":975315:" + "ab" * 32)
check(rc != 0 and "reorg" in out and "in two proofs" not in out, "a reorg of the proved tip during the run is refused", out[-300:])

# 7. the pair does not verify: not reported
home = tempfile.mkdtemp(dir=work)
rc, out = run(home, "--to-tip", FAKE_ZV_FAIL="1")
check(rc != 0 and "did not verify together" in out and "in two proofs" not in out, "a pair that does not verify is not reported", out[-300:])

# 8. a verifier the release does not name is refused and deleted
home = tempfile.mkdtemp(dir=work); publish(vsum="0" * 64)
rc, out = run(home, "--to-tip")
check(rc != 0 and "SHA256SUMS.txt" in out and not os.path.exists(os.path.join(home, "headers", "zapp-headers")), "a verifier the release's SHA256SUMS.txt does not name is refused", out[-300:])
publish()

# 9. options
rc, out = run(tempfile.mkdtemp(dir=work), "--source", "node")
check(rc != 0 and "only goes with --to-tip" in out, "--source without --to-tip is refused")
rc, out = run(tempfile.mkdtemp(dir=work), "--tip")
check(rc != 0 and "unknown option" in out, "an unknown option is refused")

# 10. without --to-tip: the benchmark as before, one proof, nothing after it
home = tempfile.mkdtemp(dir=work)
rc, out = run(home)
check(rc == 0 and "0 to 975,278, in" in out and "two proofs" not in out and not os.path.exists(os.path.join(home, "headers", "base.hze")),
      "plain `hazync headers` is the fixed benchmark only", out[-300:])

rs.shutdown(); bs.shutdown()
print(f"\n{'CONTROL: ' if CONTROL else ''}{'PASS' if not fails else 'FAIL'} ({len(fails)} failed)")
sys.exit((0 if fails else 1) if CONTROL else (1 if fails else 0))
