# M5 — PQ vs mainnet block proving cost (Goal 1), 09.12.2026

The comparison the user asked for: does a post-quantum (SHRINCS) block prove cheaper or dearer than a
mainnet (secp256k1) block, in Hazync's actual engine? **Measured answer: ~3–5× DEARER.** The hopeful
hypothesis — "PQ is cheaper because SHA256 is precompiled" — is **refuted** when measured by the
metric that actually drives proving cost.

## Method — compare in trace cells, using the real engine

Proof size and GPU time scale with **trace cells** ("cost" from `hzengine execute`), not with the
instruction count. So the comparison is in cells, both sides measured with the same `execute` command:

- **Mainnet anchor:** real blocks, measured by the engine's own era-cost run (`results/era_costs/era.out`):
  per-block `chunk+trie cost` and input count. No synthetic benchmark — the actual engine proving real
  secp256k1 blocks.
- **SHRINCS:** the stateful verifier (M4), marginal cost via a repeat-delta (verify N times in one
  execute, `(cost_9 − cost_1)/8`). Cost scaled 8.97× for 9× the work, so fixed overhead is ~0 and the
  marginal is the true per-verify cost.

## Numbers (all measured, trace cells)

| | trace cells | instructions |
|---|---|---|
| SHRINCS stateful 548 B verify (marginal) | **13,228,585** | 246,730 |
| mainnet, per input, all-in (mean of 9 blocks 200k–900k) | ~3,372,000 | — |
| mainnet, sig-related share (~82.6%) per input | ~2,785,000 | — |

- **SHRINCS verify ≈ 3.9× a whole mainnet input; ≈ 4.75× the signature-related share.**
- **Block level:** replacing each input's signature work with one SHRINCS verify gives ~3.2–4.9×
  the cells per input across blocks 200k–900k → **a SHRINCS block proves ~3–5× dearer than mainnet**
  (and proving time tracks cells, so ~3–5× the GPU time).

## Why instructions misled

SHRINCS is cheap in **instructions** (247k; SHA256 is a one-instruction precompile call) but each
SHA256 compression emits a wide band of **trace cells** (~34k cells/compression here), and a stateful
verify needs ~390 compressions. Trace cells — not instructions — are what you pay to prove. **Hash-
based PQ signatures are cheap to EXECUTE and expensive to PROVE.** This is the opposite of the ECC
case, where secp256k1 runs on the curve/modular precompiles that are comparatively cell-lean.

## Caveats (honest bounds)

- Stateful 548 B is the *cheap* SHRINCS case; stateless (5,777 B, ~9× the compressions) is far worse,
  and P-521 hybrid leaves add more.
- Mainnet per-input is all-in; the 82.6% signature share is a cycle-profile figure applied to cells —
  an approximation. But even verify-only-vs-everything is 3.9×, so the direction is robust.
- Trace-cell economics are OpenVM/Hazync-specific (SHA256 AIR width); another zkVM could differ.

## Implication

This does **not** weaken the PQ transition case — it sharpens the argument the field is already making:
signature **aggregation/recursion** matters *more* for hash-based schemes, because their proving cost
is dominated by hashing trace that a single aggregate proof amortises. It is also a concrete number
for that debate, which nobody had. And it keeps our own rung/typed-output contribution honest: that
work wins on the **data-embedding surface** (M-embedding note), not on proving cost.
