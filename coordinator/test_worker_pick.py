#!/usr/bin/env python3
"""`hazync pick` prints the board's frontier, which the board reports under "progress".

Found 22.12.2026: the v1.0.2 worker printed "board frontier: ?" against the live board, because it read a top-level
"frontier" key the board no longer sends.

    python3 test_worker_pick.py            # the frontier and the board's progress are printed
    python3 test_worker_pick.py --control  # the old top-level read MUST print "?"
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CONTROL = "--control" in sys.argv
loader = importlib.machinery.SourceFileLoader("hazync_cli", os.path.join(HERE, "hazync"))
spec = importlib.util.spec_from_loader("hazync_cli", loader)
hz = importlib.util.module_from_spec(spec)
loader.exec_module(hz)

# the live board's /api/state?slim=1 on 22.12.2026, trimmed to the keys pick reads
STATE = {"progress": {"proven": 47348, "folded": 18686, "folds": 15357, "frontier": 46947, "tip": 981165,
                      "spine_hi": 19092}, "claims": [], "recent": []}
hz.get = lambda path: json.dumps(STATE).encode()
if CONTROL:
    def old_pick(args):
        st = json.loads(hz.get("/api/state?slim=1").decode())
        print(f"board frontier: {st.get('frontier', '?')}")
    hz.cmd_pick = old_pick

out = io.StringIO()
with contextlib.redirect_stdout(out):
    hz.cmd_pick(None)
text = out.getvalue()
ok = "board frontier: 46947" in text and "19092" in text
print(text, end="")
if CONTROL:
    print("CONTROL: the old read " + ("printed the frontier: this test cannot tell them apart" if ok else "printed '?', as it must"))
    sys.exit(1 if ok else 0)
print("ok" if ok else "FAIL: the frontier or the spine is missing")
sys.exit(0 if ok else 1)
