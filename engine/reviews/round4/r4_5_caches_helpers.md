# R4-5: stale cache hits (legacy sighash, pubkey / HASH160 memos, txid seeding) and three Core-semantics helpers

Reviewer: independent, read-only. Tree: `r4tree` at 566a9cbe. Date 28.11.2026.

Read: `patches/libzync/0101-core-libzync-levers.patch` (every hunk), `prover/methods/guest/verify_input.cpp` (all 1,388
lines), `prover/methods/guest/src/c_heap.rs`, `prover/methods/guest/src/agg_lite.rs` (record, the coinbase block, the
record walk), `prover/methods/guest/core_tx_rules.cpp`, the `hz_block_rules` part of `core_block_rules.cpp`,
`libzync/src/net.rs`, `coinbase-smt/src/bip30.rs` (header), the engine's `core-0201` / `core-0202` patches, and
`engine/guest/{build.rs,Cargo.toml.in}`. Compared with Core v28.0 at `~/.cache/hz-libzync-base/bitcoin-core` (an older
base: it has 0101 without the `hz_lsh_key` hunk, which is fine for the `SignatureHash` / `validation.cpp` comparisons).
I also disassembled an engine guest ELF that was already built
(`scratchpad/poison/g/.../release/hazync-engine-guest`, 27.11 17:02, a heap-poison build, so not necessarily 566a9cbe
byte for byte).

## Verdict

**I found no path to a stale hit.** No signature hash, parsed key or HASH160 computed for one transaction or script
can be reused for a different one under the current call graph and toolchain. Nothing below is Critical, High or
Medium. What I report is how the argument holds up and where it rests on things nothing enforces.

## Why the legacy sighash cache is sound (the argument, checked step by step)

Cache key (0101 l.459-470): `vin.data()`, `vout.data()`, `n_in`, `n_out`, `version`, `locktime`, `hz_tx_generation`,
and `hz_lsh_key[0] != nullptr`. The cached content (`blank`, `tail`, `mid`) is taken from `txTo` at fill time.

1. **A key can only match while the buffer it names is alive and owned by the same `CTransaction`.** Under
   `HAZYNC_C_HEAP_RECYCLE` only `T = CTransaction` reaches the cache (`if constexpr` at 0101 l.539, `static_assert` at
   l.457). `CTransaction::vin` and `vout` are `const std::vector`, so their buffers can't be moved out, swapped,
   reassigned or grown, and their elements (prevout, nSequence, nValue, the scriptPubKey's prevector storage) can't
   change while the object lives. `CTransaction(CMutableTransaction&&)` moves a buffer IN once, before any fill. Copying
   a `CTransaction` (for example `std::vector<CTransaction>` reallocating) allocates new buffers. No Hazync patch or
   guest source has a `const_cast` or any other write to a `CTransaction`'s vin/vout (grep over `patches/`,
   `engine/guest/*.patch`, `edits.py`, and the guest's .cpp files).
2. **Every release of such a buffer clears the key.** Two live vectors never share a non-empty buffer, and every
   fill also writes the key (0101 l.477-478). So the only way to reuse an address is free-then-malloc, and `free()`
   clears `hz_lsh_key[0]` when the pointer equals either key (c_heap.rs:108-111) before the block goes on a free list.
   A refill then follows (l.468). `realloc` frees through the same check (c_heap.rs:151). Two things I confirmed in the
   built ELF:
   - `_ZdlPvj -> _ZdlPv -> j free` (the Rust `free`).
   - `free` and the inlined copy in `realloc` both load `hz_lsh_key` and store zero to it.

   libstdc++'s `del_op.o` and `del_ops.o` import `free` (`nm` on the risc0 cpp toolchain's libstdc++.a). `prevector`
   (CScript) calls malloc/realloc/free directly, which are the same symbols.
3. **The cache holds one entry and one key.** `c.vin_data` is always the vin of the last fill, and so is `key[0]`
   (or it is null). So if an older, now-dead transaction's address is reused, `c.vin_data` doesn't match, or `key[0]`
   is null, and the cache refills either way.
   - Alternating between two live transactions refills every time. That is correct, just slower.
   - The fill path frees its own `blank` / `tail` buffers while it grows them (0101 l.483-497). They can never equal a
     live vin/vout, so this doesn't spuriously clear the key.
4. **The generation is an extra guard.** It is bumped by every entry point that runs scripts:
   - `verify_input` (verify_input.cpp:1285)
   - `verify_inputs_batch` (1159)
   - `verify_inputs_batch_once` (1202)
   - `hz_test_tx` (1321)
   - `hz_check_signet` (990)
   - `hz_cache_reset` (266), called by `agg_lite::begin_tx` before every chunk transaction (main.rs:1976)

   The other C++ paths that build a `CTransaction` don't run scripts: `hz_tx_rules`'s `part_tx`
   (core_tx_rules.cpp:146), the `hz_block_rules` dummy witness tx (core_block_rules.cpp:160), the signet placeholders
   and the coinbase.
5. **The digest matches Core's.** The hook sits after Core's `SIGHASH_SINGLE` out-of-range return and after the
   `assert(nIn < vin.size())` (base interpreter.cpp:1694, 1743-1753). Its gate (no ANYONECANPAY, low 5 bits neither
   SINGLE nor NONE) is exactly the case where `CTransactionSignatureSerializer` serialises every input (others with an
   empty script and their own nSequence) and every output. Any other hashtype bits only reach the trailing
   `WriteLE32(uint32_t(nHashType))`, which is the same bytes as Core's `ss << nHashType`.
   - The 41-byte blank layout and the `own+37` sequence offset (l.516) are correct.
   - OP_CODESEPARATOR handling is Core's own `SerializeScriptCode`.
   - The midstate rewinds whenever `mid_k > nIn` and is forced to rewind on every fill (l.498).
   - `CSHA256` stays trivially copyable under the product patch and under core-0201/0202 (only `s`, `buf` and
     `bytes`), so `CSHA256 h = c.mid` is a real snapshot.
6. **The start-up self-test** (`hz_lsh_selftest`, verify_input.cpp:1350-1386, called from c_heap.rs:188) checks the
   exact scenario through Core's `SignatureHash`: same generation, second transaction on the first one's vin address
   (-3 makes sure it really landed there), and the result must equal a fresh fill (-4) and differ from the first
   (-5).

Other caches:
- **Pubkey memo** (0101 l.344-365) and **HASH160 memo** (l.381-408). Both are keyed by the full serialised bytes
  (33/65 and 33) and compared with `memcmp`. Only successful parses go in. A full probe window falls back to computing.
  Both values are pure functions of the bytes (`secp256k1_context_static`), so neither can go stale.
- **`cached_tx` / `cached_spent`.** Keyed by Rust witness buffers. In the chunk, each transaction gets a fresh
  `read_bytes` Vec (main.rs:1963-1969), and `begin_tx` empties both maps before every transaction (main.rs:1976). The
  Rust allocator is the bump allocator: risc0's default, and OpenVM's default too (`openvm-platform` `heap/bump.rs`
  unless `heap-embedded-alloc` is set, and `engine/guest/Cargo.toml.in` doesn't set it). `startup_check` probes this
  (c_heap.rs:164-169).
- **`HAZYNC_RAW_TXID` seeding** (verify_input.cpp:201-215, 229). It only runs when the parse consumed every byte.
  Core's deserialiser then guarantees the canonical encoding: an extended format without witnesses throws
  "Superfluous witness record", and a non-zero unknown flag throws. So for a no-witness transaction `dsha(raw)`
  equals the txid. For a witness transaction, `raw[0..4] | raw[6 .. 6+nowit-8] | raw[len-4..]` is exactly the
  no-witness serialisation, with a length guard at l.210.
- **`HAZYNC_LAZY_TXID`.** Per object, over immutable fields. `HzSetHashes` has exactly two callers: the seeding above,
  and the signet placeholders (whose seeded txid is the merkle-bound value).

## Findings

### F1 (Low, hardening; confidence high). The cache's soundness depends on an allocator-pairing invariant that only start-up checks guard

The argument above needs every deallocation of a vin/vout buffer to go through c_heap `free()`. That holds today (see
point 2). Two nearby facts show it rests on the link layout, not on anything the build asserts:

- **Aligned new and aligned delete don't pair.** libstdc++'s `new_opa.o` imports `memalign` (newlib, backed by
  cshims.c's 1 MiB `_sbrk` heap), while `del_opa.o` imports `free` (c_heap). Any over-aligned heap object (`alignas` >
  16 on rv32) would be allocated by newlib and freed by c_heap. Usually that panics on the LIVE_MARK check
  (c_heap.rs:113), which is fail-closed. If newlib's chunk header happened to hold `LIVE_MARK` at `ptr-4`, a foreign
  block would go on a c_heap free list. The built ELF has neither `_ZnwjSt11align_val_t` nor `memalign`, so it's
  latent.
- **A second heap exists.** newlib's `_malloc_r` / `_free_r` / `_realloc_r` are linked; in the ELF they are reached
  from `__ssrefill_r`, `__submore`, `_calloc_r` and dtoa-style internals. Today they only pair with each other.
  Anything that ever hands a newlib-allocated block to C++ (`strdup`, `asprintf`, `open_memstream`) would cross heaps.

Neither one can make a sighash stale today: the vin/vout buffers come only from `_Znwj -> malloc` (c_heap). What I
recommend:
- a build-time `nm` gate on the final ELF: no `_ZnwjSt11align_val_t`, `memalign`, `aligned_alloc` or
  `posix_memalign`;
- or defining `operator new(size_t, align_val_t)` / `operator delete(void*, align_val_t)` on c_heap.

### F2 (Low; confidence high). Without `HAZYNC_C_HEAP_RECYCLE`, the address-keyed cache also serves `CMutableTransaction`, which can change in place

0101 l.538-540 only restricts the cache to `CTransaction` when `HAZYNC_C_HEAP_RECYCLE` is defined.
`HAZYNC_LEGACY_SIGHASH=1` can be set on its own (`lever()`, guest build.rs:11-14), for example on a non-libzync
product guest with the bump heap. In that build the `CMutableTransaction` instantiation uses the same cache. A
`CMutableTransaction` whose vin/vout elements are edited in place (no reallocation, same counts, version and
locktime, same generation) would get the sighash of its old contents.

No guest code computes a sighash over a `CMutableTransaction`. Signet's `SignetTxs` holds `const CTransaction`, and
`MutableTransactionSignatureChecker` is only for signing. So this is latent. Fix: make the `if constexpr` and the
`static_assert` unconditional under `HAZYNC_LEGACY_SIGHASH`.

### F3 (Informational; confidence high). The generation comment claims more than the generation guarantees

verify_input.cpp:149-152 says that bumping the generation means "an entry can never serve another transaction,
whatever the allocator". That holds only because each generation runs scripts for exactly ONE transaction. A future
entry point that ran scripts for two `CTransaction`s in one generation, freeing the first before allocating the
second, would be protected only by the `hz_lsh_key` clearing. That clearing exists, and the self-test covers exactly
this case (-4), so nothing is wrong today. The comment should name the address-plus-key mechanism as the load-bearing
one.

### F4 (Informational; confidence medium). The start-up probes are single samples

`startup_check` tests "the Rust allocator never reuses" with one 64-byte alloc/free/alloc (c_heap.rs:164-169). A
size-segregated or LIFO-per-size allocator would fail it. An allocator that reuses only later, or only for other
sizes, would not. Today it is the bump allocator on both VMs (checked in the openvm checkout). `cached_tx` /
`cached_spent` would then fall back to their 32+32-byte head/tail tripwire (verify_input.cpp:179-188), and that
tripwire doesn't compare the middle of the buffer. Under agg-lite the per-transaction `hz_cache_reset` limits a
collision to calls within one transaction's processing, and every `cached_tx` call there uses the same `raw_tx`
pointer. So I could not build a scenario even with a reusing allocator. Suggestion: assert the allocator by
configuration, for example a cargo check that `heap-embedded-alloc` is off in the resolved feature set, in addition
to the runtime probe.

## Core-semantics helpers

**`hz_tx_rules_c` / `hz_tx_rules`** (verify_input.cpp:470-479, core_tx_rules.cpp:105-164): it matches Core.
- **Heights and cutoffs.** `IsFinalTx(tx, height, cutoff)` uses cutoff = parent MTP when `height >= CSVHeight`, else
  the block time (agg_lite.rs:283). That is Core's `ContextualCheckBlock` `DeploymentActiveAfter(pindexPrev, CSV)`.
  `LOCKTIME_VERIFY_SEQUENCE` is on when `height >= CSVHeight`, as in `ConnectBlock`. `CheckTxInputs` gets the block
  height as `nSpendHeight`.
- **Partial runs.** `CheckTxInputs` sums values over ALL coins (`spent` is complete in every run) but checks
  maturity only for this run's coins. `SequenceLocks` on a partial run uses `part_tx` with every other input at the
  default `SEQUENCE_FINAL` (disable bit set), which Core's `CalculateSequenceLocks` skips.
- **`GetAncestor`.** The key is `ch==0 ? 0 : ch-1`, which matches Core's `max(nCoinHeight-1, 0)`. Two coins of one
  height with different MTPs abort (fail-closed).
- **`AccessCoin`'s pointer arithmetic** is valid because `tx_verify.cpp` only passes `tx.vin[i].prevout` of the same
  object, and it asserts that.
- **Whole-transaction rules** (`CheckTransaction`, `IsFinalTx`, fee / weight / sigops) run only in the `start == 0`
  run. The aggregate requires every transaction to open with a `first` record with `start == 0`, later runs to
  continue at `next` with the same txid, wtxid and prevouts hash, and full coverage (agg_lite.rs:584-626, 646-647).
- **Coinbase finality** is Core's `ContextualCheckBlock` inside `hz_block_rules`.

**`hz_indicated_height`** (verify_input.cpp:1074-1088): it matches Core's BIP34 test, inverted correctly.
- `CScript() << Y` is OP_1..OP_16 for 1..16, else a minimal CScriptNum direct push, so the possible prefixes are
  prefix-free and at most one Y matches.
- The function decodes a candidate from OP_n or a 1-5 byte push, then requires `CScript() << v` to be a byte prefix.
  So non-minimal, sign-bit or OP_1NEGATE encodings return 0, exactly where Core's check at that height would fail.
- Two conflations have no effect on `root = height < BIP34_HEIGHT && indicated > height && indicated < 100,000,000`
  (agg_lite.rs:478-479): Y=0 returns as "none", and 6-9 byte pushes return 0 instead of 0xFFFFFFFF.
- A malformed coinbase traps in `MiniReader`, so no proof.

**`is_bip30_unspendable`** (net.rs:118-120, table l.36-39): it matches Core v28 `IsBIP30Unspendable` (validation.cpp:6310-6313).
- **Lookup.** Heights 91,722 and 91,812, keyed on height AND hash. The hashes are byte-identical to Core's, and
  `hash_le` reverses them to internal order.
- **The overwrite pair.** The `BIP30_OVERWRITE_A/B` byte arrays (main.rs:400-401) are the internal-order forms of
  Core's `IsBIP30Repeat` hashes for 91,842 and 91,880 (checked byte for byte).
- **Effect.** Skipping the two unspendable coinbases' coins and accounting the repeats gives Core's final set,
  because the originals were never spent between the pairs on mainnet.
- **Stricter than Core.** `bip30.rs`'s `SPENT` marker refuses repeats of fully spent untracked coinbases before
  BIP34, which Core accepts. That is documented, and it doesn't happen on mainnet.

## What I could not verify

- **That the disassembled ELF is 566a9cbe.** It is a heap-poison build from 27.11. The pairing facts (operator delete
  -> free, free and realloc clear the key, no aligned new) should be checked again on the release image, for both the
  risc0 product guest and the OpenVM engine guest. I only looked at the one ELF that was present.
- **The OpenVM toolchain's libstdc++.** The engine build uses the gcc from `~/.risc0/cpp` (engine/guest/build.rs:18,
  109-112), which is the one I inspected. If that changes, F1's check matters.
- **Feature unification in the engine's resolved dependency graph.** Whether any dependency turns on
  `openvm/heap-embedded-alloc`; I didn't run `cargo tree -e features`. The runtime probe would usually catch it (F4).
- **Batch-ECDSA deferral.** Whether it ever stores a pointer into a parsed key or sighash that outlives the
  transaction, rather than a copy. That is the scope of r4_1 / r4_6. The memos themselves return values by copy.
- **Rust and C++ parses of `raw_tx` agreeing.** `tx_io` (Rust) and `cached_tx` (C++) parse the same bytes for the
  trie, and the C++ parse ignores trailing bytes when it doesn't seed the hashes. Out of this review's scope.
