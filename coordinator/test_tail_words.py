#!/usr/bin/env python3
"""server.py's _tail_words: a refused proof's note ends with the verifier's own words, cut at a word.

Before it, the note was the output's last 160 characters cut anywhere, and every refused engine proof read
"... (forged/tampered/corrupt): of of this coordinator's engine image ..." (the tail of "proof", then "of").

  python3 test_tail_words.py             # must PASS
  python3 test_tail_words.py --control   # the old cut: MUST FAIL
"""
import os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
src = open(os.path.join(HERE, "server.py")).read()
m = re.search(r"^def _tail_words\(.*?(?=^\S)", src, re.S | re.M)
assert m, "_tail_words not found in server.py"
ns = {}
exec(m.group(0), ns)
tail = ns["_tail_words"]
CONTROL = "--control" in sys.argv[1:]
if CONTROL:
    tail = lambda t, n=160: t[-n:]
    print("CONTROL: the old cut, the checks below MUST fail")

fails = 0
def check(cond, what):
    global fails
    print(("  ok   " if cond else "  FAIL ") + what); fails += 0 if cond else 1

img = "f59101e1cd98679ece7a9a46b04de150fb7d5e891855b6fa9986869fb8b66ecb"
out = ("RANGE-CHECK 88032\nREJECT not a valid proof of this coordinator's engine image " + img +
       " (forged, tampered or corrupt): the proof does not decode")
t = tail(out)
check(len(t) <= 161, f"at most 160 characters and the mark ({len(t)})")
check(not t.startswith("of of") and "of of" not in t, f"no word cut in two: {t[:40]!r}")
check(t.endswith("the proof does not decode"), "the verifier's last words kept")
check(t.startswith("…"), "a cut is marked")
short = "REJECT not an engine proof file"
check(tail(short) == short, "a short output is kept whole, unmarked")
nospace = "x" * 300
check(len(tail(nospace)) <= 161, "an output with no space is still bounded")

if CONTROL:
    if fails:
        print(f"CONTROL OK: {fails} check(s) fail, as they must"); sys.exit(0)
    print("CONTROL BROKEN: nothing failed -- this test proves nothing"); sys.exit(1)
print("PASS" if not fails else f"FAIL ({fails})")
sys.exit(1 if fails else 0)
