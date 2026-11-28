# Review round 4: plan (written 28.11.2026; NOT started, the user's call)

When: once the code-moving work has landed (the C8 clean-up of callers, the reproducible hzengine build), so the round
reads a fixed commit that does not change under it. A FINAL round then reads only the diff from round 4's commit to the
freeze commit, plus the settled release and signing path: no code is reviewed twice for nothing.

Scope: only what rounds 1-3 did not read (round3/ASSESSMENT.md "For round 4", round2 "For round 3" leftovers):

1. The deferral hook: does `def_hook_commit` / the verify-stark circuit's key commit to the WHOLE verifying key of the
   child verifier, its built-in constants included (R3-1: medium confidence).
2. OpenVM's memory argument and the program / execution buses (assumed from the zkSecurity v2.0.0 audit by every
   round); the v2.0.0 -> v2.1.0 diff on those paths (ROADMAP 1.7's question, read in code).
3. The speculative chunk (zeroconf, the txlog path): every height-dependent rule applied as Core would for the block
   after the tip (R3-6 not verified).
4. The engine assembly against the RISC Zero guest source: engine/guest/edits.py, coinlog_ovm.py, assemble.sh,
   engine/zapps/assemble_guest.sh (R3-3, R3-5 not verified): do the edits change any rule, or only the platform.
5. The C++ helpers read only at their call sites: hz_tx_rules_c, hz_indicated_height, is_bip30_unspendable, the
   per-transaction parse caches (R3-2 I-6) on the OpenVM allocator.
6. The Pascal patch (engine/ci/stark-backend-pascal.patch): prover-side, but a GPU prover bug can only make proving
   fail if the verifier is sound; confirm that and the race fix's equivalence to the single-block run.

Method as rounds 1-3: six fresh read-only reviewers at a pinned commit in a detached tree, given the code and the
question, not earlier conclusions; reports kept as given (r4_*.md); every finding assessed before any fix.
