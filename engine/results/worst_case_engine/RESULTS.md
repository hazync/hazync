# The worst-case quadratic-hashing block on the engine (03.12.2026, laptop, dev mode)

The block of worst-case/RESULT.md (commit 69002ab3): one ~1 MB transaction of 24,377 inputs, each spending a bare
6,644-byte script that makes 191 failing ECDSA checks with `SIGHASH_NONE`, so every check hashes about 1 MB of
transaction. Rebuilt here on regtest with Bitcoin Core 28.0's test_framework, accepted by Core 28.0 (`submitblock`),
then given to the engine guest through the command a prover runs (`libzync-prove-range h h`) in engine dev mode
(`HAZYNC_ENGINE_DEV=1`: every guest executed, nothing proved). Labels: **MEASURED** = printed by a run whose log is in
`logs/`; **ESTIMATED** = arithmetic on measured numbers, inputs stated.

## Answer

- **It does not fit. The engine cannot prove this block (MEASURED).** Every chunk carries its transaction's whole
  prevouts: here 24,377 scripts of 6,644 bytes, 161,960,788 bytes. A chunk of ONE input runs out of the guest's
  512 MiB (`ERROR: Maximum memory exceeded, program terminating.`), and so does a chunk of two. A chunk cannot be smaller
  than one input, so the host's out-of-memory re-split (#794) cannot help. The same transaction with 12,000 of these
  inputs (and light ones after them) fits: its one-input chunk is 82.2 MB of guest input and allocates 354 MB of heap.
  With 6,000: 42.3 MB in, 189 MB of heap. **ESTIMATED** from those two: the heap grows ~4.16 bytes per input byte, so
  the full block's chunk would need ~696 MB, and the most a chunk can take is ~100 MB of input, about 14,900 of these
  prevouts in one transaction.
- **Cost, if it fit (ESTIMATED from MEASURED samples):** **86.89 G engine cost per heavy input** (1.71 G instructions),
  linear in the number of heavy inputs to 0.012%. The full block's chunks: **2.118 x 10^15 (2,118 T)**. On one RTX PRO
  6000 Workstation Edition, at the rate of block 364,292 (also a ~1 MB legacy transaction whose cost is its sighash
  hashing): **~35-36 card-days (~$2,340-2,430 at $2.79/h)**; at the rate of tap_full, a one-chunk attack block,
  ~42-44 card-days. Against the previous prover's ~652 GPU-days (RESULT.md), about 15-19x less.
- **One input that cannot be split (382 checks, `unsplit_none`) fits and executes (MEASURED):** its chunk costs
  **185.77 G** (3.73 G instructions; with it 1,485 light inputs, ~1.3 G of it), 21.5 MB of heap. ESTIMATED **~4.5-5.5
  minutes on one RTX PRO 6000** (265-332 s at the two rates above).
- **Execute time:** the heavy chunks executed at 7.3-8.2 G cost/s on this laptop (MEASURED); one execution of the full
  block's chunks would be ~3.0-3.4 days (ESTIMATED), and dev mode runs each chunk three times (collect, hinted, dev).
- **At the host's defaults the host plans for 80 minutes first (MEASURED):** 4,773 s wall (70 min of host CPU) before
  the first chunk (16 chunks of 1,524 inputs), against ~2-3 min with a count split. Its cost model deserialises the
  transaction and its whole prevouts per input (`chunks.rs` cost_features / predicted_sig_ops / executed_script), so
  it is quadratic in the transaction's prevouts. Stopped there: that chunk carries the same 162 MB of prevouts.
- Core 28.0 accepted the full block in **1,009 s** here (16 threads, shared laptop; 506 s on hazync-coord's 16 cores
  in RESULT.md).

## Setup

- Laptop: WSL2, 16 threads, 8 GB RAM. Shared: another session's block fuzzer (its own hzengine, guest and bitcoind)
  ran from 19:56 on, so wall times are upper bounds; costs and instruction counts do not depend on the machine. Each
  run was watched (`watch.sh`: this run's own RSS, the system's available memory, C: free; `logs/mem*.log`). The
  largest run peaked at 4.5 GB (the host holding the full block plus the engine); the first watcher counted the
  whole system and stopped run 2 when the fuzzer started (`logs/run2.out`, `mem.log` 19:56:40); none_k24 was re-run.
- Binaries: the `libzync-hosts` artifact of the adversarial run 47116331319 on main bdfa3163 (no local build):
  `host_reg` (the regtest product host) sha256 d90b0832..., `hzengine` 83be7c44..., image `core-regtest-meter`
  (regtest + bench-noverify) id f95b61db..., guest.vmexe 247239da... (`logs/binaries.sha256`). 512 MiB guest memory
  (`openvm.toml`: pointer_max_bits 29), the sha2 extension configured.
- Chain: `worst.py` (this directory; worst-case/worst.py of 69002ab3 with the engine's env, the RISC Zero settings
  removed, no mem coins, and the full block's heavy coins on the same chain). 110 blocks, one block of 24,600 light
  coins, then 247 blocks of 99 heavy NONE coins each (the first 99 with their own 191 keys, the rest sharing one
  set; Core keeps no key memo, and every check fails), to height 358 in 68 s. The anchor is the guest's own state at
  358 from genesis (the regtest image, dev mode, ~20 min). Every case is block 359 on it; Core accepted each, then I
  invalidated it for the next.
- Runs: `run.sh` (worst.py's guest stage: the host's defaults, i.e. the engine chunker, at most 16 chunks of ~0.9 G
  predicted cost) and `hostrun.sh` (the host on one case with chosen HAZYNC_* settings, `logs/*.env`). Costs: the
  engine's `execute:` lines (cost, instructions) paired with its work-dir logs (`HZHEAP`, the guest's input size) by
  `parse.py`; `logs/<case>_executions.tsv` has every execution.

## MEASURED: the sample blocks (engine defaults)

All one ~1 MB transaction; heavy inputs first, then light (bare OP_TRUE) ones to fill the block. "chunks" = the chunk
proofs' sum (the hinted executions, which are what is proved); the collect pass costs ~11% more on heavy inputs.

| case | Core 28.0 | chunks | guest | chunk cost | instructions | trie | aggregate | largest chunk | chunk heap | wall |
|---|---|---:|---|---:|---:|---:|---:|---:|---:|---:|
| light_only (24,374 light) | accept, 0.14 s | 13 | accept | 25,646,769,359 | 605,156,768 | 2,770,531,154 | 5,040,022,091 | 5,447,168,330 | 21.3 MB | 399 s |
| none_k8 | accept, 0.45 s | 14 | accept | 720,669,942,140 | 14,248,225,419 | 2,772,530,971 | 5,378,551,527 | 443,049,917,736 (5 heavy) | 21.0 MB | 761 s |
| none_k24 | accept, 0.89 s | 16 | accept | 2,110,881,180,478 | 41,537,307,004 | 2,774,838,891 | 5,378,790,290 | 535,395,327,483 (6 heavy) | 21.9 MB | 1,333 s |
| unsplit_none (1 input, 382 checks) | accept, 0.68 s | 13 | accept | 206,095,523,776 | 4,192,655,326 | 2,754,137,632 | 5,347,507,510 | 185,770,443,894 (the input + 1,485 light) | 21.5 MB | 791 s |

- Per heavy NONE input: (none_k24 − none_k8) / 16 = **86,888,202,396**; (none_k8 − light_only) / 8 = 86,877,896,598.
  Instructions 1,705,567,599 / 1,705,383,581. Per check (/191): **454.9 M cost, 8.93 M instructions** (RISC Zero:
  11.25 M user cycles per check, RESULT.md).
- Heavy chunks executed at 7.3-8.2 G cost/s here (none_k8 c00 443 G in 61.1 s; none_k24 c00 535 G in 66.0 s).
- The guest's verdict matched Core's on every sample. The aggregate's heap (45.7 MB) is the largest of any execution.

## MEASURED: the full block and the memory bracket

The full block (`full_none`: 24,377 heavy inputs, 999,707 bytes, weight 3,998,720) and two blocks of the same shape
with 6,000 / 12,000 heavy inputs then light ones (`none_k6000`, `none_k12000`). Core 28.0 accepted all three (1,009.25
s, 233.35 s, 504.39 s). The host at its defaults (`full_none_default`, no HAZYNC_CHUNKS) printed its first chunk, inputs 0..1524 of 16, after
4,773 s (`logs/f2timer.out`; then stopped). The guest runs below are `HAZYNC_CHUNKS=<inputs> HAZYNC_CHUNK_PACK=count` (one input per chunk;
the full block at 24,376 gives two) and were stopped once the first chunk's collect run had ended: the rest of each
block was not run.

| block | first chunk | guest input | outcome | heap allocated | cost (collect) | wall |
|---|---|---:|---|---:|---:|---:|
| none_k6000 | 1 heavy input | 42,335,696 B | executed | 188,686,384 B | 115,550,826,838 | 86.0 s |
| none_k12000 | 1 heavy input | 82,205,696 B | executed | 354,442,384 B | 126,726,686,554 | 51.9 s |
| full_none | 2 heavy inputs (inputs 0..2) | ~164 MB (ESTIMATED) | **Maximum memory exceeded**; so did 2..4 and 4..6 | - | - | - |
| full_none | 1 heavy input (inputs 0..1) | ~164 MB (ESTIMATED) | **Maximum memory exceeded** (after 8.0 s of metered execution) | - | - | - |

Logs: `logs/engine/*_collect_*.log` (the guest's own log of each first chunk), `logs/<run>.log` (the host's).

What it means: in one transaction, every chunk re-reads the whole transaction's prevouts, and the guest's memory grows
with them (~4.16 heap bytes per input byte here), whatever the chunk's own inputs do. So the limit is per
transaction, not per chunk; splitting never helps. The constructions in RESULT.md put their weight in the scripts'
signature checks; this one fails on the scripts' SIZE, which those checks only carry along. A bare scriptPubKey can be
10,000 bytes and the block that creates it pays only its bytes, so a cheaper block could likely reach the same failure
without any signature work (NOT TESTED). The ingest itself costs ~0.28 G per MB of chunk input (ESTIMATED from the two
fitting rows: (126.73 G − 115.55 G) / 39.9 MB).

## ESTIMATED: proving cost if the memory allowed it

- Chunks: 24,377 x 86,888,202,396 = **2,118,073,709,810,339** (+ trie and aggregate ~8 G, + the per-chunk ingest:
  ~46 G per chunk at ~164 MB, ~0.7 T at 16 chunks).
- Card time, scaled from two blocks whose engine cost and RTX PRO 6000 time are both measured:
  - **block 364,292** (a ~1 MB legacy transaction, its cost the same sighash hashing): 109,417,851,990 engine cost
    (engine/results/cost_model_scripts, 16 chunks, metering image keys-ch) and 156 / 162 s on one RTX PRO 6000
    Workstation Edition (engine/results/era_benchmark, two runs, image bc8ee16a): 1.426-1.481 s per G, so
    **3.02-3.14 M card-seconds = 35.0-36.3 card-days, $2,340-2,430 at that run's $2.79/h**.
  - cross-check, **tap_full** (one chunk, one big tapscript input): 207,857,104,851 cost, 1,177 s on one A40
    (engine/results/q7_attack_blocks); A40 to PRO 6000 WS by 364,292's two times (513 s against 156-162 s):
    1.72-1.79 s per G, so 42-44 card-days.
  - So **~35-44 RTX PRO 6000 card-days, ~$2,300-2,900**. The engine's chunker stops at 16 chunks (`HAZYNC_CHUNKS`
    default): each would be ~132 T, ~2.2-2.7 days on one card, so ~2-3 days wall on 16 cards. More chunks shorten the
    wall at ~46 G of ingest each; the floor is one input, ~87 G, ~2-2.6 min.
  - Both rates are whole-block averages, fixed costs included, on images a few days older than this one; the cost
    unit is the engine's metered cost, and these two blocks' rates agree within ~20% (hashing; script work). Memory-heavy work proves slower per unit (mem_k1140: 848 G in 1,484 s on two PRO 6000s, including the
    host's export), so this is not a bound.
- The unsplittable input: unsplit_none's chunk, 185,770,443,894 (the input and 1,485 light inputs): 265-275 s at the
  364,292 rate, 320-332 s at the tap_full rate.

## Not covered

- Proofs (dev mode proves nothing; the metering image skips in-guest verification of children).
- The full block's later chunks and its aggregate: not run (each chunk runs out of memory first; at 3 days per
  execution pass the whole block would not have been run here anyway).
- What the host does after its default chunks run out of memory: not run. From the source (lz.rs, the #794 re-split),
  it re-splits each chunk by cost until single inputs, which also run out of memory (measured above), and then fails.
- The exact chunk input size of full_none: not printed before the guest stopped; ~164 MB is the two measured inputs'
  slope (6,645 more bytes of input per heavy prevout in place of a light one) carried to 24,377.

## Files

| file | what |
|---|---|
| worst.py, timed.py | the chain and the cases (69002ab3's, adapted as above); timed.py unchanged |
| run.sh, hostrun.sh | the guest stage on the engine; the host on one case with chosen settings |
| parse.py | one row per engine execution: name, wall, cost, instructions, heap, input bytes |
| watch.sh, stamp.sh, f2timer.sh, f2timer2.sh | the memory/disk watcher, a line-change timestamper, the default-path timer (the first, 45 min cap, replaced by the second, 2 h) |
| logs/run1..5.out | worst.py's output: chain, Core verdicts and times, guest verdicts with TIMED lines |
| logs/<case>.log, logs/<case>_executions.tsv | each case's host output (INFO lines dropped) and its executions |
| logs/engine/ | the guest's own log of the first chunk of the full block (1 and 2 inputs) and of k6000 / k12000 |
| logs/mem*.log, logs/stamps.log | the watchers' samples; when each host line appeared |
| logs/binaries.sha256, logs/blocks.sha256 | the binaries and the case blocks' JSON (block_359.json; not committed: 25-330 MB) |
