# Review round 4 (started 28.11.2026; the user: "Start round 4")

Six fresh read-only reviewers at commit 566a9cbe (a detached tree), given the code and the question, scope from
PLAN.md: 1 the deferral hook's key binding (def_hook_commit, what the image id leaves to the pinned key); 2 OpenVM's
memory argument and program / execution buses, and the v2.0.0 -> v2.1.0 diff on them; 3 the speculative chunk's
height- and context-dependent rules (zeroconf, txlog); 4 the engine assembly edits against the RISC Zero guest source,
and the Pascal patch's equivalence; 5 patch 0101's address-keyed caches under the recycling C heap and the C++ helpers;
6 the no-hint direct signature path against libsecp. Beside it (test code, not a review): a differential test of that
path against unmodified libsecp256k1 v0.5.1. Reports kept as given (r4_*.md), assessed in ASSESSMENT.md before any fix.
A final round then reads only the diff from 566a9cbe to the freeze commit, plus the settled release and signing path.
