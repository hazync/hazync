#!/usr/bin/env python3
"""The replay board's ledger, read-only: vranges / vranges_orphaned / ranges at and above a height, the reorgs table,
proof files, the acks, /api/meta.reorg. Usage: ledger.py <db> <from height> [<coord url>]"""
import json, os, sqlite3, sys, urllib.request
db, lo = sys.argv[1], int(sys.argv[2])
url = sys.argv[3] if len(sys.argv) > 3 else "http://127.0.0.1:8931"
c = sqlite3.connect(f"file:{db}?mode=ro", uri=True); c.row_factory = sqlite3.Row
tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
def rows(q, *a):
    try: return [dict(r) for r in c.execute(q, a)]
    except sqlite3.Error as e: return [f"({e})"]
keep = ("id", "lo", "hi", "handle", "out_bhash", "in_bhash", "epoch", "status", "verified_at")
def short(r):
    if not isinstance(r, dict): return r
    return {k: (v[:16] if isinstance(v, str) and len(v) > 16 else v) for k, v in r.items() if k in keep}
print("vranges:", [short(r) for r in rows("SELECT * FROM vranges WHERE hi >= ? ORDER BY lo", lo)])
if "vranges_orphaned" in tables:
    print("vranges_orphaned:", [short(r) for r in rows("SELECT * FROM vranges_orphaned WHERE hi >= ? ORDER BY lo", lo)])
print("ranges:", [short(r) for r in rows("SELECT * FROM ranges WHERE hi >= ? ORDER BY lo", lo)])
if "reorgs" in tables:
    print("reorgs:", rows("SELECT * FROM reorgs"))
print("meta reorg*:", rows("SELECT * FROM meta WHERE k LIKE 'reorg%'"))
pd = os.path.join(os.path.dirname(db), "proofs")
for root, _, files in os.walk(pd):
    for f in sorted(files):
        p = os.path.join(root, f); print("proof file:", os.path.relpath(p, pd), os.path.getsize(p))
for d in ("reorg-acks-tip", "reorg-acks"):
    ad = os.path.join(os.path.dirname(db), d)
    for f in sorted(os.listdir(ad)) if os.path.isdir(ad) else []:
        print(f"ack {d}/{f}:", open(os.path.join(ad, f)).read().strip())
m = json.load(urllib.request.urlopen(url + "/api/meta", timeout=20))
print("api/meta: frontier", m.get("frontier"), "reorg", json.dumps(m.get("reorg")), "reorg_alert", m.get("reorg_alert"))
