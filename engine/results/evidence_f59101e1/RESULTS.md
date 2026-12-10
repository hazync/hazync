# Soundness evidence re-run on the beta.3 core: main f253f0d1, core image f59101e1 (07.12.2026)

Every short run that the earlier evidence used, re-run one-for-one on the commit v1.0.0-beta.3 is cut from. The earlier
runs were on older images: the rig at 3f300611 (`../rig_core28`), Core's vectors at 08f9e2fe (`../vectors_full`), the
native harnesses at 3f300611 (`../fuzz_long_3f300611`) and the block-level differential at bdfa3163 / f835ba64
(`../../fuzz/block/RESULTS.md`). The same scripts and the same configuration were used, so each line below compares
with the old one directly.

**Verdict: no failure and no finding anywhere.** Every count matches the earlier run, or grows by the cases added since.

Box: hazync-coord (16 cores, 62 GB), under `/root/evidence-b3/`. Every run was a `systemd-run` unit with its own CPU
set, nice 10-12, beside the box's signet board services.

## The images

`reproduce/engine-ids.sh` built the images in the pinned container from a fresh clone at f253f0d1 (reference layout,
`KEEP_KEYS=1`, 8 CPUs). It made six variants, and each is identical, both the image id and the guest.vmexe bytes, to
the `libzync-hosts` artifact of the same commit's CI run 47732032619:

| image | id | used by |
|---|---|---|
| core (release, mainnet) | `f59101e1cd98679ece7a9a46b04de150fb7d5e891855b6fa9986869fb8b66ecb` (= reproduce/engine-ids.expected) | self-test modes (must refuse 8, 9, 10) |
| core-signet (release) | `2834ce59d238a994e4d3e433dcac6a638f77ce5b6a3d4a7b9407c313f0f543d6` (= engine-ids.expected) | self-test modes (must refuse 16) |
| core-selftest | `3bb281ae008aea9bce8ad9f665b5eb8a55e193b4bb55137e2b3d2ec2cdedeabb` | Core's vectors (mode 10), self-test controls |
| core-signet-selftest | `f82fa989abcb2723249dd56276bcbdcbcb4ded07a8891efecb38f9537e4149be` | self-test controls |
| core-meter | `d338add088b0ad71ecd95aed3790bc542bb589387e456d99a7b188f46742f522` | block fuzzer faithfulness, stage B (TEE) |
| core-regtest-meter | `fd52a30a4fdb4e35be65d55e37fb24d5243f46ca63e49a6ef1076ea3ff365dc2` | the rig; block fuzzer faithfulness (TEE) and its native keys |

The variants are the release core guest of f253f0d1 built with the features each test needs (`selftest`,
`bench-noverify`, `regtest`), as CI builds them.

Host binaries, from the same CI artifact:

| binary | sha256 |
|---|---|
| `host_m` | `35d07c8b…` |
| `host_reg` | `445f883e…` |
| `host_sig` | `746d74c6…` |
| `hzengine` | `f6954cc1…` |

Bitcoin Core v28.0 is the official `bitcoin-28.0-x86_64-linux-gnu.tar.gz` (sha256 `7fe294b0…a82fbc`, as
adversarial.yml checks), with `test_framework` taken from tag v28.0 `110183746`.

## Results

| run | as before (script, configuration) | at f253f0d1 | before |
|---|---|---|---|
| **core-rules rig** vs Core 28.0 | `scripts/libzync/ci/rig.sh`, unsharded, engine dev mode on core-regtest-meter (as `../rig_core28`) | **101 / 101 AGREE**, rig: ALL PASSED (38 accept, 63 reject); 113 min | 97 / 97 at 3f300611 |
| **Core's vectors**, every case | `scripts/libzync/ci/vectors.sh`, SAMPLE=1, 8 shards in sequence, core-selftest (as `../vectors_full`) | **8 / 8 shards ALL PASSED, 48 / 48 runs 0 differ** | the same totals at 08f9e2fe |
| **self-test modes** | `scripts/libzync/ci/selftest_modes.sh` | **24 PASS, 0 FAIL**, ALL PASSED | 24 / 0 at 08f9e2fe |
| **native differential.py** | 15 rounds x 200,000 cases, fresh seeds (as `../fuzz_long_3f300611`) | **15 / 15 DIFFERENTIAL_OK, 43,307,735 checks, 0 mismatches**; 192-252 s a round | 15 / 15, 43,305,343 checks |
| **native realvector** | the repo's 5 real mainnet blocks | **16,787 / 16,787 inputs verified, 0 rejected**; flip control 73,806 of 83,816 refused (88%) | the same numbers |
| **sigbatch**, batch pass | 1 round of 2 h, shipped mode, 3 workers | **RESULT: PASS**: 94,321 batches, 2,672,092 items, 0 oracle disagreements, 0 findings | 16 such rounds: 1,493,144 batches, all PASS |
| **sigbatch**, msm pass | 1 round of 1 h | **RESULT: PASS**: 22,582 runs, 1,194,475 points, 0 findings | 16 rounds: 360,900, all PASS |
| **block fuzzer faithfulness**, stage B | `engine/fuzz/block/faithful.sh`: 12 mainnet leaf bundles, every execution on hzengine and natively | **114 / 114 executions equal** | 114 / 114 |
| **block fuzzer faithfulness**, rig | the same, the 101-case rig | **1,367 / 1,367 executions equal**; the rig 101 / 101 | 1,337 / 1,337 (97 cases) |
| **block-level differential** | `engine/fuzz/block/fuzz.py`, 3 workers x 3 h, one seed (as the first campaign) | **34,758 cases, 45,939 blocks, 0 disagreements**, 0 harness errors | 24,458 cases, 0 disagreements |
| **native memsafety** (ASan + UBSan) | the old configuration cannot finish (gap 1 of `../fuzz_long_3f300611`), so this uses hazync#846's 96 rounds | **96 / 96 rounds COVERED, 23,473,051 cases, 0 findings**; every seed and the garbage | 16 rounds, every one cut at 3 h |

Details:

- **The rig.** These are the 97 cases of 3f300611 plus the four split-sigops cases of #829
  (`sigops_{witness,p2sh}_{under,over}_split`), and all four AGREE. rig.py's raw summary is "101 cases, 91 agree, 10
  to look at". The 10 are the same 8 HOST-FAIL and 2 REASON cases as at 3f300611, and `rig_reclassify.py` reads all
  of them as AGREE with Core's reason. The labels are in `rig_reclassified.txt`.
- **Core's vectors.** The run passed on every path:
  - libsecp path: 22,666 / 22,666 agree (679 of them by a guest abort where Core catches a throw).
  - Batched path with honest hints: 22,666 / 22,666 (679 by abort).
  - Each of the four forged-hint variants: 1,420 / 1,420 (68 by abort), and nothing Core rejects passes.
- **Self-test modes.** The release core f59101e1 refuses modes 8, 9 and 10, and the release core-signet 2834ce59
  refuses mode 16. In each case the guest gives its own refusal and commits nothing. The self-test images run those
  modes and give the known answers. The log is `selftest_modes.txt`.
- **differential.py.** Each round ran 950,209 numeric checks, then about 133,300 transactions parsed and compared on
  12 exports, and about 66,700 refused by the reference parser, every one as expected. The 15 seeds are in
  `native_results.tsv`.
- **Faithfulness.** The native guest was built by `engine/fuzz/block/build.sh` from f253f0d1 (regtest sha256
  `6f3fcb15…`, mainnet `e9f5f412…`). It is checked against the real `hzengine` on the metering images core-meter and
  core-regtest-meter above. Equal means the same outcome, exit code, journal bytes, panic site and guest log.
  - A first attempt at the faithfulness rig never ran its cases. It shared the rig's fixed bitcoind port with the
    real rig, which was running at the same time, so its bitcoind could not start. That is not a finding; I re-ran it
    alone.
  - The native guest needs a 32-bit toolchain, and this box has no gcc-multilib. I extracted Ubuntu's 32-bit
    gcc-13 dev packages into `/root/evidence-b3/m32`, as the fuzzer's README does on the laptop; nothing was
    installed system-wide.

## Block-level differential (3 workers x 3 h, seed 31)

The configuration is that of the first campaign (`../../fuzz/block/RESULTS.md`), with fuzz.py and its 27 mutators as
at f253f0d1, including `tapms`. Workers 5, 6 and 7 ran the three seeds; the worker number feeds the seed and the
bitcoind ports. The native regtest guest is the one checked in the faithfulness rows above. hazync-coord, 08:39 to
11:40 UTC.

| | |
|---:|---:|
| cases | 34,758 (11,575 / 11,583 / 11,600) |
| blocks decided by both | 45,939 |
| Core accepted / rejected | 23,952 / 21,987 |
| of these judged in proposal mode | 314 |
| cases splitting transactions across chunks (`HAZYNC_CHUNKS` > 1) | 1,939 |
| cases with a `tapms` spend (taproot script path, multisig) | 1,892 |
| cases carrying a lie about a spent coin (Core-valid, guest refused, as it must) | 771 |
| both reject, the host refused before the guest | 113 |
| **disagreements (any kind: verdict, coins, utxo_value, model)** | **0** (no `findings.jsonl` in any worker) |
| harness errors | 0 |

Core's verdicts covered 31 kinds:

> accept 23,952, bad-txns-inputs-missingorspent 5,724, bad-witness-merkle-match 2,479, block-validation-failed
> 1,568, bad-txns-inputs-duplicate 1,476, bad-txns-nonfinal 1,298, bad-blk-sigops 849,
> bad-txns-premature-spend-of-coinbase 599, bad-txns-BIP30 576, bad-txnmrklroot 576, bad-txns-duplicate 571,
> bad-cb-amount 547, bad-witness-nonce-size 516, bad-txns-vout-empty 486, bad-version 470, bad-cb-height 469,
> bad-cb-length 450, bad-blk-weight 431, bad-txns-in-belowout 394, bad-txns-txouttotal-toolarge 337,
> time-too-old 307, high-hash 291, decode-failed 280, bad-cb-multiple 275, bad-blk-length 232,
> bad-txns-vout-toolarge 219, bad-txns-vout-negative 202, prev-blk-not-found 154, unexpected-witness 148,
> bad-diffbits 62, bad-cb-missing 1.

The earlier campaigns ran 79,449 cases on the laptop: 3 x 3 h, then 3 x 7 h. This box ran about 3,860 cases per
worker-hour; the laptop ran about 2,700 (24,458 in 9 worker-hours; 54,991 in 21).

## memsafety

The configuration of 02-04.12.2026 (`memsafety 2000 <seed>` over all 10,484 seeds under `timeout 3h`) cannot finish:
one round is about 21.6 M cases. hazync#846 adds two things:

- **Sharding in `memsafety.cpp`.** Round s of k takes seeds s, s+k, ..., the garbage section runs first, and a round
  cut by its timeout prints its count and `INTERRUPTED`.
- **`memsafety_rounds.sh`.** It runs the shards, 96 by default, sized from a measured rate.

**Measured rate, first try.** I first sized the rounds at 16 shards from a short probe. Four of those rounds ran at
once and were stopped by SIGTERM after 2 h 37 min. They had done 457,765, 423,869, 473,668 and 434,205 cases (about
47 cases/s per round): 1,789,507 cases in all, **0 sanitizer findings**. Each had finished its 20,000 garbage cases
and reached seeds 197-221 of 656. The garbage section had never run in the earlier campaign.

**The full run.** `memsafety_rounds.sh` ran with its defaults (ITERS=2000, 96 shards, 20,000 garbage cases a round,
3 h timeout) and JOBS=6, from 07.12 11:08 to 08.12 03:49 UTC (16 h 41 min). It used the ASan build of #846's
`memsafety.cpp` (41ad4752; the later commits change only the script and docs) and the 10,483 transactions of
`mkcorpus.py --txs` from f253f0d1, plus the minimal coinbase.

> `memsafety rounds: 1 pass(es) x 96 shards, 23473051 cases, ALL COVERED, 0 findings`

- **Coverage.** All 96 rounds exited 0 and printed `COVERED`. Together they covered 10,484 / 10,484 seeds and
  1,920,000 garbage cases.
- **Per round.** 243,997-246,208 cases in 3,151-5,709 s (53-95 min), about 67 cases/s.
- **Outcomes.** 12,054,531 clean, 8,280,737 trapped, 2,463,317 threw, 674,466 asserted, **0 sanitizer or other
  findings**.
- **The asserts.** Only the 7 known fail-closed ones, each in all 96 rounds:
  - export 9, `HzCoinsView::AccessCoin`;
  - exports 18-21, `flags & SCRIPT_VERIFY_P2SH` / `flags & SCRIPT_VERIFY_WITNESS`.
- **Coverage gap 1 is closed.** This is gap 1 of `../fuzz_long_3f300611`, and this run closes it on f253f0d1.

The per-round lines are in `memsafety_results.tsv`.

## Not covered here

- The CONSENSUS_RULES.md re-read is not part of these runs. Its delta at f253f0d1 is `../consensus_reread_f253f0d1`
  (#847).
- The zAPP libFuzzer targets (11 h each in `../fuzz_long_3f300611`) are not part of the core image, so I did not
  re-run them here. The utreexo_verify and deposit_bundle gaps from that campaign remain open.
- The long differential campaign is still running and gets its own entry when it finishes (see the interim note
  below).

## The 48 h differential campaign: interim note (08.12.2026 07:24 UTC)

**The unit.** `hazync-fuzz-long-f59101e1.service` on hazync-coord. It is enabled, resumes after a restart, and runs
on CPUs 0-3, 8 and 9 at nice 15 with MemoryMax 16G. It started 07.12 11:06 UTC. Each worker runs until its own
counted differential time reaches 48 h.

| worker | counted so far | work | rate |
|---|---|---|---|
| 4 block-level workers (engine guest vs Bitcoin Core 28.0, fuzz.py in 4 h segments) | 17.93 h each | 60,462 / 60,532 / 60,498 / 60,648 cases | about 3,375 cases/h each |
| 2 differential.py workers (engine exports vs the Python references) | 20.2 h each | 655,362,964 / 655,389,458 checks | about 32.4 M checks/h each |

**Disagreements so far: 0. One harness error.** In block1, segment 4 (seed 7004), case 711 died in the generator,
before Core or the guest saw a block:

- **The cause.** fuzz.py:537 (`m_sig`, variant `flip`) calls `randrange(len(s))` on an empty signature:
  `ValueError: empty range for randrange()`.
- **What happened next.** fuzz.py recorded it in `harness_errors.txt`, put Core back on the base tip and went on.
- **Not a finding.** It is not a disagreement and says nothing about the guest. The generator needs a guard for an
  empty signature. Fixing fuzz.py waits until the campaign ends, because the running unit reads it.

## Files

| file | contents |
|---|---|
| `rig_reclassified.txt` | the rig's 101 final labels |
| `selftest_modes.txt` | the self-test modes log |
| `native_results.tsv` | realvector and the 15 differential rounds: seeds, rc, seconds |
| `memsafety_results.tsv` | the 96 memsafety rounds: seed, rc, cases, findings, covered, seconds |

The scripts are in `scripts/` here: the copies that ran on hazync-coord under `/root/evidence-b3/`, with only `|| exit 1` added after each `cd` for shellcheck.

| script | what it ran |
|---|---|
| `build_ids.sh` | the image build |
| `fuzz_build.sh`, `block_build.sh` | the native harnesses and the native guests |
| `short_native.sh` | realvector and the differential rounds |
| `short_sigbatch.sh` | the sigbatch rounds |
| `short_rig.sh` | the rig |
| `short_vectors.sh` | the vectors and the self-test modes |
| `short_blockfuzz.sh` | the block-level campaign |

The logs are under `out/` there.
