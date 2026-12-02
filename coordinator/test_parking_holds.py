#!/usr/bin/env python3
"""
A parked block stays parked, and failures add up across claims (beta.1 review, 02.12.2026).

WHY THIS EXISTS. test_parking.py drives record_submission_failure() directly, so it never saw what claim() did around
it. Two things defeated parking in the normal claim / prove / submit loop:
  * claim() wrote its row with INSERT OR REPLACE, which deletes the row: attempts and env_failures went back to 0 on
    every claim, so a block that always fails at submit (one failure per claim) never reached MAX_ATTEMPTS;
  * a parked ('failed') range was in neither coverage_and_held() set, so the very next claim handed it out again and
    set it back to 'claimed'.
Both are pinned here, through claim() itself, by three different workers.

Usage:
  python3 test_parking_holds.py            # assertions; exit 0 on success
  python3 test_parking_holds.py --control  # the old behaviour put back (counters reset on claim, parked not held):
                                           # tests MUST fail
"""
import os
import sys
import tempfile

CONTROL = "--control" in sys.argv

_tmpdb = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
os.environ["COORD_DB"] = _tmpdb.name
os.environ["COORD_SPINE"] = tempfile.mkdtemp(prefix="spine_")
os.environ["COORD_PROOFS"] = tempfile.mkdtemp(prefix="proofs_")
os.environ["VERIFY_MODE"] = "mock"
os.environ["COORD_ALLOW_MOCK"] = "1"
os.environ["TIP_CACHE_TTL"] = "0"
os.environ["MAX_ATTEMPTS"] = "3"
os.environ["CLAIM_RETAKE_WAIT"] = "0"
os.environ["CLAIM_OPEN_MAX"] = "0"

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import server  # noqa: E402  — import-safe; the HTTP server only starts under __main__

server.init_db()
server.provable_tip = lambda: 1_000
server.witness_available = lambda h: True

if CONTROL:
    print("CONTROL: counters reset on every claim and parked ranges not held -- the checks below MUST fail")
    _held = server.coverage_and_held

    def _old_held(c, now):
        proven, held = _held(c, now)
        for r in c.execute("SELECT lo, hi FROM ranges WHERE status='failed'"):
            held.difference_update(range(r["lo"], r["hi"] + 1))
        return proven, held
    server.coverage_and_held = _old_held
    _claim = server.claim

    def _old_claim(body):       # INSERT OR REPLACE's effect on the counters
        code, r = _claim(body)
        if code == 200:
            c = server.db()
            c.execute("UPDATE ranges SET attempts=0, env_failures=0, last_error=NULL WHERE id=?", (r["range"],))
            c.commit()
            c.close()
        return code, r
    server.claim = _old_claim

fails = []


def check(ok, what):
    print(f"  {'ok  ' if ok else 'FAIL'} {what}")
    if not ok:
        fails.append(what)


def claim(pk):
    code, r = server.claim({"pubkey": pk, "handle": "w" + pk[:4]})
    return r.get("range") if code == 200 else f"HTTP {code}"


def q(sql, args=()):
    c = server.db()
    rows = c.execute(sql, args).fetchall()
    c.commit()
    c.close()
    return rows


def fail_and_lapse(rid, err):
    """One submission fails (a block-implicating error), then the claim lapses (as a worker that gave up)."""
    c = server.db()
    server.record_submission_failure(c, rid, err)
    c.execute("UPDATE ranges SET claimed_at=0, last_beat=NULL WHERE id=? AND status='claimed'", (rid,))
    c.commit()
    c.close()


def row(rid):
    r = q("SELECT status, attempts, env_failures, last_error, receipt_sha FROM ranges WHERE id=?", (rid,))
    return dict(r[0]) if r else {}


A, B, C, D = "aa" * 32, "bb" * 32, "cc" * 32, "dd" * 32
BAD = "guest rejected the block: input spent twice"

print("== one failure per claim, three workers ==")
got = [claim(A)]
fail_and_lapse("1", BAD)
check(row("1").get("attempts") == 1, f"the first failure is counted ({row('1')})")
got.append(claim(B))
check(row("1").get("attempts") == 1, f"a re-claim keeps the count (attempts {row('1').get('attempts')}, want 1)")
fail_and_lapse("1", BAD)
got.append(claim(C))
fail_and_lapse("1", BAD)
check(got == ["1", "1", "1"], f"the failing block is offered while it has failures to spare ({got})")
check(row("1").get("status") == "failed", f"three failures across three claims park it ({row('1')})")
nxt = claim(D)
check(nxt != "1", f"a parked block is not handed out again (next claim got {nxt})")
check(row("1").get("status") == "failed", f"... and stays parked ({row('1').get('status')})")

print("== environmental failures add up too, and never park ==")
q("DELETE FROM ranges")
for i, pk in enumerate((A, B, C, D, A)):
    r = claim(pk)
    check(r == "1", f"claim {i + 1}: block 1 again ({r})")
    fail_and_lapse("1", "CUDA error: out of memory")
check(row("1").get("env_failures") == 5, f"five environmental failures over five claims are all counted ({row('1')})")
check(row("1").get("status") != "failed", "... and the block is not parked for them")

print("== everything else is reset by a claim, as before ==")
q("DELETE FROM ranges")
q("INSERT INTO ranges(id,lo,hi,status,receipt_sha,verified_at,last_beat) VALUES('1',1,1,'open','abc',1.0,1.0)")
claim(A)
r = row("1")
check(r.get("status") == "claimed" and r.get("receipt_sha") is None, f"a claim clears receipt_sha as REPLACE did ({r})")

if CONTROL:
    if len(fails) >= 3:
        print(f"CONTROL OK: {len(fails)} checks fail under the old behaviour, as they must")
        sys.exit(0)
    print(f"CONTROL BROKEN: only {len(fails)} failed -- this test proves nothing")
    sys.exit(1)
print("PASS" if not fails else f"FAIL ({len(fails)})")
sys.exit(1 if fails else 0)
