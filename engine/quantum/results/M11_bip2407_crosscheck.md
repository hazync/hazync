# M11 — Cross-check against BIP SHRINCS as submitted (bitcoin/bips#2407), 10.12.2026

conduition and the SHRINCS working group submitted the full SHRINCS BIP today:
https://github.com/bitcoin/bips/pull/2407 (head `7bfbd444c4dd8b3899413509b4c0fec5a5c3a1de`). The PR says test-vector
generation is still in progress (a reviewer asked for vectors) and that an optimized implementation is open work.
Our Hazync verifier (no_std Rust, stateful + stateless) was written independently from the spec reference of
09.12, so this is a two-implementation cross-check.

## 1. Did the spec change under us?

The reference code was heavily refactored since 09.12 (typed `Result` errors, frozen dataclasses for every
ADRS). An AST diff shows ~50 functions changed in shape; the one constant whose formula changed
(`WOTS_TW_CHAIN_COUNT2`) is numerically identical for all plausible parameters. The behavioural test:

- **BIP reference `shrincs_verify` vs the 41 SHRINCSnet vectors: 41/41 agree.** No byte-level change.

## 2. Fresh vectors from the BIP reference

Generated 574 vectors with the BIP reference (144 valid, 430 invalid); coverage in
`testdata/SHRINCS_VECTORS.md`. Ground truth = the reference's own `shrincs_verify`.

| Rust verifier | shrincs_vectors.json (41) | bip2407_vectors.json (574) |
|---|---|---|
| as committed before today, release build (= guest semantics) | 39/41 | **562/574** |
| fixed | **41/41** | **574/574** |

In-VM (OpenVM guest rebuilt with the fix): the depth-70 counter-64 and counter-69 signatures both
**accept** (journal `4bf5122f…`).

## 3. Two bugs the cross-check found — both in OUR code, not the spec

**(a) Shift by >= 64 (valid signatures rejected).** FXMSS verification computes the ancestor index
`leaf_index >> level`. Unbalanced trees can be deeper than 64, so `level` reaches 64-70. The BIP is explicit
("if `x` fits in `w` unsigned bits, `x >> n` is zero for `n >= w`"), and Python does that for free. A native
`u64 >> 64` in Rust panics in debug and masks the shift amount in release; in C/C++ it is undefined behaviour.
Our release guest therefore hashed the wrong ancestor and **rejected valid signatures at leaf depth 65-70**
(6 vectors, counters 64-69). That is a consensus split between implementations, not a crash.
Fix: `ancestor = if level < 64 { li >> level } else { 0 }`.

Note on coverage: our first generated set sampled counters 0/1/35/70 and **missed** this; the SHRINCSnet set
caught it because it has counters 64 and 69. The bug only shows at leaf depth > 64, so vectors must include
counters 64..69 on a depth-70 unbalanced tree (we added 62-69).

**(b) Context length truncated to a byte (invalid signatures accepted).** The message prefix is
`0x00 ‖ len(ctx) ‖ ctx ‖ …` with `len(ctx)` as one byte. We wrote `ctx.len() as u8` without first rejecting
`len(ctx) > 255` as the BIP requires. A 256-byte context then serialises its length as 0, and a crafted context
(`sf_root ‖ X`) makes the bytes identical to a genuine empty-context signature over `X ‖ sf_root ‖ msg`.
Old code **accepted 6 such invalid stateless signatures**. Not exploitable in P2MR (consensus fixes ctx to empty),
but it is an accept-invalid divergence and a natural implementer mistake. Fix: reject `ctx.len() > 255` up front
in both paths. (The stateful path did not alias with this particular construction; the guard is added anyway.)

## 4. Impact on earlier measurements

None. Every earlier in-VM measurement used contexts of 0 bytes and leaves where `level < 64` on the paths
that ran (those signatures verified correctly, so the hashing was identical). Block 700 (M7) was all stateless,
empty context.

## 5. New data point: stateful cost vs leaf depth

| stateful signature | cells | instructions |
|---|---|---|
| leaf depth 1 (548 B) — M5 | 13,228,850 | 247,482 |
| leaf depth 65 (1,579 B) | 17,090,288 | 321,972 |
| leaf depth 70 (1,659 B) | 17,381,708 | 327,557 |

About **60k cells per extra FXMSS level** (one tweakable hash each). The WOTS+C part dominates; tree depth
adds at most ~31% even at depth 70.

## What we can offer the BIP (drafts for the user to post, nothing posted)

1. Independent-implementation agreement: our Rust verifier and the BIP reference agree on 615 vectors.
2. The vector set itself, or the two coverage lessons: counters 64..69 on a depth-70 unbalanced tree, and a
   256-byte crafted context.
3. Proving costs in a STARK zkVM (M5/M6/M7/M8 + the depth table above), relevant to aggregation work.

Tools: `tools/bip2407/` (generator, runner, host harness around the guest modules, AST diff).
