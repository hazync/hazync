# Release tooling for the engine release (ROADMAP 3.6; 28.11.2026)

> **Since 02.12.2026 this page is the record of the prep.** v1.0.0-beta.1 was cut with this tooling and published as a
> pre-release on 02.12.2026 (49 assets, signed by release-sign.yml run 46837668787). `reproduce/engine-release.tsv`
> exists since the Stage 4 freeze (01.12.2026) and the checks below read it; the "Still to write" list was done for
> that release, apart from the board on the engine (ROADMAP 3.2, at 1.0.0). The current flow is
> docs/BUILD_AND_RELEASE.md, "The engine release driver".

Prep only: nothing is tagged, released or uploaded. The asset list is a PROPOSAL for the user to go through (the rule:
no release without discussing its contents). The user's decisions it follows are in RELEASE_PLAN.md ("Decided",
27.11.2026): full package (every zAPP CLI and wasm module, in the signed manifest), Windows in, v1.0.0 if the reviews
go well, release before the public re-prove.

## The published records: `reproduce/engine-release.tsv` (written at the Stage 4 freeze)

```
# <name> <network> <image id> <key pin>
core mainnet <SHA-256(exe || vm)> <SHA-256 of vk.bin>
core-signet signet ...
headers mainnet ...
```

One line per image the release publishes. Every release-time check reads it: release.sh (core id for the GPU gate),
release_gpu_gate.py (each gate entry proves and verifies under its record), release-sign.yml (each key tarball must be
its record). It does not exist yet, so all of them refuse: that is the intended state before the freeze.

## What changed (commits on engine/openvm, 28.11.2026)

| file | change |
|---|---|
| scripts/release-assets.txt | the engine list (below) |
| scripts/package-release.sh | stages every zAPP CLI (build-linux-verifier.sh) and wasm module + glue (each build.sh, clean + published), the key tarballs (from ENGINE_KEYS_ROOT, checked against the records, packed reproducibly), hzengine (built by reproduce/hzengine-release.sh, or taken from HZENGINE_DIR: the second-round row below; the HZENGINE_CPU / HZENGINE_CUDA of this first round are gone); skips with a named reason what this machine cannot make |
| scripts/build-linux-verifier.sh | optional `<crate dir> <bin>`: any verifier-side CLI the same way (default unchanged: swiftsync-verify) |
| scripts/release.sh | reads the records; step 4b runs the engine gate on hzengine and the core record. Since 30.11.2026 (Fable f3 #5) the engine steps are written and the preflight refusal is gone: docs/BUILD_AND_RELEASE.md, "The engine release driver" |
| scripts/release_gpu_gate.py, release-gpu-gate-pod.sh | the engine gate: hzengine + key tarballs pushed to each pod; GATE entries `block` (prove-block) and `headers` (prove), each packed to HZE1; the laptop verifies each with the staged verifier for its kind under the record; tamper control per verifier; times against the measured reference on the same card (information only: 268.0 s headers on the RTX PRO 6000 Blackwell Workstation Edition, 722.0 s on the RTX A6000; the reference cards are now first in the card lists) |
| scripts/release-gpu-gate-windows.ps1 | hzengine.exe: unpacks the key tarball and the b170 export with tar.exe, prove-block, pack; `-SegMemGb` / HZ_SEG_MEM_GB replace the RISC Zero segment table |
| .github/workflows/release-sign.yml | identity: each key tarball = its record (image.json's id, vk.bin's pin); core verifiers carry the core id and the core key pin (both PENDING until the engine verifiers embed them: the check refuses until then); the Windows zip holds one hzengine.exe; the tag's engine-release.tsv is checked out. Permissions per job (review round 5): the build jobs `contents: read`, the uploads in attach-aarch64-verifier / attach-installer / sign |
| reproduce/hzengine.Dockerfile, hzengine-release.sh, hzengine-nvcc.sh, engine-locks/hzengine-release.Cargo.lock | the release build of hzengine, CPU and CUDA 12.9 (below, "The hzengine release build") |
| engine/host (`hzengine key`) | the image's key file vk.bin from agg.vk + baseline.json, no proof needed: the bytes `pack --key` writes (one function, `key_bytes`, for both); checks image.json against the baseline |
| reproduce/engine-ids.sh | EXPORT_KEYS=1: each image's seven key files, its hazync-keys-<image>.tar.gz and an ENGINE_KEYS line in engine-release.tsv's format; DOCKER_CPUS caps the container |
| scripts/pack-keys.sh | the key tarball, one packer for engine-ids.sh and package-release.sh: the seven plain names, sorted, owner 0, mode 0644, mtime 0, GNU format, gzip -9 -n |
| scripts/package-release.sh (28.11, second round) | keys: from engine-ids.sh EXPORT_KEYS=1 (into $OUT/.engine-keys) or ENGINE_KEYS_ROOT = such a run's output; hzengine: from reproduce/hzengine-release.sh (into $OUT/.hzengine) or HZENGINE_DIR = such a run's output, refused unless its HZENGINE_BUILD names this commit and its SHA256SUMS match. HZENGINE_CPU / HZENGINE_CUDA (a hand-given binary) are gone |
| tests | test_release_gpu_gate.py, test-release-gpu-gate.sh, test-release-gpu-gate-windows.sh, test-release-sign.sh updated (synthetic records and fixtures); all pass, every control fails |

## The asset list (scripts/release-assets.txt)

| assets | build route | state |
|---|---|---|
| hazync-host-x86_64-linux-gnu | reproduce/host-release.sh (release.sh step 2; prover/build-release.sh cpu wraps it) | the recorded bytes: reproduce/host.expected (30.11.2026; how they were measured is in that file). CI's host-reproducible rebuilds it from scratch and compares; until 30.11.2026 it was checked by a clean-build stamp only. The CUDA product host is dropped (proving is hzengine's) |
| hazync-engine-x86_64-linux-gnu, -cuda | reproduce/hzengine-release.sh (package-release.sh runs it) | the recorded bytes (reproduce/hzengine.expected: CPU 2f7f2656, CUDA eb96f2e9) were measured on hazync-coord (twice) and are confirmed on a second machine, CI's GitHub-hosted runner, which rebuilds both from scratch: hzengine-reproducible the CPU one (on libzync-hosts' build), hzengine-cuda-reproducible the CUDA one (its own build, no GPU; Fable f3 #6). The first CUDA rebuild in CI, 30.11.2026 (adversarial run 46410605313, commit cd2e3b48), gave eb96f2e9, the recorded bytes. The release CI gate requires both jobs. The two-machine table below is for older bytes (3b4f43db / 447f3565, then 80a89001). Not yet proved with on a GPU (the real-GPU gate, release.sh step 4b) |
| hazync-engine-build.txt | the same build's HZENGINE_BUILD (package-release.sh, after checking it against the commit's files) | added 29.11.2026 (review round 5, agreed): the recipe record signed with the binaries, so anyone can rebuild and compare |
| hazync-engine-x86_64-windows-cuda.zip | engine-windows.yml artifact, fetched by scripts/windows-engine.sh (release.sh step 2b: this commit, success, the release inputs, every file as its BUILD-INFO.txt records) | PENDING 2.9 (a real Windows prove); the fetch needs freeze/windows-pinning's BUILD-INFO.txt |
| hazync-engine-x86_64-windows-cpu.zip | the same engine-windows run's hzengine-windows-x86_64-cpu artifact, fetched and checked by scripts/windows-engine.sh as the CUDA zip (its exe must not name nvcuda.dll) | added 30.11.2026 (approved): the prover for a Windows machine with no NVIDIA card; release-sign.yml checks it holds one hzengine.exe, windows-installer.yml requires it for the release and packs it into prover-cpu\ |
| hazync-verify-x86_64-linux-gnu | reproduce/verifiers-release.sh (package-release.sh runs it; release.sh checks the result) | the recorded bytes: reproduce/verifiers.expected (Fable f3 #4, 30.11.2026; how they were measured is in that file). CI's verifiers-reproducible rebuilds every verifier CLI from scratch and compares |
| hazync-verify.wasm, .js | package-release.sh | as before (engine verifier) |
| hazync-zapp-<8>-x86_64-linux-gnu | reproduce/verifiers-release.sh, the same run | the recorded bytes: reproduce/verifiers.expected, as the verifier CLI (until 30.11.2026 build-linux-verifier.sh, unrecorded: the dry run below) |
| hazync-zapp-<8>.wasm / .js | each wasm/build.sh | zeroconf's module added 28.11.2026; the current pins (after the Fable f2 reader fixes of 30.11.2026, fable/readers 9dd9b732): core 325db44e, hints 452b5cf0, headers 75685d61 (unchanged), utreexo 22e7ac77, assume 3eb23411, deposit 93ff5668, liveness cf8b2a8d, statement df8161ce, zeroconf 94607e1a (the laptop only, one machine's build: the second machine's check is PENDING; engine/results/reproduce_engine); before them, after the caller-named image cap of 29.11.2026 (0d7f0291): core 7be3f697, hints 557a94ca, headers 75685d61, utreexo f0e2c55e, assume 52c7c873, deposit 3e5000e0, liveness dbc7b027, statement dfd62388, zeroconf fe246916 (the laptop and hazync-coord, equal, engine/results/reproduce_engine); before them, after the exact tip verdicts (a43232e8: a bare h:hash is never CURRENT, facts ok only under CURRENT): core a9c037cc, hints e52e7e67, headers 0b7b914b, utreexo 86cac4fb, assume b5bf0472, deposit 20c7444d, liveness 4b87989d, statement 8fbda136 (7e4f6a93: the max age from expect's tip; bc3f0761 at a43232e8), zeroconf 3f641737 (the laptop and hazync-coord, equal, 29.11.2026, engine/results/reproduce_engine); before them, after the verdicts of 28.11.2026 (13206a7e: CURRENT / BEHIND n / TIP UNCHECKED / NOT ON YOUR CHAIN replace OK): core ed29ea19, hints 53a2ef46, headers 76a73e1b, utreexo 4b0fe466, assume d8c157f0, deposit 77a49dfe, liveness 844f86f2, statement 0e08e549, zeroconf fd6b8986 (laptop builds, 28.11.2026; equal on a second machine (hazync-coord, 29.11.2026, engine/results/reproduce_engine)); before them, after review round 3's reader fixes (4d71f3e9 / 57172e98): core 806c9531, hints 83aa3dce, headers 6eb5f99f, utreexo 8c4d818b, assume b5c04bbe, deposit 3c1f468d, liveness 15684135, statement 6b912526, zeroconf 174bf4fc; the dry run below is a dated record of the round 2 pins |
| hazync-keys-<7>.tar.gz | reproduce/engine-ids.sh EXPORT_KEYS=1 + scripts/pack-keys.sh (package-release.sh runs both) | written (zeroconf measured below); PENDING the records: the set of published images is the freeze's (reproduce/engine-release.tsv) |
| worker, coordinator, run-workers | package-release.sh | PENDING 3.2 (engine-aware board) |
| sign: hazync-verify-aarch64 | release-sign.yml build-aarch64-verifier (build-linux-verifier.sh aarch64, which wraps reproduce/verifiers-release.sh) | the build must be reproduce/verifiers.expected's, and `sign` compares every verifier CLI with that record (30.11.2026). Since 30.11.2026 the job checks the tag's core record (check-release-verifiers.sh --published), and release.sh step 7b downloads it and runs the same checks |
| sign: hazync-setup-x86_64-windows.exe | windows-installer.yml | PENDING 2.9: the Windows app (tools/win-gui) drives the RISC Zero host |
| sign: SHA256SUMS.txt(.asc) | release-sign.yml | engine identity check written and tested |

## Still to write before a release (and why it is not done here)

- **release.sh** (written 30.11.2026, Fable f3 #5) needs, before it can pass step 1: reproduce/engine-release.tsv,
  and the engine200 fixture re-made by the published core image (steps 4, 7b and 8 verify it with the verifier given no
  image and no key).
- **The engine gate's fixtures** (engine/gpu-gate: GATE, SHA256SUMS, the b170 export and its anchor state, a large
  block's export, the header chain's stream): made from the frozen image. The header stream is ~78 MB of input (the
  whole chain), too big for git: to fetch by sha256 (Hazync's B2) or build on the pod. engine/gpu-gate/README.md.
- **What each zAPP verifier embeds** (its own record, the core's): fixed at the freeze; release-sign.yml then checks it
  as it checks the core verifiers.
- **docs/BUILD_AND_RELEASE.md** ("The real-GPU gate", the asset list): docs group B (DOCS_SWEEP.md), after Stage 3.
- **Windows app** (supervisor.py's segment table, the installer): 2.9.

## Test results (laptop, 28.11.2026)

| test | result |
|---|---|
| python3 scripts/test_release_gpu_gate.py | 0 failures; `--control` fails (18) as it must |
| scripts/test-release-gpu-gate.sh | 0 failures; `--control` fails (28) |
| scripts/test-release-gpu-gate-windows.sh | 0 failures, including the real Windows PowerShell 5.1 runs under WSL (a fake hzengine.exe; tar.exe unpacking; exit 3 and a hang recorded); without PowerShell (as CI): 0 failures; `--control` fails (9 with PowerShell, 2 without) |
| scripts/test-release-sign.sh | PASS (28.11, second round: + tarballs made by scripts/pack-keys.sh pass the signing check, the packer's bytes do not depend on mode / time / umask, it refuses a directory without vk.bin); `--control` fails (13) |
| scripts/test-release-attest.sh, test-release-ci-gate.sh, test-glibc-floor.sh | unchanged, pass |
| shellcheck -S warning on every changed shell file | clean |

## The hzengine release build (28.11.2026)

`reproduce/hzengine-release.sh [--out DIR] [--rev REV]` builds hzengine from `git archive` of a commit in
reproduce/hzengine.Dockerfile: ubuntu:22.04 by digest (apt from a dated snapshot, gcc 11), Rust 1.97.1, CUDA 12.9.1 from
NVIDIA's redistributable archives by SHA-256 (nvcc 12.9.86, cudart 12.9.79, cccl 12.9.27). OpenVM and stark-backend
v2.1.0 come from engine/scripts/openvm_src.sh at the pinned commits with EVERY engine/ci/*.patch applied (none is
MSVC-only in content: stark-backend-pascal.patch; openvm-msvc.patch's histogram.cuh, without which sm_61 does not
compile; its std::array / member-assignment rewrites and the target-conditional build.rs flag are portable;
msvc_builtins.h, MSVC-only, is not used). The patched crates are [patch] path entries, the lock with them is pinned
(reproduce/engine-locks/hzengine-release.Cargo.lock: engine/host/Cargo.lock minus the 58 patched crates' git sources),
re-derived in every build and refused when it differs (`--pin-lock` re-pins); cargo --locked. CUDA_ARCH
61,70,75,80,86,89,90,120 (engine-windows.yml's default; sm_90, the H100, added 28.11.2026) plus PTX for the
"highest" arch, which openvm-cuda-builder picks as the largest STRING (`cuda_archs.iter().max()`), so compute_90 now and
compute_89 before, never compute_120 (read from both binaries with scripts/gpu_code_archs.py; only 2 of the 11 GPU
modules carry PTX at all); the CUDA runtime is linked statically.

Three causes of different bytes found and fixed, each measured:
- **jemalloc's configure probes the build machine** (tikv-jemalloc-sys): the laptop (48-bit virtual addresses) and
  hazync-coord (57-bit) built different allocators (.bss 2,140,528 vs 305,520 B, every code section shifted). Pinned
  JEMALLOC_SYS_WITH_LG_VADDR=48 (jemalloc's own x86_64 default without the probe; Linux gives a process 47-bit
  addresses unless it asks), LG_PAGE=12, LG_HUGEPAGE=21.
- **rustc's ThinLTO between hzengine's 16 codegen units** names promoted functions `.llvm.<module hash>`, and two of
  those hashes changed from build to build with identical machine code (three CPU builds, three different
  .symtab/.strtab and build-ids, every other section the same). The release build puts hzengine's own crate in one
  codegen unit (`--config profile.release.package.hazync-engine.codegen-units=1`; the dependencies keep the profile).
- **nvcc**: its temporaries are named after its pid (tmpxft_<pid>_...), which reaches each host object (2 bytes for a
  one-kernel file), and it draws random numbers for generated names (the 7,610-byte __nv_module_id and both fatbin
  sections differed). reproduce/hzengine-nvcc.sh, the image's nvcc, gives each compile its own keep directory and its
  output path as `--frandom-seed`.

Measured at bcb5ea32 (28.11.2026), the laptop (16 cores, CARGO_BUILD_JOBS=4) and hazync-coord (DOCKER_CPUS=8,
CARGO_BUILD_JOBS=8), each from an empty target:

| asset | sha256 | bytes | laptop (time from the start) | hazync-coord |
|---|---|---|---|---|
| hazync-engine-x86_64-linux-gnu | 3b4f43dbb47032aa41555e22264c76dd3b51d62b076b21438b4038bedcdb07a2 | 252,380,776 | done at 303 s | done at 290 s |
| hazync-engine-x86_64-linux-gnu-cuda | 447f35652d03ae752e491e3aa3bba2d9f77152993be5c834196aafa7981e80ad | 282,283,288 | done at 877 s | done at 952 s |

Both identical on both machines; both need GLIBC_2.34 at most (check-glibc-floor.sh). The CPU build needs libc, libm,
libgcc_s; the CUDA build also libstdc++ and the driver's libcuda.so.1, no CUDA toolkit library. The CPU build runs
(`--help`). The CUDA build cannot run without a device (openvm-cuda-common's start-up constructor aborts against the
driver stub), so the container checks only that the loader resolves every library. Before the three fixes the two
machines' builds differed (CPU 278,234,568 vs 278,234,920 B); the sizes now differ from those because of the one
codegen unit.

A third build (laptop, CARGO_BUILD_JOBS=6, at f088e6df) gave the same two hashes.

**The key export** (`IMAGES=zeroconf EXPORT_KEYS=1 reproduce/engine-ids.sh`, f088e6df): zeroconf image 132969d8 (its
recorded id), key pin a43cdee1a1ed57de260d60c380d824a29c396a2677a3f2cefbb8772ec2cc29c0 (vk.bin 96,425 B),
hazync-keys-zeroconf.tar.gz d3eb6d44f435d1eadfcfd0d98a2920586908a406ef7ffe47665f9b9c0ddd8958 (1,217,717 B: the seven
files, mode 0644, owner 0, mtime 0), the same on the laptop (434 s) and on hazync-coord (DOCKER_CPUS=8, 285 s), and the
same again when scripts/pack-keys.sh packs the exported directory outside the container. That `hzengine key` writes
the bytes `pack --key` writes rests on the shared function (key_bytes), not on a measured pair: no packed zeroconf
proof was at hand. package-release.sh's two new blocks, run alone: a key directory whose vk.bin is not the record's
pin is refused; an HZENGINE_DIR whose HZENGINE_BUILD names another commit, or whose binary no longer matches its
SHA256SUMS, is refused; the good ones stage.

Left: a proof with the CUDA build on a real card (release.sh step 4b, the gate's cards; Pascal: the 1080 Ti),
release.sh's step that runs this script (its engine build step, still refused at preflight), a third machine.

## + sm_90 (H100), 28.11.2026

My decision 28.11.2026: the CUDA builds carry sm_90 SASS for the H100 (CUDA_ARCH 61,70,75,80,86,89,90,120, in
reproduce/hzengine-release.sh and engine-windows.yml's default and fallback). sm_90 compiles with CUDA 12.9.1 and
OpenVM's kernels with no change to them. **The sm_61..120 hashes above are superseded** for the CUDA asset (the CPU
asset does not depend on the arch list and was not rebuilt).

Measured at f6db3200, the laptop (CARGO_BUILD_JOBS=6, VARIANTS=cuda), two builds each from an empty target:

| asset | sha256 | bytes | build 1 | build 2 |
|---|---|---|---|---|
| hazync-engine-x86_64-linux-gnu-cuda | 80a8900108d35bf215b993865c683efdb8071c4b49387bff24e73ee1ff82325a | 288,992,992 | done at 1,016 s | done at 744 s |

Byte-identical (cmp), the same HZENGINE_BUILD; GLIBC_2.34 at most; the same libraries as before. 6,709,704 B larger
than the sm_61..120 build (282,283,288 B). scripts/gpu_code_archs.py: every one of the 11 GPU modules holds an sm_90
image beside the other seven; PTX compute_90 in modules 3 and 10 (compute_89 in the earlier build). Its atomics check
cannot read module 10 (4,248 B: "a cubin with no .nv.info section") and exits 1; the earlier build's module 10 gives
the same, so it is not new with sm_90. **Fixed 28.11.2026 (ceefd83d):** module 10's images have no executable section
(symbol tables, a call graph, relocation actions only: no kernel), and the check now accepts exactly that case; a
cubin with code but no .nv.info still fails (control: 18 info sections hidden in a real module, refused). On the
sm_61..120 binary the check now passes: no system-scope atomics in 79 images / PTX entries. Not yet run on an H100.

The Windows build picks the new default up at its next request (engine/ci/windows-build.request); no CI run was
started for this change.

## The packaging dry run (laptop, 28.11.2026, `OUT=<scratch> scripts/package-release.sh` at e6926fb9)

Exit 0 in 35 min 11 s (docker builds of 8 zAPP CLIs and 8 wasm modules; the first CLI alone took 5 min 18 s, its cargo
2 min 22 s). Staged 27 files; skipped, each with its reason on stderr: hazync-zapp-zeroconf.wasm (no module),
hazync-keys-*.tar.gz (no reproduce/engine-release.tsv), hazync-engine-x86_64-linux-gnu[-cuda] (no release build).
Not run here (release.sh's job): hazync-host-x86_64-linux-gnu, hazync-verify-x86_64-linux-gnu, the Windows zip.
(A dated record: since 30.11.2026 package-release.sh builds the verifier CLIs, and the Windows zips are two.)

- Every wasm module is byte-identical to its round 2 pin (8be4f773, confirmed on hazync-coord at b203967a): core
  4cbc884d, assume ee336764, deposit 69a3dbec, headers c1d551e4, hints ee444a7a, liveness 004a7aa7, statement
  682505b5, utreexo d4cb8904.
- Every zAPP CLI built in the hosts' ubuntu:22.04 image, passed the glibc 2.34 floor and runs (no arguments: exit 1):
  assume 5060526d (789,424 B), deposit 2b5acd0a (829,264 B), headers 7fcd8bae (723,608 B), hints 6d597660 (688,320 B),
  liveness ec29839d (851,184 B), statement 30d4babe (2,207,328 B), utreexo 51c21b13 (711,280 B), zeroconf 5108a634
  (736,432 B). Their reproducibility across machines is not yet measured (a second machine's build, as for the wasm).
