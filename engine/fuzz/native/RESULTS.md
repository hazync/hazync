# native results, 30.11.2026

Tree: engine/openvm 71327426; the base from that tree's `engine/guest/base.sh` (Core v28.0 + 0001 0002 0009 0010 +
libzync/0101 + core-0201/0202; libsecp v0.5.1 + secp-0201/0202). build.sh read from engine/guest/build.rs: 23 Core TUs,
14 levers + HAZYNC_C_HEAP_RECYCLE, 6 lifted Core functions. Box: hazync-coord, `nice -n 19`, alongside other work.

## differential.py (plain build)

`--cases 200000 --seed 0x5ec0de0004`, the 24 fixture blocks (prover/block_*.json, testdata/boundaries,
testdata/libzync/edge): **DIFFERENTIAL_OK**, 2,987,072 checks, 0 mismatches, 324 s. Numeric sections 1,050,233
checks (block_subsidy, calc_next_bits, add_work, merkle_root, hz_median_time_past, check_pow incl. the 24 real headers,
hz_header_rules_c); transactions: 133,603 parsed and compared on 12 exports, 66,397 refused by the reference parser
(47,199 past the end: the engine trapped; 19,198 Core throws: the engine aborted), all as expected.
Earlier runs, same result: seed 0x5ec0de0003 at 15,000 (223,918 checks), the default seed at 3,000 (44,988 checks).

Controls (`--control`, 2,000 cases, must FAIL): all six CAUGHT. no-clamp: 457 calc_next_bits + 16 hz_header_rules_c
mismatches; subsidy-off-by-one: 33 block_subsidy; no-mutation: 148 merkle_root; mtp-mean: 955 hz_median_time_past;
bip34-any: check_bip34 mismatches; superfluous-witness-ok: the engine died on bytes the broken parser accepted.

Not a finding, noted: `hz_indicated_height` returns 0 for a minimal push of 6 to 8 bytes (a value above 2^39) where its
comment says 0xFFFFFFFF ("a value no block height can be"); its only caller (agg_lite.rs) tests
`indicated < REPEAT_HORIZON`, false for both, so the two answers are equivalent there. The reference accepts either.

## memsafety (ASan + UBSan, aborting)

`memsafety 1000 c0ffee`, 61 seeds (60 real transactions from blocks 130,000, 741,000, 481,824, 227,931 and a minimal
coinbase): 68,516 cases on 22 exports: 32,065 clean, 30,106 trapped (MiniReader), 4,662 threw (Core refusing bytes),
1,683 asserted, **0 sanitizer findings**. 20 min 26 s wall.

The asserts (fail-closed: Core builds only with assertions on, and the guest halts): HzCoinsView::AccessCoin's
bounds assert (hz_coinbase_sigops_c on a transaction that is not a coinbase), and Core's `flags & P2SH` /
`flags & WITNESS` asserts (random script flags; the guest's flags come from hz_block_flags, always consistent).
Informational: in agg_lite.rs a declared coinbase that is not a coinbase sets all_ok = false, then reaches
hz_coinbase_sigops_c, whose assert halts the guest: the block is refused either way, by a halt instead of a refusal
line.

## realvector

24 fixture blocks: 24 headers pass check_pow; **58,828 real mainnet inputs, 58,828 verified, 0 rejected**, with the
flags hz_block_flags_c gives each block, signatures on the engine's direct path. Control: 24,685 transactions with 8
byte-flips each, 171,819 of 197,480 flips refused (87%), 24,525 transactions with at least one refused. 77 min 56 s
wall (most of it the forked flips, which the crash reporter slowed until the children were made non-dumpable).

## negative corpus (../negative_corpus.py)

Images: the `libzync-hosts` CI artifact of run 46310606741 (engine/openvm 036c650c: core image a9a65f56, core-meter
02319bdd, host_m, hzengine). ⚠ That predates Fable round f1's guest hardening (ed0b61fc, core bc8ee16a); f1 touched the
C heap, the MSM carry assert and install(), none of the rules below. Block 227,931 (BIP34's activation height).
**NEGATIVE_CORPUS_OK**: the unmodified block VALID (chunk all_valid 1, aggregate EXECUTE_OK); each violation REFUSED by
the guest, about 3.5 + 3.5 min of hint and export runs per case:

| hook | guest's refusal |
|---|---|
| HAZYNC_TEST_BADNBITS | `core-reject: bad-diffbits` |
| HAZYNC_TEST_BADWEIGHT | `core-reject: bad-txns-oversize` (the 1.1 MB coinbase fails CheckTransaction's size limit before the block weight rule) |
| HAZYNC_TEST_BADSIGOPS | `aggregate: bv=false` |
| HAZYNC_TEST_BADSUBSIDY | `aggregate: bv=false` |
| HAZYNC_TEST_BADMERKLE | `aggregate: bv=false` |
| HAZYNC_TEST_BADPOW | `aggregate: bv=false` |
| HAZYNC_TEST_BADBIP34 | `core-reject: bad-cb-height` |
| bad signature (one byte of a DER signature) | the CHUNK: all_valid 0 |

The metering image's aggregate logs only its summary for four of them, so which rule refused is not shown there
(negatives_engine.py has the same limit). The bad-signature case also breaks the merkle root; it counts only because the
chunk, which runs before any merkle check, refused it.
