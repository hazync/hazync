# M6 — the full PQ signature family, proving cost measured, 09.12.2026

Completes the Goal-1 picture: every candidate post-quantum signature verifier built in the Hazync
guest and measured in trace cells (the metric that drives proof size and GPU time), against the real
secp256k1 mainnet anchor. Each hash-based verifier is validated against the vendored known-answer
vectors before measuring.

## Verifiers (this session)

| scheme | size | validated | cells / verify | instr / verify | measurement |
|---|---|---|---|---|---|
| secp256k1 (mainnet input, all-in) | 64 B | — (real blocks) | ~3,372,000 | — | era_costs/era.out, mean of 9 blocks |
| SHRINCS stateful | 548 B | 30/30 vectors | 13,228,585 | 246,730 | marginal, repeat 1→9 (×8.97) |
| SHRINCS stateless | 5,777 B | 12/12 vectors | 83,691,408 | 1,568,249 | marginal, repeat 1→3 (×3.00) |
| SLH-DSA-SHA2-128s | 7,856 B | ACVP/fips205 | 119,742,872 | 2,271,133 | standalone (fixed overhead ~0) |

Reject paths confirmed in-VM for every scheme (journal = sha256(0x00)).

## Ratios (trace cells, = proving cost ≈ proving time)

Per signature, against one whole mainnet input (~3.37M cells, which already bundles sig + sighash +
script + trie) and against its ~82.6% signature-related share (~2.79M):

| scheme | × mainnet input | × mainnet sig-share |
|---|---|---|
| SHRINCS stateful 548 B | 3.9× | 4.75× |
| SHRINCS stateless 5,777 B | 24.8× | 30.0× |
| SLH-DSA-128s 7,856 B | 35.5× | 43.0× |

## Reading

- **Every** post-quantum option costs multiples of today's ECC to prove — from ~4× (the compact
  SHRINCS stateful signature) to ~36× (SLH-DSA). The direction of M5 holds across the whole family.
- Proving cost tracks **hashing volume**, not signature bytes or verify instructions: cells per
  verify ÷ instructions is ~53.5 for all three (SHA256 trace dominates). So the ranking is set by how
  many SHA256 compressions each scheme's verify performs (~390 → ~1,500 → ~3,600).
- The compact stateful SHRINCS signature is by far the cheapest PQ option to prove — one more reason
  it is the headline scheme — but the stateless fallback is ~6× heavier again.

## Not yet measured

- **P-521** (the 0xc4 hybrid leaf): an ECC curve with **no precompile** in the current VM config, so
  its field arithmetic would run as software big-integer code — expected to be expensive, but a
  correct measurement needs the verifier built and validated against the P-521 vectors first. Pending.
