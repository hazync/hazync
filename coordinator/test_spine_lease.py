#!/usr/bin/env python3
"""
The anchor lease (30.12.2026): one key at a time holds the right to extend the spine, so a second anchor folds instead
of absorbing the same next piece and losing the race at submit (the board keeps only the first spine to land, so the
loser's card time is thrown away).

Checked here:
  A. POST /api/spinelease grants a free lease, refuses another key while it is live (409 with the holder), renews for
     the holder, frees on release by the holder only, and frees by itself after SPINE_LEASE_TTL. It must be signed, in
     time, by the key it names. GET /api/spinelease shows the holder.
  B. The lease is advisory: submit_spine does not look at it.
  C. The worker: take_spine_lease says who holds it, and anchors as before on a board without the lease or on any
     error; `hazync spine` folds one pair instead, and does no spine work, while another key holds the lease.

NOT covered: actual absorbing or folding (prove operations; CI has no GPU).

Usage:
  python3 test_spine_lease.py            # assertions; exit 0 on success
  python3 test_spine_lease.py --control  # every ask granted, as before the lease: the tests MUST fail
"""
import os
import sys
import tempfile
import time

CONTROL = "--control" in sys.argv

_tmpdb = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
os.environ["COORD_DB"] = _tmpdb.name
os.environ["COORD_SPINE"] = tempfile.mkdtemp(prefix="spine_")
os.environ["COORD_PROOFS"] = tempfile.mkdtemp(prefix="proofs_")
os.environ["VERIFY_MODE"] = "mock"
os.environ["COORD_ALLOW_MOCK"] = "1"
os.environ["TIP_CACHE_TTL"] = "0"
os.environ.setdefault("COORD_WEB", os.path.dirname(__file__))

try:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization
except ImportError:
    sys.exit("test_spine_lease.py needs the `cryptography` package: the lease is signed, and a test that cannot sign "
             "would not exercise it.")

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import server  # noqa: E402  — import-safe; the HTTP server only starts under __main__

server.init_db()
if CONTROL:
    server._CONTROL_SPINE_LEASE_IGNORED = True
    print("CONTROL: every lease ask is granted, as before the lease -- the checks below MUST fail")

fails = []


def check(cond, what):
    print(f"  {'ok  ' if cond else 'FAIL'} {what}")
    if not cond:
        fails.append(what)


def keypair():
    sk = Ed25519PrivateKey.generate()
    pk = sk.public_key().public_bytes(encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw).hex()
    return sk, pk


SK_A, PK_A = keypair()
SK_B, PK_B = keypair()


def ask(sk, pk, handle, release=False, ts=None, sig_with=None):
    ts = int(time.time()) if ts is None else ts
    msg = f"spinelease:{'release:' if release else ''}{ts}".encode()
    body = {"pubkey": pk, "handle": handle, "ts": ts, "sig": (sig_with or sk).sign(msg).hex()}
    if release:
        body["release"] = True
    return server.spine_lease(body)


print("== the board's lease ==")
server._spine_lease.clear()
code, obj = ask(SK_A, PK_A, "alice")
check(code == 200 and obj.get("held"), "a free lease is granted")
code, obj = ask(SK_B, PK_B, "bob")
check(code == 409 and obj.get("holder") == "alice", "another key is refused while the lease is live, told who holds it")
view = server.spine_lease_view()
check(view.get("held") and view.get("holder") == "alice", "GET /api/spinelease shows the holder")
since = server._spine_lease.get("since")
time.sleep(1.1)
code, obj = ask(SK_A, PK_A, "alice")
check(code == 200 and server._spine_lease.get("since") == since and server._spine_lease.get("pubkey") == PK_A,
      "the holder renews its lease, keeping when it started")
code, _ = ask(SK_B, PK_B, "bob", release=True)
check(server._spine_lease.get("pubkey") == PK_A, "a release from a key that does not hold the lease changes nothing")
code, _ = ask(SK_A, PK_A, "alice", release=True)
check(code == 200 and not server.spine_lease_view().get("held"), "the holder's release frees the lease")
code, obj = ask(SK_B, PK_B, "bob")
check(code == 200 and server._spine_lease.get("pubkey") == PK_B, "after a release another key can take it")
server._spine_lease["until"] = time.time() - 1          # bob stopped renewing
code, obj = ask(SK_A, PK_A, "alice")
check(code == 200 and server._spine_lease.get("pubkey") == PK_A, "a lease not renewed in time frees by itself")
code, obj = ask(SK_B, PK_B, "bob", sig_with=SK_A)
check(code == 403 and server._spine_lease.get("pubkey") == PK_A, "an ask signed by another key is refused")
code, obj = ask(SK_B, PK_B, "bob", ts=int(time.time()) - server.BEAT_SKEW - 30)
check(code == 400 and server._spine_lease.get("pubkey") == PK_A, "an ask out of time is refused")
code, obj = server.spine_lease({"pubkey": PK_B, "handle": "bob"})
check(code == 400, "an unsigned ask is refused")

print("== advisory: submit_spine does not read the lease ==")
import inspect  # noqa: E402
check("_spine_lease" not in inspect.getsource(server.submit_spine), "submit_spine never consults the lease")

print("== the worker ==")
_ns = {"__name__": "hazynccli", "__file__": os.path.join(os.path.dirname(os.path.abspath(__file__)), "hazync")}
try:
    exec(compile(open(_ns["__file__"]).read(), "hazync", "exec"), _ns)
except SystemExit:
    pass
take = _ns["take_spine_lease"]


class _Key:
    def __init__(self, sk):
        self.sk = sk

    def sign(self, m):
        return self.sk.sign(m)


def board(path, body):
    """The worker's post(), answered by this board's own spine_lease."""
    assert path == "/api/spinelease", path
    code, obj = server.spine_lease(body)
    if code != 200:
        obj = dict(obj, http_status=code)
    return obj


server._spine_lease.clear()
_ns["_SPINE_LEASE_UNSUPPORTED"] = False
check(take(_Key(SK_A), PK_A, "alice", post_fn=board) is None, "the worker takes a free lease and goes on anchoring")
check(take(_Key(SK_B), PK_B, "bob", post_fn=board) == "alice", "a second worker is told who is anchoring")
_ns["_SPINE_LEASE_UNSUPPORTED"] = False
check(take(_Key(SK_B), PK_B, "bob", post_fn=lambda p, b: {"error": "not found", "http_status": 404}) is None
      and _ns["_SPINE_LEASE_UNSUPPORTED"], "on a board without the lease the worker anchors as before, and stops asking")
_ns["_SPINE_LEASE_UNSUPPORTED"] = False


def down(p, b):
    raise SystemExit("coordinator error 502: Bad Gateway")


check(take(_Key(SK_B), PK_B, "bob", post_fn=down) is None, "a board that cannot be reached never stops anchoring")

# `hazync spine` while alice holds the lease: one fold, no spine work.
folds, spine_reads = [], []
real_get = _ns["get"]


def fake_get(path):
    if path == "/api/meta":
        return b"{}"
    spine_reads.append(path)
    raise RuntimeError("no spine work expected")


_ns.update(HOSTBIN="/bin/true", identity=lambda: (_Key(SK_B), PK_B, "bob"), get=fake_get,
           post=board, _fold=lambda want, yield_when_taken=False: folds.append((want, yield_when_taken)) or 1,
           RCPTDIR=__import__("pathlib").Path(tempfile.mkdtemp(prefix="rcpt_")))
_ns["_SPINE_LEASE_UNSUPPORTED"] = False
try:
    _ns["cmd_spine"]([])
except SystemExit:
    pass
check(folds == [(1, True)], "`hazync spine` folds one pair instead while another key holds the lease")
check(not spine_reads, "and does no spine work (reads no spine head)")
_ns["get"] = real_get

print()
if CONTROL:
    if fails:
        print(f"CONTROL OK — every lease ask granted and {len(fails)} assertion(s) failed, as they must.")
        sys.exit(0)
    print("CONTROL FAILED — every lease ask was granted and every test still passed.")
    print("These tests cannot detect the thing they exist to detect.")
    sys.exit(1)
if fails:
    print(f"{len(fails)} check(s) FAILED")
    sys.exit(1)
print("anchor lease: all checks passed.")
