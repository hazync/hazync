# `zapps/zeroconf`: the zero-confirmation zyncAPP's check

A proof that transaction T is CONSENSUS-valid for the block after a proven tip (Core's transaction rules and
scripts, within one block's limits: T's weight leaves room for the block's header and a minimal coinbase, its sigop
cost is within the block's 80,000), and that every coin it spends is unspent at that tip. A
merchant learns it before T confirms.

- Not relay policy: a consensus-valid T can still fail to propagate (non-standard, below the minimum relay fee). The
  check reports whether T is within Core's relay limits for size and sigops; it checks no other policy.
- Not final: a conflicting transaction can still confirm first.
- About the tip your source gives (`--expect`, `--bitcoin-cli`, `--mempool`; engine/VERIFIER.md "Verdicts"). CURRENT:
  the proven tip is your current tip, so T is valid for your next block. BEHIND n: the proven tip is in your chain, n
  blocks below your tip; T was valid for the block after it, and a spend in the n blocks since is NOT covered (T may
  already conflict with a confirmed transaction): ask for a proof at your current tip. TIP UNCHECKED: no source given, or a bare `--expect h:hash`
  (it names a block of your chain, not your tip height: give `h:hash@<your tip height>`).
  NOT ON YOUR CHAIN: the proven tip is not in your chain, so the coins' state there says nothing about yours.
- The weight bound (review R4-3 L-1, 28.11.2026): a block needs its 80-byte header, a transaction count and a
  coinbase besides T, so T may weigh at most 4,000,000 WU less the least of those, by the next block's height (its
  BIP34 push) and whether T has a witness (then the coinbase carries the witness commitment and its reserved value):
  572 WU without a witness and 760 with one at heights 17..127 (the regtest fixture's 111), 580 and 768 at 970,001
  (`min_block_overhead_weight`, the derivation in `src/lib.rs`).
- `--wtxid` also checks the witness of the bytes you hold (the txid alone fixes T but not its witness).
- A T that spends an unconfirmed parent is refused by the guest (its coin is not in the coin log).

| part | where |
|---|---|
| the check library `zapp_zeroconf` (`verify_zeroconf`: the engine proof under the pinned key, the caller's txid, the core policy) | `src/` |
| an engine proof with real children (regtest, tip 110) and its refusals | `tests/engine.rs`, `tests/data/engine/` |
| the guest | `prover/zyncapps/methods/zeroconf` |
| the prover (`zyncapp prove-zeroconf --stream`, then `hzengine prove`) | `prover/zyncapps/host`, engine/host |
| the regtest fixture, Core's verdicts, the guest's refusal cases | `engine/zapps/zeroconf/` |

| the CLI `zapp-zeroconf` (by default the published zeroconf and core images, keys built in; for images you rebuilt `--image` with `--vk` and its pin `--vk-sha256`, `--core-image`; `--txid`, `--wtxid`, the chain-identity flags; exit 0 CURRENT, 3 BEHIND, 4 TIP UNCHECKED, 5 NOT ON YOUR CHAIN, 2 PROVEN FROM GENESIS or DEMO, 1 FAIL) | `cli/` |
| the browser module (`hazync-zapp-zeroconf.wasm` in the release) | `wasm/` |

Engine (OpenVM) proofs only: the module is new with the engine (engine/VERIFIER.md), first released in v1.0.0-beta.1
(02.12.2026), CLI and WASM.
The statement's kind is its own, 0x5A5A0001, since 27.11.2026; before, the guest committed the coin zAPP's 0x5A430002
(a proof of that image is refused: tests/data/engine/old_kind).

```sh
./test.sh      # the library on the real proof, then the CLI on it (25 cases)
```
