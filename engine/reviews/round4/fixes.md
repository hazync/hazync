# Round 4: the batched fixes (28.11.2026)

Branch r4-integration: r4-1-dag-binding merged with engine/openvm (4ff48869, no conflicts), then the batched fixes of
ASSESSMENT.md, except R4-3 L-1 (on the verdicts branch). Review round 4 fixes (details withheld pending disclosure to a
dependency) are in the same image change; every image id moves once: the ids are in
engine/results/reproduce_engine/RESULTS.md. Not merged.

Each fix with its test; "old" = the same test on the code before the fix.

| # | fix | test | old | new |
|---|---|---|---|---|
| R4-3 L-2 | zeroconf guest (prover/zyncapps/methods/zeroconf/src/main.rs): `c_height >= segwit_height && >= csv_height` of the network (libzync/src/net.rs, #[path]: the values the core guest asserts against Core's chainparams) | engine/zapps/zeroconf/segwit_floor.sh (metering images): the regtest fixture's tip 110 and chunk 111 relabelled mainnet (profile without the regtest bit, mainnet anchor) | ACCEPTED (metering image of 52a44c49's guest) | refused ("... below the network's SegwitHeight (or CSV)"); control ACCEPTED; engine/zapps/zeroconf/fixture/segwit_floor_29.11.2026.out |
| R4-4 L-1 | shim (engine/platform/risc0-zkvm): `take` uses checked_add; `read_slice_ref`'s length is `len::byte_len` (checked_mul, panics) | `rustc --test -O src/len.rs` (optimised: no overflow checks, as the guest) | the old expression wraps (n = usize::MAX/4+1 gives 0, asserted in the test) | passes (panics on overflow) |
| R4-4 L-2 | edits.py, coinlog_ovm.py, check_xver_provenance.py and the inline Python of assemble.sh, zapps/assemble_guest.sh, zapps/headers/assemble.sh: `if ...: sys.exit(...)`, and each refuses to run when `sys.flags.optimize` is set | engine/guest/assembly_checks_test.sh (16 cases: refusals must name their reason) | old edits.py with edit 3's anchor missing, under PYTHONOPTIMIZE=1: exit 0, edit 3 silently not applied | ASSEMBLY_CHECKS_PASS |
| | the assembled sources are unchanged | old vs new scripts on the same product sources: core, zeroconf, hints, utreexo, utreexo-tip, headers | | identical except Cargo.toml's kit path (the two trees) and build.rs (I-1's comment) |
| R4-4 I-2 / R4-6 F4 | batch_ecdsa_ovm.rs: `assert_reduced` on the direct path's R.x, R.y before accept_r; on a, b (kind 2: the div_unsafe outputs) before the transcript bytes | batch-test, difftest (regression: an honest chip's outputs are reduced, so no test can fail on the old code natively) | | batch-test 4/4 |
| R4-6 F3 | finish() clears HINTS and NEXT | batch-test `r4_6_f3_no_hint_outlives_finish`: two hint records installed, finish(), then an INVALID ECDSA item whose hint passes accept_r | defer -> 1 (deferred into a DEFERRED nothing checks; HZ_BATCH_DIR = the pre-fix files: FAILED) | defer -> 2 (the direct check: invalid) |
| R4-5 F2 | patch 0101: the static_assert and the `if constexpr` (CTransaction only) unconditional under HAZYNC_LEGACY_SIGHASH (the `#ifdef HAZYNC_C_HEAP_RECYCLE` / `#endif` lines became comment lines: no line moves, so a RECYCLE build's preprocessed source and __LINE__ are unchanged) | engine/guest/sighash_cache_guard_test.sh <base>: interpreter.cpp for rv32 with HAZYNC_LEGACY_SIGHASH, with and without RECYCLE; the cache's static per T | without RECYCLE: `HzLegacySighashAll<CMutableTransaction>::c` present (/root/r41/base, hazync-coord) | SIGHASH_CACHE_GUARD_PASS (both builds: CTransaction only); a RECYCLE build's interpreter.o is byte-identical before and after (sha256 aa1828db...) |
| R4-5 F1 | hzengine build (engine/host/src/elfgate.rs): the guest ELF the SDK built, read back, must define none of 42 symbols (aligned operator new, memalign family, newlib functions returning a newlib-heap block to the caller); the checked bytes are the ones converted to the image; no symbol table = refused | `rustc --test src/elfgate.rs` (6 tests: today's allocator symbols pass; aligned new / memalign / strdup / asprintf / open_memstream / posix_memalign / getline refused; an undefined reference is not a definition; stripped refused) and on real ELFs (HZ_ELFGATE_ELF) | no gate | core ELF (r41 asm-core): 64,329 defined symbols, passes; zeroconf / hints / utreexo / utreexo-tip ELFs pass; every container build below ran it |
| R4-2 F3 | check_xver_provenance.py refuses any records dir holding a non-test record whose `openvm` is below v2.1.0 (or missing / unparseable) | engine/guest/check_xver_provenance_test.sh (8 cases + -O) | the old script accepts a non-test v2.0.2, v2.0.0, versionless and unparseable record, and runs under -O | PROVENANCE_TEST_PASS |
| R4-5 F3, F4; R4-4 I-1, I-3 | comments: verify_input.cpp (the address + hz_lsh_key mechanism is the load-bearing one; same line count), c_heap.rs startup_check (one sample; the bump allocator by configuration; same line), engine/guest/build.rs (NOSCRIPTS is not a manifest feature), the shim's env::exit (every code panics, 0 included) | | | |

R4-4 I-4 noted for any new guest (no change).

## The new core image on the honest chunks

engine/reviews/round1/r1_3_run_chunks.py with the core image a9a65f56 (laptop container, guest.vmexe 69e27a03), hazync-coord,
cores 12-15: 91,880, 185,956, 481,824, 976,379 (Taproot) and 364,292: 27 of 27 journals byte-identical to the previous
image's and to RISC Zero's (r4_run_chunks.out).

## Suites (laptop, at the merge with engine/openvm d819c8ff, 4da96288; no image input changed by that merge)

All exit 0: engine/verify-core, swiftsync-verify (10 tests), swiftsync-verify-ffi (cargo, 5; test.c all cases), msm-test
(2), batch-test (4, run on 2753ddeb), engine/guest/difftest --scale 20 (3,811 cases, 0 mismatches, the 3 controls
caught), prover/methods/guest/test-txparse.sh (TXPARSE OK), zapps/{assume, common, corecheck, deposit, headers, hints,
liveness, statement, utreexo, zeroconf}/test.sh (each ..._TESTS OK), and the new assembly_checks_test.sh,
check_xver_provenance_test.sh, sighash_cache_guard_test.sh, elfgate and len tests.
