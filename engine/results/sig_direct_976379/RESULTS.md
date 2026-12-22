# What signature batching buys on the engine: block 976,379, batched against all-direct (22.12.2026)

A referee asked what batching the signature checks gains on OpenVM; the paper said it "has not been measured". §1 is the
free half (execute mode on CPU); §0 is the GPU measurement, run 22.12.2026 on one RTX PRO 6000 Workstation pod.

## 0. Measured on a GPU (22.12.2026): batching saves 29% of the block's proving time

One RTX PRO 6000 Blackwell Workstation Edition (RunPod secure cloud, $2.79/hr, pod p5utrvcbfokwf9), the v1.0.2 release
prover and core keys (image f59101e1, key pin 69ed5f10), the era runner (`engine/bench/sig_direct/gpu_run.sh --live`,
bundle `pod.tgz` sha256 b99f821e...). After an untimed warm-up, four proofs of 976,379 interleaved batched, direct,
batched, direct. Every proof verified on the pod and again here under the pinned key. About $1.47 spent.

| run | wall s | leaves s | aggregate s | chunk proofs, sum s | trie s | peak GPU MiB |
|---|---|---|---|---|---|---|
| batched r1 | 79.152 | 51.4 | 24.7 | 107.4 | 28.4 | 73,556 |
| direct r1 | 111.796 | 84.0 | 24.7 | 194.5 | 28.3 | 79,068 |
| batched r2 | 78.943 | 51.4 | 24.6 | 107.6 | 28.3 | 73,588 |
| direct r2 | 110.442 | 82.8 | 24.6 | 191.1 | 27.1 | 79,036 |

- **Whole block:** batched 79.0 s, all-direct 111.1 s (means of two runs). All-direct takes 1.406x as long: batching
  saves 32.1 s, 28.9% of the all-direct time.
- **Where it comes from:** the five chunk proofs, 107.5 s against 192.8 s summed (1.79x). The trie and the aggregate
  are the same in both.
- **Metered cost understates it:** the chunks' metered cost rises only 1.241x (§1), but their GPU time rises 1.79x. The
  §2 estimate, which scaled time by cost, said 1.11-1.13x for the block and is superseded by this table.
- **Repeatability:** the two runs of each variant agree within 1.3%.
- **This pod against 21.12's:** the batched time (79 s) is slower than 21.12's 52.3 s on another Workstation pod. The
  comparison here is within one pod, interleaved.

Files: `gpu_22.12.2026/` (summary, per-proof REPORT and verify logs, results.tsv, run.json without the boot text).

## Set-up

- **Engine and image**: the v1.0.2 release files, downloaded with `gh release download v1.0.2 -R hazync/hazync`, each
  checked against the release's SHA256SUMS.txt, whose signature checks (key 852C2B31). CPU `hazync-engine-x86_64-linux-gnu`
  (sha256 89251783...), core keys `hazync-keys-core.tar.gz`: image **f59101e1** (sha256(exe || vm)), key pin 69ed5f10...
  `host method-id` prints `f59101e1...` for both the release host and the host built from this branch.
- **The switch** (branch `exp/sig-direct-bench`, commit 320892a5, `prover/host/src/lz.rs` `bench_sig_hint`; kept on that
  branch, not on main, so the product host and its reproducible-build record stay as released):
  `HAZYNC_BENCH_SIG_DIRECT=1` writes every signature hint with valid = 0. The guest
  (`engine/guest/batch_ecdsa_ovm.rs`) then checks each verify directly, as it checks a signature whose hint is invalid:
  one 2-point MSM `u1·G + u2·Q` on OpenVM's curve chip, then the scheme's acceptance test on R. Nothing is deferred, so
  `finish()` has an empty batch. The change is host-only. The guest and the image id stay the same, and a hint is
  untrusted input either way.
- **Inputs**: the era benchmark's route (`engine/bench/era/make_inputs.sh build_one`): the same block file
  (`block_976379.json`, sha256 a5f3bcd5..., from /root/era-f59) and the same txcounts (e286e626...) as the f59101e1 era
  bundle; `libzync-hints`, then `engine-export` with the hints; cost-sized chunks (`HAZYNC_PROFILE_LAYOUT=cost`, at most
  16, target 9e8). Then every chunk and the trie are executed again with `hzengine execute` under the release keys.
  Script: `raw/run.sh`. hazync-coord, cores 8-15, nice 10.
- **Three runs**: `rel-batched` (the v1.0.2 release host, i.e. release behaviour), `my-batched` (this branch's host,
  switch off), `my-direct` (this branch's host, `HAZYNC_BENCH_SIG_DIRECT=1`).

## Checks

- `rel-batched` and `my-batched` are **byte-identical** in every exported file (all chunk inputs, chunk journals, chunk
  costs, trie input/journal, `agg.in`, `agg_collect.in`). With the switch off, this branch's host behaves like the release.
- **Same block result.** `my-direct` against `my-batched`: the chunk layout is the same (5 chunks, the same input ranges
  [0..1677) [1677..3182) [3182..4763) [4763..6488) [6488..8130), the same input sizes in bytes). Every chunk journal is
  identical, the trie input and journal are identical, and the aggregate's input stream `agg.in` is byte-identical
  (sha256 a18edb97... in all three runs). The aggregate therefore commits the same block result. Only the chunk inputs
  differ (the hint words), and so do the chunk costs.
- Each execution's journal equals the export's (`journal identical`), and no INVALID/REJECT appears in any guest log.
  The guest's own count (`batch:` line, `raw/*.results.tsv`):
  batched `deferred=8305 fallback=72 ok=true` (summed over the chunks; the hint producer also reports "8377 verifies, 8305
  valid, 72 left"); direct `deferred=0 fallback=8377 ok=true` ("8377 verifies, 0 valid").

## 1. Measured (execute mode, OpenVM metered cost and RISC-V instructions)

| part | inputs | verifies | batched cost | direct cost | direct / batched | batched instr | direct instr | direct / batched |
|---|---|---|---|---|---|---|---|---|
| chunk_00 | 1,677 | 1,783 (49 direct already) | 3,336,352,155 | 4,111,223,258 | 1.232 | 76,996,034 | 88,709,068 | 1.152 |
| chunk_01 | 1,505 | 1,605 (19) | 3,105,300,339 | 3,788,354,785 | 1.220 | 70,333,324 | 80,500,782 | 1.145 |
| chunk_02 | 1,581 | 1,613 (4) | 2,720,755,978 | 3,440,482,708 | 1.265 | 62,084,171 | 72,969,288 | 1.175 |
| chunk_03 | 1,725 | 1,734 (0) | 3,529,950,274 | 4,384,715,035 | 1.242 | 80,935,435 | 94,441,429 | 1.167 |
| chunk_04 | 1,642 | 1,642 (0) | 3,529,738,879 | 4,402,180,933 | 1.247 | 81,798,694 | 95,942,336 | 1.173 |
| **5 chunks** | 8,130 | 8,377 (72) | **16,222,097,625** | **20,126,956,719** | **1.241** | **372,147,658** | **432,562,903** | **1.162** |
| trie | | | 4,833,997,999 | 4,833,997,999 | 1.000 | 52,752,948 | 52,752,948 | 1.000 |
| chunks + trie | | | 21,056,095,624 | 24,960,954,718 | 1.185 | 424,900,606 | 485,315,851 | 1.142 |
| aggregate | | | not executable (below) | same input | | | | |

- **What batching buys, in chunk cost: 3.905 G of 20.127 G, i.e. 19.4% of the all-direct chunk cost** (all-direct is
  1.241x batched). Over chunks plus trie it is 15.6% (1.185x). In instructions: 14.0% of the all-direct chunk
  instructions (1.162x).
- Per signature moved from the batch to the direct path (8,305 of them): **+470,182 cost** and **+7,275 instructions** on
  average, net of the batch's own share. Per chunk this ranges from 430,677 to 531,329 cost (6,411-8,614 instructions).
  These figures are net: a direct MSM minus what the same signature cost inside the batch (its R check, transcript
  bytes, and its share of the final multi-scalar multiplication).
- **Chunks and segments.** The chunk count is 5 in both runs. The engine does not report segments in execute mode
  (`hzengine execute` prints cost and instructions only). The GPU prover sizes its segments itself, and the GPU run
  (§4) records them per proof in REPORT.txt.
- **The aggregate.** On the release image, `hzengine execute` of `agg.in` stops at `env::verify: no proof supplied`:
  the aggregate verifies its six child proofs in-guest, and execute mode has no proofs. With `--dry` it runs the whole
  block validation (swiftsync adds=4076 subs=5134, undo hash db002a65...) and then refuses to commit, so it prints no cost
  (`raw/ids_and_hashes.txt`). The Ruben runs got an aggregate cost only from metering images built with bench-noverify.
  So: **the aggregate's input is byte-identical in both runs and its validation work is the same. Its in-guest
  verification of the child proofs was not measured here.** Its GPU time is in the prepared GPU run.

## 2. Estimate of the GPU wall time (ESTIMATE, superseded by §0)

Reference (measured): `engine/results/era_f59101e1/ws_20261221`, the v1.0.2 release on one RTX PRO 6000 Blackwell
Workstation Edition, 21.12.2026, block 976,379 batched. Wall time **52.3 s**: leaves 32.5 s (5 chunks and the trie on 3
provers sharing the card: trie 20.8 s, chunks 10.5-18.9 s) and aggregate 17.6 s. Peak GPU memory 73,588 MiB.

Estimate for all-direct, assuming a chunk's proving time scales with its metered cost and the aggregate's time does
not change:
- scale the leaves by the leaf cost: 32.5 s x 1.185 = **38.5 s**;
- or replay the 3-worker schedule with each proof's time scaled by its own cost ratio (largest first: trie, c04, c03,
  then c00, c01, c02): the last leaf finishes at about 37.8 s against 31.3 s measured, so **about 39 s**.
- So the **all-direct wall time is about 58-59 s against 52.3 s batched**: +6-7 s, 1.11-1.13x. On this block batching
  would save about 10-11% of the all-direct GPU time. That is less than its 19.4% of chunk cost, because the trie
  (23% of the leaf cost) and the aggregate (a third of the wall time) do not batch signatures.

Why this is only an estimate: proving time need not be linear in metered cost when the mix of chips changes (direct
checks put more rows on the curve chip). The aggregate's in-guest verification was not measured. The three provers
share one card. And the run-to-run spread on this card was up to 1.10x between two runs of the old image
(era_f59101e1), which is the same size as the effect. Hence two runs of each, interleaved, in §4. The peak GPU memory
may rise: the direct chunks are 23-27% larger than the largest batched chunk.

## 3. The GPU step (run 22.12.2026: §0)

On hazync-coord, `/root/sigdirect/bundles/` (era bundle format: MANIFEST, blocks.tsv, export/<name>/):

| file | bytes | sha256 | contents |
|---|---|---|---|
| `batched.tgz` | 12,115,320 | a2f8d170e19478f73c884ac09c4930d044e59874ec422b935556a61cf3b19de9 | `h976379_batched`: the release host's export |
| `direct.tgz` | 12,115,426 | 7b148c930285c4a2e1d866d73278d7d243a006b2c86996ee19edfa4659607adb | `h976379_direct`: the all-direct export |
| `pod.tgz` | 48,460,007 | b99f821e2049e67a1725daf58a75127b5def8b39eec0c493d78014d1a7b44b7a | what the pod proves: batched_r1, direct_r1, batched_r2, direct_r2 |

Each has a `.sha256` beside it. Image f59101e1 is in every MANIFEST. `make_bundles.sh` refuses exports whose chunk
layout, chunk journals, trie journal or `agg.in` differ.

The runner: `engine/bench/sig_direct/gpu_run.sh` (a copy is also in /root/sigdirect/bundles/). It wraps the era
benchmark's `run_card.py` unchanged: one RTX PRO 6000 Blackwell Workstation Edition pod (SECURE, 1 GPU), the v1.0.2
release CUDA prover and keys checked against the signed manifest before anything runs, an untimed warm-up of the batched
export, then the four proofs in order through `prove_loop.sh` at the engine's defaults. Per proof it records wall time,
leaves and aggregate (REPORT.txt, with each chunk's time), peak GPU memory and mean utilisation (nvidia-smi every
500 ms), and the prover's peak RSS when the pod has /usr/bin/time. Every proof is verified on the pod and again
locally under the pinned key. It harvests with retries and sha256 checks before releasing the pod by its prefix,
under a hard budget and deadline. `summarize.py` then writes `summary.tsv` / `summary.md`. The RunPod key is on the
laptop, so it runs from there (header of gpu_run.sh). Without `--live` it does every check and rents nothing. Dry run on 22.12.2026 from the laptop: "checks passed: 4 blocks, image f59101e1, key pin 69ed5f10, NVIDIA RTX
PRO 6000 Blackwell Workstation Edition listed at $2.79/hr; the run stops by 36 min", nothing rented.

**Rental estimate (ESTIMATE):** proving about 4 x 55 s ≈ 4 min, plus a warm-up of about 1 min. The bundle upload is
47 MB, against 386 MB for the era run, whose upload took about 12 min. Add boot (prover and key download, CUDA runtime)
and harvest. The pod should live about 10-15 min: **about $0.50-0.70 at $2.79/hr**. Defaults: `BUDGET_USD=2`,
`MINUTES=40`.

## Files

- `raw/{rel-batched,my-batched,my-direct}.results.tsv`: per part cost, instructions, execute s, journal check, the
  guest's `batch:` line
- `raw/*.hints.log.txt`, `raw/*.export.log.txt`: the host's logs (engine INFO lines removed)
- `raw/ids_and_hashes.txt`: the guest batch lines, the aggregate attempt, the bundle hashes and MANIFEST, sha256 of every
  binary, key, block file and stream
- `raw/run.sh`: the measurement script as it ran
- `engine/bench/sig_direct/`: `make_bundles.sh`, `gpu_run.sh`, `summarize.py`

The work files on hazync-coord (/root/sigdirect: release files, exports, host build) were deleted after the run,
except `/root/sigdirect/bundles/`.
