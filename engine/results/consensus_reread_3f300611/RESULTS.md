# CONSENSUS_RULES.md re-read at the release commit 3f300611 (v1.0.0-beta.1), 02.12.2026

`docs/libzync/CONSENSUS_RULES.md` was last read line by line on the RISC Zero guest (bf8e60764, 01.11.2026). This pass reads
every one of its 63 rows (plus the image checkpoint and the intro's claims) against the code the ENGINE builds at
3f300611. Read only, nothing built or run.

**What was read** (the trees the engine compiles, laid out without building):
- `rel` = the repo at 3f300611 (`git archive`). Every `path:line` below is in this tree unless marked `asm:`.
- `asm` = `engine/guest/assemble.sh` output: the product guest (`prover/methods/guest`, `libzync/src`, `coinbase-smt/src`)
  plus `engine/guest/edits.py`, `batch_ecdsa_ovm.rs`, `msm_ovm.rs`, `engine/guest/build.rs`, `engine/guest/Cargo.toml.in`.
  `edits.py` shifts `prover/methods/guest/src/main.rs` lines 101-2163 by +10 in `asm`; the cited lines are `rel`'s.
- `base` = `engine/guest/base.sh` output: Bitcoin Core v28.0 `110183746` + 0001 0002 0009 0010 libzync/0101 + engine
  core-0201/0202; libsecp256k1 v0.5.1 `642c885` PRISTINE + engine secp-0201/0202. `validation.cpp`, `pow.cpp`, `chain.h`,
  `coins.cpp`, `consensus/tx_verify.cpp`, `consensus/tx_check.cpp`, `consensus/merkle.cpp`, `signet.cpp`,
  `kernel/chainparams.cpp` are pristine v28.0 (`git diff --stat`), so Core line numbers are v28.0's.

## Summary

| | doc (3f300611) | re-read on the engine |
|---|---|---|
| rows | 63 | 63 (header and chain 8, block structure 12, `CheckTransaction` 9, coins and totals 13 = 42 reject reasons; 7 with no reject string; 3 signature; 11 soft-fork) |
| SAME | 59 | 59 |
| STRICTER | 3 (+ checkpoint, not in the 63) | 3 (`bad-txns-BIP30` coinbases, coinbase coins of 91,722/91,812, `bad-cb-amount`) + checkpoint (`main.rs:2374-2376`, mainnet 970,000 `…f29b5a07`, signet 325,000) |
| N-A | 1 | 1 (`time-timewarp-attack`: `enforce_BIP94` false on mainnet `chainparams.cpp:103` and signet `:464`) |
| WEAKER / NOT ENFORCED / NOT FOUND | 0 | 0 |

**The paper's counts hold:** 64 rules = 63 rows (42 + 7 + 3 + 11) + the checkpoint; 59 SAME, 4 STRICTER (3 + checkpoint),
1 N-A. The "45 rows name a rig case, 18 read only" split holds if `bad-txns-duplicate` ("read only, `txns_duplicate`")
counts as naming a case and transaction parsing ("read only. `tx_no_inputs` stops at the host's parser") does not;
19 rows' Tested column begins "read only". Every rig case the doc names exists in `rig.py` (97 `c_*` cases).

Every enforcing call was traced to the block's final assertion: a chunk result -> `all_valid` (`main.rs:2036-2037`),
committed (`main.rs:2105`); the aggregate requires it (`agg_lite.rs:544`), `block_valid` (`main.rs:2323`), `carry_ok`
(`main.rs:2325`), `assert!` at `main.rs:2347`. Release modes 4, 5, 17, 18, 19, 20 only (`main.rs:2431-2432`; no
`selftest` in the engine manifest). Not checked here: that OpenVM's `env::verify` in the platform shim really verifies
the chunk and previous-state proofs (every row's "reaches an assert" rests on it; it is A0, the zkVM, not a Core rule).

## Discrepancies (none changes a status)

**Substantive: the signature path is described as RISC Zero's.**
1. *Signatures section (3 rows), and the "Patches on consensus paths" paragraph.* The doc's contract is patch 0102's: hook
   returns 0 (no hint, valid bit 0, bad hint) -> libsecp verifies. The engine's secp-0201 adds `if (hz == 2) return 0;`
   (`base` `secp256k1/src/ecdsa_impl.h:220`, `schnorrsig/main_impl.h:259`, `extrakeys/main_impl.h:155`), and with no valid
   hint `engine/guest/batch_ecdsa_ovm.rs:69-77` checks the signature ITSELF (u1·G + u2·Q by `msm_ovm.rs` on OpenVM's curve
   chip, `accept_r`) and returns 1 (valid) or 2 (invalid). libsecp's own group equation runs only in collect mode or when a
   hinted R fails the hook's tests. SAME still holds by reading (the accept tests match libsecp's; inputs and outputs are
   asserted reduced), but the correctness now rests on `msm_ovm.rs`'s invariants (`msm_ovm.rs:13-26`), not libsecp. A wrong
   "invalid" from the direct check would matter too (`<sig> <pk> CHECKSIG NOT`). Names: `batch_ecdsa.rs` -> `batch_ecdsa_ovm.rs`
   + `msm_ovm.rs`; `0102` -> `secp-0201` (same call sites, different contract). "Each coprocessor point operation asserted
   canonical" is RISC Zero's form; the engine asserts at `batch_ecdsa_ovm.rs:71/76/80/83/89/135` and relies on the MSM
   invariants for the rest. The 128-bit weights claim holds (the transcript also hashes the count and every kind).
2. *`bad-signet-blksig`.* "The aggregate installs no batch hints, so the signature runs through libsecp's own path" is
   false on the engine: with no hints the hook takes the direct check above, so signet's block-solution signature is
   decided by `batch_ecdsa_ovm.rs`/`msm_ovm.rs`.
3. *Script rows (`mandatory-script-verify-flag-failed`, `block-validation-failed`).* The batched-path evidence the doc
   cites (c10e11, forged hints) is from a RISC Zero image; `engine/results/core_vectors` covers the plain path (mode 10).
   On the engine the batched/direct path is exercised by the rig's `sig_*`, `multisig_*`, `taproot_*` cases (Job 2,
   `engine/results/rig_core28`) and the host tests `engine/guest/msm-test`, `batch-test`; no forged-hint vector run on the
   engine is cited.

**Citations and wording** (each checked in `rel`/`base`):
4. `bad-blk-length` "no check of its own": there is an explicit 4,000,000-raw-byte guard logging `core-reject: bad-blk-length`
   (`main.rs:1981-1984` in the chunk, `agg_lite.rs:240-243`, coinbase `agg_lite.rs:470`/`904`). The rule itself still follows
   from the weight limit (the guard is looser than Core's condition).
5. The oversize entry ("`agg_lite.rs`, coinbase" refuses first): for non-coinbase transactions the first guard is
   `main.rs:1981` (chunk loop, before any Core code); `agg_lite.rs:240` is a second guard. `tx_check.cpp:19` holds the size
   condition, `:20` the reject.
6. `bad-txns-vin-empty` cites `tx_check.cpp:15`, but an input-less non-coinbase transaction is refused before
   `CheckTransaction`: `agg_lite.rs:288-296` (`k > 0`), `core_tx_rules.cpp:105` (`hz_tx_rules` -> -24), `agg_lite.rs:625`
   (`count == 0`). Same verdict.
7. Empty "()" citations: "commits it ()" -> `main.rs:2105`; `bad-cb-missing` -> `agg_lite.rs:509`; `unexpected-witness` ->
   `agg_lite.rs:598` (coinbase `:511`); missingorspent "in-block order and single spend" -> `agg_lite.rs:689-690`, "later
   height" -> `agg_lite.rs:280`, "this height but not created here" -> `agg_lite.rs:698-701`; signet chainparams "Signet:."
   -> `kernel/chainparams.cpp:455-460`; the signature table's "()" -> `batch_ecdsa_ovm.rs` lines above.
8. Five Core cites name the `if` line, not the reject string: `validation.cpp` 3925->3927, 3935->3937, 3962->3964,
   3975->3977, 3989->3991. `tx_verify.cpp:145` is inside `GetTransactionSigOpCost` (starts at 143). `transaction.h:216-254`
   -> 216-253, and the canonical CompactSize check is `serialize.h:341-365`. Mainnet chainparams `87-104` is loose (heights
   92-97, script-flag exceptions 88-91).
9. "Dead on mainnet and signet" cites only mainnet's lines (`chainparams.cpp:102/103`); signet's are `:463/:464`.
   (Regtest sets both true, `:542/:543`, so both branches run in a regtest image; the stand-in's `pprev = nullptr` stops the
   min-difficulty walk at the parent, unlike Core; testnet only, not built.)
10. `tx_out_leaves` is now `tx_out_leaves_mv` (`verify_input.cpp:355`).
11. Grandfathered 91,842/91,880: "hashes `main.rs` (checked equal to Core's)": no code compares `BIP30_OVERWRITE_A/B`
    (`main.rs:400-401`) or `libzync/src/net.rs:36-39` with Core's; `net.rs:2-4` says all its values are asserted against
    Core, not true for this list. The four hashes were compared by hand with `validation.cpp:6304`: equal.
12. Genesis row: for an engine proof the verifier step is `swiftsync-verify/src/lib.rs:1098-1103` (`genesis_anchor` at
    `:1177`), not host `main.rs`.
13. `bad-prevblk` "the previous state is a verified receipt" holds for the recursive step (`main.rs:2266`); a base step
    binds an anchor by `anchor_id` (`main.rs:2312`) for the verifier, and a handover is refused in the release engine (every
    LINEAGE empty, `main.rs:2270`; the `xver` stub panics, `edits.py` 1).
14. `REVIEWED_CATCHES` is in `prover/methods/guest/build_guards.rs:14-17`, shared; the engine's check is
    `engine/guest/build.rs:117-130` (the doc names `prover/methods/guest/build.rs`).
15. "The guest has no C++ unwinding": both builds compile Core with `-fexceptions` (`engine/guest/build.rs:57`), and
    `cshims.c:80-82` says `operator new`'s `bad_alloc` inside `EvalScript` IS caught by Core's `catch (...)`. The two
    statements disagree; not settled from source. Either way both catch sites end in rejecting the block, so no status moves.
16. `bad-txns-accumulated-fee-outofrange` has no flag or reason of its own: it is folded into `subsidy_ok`
    (`agg_lite.rs:891`).
17. Code comment, not the doc: `verify_input.cpp:670` says `check_pow` "mirrors CheckProofOfWorkImpl"; in the engine build
    it returns Core's `CheckProofOfWork` (`:682`) and the code after it is dead.

## Per-row tables

The three parts below were read in parallel; each has its own baseline notes and full evidence.

---

### Part A: Job 1 A: "Header and chain" + "Block structure" rows against the ENGINE guest at 3f300611 (v1.0.0-beta.1)

Trees: rel = repo at 3f300611; asm = engine guest as assemble.sh lays it out; base = Core v28.0 + engine patches.
`git -C base/bitcoin-core diff --stat` touches only crypto/sha256.cpp, hash.h, primitives/transaction.{h,cpp}, pubkey.cpp,
script/interpreter.cpp, serialize.h, so validation.cpp, pow.cpp, chain.h, tx_verify.cpp, tx_check.cpp, merkle.cpp,
signet.cpp and kernel/chainparams.cpp are pristine v28.0 (HEAD 1101837 = 110183746).

Common path, checked once:
- engine/guest/build.rs (identical to asm:prover/methods/guest/build.rs, `cmp`) compiles `pow.cpp`, `consensus/merkle.cpp`,
  `consensus/tx_check.cpp`, `chain.cpp`, `kernel/chainparams.cpp`, ... (tus, :49-53), `signet.cpp` only with feature
  `signet` (:93), `verify_input.cpp` + `core_tx_rules.cpp` (:95), and `core_block_rules.cpp` (:116). It lifts exactly the six
  functions (:107 GetNextWorkRequired from pow.cpp; :108-113 GetBlockSubsidy, CheckWitnessMalleation, GetBlockScriptFlags,
  ContextualCheckBlockHeader, ContextualCheckBlock from validation.cpp; panics "not found" otherwise, :103). It defines
  HAZYNC_AGG_LITE and HAZYNC_TX_ONCE (:67), so the AGG_LITE glue branches below are the compiled ones.
- Engine default features (Cargo.toml.in): libzync => agg-lite, tx-once, batch-ecdsa, agg-readslice, fast-commit; plus
  coinlog, utxohash, trie. So `agg_lite::validate_block_lite` is the aggregate path (main.rs:2318-2319) and
  `ChunkCtx::record` the chunk path (main.rs:2036).
- Effect: chunk per-tx result -> `ok=false` in `ChunkCtx::record` -> `all_valid=false` (main.rs:2036-2037) -> committed
  (`lite.commit`, main.rs:2105; agg_lite.rs:368-371) -> aggregate requires word == 1 (agg_lite.rs:544 `if r.u() != 1 { all_ok = false; }`)
  -> `block_valid` (main.rs:2323) -> `assert!(block_valid && prevhash_ok && carry_ok && retarget_ok && time_ok && smt_ok` (main.rs:2347).
  Release image modes restricted to 4|5|17|18|19|20 (main.rs:2433).
- edits.py: rel main.rs lines map to asm main.rs +10 in the chunk region (1981 -> 1991) and +9 in the aggregate (2324 -> 2333,
  2331 -> 2340, 2347 -> 2356). The only edits on these paths change how chunk journals are held (lent `&[&[u32]]` instead of
  `Vec<Vec<u32>>`, asm main.rs:2183-2196, asm agg_lite.rs:446); the words verified and decoded are the same. No rule logic edited.
  The ONE engine change that matters for these rows is batch_ecdsa.rs -> batch_ecdsa_ovm.rs (bad-signet-blksig, below).

| # | reject reason | Core site (doc) / v28.0 actual | engine enforcement (file:line @3f300611) | doc status | re-read status | matches doc? |
|---|---|---|---|---|---|---|
| 1 | `high-hash` | doc validation.cpp:3913, pow.cpp:137 / actual: 3913 (`"high-hash"`, in CheckBlockHeader), pow.cpp:137 `bool CheckProofOfWork(...)` | agg_lite.rs:824 `check_pow(w.header)` -> verify_input.cpp:673-682 (dSHA256 of 80 bytes; under HAZYNC_AGG_LITE `return CheckProofOfWork(hash, nBits, net_params())`, :682) -> `pow_ok` -> main.rs:2323/2347 | SAME | SAME | yes (stale code comment, see D7) |
| 2 | `bad-diffbits` | doc 4168, pow.cpp:13 / actual 4168, pow.cpp:13 (GetNextWorkRequired), pow.cpp:49 (CalculateNextWorkRequired) | main.rs:2331 `hz_header_rules_c(header, height, prev.prev_nbits, prev.prev_time, prev_mtp, prev.epoch_start)` -> verify_input.cpp:1059 -> core_block_rules.cpp:133-149 lifted ContextualCheckBlockHeader -> lifted GetNextWorkRequired; retarget via stand-in core_block_rules.cpp:87-89 -> `calc_next_bits` verify_input.cpp:1017-1025 -> Core CalculateNextWorkRequired (pow.cpp:49). First block = `GetAncestor` -> `m_first` (core_block_rules.cpp:58) = `epoch_start`, carried main.rs:2352. Result -> `retarget_ok` -> assert main.rs:2347 | SAME | SAME | yes (chainparams cite is mainnet only, D6) |
| 3 | `time-too-old` | doc 4184, chain.h:278 / actual 4184, chain.h:278 `GetMedianTimePast` | lifted ContextualCheckBlockHeader (same call, main.rs:2331); `prev_mtp` = main.rs:2313 `median_time_past(&prev.recent_times)` -> main.rs:1584-1586 -> verify_input.cpp:1071-1080 `hz_median_time_past` (real CBlockIndex chain, Core GetMedianTimePast); window main.rs:2353-2355 (push, keep last 11) -> `time_ok` -> main.rs:2347 | SAME | SAME | yes |
| 4 | `bad-version(0x%08x)` | doc 4204-4208 / actual: condition 4204-4206, string 4207 | lifted ContextualCheckBlockHeader (main.rs:2331); `DeploymentActiveAfter` stand-in core_block_rules.cpp:79-81 = Core's buried-deployment comparison on Core's height table | SAME | SAME | yes |
| 5 | `time-timewarp-attack` | doc 4188-4193 / actual 4188 (`if enforce_BIP94`), string 4193 | lifted, compiled; `enforce_BIP94 = false` mainnet chainparams.cpp:103, signet :464 (dead); regtest :543 `= true` (live in a `regtest` image, prev.m_time set at core_block_rules.cpp:141) | N-A | N-A | yes (signet line not cited, D6) |
| 6 | `prev-blk-not-found` | doc 4307 / actual 4307 (AcceptBlockHeader) | main.rs:2324 `prevhash_ok = w.header[4..36] == prev.tip_hash[..]` -> main.rs:2347 | SAME | SAME | yes |
| 7 | `bad-prevblk` | doc 4312 / actual 4312 (also 4353) | main.rs:2266 `env::verify(self_id, &prev_journal)` (is_base 0), 2294 self_id, 2309 height; is_base 2 refused (empty LINEAGE, main.rs:2270); is_base 1 = anchor, bound by `anchor_id = link_digest(&prev)` (main.rs:2312) | SAME | SAME | yes (nuance D8) |
| 8 | `bad-signet-blksig` | doc 4012-4013, signet.cpp:124 / actual 4012-4013, signet.cpp:124 `CheckSignetBlockSolution`; signet.cpp:57-66 ComputeModifiedMerkleRoot reads `GetHash()` only (:63) | agg_lite.rs:833-841 `#[cfg(feature = "signet")]` `hz_check_signet` -> verify_input.cpp:986-1012 (`#ifdef HAZYNC_SIGNET`, defined by engine build.rs:93 with signet.cpp) -> `all_ok=false` -> main.rs:2347. Placeholders seeded by `HzSetHashes` (HAZYNC_RAW_TXID, build.rs:67) | SAME | SAME | **no**: "the signature runs through libsecp's own path" is RISC Zero-only (D1) |
| 9 | `bad-txnmrklroot` | doc 3925 / actual: `if` at 3925, string 3927 | agg_lite.rs:826-828 `merkle_root(...)`; `merkle_ok = mroot[..] == w.header[36..68] && mutated == 0` -> verify_input.cpp:758-767 -> Core `ComputeMerkleRoot` merkle.cpp:45. Leaves: coinbase agg_lite.rs:509, then each tx at its first record :596 | SAME | SAME | yes (line = condition, D2) |
| 10 | `bad-txns-duplicate` | doc 3935 / actual: `if (mutated)` 3935, string 3937 | `mutated` in agg_lite.rs:828; plus `ids_distinct` agg_lite.rs:843-847 -> `bip30_ok=false` (:852) -> main.rs:2323 | SAME | SAME | yes (D2) |
| 11 | `bad-blk-length` | doc 4028-4029 / actual 4028-4029 | No Core-shaped check; follows from lifted weight limit (row 20). An explicit raw-size guard that logs `core-reject: bad-blk-length` exists: main.rs:1981-1984 (chunk, panic before any FFI), agg_lite.rs:240-243 (second guard), coinbase agg_lite.rs:470 (assert) and :904 | SAME | SAME | mostly: "no check of its own" understates the explicit 4,000,000-raw-byte guard (D3) |
| 12 | `bad-cb-missing` | doc 4033 / actual 4033 | agg_lite.rs:885-887 `is_coinbase_tx` (verify_input.cpp:807-818, Core `IsCoinBase`) -> `all_ok=false`; coinbase txid is merkle leaf 0 (agg_lite.rs:509) | SAME | SAME | yes; empty cite "()" (D5) |
| 13 | `bad-cb-multiple` | doc 4036 / actual 4036 | agg_lite.rs:267 in `ChunkCtx::record` (every run, before the `first` branch) -> main.rs:2036-2037 `all_valid=false` -> agg_lite.rs:544 -> main.rs:2347. Also hz_tx_rules returns -24 on a coinbase (core_tx_rules.cpp:105) | SAME | SAME | yes |
| 14 | `bad-blk-sigops` (legacy) | doc 4055-4056 / actual 4055-4056 | no own check; `sigops_ok = total_sigops <= MAX_BLOCK_SIGOPS_COST` agg_lite.rs:909; per-tx Core `GetTransactionSigOpCost` core_tx_rules.cpp:152 (summed agg_lite.rs:597), coinbase core_tx_rules.cpp:160 via agg_lite.rs:898; 80,000 pinned to Core main.rs:341/358 | SAME | SAME | yes |
| 15 | `bad-txns-nonfinal` (nLockTime) | doc 4228-4238, tx_verify.cpp:17 / actual: cutoff 4228-4233, loop 4235-4238, IsFinalTx tx_verify.cpp:17 | Core `IsFinalTx` core_tx_rules.cpp:118 (input-0 run) with cutoff agg_lite.rs:284 `if self.height >= NET.csv_height { self.mtp } else { self.block_time }`; chunk mtp/time bound to the aggregate's at agg_lite.rs:548-551; coinbase via lifted ContextualCheckBlock (agg_lite.rs:905, core_block_rules.cpp:173; prev.m_mtp = mtp :171) | SAME | SAME | yes |
| 16 | `bad-cb-height` | doc 4242-4248 / actual 4242-4248 | lifted ContextualCheckBlock, agg_lite.rs:905 -> verify_input.cpp:1063-1068 -> core_block_rules.cpp:153-175; `bip34_ok = context_ok` agg_lite.rs:908. BIP34Height mainnet chainparams.cpp:92 = 227931, signet :455 = 1 | SAME | SAME | yes |
| 17 | `unexpected-witness` | doc 3989 / actual: `if (tx->HasWitness())` 3989, string 3991 | lifted CheckWitnessMalleation; stand-in witness tx core_block_rules.cpp:160-165; `has_witness` coinbase agg_lite.rs:511, each tx agg_lite.rs:598 (first record's hw bit) | SAME | SAME | yes; empty cite "()" (D5) |
| 18 | `bad-witness-nonce-size` | doc 3962 / actual: condition 3962, string 3964 | lifted CheckWitnessMalleation on the real coinbase (core_block_rules.cpp:158) | SAME | SAME | yes (D2) |
| 19 | `bad-witness-merkle-match` | doc 3975 / actual: memcmp 3975, string 3977 | lifted CheckWitnessMalleation; `BlockWitnessMerkleRoot` -> `hz_witness_root` core_block_rules.cpp:94-101 (leaf 0 nulled, Core ComputeMerkleRoot) over wtxids (agg_lite.rs:512 zero leaf, :597 per tx); all runs' wtxids must agree agg_lite.rs:620 | SAME | SAME | yes (D2) |
| 20 | `bad-blk-weight` | doc 4271 / actual 4271 | lifted ContextualCheckBlock; `GetBlockWeight(block)` -> `g_weight` (int64) core_block_rules.cpp:102/168; total agg_lite.rs:597 (per-tx Core GetTransactionWeight core_tx_rules.cpp:151), coinbase :897 (`hz_weight_c`, verify_input.cpp:478), header+count :899-901 `4 * (80 + cs)`; `weight_ok = context_ok` :908 | SAME | SAME | yes |
| NS | not-SAME entry: `bad-txns-oversize` / `bad-blk-length` / `bad-blk-weight` (4,000,000-raw-byte guard) | doc tx_check.cpp:20, consensus/validation.h:149 / actual: tx_check.cpp:19 is the size condition, :20 the reject; validation.h:149 `static inline int32_t GetTransactionWeight` | coinbase: agg_lite.rs:470 `assert!(w.coinbase_tx.len() <= MAX_BLOCK_WEIGHT as usize` (before any parse of it, and before check_tx :880-884 / hz_weight_c :897); non-coinbase: main.rs:1981-1984 (chunk refuses `tx_len > 4,000,000` before reading the bytes, panic = no proof) and agg_lite.rs:240-243. OpenVM is rv32im too, so the 32-bit wrap argument still applies | SAME (was WEAKER) | SAME | mostly: the doc names only "agg_lite.rs, coinbase"; the non-coinbase guard is in main.rs chunk_prove (D4) |

#### Discrepancies

- **D1 (substantive, text): `bad-signet-blksig` says "The signature runs through libsecp's own path: the aggregate installs no
  batch hints (`install` is called only at `main.rs`)". True for the RISC Zero guest, not for the engine.** The engine compiles
  libsecp with `HAZYNC_BATCH_ECDSA` (engine/guest/build.rs:45, feature batch-ecdsa on by default) and secp-0201's hooks
  (`int hz = hazync_batch_defer(2, ...); if (hz == 1) return 1; if (hz == 2) return 0;` in ecdsa_impl.h; kinds 1, 3/4 for BIP340
  and the taproot tweak). `install` is still only called from the chunk (main.rs:1925) and self-tests (main.rs:2612-2614), so in
  the aggregate HINTS is empty, but batch_ecdsa_ovm.rs does NOT return 0 (libsecp) for an unhinted call as the product's
  batch_ecdsa.rs does (`return 0;`): it checks it directly on OpenVM's curve extension:
  batch_ecdsa_ovm.rs:72 `let rp = msm::msm(&[a.clone(), b.clone()], &[<P as CyclicGroup>::GENERATOR, q]);`, :73 identity -> 2,
  :77 `return if accept_r(...) { 1 } else { 2 };`. Only a Q with non-canonical coordinates falls back to libsecp (return 0).
  Key lifts also go through the unconditional sqrt hook `hz_fe_sqrt` (asm main.rs:2785-2794, build.rs:46). So BIP325's signature
  is checked by batch_ecdsa_ovm.rs + msm_ovm.rs, not libsecp's ecmult. Status SAME still holds if that direct check is right
  (same u1*G + u2*Q, R not identity, accept_r on x and parity), but the stated reason is wrong for the engine and the check rests
  on msm_ovm.rs / OpenVM's ecc extension. The "Patches on consensus paths" section (CR.md:322-330) does not mention the direct
  unhinted check either.
- **D2 (minor, cite style):** five Core cites point at the `if` line, not the reject string: bad-txnmrklroot 3925 (string 3927),
  bad-txns-duplicate 3935 (3937), bad-witness-nonce-size 3962 (3964), bad-witness-merkle-match 3975 (3977), unexpected-witness
  3989 (3991). The other rows cite the string line (e.g. 3913, 4168, 4184, 4271). The lines do hold the rule.
- **D3 (minor, wording): `bad-blk-length` "No check of its own".** There is an explicit guard that refuses a transaction over
  4,000,000 raw bytes and logs `core-reject: bad-blk-length`: main.rs:1981-1984 `if tx_len as i64 > MAX_BLOCK_WEIGHT { env::log("core-reject: bad-blk-length"); panic!(...) }`,
  agg_lite.rs:240-243, coinbase agg_lite.rs:470/904. It is looser than Core's condition (stripped x 4 > 4,000,000, and
  count x 4), so the Core rule itself still comes from the weight limit as the doc says.
- **D4 (minor, incomplete cite): not-SAME table, oversize row** says the guard is "(`agg_lite.rs`, coinbase)". The non-coinbase
  guard, which is the one that protects `tx_check.cpp`'s and `GetTransactionWeight`'s 32-bit arithmetic for every other
  transaction, is main.rs:1981-1984 (chunk_prove, before `read_bytes` and before verify_inputs_batch_once / hz_tx_rules), with
  agg_lite.rs:240 as a second guard. Also `tx_check.cpp:20` is the reject line; the multiplication is on :19.
- **D5 (doc defect): empty citations "()"** in `bad-cb-missing` ("Its txid is the first merkle leaf ()": agg_lite.rs:509) and
  `unexpected-witness` ("every transaction ()": agg_lite.rs:598; coinbase :511). Same in the intro ("commits it ()": main.rs:2105 /
  agg_lite.rs:368-371).
- **D6 (minor):** `bad-diffbits` and `time-timewarp-attack` say "dead on mainnet and signet" but cite only mainnet's lines
  (chainparams.cpp:102 `fPowAllowMinDifficultyBlocks = false`, :103 `enforce_BIP94 = false`). Signet's are :463 and :464.
  Regtest has `enforce_BIP94 = true` (:543) and `fPowAllowMinDifficultyBlocks = true` (:542), so both branches are live in a
  `regtest` engine image. Also: the min-difficulty walk in the lifted GetNextWorkRequired runs on a stand-in with
  `pprev = nullptr` (core_block_rules.cpp:54, never set), so it would stop at the parent rather than walk back as Core does.
  This only matters on a min-difficulty network (testnet3/4), which is not built; regtest blocks all sit at powLimit, so the
  result is the same there.
- **D7 (code comment, not the doc):** verify_input.cpp:670-671 says check_pow "mirrors Core's CheckProofOfWorkImpl (pow.cpp) with
  mainnet powLimit". In the engine build (HAZYNC_AGG_LITE, build.rs:67) it returns Core's own `CheckProofOfWork(hash, nBits, net_params())`
  at :682, and the code after the `#endif` is dead. v28.0 has no `CheckProofOfWorkImpl`. The doc row is correct.
- **D8 (nuance): `bad-prevblk` "the previous state is a verified receipt"** holds for the recursive step (is_base 0, main.rs:2266).
  A base step (is_base 1) takes `prev` unverified and binds it as `anchor_id = link_digest(&prev)` (main.rs:2312) for the
  verifier to check. A handover (is_base 2) is refused in the release engine: every `src/lineage/*.rs` has `LINEAGE = &[]`, so
  main.rs:2270 fires, and the engine's `xver` stub panics without `ovm-xver` (asm main.rs:37-41). Same as the product; not
  engine-specific.

Not checked here: whether OpenVM's `env::verify` (hz-platform shim) really verifies the chunk and previous-chain receipts. Every
row's "reaches an assert" relies on it (R4-1 area).

**Count (20 rows): re-read SAME 19, N-A 1 (`time-timewarp-attack`); STRICTER 0, WEAKER 0, NOT ENFORCED 0, NOT FOUND 0. All
statuses match the doc. One row's text (bad-signet-blksig) is RISC Zero-only. The rest are cite fixes.**

---

### Part B: job1_B: CheckTransaction + ConnectBlock/CheckTxInputs rows vs the ENGINE guest @ 3f300611 (v1.0.0-beta.1)

Trees: `rel` = repo @3f300611, `asm` = engine guest as assembled, `base` = Core v28.0 `110183746` + engine patches.
Repo paths below are in `rel` unless marked `asm:`. Read only, nothing built.

**Baseline checks**
- `git -C base/bitcoin-core diff --stat`: only `crypto/sha256.cpp`, `hash.h`, `primitives/transaction.{h,cpp}`, `pubkey.cpp`,
  `script/interpreter.cpp`, `serialize.h` differ. `validation.cpp`, `coins.cpp`, `consensus/tx_verify.cpp` and `consensus/tx_check.cpp` are pristine v28.0.
- asm vs rel: `verify_input.cpp`, `core_tx_rules.cpp`, `core_block_rules.cpp`, `coinbase-smt/src/*` are byte-identical. `agg_lite.rs` differs in one line
  (446: `journals: &[&[u32]]`, edits.py 9). In `main.rs` the edits are: xver stub (37), liftx_hint stub (99), `#[path="batch_ecdsa_ovm.rs"]` (100), lent journals
  (2163-2187, 2484-2521) and `env::finalize()` at the end of `main()`, plus `hz_fe_sqrt` and `openvm::init!()` at the end of the file.
  In `libzync/src/coinlog.rs` only the compression call changed (`zkvm_sha256_impl`, native layout). In `swiftsync.rs` only the x_for hashing changed. None of these touches the logic of these rows.
- Engine build (`engine/guest/build.rs`, the same file as `asm:.../build.rs`): compiles `consensus/tx_check.cpp` (line 52) and `core_tx_rules.cpp`
  (line 95, which `#include`s `consensus/tx_verify.cpp` at core_tx_rules.cpp:96). It defines `HAZYNC_AGG_LITE` and `HAZYNC_TX_ONCE` (line 67).
  It does not compile `validation.cpp` or `coins.cpp`; it only lifts 6 functions from them (lines 99-115). Default features (`Cargo.toml.in`): `libzync` turns on
  agg-lite, tx-once, swiftsync, batch-ecdsa, agg-readslice and fast-commit; with them come coinlog, utxohash and trie. So every `#[cfg(feature="agg-lite"/"trie"/"coinlog"/"libzync")]` path cited below is in the build;
  `selftest`, `txlog`, `signet` and `regtest` are off.
- How a result takes effect, re-traced. In the chunk, `ChunkCtx::record` returns `ok` (agg_lite.rs:230-363) and becomes `all_valid=false`
  (main.rs:2036-2037; script results also at 2032 and through `batch_ecdsa::finish()` at 2097). `lite.commit(all_valid, ..)` is at main.rs:2105.
  The aggregate reads `if r.u() != 1 { all_ok = false; }` (agg_lite.rs:544). `block_valid = r.all_ok && .. subsidy_ok && .. sigops_ok && .. bip30_ok`
  is at main.rs:2323, `carry_ok` (the coin-log roots equal the previous state's) at main.rs:2325, and `assert!(block_valid && prevhash_ok && carry_ok && ..)` at main.rs:2347.
  The intro's statement is TRUE for the engine. In agg-lite, `chunks_ok` (main.rs:2147) is unused; the check is agg_lite.rs:544.

#### Table

| # | reject reason | Core site (doc) / v28.0 actual | engine enforcement (file:line @3f300611) | doc status | re-read status | matches doc? |
|---|---|---|---|---|---|---|
| 1 | bad-txns-vin-empty | tx_check.cpp:15 / **15** ✓ | Non-coinbase: `CheckTransaction` at core_tx_rules.cpp:117, but an empty-vin tx never gets there. A run needs `k > 0` (agg_lite.rs:288, else `ok=false` at :294-296); `hz_tx_rules` returns -24 at core_tx_rules.cpp:105 (`start + k > vin.size()`); the aggregate refuses `count == 0` (agg_lite.rs:625). Coinbase: `check_tx` → CheckTransaction at verify_input.cpp:647, called from agg_lite.rs:881-887 (it is not a coinbase anyway: agg_lite.rs:885-887) | SAME | SAME (verdict) | yes, with a note: the refusing check is glue, not tx_check.cpp:15 (D2) |
| 2 | bad-txns-vout-empty | tx_check.cpp:17 / **17** ✓ | Core `CheckTransaction`, core_tx_rules.cpp:117 (run with input 0, from agg_lite.rs:289-293); coinbase verify_input.cpp:647 via agg_lite.rs:881-887 | SAME | SAME | yes |
| 3 | bad-txns-oversize | tx_check.cpp:20 / **19-20** (cond 19, string 20) ✓ | Core tx_check.cpp:19 via the same call sites. The 32-bit wrap is guarded first by main.rs:1981 (chunk loop, `tx_len > MAX_BLOCK_WEIGHT` → panic), again by agg_lite.rs:240 (record), and for the coinbase by agg_lite.rs:470 (assert) | SAME | SAME | yes; "agg_lite.rs refuses first" is imprecise: for non-coinbase txs main.rs:1981 is first (D1) |
| 4 | bad-txns-vout-negative | tx_check.cpp:28 / **28** ✓ | Core, core_tx_rules.cpp:117; coinbase verify_input.cpp:647 | SAME | SAME | yes |
| 5 | bad-txns-vout-toolarge | tx_check.cpp:30 / **30** ✓ | as #4 | SAME | SAME | yes |
| 6 | bad-txns-txouttotal-toolarge | tx_check.cpp:33 / **33** ✓ | as #4 | SAME | SAME | yes |
| 7 | bad-txns-inputs-duplicate | tx_check.cpp:44 / **44** ✓ | as #4. The run with input 0 has the whole tx, so all inputs are compared | SAME | SAME | yes |
| 8 | bad-cb-length | tx_check.cpp:50 / **50** ✓ | Core via `check_tx` verify_input.cpp:624-652 (CheckTransaction at :646), called agg_lite.rs:881-887 → `all_ok=false` (887) | SAME | SAME | yes |
| 9 | bad-txns-prevout-null | tx_check.cpp:56 / **56** ✓ | Core, core_tx_rules.cpp:117. (A tx with one input and a null prevout is a coinbase: hz_tx_rules -24 at :105, and agg_lite.rs:267 gives bad-cb-multiple) | SAME | SAME | yes |
| 10 | bad-txns-BIP30 (coinbase) † | validation.cpp:2505-2575 / **2505** (`fEnforceBIP30`), **2563-2565** (BIP34 skip), **2570-2575** (check, string 2575) ✓; comment **2522-2524** ✓; IsBIP30Repeat 6304 ✓ | `bip30::apply_block` coinbase-smt/src/bip30.rs:152-190: prior must be `None \| Some(REPEATABLE)` (line 170) → `DuplicateUnspentCoinbase` (174); the overwrite only at 91,842/91,880 (185-191). Called agg_lite.rs:873, gated by `ids_distinct/spends_ok/overwrite_ok` (agg_lite.rs:843-860). Tracked or not: agg_lite.rs:477-481 (root/repeat flag); a spend of an untracked coinbase never decrements (agg_lite.rs:639). Horizon `w.height >= REPEAT_HORIZON` agg_lite.rs:659 (bip30.rs:86 = 100,000,000). → `bip30_ok` main.rs:2323 → assert 2347 | STRICTER | STRICTER | yes (no skip window; untracked repeat refused even when SPENT; height ≥ 1e8 refused) |
| 11 | bad-txns-BIP30 (non-coinbase) † | same / ✓ | bip30.rs:196-201 (tracked tx: prior `None\|REPEATABLE`, else `DuplicateUnspentCoinbase`). Tracking derived in the chunk at agg_lite.rs:254 (all inputs' leaf flag bit 1), checked in the aggregate by `tr_all != tr_claim` (agg_lite.rs:588, 634, 657); list `tracked_new` agg_lite.rs:616, matched to the witness at :851-853. The flag is the leaf byte: coin_leaf verify_input.cpp:94-130 (byte = full `cb`), created leaves tx_out_leaves_mv verify_input.cpp:355-399 | SAME | SAME (by the doc's argument; Core skips BIP30 in 227,932..1,983,701 and the guest does not, which is the same difference as #10 and the doc relies on mainnet data for it) | yes |
| 12 | bad-txns-inputs-missingorspent † | tx_verify.cpp:168 / **167-168** ✓ | Earlier coin: `coinlog_forest::apply` libzync/src/coinlog_forest.rs:120-160 (`OldRoot` at :143; positions `Order` :124-125, `PastEnd` :127-128), called agg_lite.rs:751 against `w.root_prev`, which is tied to the previous state by `carry_ok` main.rs:2325. Trie: ttree.rs:341 (`Some(_) => Err(TErr::Missing)`, a marked coin already spent), :281/:347 (`ins` none → Missing). Same external coin twice: agg_lite.rs:697/709. In-block order / single spend: agg_lite.rs:689-690. Later height: agg_lite.rs:280. This height but not created here: agg_lite.rs:698-701. Stand-in `HaveInputs` core_tx_rules.cpp:58 | SAME † | SAME † | yes; doc citations are blank (D3) |
| 13 | bad-txns-premature-spend-of-coinbase † | tx_verify.cpp:180 / **179-180** ✓ | Core `CheckTxInputs` core_tx_rules.cpp:123 (run's coins `fCoinBase = cb&1`, :110). `ch ≤ height, cb ≤ 3` agg_lite.rs:280; aggregate `f > 7` agg_lite.rs:630; height/flag bound by the leaf (verify_input.cpp:94-130) | SAME † | SAME † | yes |
| 14 | bad-txns-inputvalues-outofrange † | tx_verify.cpp:187 / **186-187** ✓ | Core `CheckTxInputs` core_tx_rules.cpp:123 (every run sums all of `spent`; the values are bound across runs by the prevouts hash, agg_lite.rs:257 (hash) and :620 (runs agree)) | SAME † | SAME † | yes |
| 15 | bad-txns-in-belowout † | tx_verify.cpp:193 / **193** ✓ | as #14 | SAME † | SAME † | yes |
| 16 | bad-txns-fee-outofrange † | tx_verify.cpp:200 / **199-200** ✓ | as #14 | SAME † | SAME † | yes |
| 17 | bad-txns-accumulated-fee-outofrange † | validation.cpp:2632 / **2630-2632** ✓ | Rust: `total_fee.saturating_add(fee)` agg_lite.rs:599; `(0..=MAX_MONEY).contains(&total_fee)` in `money_ok` agg_lite.rs:891 → `subsidy_ok` :895 → main.rs:2323/2347 | SAME † | SAME † | yes; it shows up as `subsidy=false`, not as its own flag |
| 18 | bad-txns-nonfinal (BIP68) † | validation.cpp:2645, tx_verify.cpp:39-108 / call **2643**, string **2645**; CalculateSequenceLocks **39**, SequenceLocks **107-110** ✓; transaction.h:308 `const uint32_t version;` ✓ (patched tree also 308) | Core `SequenceLocks` core_tx_rules.cpp:139 (whole tx) / :141-146 (split: `part` with only the run's nSequence, the rest default SEQUENCE_FINAL); flags core_tx_rules.cpp:135; height gate agg_lite.rs:291 (`height >= NET.csv_height`); `GetAncestor` stand-in core_tx_rules.cpp:81-93 (key `max(ch-1,0)`, MTP from the leaf, conflict → abort :88); in-block coins get leaf MTP = this block's parent MTP (agg_lite.rs:255, `self.mtp`) | SAME † | SAME † | yes |
| 19 | bad-blk-sigops (cost) † | validation.cpp:2656, tx_verify.cpp:145 / string **2656** ✓; GetTransactionSigOpCost begins **143**, 145 = legacy×4 line | Core `GetTransactionSigOpCost` core_tx_rules.cpp:152 (input-0 run) and coinbase core_tx_rules.cpp:158-161; sum agg_lite.rs:601 + :898; limit `sigops_ok` agg_lite.rs:909 → main.rs:2323 | SAME † | SAME † | yes (the cite at 145 is fine; the function starts at 143) |
| 20 | bad-cb-amount † | validation.cpp:2689-2692 / **2689-2692** ✓ | `money_ok`/`subsidy_ok` agg_lite.rs:890-895; `block_subsidy` verify_input.cpp:1100-1103 → `hz_block_subsidy` core_block_rules.cpp:109 (lifted GetBlockSubsidy); `coinbase_value` verify_input.cpp:770-800 (saturating). Extra: `subsidy + total_fee ≤ MAX_MONEY`, `coinbase_val ≥ 0` (agg_lite.rs:891-894) | STRICTER | STRICTER (unreachable) | yes |
| 21 | mandatory-script-verify-flag-failed † | validation.cpp:2208 / **2208** ✓ | `VerifyScript` in `verify_inputs_batch_once` verify_input.cpp:1191, VerifyScript at :1266 (`out_results`); main.rs:2012-2032; `results[j] != 1 → ok=false` agg_lite.rs:334; deferred signatures `batch_ecdsa::finish()` main.rs:2097 → **asm: batch_ecdsa_ovm.rs:97** (ENGINE code, replaces batch_ecdsa.rs) | SAME † | SAME † (path traced; soundness of batch_ecdsa_ovm/msm_ovm not re-audited here) | yes, but the evidence the doc cites for the batch path is RISC Zero's (D5) |
| 22 | block-validation-failed † | validation.cpp:2697 / **2697** ✓ | as #21 | SAME † | SAME † | as #21 |

Not-SAME table, my entries:
- **BIP30 non-coinbase (SAME †)**: confirmed (#11).
- **BIP30 coinbase (STRICTER †)**: confirmed (#10). The untracked repeat is refused even when spent because untracked coinbase spends are never decremented (agg_lite.rs:635-639).
  The guest also never writes `SPENT` (bip30.rs:76-82 is reachable only for tracked spends). Height ≥ 100,000,000 is refused at agg_lite.rs:659.
- **bad-cb-amount (STRICTER †)**: confirmed (#20), agg_lite.rs:891-894.
- **† claim** ("spend opens an unspent leaf against current roots; trie update marks spent; missing/spent → Missing"): TRUE for the engine. Each external spend goes through
  `coinlog_forest::apply` at its named position against `w.root_prev.roots` (agg_lite.rs:742-757), and those roots must equal the previous ChainState's (`carry_ok` main.rs:2325, asserted at 2347).
  A spent leaf is replaced by `spent_w(leaf, spender)` (coinlog_forest.rs:74/83), so a second spend fails `OldRoot`. The trie receipt must start at the chain's trie root and apply this list's digest
  (agg_lite.rs:805-816, receipt verified main.rs:2242-2264). A marked coin that is absent or spent → `TErr::Missing` (ttree.rs:97, 341). A missing-trie receipt is refused (agg_lite.rs:807-808).
  A collect run (`swiftsync::collecting()`) applies neither, but it exits with `COLLECT_EXIT` before committing (main.rs:2364-2367 (`env::exit(lz_wire::COLLECT_EXIT)`)). The engine's coinlog.rs change is only the SHA compression call.

#### Discrepancies

- **D1 (wording, oversize)**: the doc says "On rv32 this `size_t` product would wrap at 2^30 bytes; `agg_lite.rs` refuses first". For non-coinbase txs the first guard
  is `main.rs:1981` (`if tx_len as i64 > MAX_BLOCK_WEIGHT { ... panic!("chunk: a transaction larger than a block") }`), before Core's code runs. `agg_lite.rs:240` is a second
  guard (`if raw_tx.len() > MAX_BLOCK_WEIGHT as usize`), and `agg_lite.rs:470` is the coinbase guard. Same effect, imprecise location.
- **D2 (vin-empty, enforcement site)**: the row says "**Core** tx_check.cpp:15". In the engine a non-coinbase transaction with no inputs is refused before CheckTransaction runs:
  `record` needs `k > 0` (`if ok && k > 0 {..} else { ok = false; }`, agg_lite.rs:288-296); `hz_tx_rules` returns -24 at core_tx_rules.cpp:105 (`uint64_t{start} + k > tx.vin.size()`);
  and the aggregate refuses `count == 0` (agg_lite.rs:625). Same verdict, and the doc already says the host parser stops the rig case. Only the stated enforcer is wrong.
- **D3 (blank citations)**: the missingorspent row has empty references: "In-block order and single spend:." "Coin claiming a later height:." "Coin claiming this height that this block does not
  create:." The intro has "commits it ()". Fill them in: agg_lite.rs:689-690; agg_lite.rs:280; agg_lite.rs:698-701; main.rs:2105 (`lite.commit(all_valid, &block_hash)`).
  (The doc's policy is "files of this repository are named without line numbers", but these spots lost even the file name.)
- **D4 (doc baseline)**: the doc's "Read at" header says the rules hold for the engine "unchanged". For these 22 rows that is TRUE: the logic files are byte-identical
  (core_tx_rules.cpp, verify_input.cpp, coinbase-smt) or changed only in hashing/plumbing (coinlog.rs, the agg_lite signature, main.rs journal lending).
  `validate_block_lite`'s body is unchanged.
- **D5 (script rows, evidence is RISC Zero's)**: on the engine, the signature checks that mandatory-script / block-validation-failed depend on run through ENGINE-only code:
  `batch_ecdsa_ovm.rs` + `msm_ovm.rs` (main.rs `#[path = "batch_ecdsa_ovm.rs"]`) and libsecp `secp-0201` (`HAZYNC_BATCH_ECDSA`, `HAZYNC_LIFTX_OVM`, build.rs:44-46).
  The doc's batched-path evidence ("c10e11 … forged hints … no case Core rejects passes") is a RISC Zero image result. engine/results/core_vectors/RESULTS.md says its 21,987-case
  engine comparison ran "through guest mode 10 (plain libsecp path)", on keys from 25-26.11, not on the 3f300611 image. So for the engine, the batched signature path these two rows rely on is not covered by
  the evidence the doc cites. Status stays SAME by reading the call path. I did not audit the soundness of batch_ecdsa_ovm.rs (out of scope).
- **D6 (minor, accumulated-fee)**: the guest folds it into `subsidy_ok` (agg_lite.rs:891-895). There is no separate flag or log reason, so a rig that wants Core's string would see `subsidy=false`. The verdict is SAME.
- Every Core v28.0 file:line cited in these rows is correct. Some cite the reject-string line where the condition is one line above (tx_verify.cpp 167/168, 179/180, 186/187, 199/200; tx_check.cpp 19/20) — acceptable.
  `tx_verify.cpp:145` is inside `GetTransactionSigOpCost` (it starts at 143). No moved or renamed function was found. The glue names `hz_tx_rules`, `check_tx`, `coinbase_value`, `block_subsidy`,
  `verify_inputs_batch_once` and `is_coinbase_tx` all exist with these roles at 3f300611.

**Count (22 rows):** SAME 20 (9 CheckTransaction + 11 coin/total rows, 11 of them †) · STRICTER 2 (BIP30 coinbase, bad-cb-amount) · WEAKER 0 · NOT ENFORCED 0 · NOT FOUND 0.

---

### Part C: job1_C: CONSENSUS_RULES.md rows checked against the ENGINE guest at 3f300611 (v1.0.0-beta.1)

This was a read-only audit. Nothing was built.

**Paths.** Repo paths are in `rel` at 3f300611. Guest `main.rs` lines are REL lines. In the assembled guest
(`asm`), rel lines 38-99 sit at +4, and rel lines 101-2163 (everything cited below) sit at +10 because of edits.py.
`agg_lite.rs`, `verify_input.cpp`, `core_tx_rules.cpp`, `core_block_rules.cpp`, `checkpoint.rs`, `coinbase-smt` and
`libzync/src/net.rs` are byte-identical between rel and asm. The one exception is `agg_lite.rs:446`, which edits.py
changes (journals as `&[&[u32]]`).

**Builds.** Core paths are in `base/bitcoin-core/src`: v28.0 `110183746`. Its `git status` shows only `crypto/sha256.cpp`,
`hash.h`, `primitives/transaction.{h,cpp}`, `pubkey.cpp`, `script/interpreter.cpp` and `serialize.h` modified, and
`validation.cpp`, `chainparams.cpp` and `deploymentstatus.h` pristine. libsecp is in `base/secp256k1/src`: v0.5.1
`642c885` plus secp-0201 and secp-0202, with ecdsa_impl.h, group_impl.h, hash_impl.h, extrakeys and schnorrsig modified.

**Features.** The engine guest is compiled with these features: default `libzync` gives agg-lite, batch-ecdsa, tx-once,
swiftsync and fast-commit, plus coinlog, utxohash and trie. No selftest, no txlog, no liftx-hint/bigint2/field-bigint2/
scalar-inv-accel (`engine/guest/Cargo.toml.in:19-41`). `HAZYNC_BATCH_ECDSA`, `HAZYNC_LIFTX_OVM` and `HAZYNC_SHA_OVM` are
defined (`engine/guest/build.rs:44-46`).

#### Rows

| # | rule | Core site (doc) / v28.0 actual | engine enforcement (file:line @3f300611) | doc status | re-read status | matches doc? |
|---|---|---|---|---|---|---|
| 1 | Transaction parsing | doc `transaction.h:216-254`. Actual: `UnserializeTransaction` `primitives/transaction.h:215-253` (signature 216, `nLockTime` 252, `}` 253). "Superfluous witness record" at 242, "Unknown transaction optional data" at 247. Canonical CompactSize is NOT in transaction.h: `serialize.h:341-365` (`ReadCompactSize`, "non-canonical" at 353/359/365; pristine 349/355/361) | Glue `cached_tx` `prover/methods/guest/verify_input.cpp:223-238` (`r >> TX_WITH_WITNESS(mtx)` at 229). `MiniReader` traps on overrun (`verify_input.cpp:36-51`, `__builtin_trap` 45/49). No catch on that path, so a throw ends the guest. Every engine call site goes through `cached_tx` (`#error` at :457 otherwise). Compiled: engine `build.rs:95` | SAME | SAME | yes, with nits: the range is 216-253, and the CompactSize rule lives in serialize.h. Tag "Core patched" is loose: serialize.h 0001 adds only `Serialize(int)` overloads, and `UnserializeTransaction` is unpatched (0101's transaction.h hunks start at line 311) |
| 2 | Block height | "From the block index" | `main.rs:2309` `assert!(w.height == prev.height + 1, "aggregate: …")` in `aggregate()` (mode 5). Chunks are tied to it by `c_height != w.height` → `all_ok=false` (`agg_lite.rs:547-552`) | SAME | SAME | yes |
| 3 | Genesis and its coinbase | doc `validation.cpp:2451`: OK. The genesis skip is 2449-2455; the `if` is at 2451 | Guest: base step commits `anchor_id = link_digest(&prev)` at `main.rs:2312` (is_base==1). Verifier for an ENGINE proof: `swiftsync-verify/src/lib.rs:1098-1103` (§5 step 3, `cs.anchor_id == genesis_anchor_hex`), `genesis_anchor` `lib.rs:1177` (`recent_times: vec![genesis_time]`). Engine `engine/verify-core` is "a library for swiftsync-verify" (`verify-core/src/lib.rs:2`). RISC Zero host path still exists: `prover/host/src/main.rs:671` `genesis_anchor`, `lz.rs:171-184` | SAME | SAME | partly: the doc names "host `main.rs`" as the verifier. For the engine the reader is swiftsync-verify (pinned `genesis_anchor_hex`, `lib.rs:80/97`) |
| 4 | Unspendable outputs never become coins | doc `coins.cpp:72`: OK (`AddCoin`: `if (coin.out.scriptPubKey.IsUnspendable()) return;`) | Glue `tx_out_leaves_mv` `verify_input.cpp:355-373` (`if (o.scriptPubKey.IsUnspendable()) continue;` at 373). Called from `agg_lite.rs:255` (each tx) and `agg_lite.rs:482` (coinbase). `tx_out_leaves` (:350) is a wrapper used only on the old non-agg-lite path (`main.rs:792`) | SAME | SAME | yes; the glue name is now `tx_out_leaves_mv` |
| 5 | Grandfathered coinbases 91,842 / 91,880 | doc `validation.cpp:6304`: OK (`IsBIP30Repeat` 6304-6308; used at 2505) | `agg_lite.rs:455` `is_bip30_block = block_hash == BIP30_OVERWRITE_A \|\| …_B`. `agg_lite.rs:855` `overwrite_ok = w.smt.smt_overwrite.is_some() == is_bip30_block` → `bip30_ok`. `coinbase-smt/src/bip30.rs` `apply_block` (overwrite branch ~179). Hashes `main.rs:400-401`. Result: `agg_lite.rs:910` → `main.rs:2323/2347` assert | SAME | SAME | mostly: "hashes main.rs (checked equal to Core's)". No code checks them. `assert_core_constants` (`main.rs:353-383`) does not cover them. I checked by hand that the bytes are Core's hashes reversed, and they are |
| 6 | Spending the coinbase coins of 91,722 / 91,812 | doc `validation.cpp:6310`: OK (`IsBIP30Unspendable` 6310-6314). The only caller is `index/coinstatsindex.cpp:153`. Confirmed: rpc/blockchain uses only IsBIP30Repeat | `agg_lite.rs:487` `if !NET.is_bip30_unspendable(w.height, &block_hash)`: those coinbase outputs are never pushed to `output_leaves`, so the coin log never holds them. Keyed on height+hash: `libzync/src/net.rs:118-119`; list `net.rs:36-39` (mainnet), `[]` for signet `net.rs:56` | STRICTER | STRICTER | yes. The net.rs list is not asserted against Core either; by hand it equals the strings in validation.cpp:6312-6313 |
| 7 | 64-byte transactions | doc `validation.cpp:4109`: OK. `IsBlockMutated` 4109-4138; the 64-byte test (4117-4125) applies only when `vtx[0]` is not a coinbase. Sole caller `net_processing.cpp:5048` | None. A grep for `== 64` / 64-byte in agg_lite.rs, main.rs, verify_input.cpp, core_tx_rules.cpp and core_block_rules.cpp finds no size-64 rejection (only a comment at verify_input.cpp:59 on leaf tagging) | SAME | SAME | yes |
| 8 | ECDSA | libsecp `ecdsa_impl.h` `secp256k1_ecdsa_sig_verify`: r,s ≠ 0 at :213-215. Low-S `secp256k1.c:473`. Hook at `ecdsa_impl.h:216-222` (secp-0201) | Hook kind 2 `(e, s, Q, r)`: `if (hz == 1) return 1; if (hz == 2) return 0;` (`ecdsa_impl.h:220`). `batch_ecdsa_ovm.rs:50-95`: u1=e/s, u2=r/s via `div_unsafe` (:58). Hinted: R canonical `Fq::from_le_bytes` (:80), non-identity on-curve `from_xy_nonidentity` (:83), `accept_r` kind 0 `Fr::reduce_le_bytes(x)==r` (:42, :84), joins the batch (:93). NO valid hint: a DIRECT check `msm(u1·G+u2·Q)` (:69-77): identity → 2, else accept_r → 1/2. Batch eq `finish()` (:97-139). `main.rs:2097-2099` `if !batch_ecdsa::finish() { all_valid = false; }` before `lite.commit` `main.rs:2105`. Aggregate requires all_valid `agg_lite.rs:544` | SAME | SAME | no (description). The doc's mechanism is RISC Zero's (0102 + batch_ecdsa.rs). In the engine a missing or valid-bit-0 hint does NOT go to libsecp: batch_ecdsa_ovm checks it directly on OpenVM's curve and returns 1/2, and 2 makes libsecp return 0 without its own ecmult. libsecp decides only when the hook returns 0 (collect mode, or a hinted R that fails the tests). See D1. Verdicts still match libsecp on my read: identity rejected, `x mod n == r` with x<p<2n |
| 9 | BIP340 Schnorr | libsecp `schnorrsig/main_impl.h`: `rx` limit :236, s overflow :240-243, pk load :245, e :250. Hook :255-261 after `scalar_negate(&e)` | Hook kind 1 `(s, -e, P, r_x)` at `schnorrsig/main_impl.h:259`. `accept_r` kind 1 `xb == r && y even` (`batch_ecdsa_ovm.rs:43`). Same hinted / direct split as row 8 | SAME | SAME | no (description, as row 8; the check itself matches) |
| 10 | BIP341 tweak | libsecp `extrakeys/main_impl.h` `xonly_pubkey_tweak_add_check`: hook :146-157; libsecp tail :158-167 | The hook runs only if `!hz_overflow && fe_set_b32_limit(qx) && parity ∈ {0,1}` (`extrakeys/main_impl.h:150`), else libsecp. That matches the doc's "t ≥ n, x ≥ p or bad parity skip the hook", but the hunk is in secp-0201, not 0102. Kind 3/4 `(t, 1, P, qx)`. `accept_r` kind 3/4 (`batch_ecdsa_ovm.rs:44`). Direct path: P+tG = O → 2 → reject (libsecp's helper also fails) | SAME | SAME | no (cites `0102`; engine is secp-0201; same skip conditions; hook may return 2 → 0) |
| 11 | BIP16 P2SH | `GetBlockScriptFlags` `validation.cpp:2361-2400`: base flags :2373, exception lookup :2374-2377. BIP16 exception hash `chainparams.cpp:88-89` (`…ac4f9c22` → NONE) | Lifted by `engine/guest/build.rs:110`, compiled in `core_block_rules.cpp:105` include. `hz_block_flags` `core_block_rules.cpp:111-118` → `hz_block_flags_c` `verify_input.cpp:1052` → `block_script_flags` `main.rs:125-127`. Chunk: `main.rs:1909` → VerifyScript via `verify_inputs_batch_once` (`main.rs:2010`, `verify_input.cpp:1191`). Aggregate: `agg_lite.rs:452` | SAME | SAME | yes |
| 12 | BIP141/143 script rules | as row 11 (`SCRIPT_VERIFY_WITNESS` in base flags; NONE at the 170,060 hash) | as row 11 | SAME | SAME | yes |
| 13 | BIP341/342 Taproot | as row 11. Taproot exception `chainparams.cpp:90-91` (`…e1e395ad` → P2SH\|WITNESS). `min_activation_height` 709632 at `chainparams.cpp:116`, not read by GetBlockScriptFlags (confirmed) | as row 11 | SAME | SAME | yes |
| 14 | BIP34 | `BIP34Height` `chainparams.cpp:92` (227931); signet `:455` (1). Uses: `validation.cpp:4204` (bad-version <2), `:4243` (bad-cb-height) | Lifted `ContextualCheckBlockHeader` via `hz_header_rules` `core_block_rules.cpp:133-149`, called at `main.rs:2331`. Lifted `ContextualCheckBlock` via `hz_block_rules` `core_block_rules.cpp:153-175`, called at `agg_lite.rs:905`. Rust gate `BIP34_HEIGHT` `main.rs:398` (= `NET.bip34_height`), used `agg_lite.rs:479` (tracked-coinbase rule), pinned `main.rs:359` | SAME | SAME | yes |
| 15 | BIP66 DERSIG | `BIP66Height` `chainparams.cpp:94` (363725); flag `validation.cpp:2380`; version `:4205` | as rows 11 + 14; pinned `main.rs:362,371` | SAME | SAME | yes |
| 16 | BIP65 CLTV | `BIP65Height` `chainparams.cpp:93` (388381); flag `:2385`; version `:4206` | as rows 11 + 14; pinned `main.rs:363,372` | SAME | SAME | yes |
| 17 | BIP112 CSV | `CSVHeight` `chainparams.cpp:95` (419328); flag `validation.cpp:2390` | as row 11; pinned `main.rs:364,373` | SAME | SAME | yes |
| 18 | BIP68 sequence locks | `CSVHeight`. Core gate: `validation.cpp:2583` `DeploymentActiveAt(*pindex, CSV)`, i.e. height ≥ CSVHeight | `SequenceLocks` `core_tx_rules.cpp:135-146` (`lock_flags = csv_active ? LOCKTIME_VERIFY_SEQUENCE : 0`). Rust gate `(self.height >= NET.csv_height)` `agg_lite.rs:291` → `hz_tx_rules_c` (`verify_input.cpp:467`) | SAME | SAME | yes |
| 19 | BIP113 MTP cutoff | Core `validation.cpp:4226` `DeploymentActiveAfter(pindexPrev, CSV)`, i.e. height ≥ CSVHeight | `agg_lite.rs:284` `lock_time = if self.height >= NET.csv_height { self.mtp } else { self.block_time }` → `IsFinalTx` `core_tx_rules.cpp:118`. Coinbase: lifted ContextualCheckBlock (`agg_lite.rs:905`) | SAME | SAME | yes |
| 20 | BIP141 commitment | `SegwitHeight` `chainparams.cpp:96` (481824). `validation.cpp:4260` `CheckWitnessMalleation(block, DeploymentActiveAfter(…SEGWIT))` | Lifted `CheckWitnessMalleation` + `ContextualCheckBlock` (`engine/guest/build.rs:109-111`), `hz_block_rules` `core_block_rules.cpp:153-175`, witness root stand-in `core_block_rules.cpp:93-99`; called `agg_lite.rs:905`, result `agg_lite.rs:908-910` | SAME | SAME | yes |
| 21 | BIP147 NULLDUMMY | `SegwitHeight`; flag `validation.cpp:2395` | as row 11; pinned `main.rs:365,374,377` | SAME | SAME | yes |

#### Soft-fork preamble claims

| claim | finding |
|---|---|
| Buried heights use `>=` (`deploymentstatus.h`) | yes: `deploymentstatus.h:14-18` (After) and `:27-31` (At). The guest's stand-ins are the same comparisons, `core_block_rules.cpp:76-81` |
| Flags from lifted `GetBlockScriptFlags` (`validation.cpp:2361`) via `hz_block_flags` | yes: 2361 is exact; lifted at `engine/guest/build.rs:110`; `core_block_rules.cpp:111-118`; `main.rs:125-127` (`#[cfg(feature="libzync")]`) |
| `script_flags.rs` decides nothing in a libzync image | yes: `use script_flags::block_script_flags` only `#[cfg(not(feature="libzync"))]` (`main.rs:121-122`). In libzync builds `sf::` constants appear only in `assert_core_constants` |
| `BIP34_HEIGHT` gate in main.rs, used in agg_lite.rs | yes: `main.rs:398`, `agg_lite.rs:479` |
| `NET.csv_height` in agg_lite.rs | yes: `agg_lite.rs:284`, `:291` (and `:549` only under the non-release `txlog` feature) |
| `assert_core_constants` pins them | yes: `main.rs:353-383`, called at `main.rs:2417` (every mode). It pins BIP34, NET powLimit/BIP66/BIP65/CSV/segwit/genesis, and the sf heights and flags |
| `chainparams.cpp:87-104` heights 227,931/363,725/388,381/419,328/481,824 | values yes. Lines: exceptions 88-91, heights 92-97. 87 is `nSubsidyHalvingInterval` and 104 is `fPowNoRetargeting`, so the range is loose but contains them. **Signet citation is empty** ("Signet:."): it is `chainparams.cpp:455-460` (all 1) |
| Exception blocks 170,060 / 692,261 | Hashes at `chainparams.cpp:89` / `:91`. Heights are not in source; the doc's mainnet control is the evidence |

#### Extras

| item | finding | matches doc? |
|---|---|---|
| Checkpoint (STRICTER, not counted) | `checkpoint.rs:8-13`: mainnet `(970_000, …0x07,0x5a,0x9b,0xf2…)`. That is the display hash `…f29b5a07` reversed; I checked the bytes. Signet `(325_000, …)`, regtest `None`. `mod checkpoint` is under `#[cfg(feature="libzync")]` (`main.rs:69-70`). Enforced at `main.rs:2374-2376`: `assert!(height != h \|\| r.tip_hash == x, "aggregate: block {height} is not this image's checkpoint")`, in `aggregate()` before `env::commit` | yes |
| "Where Core catches an exception" | Catch sites in base Core: `script/interpreter.cpp:1254` `catch (...)`, `signet.cpp:105` `} catch (const std::exception&) {`. `REVIEWED_CATCHES` is NOT in engine build.rs. It is in `prover/methods/guest/build_guards.rs:14-17`, `include!`d by `engine/guest/build.rs:8`. The engine check is `engine/guest/build.rs:117-130`. Its roots are every Core TU in `tus` plus `signet.cpp`, always, even on mainnet, plus the 3 glue files; include dirs are shim first. Equivalent guard | yes in substance. The doc names `prover/methods/guest/build.rs` (product) only. See D5 on the "no unwinding" claim |
| Release image accepts only modes 4,5,17,18,19,20 | `main.rs:2431-2432` `#[cfg(all(feature="libzync", not(feature="selftest")))] assert!(matches!(mode, 4 \| 5 \| 17 \| 18 \| 19 \| 20), …)`. Engine manifest default has no `selftest` (`Cargo.toml.in:19,50`) | yes |
| "Patches on consensus paths" paragraph vs `engine/guest/base.sh` | base.sh:13 runs `scripts/libzync-base.sh` (Core 0001 0002 0009 0010 libzync/0101, `libzync-base.sh:39-41`; it also applies the RISC Zero secp patches at :42-45, which base.sh:20 then resets to pristine). Then core-0201 (:14-16), core-0202 (:17-19), secp-0201 (:21-22) and secp-0202 (:23-24). core-0201/0202 touch only `src/crypto/sha256.cpp`; secp-0202 only `src/hash_impl.h` | yes on the patch list. No on "the batch hooks of 0102 at the same call sites": same sites and kinds, different contract (D1) |

#### Discrepancies

**D1 (signature section: describes RISC Zero code; engine contract differs).** The doc says: "If the hook returns 0,
libsecp verifies as usual … Valid bit 0, a missing hint, or a hint failing the tests below means libsecp decides."
That is 0102's contract (`patches/libzync/0102…:29-30,67-69,94-95`: only `== 1 → return 1`). The engine's secp-0201
adds a reject return, `if (hz == 1) return 1; if (hz == 2) return 0;` (base `ecdsa_impl.h:220`,
`schnorrsig/main_impl.h:259`, `extrakeys/main_impl.h:155`). batch_ecdsa_ovm.rs:6-8 says so itself: "A call with no
valid hint is checked DIRECTLY (u1·G + u2·Q) and returns 1 (valid) / 2 (invalid)". The code is at :69-77
(`msm::msm(&[a, b], &[GENERATOR, q])`, `IDENTITY → 2`, `accept_r → 1 : 2`). So in the engine, libsecp's own verify
runs only in collect mode (:59-63) or when a valid-bit-1 hint fails its tests (:80, :83, :84 → `return 0`). Everything
else is decided by the engine's own MSM (`msm_ovm.rs`) on OpenVM's curve chip.

The status stays SAME on my reading. The accept tests equal libsecp's, and a false "2" is not prover-choosable: no hint
input, scalars asserted reduced (:71), output asserted reduced (:76). But the stated reason ("libsecp decides") is false
for the engine. The trust now rests on msm_ovm.rs's invariants (`msm_ovm.rs:13-26`). This matters for soundness, not
only liveness: a wrong "invalid" would pass `<sig> <pk> CHECKSIG NOT` under legacy/v0 rules, where NULLFAIL is not
consensus.

**D2 (signature section: file names).** The doc cites `batch_ecdsa.rs` and `patches/libzync/0102`. The engine compiles
`batch_ecdsa_ovm.rs` (through `#[path]`, asm `main.rs:109-111`, edits.py:24) with `msm_ovm.rs`, and secp-0201.
`batch_ecdsa.rs` is still present in the assembled `src/` but is not the compiled module.

**D3 (signature section: "each coprocessor point operation is asserted canonical").** That is batch_ecdsa.rs's RISC Zero
form. The engine asserts reduced on: the scalars (`batch_ecdsa_ovm.rs:71, 89, 135`); the direct-path result's x and y
(:76); the R hint, which must be < p (:80) and non-identity on the curve (:83); and `Fq::from_le_bytes` for Q (:67).
Inside the MSM it relies instead on OpenVM's constrained curve chip plus the stated invariants (`msm_ovm.rs:13-26`:
never `add_ne` on equal x, never double the identity, never div 0/0). The weights claim holds. They are 128-bit halves
of SHA-256(seed‖i/2) (:115-119), with seed = SHA-256("libzync/batch-sig/v2" ‖ n ‖ every u1,u2,Qx,Qy,Rx,Ry ‖ every kind)
(:104-107). That is strictly more than "(u1,u2,Q,R)".

**D4 (cross-row, not mine: signet row `bad-signet-blksig`).** "The signature runs through libsecp's own path: the
aggregate installs no batch hints". In the engine, no hints means the hook takes the DIRECT path (D1) and returns 1 or 2.
So signet's block-solution signatures are decided by batch_ecdsa_ovm.rs's direct MSM, not libsecp's ecmult. `install` is
called only at `main.rs:1925` (chunk) and `:2612-2614` (selftest mode 10). Whoever has the header rows should take this.

**D5 (catch section: "no C++ unwinding").** The engine compiles C++ with `-fexceptions` (`engine/guest/build.rs:57`).
The compiled `cshims.c:80-82` says the opposite of the doc: "operator new throws bad_alloc: inside EvalScript Core's
catch (...) fails the script (SCRIPT_ERR_UNKNOWN_ERROR), elsewhere std::terminate aborts". build_guards.rs:5 says "The
guest has no C++ unwinding: a throw aborts it". Product `build.rs:548` says "libgcc (unwinder, dormant)". I could not
settle which is true by reading source. Either way both reviewed catch sites end in a rejection, so no status changes.
The in-tree comments contradict each other, though.

**D6 (row 3 Genesis).** The doc names the verifier as host `main.rs`. For an engine proof the reader is
`swiftsync-verify/src/lib.rs:1098-1103` (pinned `genesis_anchor_hex` per image, `:80`, `:97`), with `genesis_anchor`
at `:1177`. `engine/verify-core` is that crate's library. The host path (`prover/host/src/main.rs:671`, `lz.rs:171-184`)
still exists, and it also prefers the pin (`lz.rs:181-183`).

**D7 (row 5).** "hashes `main.rs` (checked equal to Core's)": no code check exists for `BIP30_OVERWRITE_A/B`
(`main.rs:400-401`) or for net.rs's `bip30_unspendable` (`net.rs:36-39`). net.rs:2-4 claims "The guest asserts every
value here against … Core", which is untrue for `bip30_unspendable`; `assert_core_constants` covers neither. I checked
all four values by hand against `validation.cpp:6306-6307, 6312-6313`, and they are equal.

**D8 (row 1).** The cited range `transaction.h:216-254` should be 216-253 (the function ends at 253). Canonical
CompactSize is enforced in `serialize.h:341-365` (`ReadCompactSize`), not transaction.h. "Core patched" really means
pristine parsing code inside a patched header.

**D9 (row 4).** The glue named `tx_out_leaves` is now `tx_out_leaves_mv` (`verify_input.cpp:355`) on the agg-lite path
(`agg_lite.rs:255, 482`).

**D10 (preamble).** The signet chainparams citation is blank ("Signet:."). It should be `kernel/chainparams.cpp:455-460`.
The mainnet span 87-104 is loose: heights 92-97, exceptions 88-91.

**D11 (minor: catch section location).** `REVIEWED_CATCHES` lives in `prover/methods/guest/build_guards.rs:14-17`, shared
by both builds. The engine's check is `engine/guest/build.rs:117-130`, not "prover/methods/guest/build.rs".

#### Count

Re-read status over the 21 rows: **SAME 20, STRICTER 1** (91,722/91,812 coinbase spends), WEAKER 0, NOT ENFORCED 0,
N-A 0, NOT FOUND 0. The doc's description is wrong or stale in 3 signature rows (D1-D3) and partly in rows 1, 3, 4 and 5
(D6-D9). The checkpoint extra is STRICTER as documented.
