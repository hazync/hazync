# The era benchmark: 54 mainnet blocks on ten GPU cards, twice each (30.11-01.12.2026)

The plan is PLAN.md (approved 30.11.2026); the runner is engine/bench/era (run_card.py). Each run rents one pod of one
card, proves every block of the same bundle in the same order at the engine's defaults, harvests, releases, and the
box verifies every proof under the pinned key. Only verified blocks carry a number.

- **Bundle** era.tgz (sha256 cba6ad50...): 54 blocks from 1,000 to 976,379 (block 1 left out: mkblock cannot build its
  retarget context, `getblockhash -1`). Groups: early, consensus edges, halvings, eras, taproot and after, the heaviest
  sampled blocks of three eras, ten random heights (seed 30112026).
- **Image** bc8ee16a... (core, before hazync#793), key pin 6e8de684...; CUDA hzengine eb96f2e9... The freeze
  candidate's image (b65280b6, after hazync#793 and the remap) differs by self-test modes compiled out and paths remapped;
  it has not been benchmarked here.
- **Cards** at RunPod secure-cloud prices on the day (each run's own listed $/hr).
- **Result:** 20 runs, 1,080 block proofs, **every one proved and verified, none failed.** Three attempts never
  reached a block (two found no capacity and rented nothing; one pod cut the upload and was released) and are listed in
  table.csv with their status and no number.

## Per card

Two runs per card, on different pods. "a / b" is the two runs; one number where they agree.

| card | $/hr | runs | 54 blocks, s | 54 blocks, $ | block 976,379, s | block 364,292, s | peak GPU memory, GiB |
|---|---|---|---|---|---|---|---|
| RTX PRO 6000 Blackwell Workstation Edition | 2.79 | 2 | 2092 / 2130 | 1.62 / 1.65 | 51 / 54 | 156 / 162 | 75.0 |
| RTX PRO 6000 Blackwell Server Edition | 2.69 | 2 | 2270 / 2939 | 1.70 / 2.20 | 59 / 75 | 180 / 204 | 75.0 |
| H200 | 5.29 | 2 | 2921 / 4131 | 4.29 / 6.07 | 74 / 97 | 218 / 297 | 74.5 |
| H100 80GB HBM3 | 4.39 | 2 | 3011 / 3133 | 3.67 / 3.82 | 81 / 84 | 224 | 73.2 |
| L40S | 1.09 | 2 | 3767 / 4676 | 1.14 / 1.42 | 96 / 120 | 325 / 358 | 38.7 |
| GeForce RTX 5090 | 1.39 | 2 | 3960 / 3971 | 1.53 | 105 / 106 | 293 / 296 | 26.7 |
| A100-SXM4-80GB | 2.19 | 2 | 4140 / 5069 | 2.52 / 3.08 | 108 / 134 | 342 / 383 | 72.7 |
| A40 | 0.59 | 2 | 5659 / 5825 | 0.93 / 0.95 | 149 / 155 | 513 | 38.0 |
| RTX A6000 | 0.69 | 2 | 5708 / 5741 | 1.09 / 1.10 | 150 / 152 | 493 | 38.2 |
| GeForce RTX 4090 | 0.89 | 2 | 5860 / 5899 | 1.45 / 1.46 | 160 / 167 | 441 / 442 | 18.8 |

(engine/bench/era/cards.py over runs/; block by block: table_seconds.csv, table_usd.csv, table.csv with each number's
source file and line.)

What the table says:

- **The fastest is the RTX PRO 6000 Workstation Edition**, 2,092-2,130 s for the 54 blocks. The cheapest per block is
  the A40 ($0.93-0.95 for the 54), the slowest but at a quarter of the price.
- **Pods of the same card differ.** The A40, A6000, 4090, 5090, H100 and Workstation runs agree within 5%; the Server
  Edition (29%), A100 (22%), L40S (24%) and H200 (41%) runs do not. The block list, binary and keys were the same, so
  the difference is the pod (the host machine, its other tenants, its clocks); a quote for one of those cards is a range.
- **Memory:** the prover takes what the card has (75 GiB on the 96 GB cards); the 4090 proved every block within 24 GB
  (18.8 GiB peak), the 5090 within 32 GB.
- **The floor:** the eight light early blocks take 7.1 s (Workstation) to 16.2 s (A6000) each (median), whatever the
  card's price.
- **The slowest block is 364,292** on every card (156-513 s): one ~1 MB transaction whose cost is its signature hashing.

## The whole chain: an estimate (a model, not a measurement)

engine/bench/era/estimate.py: per run, wall time fitted on each block's inputs and weight (least squares, R2 0.92-0.95;
block 364,292 left out of the fit and added once at its measured time), summed over a sample of the whole chain
(chainscan.tsv: every 500th block, 1,957 blocks to 977,501, each standing for 500), plus one join per block (8 s on the
Server Edition, measured on signet, scaled per card by its time on the empty blocks). Hours x each run's own $/hr.

| card | chain GPU-hours | chain $ (secure cloud) |
|---|---|---|
| A40 | 28,519-29,520 | 16,826-17,417 |
| RTX A6000 | 29,186-29,346 | 20,139-20,249 |
| L40S | 19,248-24,497 | 20,981-26,702 |
| GeForce RTX 4090 | 29,644-29,850 | 26,383-26,567 |
| GeForce RTX 5090 | 20,175-20,253 | 28,043-28,152 |
| RTX PRO 6000 Workstation Edition | 11,160-11,213 | 31,136-31,285 |
| RTX PRO 6000 Server Edition | 12,015-15,863 | 32,320-42,671 |
| A100-SXM4-80GB | 21,501-26,746 | 47,086-58,573 |
| H100 80GB HBM3 | 16,135-16,986 | 70,832-74,567 |
| H200 | 15,587-22,630 | 82,455-119,711 |

These are **floors**: no queueing, retries, idle pods or the board's own overheads, and secure-cloud prices (community
listings were 40-60% lower on the day, but their hosts often fail to start). The range is the two runs. One proof per
block, each proved on its own (no multi-block proofs: decided 30.11.2026).

## CPU only (hazync-coord, 01.12.2026)

Three of the 54 blocks proved on CPU alone: 8 cores of an AMD EPYC 9645 (taskset 8-15, nice 10, 62.8 GiB), the
release CPU hzengine (2f7f2656), `engine/bench/era/cpu.sh` with its 6 h cap per block. Files: `cpu/`.

| block | result | wall | leaves | aggregate | peak RSS |
|---|---|---|---|---|---|
| 91,880 | proved, verified | 455 s | 194 s | 233 s | 8.4 GiB |
| 500,000 | proved, verified | 14,883 s (4.1 h) | 11,820 s (4 chunks + trie) | 3,032 s | 25.9 GiB |
| 364,292 | **not proved: hit the 6 h cap** (rc 124) | > 21,600 s | - | - | 24.3 GiB at the cap |

Every chunk and trie journal is identical to RISC Zero's; the aggregates differ only where they must (self id).
364,292 is the heavy block left out of the estimate's fit; on CPU it does not fit in 6 hours. Its work directory was
removed by the script at the cap, so how far it got is not known.

**Not a clean machine.** The box is shared and the times are upper bounds: the signet prep (tip following, light)
ran on cores 12-15 until 05:47, i.e. through all of 91,880 and the first hour of 500,000; my WASM pin builds ran on
8-15 for about 4 minutes (14:26-14:30) during 364,292. A CPU prover is for small blocks and testing, not the board's
tip: 500,000 takes 4.1 h here against minutes on any card in the table above.

## Files

| file | what |
|---|---|
| runs/<run>/results.tsv, run.json | each run as run_card.py wrote it (the pod's events, price, harvest and release) |
| table.csv, table_seconds.csv, table_usd.csv, table.json | engine/bench/era/collect.py over runs/ |
| chainscan.tsv | the chain sample for the estimate (height, txs, inputs, weight; hazync-coord's node) |
| bench_weights.tsv | each bundle block's weight (the estimate's second input) |

The pods' full harvests (logs, proofs, device and driver records) are on hazync-coord under /root/era-run/r-*.
