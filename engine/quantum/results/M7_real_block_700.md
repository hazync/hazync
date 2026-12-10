# M7 — a real post-quantum block, proved (not projected), 10.12.2026

The "bigger Goal 1": take a real block off the SHRINCSnet signet and prove its signatures in
Hazync, so the PQ-vs-mainnet cost is measured on live on-chain data, not modelled.

## What was done

- Pulled **block 700** (hash `000000cfa15f9dee…`, 66 txs) from `mempool.shrincsnet.com` (read-only).
- Reproduced the **P2MR sighash**: BIP341/342 taproot script-path, empty context, `key_version` =
  the key-type byte (0x01 for pure SHRINCS), leaf version 0xc2. Validated **7/8** against SHRINCSnet's
  own `p2mr_hybrid_secp256k1_vectors.json` (the 8th is SIGHASH_SINGLE|ANYONECANPAY, not used here; the
  SIGHASH_ALL path the chain uses is bit-exact).
- **All 63 SHRINCS P2MR inputs in the block verify** against that sighash with our stateless verifier.
  This is real on-chain post-quantum verification reproduced end to end.
- Proved the block's whole signature set in one guest execute (`MODE_SHRINCS_SL_BLOCK`); the journal
  = sha256(63) confirms all 63 verified in-VM.

## Measured (trace cells = proving cost)

| | value |
|---|---|
| SHRINCS signatures in block 700 | 63 (all stateless, 5,777 B) |
| **signature-proving cost** | **5,377,089,217 cells** |
| instructions | 101,917,582 |
| per signature | 85.35M cells (vs 83.69M marginal — small per-record overhead) |

## vs mainnet

An equivalent mainnet block of 63 inputs costs ~63 × 3.37M ≈ **212M cells** (measured per-input mean).
So block 700's signatures are **~25× the proving cost** of an equivalent mainnet block.

## Honest caveats

- **These are stateless (5,777 B) signatures — the heavy fallback.** The signet's test wallet keeps no
  durable signing state (its own code says so), so live traffic uses the stateless path. A wallet doing
  proper **stateful** signing (548 B) would prove ~6× cheaper: 63 × 13.23M ≈ 833M cells, ~**3.9×** mainnet.
  So the real-world range is ~4× (stateful) to ~25× (stateless), and today's signet sits at the top.
- **Signatures only.** The sighash was computed host-side; the in-guest cost is the signature verifies.
  Sighash + script are a few SHA-256 each — negligible beside 5.38B cells — so this is a fair floor.
- **No P-521 in block 700.** Blocks that use the hybrid/ECC (0xc4) leaves will need the P-521 verifier
  (still pending) before they can be proved whole.
