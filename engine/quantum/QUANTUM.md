# quantum — proving a hash-based signature verifier in OpenVM

Branch `quantum`. Started 09.12.2026.

## Why

The Bitcoin PQ transition (Core design 07.12.2026, delvingbitcoin.org/t/3338: a Merkle tree of
Tapscript-like scripts, SHRINCS + P-521, soft fork, short timeline) has one long-term escape from
the signature-size tax: aggregate many PQ signatures into one succinct proof. conduition proposed a
block-wide SNARK (Oct 2026); Ethan Heilman's BitZip folds sigs+keys into a STARK; Ben-Sasson says
STARK aggregation is what makes PQ Bitcoin practical.

The whole debate runs on estimates. Bitcoin Optech #425: the smallest hash-based SNARK proofs are
~300–500 kB and a naive ~20 s to prove a 10,000-signature block — **"no one has yet tested a
SPHINCS verifier circuit."**

We have the one thing the debate lacks: a production Bitcoin zkVM proving stack (Hazync, OpenVM
2.1) with measured folding economics. So the contribution is not another idea — the ideas
(dedup/batch signing: Dryja OP_CIV, conduition, gmaxwell; proof aggregation: conduition, Heilman)
are already owned. The contribution is the **measurement nobody has**: what it actually costs to
prove a hash-based signature verifier, against the exact scheme Core chose.

## What we measure

A **verifier** (consensus verifies; it never signs) for a SPHINCS-family hash-based signature,
proven in OpenVM, reporting: VM instructions / cycles (execute, local), then proof size and proving
time (prove; GPU pod from the fleet — user's spend call). Hash-based verification is almost entirely
SHA256, and OpenVM has a SHA256 precompile (`openvm_sha2`), so this is the circuit the field is
betting on, measured for real.

## Scheme order (decision 09.12.2026)

1. **SLH-DSA-SHA2-128s (FIPS 205)** first. Standardized, NIST ACVP sigVer vectors exist to prove
   correctness, 7,856-byte signature = the conservative upper bound everyone cites. Directly
   comparable to the number in every PQ-Bitcoin article.
2. **SHRINCS** second (Kudinov & Nick; github.com/SHRINCS/shrincs-bip). A WOTS+C SPHINCS variant,
   548 B stateful / 5,777 B stateless — the actual Core choice. Reuses most of the SLH-DSA verifier
   machinery (FORS + WOTS + hypertree auth, SHA256).

## Milestones

- **M1 — SHA256 precompile cost + hash-count model.** ✅ DONE (results/M1.md): 634 instr/hash, precompile confirmed on; SLH-DSA-128s verify estimated ~2.1k–4k compressions ≈ 1.3–2.5M instr to execute.
- M1 (orig): Micro-guest: N chained SHA256 compressions,
  measured via `hzengine execute` (marginal instructions/compression, fixed overhead removed by
  diffing two N). Multiply by the known SLH-DSA-SHA2-128s verify hash count ⇒ a first-order cycle
  estimate today. Labelled an estimate; de-risks the toolchain.
- **M2 — real SLH-DSA-SHA2-128s verifier, measured.** ✅ DONE (results/M2.md): correct (accepts a
  valid fips205-crate sig, rejects a tampered one); **2,271,133 instructions ≈ ~3,600 SHA256
  compressions** to execute (naive; M2b = constant-first-block opt, ~half).
- **M3 — proof size + time.** ◑ LOCAL DONE (results/M3.md): one-sig proof **546 KB**, CPU prove 269 s, verifies OK. GPU prover time on PRO 6000 = pending (pod).
- **M4 — SHRINCS.** ◑ Spec-derived counts done (results/M4.md): stateful 548 B verifies in ~255 SHA256 compressions, stateless 5777 B in 467–2792 — ~10x below SLH-DSA. NOT yet Hazync-measured: verifier build + oracle-vector validation (needs running the spec's Python reference) + execute/prove remain.

## Deliverable

A short, measured note contributed *into* the existing aggregation work (conduition / Heilman),
credited, in the user's own voice — not a rival proposal. Numbers only, measured on the reference
card (PRO 6000). Nothing posted without the user's explicit go.

## Layout

- `sphincs-guest/` — the OpenVM verifier guest (standalone image, like `engine/selftest-guest`).
- measurement runs + results recorded here as they land.
