# M8 — a full block of stateful vs stateless, proved, 10.12.2026

Resolves the M7 caveat (block 700 was all-stateless). A Bitcoin block is **weight-limited**
(4,000,000 weight units), not signature-limited. Stateful SHRINCS signatures are ~10× smaller than
stateless, so many more fit per block. So the block-scale question is not "which signature is cheaper"
(stateful, plainly) but "a block packed with many cheap stateful signatures vs fewer expensive
stateless ones — which block costs more to prove?"

Measured directly (a full block's worth of valid verifies of each type); nothing broadcast to the signet.

## Per-signature (measured)

| | cells / verify | how |
|---|---|---|
| stateful | 13,228,850 | batch of 200 in one execute (2,645,770,084 / 200); = the 13.23M marginal |
| stateless | 83,691,408 | M6 marginal; M7 confirmed over 63 real block-700 sigs |

## How many fit in one block (from a real tx weight)

A real 1-in-1-out stateless P2MR spend in block 700 weighs **6,246 wu**. A stateful spend is the same
tx with a 548 B signature instead of 5,777 B — 5,229 fewer witness bytes (1 wu each) → **~1,017 wu**.

| | per-tx weight | spends per 4M-wu block | full-block proving cost |
|---|---|---|---|
| stateful | ~1,017 wu | ~3,933 | ~3,933 × 13.23M = **~52.0B cells** |
| stateless | ~6,246 wu | ~640 | ~640 × 83.7M = **~53.6B cells** |

## The finding

**A full block costs ~the same to prove either way — ~52–54B trace cells — whether packed with ~3,900
stateful signatures or ~640 stateless ones.** The per-signature cost and the per-block capacity trade
off almost exactly. So the stateful/stateless choice barely moves the *block's* proving cost; it moves
the *fee* a user pays (stateful spends are ~6× smaller, so ~6× cheaper to post), not the prover's bill.

## vs mainnet, at block scale

A PQ block holds far fewer signatures than a mainnet block (PQ sigs are bigger, so fewer fit per weight).
A heavy mainnet block is ~13–23B cells (era_costs: 3,761–6,342 inputs). So a full PQ block (~52–54B) is
~**2.5–4× a heavy mainnet block** — not the ~4–25× of the per-signature view, because the per-block
signature *count* is itself capped lower by weight. Both framings are true; they answer different
questions (per signature vs per block).
