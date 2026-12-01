# The era benchmark runner

The same ~55 mainnet blocks proved on several GPU cards, one pod per card, plus CPU-only times for a few of them on our
own box: the numbers for the public benchmarks page and the paper. The block list is
`engine/results/era_benchmark/PLAN.md` (approved 30.11.2026), with the CPU-only section approved the same day. Only
measured numbers are published; this runner's job is to make the measuring safe, comparable and cheap. Written
30.11.2026. Nothing here has rented a pod yet.

## Files

| file | where it runs | what it does |
|---|---|---|
| `blocks.txt` | | the fixed blocks of the plan, each with its reason (36) |
| `pick.py` | hazync-coord | era windows, a sampled scan of each one, the heaviest picks, the seeded random draw, the retarget context a block file needs |
| `make_inputs.sh` | hazync-coord | block JSON, hints and `engine-export` per height; one bundle for every card |
| `run_card.py` | anywhere with the RunPod key | one card: plan, rent, boot, prove, harvest, release, verify here |
| `pod_boot.sh`, `prove_loop.sh` | the pod (prove_loop also on a CPU box) | boot checks; the timed prove loop |
| `cpu.sh` | hazync-coord | CPU-only proving (the Windows app's no-GPU path) |
| `collect.py` | anywhere | many runs into one table (CSV + JSON), each number with its source file and line |
| `test_run_card.py` | anywhere | the selftest: no network, no money |

## 1. The inputs (hazync-coord, spends nothing)

```
cd /root/era-agent      # or any work dir with room: a bundle of ~55 blocks is a few GB at most
export WORK=$PWD HOST=<product host built at the benchmark's commit> HZENGINE=<hzengine, CPU build> KEYS=<image keys>
bash engine/bench/era/make_inputs.sh txcounts     # getchaintxstats pairs to the tip, ~6 s
bash engine/bench/era/make_inputs.sh pick         # samples every era window: ~3,300 getblock calls at STRIDE=144
bash engine/bench/era/make_inputs.sh build engine/bench/era/blocks.txt $WORK/picks.tsv
bash engine/bench/era/make_inputs.sh bundle era.tgz engine/bench/era/blocks.txt $WORK/picks.tsv
```

Every step is resumable (a built block is kept, the sample cache is appended to). Everything runs under
`taskset -c $CPUS nice -n $NICE` (default 8-15, 10: CI owns cores 0-3 on that box).

- **The block file.** `prover/tools/mkblock.py` from the node, then `pick.py fix-block` adds the retarget context
  (`epoch_start`, `prev_time`, `prev_bits`) that mkblock leaves out; without it 419,328 and 481,824 failed in
  `engine/results/edge_blocks`. It is correct at every height and needed at four of the plan's (2,016, 419,328, 481,824,
  709,632).
- **The export** is era.sh's route: `libzync-hints`, then `engine-export` with the hints, executed on the engine under
  `KEYS`. The chunk layout is the engine's default (cost-sized, at most 16). It records the inputs, the chunks, the
  predicted cost, the engine cost of every chunk and the aggregate's execution ("block validation cycles").
- **KEYS must be the image the pods prove under**: prove-block compares every journal with the export's. The bundle's
  MANIFEST records the image id (sha256 of exe and vm in `image.json`), and run_card.py refuses a bundle of another image
  before it rents anything.
- **The host.** A product host from before CUTOVER C8 writes RISC Zero's METHOD_ID into `method_id`; prove-block replaces
  it with the proving image's id either way, and the MANIFEST says so in a `note` line. For the published run I build the
  host at the benchmark's commit.
- **The heaviest.** `pick.py stats` reads every STRIDE-th block (default 144, about one a day) of each era window
  (2015-2017, 2021-2023, 2024-2026, by median time past) with `getblock <hash> 3`, and `pick` takes the largest by
  non-coinbase inputs, by weight and by signature-operation cost (consensus counting, BIP141: legacy x4, P2SH x4,
  witness v0 x1, taproot 0) in each window. A block that wins twice is listed once with both reasons. These are the
  heaviest **of the sampled blocks**, not of every block.
- **The random ten.** One uniform height in each of ten equal slices of [1, tip], from `random.Random(SEED)`; the seed
  (default 30112026) and the tip go into picks.tsv, so anyone can draw them again. A draw that hits a fixed or heaviest
  block is drawn again in its slice.
- **Not in the bundle: the adversarial blocks** (`engine/results/q7_attack_blocks`). They are regtest blocks and prove
  only under a regtest image; see "Decisions" below.

## 2. The plan (spends nothing)

```
python3 engine/bench/era/run_card.py plan [--bundle era.tgz] [--cuda-arch 61,70,75,80,86,89,90,120]
```

It reads RunPod's GPU catalogue (GET only) and prints, per card: the compute capability, the listed secure price, the
stock, an **estimate** of the hours and dollars, and a suggested cap (1.5x the estimate). The estimate is labelled one:
15 minutes of pod overhead plus every block at that card's measured time for 976,379, each "heaviest" block at 3.1x
(364,292 against 976,379 on one PRO 6000, 25.11.2026). A card with no measurement is priced as the slowest measured card
(the A6000) and says so. A card with no listed price is shown as refused.

## 3. One card (spends money: only with --live)

```
python3 engine/bench/era/run_card.py run --card "NVIDIA A40" --bundle era.tgz --budget-usd 4 --minutes 300 \
    --release vX.Y.Z --live
# until a release exists: a local CUDA build (reproduce/hzengine-release.sh) and its keys
python3 engine/bench/era/run_card.py run --card "NVIDIA A40" --bundle era.tgz --budget-usd 4 --minutes 300 \
    --engine-bin out/hazync-engine-x86_64-linux-gnu-cuda --engine-build out/HZENGINE_BUILD \
    --keys <image keys> --verifier out/hazync-engine-x86_64-linux-gnu --live
```

Without `--live` it does every check and stops. The checks, all before a cent is spent: the bundle (safe members, its
image equals the keys' image), the source (release: the manifest's signature with gpg, the key tarball and the CPU
hzengine checked against it; local: the key file derived from the keys must be the keys' vk.bin, `--vk-pin` must agree),
the binary's CUDA architectures cover the card, the card id is in the catalogue, the catalogue lists a price.

Then: one pod (1 GPU, SECURE cloud, 80 GB disk) named with the run's unique prefix `hz-era-<time><random>-`. The run
stops at the shorter of `--minutes` and the budget at the pod's own price (fold_rent's margin keeps room for the
teardown). `pod_boot.sh` must print SHA_OK, KEYS_OK, CUDART_OK, BUNDLE_OK and GPU_OK (a warm-up proof of the first block,
not timed) or nothing is proved. `prove_loop.sh` then proves every block in the bundle's order (ascending height) at
the engine's defaults, and records per block: wall time, leaves and aggregate (from REPORT.txt), peak GPU memory and
mean utilisation (nvidia-smi every 500 ms), the proof verified on the pod, and the proof packed as the readers' file
(`.hze`, with its key pin). Each finished block is fetched as it finishes; in the teardown everything is fetched again
(4 tries, sha256 checked) BEFORE the pod is released by its prefix. After the release, every `.hze` is verified here
with the local hzengine under the keys whose key file is the pin.

The run directory holds `run.json` (pod, price, every step with its time, the release result, the estimated spend),
`results.tsv` (one line per block, a block not reached says so), and `pod/out/` (the harvest).

## 4. CPU only (spends nothing; hazync-coord)

```
KEYS=<image keys> HZENGINE=<CPU hzengine> bash engine/bench/era/cpu.sh era.tgz /root/era-agent/cpu [name...]
```

Without names: the lightest block with a chunk, the median and the heaviest by the export's chunk engine cost
(HEAVY=0 drops the heavy one). Same loop, same columns; the peak is the prover's resident memory. ⚠ That box is shared:
a time taken while other jobs use the same cores is a smoke test, not a number to publish (`device.txt` records the
load at the start).

## 5. The table

```
python3 -I engine/bench/era/collect.py <run dir>... --out era_table
```

`era_table.csv` (one row per card and block, with the source file and line, and the block's REPORT.txt),
`era_table_seconds.csv` and `era_table_usd.csv` (block x card) and `era_table.json`. A number appears only for a block
that proved and verified under the pinned key; the rest are listed with their status. Dollars per block = the pod's own
$/hr x the block's wall time. Runs of different images are refused as one table.

## Selftest

```
python3 engine/bench/era/run_card.py selftest
```

With fakes and no network: an unknown price refuses (in the catalogue, and a pod that reports none is released before
anything runs on it); the budget and the deadline each end the run; the pod is released by its prefix on every exit
path (done, boot refused, an exception, a signal mid-run, a create whose answer was lost) and other pods are never
touched; the harvest runs before the release and retries a bad copy; a second signal during the release does not cut
it short; the proofs here are checked only under the pinned key. `pod_boot.sh` and `prove_loop.sh` run on a simulated
pod (fake nvidia-smi and hzengine). Then each of eight controls breaks one decision, and the selftest requires every one
of them to fail.

## Tested 30.11.2026 (nothing rented)

- the selftest: every check passes, all eight controls fail.
- `plan` against the live catalogue (prices and stock as listed that day; the estimate as labelled above).
- `make_inputs.sh` on hazync-coord (keys-ch, the box's product host of 26.11): txcounts to 978,201 in 6 s; blocks
  1,000, 50,000 and 100,000 built (exports 29 s, 31 s, 42 s) and bundled (20 KB).
- `pick.py stats` + `pick` at STRIDE=20000 (25 sampled blocks, a test of the code path, not the real pick): 36 s, so
  about 1.5 s a block; the real stride 144 (~3,300 blocks) is about 80 minutes. Era windows by median time past:
  336,866..501,965, 663,918..823,790, 823,791..tip.
- `cpu.sh` on block 100,000 (3 inputs, 1 chunk; the CPU hzengine of /root/hzb28/B, cores 8-15 at nice 10 while another
  job used the same cores, so NOT a number to publish): proved in 1,154 s wall (leaves 494.7 s, aggregate 588.7 s),
  verified on the box, and verified again by `run_card.verify_here` under the pinned key (and refused under another pin).
- `run_card.py run` without `--live` on hazync-coord with that CUDA build: refused an H100 (no sm_90) before anything
  else; for an A40 every local check passed up to the RunPod key.

## Decisions (the user's)

- **The adversarial blocks**: they need a regtest image and a regtest export, so they are a second bundle under a
  second image (the run would boot with the regtest keys), or a separate run. Left out until decided.
- **H100 / H200 need sm_90**: the local CUDA build on hazync-coord (/root/hzb28/B, 28.11) was made for 61,70,75,80,86,
  89,120; the release script now pins 90 as well. A run on those cards needs a build with 90 (the plan flags it, the
  runner refuses it).
- **24 and 32 GB cards** (RTX 4090, 5090): the engine runs one prover on a card under 40 GB; nothing has been measured
  on them, so the heavy blocks may be slow or run out of memory. The runner records that per block and goes on.
