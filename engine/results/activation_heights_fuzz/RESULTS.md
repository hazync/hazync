# Block differential with late activation heights (22.12.2026)

Regtest activates nearly every soft fork from the first blocks, so the block differential had only ever tested the
rules *before* each activation height on mainnet's accepting blocks. This run moves the activations late, on both sides,
so blocks before and after each height are generated, mutated and judged by Core v28.0 and by the guest.

## How

- Harness only (`engine/fuzz/block/`, this branch): `--act-heights dersig@H,cltv@H,csv@H,segwit@H` passes each height to
  `bitcoind` as `-testactivationheight`, and the native build's `HZ_ACT_HEIGHTS` edit rewrites the three constant sites
  (libzync `net.rs`, the guest's `script_flags.rs`, `verify_input.cpp`'s chain params) in the assembled test copy only.
  The run asserts the native guest was built with the same heights; `assert_core_constants` checks Rust against C++.
- New mutator `m_laxder` (non-strict DER: padded R or S, long-form length, trailing byte); below the segwit height,
  blocks mostly carry no witness commitment, 20% the full one and 20% the output alone.
- Two configurations, two workers each, 0.85 h per worker, seed 21, native i686 build, Core 28.0:
  - **late**: dersig, cltv, csv and segwit at 300;
  - **edge**: all at 234 (block 233 pre, 234 on post).
  The base chain 1-232 is pre-activation in both, so the guest's anchor run decided 232 pre-activation blocks too.
- Exact driver: `campaign.sh`.

## Results

| config | cases | blocks | Core accept / reject | judged by proposal | lie cases refused | disagreements |
|---|---:|---:|---:|---:|---:|---:|
| late (@300) | 11,750 | 13,697 | 5,876 / 7,821 | 2,727 | 218 | **0** |
| edge (@234) | 11,378 | 13,510 | 5,992 / 7,518 | 2,182 | 187 | **0** |

Coin lists and `utxo_value` matched Core on every block both sides accepted. Per-worker figures: `*.stats.json`.

The edge run shows the rules switching at 234, Core and the guest agreeing every time (blocks carrying only that mutator):

| mutator | at 233 (pre) | at 234-235 (post) |
|---|---|---|
| lax DER | 58 accepted | 15 rejected |
| v2 header | 12 accepted | 3 rejected (`bad-version`) |
| bare multisig, non-zero dummy | 7 accepted | 2 rejected |
| CLTV script, final sequence | accepted | rejected |
| CSV script | 52 accepted | 8 rejected |

Pre-segwit, Core returned `unexpected-witness` 3,485 times (late) and 2,923 (edge); the guest agreed on all.

## Controls (30 cases each; each must report findings)

| control | late | edge |
|---|---|---|
| `FUZZ_CONTROL=verdict` | 15 core-reject/guest-accept + 14 core-accept/guest-reject | 12 + 16 |
| `FUZZ_CONTROL=coins` | 8 coins differ | 13 coins differ |

Findings files: `ctl_*.findings.jsonl` (the controls' planted errors; the real workers had none).

## Not covered

- BIP16 (P2SH) and taproot before activation: Core v28.0's `GetBlockScriptFlags` enforces both at every height
  (`validation.cpp:2361-2398`), as the guest does, so there is no pre-activation regime to compare.
- BIP34 before activation (coinbase height): the product host reads `REGTEST.bip34_height`, so moving it needs a host
  rebuilt with the same edit; it stays at 110 here.
- About 20% of blocks were judged in proposal mode (no coin comparison), mostly the output-only commitment variant.
- The heights edit is in the tested copy; the product image never runs these heights. No faithfulness pass
  (`faithful.sh`) was run on these two builds.
