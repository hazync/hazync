#!/usr/bin/env python3
"""MODE=mixed's split of workers into provers, folders and the spine, with HAZYNC_FOLD_WORKERS (ROADMAP 7.2).

Why: the workers on one GPU take turns on it, so the split of workers is the split of the card's time. On 22.12.2026
the board proved about 648 blocks an hour and folded 235, because every pod ran one fold worker, so the spine had only
2-16-block subtrees to absorb. HAZYNC_FOLD_WORKERS lets a pod give folding more of its card.

This runs the launcher's own job-assignment block (cut from run-workers.sh, not copied) for every N and fold count,
and the launcher itself for its refusals.

    python3 test_fold_workers.py            # the split and the refusals
    python3 test_fold_workers.py --control  # the old rule (one fold worker whatever HAZYNC_FOLD_WORKERS says) MUST fail
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "run-workers.sh")
CONTROL = "--control" in sys.argv
fails = []


def check(ok, what):
    print(("  ok   " if ok else "  FAIL ") + what)
    if not ok:
        fails.append(what)


src = open(SRC).read()
m = re.search(r'\n(    if \[ "\$MODE" = spine \].*?\n    fi\n)', src, re.S)
assert m, "could not find the job-assignment block in run-workers.sh"
block = m.group(1)
if CONTROL:
    # the rule before this change: exactly the worker below the spine (or the last) folds
    block = re.sub(r'elif \[ "\$MODE" = fold \] \|\| \{.*?\}; then',
                   'elif [ "$MODE" = fold ] || { [ "$MODE" = mixed ] && [ "$i" = "$((N-1))" ] && [ "$N" -gt 1 ]; }; then',
                   block, flags=re.S)


def split(mode, n, fold_n):
    script = f'MODE={mode}; N={n}; FOLD_N={fold_n}\nfor i in $(seq 1 "$N"); do\n{block}    echo "$job"\ndone\n'
    out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=True).stdout.split()
    return out.count("run"), out.count("fold"), out.count("spine")


# the defaults are unchanged
check(split("mixed", 1, 1) == (1, 0, 0), "mixed N=1: proves (never a box with nothing proving)")
check(split("mixed", 2, 1) == (1, 1, 0), "mixed N=2: 1 prove + 1 fold")
check(split("mixed", 3, 1) == (1, 1, 1), "mixed N=3: 1 prove + 1 fold + 1 spine")
check(split("mixed", 4, 1) == (2, 1, 1), "mixed N=4: 2 prove + 1 fold + 1 spine")
# more folders
check(split("mixed", 4, 2) == (1, 2, 1), "mixed N=4 HAZYNC_FOLD_WORKERS=2: 1 prove + 2 fold + 1 spine")
check(split("mixed", 3, 1) == (1, 1, 1), "mixed N=3 HAZYNC_FOLD_WORKERS=1: unchanged")
check(split("prove", 4, 3) == (4, 0, 0), "prove: HAZYNC_FOLD_WORKERS is ignored")
check(split("fold", 3, 1) == (0, 3, 0), "fold: every worker folds")
check(split("spine", 1, 1) == (0, 0, 1), "spine: one spine worker")
for n in range(1, 9):
    for f in range(1, 9):
        sp = 1 if n > 2 else 0
        if n > 1 and f > n - sp - 1:
            continue
        r, fo, s = split("mixed", n, f)
        want_f = 0 if n == 1 else f
        check((r, fo, s) == (n - sp - want_f, want_f, sp) and r >= 1, f"mixed N={n} folds={f}: {r} prove + {fo} fold + {s} spine")

# the launcher refuses a split with nobody proving, before it starts anything
def launch(n, fold_n):
    env = dict(os.environ, MODE="mixed", HAZYNC_FOLD_WORKERS=str(fold_n), HAZYNC_HOST="/nonexistent")
    return subprocess.run(["bash", SRC, str(n)], capture_output=True, text=True, env=env, timeout=30)


for n, f in [(3, 2), (2, 2), (4, 3), (4, 0), (4, "x")]:
    p = launch(n, f)
    check(p.returncode == 2 and "HAZYNC_FOLD_WORKERS" in p.stderr, f"refused: mixed N={n} HAZYNC_FOLD_WORKERS={f} (rc {p.returncode})")

if CONTROL:
    if fails:
        print(f"control: the old one-folder rule fails {len(fails)} check(s), as it must")
        sys.exit(0)
    print("control: the old rule passed every check: this test cannot tell the rules apart")
    sys.exit(1)
if fails:
    print(f"{len(fails)} check(s) failed")
    sys.exit(1)
print("all checks passed")
