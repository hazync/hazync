# R4-3: the speculative chunk (zeroconf / txlog) against Core v28.0 for the block after the tip

Reviewer: independent, read-only. Tree: r4tree @ 566a9cbe. I compared against Core v28.0 at
`~/.cache/hz-libzync-base/bitcoin-core` (`git describe` = v28.0). I read the Core lines myself; none of this comes from memory.

## Verdict

For a tip at or above the mainnet OK floor (checkpoint 970,000), the speculative chunk applies every height- and
context-dependent transaction rule as Core v28 would for block tip+1. Script flags, IsFinalTx (height tip+1,
cutoff MTP(tip)), BIP68/BIP113, coinbase maturity, CLTV/CSV and per-transaction sigop cost/weight all come from
Core's own code. Core is given the right height and MTP, and the zeroconf guest pins both to the verified tip
journal. The zero hash and zero time cannot weaken anything:

- The zero hash is not an exception key, so the flags come out at full strength. Their only possible difference from
  Core is being stricter.
- The zero time is never read at or after CSV.

I found no high or medium issue. There are two low findings (a gap in what the reader's bound promises, and
pre-segwit witness acceptance below the OK floor) and three info notes. One of the info notes conflicts with the
brief: in a **txlog** image the core aggregate accepts speculative chunks in ordinary blocks **on purpose**. The
release images are not txlog images, and the code that accepts them is sound.

## Findings, ranked

### L-1 The reader's weight bound is about 600-800 WU looser than any minable block (Low, confidence high)
- `zapps/zeroconf/src/lib.rs:134,162-163` accepts `0..=4_000_000` for T's weight. The doc comment at lines 10-11 says
  OK means "within one block's weight and sigop-cost limits".
- Core v28 checks the **block**: `validation.cpp:4271` `GetBlockWeight(block) > MAX_BLOCK_WEIGHT`. The block also holds
  the 80-byte header, the tx-count varint and a coinbase, and none of those can be empty. At tip+1 ≥ 970,001:
  - The coinbase needs at least a 4-byte BIP34 scriptSig (`validation.cpp:4243-4249`) and at least one output.
  - The smallest coinbase is 64 bytes, so the overhead is 4·(80+1+64) = **580 WU**.
  - If T has a witness, the coinbase also needs the 38-byte commitment output and a 32-byte reserved value, because
    Core rejects witness data without a commitment (`validation.cpp:3986-3993`). That is about **768 WU**.
- Scenario: a nonstandard T with weight between 3,999,421 and 4,000,000 gets an OK zeroconf statement but can never be
  in any block. The reader does print "ABOVE Core's relay limits" for it, but the verdict is still OK.
- Sigops: the 80,000 bound is exact. A coinbase can carry 0 sigop cost, and Core rejects only `> MAX_BLOCK_SIGOPS_COST`
  (`validation.cpp:2656`). So there is nothing to fix there.
- Fix: bound weight at `MAX_BLOCK_WEIGHT - 580` (or `- 768` when the wtxid ≠ txid), or reword the claim.

### L-2 Below SegwitHeight, a witness-bearing T is accepted though Core's next block could not contain it (Low, confidence high; reachable only as DEMO)
- The zeroconf guest never checks the chunk height against CSV or segwit (`prover/zyncapps/methods/zeroconf/src/main.rs:129-130`).
- The chunk runs scripts with WITNESS always on (`script_flags.rs:58`; Core `validation.cpp:2373`, same retroactive
  base). But Core's ContextualCheckBlock rejects **any** tx with witness data in a block before segwit activation
  ("unexpected-witness", `validation.cpp:3986-3993`). That is a block-context rule, and the chunk does not model it.
- Scenario: a tip below 481,823 on mainnet. A T whose witness is non-empty on a non-witness input would fail
  VerifyScript (WITNESS_UNEXPECTED). The gap is a witness-program spend, which is anyone-can-spend before segwit:
  the chunk proves it "valid for the next block", and Core would refuse the block.
- Impact: the reader's OK verdict needs `tip_height >= checkpoint_height` (970,000 mainnet; signet 325,000, where
  segwit is at height 1). See `zapps/zeroconf/src/lib.rs:192-199` and `swiftsync-verify/src/lib.rs:37,53`. So this
  can only produce a DEMO statement.
- Fix: in the guest, require `c_height >= SEGWIT_HEIGHT` (or at least CSV, see I-1), so the statement is never minted
  for a context it does not model.

### I-1 Below CSV, the zero block time makes time-locked T fail closed (Info, confidence high)
- `agg_lite.rs:284`: `lock_time = if height >= csv { mtp } else { block_time }`. A speculative chunk below CSV gets
  block_time = 0 (`zeroconf main.rs:130` requires `c_time == 0`). Core uses the block's own time there
  (`validation.cpp:4231`).
- Effect: IsFinalTx with cutoff 0 refuses every time-locked, non-final T. That is a false refusal, never a false
  accept. Height-locked T is judged correctly.
- BIP68 is off below CSV, both here (`csv_active`, `core_tx_rules.cpp:135`) and in Core. So this is the one place the
  zero time is read at all, and it fails closed. DEMO-only, like L-2. The same height floor fixes it.

### I-2 In a txlog image the core aggregate accepts speculative chunks in ordinary blocks, by design (Info vs the brief; soundness: OK, confidence high)
- `agg_lite.rs:548-550`: with `cfg!(feature = "txlog")`, a chunk with zero hash and zero time is accepted in place of
  the real one when three things hold:
  - `w.height >= NET.csv_height`;
  - `block_script_flags(w.height, 0) == flags`, which excludes the two exception blocks;
  - c_height and c_mtp equal the block's.
- The brief says this path must not be reachable in ordinary core blocks. In a txlog image it is, intentionally
  (Phase A, txproofs §7; `Cargo.toml:116-119`).
- The release/canonical images do **not** enable txlog:
  - `HAZYNC_TXLOG` appears only in `prover/methods/build.rs:73`, the host, and `ROADMAP.md`;
  - it appears in no reproduce, release or engine script;
  - without the feature, `speculative` is constant false, so a zero-hash chunk fails the context check.
- Soundness, if txlog were enabled: everything a chunk computes depends on the hash and time only in these places:
  - flags (checked equal);
  - pre-CSV lock time (excluded by the height gate);
  - the committed header words.

  I checked every use of `block_hash` and `block_time` in `chunk_prove` (`main.rs:1906-1926`, `2124`) and in
  `ChunkCtx` (`agg_lite.rs:212-378`):
  - the batch-sig transcript seed does not include the hash (`batch_ecdsa.rs:174-187`);
  - the KeyTab salt is the aggregate's real hash.

  So a speculative chunk's journal body is exactly what a real chunk would commit, and the aggregate re-binds txids
  (Merkle), wtxids (commitment) and coins (log) as usual.
- Recommendation: if txlog ever ships, write down that this path exists. The brief's statement should then read "not
  reachable in release images".

### I-3 The exception blocks and the zero hash (Info, confidence high)
- The zero hash matches neither `script_flag_exceptions` key, in either implementation:
  - libzync builds: `core_block_rules.cpp:111-118` hands it to Core's own `GetBlockScriptFlags` (`validation.cpp:2361-2396`);
  - the Rust path: `script_flags.rs:59-60`.

  So the result is P2SH|WITNESS|TAPROOT plus the buried forks at tip+1. That is Core's result for every block except
  170,060 and 692,261. For those two, the speculative flags are **stricter**, so the only possible error is refusing a
  T Core would accept (and both heights are history). In a txlog aggregate, the flags-equality guard refuses
  speculative chunks at those two blocks.
- The hash is checked, not merely trusted: a prover who feeds `chunk_prove` an exception hash to drop TAPROOT commits
  that hash. Zeroconf requires zero (`main.rs:130`) and the aggregate requires the real hash (`agg_lite.rs:550`).

## Rule-by-rule (block tip+1, tip ≥ CSV)

| Rule | Hazync | Core v28 | Match |
|---|---|---|---|
| Script flags | `block_script_flags(tip+1, 0)` → Core GetBlockScriptFlags (`main.rs:125`, `1909`) | `validation.cpp:2361-2396`, `pindex->nHeight` | yes (zero hash = non-exception; stricter at most) |
| IsFinalTx | `IsFinalTx(tx, height, lock_cutoff)`, cutoff = MTP at ≥ CSV (`core_tx_rules.cpp:118`, `agg_lite.rs:284`) | `validation.cpp:4225-4237`, `pindexPrev->GetMedianTimePast()` | yes |
| BIP68 | Core SequenceLocks; `pprev` MTP = chunk mtp = MTP(tip); coin MTP from the leaf (`core_tx_rules.cpp:127-139`, `81-93`) | `tx_verify.cpp:74`, `validation.cpp:2643` | yes. Coin MTP = MTP of the creating block's prev: `tx_out_leaves_mv(..., mtp)` (`agg_lite.rs:262`, `479`) = Core's `GetAncestor(max(h-1,0))->GetMedianTimePast()` |
| BIP113 / CSV active | `height >= NET.csv_height` (pinned to Core, `main.rs:364`) | DeploymentActiveAfter / At | yes |
| Coinbase maturity | Core CheckTxInputs(height = tip+1) (`core_tx_rules.cpp:123`) | `tx_verify.cpp:179` with `pindex->nHeight` | yes |
| Coin height / coinbase flag / coin MTP | all inside the coin leaf (`verify_input.cpp:94-130`); zeroconf opens every leaf in the tip's coin log (`zeroconf main.rs:168-171`) | Core coin DB | yes (bound, not prover-chosen) |
| CLTV / CSV opcodes | in flags at buried heights; tx-local | same | yes |
| Witness (script) | VerifyScript with WITNESS | same | yes |
| Witness (block context) | not modelled | unexpected-witness before segwit | **no below segwit (L-2)**; above, a miner can always add the commitment |
| Sigop cost | Core GetTransactionSigOpCost(tx, view, flags) (`core_tx_rules.cpp:152`) | `validation.cpp:2653` | yes. Reader bound 80,000 exact |
| Weight | Core GetTransactionWeight; reader ≤ 4,000,000 | block weight ≤ 4,000,000 incl. header + coinbase | **loose by 580-768 WU (L-1)** |
| CheckTransaction (size, dups, values) | Core (`core_tx_rules.cpp:117`) | same | yes |
| Inputs from the same block | refused (flag bit1; and not in the tip's log) | n/a for a lone T | yes (refused, as documented) |

## Can a prover pick a different height or MTP?

No.

- **Height and MTP.** Zeroconf requires `c_height == j.height + 1` and `c_mtp == median(j.recent_times)`
  (`zeroconf main.rs:120-129`). `j` is verified under `core_id` and must pass `check_core_statement`, which requires:
  - KIND_CHAIN;
  - self_id == core_id;
  - the network bits;
  - no assumevalid (so scripts actually ran: an assumevalid image would compile `HAZYNC_NO_SCRIPTS`, `guest/build.rs:425`);
  - the coin log;
  - the genesis anchor.

  See `facts.rs:378-401`. `recent_times` is kept by the chain proof as the last ≤ 11 block times (`main.rs:2353-2355`).
  The zeroconf median (`sort`, `t[len/2]`) matches Core's GetMedianTimePast and the guest's `hz_median_time_past`
  (`verify_input.cpp:1071-1078`).
- **Flags.** The chunk's flags are a function of the committed (height, hash). Since the hash must be zero, the
  prover cannot choose them.
- **Records.** T's record must be a first run covering all inputs (`start == 0 && count == n_vin`, `main.rs:159-161`).
  So Core's full-transaction SequenceLocks branch runs (`core_tx_rules.cpp:138-139`), with one prevouts blob for fee,
  sigops and scripts.
- **Which tip.** Pinning the tip to the caller's chain is the reader's job (`expect_tip`; without it the verdict is
  at most DEMO, `lib.rs:187-199`).
- **Journal confusion.** I checked every mode a libzync image allows (4, 5, 8, 9, 10, 16-20, `main.rs:2429`). None
  can commit a journal that parses as KIND_CHUNK_LITE except `chunk_prove`. Mode 10's leading word is a Vec length,
  and it would need about 3.3·10⁹ cases to reach that value.

## What I could not verify

- `facts::coin_unspent` and the coin-log forest (that a leaf proven "unspent at the tip" really is live). I took this
  as given.
- That the C++ deserialiser (`cached_tx`) enforces Core's exact encoding: superfluous witness flag, trailing bytes.
  The rows above assume it is Core's `TX_WITH_WITNESS` reader, which is what the code calls.
- The engine (OpenVM) side of `env::verify` for the two receipts (the guest source still uses the `risc0_zkvm` API
  names), and the reader's key pinning.
- The host side (`prover/host/src/chunks.rs:818-862`). It is untrusted by design, so it does not affect soundness.
- I did not run anything. All findings come from reading the code.
