# Round 4, reviewer 4: engine guest assembly (platform-only or consensus?)

Tree: r4tree at commit 566a9cbe. Read-only review; this file is the only thing written.

## Verdict

I found **no edit that changes a consensus rule or makes an invalid statement provable**. Each edit swaps a platform
mechanism (SHA-256 backend and state layout, how input is read, how a journal is published, how composition is checked,
how the square root is found) for one that computes the same value. Where a replacement can behave differently from the
original, it fails closed: it panics, or produces no proof, or produces a proof that no verifier accepts.

I found 2 Low issues, both hardening. Neither is exploitable today. There are 4 Info notes. Nothing is Critical, High
or Medium.

What I checked by running it, not just by reading it:

- **Assembly diff.** I ran `engine/guest/assemble.sh` into a scratch directory. The assembled `main.rs`, `agg_lite.rs`,
  `swiftsync.rs` and `libzync/src/coinlog.rs` differ from the product only by the edits listed below. Every anchor hit
  exactly once. `coinbase-smt/src` is byte-identical.
- **Core SHA-256.** I compiled the laid-out base's `crypto/sha256.cpp` (core-0201 + core-0202, both of which
  reverse-apply cleanly to `scratchpad/base`) on the host. I used `HAZYNC_SHA_STREAM`, `HAZYNC_D64_STREAM`,
  `HAZYNC_SHA_FASTPATH` and `HAZYNC_SHA_D64_ACCEL`, with a software `zkvm_sha256_impl` that has OpenVM's documented
  semantics (native-LE state words in and out, raw message bytes in). The test hashed CSHA256 over 0..299 bytes, at
  offsets 0..2, split at 8 cut points, plus SHA256D64 and a Reset/reuse case. All **5,692 digests match Python's
  hashlib**.
- **sha2 shim.** `engine/platform/sha2-test` passes. It covers both `digests_match` and `short_digest_limbs_match`.

## Findings (ranked)

### L-1 (Low, confidence high): `env::read_slice_ref` length multiply wraps; the product panics on the same input

- **Where:** `engine/platform/risc0-zkvm/src/lib.rs:141` `let b = take(n * core::mem::size_of::<T>());`. The release
  profile has no `overflow-checks` (`engine/guest/Cargo.toml.in` `[profile.release]`), so on rv32 this wraps.
- **Callers:** edits.py edit 8 (`engine/guest/edits.py:174-178`) routes the three trie modes' `nw` (a prover-supplied
  `u32` from `h[0]` / `h[1]`) to it: `trie_update`, `trie_part`, `trie_combine` (product `main.rs:2471-2513`).
- **Scenario:** with `nw >= 2^30`, the product's `vec![0u32; nw]` fails (capacity overflow, so no proof). The engine
  instead lends `nw mod 2^30` words and keeps going. Later reads then come from different stream positions.
- **Impact today:** none for soundness. `nw` is never used again; the witness is checked by content (old root,
  `apply_stream_perm`). The run is therefore the same as an honest input with `nw' = nw mod 2^30`, which the prover
  could have sent anyway. The aggregate's caller passes `(n/4)` with `n: u32`, so `4*(n/4) < 2^32` and it cannot wrap.
- **Why fix:** `read_slice_ref` is a general shim API. A future edit that pairs it with a length that matters (one
  that is committed, or used as a bound) would quietly read fewer bytes than it claims.
- **Fix:** `n.checked_mul(size_of::<T>()).expect(..)`. The same `checked_add` applies in `take` (`lib.rs:104`,
  `s.pos + n`), although slicing already panics there if it wraps.

### L-2 (Low, confidence high): the anchor and structure checks are Python `assert`s, so `python3 -O` / `PYTHONOPTIMIZE` removes them

- **Where:**
  - `engine/guest/edits.py:8` (`rep`), `:27` and `:32` (edit 4: main is unique, and the brace found really closes it).
  - `engine/guest/coinlog_ovm.py` (`rep`, and the final `assert "sys_sha_compress(" not in s`).
  - `engine/zapps/assemble_guest.sh:25,38`, `engine/zapps/headers/assemble.sh:20`, `assemble.sh:28,81`.
- **Scenario:** a build host or CI image exports `PYTHONOPTIMIZE=1`. Then `rep` becomes "replace every occurrence, or
  none", and edit 4's end-of-main check disappears.
- **What still catches it:** most misses fail loudly later.
  - A missed coin-log edit leaves `sys_sha_compress`, whose OpenVM std stub is `unreachable!()`, so it panics (no proof).
  - Missed edits 8 or 9 give a type mismatch at compile time.
  - A missing edit-4 anchor makes `s.index` raise.
- **What does not:** edit 4's structural guard (finalize placed mid-body) is the one check with no later backstop. Today
  `main` (`main.rs:2402-2462`) has no column-0 `}` inside it, so nothing goes wrong now.
- **Fix:** turn the checks into `if ...: sys.exit(...)`, or have each script refuse to run when `sys.flags.optimize` is
  set.

### I-1 (Info): the engine C build reads `CARGO_FEATURE_NOSCRIPTS`, which is not a feature of the engine manifest

- **Where:** `engine/guest/build.rs:63-64`. `Cargo.toml.in` has no `noscripts` feature, so the only way this variable
  can be set is an inherited environment variable. Cargo passes its environment through to build scripts. The same is
  true of `CARGO_FEATURE_BATCH_ECDSA`, `_REGTEST` and `_SIGNET`.
- **Effect:** a stray variable defines `HAZYNC_NO_SCRIPTS`, so scripts are skipped. This is not silent:
  - `chain_profile()` reads bit 1 from `hz_no_scripts()` in the same C translation unit (`main.rs:1520-1528`,
    `verify_input.cpp:971`), so the chain state says "assumevalid".
  - The image id moves, so pinned verifiers refuse it.
- **Fix:** add a real `noscripts` feature, or drop the line.
- **Related:** `assemble.sh:94-96` builds `ovm-xver` images with an unpinned lock. That is a reproducibility gap, not a
  soundness one: the image id still pins the result.

### I-2 (Info, low confidence on OpenVM behaviour): two signature-path values are extension outputs whose raw limbs are used without `assert_reduced`

- **Where:** `engine/guest/batch_ecdsa_ovm.rs`.
  - `:72`: the direct path compares `rp.x().as_le_bytes()` to libsecp's canonical `r` bytes, and takes parity from
    `rp.y()` limb 0.
  - `:83`: for kind 2, `a = e/s` and `b = r/s` (`div_unsafe` outputs) go into the transcript as raw limbs.
- **Why it matters a little:** OpenVM documents that an `IntMod`'s representation is not forced to be canonical during
  execution (`extensions/algebra/guest/src/lib.rs:247-251`). I did not determine whether the modular and curve chips can
  actually emit a value at or above the modulus.
- **If they can, the cost is negligible:**
  - A non-canonical Fq value exists only for values below 2^256 − p (about 2^32). Nobody can steer R.x or R.y there.
  - For Fr, the transcript malleability is at most a factor-2 choice of the seed, and the batch equation does not
    depend on representation.
- **Suggestion:** `assert_reduced()` on `rp.x`, `rp.y`, and on `a` / `b` before `raw` is built (line 124 already does
  this for the MSM scalars). Round 4 reviewer 6 has the direct-signature path in scope.

### I-3 (Info): `env::exit(0)` differs from RISC Zero, and is stricter

`engine/platform/risc0-zkvm/src/lib.rs:203-206`. Every exit code panics. On RISC Zero, `exit(0)` halts successfully
with the journal so far. No guest or zAPP calls `exit(0)`; the only caller is `COLLECT_EXIT`, which is non-zero
(`main.rs:2366`). So any difference is a missing proof, never a wrong one. Worth a comment on the function so a future
caller does not expect RISC Zero's behaviour.

### I-4 (Info): core `main` relies on having no early `return`

Edit 4 puts `finalize()` before main's closing brace (`edits.py:27-34`). An early `return` in a later product `main`
would skip it, giving zero public values and a proof no one accepts. That is liveness, not soundness. The zAPP
assembler avoids this with a `main → hz_main(); finalize()` wrapper (`engine/zapps/assemble_guest.sh:29`), and that
wrapper matters there: `utreexo` does return early (`utreexo/src/main.rs:193-194`). The core cannot use the wrapper
without moving line numbers, and so image ids. Today `main` is a single `match`.

## Edit by edit

| # | Where | Replaces | Same semantics? | If it were not |
|---|---|---|---|---|
| 1 | edits.py:16-20 | `mod xver;` (RISC Zero vendored recursion) becomes `xver_ovm.rs` under `ovm-xver`, or a stub | Yes. With the stub, `carried` is false, so the compile-time assertion `main.rs:40-48` refuses any lineage whose verifier is non-zero, and stub `verify` panics. A same-zkVM handover still goes through `env::verify(p.image, ..)` (`main.rs:2272-2273`) | Fails closed (compile error or panic) |
| 2 | edits.py:22 | `batch_ecdsa.rs` becomes `batch_ecdsa_ovm.rs` | Same items and transcript; batch soundness is out of my scope (R1-3, R3-1, R4-6) | Batch forgery (other reviews) |
| 3 | edits.py:25 | adds an inert `liftx_hint` when `liftx-hint` is off | Yes. `install` is called after the hints are read from the stream, so stream parsing is unchanged. `stats()` (0,0) is only logged (`main.rs:2092`). The pubkey lift is libsecp's own, with only the sqrt hinted (below) | None |
| 4 | edits.py:27-33 | appends `env::finalize()` to `main` | Yes. It publishes sha256(journal) once. Assembled at `main.rs:2471`, after the `match` | Zero public values (liveness), see I-4 |
| 5/6 | edits.py:37-48 + secp-0201 | adds `hz_fe_sqrt` for `secp256k1_ge_set_xo_var` | Yes. The input is normalised, so canonical, and `from_be_bytes` panics otherwise. OpenVM's `Sqrt` proves both outcomes: a square, by `assert_reduced(y)` and `y² == a`; a non-square, by `y² == a·non_qr`, with non_qr proven a non-residue by Euler's criterion; zero bypasses the hint (moduli-macros `lib.rs:845-958`). y is reduced, so `set_b32_limit` accepts it. The non-square branch sets y = 0 and returns 0, the same as libsecp's `fe_sqrt` return | A prover-chosen false "not a square" would make a valid key invalid (CHECKSIG false, which matters under `NOT`). The hint check rules this out |
| 8 | edits.py:52-64 | `vec![0;n] + read_slice` becomes `read_slice_ref(n)` (trie ×3, aggregate journals); lite journals stored as slices | Same bytes (`take(4n)`, LE target). It copies when the position is unaligned. The journals are immutable `&'static` slices, and `verify` hashes the same bytes | See L-1 (wrap) |
| 7 | coinlog_ovm.py | `sys_sha_compress` with pre-swapped IVs, then a swap back, becomes `zkvm_sha256_impl(IV as-is, [L,R] bytes) → state` | Yes, node format 2. The product's zkVM path gives `out = swap(t)` = native state words. The host path (`coinlog.rs:197-208`) compresses `h_of(a)‖h_of(b)` (the in-memory bytes of `[a,b]` on LE) from the native IV and keeps the native state. The engine does exactly that, with the same IVs (`IV_NODE[l]`, `IV_SPENT`) and the same 64-entry index panic. `parent_blk` reads the pair in place, with an identical block | The coin log, trie and ECMH roots diverge from the host, and the host's per-block root comparison catches it |
| 9 | edits.py:72-75 | `agg_lite` takes `&[&[u32]]` | Type only | Compile error |
| 10 | edits.py:80-92 + sha2 shim | swiftsync `x_for`: SHA-256(leaf‖ctr LE), then a BE-to-limbs conversion, becomes padding in place in a word block, with limbs = state words reversed | Yes. `be_to_limbs` takes `l[k] = BE word at bytes 28-4k`, which is `st[7-k]`; `b[8] = ctr` gives `ctr.to_le_bytes()` on LE; length 36. Host test passes | A wrong ECMH x, caught by the host's live-hash comparison |
| zAPP | assemble_guest.sh | removes `no_main`/`entry!`; wrapper; libzync `#[path]` copies; coin-log edit; sha2 choice | Yes. Each anchor asserted; `../libzync` / `../methods/` asserted gone; `lz_coinlog.rs` gets the same coinlog_ovm edit. utreexo keeps RustCrypto's software sha2 (SHA-512/256) | — |
| headers | headers/assemble.sh:24 | `finalize()` after the last commit | Yes. No early return in `headers/src/main.rs:79-150` | — |

## SHA-256 routing

| Path | Replacement | Equivalence |
|---|---|---|
| Core `Transform` | `hz_ovm_compress`, in place, staging unaligned chunks | Equivalent; OpenVM's own sha2 also runs in place (`guest-libs/sha2/src/zkvm_impl.rs:93-96`) |
| Core `hz_d64` | Native IV constant; `pad64` (bit length 0x200); `b2` = big-endian state bytes plus padding (0x100) | Correct |
| Core `CSHA256` stream | `hz_init` without swap; `Finalize` writes big-endian | Correct |
| core-0202 `Finalize` | Pads in place | `bytes` advances by 64−n or 128−n, the same as the original `Write(pad, 1+((119−n)%64))` + `Write(len, 8)` |
| libsecp (secp-0202) | Transform on the native `s[8]` | Equivalent: libsecp's state is native, and its tagged-hash midstates are native constants. The tree is reset to pristine v0.5.1 (`base.sh:117`), so none of the product's byte-swapped 0103 remains |
| Leftover `sys_sha_compress` | None | Only a comment remains in `scratchpad/base` |
| `zkvm_sha256_impl` symbol | Exactly one definition (openvm-sha2-guest) | — |

All three paths (Core, libsecp, coin log) use the same instruction. The Core path is host-tested; libsecp and the coin
log I checked by reading.

## Platform shim

### verify, read, commit and finalize

- **`env::read` / `read_slice` / `commit` / `commit_slice`.** The vendored serde matches risc0-zkvm 3.1.0 byte for byte,
  except `WORD_SIZE` is now a local constant (I diffed it against `~/.cargo/registry/.../risc0-zkvm-3.1.0/src/serde`).
  Words are little-endian; padded bytes follow RISC Zero's rule.
- **`env::verify`** (`lib.rs:156-178`):
  - It takes the next host-supplied deferral commitment. `verify_stark_unchecked::<0>` is "unchecked" only in that it
    returns the output rather than comparing it; the shim does the comparison.
  - It requires `sha256(app_exe_commit ‖ app_vm_commit)` to equal `image_id` as LE words, and the child's public values
    to equal `sha256(journal bytes)`.
  - The deferred-verify circuit itself asserts the child's `exit_code == success` and `is_terminate`
    (`guest-libs/verify-stark/circuit/src/verifier/air.rs:133-134`), matching RISC Zero's `ReceiptClaim::ok`.
  - `finalize` checks that every supplied commitment was used (`:215`).
- **`finalize`** is the only reveal in all guest sources; I grepped every guest source and the platform for
  `reveal`/`openvm::io`. Public values never revealed stay zero, and zero is not a SHA-256 digest of any journal.

### Can a production image skip verification?

- **`dry` (control-flag bit 1, chosen by the prover).** It skips every `verify`, but requires `n == 0` (`:83`), and
  `finalize` refuses to run (`:212`). So a dry run never reveals anything, and its proof carries zero public values,
  which no parent (`:176`) and no top-level verifier accepts. A dry child cannot stand in for a real one.
- **`bench-noverify`.** This is compile time only, enabled through `HZ_GUEST_FEATURES`. It gives a different image id,
  and its public values are `sha256(BENCH_TAG ‖ journal)` (`:221`), domain-separated from any real journal.
- **The guest's own collect flags (`sig_collect`, `ecmh_collect`, chosen by the prover).**
  - `sig_collect` sends every signature through libsecp in full, so nothing is skipped.
  - `ecmh_collect` ends in `env::exit(COLLECT_EXIT)` before any commit (`main.rs:2364-2367`). On the engine that is a
    panic, so there is no proof at all.

### C heap and allocator

- **Rust side.** OpenVM's default is a bump allocator that never frees (`crates/toolchain/platform/src/heap/bump.rs`).
  No crate in the graph turns on `heap-embedded-alloc`; I grepped the v2.1.0 tree, and only openvm's test programs
  enable it.
- **C side.** It is the product's `c_heap.rs`, unchanged; `HAZYNC_C_HEAP_RECYCLE` and the `hz_lsh_key` assertion are
  kept (`build.rs:76-79`).
- **Startup check.** `c_heap::startup_check()` still proves both properties at run time: the Rust allocator never reuses
  a block, and the C heap recycles with key invalidation, checked through Core's own SignatureHash. If OpenVM's
  allocator changed, the guest would refuse to run, not give a wrong result.
- **Zeroing.** `alloc_zeroed` relies on memory starting at zero; OpenVM's initial memory is committed in the exe.
- **Multiple definitions.** `--allow-multiple-definition` is inherited from the product (`prover/methods/guest/build.rs:609`).

### Batch-hook return values

The engine adds return code 2, mapped to libsecp's "invalid" (`secp-0201` lines 29/78/98). The guest returns 2 only
from the direct check (`batch_ecdsa_ovm.rs:66-73`), which computes the same equation libsecp does:

- ECDSA: R.x mod n == r, which equals libsecp's x-or-x+n comparison.
- BIP340: x == r and y even.
- Tweak: x == Q.x and the parity matches.
- In every case the identity gives "invalid".

So, given correct `msm_ovm.rs` arithmetic (reviewed elsewhere), code 2 appears exactly where libsecp would return 0.
A prover cannot force a 2 for a valid signature: a bad hint only causes a fallback. Every malformed-hint path returns 0,
so libsecp verifies the signature itself. The hook placement, the values passed (the fe → LE-limb conversion
`hz_fe_limbs`, normalised), and the 8×32 scalars on rv32 all match the product's 0102.

## stark-backend-pascal.patch (prover-only GPU patch)

- **Soundness.** A STARK prover is untrusted by design. Anyone can run any prover code, so this patch can only produce
  proofs that verify or proofs that do not. A wrong GKR tree shows up as `NonzeroRootSum` on the prover, or as
  rejection by the verifier. It cannot make a false statement verify. Errors (`cudaMalloc`, kernel, sync) are returned,
  so proving fails.
- **The race fix computes exactly what the single-block in-place kernel computes:**
  - **Same branch.** The new branch condition `apply_alpha && real_len < logical_len && (layer_size<<1) == logical_len`,
    with `layer_size` already halved, is the kernel's own `if constexpr (apply_alpha) { if (virtual_mode && layer_size
    == logical_len) ... }` (`gkr.cu:91-128`, stark-backend a6b4761). The original branch returns before any code that
    depends on `revert`, so ignoring `revert` is also identical.
  - **Same reads.** The upstream single-block run reads `layer[parent_start]` and `layer[parent_start+1]` (when below
    `real_len`) before `__syncthreads()`, so it sees the initial layer. The patch reads the same indices from a snapshot
    of `layer[0..real_len)`, taken by an async copy on the same stream before the kernel.
  - **Same writes.** The alpha arithmetic, `frac_add_inplace` and both `virtual_node_store` calls are copied verbatim.
    `virtual_node_store` writes only below `real_len`, so the snapshot covers every slot that can change.
  - **Only this branch needed it.** Of the unfused kernel's branches, only this one uses a barrier. The other
    virtual-mode branches have no `__syncthreads()` and already run on many blocks upstream for layers 2 and up, so they
    must be order-independent by construction.
- **Device fallback.** The fused kernel runs only where the device opts in to `256*8*sizeof(FracExt)` bytes of shared
  memory per block. Otherwise the unfused path computes the same layers.
- **VPMM fallback.** It halves the reserved VA span, down to 16 GiB, keeping the size a multiple of the page size. The
  size that succeeded is the one stored in `self.va_size` and used for later reservations, the `requested > va_size`
  check and release (`vm_pool.rs:201,223,462,484,790`). Running out shows up as `MemoryError`.
- **`HZ_FORCE_UNFUSED_BITREV`** affects the prover only.

## What I could not verify

- Whether `app_vm_commit` as output by OpenVM's deferral equals `verify-core`'s poseidon2 hash of the six baseline
  commits (`verify-core/src/lib.rs:141-151`), and how deferral input commitments are bound by the outer aggregation's
  deferral hook. I relied on OpenVM and on reviewer R4-1's scope.
- Whether the top-level verifier checks the exit code. This is moot for soundness, because the reveal is the last act of
  every guest, but I did not read that code.
- `msm_ovm.rs` and the batch equation's soundness (R1-3, R3-1, R4-6).
- Whether OpenVM's modular and ECC chips can output non-canonical limbs (I-2).
- The guest VM config (`openvm.toml`, num public values, which moduli `openvm::init!()` sets up) and
  `hzengine build`.
- I did not build the riscv guest or run it on OpenVM. The libsecp SHA path and the coin log on the real intrinsic I
  checked by reading only. The Core SHA path I ran on the host with a software intrinsic.
- Whether `scratchpad/base` is fully current beyond `crypto/sha256.cpp`. Both engine Core patches reverse-apply to it.
- How the host parses guest stdout (`HZJ:`, `HZEXIT:`, `BATCHREC`). It must take the journal from the proof and check it
  against the public values, not trust printed lines.
