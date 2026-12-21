#!/usr/bin/env python3
"""API keys, metering and prepaid credit for the board's answer routes (engine/ROADMAP.md 7.9; agreed 21.12.2026).

The answers are the zApp lookups the coordinator relays: coin-check facts (/api/zync/*, not the proof file),
coin liveness (/api/zapp/live/live/*) and deposit bundles (/api/zapp/deposit/deposit/*). Everything else on the API
(the board, proofs, the block map) is untouched.

Policy, all from the environment, so switching charging on is a setting, not a release:
  BILLING=0|1                    0 (default): nothing is charged; a key is optional and only counted.
  ANSWER_FREE_PER_HOUR=N         answers an hour per IP without a key; 0 (default) = no limit.
  PRICE_LOOKUP_MICROUSD=2000     price of a lookup with BILLING=1 ($2 per 1,000).
  PRICE_DEPOSIT_MICROUSD=10000   price of a deposit bundle with BILLING=1 ($0.01).
A key is sent as the X-API-Key header. Keys are stored as their SHA-256 only, and printed once when created.
Plans: "credit" (prepaid, charged per answer when BILLING=1) and "enterprise" (never charged, never limited).
A wrong or disabled key is refused (401) whatever BILLING is, so a customer learns at once that it is wrong.
Only a successful answer (200) is charged and counted. Usage is counted per day per key, or "anon": no IP is stored.

Admin (on the board box, against the coordinator's database):
  python3 apikeys.py --db /var/lib/hazync-engine-board/coordinator.db create --label "Acme" [--plan enterprise]
  python3 apikeys.py --db ... credit <key-prefix> --usd 25        # after a BTCPay payment
  python3 apikeys.py --db ... list | disable <key-prefix> | usage [--days 7]
"""
import argparse, hashlib, os, secrets, sqlite3, sys, threading, time

KEY_PREFIX = "hzapi_"
KINDS = ("lookup", "deposit")


def _env_int(name, default):
    try:
        return int(os.environ.get(name, str(default)))
    except ValueError:
        return default


BILLING = os.environ.get("BILLING", "0") == "1"
ANSWER_FREE_PER_HOUR = _env_int("ANSWER_FREE_PER_HOUR", 0)
PRICE = {"lookup": _env_int("PRICE_LOOKUP_MICROUSD", 2000), "deposit": _env_int("PRICE_DEPOSIT_MICROUSD", 10000)}


def init(c):
    c.execute("CREATE TABLE IF NOT EXISTS api_keys(key_sha TEXT PRIMARY KEY, label TEXT NOT NULL, plan TEXT NOT NULL,"
              " credit_microusd INTEGER NOT NULL DEFAULT 0, answers INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL,"
              " active INTEGER NOT NULL DEFAULT 1)")
    c.execute("CREATE TABLE IF NOT EXISTS api_usage(day TEXT NOT NULL, who TEXT NOT NULL, kind TEXT NOT NULL,"
              " n INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(day, who, kind))")


def answer_kind(path):
    """The answer kind a GET path is, or None for everything that is not a metered answer."""
    if path.startswith("/api/zync/") and path not in ("/api/zync/proof", "/api/zync/tip"):
        return "lookup"
    if path.startswith("/api/zapp/live/live/"):
        return "lookup"
    if path.startswith("/api/zapp/deposit/deposit/"):
        return "deposit"
    return None


def key_sha(key):
    return hashlib.sha256(key.encode()).hexdigest()


# The free limit: a sliding hour per IP, in memory (it resets on restart, which only ever errs towards the reader).
_free = {}
_free_lock = threading.Lock()
_FREE_MAX_IPS = 50000


def _free_ok(ip, now):
    if ANSWER_FREE_PER_HOUR <= 0:
        return True
    with _free_lock:
        if len(_free) > _FREE_MAX_IPS:
            for k in [k for k, v in _free.items() if not v or now - v[-1] >= 3600]:
                del _free[k]
        ts = [t for t in _free.get(ip, []) if now - t < 3600]
        if len(ts) >= ANSWER_FREE_PER_HOUR:
            _free[ip] = ts
            return False
        ts.append(now)
        _free[ip] = ts
        return True


def gate(c, ip, key, kind, now=None):
    """Before an answer is fetched: (None, who) to go ahead, or (code, error) to refuse it.

    `who` is the key's SHA-256 or "anon"; pass it to `settle` once the answer was a 200."""
    now = time.time() if now is None else now
    if key:
        r = c.execute("SELECT plan, credit_microusd, active FROM api_keys WHERE key_sha=?", (key_sha(key),)).fetchone()
        if r is None or not r[2]:
            return 401, "unknown or disabled API key"
        if BILLING and r[0] == "credit" and r[1] < PRICE[kind]:
            return 402, ("this key has no credit left for that answer: top it up (see hazync.org/partners/#sponsor"
                         " or write to defenwycke@hazync.org)")
        return None, key_sha(key)
    if not _free_ok(ip, now):
        return 429, (f"the free limit is {ANSWER_FREE_PER_HOUR} answers an hour: wait, or use an API key"
                     " (write to defenwycke@hazync.org)")
    return None, "anon"


def settle(c, who, kind, now=None):
    """After a 200: charge the key (BILLING=1, credit plan) and count the answer. Returns False if a concurrent
    request spent the credit first (the answer has gone out; the key is then at most one answer short)."""
    now = time.time() if now is None else now
    ok = True
    if who != "anon":
        cost = PRICE[kind] if BILLING else 0
        cur = c.execute("UPDATE api_keys SET answers=answers+1, credit_microusd=credit_microusd-? WHERE key_sha=?"
                        " AND active=1 AND (plan!='credit' OR ?=0 OR credit_microusd>=?)", (cost, who, cost, cost))
        ok = cur.rowcount == 1
    day = time.strftime("%Y-%m-%d", time.gmtime(now))
    c.execute("INSERT INTO api_usage(day, who, kind, n) VALUES(?,?,?,1)"
              " ON CONFLICT(day, who, kind) DO UPDATE SET n=n+1", (day, who[:16] if who != "anon" else "anon", kind))
    c.commit()
    return ok


def status(c, key):
    """What GET /api/key tells a key's holder about it."""
    r = c.execute("SELECT label, plan, credit_microusd, answers, active FROM api_keys WHERE key_sha=?",
                  (key_sha(key),)).fetchone() if key else None
    if r is None:
        return 401, {"error": "unknown or disabled API key"}
    return 200, {"label": r[0], "plan": r[1], "credit_usd": round(r[2] / 1e6, 6), "answers": r[3],
                 "active": bool(r[4]), "billing": BILLING,
                 "prices_usd": {k: v / 1e6 for k, v in PRICE.items()}}


# ── admin ─────────────────────────────────────────────────────────────────────────────────────────────────────────
def _find(c, prefix):
    rows = [r[0] for r in c.execute("SELECT key_sha FROM api_keys")]
    hits = [s for s in rows if s.startswith(prefix)]
    if len(hits) != 1:
        sys.exit(f"{len(hits)} keys match {prefix!r}: give more of the key's hash (as `list` shows it)")
    return hits[0]


def main(argv=None):
    ap = argparse.ArgumentParser(description="Hazync API keys")
    ap.add_argument("--db", required=True)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("create"); a.add_argument("--label", required=True)
    a.add_argument("--plan", choices=("credit", "enterprise"), default="credit")
    a = sub.add_parser("credit"); a.add_argument("prefix"); a.add_argument("--usd", type=float, required=True)
    sub.add_parser("list")
    a = sub.add_parser("disable"); a.add_argument("prefix")
    a = sub.add_parser("usage"); a.add_argument("--days", type=int, default=7)
    o = ap.parse_args(argv)
    c = sqlite3.connect(o.db, timeout=30)
    init(c)
    if o.cmd == "create":
        key = KEY_PREFIX + secrets.token_hex(24)
        c.execute("INSERT INTO api_keys(key_sha, label, plan, created) VALUES(?,?,?,?)",
                  (key_sha(key), o.label, o.plan, time.time()))
        c.commit()
        print(f"key (shown once, give it to {o.label}): {key}\nhash: {key_sha(key)[:16]}")
    elif o.cmd == "credit":
        s = _find(c, o.prefix)
        c.execute("UPDATE api_keys SET credit_microusd=credit_microusd+? WHERE key_sha=?", (round(o.usd * 1e6), s))
        c.commit()
        print(f"{s[:16]}: credit now ${c.execute('SELECT credit_microusd FROM api_keys WHERE key_sha=?', (s,)).fetchone()[0] / 1e6:.6f}")
    elif o.cmd == "list":
        for r in c.execute("SELECT key_sha, label, plan, credit_microusd, answers, active FROM api_keys ORDER BY created"):
            print(f"{r[0][:16]}  {r[1]:<24} {r[2]:<10} ${r[3] / 1e6:>12.6f}  {r[4]:>10} answers  {'active' if r[5] else 'disabled'}")
    elif o.cmd == "disable":
        s = _find(c, o.prefix)
        c.execute("UPDATE api_keys SET active=0 WHERE key_sha=?", (s,)); c.commit(); print(f"{s[:16]} disabled")
    elif o.cmd == "usage":
        since = time.strftime("%Y-%m-%d", time.gmtime(time.time() - o.days * 86400))
        for r in c.execute("SELECT day, who, kind, n FROM api_usage WHERE day>=? ORDER BY day, who, kind", (since,)):
            print(f"{r[0]}  {r[1]:<16} {r[2]:<8} {r[3]:>8}")


if __name__ == "__main__":
    main()
