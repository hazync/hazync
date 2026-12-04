# Coin match, Stage A (04.12.2026): prep's states vs Bitcoin Core's UTXO set

**Status: IN PROGRESS (partial).** 5 of 16 heights checked, all MATCH. The remaining heights are still running on
hazync-coord (units `coinmatch-dump`, `coinmatch-inputs`, `coinmatch-check`); this file is updated when they finish.

What is compared: the engine prep pass on hazync-proof (`/var/lib/hazync-engine-prep/out/state_<H>.json`, units
`hazync-engine-prep`, node format 2) against a Core v31.1.0 `dumptxoutset <file> rollback=H` from a throwaway pruned
node (`/root/coinmatch/node`, `-prune=4000`) synced over P2P from hazync-coord's node. The check is
`zapps/assume/examples/assume_state` at origin/main `bdfa3163` (ECMH of Core's coins = prep's `live_hash`), with the
headers and BIP30-tracked list of `scripts/libzync/assume_inputs.py`, built in one pass by `inputs_multi.py` (the same
loop; byte-identical to `assume_inputs.py`'s own output at 100,000 and 174,000, `logs/ref.log`). The checker's
`hash_serialized_3` is also compared with Core's `txoutset_hash` for the same file (the parse check).

| H | result | coins (= Core coins_written) | value (sat) | tracked live / listed | hash_serialized_3 = Core txoutset_hash | check s |
|---|---|---|---|---|---|---|
| 50,000 | MATCH | 41,531 | 250,000,000,000,000 | 0 / 0 | `82bc9853…1793` yes | 0.43 |
| 91,880 | MATCH | 63,189 | 459,390,000,000,000 | 0 / 0 | `f1ae3896…46b9` yes | 0.53 |
| 100,000 | MATCH | 71,888 | 499,990,000,000,000 | 0 / 0 | `c10e49b7…9a06` yes | 0.56 |
| 150,000 | MATCH | 1,127,181 | 749,989,998,999,999 | 21 / 21 | `c9c0a392…436a` yes | 1.94 |
| 174,000 | MATCH | 1,468,699 | 869,989,032,815,376 | 101 / 101 | `8830464d…3d17` yes | 2.35 |

174,000 now matches WITH the 101 tracked coins (15.11.2026 it matched only with an empty list: the host's old
tracked-flag defect, fixed in #736; prep restarted from genesis since).

Raw: `logs/check.tsv` (H, result, coins, value, tracked used, listed, s, us/coin, hash_serialized_3, Core
txoutset_hash, coins_written, snapshot sha256), `logs/check.log`, `logs/dump.log`, `logs/states.sha256` (the 16
state files copied from hazync-proof). Scripts: `dump_driver.sh`, `check_driver.sh`, `inputs_multi.py`.
