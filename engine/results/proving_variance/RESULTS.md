# Proving-time variance on the RTX PRO 6000 (04.12.2026)

What this is for: error bars on the paper's GPU times. Two questions, on each of two cards, and the cards are never
mixed into one number:

- (a) **Run-to-run noise.** One pod proves the same block 10 times in a row (same binary, same inputs, same keys).
- (b) **Pod-to-pod spread.** Three more pods of the same card prove it 3 times each.

Cards: **RTX PRO 6000 Blackwell Workstation Edition** (the era benchmark's reference card, $2.79/hr) and **RTX PRO 6000
Blackwell Server Edition** (the same chip, $2.69/hr). RunPod secure cloud, 1 GPU per pod, listed price at the time.

## Setup

- **Prover:** the released **v1.0.0-beta.2** Linux CUDA engine, `hazync-engine-x86_64-linux-gnu-cuda`, sha256
  `5c055f5839f99fdace651b3873c443595dc3f8bbeb6b71e68ca456cc9d1ff211` (cuda_arch 61,70,75,80,86,89,90,120; the build at
  bdfa3163). Each pod downloaded it from the GitHub release and checked it against that digest before running it
  (`SHA_OK`). The release has no signed SHA256SUMS.txt, so the trust root here is the SHA-256 GitHub records for each
  asset (want.txt).
- **Keys:** `hazync-keys-core.tar.gz` of the same release, image `b65280b6...`, key pin `550a26cf...`, as published in
  reproduce/engine-release.tsv.
- **Block: 962,000, not 976,379.** The era benchmark's export of 976,379 is under the older image `bc8ee16a` and lives
  on hazync-coord, which was off limits for this run, and no machine I could use has a node to build 976,379 from. 962,000
  has its block file in the repo (prover/block_962000.json): 6,303 transactions, 8,006 inputs (976,379: 8,130), 4 chunks
  plus the trie. It was exported on this laptop with the release's CPU host and engine under the release keys (make_inputs.sh's
  route, the same environment); bundle_MANIFEST.txt. ⚠ So these are times for 962,000. They are about the same as the era
  table's 976,379 times on the same cards (51/54 s Workstation, 59/75 s Server), but the variance figures are what this
  file is for.
- **Runner:** engine/bench/variance/variance_run.py, a thin wrapper on engine/bench/era/run_card.py: the same rent, boot
  (five markers and an untimed warm-up proof of the block), prove loop, harvest, release by prefix, and every proof
  verified again on the laptop under the pinned key. The only change: the bundle holds the export once and the pod copies
  it to r02..rN before the loop, so each row is the same inputs proved again.
- **What is timed:** `wall_s` = the whole `hzengine prove-block` process (prove_loop.sh); `proving_s` = leaves +
  aggregate from the engine's REPORT.txt (the proving step only, no start-up or file writing).

**All 38 timed proofs proved, verified on the pod, packed with the pinned key (pin_ok) and verified again on the laptop
under the pinned key.** Raw numbers: timings.tsv (one line per proof); runs/<run>/ (run.json, results.tsv, times.tsv,
device.txt, pins.tsv, each proof's REPORT.txt, boot.out).

## Workstation Edition (the reference card)

| run | pod | proofs | wall s, each | mean | min | max | sd | CV | proving s mean | sd | CV |
|---|---|---|---|---|---|---|---|---|---|---|---|
| ws-1-x10 | h6xkntgg1kh9sv | 10 | 48.5, 51.1, 53.9, 47.1, 49.8, 47.4, 52.2, 53.6, 49.7, 48.3 | 50.16 | 47.09 | 53.89 | 2.46 | 4.9% | 47.98 | 2.44 | 5.1% |
| ws-2-x3 | qc26t0f6hiq5yp | 3 | 50.6, 47.8, 51.3 | 49.90 | 47.80 | 51.26 | 1.84 | 3.7% | 47.63 | 1.78 | 3.7% |
| ws-3-x3 | hj3z8tlqbxr85b | 3 | 49.2, 48.4, 51.7 | 49.75 | 48.35 | 51.73 | 1.77 | 3.5% | 47.30 | 1.47 | 3.1% |
| ws-4-x3 | f004cg1v9l8qgm | 3 | 50.4, 52.3, 48.8 | 50.53 | 48.84 | 52.33 | 1.75 | 3.5% | 48.47 | 1.76 | 3.6% |

- **Run-to-run (one pod, 10 proofs): 50.2 s ± 2.5 s, CV 4.9%** (range 47.1-53.9 s, 14% max/min). The proving step
  alone: 48.0 s ± 2.4 s, CV 5.1%: the noise is in the proving, not the start-up.
- **Pod-to-pod: pod means 49.75-50.53 s, sd 0.34 s, CV 0.7%.** All 19 proofs: 50.1 s ± 2.0 s, CV 4.1%.
- ⚠ **These four pods were the same machine.** Each Workstation pod had the same public address and the same GPU
  (PCI 00000000:E1:00.0); the secure cloud showed no Workstation stock (availability NONE), and a pod could only be
  rented right after the previous one was released (40 "no capacity" answers before the 4 rentals; a "no capacity" rents nothing). So the
  Workstation "pod-to-pod" figure is **re-renting the same GPU**, not different hosts: it says the per-pod set-up adds
  nothing measurable, and nothing about how much different Workstation hosts differ. That needs more stock than RunPod had
  that morning.

## Server Edition

| run | pod | proofs | wall s, each | mean | min | max | sd | CV | proving s mean | sd | CV |
|---|---|---|---|---|---|---|---|---|---|---|---|
| se-1-x10 | jjcvhg96tg53fs | 10 | 64.7, 64.4, 65.8, 67.5, 65.4, 65.2, 64.7, 65.7, 64.3, 65.7 | 65.35 | 64.32 | 67.49 | 0.93 | 1.4% | 62.35 | 0.93 | 1.5% |
| se-2-x3 | 2kliluv2kpd32a | 3 | 50.9, 51.1, 51.4 | 51.11 | 50.88 | 51.38 | 0.25 | 0.5% | 48.90 | 0.30 | 0.6% |
| se-3-x3 | 889n1q0tdjm7ra | 3 | 65.4, 66.8, 65.5 | 65.90 | 65.41 | 66.80 | 0.78 | 1.2% | 62.70 | 0.87 | 1.4% |
| se-4-x3 | 7ggl0jwm9ca66d | 3 | 46.6, 48.8, 48.0 | 47.81 | 46.63 | 48.78 | 1.09 | 2.3% | 45.70 | 1.11 | 2.4% |

- **Run-to-run (one pod, 10 proofs): 65.4 s ± 0.9 s, CV 1.4%** (range 64.3-67.5 s).
- **Pod-to-pod: pod means 47.8, 51.1, 65.4, 65.9 s; mean 57.5 s, sd 9.4 s, CV 16.4%, max/min 1.38.** The four pods
  were four different hosts (different addresses and PCI bus ids; se-3 also a different driver, 595.91.07 against
  595.112.07). The pods fall in two groups, ~48-51 s and ~65-66 s, each tight inside: the pod decides the time, the run
  barely moves it. The era benchmark saw the same on this card (976,379: 59 s and 75 s on two pods, 29% apart).
- **A fifth Server pod never proved** (runs/se-5-boot-stalled): load average ~40, prover processes in disk wait, the
  untimed warm-up proof still running when the run's 11-minute limit released the pod. It has no time, so it is not in
  the statistics, but it is part of the spread a buyer meets: on 1 of 5 Server pods the block did not prove in 10
  minutes.
- One earlier Server pod (runs/se-0-stopped, upld5okyqu80pk) was stopped by me during its first proof, when the
  instruction was still "Workstation only"; nothing timed.

## Side by side

| | Workstation | Server |
|---|---|---|
| run-to-run, one pod x10: mean ± sd (CV) | 50.2 ± 2.5 s (4.9%) | 65.4 ± 0.9 s (1.4%) |
| run-to-run CV on the x3 pods | 3.5-3.7% | 0.5-2.3% |
| pod-to-pod: pod means (CV of the means) | 49.8-50.5 s (0.7%), **one host** | 47.8-65.9 s (16.4%), **four hosts** |
| all proofs: mean ± sd (CV), n | 50.1 ± 2.0 s (4.1%), 19 | 60.4 ± 7.8 s (12.8%), 19 |
| pods that never proved | 0 of 4 | 1 of 5 |

What to quote in the paper:

- A single GPU time from one pod is good to about **±5% (1 sd)** on these cards, run to run.
- A time on a **different pod** of the same card can be **~40% apart** (Server Edition, 1.38x between hosts); a quote
  for a card is a range, not a number. For the Workstation Edition the host-to-host spread is **not measured** (only one
  host was rentable).

## Cost

| run | card | $/hr | pod life (run.json estimate) |
|---|---|---|---|
| ws-1-x10 | Workstation | 2.79 | $0.49 |
| ws-2/3/4-x3 | Workstation | 2.79 | $0.21 + $0.21 + $0.21 |
| se-1-x10 | Server | 2.69 | $0.65 |
| se-2/3/4-x3 | Server | 2.69 | $0.25 + $0.29 + $0.20 |
| se-5 (boot stalled) | Server | 2.69 | $0.52 |
| se-0 (stopped) | Server | 2.69 | $0.16 |

The estimates add to $3.19; the RunPod balance fell **$3.01** ($8.76 to $5.75) over the session. Under the approved $6.
Every pod was released by its run's prefix and confirmed gone; the account listed zero pods at the end, and no
hz-relgate-* pods.
