# M10 — P-521 Schnorr vs secp256k1 Schnorr, like-for-like, 10.12.2026

"Is P-521 really ~1,000× a Schnorr sig?" The honest answer needs the two sides measured *the same way*.
So: a secp256k1 BIP340 verifier and a P-521 Schnorr verifier, both written in the **same software
Jacobian style** (no curve precompile either side), both a **single** verify, both measured by the same
marginal-cost method (repeat=3 delta). That isolates the pure *curve-size* effect from the *accelerator*
effect.

## Measured (hzengine execute, software, single verify)

| scheme | cells / verify | instructions | journal |
|---|---|---|---|
| secp256k1 BIP340 (projective, software) | **293,025,011** | 8,079,139 | accept 01 / reject 00 ✓ |
| P-521 Schnorr (projective, software) | **4,298,527,589** | 116,516,381 | accept 01 / reject 00 ✓ |

Both marginal (repeat=3) = the single-verify figure to <0.02%, so ~zero fixed overhead.

### Like-for-like ratio

**P-521 Schnorr ≈ 14.7× a secp256k1 Schnorr**, same implementation, same engine. That ~15× is the whole
cost of the bigger curve: a 521-bit field (9 limbs vs 4) and ~2× the point operations (≈521 vs ≈256
doublings). Nothing more.

## So where did "~1,000×" come from? Decomposition

The headline (M9) compared P-521 against how Hazync *actually* proves mainnet secp — the batched,
SHA-precompiled libsecp path — not against a software secp. Those are different implementations:

| secp256k1 number | cells / verify | what it is |
|---|---|---|
| software single (this file) | 293,000,000 | naive, like the P-521 verifier |
| engine's real per-sig (M5/M6) | ~2,785,000 | batched libsecp + SHA-256 precompile + custom lift_x, from real blocks |

The engine's production secp is **~105× cheaper** than the software one — that is the value of the
accelerator and batching.

So the headline ratio factors cleanly:

```
P-521 projective (4.30B)  /  real mainnet secp sig (2.785M)  ≈  1,540×
        =  ~15×  (P-521 is a bigger curve, like-for-like)
        ×  ~105× (secp has a batched, precompiled implementation; P-521 does not — yet)
```

## The point
- **P-521 is not intrinsically 1,000× worse as a curve. It is ~15×.** The other ~100× is that secp256k1
  has years of hand-optimised, batched, precompile-backed verification in the engine, and P-521 has naive
  software. The gap is mostly *missing engineering*, not *fundamental cost*.
- This strengthens the earlier read: a **P-521 field precompile + batching** would pull P-521 most of the
  way back toward the ~15× curve-size floor. The catastrophe in M9 is an artefact of the tool as it
  stands today, not a law of nature.
- It does **not** overturn the ranking. Even at the ~15× floor, P-521 is still the most expensive option
  and still far above hash-based SHRINCS stateful; and the accelerator secp enjoys would have to be built
  for P-521 before the floor is reached. But "1,000× and hopeless" was the wrong story; "~15× intrinsic,
  ~100× fixable by the same work we already did for secp" is the right one.

## Honest caveats
- Both verifiers are software and single; the real engine secp is batched (amortises sighash + a shared
  MSM across a block), which is part of that ~105×. A batched P-521 would claw back some of it too.
- The challenge hash differs (SHA-256 for secp, SHA-512 for P-521), both software here; it is negligible
  beside the EC work (<1%).
- Cell economics are OpenVM-specific.
