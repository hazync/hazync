# The era benchmark on the released image f59101e1

The 54 mainnet blocks of the era benchmark (`../era_benchmark`, 30.11–01.12.2026, image `bc8ee16a` on ten cards), proved
again on the released core image `f59101e1` (v1.0.0 to v1.0.3; key pin `69ed5f10…`). Three runs, one pod each:

| run | card | date | binaries | blocks |
|---|---|---|---|---|
| `ws_20261221/` | RTX PRO 6000 Blackwell **Workstation** Edition (the paper's reference card), driver 595.112.13, CUDA 13.2 | 21.12.2026 | the v1.0.2 release files, signature checked by `run_card.py --release v1.0.2` | 54 / 54 proved, verified on the pod and again here |
| `a40_20261222/` | A40, driver 595.112.07, CUDA 13.2 | 22.12.2026 | the v1.0.2 release files, signature checked by `run_card.py --release v1.0.2` | 54 / 54 proved and verified here under the pinned key |
| `server_20261212/` | RTX PRO 6000 Blackwell **Server** Edition, driver 595.112.07, CUDA 13.2 | 12.12.2026 | a build of 12.12.2026 at repo 13f631d3, of the same image (`bundle_MANIFEST`) | 54 / 54 proved and verified |

All three proved the same bundle: `bundle.sha256` (`db2cc663…`), made 12.12.2026 on hazync-coord for image `f59101e1`, with
54 blocks (`bundle_MANIFEST`, `blocks.tsv`). `run_card.py` refuses a bundle whose image differs from the keys'.

## The released image against the old one, same card

`ws_20261221` against the Workstation Edition rows of `../era_benchmark/table.csv` (two runs each, image `bc8ee16a`):

| | `bc8ee16a` (mean of two runs) | `f59101e1` |
|---|---|---|
| the 32 blocks from 400,000 up: median | 53.2 s | 53.3 s |
| the same 32: range | 17.3–72.3 s | 16.3–71.5 s |
| 976,379 | 51.2 / 53.6 s | 52.3 s |
| 364,292, the slowest sampled block | 156.2 / 162.2 s | 166.0 s |

Per block, `f59101e1` took **0.996×** the old time (median of all 54; mean 0.991×, range 0.902× at 91,880 to 1.105× at
112,642). The old image's two runs differed from each other by up to 1.102× (median 1.039×), so the change is inside
the run-to-run spread. Between the two images the guest changed by self-test modes compiled out and paths remapped
(hazync#793) and by each chunk carrying only its own inputs' spent outputs (#829, measured at −0.27% of cost). The
ten-card table of `../era_benchmark` therefore stands for the released image, read with this run as the link.

## The released image on the A40

`a40_20261222` against the A40 rows of `../era_benchmark/table.csv` (two runs each, image `bc8ee16a`):

| | `bc8ee16a` (two runs) | `f59101e1` |
|---|---|---|
| 976,379 | 148.8 / 155.2 s | 138.9 s |
| 364,292, the slowest sampled block | 513.1 / 513.2 s | 483.4 s |
| 1,000 | 11.9 / 12.4 s | 12.1 s |
| all 54 blocks, proving time | 1.59 h (mean of the two) | 1.47 h |

Per block, `f59101e1` took **0.930×** the old time on the A40 (median of all 54, against the mean of the two old runs;
range 0.835× to 1.020×). The old image's two A40 runs differed by up to 1.123×. Unlike the Workstation Edition (0.996×),
the A40 is faster on the released image: by the median, outside the old runs' own spread on half the blocks (27 of 54
fall inside 0.95× the faster and 1.05× the slower old run). This run does not say which of the guest changes above buys
it; #829 was measured at −0.27% of cost on another card. So Tables 2 and 3 of the paper, which are the old image, are
slightly pessimistic for the released image on the A40.

## Workstation against Server Edition

The Workstation Edition took **0.687×** the Server Edition's time per block (median; 0.562–0.782×). For the 32 blocks
from 400,000 up the Server Edition's median was 76.0 s (25.3–103.4 s); 976,379 took 74.5 s and 364,292 took 212.3 s.
The two runs differ in card, host and date, so this does not separate the card from the host.

## Cost

The Workstation run: 54 blocks in 0.583 h of proving, $1.63 at $2.79/hr by the blocks' own times; the pod ran 49.5 min,
an estimated $2.30 with boot, upload and harvest (`run.json` `usd_spent_est`). The A40 run: 1.47 h of proving, $0.87 at $0.59/hr by the blocks' own times; the pod ran about 1 h 50 min, an estimated $1.01 with boot, upload and harvest. The Server Edition run: 0.832 h of
proving, $2.24 at $2.69/hr. Peak GPU memory in the Workstation run: 75,430 MiB.

## Files

| file | contents |
|---|---|
| `ws_20261221/results.tsv` | per block: rc, verify on pod and here, wall, leaves, aggregate, peak MiB, utilisation, $ |
| `ws_20261221/times.tsv`, `device.txt`, `pins.tsv`, `vk.check` | the pod's own records |
| `ws_20261221/reports/` | each block's REPORT.txt |
| `ws_20261221/hze.sha256` | the 54 proofs as packed (`.hze`); the proofs themselves are not kept here |
| `ws_20261221/run.json` | the run: events, pod, budget, release tag, image, key pin |
| `a40_20261222/` | the A40 run: the same files as `ws_20261221/` |
| `server_20261212/results.tsv` | the Server Edition run, per block |
| `blocks.tsv`, `bundle_MANIFEST`, `bundle.sha256` | the bundle both runs proved |
