# Gate 4: OpenVM v2.1.0's changes since its audit, my own review (14.12.2026)

ROADMAP 1.7, the review Gate 4 needed before v1.0.0. I asked OpenVM on 30.11.2026 whether v2.1.0's post-audit changes
had been reviewed, had no answer, and on 14.12.2026 decided to review them myself and go ahead on the result. Signed off
14.12.2026, with the residual in §4 accepted; the core image f59101e1 was locked the same day and is unchanged through
v1.0.2. This is my review, not a third-party audit.

## What we run
OpenVM **v2.1.0** (tag commit 05f3b73e), stark-backend v2.1.0, SWIRL (BabyBear/Poseidon2 STARK), 100-bit params.
Our verifier is the **STARK verifier** (swiftsync-verify / verify-stark). We do NOT ship the Halo2/EVM (`OpenVmHalo2Verifier`) path.

## Audit baseline
zkSecurity "Audit of OpenVM 2.0" (09.06.2026): phase-2 commit f01c912 covered continuations/deferral/verify/recursion
— in scope for our aggregate. The ECC/modular/RV32IM circuits were NOT in the 2.0 audit; they were covered by the
earlier 1.x Cantina audits (~v1.7.0). v2.0.0 (15a7ab6) followed the audit; **v2.1.0 was not re-audited by a third party.**

## Method
Shallow-cloned openvm; diffed v2.0.0→v2.1.0 (and audited f01c912→v2.0.0) across continuations, recursion, verify,
sdk/prover/deferral, extensions/{deferral,ecc,algebra}. Characterised every substantive change at the constraint level;
flagged relaxations; cross-checked our own guest usage and the published OpenVM security advisories.

## Findings

### 1. Audited scope (continuations / recursion / verify) — v2.1.0 is net HARDENING, no regression. GREEN.
- C1: NEW binding — `assert_eq(internal_flag, verifier_type)` pins each aggregation layer's public value to a
  keygen-time constant. Added constraint.
- C2: `unset` AIR `assert_bool(is_valid)` made conditional but the num_pvs==0 branch forces 0 (stricter).
- C3: `CommitBytes` decode now rejects non-canonical BabyBear digests (closed a malleability hole).
- C4: `assert_all_airs_required` / `keygen_all_required` — forbids dropping an AIR (and its constraints) in aggregation.
- C5: recursion `MerkleVerifyBusMessage` gains a `query_idx` field, set on all 3 (and only 3) senders. Purely
  **additive** to the lookup tuple ⇒ monotonic tightening; cannot weaken soundness vs v2.0. **CONFIRMED EFFECTIVE
  (deeper check, 14.12):** in the WHIR opened-values AIRs, query_idx is a counter level of a `NestedForLoopSubAir`
  (with its own `is_first_in_query` flag); that gadget asserts each counter increments by 0/1 and that `is_first` is
  set exactly at iteration boundaries — so query_idx is bound to the true query iteration, not a free witness. It is
  genuine anti-aliasing, not just an additive no-op.
- C6: host verifier replaces one hashed `app_exe_commit` check with three direct equality checks (program_commit,
  initial_state, initial_pc). Equivalent-or-stronger; no longer leans on hash collision-resistance. vk format changed
  (vk is trusted/regenerated).
- codec.rs: vk-keyed decoder now bounds merkle-proof length and user-pvs count, rejects trailing bytes, caps zstd
  window. Hardening.
Verdict: the audited path is at least as sound in v2.1.0 as in the audited v2.0; several real tightenings, nothing removed.

### 2. The one genuine RELAXATION (C7) — does NOT affect us. GREEN (for our usage).
`extensions/ecc/guest/src/msm.rs` MSM now reads scalars via `as_le_bytes_unchecked()` (no reduction check); the
obligation moves to the caller (safe iff scalars are reduced and points have full scalar order).
Our production guest `engine/guest/batch_ecdsa_ovm.rs` (shipped; assemble.sh copies it into the core guest):
- calls `.assert_reduced()` on **every scalar before every `msm::msm(...)`** (lines 89, 107, 153) — added in our own
  review rounds R3/R4, independent of OpenVM; we never relied on OpenVM's dropped internal check; and
- secp256k1 has **cofactor 1**, so every non-identity curve point has order n ⇒ the `r·P=identity` precondition holds
  automatically; points are built via `from_xy_nonidentity`.
⇒ the relaxation cannot affect our proofs.

### 3. Security advisories — CLEAN for v2.1.0. GREEN.
Every published OpenVM advisory is either patched at a version ≤ v2.1.0 or affects only `< 1.7.0` / the Halo2 verifier
we don't ship:
- Patched in **2.1.0** (our pin): k256/p256 noncanonical helpers (GHSA-3c6x), canonical-y pubkeys (GHSA-hf63),
  **noncanonical-roots ECC decompression (GHSA-3fv9)**, RV32IM abort transpilation (GHSA-6p9w), std-main (GHSA-5f24).
  (The decompression fix is the pervasive canonicality enforcement, not a new circuit — explains why it wasn't a
  circuit diff.)
- Affect only `< 1.7.0` (we're far past), two of them in the Halo2/EVM verifier we don't use: MemoryMerkleAir
  below-leaf rows (GHSA-396x, critical), Halo2 self-call bypass (GHSA-j29p, critical), Halo2 non-canonical commitments
  (GHSA-w82q).

### 4. RESIDUAL — the EC/field *circuit* chips (Cantina 1.x scope). AMBER — a posture decision.
The in-VM modular/Weierstrass circuit chips sit OUTSIDE the zkSecurity 2.0 audit (only the 1.x Cantina audits covered
them). The v2.0.0→v2.1.0 *circuit* delta is nil (zero circuit-AIR changes; only guest-lib canonicality hardening).
**SIZED (deeper check, 14.12):** the 1.7.0→2.1.0 churn in extensions/{algebra,ecc}/circuit (≈1.6k/1.9k lines) is
overwhelmingly PROVER-SIDE, not constraints: the large new files are `preflight.rs` ("Fast PreflightExecutor … native
field arithmetic instead of BigUint" — trace generation), and the `weierstrass_chip/{add_ne,double}` diffs are
executor wrapping/caching refactors (`EcAddNeExecutor::new(…)`, cached field/curve type for the fast path) with NO
change to `builder.assert_*`/the FieldExpression constraint construction. The actual AIR constraint semantics for
modular add/sub/mul/div/is_eq and Weierstrass add/double are expressed through the shared `FieldExpression` framework
and are substantially the 1.x-audited logic; prover-side changes are liveness, not soundness (a bad trace fails
verification). Residual thus shrinks to: the `FieldExpression` framework's own 1.x→2.x changes (not separately diffed
here) + a handful of small modular_chip constraint tweaks (is_eq +10, addsub/muldiv ≈4 lines) + curve params. A full
re-audit of the field/EC constraint framework is still beyond a reasonable self-review — accepted under "proceed on
our own."
Mitigants we rely on instead of a fresh circuit audit:
- A1 evidence: the engine's output matches Core on 22,666 vectors + every benchmark block + 635k differential-fuzz
  cases (catches wrong *results*; note it does not by itself rule out a forged-witness soundness bug on these chips).
- secp256k1 cofactor-1 structure + our own `assert_reduced` usage (§2); v2.1.0's added canonicality enforcement.
- 100-bit parameters recorded on every released key.

## Verdict
For the audited recursion/deferral/verify path, v2.1.0 is sound-no-regression and net hardening; the one relaxation
doesn't touch us; all advisories are cleared for v2.1.0. The remaining soundness reliance is on the EC/field **circuit**
chips, which are covered by the 1.x audits only and changed since — an accepted residual under "proceed on our own,"
backed by A1 differential evidence rather than a fresh third-party circuit audit.

## Deeper checks, done 14.12 (both favourable; run after the residual was accepted, to shrink it)
- C5 query_idx: CONFIRMED bound to the true query index via NestedForLoopSubAir (see §1). Effective anti-aliasing.
- EC/field circuit residual: SIZED (see §4). The 1.7→2.1 churn is overwhelmingly prover-side (preflight/executor
  refactors) + canonicality hardening; AIR constraint semantics substantially unchanged from the 1.x-audited logic.
  Residual shrunk to the FieldExpression framework itself + a few small modular_chip tweaks.

## FieldExpression framework check — DONE 14.12, CLEAN
Diffed the shared FieldExpr constraint framework (crates/circuits/mod-builder: builder.rs + core_chip.rs) 1.7.0→2.1.0.
The constraint-generation logic — the SymbolicExpr constraint enum, carry/range/modulus-reduction constraints — is
UNCHANGED. The only CPU changes are prover-side: a `ColumnsAir` trait impl (dynamic width), import reordering, and
`execute`/`execute_with_output` taking `&[BigUint]` instead of owned Vec (dropping a clone) + output-byte marshaling.
Every constraint-keyword hit in the diff is a CUDA deletion (GPU AST path), not CPU constraint logic.
⇒ Residual §4 shrinks to its floor: the field/EC CONSTRAINT SEMANTICS across the whole stack (chips + framework) are
substantially the 1.x-Cantina-audited logic and demonstrably still in place in v2.1.0. The 2.x posture is "we did not
commission a fresh third-party audit," but the audited constraint code is intact; no soundness regression found.
