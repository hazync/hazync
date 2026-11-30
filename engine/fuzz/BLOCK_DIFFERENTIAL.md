# Block-level differential against bitcoind: design note (not built)

Goal: mutate blocks one consensus field at a time, ask bitcoind and the engine guest for a verdict, and require them
to agree. The passes in this directory test pieces (the signature batch, the C exports); this would test the whole
block, the guest's glue included.

## What exists already

`scripts/libzync/ci/rig.sh` (experimental/libzync-bench/core_rules/rig.py) is a hand-written version of this: a real
bitcoind 28.0 on regtest and the regtest core guest (metering image, engine dev mode) get the same crafted blocks, one
per rule (97 `c_*` cases: coinbase, merkle, inputs, maturity, locks, BIP68, time, version, PoW, witness commitment,
sigops, weight, signatures of each kind, taproot, BIP30), and Core's `submitblock` answer is the reference. CI runs it
in two shards. `engine/scripts/negatives_engine.py` and `../negative_corpus.py` do the same on real mainnet blocks
against recorded or expected verdicts.

So the missing piece is not the plumbing; it is the mutation: the rig's cases are fixed, chosen by a person.

## Design

1. Base: the rig's regtest chain (rig.py builds it with Core's test_framework; the guest's state at its tip is the
   dev-mode run's). Every candidate block extends the same tip, so bitcoind can judge it with
   `getblocktemplate {"mode": "proposal", "data": <hex>}` (TestBlockValidity on the tip: no chain change, no
   invalidate/reconsider between cases, nothing to clean up) instead of `submitblock`.
2. Seeds: the rig's valid blocks (`valid_*`, `sig_*` valid, taproot, multisig, p2wsh), each a template with real
   spends of the chain's coins.
3. Mutators, one field per case, each tagged with the field it touched: header (version, nBits, time around MTP, nonce,
   merkle root), coinbase (height push, value +-1, outputs, witness commitment and its nonce), a transaction's version,
   locktime, an input's sequence, prevout (index, txid of a coin in / not in the set / created later in the block),
   amounts, scriptSig / witness bytes (a signature byte, a push size, an extra stack item), output scripts, transaction
   order, duplication and removal. Mutations that change a txid recompute the merkle root and the witness commitment,
   so the case tests the field and not the commitment (a second variant keeps the stale commitment). PoW: regtest's
   target (0x207fffff) lets every mutated header be re-ground in a few hashes, so `high-hash` is tested only by its
   own mutator.
4. Verdicts: bitcoind's proposal result (null = valid, else the reject reason) vs the guest's (dev-mode
   `libzync-prove-range` on that one block from the tip state: valid / `core-reject: <reason>` / panic). Compared on
   accept/refuse; the reason is compared when both give one (rig_reclassify.py's mapping). A disagreement is
   minimised (drop the mutation's side changes) and kept with its seed.
5. Controls: a known-bad guest image is out of reach (a guest change moves the id and needs a rebuild), so the control
   is on the oracle side: a mutated block bitcoind accepts must be accepted by the guest (agreement on valid mutations,
   e.g. a different nonce after regrinding, a reordered independent transaction), and the rig's own fixed cases run
   first.

## Cost per case (measured inputs)

- Guest: CI run 46310606741 (engine/openvm 036c650c), job `libzync-rig (0)`: 49 cases in 1 h 46 min of job wall on a
  hosted 4-vCPU runner, the regtest base chain included, so at most 130 s per case there; each case is one dev-mode
  block execution plus the host's hint and collect runs. The guest's work is dominated by those executions, not by the
  block's size (regtest blocks are a few transactions).
- bitcoind: a proposal on the tip is one TestBlockValidity: milliseconds for regtest-size blocks (not measured here).
- So the guest is the whole cost: about 2 minutes of one runner per case, about 30 cases per hour per 4 cores. A
  campaign of 1,000 mutants is about 33 runner-hours on hosted CI, or a few hours on the 16-core build box at the
  rig's per-case cost (not measured on the box).

## Why it is not built here

The rig already decides each of its 97 rules against Core; randomized mutation adds field interactions and cases nobody
listed, at about 2 minutes per case, which is a campaign, not a CI step. It needs: a mutator library over the rig's
blocks (test_framework's CBlock / CTransaction), a proposal-mode client, a single-block dev-mode runner from a fixed
tip state (the rig already keeps one per case), and a minimiser. Estimated a few days; worth it after the cheaper
passes here stop finding things.
