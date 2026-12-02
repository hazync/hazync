# RISC Zero v0.27.1 vs the release engine, same card (01.12.2026)

For the v1.0.0-beta.1 notes: the speed-up the release itself brings, measured with the exact binaries on both sides.

## What ran

| | RISC Zero (today's release) | engine (the beta) |
|---|---|---|
| prover | v0.27.1 `hazync-host-x86_64-linux-gnu-cuda` 5c858a53 (sha from v0.27.1's SHA256SUMS.txt, signature GOOD by 777FE81F...B928), image 46666b6f | `hazync-engine-x86_64-linux-gnu-cuda` 5c055f58 = reproduce/hzengine.expected (freeze/publish and freeze/genesis-verdict) |
| image / key | 46666b6f (the board's image) | core b65280b6, pin 550a26cf (reproduce/engine-release.tsv) |
| blocks | `libzync-hints`, `prove-chunk` x N (16-chunk cost layout), `agg-chunks`, as engine/scripts/pod/run_multi.sh did on 24.11 | `hzengine prove-block` at the defaults on the product host's `engine-export` (era loop, engine/bench/era/prove_loop.sh) |
| timed | chunk proofs + aggregation (hints on the CPU before, not counted) | prove-block, whole (its inputs exported before, not counted) |
| checked | agg-chunks' own check: "succinct receipt VERIFIED" under 46666b6f (verify-any needs the board's state before the block, which a standalone run has not) | `hzengine verify` under the pinned key, and `pack` (the readers' HZE1 file) |

Both provers ran on the SAME pod, one after the other (engine first), one block at a time.
Pods: RTX PRO 6000 Blackwell Workstation Edition zgf5ame1q8013z ($2.79/hr) and RTX A6000 bb5olnba4q4c6h ($0.69/hr),
RunPod secure cloud. Scripts: engine/bench/release_compare (launch.sh, pod/setup.sh, pod/run_rc.sh); inputs built on
hazync-coord (era make_inputs.sh build with the published core keys, the release product host e16e8289 and the release
CPU hzengine 83be7c44; 976,379's export is byte-for-byte the GPU gate's fixture: same chunk cost 16,342,837,352).

## Blocks

| card | block | RISC Zero v0.27.1 | engine (beta) | faster |
|---|---|---|---|---|
| RTX PRO 6000 Blackwell Workstation Edition | 130,000 | 94.0 s | 8.6 s | **10.9x** |
| RTX PRO 6000 Blackwell Workstation Edition | 741,000 | 200.8 s | 13.5 s | **14.9x** |
| RTX PRO 6000 Blackwell Workstation Edition | 962,000 | 577.9 s | 49.2 s | **11.7x** |
| RTX PRO 6000 Blackwell Workstation Edition | 976,379 | 669.2 s | 53.4 s | **12.5x** |
| RTX A6000 | 130,000 | 176.7 s | 18.0 s | **9.8x** |
| RTX A6000 | 741,000 | 404.2 s | 28.8 s | **14.0x** |
| RTX A6000 | 962,000 | 1,336.5 s | 120.2 s | **11.1x** |
| RTX A6000 | 976,379 | 1,559.0 s | 134.1 s | **11.6x** |

Every number is a verified proof (engine: `hzengine verify` OK and `pack` under key pin 550a26cf, all eight; RISC Zero:
agg-chunks' "succinct receipt VERIFIED", all eight). Raw: pro6000_ws/ and a6000/ (out/ovm/times.tsv, out/r0_times.tsv,
each block's logs, the engine's HZE1 files).

- **The speed-up on the release binaries is 10-15x per block**, on both cards; the two big recent blocks (962,000 and
  976,379, ~8,000 inputs each) 11-12.5x.
- RISC Zero today reproduces 24.11's A6000 run of the released v0.26.0 host (same image 46666b6f): 176.7 / 404.2 /
  1,336.5 / 1,559.0 s vs 179 / 414 / 1,385 / 1,658 s (engine/results/gpu_a6000_multiblock). The engine is up to 2.2x
  faster than on 24.11 (then 19 / 54 / 254 / 289 s at its best layout; today 18.0 / 28.8 / 120.2 / 134.1 s): the speed
  rounds since, on the frozen image. 130,000 (10 inputs) is no faster: its time is the fixed per-proof cost.
- GPU memory, peak (nvidia-smi): engine 15-74 GB on the PRO 6000 and 14-40 GB on the A6000 (it sizes its segments to
  the card); RISC Zero 24 GB on the PRO 6000 and 21 GB on the A6000 (peak_mib in the times files).
- `verify-any` (v0.27.1's board check) refused every RISC Zero receipt with "the state before block h is unknown here":
  it needs the board's leaf bundle or state file, which a standalone run does not have. Not a fault of the proofs.

## The header chain (genesis..975,278, one proof)

| | RISC Zero | engine | ratio |
|---|---|---|---|
| RTX PRO 6000 Blackwell Workstation Edition | 5,969.5 s (99.5 min) | 277 s (4.6 min) | **21.5x** |

Not re-run today, both sides already measured with released images on this card model:
- RISC Zero: v0.27's published headers image de54b94f, 15.11.2026, pod 9avubg2jpss4i2
  (experimental/libzync-bench/headers/RESULT_gpu_whole_chain_mmr.txt: prove 5,969.5 s, end hash and MMR root = the node's).
- engine: the frozen headers image 77d89201 (pin 85606113) with this release's hzengine 5c055f58, 01.12.2026 10:24 CET, pod
  edz5krppur0hsq (the GPU gate's `hdr` fixture: stream sha256 4bb7efca = engine/gpu-gate/SHA256SUMS
  headers_0_975278.stream); `hzengine prove` 277 s; verified here under the pinned key (verify OK, journal 20bb754b,
  the chain state verified on 28.11.2026). Files: header_chain_engine/.
Re-proving RISC Zero's header chain today would have cost ~$5.30 to re-measure the same image on the same card model.

## Spend

$2.17 in all (RunPod balance $15.07 before, $12.90 after): the PRO 6000 pod 16:50-17:21 CET ($2.79/hr), the A6000 pod
16:50-17:57 ($0.69/hr). No pod left (`myself.pods` empty, spend $0/hr). The header chain's engine run this morning was
the GPU gate's (~$0.27), not counted here. RISC Zero's header chain was not re-run on either card (see above); on the
A6000 it was not measured, so that card has no header-chain ratio.
