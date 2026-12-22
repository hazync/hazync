#!/usr/bin/env python3
"""HAZYNC_SPINE_MIN_WIDTH: the spine waits for a wide piece at its edge instead of taking every small one (ROADMAP 7.2).

Measured 22.12.2026: one spine step every ~37 s, 5.6 blocks a step on average, most of the anchoring pod's card. This
checks the rule itself, then simulates folders and a spine at one edge: with the setting the spine takes far fewer
steps for the same blocks, never waits for a piece the fold tree cannot make, and never stalls past its time cap.

    python3 test_spine_patience.py            # the rule and the simulation
    python3 test_spine_patience.py --control  # a spine that never waits MUST fail
"""
import importlib.machinery
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CONTROL = "--control" in sys.argv
loader = importlib.machinery.SourceFileLoader("hazync_cli", os.path.join(HERE, "hazync"))
spec = importlib.util.spec_from_loader("hazync_cli", loader)
hz = importlib.util.module_from_spec(spec)
loader.exec_module(hz)
if CONTROL:
    hz.spine_should_wait = lambda *a, **k: False
fails = []


def check(ok, what):
    print(("  ok   " if ok else "  FAIL ") + what)
    if not ok:
        fails.append(what)


def idx(nxt, widths):
    return {nxt: [(nxt + w - 1, f"/api/proof/{nxt}-{nxt + w - 1}") for w in sorted(widths, reverse=True)]}


# the target never asks for a piece the canonical tree cannot have at that edge ((nxt - 1) % w == 0)
check(hz.spine_target_width(19233, 64) == 32, "edge 19,233 (after 19,232 = 32 x 601): the target is 32, not 64")
check(hz.spine_target_width(19265, 64) == 64, "edge 19,265: the target is 64")
check(hz.spine_target_width(19234, 64) == 1, "an odd edge (19,234 - 1 is odd): target 1, no wait")
check(hz.spine_target_width(1, 64) == 64, "the first block: the full target")
check(hz.spine_target_width(19265, 1) == 1, "HAZYNC_SPINE_MIN_WIDTH=1 (the default): target 1, the old behaviour")

# the rule
check(hz.spine_should_wait(idx(19265, [8, 4, 2]), 19265, 64, 0, 1800), "8 folded where 64 can form: wait")
check(not hz.spine_should_wait(idx(19265, [64, 8]), 19265, 64, 0, 1800), "64 folded: take it")
check(not hz.spine_should_wait(idx(19265, [8]), 19265, 64, 1800, 1800), "past the time cap: take what there is")
check(not hz.spine_should_wait(idx(19265, [8]), 19265, 1, 0, 1800), "default setting: never waits")
check(not hz.spine_should_wait(idx(19234, []), 19234, 64, 0, 1800), "an edge where only one block can start: no wait")

# a simulation at one edge: folders complete the tree above the spine at a steady rate; count spine steps for the same
# blocks, with and without the setting. One tick = 37 s (a spine step's measured spacing).
def simulate(min_width, ticks=400, folds_per_tick=4, max_wait_ticks=48):
    spine, built, steps, waited, longest = 19232, {}, 0, 0, 0
    frontier = spine + 4000            # blocks proved this far: the folders have work
    # the folders build the canonical tree upward from the spine's edge, lowest first, widest-ready-first
    pending = []
    def fold_some(n):
        # complete n folds: each doubles the widest piece at the lowest open spot above the spine
        for _ in range(n):
            lo = spine + 1
            while lo <= frontier:
                w = built.get(lo, 1)
                k = lo - 1
                align = (k & -k) if k else 1 << 30
                if 2 * w <= align and built.get(lo + w, 1) >= w and lo + 2 * w - 1 <= frontier:
                    built[lo] = 2 * w
                    built.pop(lo + w, None)
                    break
                lo += w
    for _ in range(ticks):
        fold_some(folds_per_tick)
        nxt = spine + 1
        widest = built.get(nxt, 1)
        index = idx(nxt, [widest]) if widest > 1 else {nxt: []}
        if hz.spine_should_wait(index, nxt, min_width, waited, max_wait_ticks):
            waited += 1
            longest = max(longest, waited)
            fold_some(folds_per_tick)   # the spine's step time went to folding instead
            continue
        built.pop(nxt, None)
        spine += widest
        steps += 1
        waited = 0
    return spine - 19232, steps, longest


b1, s1, _ = simulate(1)
b64, s64, longest = simulate(64)
print(f"  simulation: eager {b1} blocks in {s1} steps ({b1 / max(s1, 1):.1f} a step); "
      f"min width 64: {b64} blocks in {s64} steps ({b64 / max(s64, 1):.1f} a step)")
check(s64 * 4 < s1, "min width 64 takes far fewer spine steps")
check(b64 >= b1, "and anchors at least as many blocks (the spine's step time goes to folding)")
check(longest <= 48, "never waits past its cap")

if CONTROL:
    if fails:
        print(f"CONTROL: {len(fails)} check(s) failed, as they must")
        sys.exit(0)
    print("CONTROL: a spine that never waits passed: this test cannot see the setting")
    sys.exit(1)
print(f"{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
