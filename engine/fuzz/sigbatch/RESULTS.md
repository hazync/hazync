# sigbatch results, 30.11.2026

Tree: engine/openvm 71327426 (batch_ecdsa_ovm.rs / msm_ovm.rs as merged; the harness at branch freeze/fuzz). Box:
hazync-coord, `taskset -c 8-14`, `nice -n 19`, alongside the box's other work. Pristine libsecp: commit 642c885b (v0.5.1)
from a fresh clone. All counts below are the harness's own output.

## Campaign (shipped files)

**batch**: `--pass batch --mode shipped --seed 0x5ec0de0001 --secs 14400 --jobs 5`: **RESULT: PASS**, 14,401 s wall.

| | |
|---|---|
| batches | 288,052 (sizes 1-8: 172,798; 9-40: 72,043; 41-150: 34,455; 151-400: 8,756) |
| items (signature / tweak checks) | 8,242,033, plus 288,052 verified after `finish()` |
| hook records (hints) | 8,700,899 |
| batches `finish()` accepted | 168,251 |
| all-honest batches / accepted | 56,513 / 56,513 (C1) |
| invalid items the hinted path called valid (deferred) | 252,244, in 91,148 batches: every one refused by `finish()` |
| findings (S1, S2, S3, C1, P0, record count, panic) | 0 |
| libsecp vs k256 disagreements | 0 |
| batch-level tampering | none 251,123; truncate 12,357; extra 9,773; shift 7,416; no hints 7,383 |

Hook answers per hint strategy (0 = left to libsecp, 1 = deferred, 2 = refused directly):

| strategy | 0 | 1 | 2 |
|---|---:|---:|---:|
| honest | 54,514 | 1,767,794 | 2,650,266 |
| forged_v0 (R that passes the per-signature test) | 5,376 | 265,969 | 52,211 |
| forged_v1 (opposite parity) | 117,326 | 153,009 | 52,505 |
| forged_v2 (x = r + n) | 5,389 | 194,173 | 124,740 |
| zero_point (0,0) | 635,000 | 6,293 | 23,201 |
| neg_R | 192,363 | 96,651 | 35,856 |
| R_plus_G | 281,391 | 6,140 | 35,571 |
| random_point | 309,858 | 5,996 | 8,437 |
| random_bytes | 310,187 | 6,143 | 8,522 |
| noncanonical (coordinate + p) | 175,286 | 140,948 | 8,381 |
| bad_flag | 5,566 | 129,644 | 189,347 |
| other_record | 182,854 | 60,523 | 80,272 |
| honest_flag1 | 186,035 | 128,785 | 8,377 |

(Answers 1/2 under a non-honest strategy include records the batch-level tamper shifted onto another record's hint,
and records answered on the direct path because their hint was refused.)

**msm**: `--pass msm --mode shipped --seed 0x5ec0de0002 --secs 14400 --jobs 2`: **RESULT: PASS**. 22,892 runs,
1,227,441 points, 8,110 runs on the Straus path (<= 4 live points); 11,367 runs at a forced window size, every c in
1..=15 between 698 and 805 times. 0 wrong sums, 0 panics. (Both msm workers were paused (SIGSTOP) from about 11:21 to 13:38 UTC of the
4 h to free cores for the native passes, so this is about 1 h 43 min of 2 workers.)

## Positive controls (each must produce findings)

60 s each, 8 workers, `--stop-on-first` (each worker stops at its first finding):

| mode | the bug | iterations | findings | iterations to the first finding, per worker |
|---|---|---:|---|---|
| old (batch-test/old, before review round 1) | (0,0) accepted as R; HINTS kept after `finish()` | 20 | 9: 2 S1 (bip340 r = 0, hint (0,0): the R1-3 #1 forgery, accepted), 7 S3 (deferred after `finish()`) | 1, 1, 1, 2, 3, 3, 4, 5 |
| ctl_no_accept_r | the hinted path without its per-signature test | 360 | 9 S1 | 17, 19, 22, 23, 30, 32, 53, 164 |
| ctl_from_xy | R1-3 #1 alone (`from_xy`) | 203 | 8 S1, all bip340 r = 0 with hint (0,0) | 1, 4, 8, 15, 23, 35, 52, 65 |
| msm old (window range 1..=16) | i16 digit wrap at c = 16 | 491 | 8 wrong sums, all at forced c = 16 | 6, 7, 13, 41, 49, 52, 161, 162 |

Not caught by this harness, by design: review R1-3 #2 (R.y missing from the transcript) needs a subset-sum attack over
many flipped R; `engine/guest/batch-test` test (b) checks the transcript bytes directly.

## CI short run

The step added to `.github/workflows/adversarial.yml` (engine-tests), measured on the box with the same commands
(`taskset -c 8-11`, 4 workers, default seed, fixed iteration counts): build from an empty target dir 34.5 s (crates
already in the local cargo registry; a hosted runner also fetches them), the six runs 2 min 55 s:

| run | iterations | result |
|---|---:|---|
| batch shipped | 600 batches (16,863 items, 17,708 records) | PASS, 0 findings, 109 / 109 honest batches accepted |
| msm shipped | 160 (9,388 points) | PASS |
| batch old | 10 | caught: 1 S1, 3 S3 |
| batch ctl_no_accept_r | 268 | caught: 4 S1 |
| batch ctl_from_xy | 114 | caught: 4 S1 |
| msm old | 320 | caught: 2 wrong sums |
