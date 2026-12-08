# CONSENSUS_RULES.md delta re-read at f253f0d1 (v1.0.0-beta.3, core image f59101e1), 07.12.2026

A delta of the full re-read at 3f300611 ([`../consensus_reread_3f300611/RESULTS.md`](../consensus_reread_3f300611/RESULTS.md)),
same method and verdict scheme: every row of `docs/libzync/CONSENSUS_RULES.md` whose implementing code changed in
`git diff 3f300611..f253f0d1`, and every new row, re-read against Bitcoin Core v28.0 and the code, with file:line.
Read only, nothing built or run.

**What changed on consensus paths** (`git diff --stat 3f300611..f253f0d1`): #816/#829 (each chunk carries only its own
inputs' prevouts), #832/#834 (cost cap), #833/#838 (collect-line heap).
- `prover/methods/guest/src/agg_lite.rs` (+149): `ChunkCtx::record` (split runs, prevouts slot, scripts stream, sigop
  share), the aggregate's record walk, `prevout_fields`, `skip_record`.
- `prover/methods/guest/core_tx_rules.cpp` (+15): `hz_tx_rules` reports a sigop share from every run.
- `prover/methods/guest/verify_input.cpp` (+11): `verify_inputs_batch_once` takes the chained `sha_scriptpubkeys`.
- `prover/methods/guest/src/main.rs` (+32): `chunk_prove` reads the split record (`aux_n`), `mod spk_chain`.
- `libzync/src/spk_chain.rs` (new, 197): the spent-scripts SHA-256 stream, handed from run to run.
- `engine/guest/batch_ecdsa_ovm.rs` (+22): the collect-mode `BATCHREC` line built on the stack.
- #832 touches only the host (`engine/host/src/stream.rs`, `capture.rs`, `engine.rs`; `prover/host/src/chunks.rs`,
  `lz.rs`, `sink.rs`): no guest file.

**Trees read.** `rel` = the repo at f253f0d1 (worktree). `asm` = `engine/guest/assemble.sh`'s first steps redone in a
scratch dir (copy, `batch_ecdsa_ovm.rs`/`msm_ovm.rs`, `edits.py`): `edits.py` applies cleanly; `core_tx_rules.cpp`,
`verify_input.cpp` and `spk_chain.rs` are byte-identical to `rel`; `agg_lite.rs` differs only at :516 (lent journals);
`main.rs` edits are the same as at 3f300611 (rel 104-2192 sit at +10 in `asm`). Lines below are `rel`'s.
`reproduce/engine-ids.expected:40` pins core `f59101e1…`. Core = v28.0 `110183746` (pristine checkout,
`~/.cache/hazync/core-v28.0`; no engine/libzync patch touches `PrecomputedTransactionData`, `SignatureHashSchnorr`,
`GetTransactionSigOpCost` or `CountWitnessSigOps`: `patches/libzync/0101`'s interpreter hunks are the legacy-sighash
and HASH160 levers). Engine defines `HAZYNC_TXDATA_LAZY`, `HAZYNC_AGG_LITE`, `HAZYNC_TX_ONCE` (`engine/guest/build.rs:67`).

## Summary

| | doc (f253f0d1) | re-read |
|---|---|---|
| rows re-read | 37 of the 63 + 2 new | 37 + 2 |
| SAME | 36 | 36 |
| STRICTER | 1 (`bad-cb-amount`) + new row (height ≥ 100,000,000) | 1 + 1 |
| N-A | 0 in this set | 0 |
| WEAKER / NOT ENFORCED / NOT FOUND | 0 | 0 |
| new claim (#816 paragraph, "Rows marked †") | holds | holds (one code-comment nit, F3) |

**No status changes. No soundness finding. No third-party issue.** Five documentation findings (F1-F5), none moving a
status; F4 is that most of the 3f300611 re-read's citation fixes were never applied, although the doc says they were.

Rows not re-read (26): their enforcing code is not in the diff (header and chain rows 1-8; `bad-cb-missing`,
`bad-cb-height`, `bad-witness-nonce-size`; `bad-cb-length`; `bad-txns-BIP30` coinbase; transaction parsing, block
height, genesis, unspendable outputs, 91,842/91,880, 91,722/91,812, 64-byte; BIP34, BIP66, BIP65, BIP112, BIP141
commitment, BIP147; checkpoint).

## The five split checks asked for

**1. Prevouts, now per chunk.** A run that holds every input (`whole = first && k == n_vin_all`, `agg_lite.rs:286`)
gets the whole blob, passes a null `spent_scripts_hash` (`main.rs:2047`) and commits zero as its prevouts slot; no other
run of that transaction can exist (coverage `agg_lite.rs:728`). A split run must carry the split record and a whole run
must not (`agg_lite.rs:287`; malformed record = panic `main.rs:2022`). The blob must parse to exactly `n_vin` entries
(`agg_lite.rs:281-282`); entries outside the run must have an empty script (`:292-298`). Every amount is bound: each run
commits `SHA-256(SHA-256(amounts) ‖ d)` (`:312-316`), every later run must equal the first run's slot (`:711-717`),
and each input's own run opens its amount and script in its coin leaf (`verify_input.cpp` `coin_leaf` from
`spent[i]`, `:1270`), every input owned by exactly one run (`:728`, `:758-759`). Scripts are bound by the stream: the
input-0 run starts from the empty state (chunk `:301`, aggregate `:703-708`), each run absorbs its own inputs'
`CompactSize ‖ spk` bytes from the blob (`:302-304`), each later run must start where the previous ended (`:721-725`),
and the run owning the last input requires `finalize() == d` (`:305-307`); `d` is in every run's slot. The bytes absorbed
equal Core's `GetSpentScriptsSHA256` (`interpreter.cpp:1385-1392`, `ss << scriptPubKey`): Core's reader refuses a
non-canonical CompactSize and so does `agg_lite.rs:65-73` (same `0x02000000` limit), so the blob's bytes are the
canonical serialization. `spk_chain.rs`: canonical state encoding (`from_words` refuses bytes past `len % 64`, :98-108),
padding as SHA-256 (:72-86); the engine's `sha2::compress256` (`engine/platform/sha2/src/lib.rs:9-22`) has
RustCrypto's state layout and `Block` is `align(4)`, as the intrinsic needs. Core reads other inputs' spent outputs only
in `PrecomputedTransactionData::Init` (`interpreter.cpp:1398-1447`): the amounts (all present, real) and scripts
(overridden by `d`, `verify_input.cpp:1265`), and, with `force = false` (engine and Core's `CheckInputScripts`,
`validation.cpp:2167`), a 34-byte-`OP_1` test per input (:1411-1428) — see F3, harmless. `SignatureHashSchnorr` reads
`m_spent_outputs[in_pos]` only (:1534), `in_pos` being this run's. **No coverage lost.**

**2. Sigops, now split.** `core_tx_rules.cpp:163-164`: every run returns Core's `GetTransactionSigOpCost(tx, view, flags)`
over its view; a run not owning input 0 subtracts `GetLegacySigOpCount(tx) * WITNESS_SCALE_FACTOR`, the same unsigned
expression as Core's `tx_verify.cpp:145`, so it cancels exactly. Other runs' inputs have empty scripts in the view: not
`IsPayToScriptHash` (`script.cpp:224-230`, size 23), not `IsWitnessProgram` (`:243-246`, size ≥ 4), so `GetP2SHSigOpCount`
(`tx_verify.cpp:126-141`) and `CountWitnessSigOps` (`interpreter.cpp:2095-2110`) give 0 for them; both are per-input
sums. Shares: input-0 run in its header (`agg_lite.rs:377`, summed `:685`), every other run in its extension (`:363-367`,
summed `:668`; the input-0 run's extension holds 0, `:338`). Total = legacy × 4 + Σ own P2SH × 4 + Σ own witness =
Core's per-transaction value; limit `:1012`. Coinbase unchanged. **SAME.**

**3. BIP68 per chunk.** Unchanged code (`core_tx_rules.cpp:131-153`): own coins only (`:113-117`, `prev_heights` own),
others `SEQUENCE_FINAL` in `part` (`:147-151`, skipped by `CalculateSequenceLocks`). #816 does not change the inputs
SequenceLocks reads (no prevout script or amount). **SAME.**

**4. Fee and amount binding.** `CheckTxInputs` runs in every run over all amounts (`core_tx_rules.cpp:129`); the fee
reported is the input-0 run's (`:155-158`, header `agg_lite.rs:375`, summed `:683`). All runs' amounts are the same
(slot equality) and each is opened by its owner's leaf (check 1), so the fee, `bad-txns-in-belowout`,
`inputvalues-outofrange`, `fee-outofrange` see the real values. `money_ok`/`subsidy_ok` `agg_lite.rs:994-998`.
**SAME.**

**5. Cost-cap re-split (#832).** Host only. `stream.rs` turns OpenVM's metered-cost stop into an error carrying
`COST_CAP_MARK`; a run with `cost > cap` is refused even if it printed a journal (`no_journal_is_an_error`), and
`prover/host/src/lz.rs:604` re-splits on it like out-of-memory (#794). The guest trusts no chunk width: every re-split
layout passes the same `record`/walk checks above; a tracked transaction cut by a re-split is refused (`tracked_tx`
`agg_lite.rs:269`, `tr_all != tr_claim` `:672/:760`; the host moves cuts out of one, `chunks.rs:753-769`), liveness
only. `HZ_COST_CAP` can only lower the cap. **No row affected.**

## Per-row table

Status column: doc / re-read. All Core cites checked in v28.0; unchanged Core cites from the 3f300611 re-read are not
repeated.

| row | changed code it rests on (file:line @ f253f0d1) | Core v28 | status | note |
|---|---|---|---|---|
| `bad-txnmrklroot` | txids pushed in the walk `agg_lite.rs:680` (first record only), `merkle_root` `:930-931` | validation.cpp:3925/3927 | SAME / SAME | |
| `bad-txns-duplicate` | `mutated` `:931`, `ids_distinct` `:946` | :3935/3937 | SAME / SAME | |
| `bad-blk-length` (+ not-SAME oversize entry) | chunk guard `main.rs:1988-1991`, record `agg_lite.rs:255-258` | :4028-4029; tx_check.cpp:19-20 | SAME / SAME | F4 (doc still "no check of its own", "(`agg_lite.rs`, coinbase)") |
| `bad-cb-multiple` | `agg_lite.rs:321` every run | :4036 | SAME / SAME | |
| `bad-blk-sigops` (legacy) | follows from the cost sum (check 2) | :4055-4056 | SAME / SAME | legacy × 4 is in the input-0 share |
| `bad-txns-nonfinal` (nLockTime) | cutoff `agg_lite.rs:348`, `IsFinalTx` `core_tx_rules.cpp:124` (input-0 run, whole tx bytes) | :4228-4238, tx_verify.cpp:17 | SAME / SAME | |
| `unexpected-witness` | `has_witness` `agg_lite.rs:682` | :3989/3991 | SAME / SAME | |
| `bad-witness-merkle-match` | wtxids `:681`, runs agree `:711` (`w2 == wt`) | :3975/3977 | SAME / SAME | |
| `bad-blk-weight` | weight from input-0 run `core_tx_rules.cpp:157`, `agg_lite.rs:684`, `context_ok` `:1008-1011` | :4271 | SAME / SAME | |
| `bad-txns-vin-empty` | `k > 0` `agg_lite.rs:352, 358-360`, `-24` `core_tx_rules.cpp:111`, `count == 0` `agg_lite.rs:728` | tx_check.cpp:15 | SAME / SAME | F4 (enforcer is glue, not tx_check.cpp:15) |
| `bad-txns-vout-empty`, `-oversize`, `-vout-negative`, `-vout-toolarge`, `-txouttotal-toolarge`, `-inputs-duplicate`, `-prevout-null` (7 rows) | `CheckTransaction` `core_tx_rules.cpp:123`, input-0 run, whole tx bytes in every run | tx_check.cpp:17, 19-20, 28, 30, 33, 44, 56 | SAME / SAME | unchanged by the split: the run holds the whole transaction, only coin data is partial |
| `bad-txns-BIP30` (non-coinbase) † | `tracked_tx` `agg_lite.rs:269` (never true in a split run), `tr_all`/`tr_claim` `:672`, `:760` | validation.cpp:2505-2575 | SAME / SAME | a split tracked tx is refused: liveness only |
| `bad-txns-inputs-missingorspent` † | own inputs' leaves `:401-429`, undo digest from `prevout_fields` `:428`, walk `:728-745`, coin log `:854` | tx_verify.cpp:167-168 | SAME † / SAME † | F4 (three blank cites remain) |
| `bad-txns-premature-spend-of-coinbase` † | own coins only carry `fCoinBase` `core_tx_rules.cpp:116`; others `false` | tx_verify.cpp:179-180 | SAME † / SAME † | each input checked by its owner |
| `bad-txns-inputvalues-outofrange` † | `CheckTxInputs` `:129`, amounts bound (check 4) | :186-187 | SAME † / SAME † | |
| `bad-txns-in-belowout` † | as above | :193 | SAME † / SAME † | |
| `bad-txns-fee-outofrange` † | as above | :199-200 | SAME † / SAME † | |
| `bad-txns-accumulated-fee-outofrange` † | `total_fee` `agg_lite.rs:683`, `money_ok` `:994` | validation.cpp:2630-2632 | SAME † / SAME † | |
| `bad-txns-nonfinal` (BIP68) † | `core_tx_rules.cpp:131-153` unchanged; gate `agg_lite.rs:355` | :2643-2645, tx_verify.cpp:39-110 | SAME † / SAME † | check 3 |
| `bad-blk-sigops` (cost) † | `core_tx_rules.cpp:163-164`, `agg_lite.rs:363-367, 377, 668, 685, 1012` | validation.cpp:2654-2657, tx_verify.cpp:143-164 | SAME † / SAME † | check 2; F2 |
| `bad-cb-amount` † | `total_fee` `:683`, `:994-998` | :2689-2692 | STRICTER / STRICTER | unchanged |
| `mandatory-script-verify-flag-failed` † | `verify_inputs_batch_once` `verify_input.cpp:1191-1280`, override `:1265`; results `agg_lite.rs:401`, `main.rs:2099` | validation.cpp:2208 | SAME † / SAME † | check 1 (sighash data) |
| `block-validation-failed` † | as above | :2697 | SAME † / SAME † | |
| ECDSA, BIP340, BIP341 tweak (3) | `batch_ecdsa_ovm.rs:59-81`: collect branch only; still returns 0 (libsecp decides), same `BATCHREC<kind> <5×64 hex>` bytes; `kind` is 0/1/3/4 there (kind 2 → 0 at :58), so the `< 10` `expect` cannot fire. Collect runs exit before committing | ecdsa_impl.h, schnorrsig, extrakeys (unchanged) | SAME / SAME | no verdict path touched |
| BIP16 P2SH | P2SH sigops per run (check 2) | validation.cpp:2373-2377 | SAME / SAME | |
| BIP141/143 | BIP143 hashes need no spent output (`interpreter.cpp:1436-1441`) | | SAME / SAME | |
| BIP341/342 Taproot | `sha_amounts` from all (real) amounts, `sha_scriptpubkeys` = bound `d` (`verify_input.cpp:1265`); `m_bip341_taproot_ready` set by the run's own taproot input (`interpreter.cpp:1413-1419, 1442-1446`) | interpreter.cpp:1519-1520 | SAME / SAME | check 1 |
| BIP68 (soft-fork row) | as the BIP68 row | | SAME / SAME | |
| BIP113 MTP cutoff | `agg_lite.rs:348` | validation.cpp:4226 | SAME / SAME | |
| **new**: any block at height ≥ 100,000,000 | `agg_lite.rs:762`, `coinbase-smt/src/bip30.rs:86` | no such limit | STRICTER / STRICTER | as stated |
| **new**: #816 paragraph ("Rows marked †") | checks 1, 2, 4 | | holds | every statement checked; F3 is a code comment |

## Findings (none changes a status)

- **F1 (doc, stale after #816).** `CONSENSUS_RULES.md:234`: "Every run sees all the transaction's prevouts, tied together
  by their hash (`agg_lite.rs`)". A split run now sees every amount but only its own inputs' scripts (others empty,
  `agg_lite.rs:292-298`); the tie is the slot `SHA-256(sha_amounts ‖ sha_scriptpubkeys)` (`:312-316`, `:711-717`) plus the
  scripts stream (`:301-307`, `:703-708`, `:721-725`). Should point at the † paragraph.
- **F2 (doc, incomplete).** `bad-blk-sigops` (cost) row (`:248`): does not say each run counts only its own inputs'
  P2SH/witness sigops and only the input-0 run the legacy ones (the † paragraph does), and its Tested column omits the
  four split cases `sigops_{witness,p2sh}_{under,over}_split` (`experimental/libzync-bench/core_rules/rig.py:433-436`,
  two-chunk runs `:518-519`). Engine coverage of the split also lives in `engine/scripts/split_prevouts_engine.py`
  (CI `scripts/libzync/ci/blocks.sh:70`), not cited by the rows.
- **F3 (code comment, harmless).** `verify_input.cpp:1258-1263` says "Nothing else in Core reads another input's spent
  output". With `HAZYNC_TXDATA_LAZY` (`engine/guest/build.rs:67`), `Init(…, force = false)` (`verify_input.cpp:1254`)
  reads every input's scriptPubKey to classify it (`interpreter.cpp:1411-1428`). Another run's input (empty script)
  with a witness is classed v0: only BIP143's three hashes get computed, which no Schnorr or legacy check reads. Taproot
  readiness is set by the run's own taproot input (the loop stops only when both flags are set), so a run with a taproot
  input always has `m_bip341_taproot_ready`, as Core does for the same input. No verdict differs; the comment should name
  `Init`'s classification.
- **F4 (doc overclaims the 3f300611 corrections).** The "Read at" header says the 3f300611 re-read's discrepancies "were
  wording and citations, corrected here". Applied: signatures section, `bad-signet-blksig`, "commits it ()", core-vector
  evidence. Still as before, in rows of this set: `bad-blk-length` "No check of its own" (`:202`; D3), oversize entry
  "(`agg_lite.rs`, coinbase)" (`:47`; D4, the first guard is `main.rs:1988`), `bad-txns-vin-empty` enforcer `tx_check.cpp:15`
  (`:221`; B-D2), `missingorspent` blank cites "In-block order and single spend:." etc. (`:241`; B-D3), glue table
  "Batch signature verifier … `batch_ecdsa.rs`, `patches/libzync/0102`" (`:335`; C-D2). Outside this set, also
  unapplied: "no C++ unwinding" (`:128`; C-D5), `prover/methods/guest/build.rs` (`:137`, `:144`; C-D11), transaction
  parsing `transaction.h:216-254` (`:257`; C-D8), `tx_out_leaves` (`:260`; C-D9), "checked equal to Core's" (`:261`;
  C-D7), "Signet:." (`:322`; C-D10).
- **F5 (doc nit, new text).** `:33-34`: "63 rows, plus two limits outside them … of the BIP30 tree. 63 rows." The
  sentence repeats. The glue table (`:331-345`) has no line for `libzync/src/spk_chain.rs` or the split-run checks.

## Not checked here

As at 3f300611: that OpenVM's `env::verify` in the platform shim verifies the chunk and previous-state proofs (A0). The
soundness of `msm_ovm.rs`/`batch_ecdsa_ovm.rs` beyond the collect-line change. Nothing was built or run; the test
evidence named above (CI `blocks.sh`, rig split cases) was not re-run for this note.
