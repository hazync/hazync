# The board on the engine: every path, ready or not (ROADMAP 3.2, 28.11.2026)

Start: Gate 3's dry run (engine/results/board_dryrun, 27.11.2026). The real coordinator and a real worker proved, folded
and anchored mainnet 1..8 on the engine on hazync-coord's CPU, configured by environment only. This file lists every
path of the board, the worker, the sponsor bot and the spine, and whether it is ready for the engine. Line numbers are
at engine/openvm, 28.11.2026.

How the engine is selected: the product host (`HAZYNC_HOST`) is the engine's driver. `HAZYNC_ENGINE` (hzengine) +
`HAZYNC_ENGINE_KEYS` (the image's key dir) make it prove on the engine; `HAZYNC_ENGINE_VK` + `HAZYNC_ENGINE_VK_PIN` make
it verify HZE1 under the pinned key and report the engine image as its `method-id` (prover/host/src/engine_backend.rs
l.34-41, l.342-366). Nothing in the Python names a prover: every proof operation is a host command.

## Ready (measured in the dry run, or by the tests below)

| path | where | how it works on the engine | evidence |
|---|---|---|---|
| submit verification (a range) | coordinator/server.py l.1267-1308 | `host verify-any <file> <lo> --check-end`: HZE1 under the pinned key; refusal classes from lz_coord.rs `engine_refusal` | board_dryrun: 8 leaves + 7 folds accepted; refusals table |
| spine verification | server.py l.1381-1417 | `host verify-any <spine> 1 --check-end` | board_dryrun: spine [1..8] |
| /api/meta method_id | server.py l.4699-4710 | `host method-id` = the engine image (from HAZYNC_ENGINE_VK) | board_dryrun: c7fe0eb8... |
| genesis tip | the unit's GENESIS_TIP | same value as the libzync board (same state layout) | board_dryrun |
| worker: prove a block | coordinator/hazync l.1021-1070 (`prove-range-bridge`) | the host proves through hzengine | board_dryrun: blocks 1..8 |
| worker: segment ladder | hazync l.598-622 | `seg-po2` answers `engine`: one attempt, no ladder | test_worker_engine.py 1-3 |
| worker: fold | hazync l.1994-2069 (`fold-range`) | engine join, mode 18 | board_dryrun: 7 folds |
| worker: spine | hazync l.2102-2170 (`fold-range` on a libzync board) | engine join from [1..N] | board_dryrun: 4 steps |
| spine loop | coordinator/hazync-spine-loop.sh | runs `hazync-worker spine`; env passes through | (no engine-specific code) |
| spine offsite verifier | deploy/libzync/hazync-lz-verify-spine.sh | `host verify-any <spine> 1`, env passes through | (the unit needs the VK env: see below) |
| check-proofs | coordinator/check-proofs.py | hashes and verify records | board_dryrun: 15 of 15 |

## Closed here (28.11.2026)

| gap | fix | test |
|---|---|---|
| run-workers.sh did not check the engine's settings: a missing key file failed each block in turn after a claim; a relative HAZYNC_ENGINE path broke in the workers' directories (the 2026-11-12 HAZYNC_HOST bug) | engine preflight: HAZYNC_ENGINE executable and made absolute, HAZYNC_ENGINE_KEYS required with sdk.pk, agg.vk, openvm.toml, guest.vmexe, baseline.json | shellcheck -S warning; test_worker_device.py (the launcher's smoke paths) passes |
| the worker treated an engine box that cannot prove at all (hzengine cannot load libcudart.so.12; no key directory) as an ordinary failure: claim, fail, claim the next | both join the box-fatal list: EX_CONFIG on the first attempt, run-workers stops the loop | test_worker_engine.py 4 (control: fails) |
| the sponsor bot could only boot RISC Zero CUDA pods (hazync-host-...-cuda) | HAZYNC_SPONSOR_ENGINE=1: the release's CPU host + hzengine CUDA + hazync-keys-core.tar.gz from the signed manifest; keys unpacked; no CUDA runtime installed (hzengine's is static, 02.12.2026): CUDART_OK = `ldd hzengine` resolves every library and the driver's libcuda.so.1; engine.env sourced by the smoke and every work list; boot requires SHA_OK, KEYS_OK, CUDART_OK, GPU_OK and the engine image id | test_sponsor_engine.py (a simulated pod; controls --control and --control-ldd: fail) |
| no coordinator unit for the engine board | deploy/engine/hazync-engine-coordinator.service: the libzync unit's settings on port 8920, its own dirs, the engine prep's leaves, the VK and pin from /etc/hazync-engine/board.env. NOT installed | - |

## Open: needs a GPU, the box, or a decision

| gap | why it is open | needs |
|---|---|---|
| hzengine's Linux CUDA release binary and what it links | **CLOSED 29.11.2026**: the reproducible release build exists (reproduce/hzengine-release.sh, hashes in reproduce/hzengine.expected) and links the CUDA runtime STATICALLY (the recipe's static cudart): `objdump -p` of a release CUDA build (f088e6df; the link recipe unchanged since) NEEDS only libcuda.so.1 (the driver), libstdc++, libgcc_s, libm, libc. The pod needs an NVIDIA driver, not a CUDA 12.9 runtime: the boot's runtime install was not needed by hzengine, and the real-pod boot (02.12.2026, A40: `ldd` shows libcuda.so.1, no libcudart) confirmed it; sponsor_bot's engine boot no longer installs it, and CUDART_OK now checks hzengine's `ldd` instead (tip_engine.py's own boot installs it only if `ldd` says libcudart is missing). The driver version a CUDA 12.9 static runtime needs is not measured here | the real-pod boot |
| the CUDA archs of the release build | **CLOSED 29.11.2026**: 61,70,75,80,86,89,90,120 (Pascal to Blackwell, sm_90 for H100), and the release build refuses itself unless every module holds each (gpu_code_archs, a7dd3613); PTX for the newest is in too. The fleet's sm_86 / sm_89 / sm_120 are covered | - |
| the engine pod boot on a real pod | **CLOSED 02.12.2026**: sponsor_bot's engine boot.sh + want.txt for v1.0.0-beta.1 ran once on a real NVIDIA A40 (driver 595.112.07, sponsor_bot IMAGE, $0.59/hr, 32 s boot, about $0.01): SHA_OK, KEYS_OK, CUDART_OK, GPU_OK and MID=b65280b6... (the published core image) as whole lines, boot_accepted. hzengine on the pod links no libcudart (only libcuda.so.1), so the CUDART step is not needed there. Finding: prepare() refuses the tag v1.0.0-beta.1 (its `v\d+.\d+.\d+` check) and releases/latest skips pre-releases (engine/results/pod_boot_real) | - |
| the board at scale | 3.3's prep data (the whole chain in format 2) is at about block 377,000; the board's every-block leaf bundles are a separate paced pass | 3.3 done, then a GPU dry run (Gate 3) |
| an engine-to-engine handover on the board | `verify-any` takes a zero lineage only (board_dryrun) | a published second image |
| fold_rent.py, the tip controller (tip_*.py) | CLOSED 28.11.2026 for the engine: fold_rent.py folds through the CPU host + hzengine under engine.env on an engine pod (its --compare swaps in the CPU hzengine, sha-verified); the engine tip path is coordinator/tip_engine.py (ONE multi-GPU pod, sponsor_bot's engine boot; test_tip_engine.py); tip_driver.kill_provers(engine=True) stops hzengine + the driver host. tip_smoke / tip_runner / tip_fleet stay the RISC Zero multi-card path (seg-serve), unchanged | 3.1: the live GPU run (STAGE3.md 3.1 plan) |
| the offsite spine units (hazync-lz-offsite-spine*.service) and check units | **WRITTEN 02.12.2026, not installed**: coordinator/deploy/engine/hazync-engine-offsite-{spine,proofs}{,-b2}, -check-{spine,proofs,reorg} (.service/.timer, the libzync schedules) and hazync-engine-verify-spine.sh. No script needed a change: hazync-offsite-proofs.py uses --method-id only as the bucket prefix (now spine-b65280b6/, proofs-b65280b6/, beside the RISC Zero 46666b6f ones); check-spine.py already reads the engine verifier under HAZYNC_ENGINE_VK/_PIN; check-proofs.py and the verify-spine wrapper pass board.env's key to `host verify-any`; check-reorg reads the database only. scripts/check-versions.sh 9b holds the units' image to engine-release.tsv's core mainnet id. Left: (1) hazync-engine-coordinator.service sets no HAZYNC_LZ_STATE_DIR, so its reorg backstop never runs and hazync-engine-check-reorg would page STALE until it does; check-proofs has no state dir either, so a range whose leaf bundle is pruned would fail: both wait for the engine board pass (below, "the board at scale"); (2) /opt/hazync-engine/bin/hazync-verify (the release's hazync-verify-x86_64-linux-gnu) and /usr/local/sbin/hazync-engine-verify-spine are not placed by install.sh | the board pass's state dir in the coordinator unit, then install with the board (deploy) |
| the sponsor pod image | runpod/pytorch:2.4.0-py3.11-cuda12.4.1-devel-ubuntu22.04 (sponsor_bot.py IMAGE) stays; the CUDA 12.9 runtime is added at boot. A CUDA 12.9 image (runpod/pytorch 2.2.0-cu1290-...-ubuntu2404 tags exist, 24.11.2026) would save the install but is untested | a decision after the real-pod boot |
| an installer for the whole board | **WRITTEN 05.12.2026**: coordinator/deploy/engine/install-board.sh + board-mainnet.conf / board-signet.conf (coordinator, board pass, checks, pruner, node tip, offsite; the tip run's ack drop-in), runbook docs/ENGINE_BOARD_INSTALL.md. Rehearsed on signet on hazync-coord with a board-side reorg rewind (engine/results/board_signet_rehearsal). Found on the way: the check-proofs / check-reorg units predated the coordinator's D1 settings (fixed), no leaf pruner unit existed for the engine board (added) | the 1.0.0 install on hazync-proof |
