# Build and release

How Hazync's host, guest and verifiers are built, how the image ids are pinned and reproduced, and how a release
is cut, gated, signed and checked. §3.2 is the flow as run for **v0.24.0** (2026-11-12): **libzync on RISC Zero**
(the libzync engine on **RISC Zero 3.1.0**: `risc0-zkvm` 3.1.0, circuits 4.1.0). Merged from `BUILDS.md` and
`RELEASE_PROCESS.md` (September 2026); the parts marked as the **first design**'s are the record of the original
"CORE" design (before 1.0, last released as v0.22.1) and are kept as history, not as instructions.

**The engine (updated 02.12.2026).** Releases are the engine's since **v1.0.0-beta.1** (02.12.2026, a GitHub
pre-release: never "latest", so `/releases/latest/` and the Windows app's updater stay on v0.27.1 until 1.0.0;
[`../engine/RELEASE_PLAN.md`](../engine/RELEASE_PLAN.md): beta.N, then rc.N, then v1.0.0). It was cut with
`scripts/release.sh` ("The engine release driver" below) and signed by release-sign.yml (run 46837668787). Everything
from §1 on is the RISC Zero releases' flow, v0.23.0 to v0.27.1 (the last), kept as their record: since CUTOVER C8
([`../engine/C8_PLAN.md`](../engine/C8_PLAN.md)) the tree builds no RISC Zero guest, prover or verifier, and the RISC
Zero steps (the embedded guest, `LIBZYNC_IDS`, the CUDA product host, `check-dist.sh`, `check-release-verifiers.sh` on
receipts) left `release.sh` on 30.11.2026. The engine's own records ([`../engine/RELEASE_TOOLING.md`](../engine/RELEASE_TOOLING.md)):

- **Images.** An engine image's id is SHA-256(exe || vm) and its key pin the SHA-256 of `vk.bin`.
  `reproduce/engine-ids.sh` builds the images in `reproduce/engine.Dockerfile`; two layouts on hazync-coord give the
  same eight ids (engine/results/reproduce_engine). The published ones, written at the Stage 4 freeze (01.12.2026), are
  [`../reproduce/engine-release.tsv`](../reproduce/engine-release.tsv): core, core-signet, zeroconf, hints, utreexo,
  utreexo-tip, headers and the handover verifier, each with its key pin. Every release check reads that file.
- **Assets.** `scripts/release-assets.txt` holds the list; v1.0.0-beta.1 carries 49 assets: the product host (Linux,
  and Windows CPU) as the driver, `hzengine` (Linux CPU and CUDA, the Windows CUDA and CPU zips) and its build record
  `hazync-engine-build.txt`, the eight key tarballs `hazync-keys-<image>.tar.gz`, the core verifier (Linux x86-64 and
  aarch64 CLIs, wasm, glue), every zAPP's CLI and browser module, the worker, coordinator and launcher, the Windows
  installer, `SHA256SUMS.txt` and its signature. (Some comments in `release-assets.txt` still say PENDING for routes
  that now exist; the list itself is what ships.)
- **The real-GPU gate** is the engine's: `scripts/release_gpu_gate.py` and `release-gpu-gate-pod.sh` prove the `GATE`
  entries of [`../engine/gpu-gate/`](../engine/gpu-gate/README.md) (block 170 from its anchor, the whole header chain)
  with the release's own `hzengine` CUDA build and key tarballs, and the machine running the gate verifies each proof with the staged
  verifier under its record (a tampered copy must fail); Windows: `release-gpu-gate-windows.ps1` with `hzengine.exe`
  (block 170). For v1.0.0-beta.1 (its release notes): both entries together in 307.9 s on an RTX PRO 6000 Blackwell
  Workstation and 795.6 s on an RTX A6000; block 170 in 18.5 s under Windows on an RTX PRO 6000 Blackwell Server
  Edition; every proof verified.
- **Not done yet:** the board on the engine (ROADMAP 3.2, at 1.0.0): the worker, coordinator and launcher ship, but no
  board takes engine proofs before 1.0.0.

**The engine release driver (`scripts/release.sh`, Fable f3 #5, 30.11.2026).** One command, as before; `--dry-run` runs
steps 1 to 4b for real (builds, fetches, packages, checks) and stops before the tag, listing every refusal instead of
stopping at the first; `--verify-only` resumes at step 6.

| step | what it does |
|---|---|
| 1 | preflight: clean tree, `HEAD` = `origin/main`, the tag free, `release-ci-gate.sh`, docker / node / gpg / qemu-aarch64, the aarch64 loader and libgcc_s, 25 GB free, the maintainer key in the keyring, the core mainnet record, and the engine200 fixture made by that image |
| 2 | the Linux product host (the engine's driver): `reproduce/host-release.sh` (the pinned container, `git archive` of the commit, the smoke test, the glibc floor), staged only as the bytes `reproduce/host.expected` records; a staged host that already is those bytes is not rebuilt |
| 2b | the Windows zips from CI runs of this commit: the driver host from a windows-prove RELEASE BUILD (`scripts/windows-host.sh`), `hzengine.exe` (the CUDA zip and the CPU zip) from an engine-windows run with the release inputs, its files checked against the artifact's BUILD-INFO.txt (`scripts/windows-engine.sh`); all through `gh api`, each download checked against the digest GitHub recorded |
| 3 | everything else: `scripts/package-release.sh`; a skipped asset is a refusal |
| 4 | `dist/` holds exactly the release set; every staged asset is its record (`scripts/release_records.py`; an asset with no rule is refused); the staged verifiers on the real proof and tampered copies (`check-release-verifiers.sh`), and the CLI against the PUBLISHED image and key with nothing given (`--published`) |
| 4b | the real-GPU gate's markers for exactly these files |
| 5 | tag and publish, every asset in the create call; the exact set and sizes read back |
| 6 | wait for release-sign.yml (`gh api`; `SIGN_RUN=<id>` names a dispatched re-sign) |
| 7 | the manifest: a GOOD signature by 777FE81F8CC077FD3D08055E852C2B3190F5B928 (`scripts/release-gpg-check.sh`: anything else is fatal; a key not in the keyring is said, and step 1 requires it), the `# hazync <tag> commit <sha> image <id>` line, every asset, the staged bytes, the exact set |
| 7b | the two assets CI adds, downloaded: `hazync-verify-aarch64` (its `reproduce/verifiers.expected` line; run under qemu on the real proof, tampered copies, and the published image) and the installer (an Inno Setup executable whose hash is the one its build recorded in the `hazync-setup-x86_64-windows` artifact; `INSTALLER_RUN=<id>` when a re-sign kept an earlier one) |
| 8 | `latest`, read back; `/latest/download/` serving this release's verifier by its hash, then run on the real proof and the published image |

A tag is never moved: the sign job reads the tag's files and refuses a tag that moved since `release-gate`, and the
`v*` tag ruleset refuses the move. A failed signing is recovered by running release-sign.yml again for the same tag
(the message at step 6 says how); a wrong release is a new version. What can be tested without publishing is
(`scripts/test-release-driver.sh`, and `--control`): the signature check on throwaway keys, the CI run selection on
fake API answers, the Windows engine zip end to end, every record rule on synthetic records, and the script's shape.

**The Linux product host's recorded build (30.11.2026).** Until this date `hazync-host-x86_64-linux-gnu` was the one
Linux release binary checked by how it was built (a clean-build stamp: this commit, an empty target) and not by its
bytes. Now it is built as the verifier CLIs are: `reproduce/host-release.sh` builds `prover/host` from `git archive` of
the commit at fixed paths, in `reproduce/host.Dockerfile` (`ubuntu:22.04` by digest, apt from the snapshot
20261101T000000Z with the verifiers' retry loop, Rust 1.99.1's component archives by SHA-256, no rustup), with an empty
cargo home and target and `--locked` (a run that changes `prover/Cargo.lock` is refused). It then runs the smoke test
`prover/build-release.sh` ran, in a second container with no network (the genesis tip, `method-id` with and without
the board key, prep 1..200, `verify-any --check-end` of the engine200 proof, two forgeries refused) and the glibc floor.
No environment variable changes the image or the compiler (the old `IMAGE` and `HAZYNC_REUSE_TARGET` are gone);
`prover/build-release.sh cpu` is now this script plus staging. The bytes are recorded in `reproduce/host.expected`, a
file of its own rather than a line of `verifiers.expected`: the host has another toolchain (1.99.1, the verifiers
1.99.0), another image and other inputs, and CI's `verifiers-reproducible` compares its whole record with one build.
`release.sh` (step 2), `scripts/release_records.py` and release-sign.yml (`sign`, from the tag's tree) refuse a host
that is not the record; CI's `host-reproducible` job rebuilds it from scratch on every event and compares, and
`scripts/release-ci-gate.sh` requires it. How the record was measured is in the file. Before this, the old route was
already repeatable on one box: two clones built the same bytes (also in the file); nothing recorded or compared it.

⚠ **The first design (CORE) was retired from the active tree on 2026-11-09** ([`../history/README.md`](../history/README.md)).
The first design's verifiers (`verifier/`, `verifier-ffi/`, `verifier-wasm/`), the SNARK fixtures (`prover/testdata/snark/`)
and `scripts/rebaseline-id.sh` named below are now under `history/` at those paths, the host is libzync-only, and
`reproduce/METHOD_ID` names libzync's published RISC Zero mainnet image. v0.23.0 (the first libzync release, RISC Zero 3.0.5,
image `863c9ce3…`) is **withdrawn**: 3.1.0 fixes soundness bugs in RISC Zero's proof system and 3.1.0 verifiers
refuse 3.0.x receipts ([`RELEASE_NOTES_v0.24.0.md`](RELEASE_NOTES_v0.24.0.md)).

**RISC Zero record (v0.23.0 to v0.27.1).** The release tooling as it was for libzync on RISC Zero (the first design's text below
is the record for v0.22.1 and earlier); the engine's is above:

- **Assets** are listed once, in `scripts/release-assets.txt` (read by `scripts/release.sh` and `release-sign.yml`):
  the libzync host for the published mainnet image (`reproduce/LIBZYNC_IDS`) as `hazync-host-x86_64-linux-gnu`,
  `-cuda`, `hazync-host-x86_64-windows-cuda.zip` (`host.exe` + `cudart64_12.dll`) and, from v0.26.1,
  `hazync-host-x86_64-windows-cpu.zip` (`host.exe` alone, for a machine with no supported NVIDIA card); the libzync verifier
  (`swiftsync-verify`) as `hazync-verify-x86_64-linux-gnu`, `hazync-verify-aarch64` (built by `release-sign.yml`),
  `hazync-verify.wasm` and its glue `hazync-verify.js`; `hazync-worker`, `hazync-coordinator.py`,
  `hazync-run-workers.sh`; the Windows installer `hazync-setup-x86_64-windows.exe` (built by `release-sign.yml`);
  `SHA256SUMS.txt` and `.asc`. Ten are uploaded by `release.sh`, four added by `release-sign.yml`: the release must
  carry **exactly those 14** (13 up to v0.26.0, which had no Windows CPU host; 12 up to v0.24.0, which had no installer).
- **Images** (v0.27.0): mainnet `46666b6f7e3d1c1c3fa599a9bcf12209e0730d6a2fb747b8bf30fac667e43c1c` and signet
  `01a80f17…` (unchanged since v0.26.0), and the zyncAPPs' headers `de54b94f…`, hints `1894f12e…`, utreexo
  `27bea7da…` and utreexo-tip `ab6f7a26…`; on main since 21.11.2026 (strict compact sizes, v0.28) hints `11c72c44…`,
  utreexo `00b2d1e8…` and utreexo-tip `5ef26dfe…`, core and headers unchanged (v0.24.0 shipped mainnet `8888d59c…`, signet `d4210dae…`, headers
  `2db34e12…`). `reproduce/libzync.Dockerfile` rebuilds them bit for bit (it prints the ids and ELF hashes);
  `reproduce/LIBZYNC_IDS` pins them.
- **Hosts:** `prover/build-release.sh` embeds the published mainnet ELF (built by `reproduce/libzync.Dockerfile`, or
  passed as `HAZYNC_GUEST_ELF` and checked against its pinned sha256). The Windows host is built by `windows-prove.yml`
  on GitHub's `windows-2022` runners: dispatch it on the release commit first (`gh workflow run windows-prove.yml
  --ref main -f release_build=true`, a clean build with no restored caches, and **not** `skip_cpu_prove`: its `prove`
  job builds the CPU host and runs it, `method-id` plus a real prove of block 1); `scripts/windows-host.sh` fetches
  both artifacts of that run and checks them from their bytes.
- **Gates before publishing:** every host that runs on the release box answers `method-id` with the published id;
  one that cannot (CUDA without a driver, Windows) is checked from its bytes, or, stronger, by
  `HAZYNC_ATTEST_<asset>=<id>` from an operator who ran it. `scripts/check-release-verifiers.sh` runs the staged
  verifiers (CLI, WASM through its glue, runnable hosts) on a real receipt by the release's own image (mainnet block 1,
  `experimental/libzync-bench/zapp/mainnet_1_1_<id>.rcpt`, `DEMO`), the CLI also on v0.24.0's 1..200 receipt by the
  earlier image it keeps (`DEMO`), and on tampered copies (`FAIL`). A host accepts only journals its own image
  committed, so **a re-baseline needs a new reference receipt**: a CPU proof of block 1 (`host libzync-prove-range 1 1
  testdata/libzync/mainnet genesis <out>`, 942 s on 6 cores for `46666b6f`), also used by `prover/build-release.sh`'s
  smoke test.

The scripts are authoritative: `scripts/release.sh`, `scripts/package-release.sh`, `scripts/check-dist.sh`,
`scripts/windows-host.sh`, `scripts/check-release-verifiers.sh`, `.github/workflows/release-sign.yml`,
`scripts/check-deployed-verifier.sh`. Coordinator deployment and day-to-day operation stay in
[`coordinator/deploy/RUNBOOK.md`](../coordinator/deploy/RUNBOOK.md) and, for the RISC Zero board,
[`coordinator/deploy/libzync/SWITCH.md`](../coordinator/deploy/libzync/SWITCH.md); see also
[OPERATIONS.md](OPERATIONS.md), [COORDINATOR.md](COORDINATOR.md) and the first design's
[security model](history/SECURITY_MODEL_CORE.md).

---

## 1 · Builds (the first design's record: the CORE channels)

Everything in §1 measured the first design's guest (the CORE/GHOST channels on Bitcoin Core's C++), not libzync.
libzync's RISC Zero measurements are in `experimental/libzync-bench/results/` (for example `CYCLES_REAL_STATE.md`:
19.9x fewer proven cycles than the first design on block 200,000, 9.5x across eight blocks 200k–300k).

### 1.1 The three channels — one canonical guest id (hazync#225)

| channel | role | contributes to the board? |
|---|---|---|
| **stock** | the digest **oracle**: the fidelity floor every acceleration is checked against | no |
| **CORE** (§1.3) | **canonical** v0.21.0–v0.22.1: what the first design's release binary built and the first board counted | was **yes** |
| **GHOST** (§1.4) | experimental, where new levers land first | no |

Stock is kept because it is how a claim that an acceleration left consensus untouched is made. Core was
cleared against it on block 962,000: journal `4fb3e3c5…4656d` byte-identical, 4.095x fewer cycles.

⛔ **A Ghost build proves into rejections.** It changes guest source, so it carries a different `METHOD_ID`,
and the coordinator re-verifies every submission against its own:

```
receipt rejected: your prover's guest image id (METHOD_ID) does not match this
coordinator's — you built a different guest.
```

`run-workers.sh` checks the id only at STARTUP (hazync#99), so a mismatched worker proves indefinitely into
nothing. To contribute, use the **release binary** or the reproducible build.

⚠ Promoting a channel is a new `METHOD_ID`, a full cutover, and **every existing proof invalidated** (v0.21.0
spent the whole board). Do not quote a block count for that cost; it is whatever `/api/meta` reports at the
swap. `provision-vps.sh` can apply the #139 lever (patch 0005, phase 5b) and warns *"⛔ It MOVES METHOD_ID,
so a box provisioned with this must never produce a shipped proof"* / *"This box is for benchmarking only."*

### 1.2 Measured results — two L40S, block 962,000, 16 chunks (2026-09-02)

Chunk times, stragglers and aggregate are measured; each build's 16 chunks were proved **serially on one
card** (`scripts/gpu-benchmark.sh`), so the **card count is computed** for a 600 s block, not observed.

| build | chunk work | straggler | aggregate | **cards** |
|---|---|---|---|---|
| **CORE** | 4,029 s | **1.295** | 473 s | **10** |
| **GHOST** | 1,713 s | **1.438** | 473 s | **5** |

Every build commits `4fb3e3c5e80417c87584a617d23b53d8c49940348c0e8d455f66299b4bd4656d` with `all_valid=1`,
`binds=8006`, byte-identical to stock; whole-block cycles reproduced the laptop's execute-mode figures
exactly (GHOST 1,198,904,653).

Fleet check: CORE on 8 × L40S, block 966,108, one chunk per card: **15m13s measured vs 15.2 min projected**,
putting a sub-10-minute block at **~13 L40S** (`docs/history/BENCH_8xL40S_2026-09-08.md`). Different block
from the table, so the card counts are not directly comparable.

⛔ **Derived figures moved the wrong way when measured.** Stragglers predicted within a few percent (CORE
1.210 → 1.295, GHOST 1.469 → 1.438); the cycles→wall-clock conversion was optimistic by 14% for Core
(chunk work 3,521 → 4,029 s; 9 → 10 cards) and 36% for Ghost (1,257 → 1,713 s; 5 cards). The fitted
aggregate (616 s) came in at 473 s. Cycle ratios predict the SHAPE of a distribution, not its absolute cost.

**Run a worker on the coordinator.** `seg-serve` distributes but does not prove; with one worker the
coordinator's GPU sits at 0%:

```
1 remote worker, coordinator IDLE            772.4 s
1 remote worker + coordinator ALSO working   473.1 s   <- 1.63x, zero extra hardware
2 remote workers, coordinator idle           405.6 s   <- 1.90x
```

The serial execute phase hazync#207 estimated at ~107 s measured **13.2 s** (likely fixed by `read_slice`,
#136), so #207 should be closed as already fixed. ⚠ CORE's aggregate on 962,000 is **assumed** equal to
GHOST's (same 16 receipts, 323 segments at po2 21), not measured.

#119 on an L40S: 1 in 16 proves, recovered on first retry (81 s). ✅ Fixed in v0.21.1 (#245): a
non-canonical witness cell from rv32im accum phase 3, ~1 in 2,200 po2=21 segments, not the card.

### 1.3 CORE — *Core's own code decides*

```bash
# patches (secp256k1 tree)
0012-select-field-bigint2-backend.patch
0013-lift-x-via-witness-hint.patch
# build
HAZYNC_FIELD_BIGINT2=1 HAZYNC_LIFTX_HINT=1 HAZYNC_ECMULT_WINDOW=21 cargo build --release
# packing constants -- Core's per-curve fit, BUILT IN since v0.21.0 (c12ad67); shown for reference
HAZYNC_COST_EC_OP=417798 HAZYNC_COST_SCHNORR_OP=462435
HAZYNC_COST_INPUT_BYTE=2 HAZYNC_COST_INPUT_BASE=41387
# run time -- every chunked command (prove-chunk, prove-seg, seg-serve) also needs this
HAZYNC_LIFTX_HINT=1
```

- The constants are the **per-curve fit** (2026-09-01): ECDSA:Schnorr measured 1.11x (the earlier curve-blind
  constants assumed 1.00x), straggler 1.311 → 1.210 (8.89 → 8.28 cards; eight cards needs 1.163).
- Core's cost model fits its data at **6.6%** mean error vs Ghost's **15.2%**: Core's cost is close to linear in
  `(ecdsa, schnorr, bytes, inputs)`, Ghost's is not.
- libsecp keeps its wNAF, GLV, ECDSA logic and every check. Only the field *backend* changes, plus a pubkey-Y
  hint that libsecp's own `fe_sqr`/`fe_equal` verify; a wrong or missing hint falls back to the real sqrt.

### 1.4 GHOST — *fastest wins*

```bash
# patches (secp256k1)                               # patches (bitcoin-core)
0005-ecdsa-verify-group-arith-via-bigint2.patch     0009-sha-transform-fastpath.patch
0006-schnorr-verify-group-arith-via-bigint2.patch   0010-transformd64-via-accelerator.patch
0008-scalar-inverse-via-bigint2.patch
0012-select-field-bigint2-backend.patch
0013-lift-x-via-witness-hint.patch
# build
HAZYNC_BIGINT2_ECDSA=1 HAZYNC_LIFTX_HINT=1 HAZYNC_FIELD_BIGINT2=1 HAZYNC_BIGINT2_SCHNORR=1 \
HAZYNC_SCALAR_INV_ACCEL=1 HAZYNC_SHA_FASTPATH=1 HAZYNC_AGG_READSLICE=1 HAZYNC_SHA_D64_ACCEL=1 \
HAZYNC_ECMULT_WINDOW=21 cargo build --release
# packing constants -- Ghost's OWN fit (#227). The built-in defaults are Core's; do not use them here
HAZYNC_COST_EC_OP=85636  HAZYNC_COST_SCHNORR_OP=168542
HAZYNC_COST_INPUT_BYTE=2 HAZYNC_COST_INPUT_BASE=53162
```

- Built-in constants are global consts in `prover/host/src/main.rs`, each overridable by its `HAZYNC_COST_*`
  variable; there is no per-channel default. Before `c12ad67` "defaults" meant the older curve-blind constants.
- **Ghost calibration, measured 2026-09-05** (`af0534c`, #227): two L40S, block 962,000, 16 chunks, arms
  differing only in the four constants. Fitted on block 965,500 (7.7% Schnorr), intercept zero;
  Schnorr:ECDSA **1.97x** (not 13.77x). Pre-`c12ad67` defaults: straggler 1.462x (max 149 s, mean 102 s);
  Ghost refit: **1.189x** (124 s, 104 s).
- ⚠ Neither fit transfers: Core's refit moved Ghost's straggler the wrong way (1.407 → 1.884, cycle-based), and
  Ghost's constants are unmeasured on Core.
- ⚠ **Re-run an outlier before believing it.** The refit first measured 1.567x from one chunk at 4.89 s/segment
  (31 of 32 sat at 2.4–3.0); re-run twice: 94 s, 2.69 s/segment. Prefer the segment straggler (57 → 49 max
  segments); proving bills whole segments.
- #139 and the field backend stack: 10.676x → 11.467x execute-mode cycles (+7.4%).
- ⚖ **hazync#209 (Ghost's next build) closed 2026-09-16 as superseded.** Its levers (MSM batch verification,
  `docs/history/MSM_BATCH_VERIFY.md`; wholesale bigint2, never actually measured before `patches/0014`,
  `9b767b5`; re-measuring the G3 Schnorr lane and scalar inverse; the aggregate) are shippable only on a
  re-baseline. The 1.189 refit meets the ≤ 1.35 four-card straggler target but the card count was not
  re-derived. Byte term: both fits use 2 cycles/byte (measured 3.13; the earlier 6 was ~2x too high).

### 1.5 Not yet measured

1. CORE's aggregate on 962,000 (measured elsewhere: 203.8 s over 8 workers on 966,108; 241.2 s over 27 on
   966,256, `docs/history/MILESTONE_966256_RUN4_2026-09-10.md`).
2. The straggler above 8 chunks on a fleet (the ~13-L40S figure assumes it does not worsen).
3. Ghost's card count at its refit constants.

### 1.6 Reproducing the measurements

```bash
scripts/field-backend-tests.sh                     # correctness gates, no GPU, ~3 min
HAZYNC_BLOCK=<block_962000.json> HAZYNC_CHUNKS=1 HAZYNC_PROFILE_EXEC=1 \
  ./target/release/host chunk-profile               # cycles + journal digest
HAZYNC_CHUNKS=16 ...                                # per-chunk cycles + measured straggler
```

⚠ `chunk-profile` executes the block **twice** (count-packed and cost-packed). ⚠ Read only the **measured**
straggler: the cost packer balances its own predictor and always reports a perfect 1.00x predicted.

---

## 2 · The image id, reproducible builds and pins

> RISC Zero record. The engine's images are pinned in `reproduce/engine-release.tsv` and rebuilt by
> `reproduce/engine-ids.sh` (the note at the top of this page). This section is how the RISC Zero images were pinned.

`reproduce/METHOD_ID` is the RISC Zero chain's source of truth: v0.26.0's published mainnet image `46666b6f`
(`reproduce/LIBZYNC_IDS`, built by `reproduce/libzync.Dockerfile`); v0.24.0 and v0.25.0 shipped `8888d59c`, which the
text below was written for.

**libzync on RISC Zero (v0.24.0):**

```bash
docker build -t hazync-libzync-repro -f reproduce/libzync.Dockerfile .
docker run --rm hazync-libzync-repro      # prints the mainnet, signet and headers ids and ELF hashes
```

The id still depends on absolute build paths, so the Dockerfile fixes them (`HOME=/root`, the repo at
`/hazync-zkvm`); an id built anywhere else differs by design. The guest is built once there and every host embeds
those bytes: `prover/methods/build.rs` refuses an ELF whose sha256 or image id is not the pinned one, so the host's
own build location does not move the id. v0.24.0 moved every id with no guest source change, because the image id
depends on the RISC Zero toolchain (3.0.5 → 3.1.0).

The browser verifier is reproducible only with the same Rust (now pinned, in the container below): `swiftsync-verify-wasm/build.sh` under Rust
**1.99.0** gives the published `hazync-verify.wasm` (`446fdaeb…`); 1.97.1 gives other bytes. Build it with
`swiftsync-verify-wasm/build.sh`, which pins Rust 1.99.0 itself since 2026-11-12 (installing it if missing), so the
machine's default Rust no longer matters. Since 16.11.2026 it builds inside the pinned container `reproduce/wasm.Dockerfile`; the host needs docker, cargo >= 1.78
(to read the v4 Cargo.lock), python3 and the network, x86_64 only, and no wasm32 Rust of its own. The stage
path had reached the bytes through cargo's `-C metadata` hash of the path dependencies (other stages gave `7d79f68c…`
and `05754e5f…`), and a host C compiler reaches a zAPP module whose graph compiles C. In the container the stage path,
the Rust toolchain and (where needed) clang are the same on every machine; `SWIFTSYNC_WASM_STAGE` is refused.

**The first design (record).** The rest of this section describes the CORE images `reproduce/Dockerfile` built;
the CORE id it names, `37987b85`, is superseded (v0.22.1 is the first design's last release, and its proofs still verify
with it). Also pinned: `reproduce/GUEST_ELF_SHA256`,
`reproduce/LINEAGE.tsv` (`scripts/lineage.sh --write` appends a row from git history once an id change is
committed; `lineage.sh --check` is the CI gate).

**What moves the id:** any change to guest source (a Ghost build, the #139 lever), and **the absolute build
paths**, which the ELF embeds. The same tree measured three ids on 2026-08-03:

| built at | id |
|---|---|
| `/home/…/dev/projects/hazync` (dev box) | `1bed31ef…` |
| `/root/hazync-rebuild` (coordinator, scratch) | `1112670d…` |
| `/hazync-zkvm` (container / canonical at the time; superseded) | `37987b85…` |

Only the canonical path produces a publishable proof; anything else verifies against nothing published.
The canonical id comes **only** from the container:

```bash
docker build -t hazync-repro -f reproduce/Dockerfile .
docker run --rm hazync-repro                 # prints the canonical METHOD_ID
```

To prove or wrap outside the container, reproduce its environment exactly, then build and check:

```
HOME=/root                       # so CARGO_HOME=/root/.cargo
HAZYNC_BASE=/root/hazync-build   # Core + secp sources
REPO_DIR=/hazync-zkvm            # the checkout itself
```

```bash
REPO_DIR=/hazync-zkvm HAZYNC_PROVISION=build ./provision-vps.sh
/hazync-zkvm/prover/target/release/host method-id   # MUST equal reproduce/METHOD_ID, else everything it proves is scrap
```

**Never read an id off a binary you did not just watch get built** (the most repeated mistake: three times
in one night in the v0.16.0 re-baseline, twice reporting a stale id as live). A failed build leaves the old
binary, and `host method-id` answers cheerfully. Every time:

```bash
BEFORE=$(stat -c %Y "$D/prover/target/release/host" 2>/dev/null || echo 0)
REPO_DIR="$D" HAZYNC_PROVISION=build ./provision-vps.sh; RC=$?
AFTER=$(stat -c %Y "$D/prover/target/release/host" 2>/dev/null || echo 0)
[ "$RC" -eq 0 ] && [ "$AFTER" -gt "$BEFORE" ] || { echo "build did not produce a new binary"; exit 1; }
```

1. Check the right exit code: after `ssh … | tail`, `$?` is `tail`'s. Use `PIPESTATUS[0]` or don't pipe.
2. Check the mtime advanced (catches an early failure leaving yesterday's binary).
3. Only then read the id.

- **Empty is not "different"**: a probe on a wrong path prints a mismatch that looks like an emergency.
- **A disagreement between two builds is a question**: check commit, dirty files and where the binary was
  actually built. `strings host | grep -oE '[^ ]*coinbase-smt/src/[a-z_]+\.rs'` shows the recorded paths.

**Check artifacts by EMBEDDED ID, never by size or hash.** Swapping one 64-hex literal for another is
length-preserving (the stale and correct `.wasm` were both 1,063,349 B, 2026-08-02), and sha256 + PGP attest
only that the bytes are the bytes:

```bash
strings <artifact> | grep -c <new-id>   # want 1
strings <artifact> | grep -c <old-id>   # want 0
```

---

## 3 · The release process

### 3.1 Before the release: lands on `main` first

`release.sh` refuses unless the tree is clean, `HEAD` is `origin/main` and CI passed on that commit, so all
of this is merged first:

- [ ] **Release notes** in a file, passed as `NOTES=<file>`: `docs/RELEASE_NOTES_vX.Y.Z.md` (v0.23.0 and v0.24.0
      are there; the first design's are in `docs/history/releases/`).
- [ ] **`CHANGELOG.md`** entry, newest first; mark it **re-baseline** if the id moved.
- [ ] **`docs/OPERATIONS.md`**: bump "The current release is **vX.Y.Z**". `scripts/check-versions.sh` check 4
      reads that line: newer than the newest tag passes, older fails.
- [ ] (No status page since 2026-11-06: `docs/history/STATUS.md` is the last dated snapshot; the release, date and
  shipped items go in `CHANGELOG.md` and the release body.)
- [ ] **`docs/COORDINATOR_REFERENCE.md`**, if `coordinator/server.py`, `coordinator/hazync` or
      `coordinator/run-workers.sh` changed: `python3 scripts/gen-coordinator-reference.py` (CI's `--check`).
- [ ] **`swiftsync-verify-wasm/README.md`** size and sha256 if the wasm changed (`check-deployed-verifier.sh`
      fails until its `raw` figure equals the deployed module).
- [ ] On an id change, everything in §3.5.

### 3.2 Cutting it: `scripts/release.sh` (as run for v0.24.0)

> RISC Zero record, up to the `release-sign.yml` paragraph: the commands, the numbered steps and the asset count (13)
> are v0.24.0's. The engine release's steps are the table "The engine release driver" at the top of this page (49
> assets for v1.0.0-beta.1). The `release-sign.yml` paragraph and the repository settings after it are current.

```bash
gh workflow run windows-prove.yml --ref main -f release_build=true   # FIRST, on the release commit (Windows host)
RUSTUP_TOOLCHAIN=1.99.0 ./scripts/release.sh vX.Y.Z --dry-run         # preflight + build + gate; publishes nothing
# on the LAPTOP, at the release commit (the RunPod key is there): the staged CUDA hosts on real cards -- "The real-GPU gate"
scripts/release-gpu-gate.sh run --source hazync-coord:<release checkout>/dist --host-sha256 <staged cuda host sha256>
# on a Windows PC: release-gpu-gate-windows.ps1 with the staged zip's host.exe, then on the laptop:
scripts/release-gpu-gate.sh record-windows --source hazync-coord:<release checkout>/dist --report gate-windows.json \
    --receipt block_170.rcpt --log prove.log --zip hazync-host-x86_64-windows-cuda.zip
scripts/release-gpu-gate.sh sweep               # after ANY abnormal exit of the gate: lists leftover gate pods
RUSTUP_TOOLCHAIN=1.99.0 NOTES=docs/RELEASE_NOTES_vX.Y.Z.md ./scripts/release.sh vX.Y.Z   # the release
./scripts/release.sh vX.Y.Z --verify-only                              # resume at signing for a published, unsigned release
```

`RUSTUP_TOOLCHAIN=1.99.0` is what makes step 3's wasm byte-identical to the published `446fdaeb…` (§2); the
script does not pin it. The tag must match `^v[0-9]+\.[0-9]+\.[0-9]+(-[A-Za-z0-9.]+)?$` (also enforced by
`release-sign.yml`). The script is resumable; each phase skips work already done.

1. **Preflight.** Clean tree; `HEAD == origin/main`; tag free locally and on origin; `check-versions.sh`
   passes; at least one passing and no failed CI run on `HEAD` (cancelled runs count as neither);
   `docker`, `gh`, `node`, `python3` present; **≥ 25 GB free**; `reproduce/METHOD_ID` equals the
   `libzync-product mainnet` id of `reproduce/LIBZYNC_IDS`.
2. **Build the Linux hosts**: `prover/build-release.sh cpu` and `cuda`, with `SKIP_GROTH16=1`, `RZUP_TIMEOUT`
   defaulting to 7200 and `HAZYNC_REUSE_TARGET=0`: **every C/C++/CUDA object is compiled from source**, in an empty
   `prover/target/clean-<mode>` that is deleted before and after the build (see "Why a release build is clean"
   below). **A prebuilt host is accepted** (not rebuilt) when `dist/.built-from-<asset>` **and**
   `dist/.clean-build-<asset>` (written only by a clean build) equal `HEAD` **and** it carries the canonical id: asked with `method-id` where it runs, read from its bytes
   (`scripts/embeds-method-id.sh`) where it cannot (the CUDA host on a box with no driver).
   `build-release.sh` stages the published mainnet ELF at `dist/.libzync-guest/mainnet.bin` (or set
   `HAZYNC_GUEST_ELF`).
3. **The Windows hosts** (step 2b): never built here. `scripts/windows-host.sh fetch <HEAD> …` takes the
   `hazync-host-windows-x86_64-cuda` artifact of a `windows-prove.yml` RELEASE BUILD run **of this commit** whose
   `build-cuda` job passed, checks that the zip holds only `host.exe` + `cudart64_*.dll`, that `host.exe` embeds the
   published guest byte for byte and carries the image id, and zips it as `hazync-host-x86_64-windows-cuda.zip`. The
   same for the CPU host: the `hazync-host-windows-x86_64-cpu` artifact of a run whose `prove` job passed, `host.exe`
   alone, importing only DLLs Windows ships (`scripts/pe_imports.py --cpu`: no `nvcuda.dll`, no Visual C++ runtime; the
   job builds it with `-C target-feature=+crt-static`), zipped as `hazync-host-x86_64-windows-cpu.zip`. The CUDA host
   still imports the Visual C++ runtime; the installer puts it beside `host.exe` (app-local), and a hand download
   needs the Microsoft Visual C++ Redistributable (x64).
   Artifacts expire after 14 days, so dispatch the workflow close to the release.
4. **Package** (`scripts/package-release.sh` with `TAG`): `hazync-worker` (`VERSION` stamped from the tag and
   asserted), `hazync-coordinator.py`, `hazync-run-workers.sh`, `hazync-verify.js` (from
   `swiftsync-verify-wasm/swiftsync-verify.js`) and `hazync-verify.wasm` via `swiftsync-verify-wasm/build.sh`, only
   if a `wasm32-unknown-unknown` target is installed (otherwise it warns; stage a wasm built elsewhere in `dist/`).
   The x86_64 verifier (`swiftsync-verify`) and every zAPP CLI are built every time, in one run of
   `reproduce/verifiers-release.sh` (docker only): `git archive` of HEAD at fixed paths, in
   `reproduce/verifiers.Dockerfile` (the hosts' `ubuntu:22.04` by digest, apt from a dated snapshot, Rust 1.99.0's
   component archives by SHA-256), with an empty cargo home and target, **not** with the release box's cargo. No
   environment variable changes the image or the compiler. Each binary must be the bytes `reproduce/verifiers.expected`
   records, or it is not staged (`VERIFIERS_DIR=<an earlier --out dir>` takes a build made elsewhere, under the same
   checks). `release-sign.yml` builds `hazync-verify-aarch64` the same way (`scripts/build-linux-verifier.sh aarch64`,
   a wrapper) and `sign` compares every verifier CLI on the release with the record; CI's `verifiers-reproducible`
   job rebuilds them all on every push (Fable f3 #4, 30.11.2026).
5. **Gate.** `dist/` must hold **exactly** the nine `release` assets of `scripts/release-assets.txt`, nothing
   else: it is not cleaned between releases, so move stray files out first. Then `scripts/check-dist.sh dist`:
   every staged artifact must belong to the canonical guest, and every Linux ELF must need **glibc 2.34 at most**
   (`scripts/check-glibc-floor.sh`; see "The glibc floor" below). The CUDA host, if it cannot run here, is **checked
   from its bytes** unless an operator passes `HAZYNC_ATTEST_hazync_host_x86_64_linux_gnu_cuda=<id measured on a
   GPU>` (preferred; the bytes must still agree). The Windows zip is checked from its bytes;
   `HAZYNC_ATTEST_hazync_host_x86_64_windows_cuda_zip=<id>` may be passed by an operator who ran it. Then
   `scripts/check-release-verifiers.sh dist` runs the staged verifiers on the real mainnet block 1 receipt by this
   release's image (and the CLI on v0.24.0's 1..200 receipt) and on tampered copies.
   **Step 4b, the real-GPU gate:** `scripts/release_gpu_gate.py check` must find `dist/.gpu-gate-linux-cuda.json`
   and `dist/.gpu-gate-windows-cuda.json` naming **exactly** the staged CUDA host's, Windows zip's and verifier's
   sha256s, this release's image, `PASS`, and (Linux) a Blackwell **and** a pre-Blackwell card that each proved and
   verified every gate block. Otherwise the script stops before tagging and prints the gate command with the staged
   host's sha256 (a dry run reports it and goes on). Run the gate, then re-run the same `release.sh` command: it
   resumes. Rebuilding a host changes its sha256 and voids its marker.
6. **Publish.** Annotated tag pushed, then `gh release create` with **all nine** assets in one call
   (`release-sign.yml` signs what is attached at publish and picks up nothing later); the release is read back
   and must carry exactly those nine, each the staged size.
7. **Wait for signing**: the `Sign release` run whose `headBranch` is the tag. It builds `hazync-verify-aarch64`,
   checks it (under qemu) with `check-release-verifiers.sh --cli`, builds and tests the Windows installer (about
   5 minutes), and adds `SHA256SUMS.txt` and `.asc`. On
   failure or timeout the script prints how to re-run it and keep `latest` on the last signed release.
8. **Manifest**: `SHA256SUMS.txt` must list the ten assets plus every `sign` binary (`hazync-verify-aarch64`, the
   installer), with the staged files' hashes; the release must carry exactly the **14** assets of `scripts/release-assets.txt`;
   `SHA256SUMS.txt.asc` should verify (reported, not fatal, if the key is not imported locally).
9. **`latest`**: set `make_latest`, read `/releases/latest` back, then download
   `/releases/latest/download/hazync-verify-x86_64-linux-gnu` until it contains the canonical id.

Check the count yourself afterwards:

```bash
gh release view vX.Y.Z --json assets --jq '.assets|length'    # want 13
```

**`release-sign.yml`** (on `release: published`, or `workflow_dispatch` with a tag). First `release-gate`: the
tag's commit must be on `main` (`main...<commit>` is identical or behind) and `scripts/release-ci-gate.sh` must pass on
it; nothing is built, attached or signed otherwise. `prior-signature` reads the release's existing manifest, if any,
and verifies it against the pinned maintainer key (`tools/win-gui/verify_manifest.py`) before anything trusts it. Then:
builds `hazync-verify-aarch64` from the tag, asserts its embedded id, runs it on the real and tampered receipts, and
attaches it; calls `windows-installer.yml` with `release: true` (the tag's app around the release's own prover and
worker; installed, used and uninstalled on the runner, with the installed `host.exe` checked byte-identical to the
zip's) and attaches the installer. `sign` (in the `release` environment, which holds the key and needs the owner's
approval) refuses unless the tag still points at the gated commit, downloads the `hazync-*` assets, refuses unless they
are exactly `scripts/release-assets.txt` at the tag, checks that every key tarball, host and verifier carries the
tag's published images (`reproduce/engine-release.tsv`), and that every asset is what the tag's tree builds (Fable f3
#2): hzengine = `reproduce/hzengine.expected`; each record = its `reproduce/engine-ids.expected` line (id, pin) and its
tarball's `guest.vmexe` = that line's `vmexe`; each `.wasm` = its README's pin; the glue, `hazync-coordinator.py` and
`hazync-run-workers.sh` = the tag's files; `hazync-worker` = `coordinator/hazync` stamped with the tag;
`hazync-engine-build.txt` names the commit and the tag's recipe, patches and lock. It then writes `SHA256SUMS.txt`
headed by `# hazync <tag> commit <sha> image <id>`, signs it, and uploads `SHA256SUMS.txt` and `SHA256SUMS.txt.asc`.
A re-sign (dispatch on an existing tag) must find the release's current manifest verifying and may not change any hash
in it. An aarch64 verifier or installer already on the release is kept only when the verified existing manifest signs
it (PyInstaller and Inno Setup are not byte-reproducible); one no verified manifest names is replaced by CI's build.
The installer is compressed, so the sign step checks only that it is an Inno Setup installer; the tie to the signed
zip is the byte check above. Tested by `scripts/test-release-sign.sh` (review 11-12, release #2; Fable f3 #1, #2, #8,
#13).

#### Repository settings the signing path needs (Fable f3 #1)

The workflow cannot protect the key by itself: on `release: published` GitHub runs the workflow file of the tagged
commit, so a tag on a commit that is not on `main` brings its own `release-sign.yml`, and a repository secret reaches
any workflow a writer pushes on any branch. These settings are the control; set them by hand (only the owner can):

1. **Environment `release`** (Settings → Environments → New environment, name `release`):
   - Required reviewers: the owner's account; enable "Prevent self-review" only if a second person will approve.
   - Deployment branches and tags: "Selected branches and tags", add the tag rule `v*` (the `release: published`
     run) and the branch rule `main` (a re-sign by `workflow_dispatch` run from `main`).
   - Environment secrets: `GPG_PRIVATE_KEY` and `GPG_PASSPHRASE` (the values now in the repository secrets).
2. **Delete the repository secrets** `GPG_PRIVATE_KEY` and `GPG_PASSPHRASE` (Settings → Secrets and variables →
   Actions → Repository secrets) once the environment holds them. Until they are gone, the environment adds nothing.
3. **Tag ruleset for `v*`** (Settings → Rules → Rulesets → New tag ruleset): target `refs/tags/v*`, enforcement
   Active, no bypass list (or the owner alone); rules "Restrict creations", "Restrict updates", "Restrict deletions"
   and "Block force pushes". A release tag cannot then be made, moved or removed by anyone else.
4. **`main`'s branch protection**: turn on "Do not allow bypassing the above settings" (`enforce_admins`), so a red
   or unreviewed push cannot land on `main` and then pass `release-gate`'s "on main" test. Optional: also require the
   other jobs `scripts/release-ci-gate.sh` names (today only `accumulator-tests`, `soundness-suite`,
   `dependency-audit`, `reproducible-image-id` are required); the release gate checks them either way.
5. **Actions → General → Workflow permissions**: "Read repository contents and packages permissions" (the default
   token read-only; the jobs that write ask for it), and leave "Allow GitHub Actions to create and approve pull
   requests" off.
6. **bitcoin-ghost/ghost holds the same key.** Its writers and workflows are in the same trust set: give it the same
   environment and ruleset, or (better) sign Hazync with a key or signing subkey of its own and publish its
   fingerprint in SECURITY.md and `tools/win-gui/appupdate.py`.

**The CUDA kernels' targets.** `prover/build-release.sh` sets `NVCC_FLAGS` to native SASS for sm_80, 86, 89, 90 and
100 plus compute_100 PTX. Cards outside that list run from the PTX: Blackwell workstation and server cards such as
the **RTX PRO 6000 (sm_120)** JIT-compile the kernels on the **first prove of a fresh machine** (about 10 minutes),
then use the driver's cache. Adding a target costs build time (ptxas assembles each architecture in turn, ~6–7 min
per kernel file, per the script's note) and was not done for v0.24.0.

**Not automated, still required:** repoint running provers (`run-workers.sh` checks the id only at startup, #99).
Proving the CUDA hosts on real GPUs is no longer a post-release chore: `release.sh` refuses to publish without it.

#### The real-GPU gate (`scripts/release-gpu-gate.sh`)

> RISC Zero record (v0.27.1). The engine's gate replaces it on this branch: the note at the top of this page and
> [`../engine/gpu-gate/README.md`](../engine/gpu-gate/README.md).

**Why.** v0.26.1 and v0.27.0 published a Linux CUDA host that segfaulted on its first GPU step on an RTX PRO 6000
(gdb: `cuStreamSynchronize` ← `stream_t::Dmalloc`, non-pooled branch ← `NTTParameters` ← `sppark_init`), while
v0.26.0 proved the same block on the same pod. The release box has no GPU, so every check before publishing read
the binary's **bytes** (ids, imports, sizes, `check-dist.sh`, `check-release-verifiers.sh` on the CPU binaries) and
none ran a CUDA kernel. The gate runs the **exact staged binary** on real cards before anything is tagged.

**What it proves.** The blocks of [`prover/testdata/libzync/gpu-gate/GATE`](../prover/testdata/libzync/gpu-gate/GATE):
block **170** (the first transaction; 4 segments) and the full block **200,000** (388 transactions, 1,231 inputs, 2
chunks, 52 segments at po2 21), each from its **real-state leaf bundle**, exactly as a board prover proves a leaf
(`HAZYNC_LEAF_BUNDLE=leaf_<h>.bin host libzync-prove-range h h unused leaf out`). The bundles are the
`libzync-prep` cuts of the paper prep on `hazync-proof` (image `46666b6f`), with prep's `state_<h-1>.json` and
`state_<h>.json`, pinned in `SHA256SUMS` beside them (the same files and hashes as the cost-curve run's
`raw/inputs.sha256`). ⚠ A re-baseline (a new image) needs new bundles, like the reference receipt (§3.5): the gate
then fails at the verifier, never passes on a stale fixture.

**How** (`scripts/release_gpu_gate.py run`, from the maintainer's laptop, where `~/.hazync/runpod.key` is):

1. Refuses before renting anything unless the release box's staged `hazync-host-x86_64-linux-gnu-cuda` has the
   sha256 you passed (step 4b prints it) and the staged verifier is there; `--dry-run` stops there. Then it lists the
   account's pods: a leftover `hz-relgate-*` pod (an earlier run that died) is **refused** (`--sweep-first` releases
   it), and every other pod (the sponsor bot, a fleet) is **named** but left alone. Then the SECURE stock: each
   role keeps only the types the catalogue shows in stock, and if either role has none, nothing is rented.
2. Rents **in parallel**, SECURE cloud, pods named `hz-relgate-<sha8>-…`: a **pre-Blackwell** card, the **A40**
   (sm_86, $0.49/hr), else an **RTX A5000 / A6000** (sm_86) or an **L40S** (sm_89); and a **Blackwell** card, the
   **RTX PRO 4500** ($0.72/hr), else the **RTX PRO 6000** ($2.09/hr). Each pod's only SSH key is a throwaway.
3. As soon as SSH answers, the pod's **dead-man** is armed (`release-gpu-gate-pod.sh --deadman <s> <pod id>`):
   after the rest of the time cap plus 25 minutes (more than a 15-minute harvest plus a 6-minute terminate, so it
   never races the laptop's own release) the pod removes **itself**, with the pod-scoped key RunPod injects
   (`RUNPOD_POD_ID`, `RUNPOD_API_KEY`, "Pod-scoped API key" in RunPod's environment-variable reference):
   `runpodctl pod delete`, the REST `DELETE`, then `runpodctl pod stop`; if none of them took, it logs **COULD NOT
   REMOVE THIS POD** and kills the gate's workload, and the pod bills until `sweep`. It refuses to act unless
   `RUNPOD_POD_ID` is the id it was armed with. Each step that answered is in `deadman.log`, harvested with the rest.
   ⚠ Not yet seen working on a real pod: whether the pod-scoped key may delete its own pod is not documented. A
   stopped pod releases its GPU and still bills its volume disk (RunPod's "Manage Pods"). ⚠ **Between the create
   and SSH answering (up to the 15-minute boot wait) there is no dead-man**: a laptop lost in that window leaves
   the pod to `sweep`.
4. The **release box pushes the staged host straight to each pod** (the run's key is copied to a private temp dir
   there and removed after): 425 MB through a domestic uplink would be most of the bill. Fixtures and
   `scripts/release-gpu-gate-pod.sh` go from the laptop.
5. On the pod: `nvidia-smi`, the host's sha256 against yours, the fixtures against their sums, `method-id`, then
   each gate block, timed. No retry: a gate that retries hides the fault it exists to see. A script that dies
   without a result is seen at the next poll (`POD_SCRIPT_DIED`).
6. **Fail fast**: when either card ends without `PROVED`, the other is stopped at once. Every step is a subprocess
   the caps can kill. **Harvest first, then terminate** (`terminate_confirmed`), whatever happened, with a 5-minute
   harvest deadline on a failure (15 on success); every 2 minutes a listing by the run's prefix releases a pod RunPod
   made although the call failed (and counts it in the spend); at the end a sweep (`release_until_clean`) during
   which further Ctrl-Cs are ignored. Ctrl-C, SIGTERM, SIGHUP and SIGQUIT all take this path.
7. Caps: `--max-usd` (default **$4.00**, derived under **Cost**) on **this run's own** spend, estimated from its
   pods' $/hr × time alive (lost creates included) × 1.15, checked every second. It fires early by what the live
   pods can still cost after it (a full 15-minute harvest plus the 6-minute terminate budget, each), so the total
   stays under the cap; and before renting, a cap that could not even cover that for the dearest in-stock types at
   ceiling prices is refused. A pod RunPod
   prices at $0 (or not at all) is counted at its type's ceiling, never as free, and a pod whose termination was not
   confirmed keeps counting. The balance is read every 5 min only to **warn** when other pods on the key are
   spending. `--max-min` (default **60**). The gate refuses to run from a checkout with uncommitted changes (it
   names them) or whose git state it cannot read, and a `--work` inside the checkout: **keep `--work` and every
   piece of evidence outside the checkout**, or the next run finds the tree dirty.
8. The **staged verifier**, fetched to the laptop and checked by sha256 (it needs glibc 2.34 at most since it is
   built in ubuntu:22.04, below), checks every harvested receipt: `hazync-verify --anchor state_<h-1>.json --expect
   <h>:<hash> block_<h>.rcpt` must say `HAZYNC_VERIFY_DEMO` (a valid proof from the given anchor; exit 2) with
   the `--expect` check passed and no failed check, and the pod's `state_<h>.json` must equal prep's in every field
   but `anchor_id` (a leaf is a base step on S(h-1)). One receipt with a byte flipped must be **refused**, or the
   gate fails: a verifier that accepts it is checking nothing. Checked 20.11.2026 against a real CPU proof of
   leaf 170 (image `46666b6f`, 918 s): exit 2 and `SWIFTSYNC_VERIFY_DEMO … FROM THE GIVEN ANCHOR ONLY` with
   `[ok] --expect`; tampered, a wrong `--expect` hash or a wrong anchor: exit 1; the states differ only in `anchor_id`.
9. All passed: `dist/.gpu-gate-linux-cuda.json` on the release box (host, verifier and fixture sha256s, image, the
   laptop checkout's **commit**, each card's name and compute capability, every block's receipt sha256, prove time
   and verdict, spend, who ran it), and every receipt's sha256 appended to `dist/.gpu-gate-history.txt` and
   `~/.hazync/gpu-gate-receipts.txt`. Evidence stays in `--work` (default a new temp dir). Step 4b requires the
   marker's commit to be the release commit and its fixtures to be this tree's: **run the gate from a checkout of
   the release commit**.

⛔ **After ANY abnormal exit** (the laptop slept, crashed or lost its network, a `kill -9`, a "PODS MAY STILL BE
BILLING" line), run:

```bash
scripts/release-gpu-gate.sh sweep               # lists every hz-relgate-* pod on the key
scripts/release-gpu-gate.sh sweep --terminate   # and releases them
```

The next `run` refuses to start while one is listed. ⚠ `sweep --terminate` releases **every** `hz-relgate-*` pod on
the key, including one a concurrent gate run elsewhere is using: run one gate at a time per RunPod key.

**Cost** (an estimate, not yet measured end to end): per pod ~5 min boot + ~2 min push + the proves (block 200,000
is ~2 min on a PRO 6000 by the cost curve's R1 line; an A40 is slower, assume ~3x); ~15 min x ($0.49 + $0.72)/hr
≈ **$0.30**, or ≈ **$0.65** if the PRO 6000 stands in for the PRO 4500.

**The default cap, $4.00**, is set so a normal run that meets every worst case still finishes: both boots take the
full 15 minutes, the pre-Blackwell card is the slowest (proves at ~3x a PRO 6000: leaf 170 ~3 min, block 200,000
~6 min) and both are charged at the ceiling prices of the dearest fallback types. Pre-Blackwell: 15 + 2 push + 3 + 6
+ 2 harvest = 28 min at $1.20/hr (L40S ceiling) = $0.56. Blackwell: 15 + 2 + 1 + 2 + 2 = 22 min at $2.60/hr (PRO
6000 ceiling) = $0.95. Spent: $1.51 x 1.15 = **$1.74**. The cap also holds back what the two live pods can cost after
it fires, ($1.20 + $2.60)/hr x (900 + 360) s x 1.15 = **$1.53**, so it fires at $1.74 + $1.53 = $3.27 in that case:
under $4.00. The cap is in the code beside `--max-usd` (`scripts/release_gpu_gate.py`).

```bash
export RUNPOD_API_KEY_FILE=~/.hazync/runpod.key     # the default
scripts/release-gpu-gate.sh run --source hazync-coord:/root/<release checkout>/dist --host-sha256 <sha> --dry-run
scripts/release-gpu-gate.sh run --source hazync-coord:/root/<release checkout>/dist --host-sha256 <sha> --work ~/relgate-vX.Y.Z
```

`--source` may also be a local `dist/` (the laptop then uploads the host itself, slowly, and writes the marker
there; copy it to the release box's `dist/`).

**The Windows CUDA host** (CI has no GPU, so this one is manual, and `release.sh` waits for it). Its marker says
**ATTESTED**, not proved, and step 4b prints it that way: the receipt shows *a* host of this image proved block 170;
that it was the staged zip's `host.exe` on that card is the maintainer's word, made checkable as far as it can be:

1. Copy the **staged** `dist/hazync-host-x86_64-windows-cuda.zip` from the release box to the Windows PC, unzip it,
   and put `leaf_170.bin` (from `prover/testdata/libzync/gpu-gate/`) and `scripts/release-gpu-gate-windows.ps1`
   beside `host.exe`.
2. In PowerShell there (`-Pascal` for a GTX 10-series card: the opt-in floor, #727):
   ```powershell
   powershell -ExecutionPolicy Bypass -File release-gpu-gate-windows.ps1 -Leaf leaf_170.bin -Zip ..\hazync-host-x86_64-windows-cuda.zip [-Pascal]
   ```
   It hashes the `host.exe` it runs and the zip (`-Zip` is required: the zip also carries `cudart64_12.dll`), asks
   `nvidia-smi` for the card, runs `method-id`, proves block 170 and writes `gate-windows.json` (every sha256, the GPU,
   the timing). Every native program runs through `Start-Process` with its output redirected to files: under Windows
   PowerShell 5.1, `& host.exe … *> log` with `$ErrorActionPreference = "Stop"` dies at the prover's first stderr
   line (empty log, `$LASTEXITCODE` -1). `scripts/test-release-gpu-gate-windows.sh` runs the script under 5.1 where
   one exists (WSL) with a fake `host.exe` that writes to stderr, and checks its shape everywhere.
   **The segment size** follows the card's memory, from the app's table (`tools/win-gui/supervisor.py`
   `_SEG_PO2_FOR_VRAM`; the test checks the two are equal): the host's default, 21, peaks near 22 GB and ran out of
   memory on a 4 GB GTX 1050 Ti in the v0.27.1 gate, where 18 proved block 170 in 297 s. `-SegPo2 N` or an
   `HAZYNC_SEG_PO2` already set overrides it; the report records `seg_po2` and where it came from. The script warns
   below 3 GB free on the drive: that gate's first runs also stopped at 1.4 GB free ("not enough space on the disk").
3. Bring `gate-windows.json`, `out\block_170.rcpt`, `prove.log` and the zip back and record it:
   ```bash
   scripts/release-gpu-gate.sh record-windows --source hazync-coord:/root/<release checkout>/dist \
       --report gate-windows.json --receipt block_170.rcpt --log prove.log --zip hazync-host-x86_64-windows-cuda.zip
   ```
   It refuses unless the zip is the staged one, the report's `host.exe` sha256 is the staged zip's `host.exe`, the
   receipt and log are the ones the report names, the prove exited 0 on a named GPU with this image, and the receipt
   was **never used as evidence before** (not in the Linux marker, `dist/.gpu-gate-history.txt` or
   `~/.hazync/gpu-gate-receipts.txt`, except as a Windows record of this same `host.exe`, so a re-record is allowed:
   a proof is randomised, so a fresh run never repeats one; history that cannot be read is a refusal, not "none");
   then the staged verifier must accept it and refuse a tampered copy. Step 4b also refuses a Windows receipt that
   is one of the Linux gate's.

⚠ **The markers catch mistakes; they are not tamper-proof.** Anyone who can write the release box's `dist/` can
write a marker that passes step 4b. They stop a rebuilt, swapped, stale or untested binary from being published
by accident, which is what happened in v0.26.1 and v0.27.0.

**Tests** (no network, no GPU, each with a control that must fail): `scripts/test_release_gpu_gate.py` (against a
fake RunPod and pod, with the real sponsor_bot release code: every pod released on every path, including SIGHUP and
lost creates, with per-pod terminate alone and with the sweep alone; fail-fast; the run's own spend cap; leftover
and other pods; the stock check and fallback; the dead-man armed; judge's refusals; record-windows' refusals,
including a reused receipt), `scripts/test-release-gpu-gate.sh` (release.sh's own step 4b against a fake `dist/`:
refused without a marker, with a wrong sha, commit or fixtures, after a rebuild, without a Blackwell card, for
another `host.exe`, ...; proceeds with the right ones and says PROVED / ATTESTED; the clean-build stamp; the
dead-man's calls, with stub `runpodctl`/`curl`).

#### The glibc floor (every Linux binary runs on Ubuntu 22.04 / Debian 12)

The hosts were always built in `ubuntu:22.04` and need `GLIBC_2.34`. The verifiers were not: the x86_64 one was
built with the release box's own cargo (24.04) and the aarch64 one on an `ubuntu-latest` runner, so every release
from v0.23.0 to v0.27.0 shipped verifiers needing `GLIBC_2.39`. Measured 20.11.2026 from the published assets
(`.gnu.version_r`):

| release | hosts (CPU, CUDA) | `hazync-verify-x86_64-linux-gnu` | `hazync-verify-aarch64` |
|---|---|---|---|
| v0.23.0 | — | 2.39 | 2.39 |
| v0.24.0, v0.25.0, v0.26.0 | 2.34 (v0.26.0) | 2.39 **weak**: runs on 22.04, warns on every run | 2.39 |
| v0.26.1, v0.27.0 | 2.34 | 2.39: **does not start** on 22.04 | 2.39 (v0.27.0) |

Now `reproduce/verifiers-release.sh` builds both in the hosts' pinned image and refuses its own output above 2.34
(`scripts/build-linux-verifier.sh {x86_64|aarch64}` wraps it for one binary), and `check-dist.sh` refuses any staged Linux ELF above 2.34, weak or not, and any non-numeric
`GLIBC_*` need (`GLIBC_ABI_DT_RELR` from `-Wl,-z,pack-relative-relocs` needs glibc 2.36; `GLIBC_PRIVATE` is internal),
reading the needs from the program headers, not the strippable section headers (`scripts/test-glibc-floor.sh`,
with a control). The published v0.26.1 and v0.27.0 verifiers stay broken on 22.04
until the next release replaces them.

#### Why a release build is clean (`prover/build-release.sh`)

> RISC Zero record: `vendor/sppark` and the vendored RISC Zero crates left the workspace with C8 step 4f.
> Since 30.11.2026 the host is built by `reproduce/host-release.sh` in an empty cargo home and target every time, and
> its bytes are compared with `reproduce/host.expected` ("The Linux product host's recorded build" above): the
> clean-build stamp, `HAZYNC_REUSE_TARGET` and the `flock` described below are gone. Kept as the record of why.

v0.26.1's and v0.27.0's crash was a **warm target**: #727 changed `vendor/sppark/sppark/util/gpu_t.cuh` (`stream_t`
gained members) and `all_gpus.cpp`, and the release box reused `prover/target`. Vendored, sppark's `build.rs` watched
nothing (its `rerun-if-changed` lines only ran in sppark's own repo layout, and its `rerun-if-env-changed` lines
switched off cargo's "re-run on any package change"), so `libsppark_cuda.a`, which constructs every `stream_t`, was
never rebuilt, while `risc0-sys` (whose builder watches its include directories) recompiled `supra/ntt.cu` against
the new header: one binary, two `stream_t` layouts. `scripts/test-build-rerun.sh` reproduced this with real cargo (deleted with C8 step 5).
Two fixes, each sufficient alone:

- **The vendored build scripts watch their headers** (`HAZYNC_RERUN_ON_HEADERS`): sppark watches its header tree;
  `risc0-circuit-rv32im-sys`, `-keccak-sys` and `risc0-groth16-sys` read every `DEP_*_ROOT` include directory through
  `watch_dep`, which emits `cargo:rerun-if-changed=<dir>`; `risc0-build-kernel` watches include directories for C++
  kernels too. Cargo scans a watched directory **recursively, by mtime**, and allows absolute paths outside the
  package, so a `DEP_*` path can be watched. And when a `links` dependency's build script re-runs, cargo re-runs
  every dependent build script, because that output is newer than theirs. Limits: mtime, not content (a header
  restored with an old mtime, e.g. `cp -p`, is not seen), and only what is declared.
- **A release never trusts a warm target**: `build-release.sh` builds in `prover/target/clean-<mode>`, deleted before
  and after (`HAZYNC_REUSE_TARGET=1` keeps it for iterating, and then writes no `.clean-build-<asset>` stamp, so
  `release.sh` rebuilds that host). The stamp is `<commit> <sha256 of the binary>`, removed before the binary is
  moved in and written after, and `release.sh` checks both halves. Two builds of one mode in one checkout are
  refused (`flock` on `dist/.build-release-<mode>.lock`). Cost: the Rust dependencies are rebuilt every release (minutes, next to the CUDA
  kernels); disk is unchanged (the target is removed after the copy-out).
- **ONE-TIME, on the release box:** the `prover/target/release` left by earlier releases is no longer used (and is
  root-owned). `release.sh`'s preflight says so while it exists; delete it once:
  `docker run --rm -v "$PWD/prover:/p" ubuntu:22.04 rm -rf /p/target/release`.

Neither change touches the guest: the image id is unaffected (`scripts/check-guest-inputs.sh`).

### 3.3 Verifying the published assets

```bash
curl -fLO https://github.com/hazync/hazync/releases/download/vX.Y.Z/hazync-verify.wasm
curl -fLO https://github.com/hazync/hazync/releases/download/vX.Y.Z/SHA256SUMS.txt
curl -fLO https://github.com/hazync/hazync/releases/download/vX.Y.Z/SHA256SUMS.txt.asc
gpg --verify SHA256SUMS.txt.asc SHA256SUMS.txt && sha256sum -c --ignore-missing SHA256SUMS.txt
```

Then confirm `latest`, via the **`latest`** URL (the versioned URL can be right while `latest` is wrong). For a
pre-release (`-beta.N`, `-rc.N`) the check is the other way round: `latest` must still be the last full release
(v0.27.1 while the 1.0.0 betas run), and `release.sh` step 8 checks exactly that:

```bash
gh api repos/<owner>/<repo>/releases/latest --jq .tag_name    # must be the tag just cut
curl -sL -H 'Cache-Control: no-cache' -o v \
  https://github.com/<owner>/<repo>/releases/latest/download/hazync-verify-x86_64-linux-gnu
grep -ac <new-id> v    # want 1
grep -ac <old-id> v    # want 0
```

### 3.4 Deploying the browser verifier

> RISC Zero record. hazync.org still serves the RISC Zero module (v0.27.1's); the engine's verifier page is ROADMAP
> 3.5, deployed with 1.0.0, and the steps below change with it (the engine module takes an image, a key and its pin).

Served at `https://hazync.org/verify/` (from `hazync/hazync-web`). A stale module has the same size and
exports as a correct one, so it is caught only by calling it. Deploy after every release whose
`hazync-verify.wasm` differs from the deployed one (every libzync release on RISC Zero: a new RISC Zero version or image moves
it), and on an id change in the **same cutover** as the coordinator binary swap and board reset (earlier rejects the
live old board; later rejects the new one). Since v0.23.0 the module is the libzync verifier
(`swiftsync-verify-wasm`), and its glue `hazync-verify.js` has the libzync API (`loadVerifier`, `verify({network,
image, receipt})`, `imageId(network)`), not the first design's: serve the release's `.wasm` and `.js` **together**. From v0.27.0 the
core module has no `verifyHeaders`: the header checks are the header-chain zyncAPP's own module
([`../zapps/headers/wasm/`](../zapps/headers/wasm/README.md), `zapp-headers.js`), and a page that loads the new core
module and still calls `verifyHeaders` on it finds no such function, so deploy the two **in the same change**.

Note: the source says "both sites"; bitcoinghost.org/hazync was retired 2026-09-16, so hazync.org is the only
site serving the verifier.

**`hazync/hazync-web`** (its `README.md` lists the pins):

1. Copy the verified wasm to `verify/hazync-verify.wasm`, and the release's `hazync-verify.js` (this repo's
   `swiftsync-verify-wasm/swiftsync-verify.js` at the tag) to `verify/hazync-verify.js`.
2. Update the release version and wasm sha256 where pinned: `deploy/deploy.sh` (`want=` and its message),
   `tools/check.py` (`WASM_SHA` and its message), `README.md`, `devs/index.html` (hash, release link, and on a
   re-baseline the program-id table), `explorer/index.html` (release named beside the in-browser verifier).
3. `deploy/deploy.sh` (dry run; refuses on a wasm hash mismatch, runs `tools/check.py`), then
   `deploy/deploy.sh --go`.

**The web box** (`152.53.86.216`): back up the live module under its old id or tag, then install:

```bash
sudo cp -p /var/www/hazync/verify/hazync-verify.wasm \
           /var/www/hazync/verify/hazync-verify.wasm.<old id or tag>
sudo install -o www-data -g www-data -m 644 hazync-verify.wasm \
           /var/www/hazync/verify/hazync-verify.wasm
```

If the loader changed, install `hazync-verify.js` beside it the same way (its path is inferred from the
served URL, not a deploy script).

**Check over the wire:** `./scripts/check-deployed-verifier.sh` (hazync.org is the `HAZYNC_SITE` default).
It requires: the served loader byte-identical to `swiftsync-verify-wasm/swiftsync-verify.js`; the served wasm
size equal to the release asset and `swiftsync-verify-wasm/README.md`'s `raw`; `imageId('mainnet')` and
`/api/meta`'s `method_id` equal to `reproduce/METHOD_ID`; the live spine verified (verdict `ok` or `demo`) and
genesis-anchored in the served module; a one-bit-flipped spine not verified. (`release.sh`'s closing message still
says this script drives the first design's module; the script itself was rewritten for the libzync glue.)

After the release: restart provers on the
new binaries (on a re-baseline, purge their bundle caches, §3.5).

### 3.5 Re-baseline (the guest id changed)

> RISC Zero record. On the engine an image change is a new `reproduce/engine-release.tsv` line set from the container
> build, and the board (from 1.0.0) proves from genesis again under it.

**libzync on RISC Zero.** The ids live in `reproduce/LIBZYNC_IDS` and `reproduce/METHOD_ID`. ⛔ **A pinned image comes only
from the container, from a clean environment:** `reproduce/libzync-ids.sh` unsets every `HAZYNC_*` variable before it
builds (a lever such as `HAZYNC_NO_SCRIPTS` or `HAZYNC_HASHWRITER_BUF` left set would change the image while the line
printed still names the plain one), and the Core and secp trees are the ones `scripts/libzync-base.sh` makes from the
pinned sources and `patches/`. A laptop or hand build gives another id by design (absolute paths) and is never pinned.
Pin new ones from two agreeing `reproduce/libzync.Dockerfile` runs with `python3 reproduce/pin-libzync-ids.py <ids file> <source commit>`, which
also rewrites the verifier tables in `swiftsync-verify` and `swiftsync-verify-ffi`; and `check-versions.sh` checks the documented sites.
The RISC Zero board restarted from genesis on an id change, because every leaf bundle is stamped with the image that
prepared it: for v0.24.0 (`863c9ce3` → `8888d59c`) that was step 0 of
[`coordinator/deploy/libzync/SWITCH.md`](../coordinator/deploy/libzync/SWITCH.md). The rest of this section is the
**first design's** procedure (`rebaseline-id.sh` is now `history/scripts/rebaseline-id.sh`, the SNARK fixtures and
the first design's verifiers are under `history/`, and the bridge has no libzync counterpart), kept as the record.

A guest change moves `METHOD_ID`; the coordinator then (correctly) rejects every proof on the board, which
restarts from genesis. Batch guest changes deliberately.

**The mechanical half is scripted. Do not hand-edit it.**

```bash
docker build -t hazync-repro -f reproduce/Dockerfile .
docker run --rm hazync-repro                 # the canonical METHOD_ID
./scripts/rebaseline-id.sh <that id>         # rewrites every known site
./scripts/check-versions.sh                  # the backstop, not the discovery mechanism
```

If `check-versions` names a site the script missed, **add it to the script**.

⛔ **Known bug (verified 2026-09-14, not yet fixed): `rebaseline-id.sh` exits 1 at its last check**
(`::error::reproduce/METHOD_ID does not end with the new bare id`): it checks `tail -1`, but the file ends
with a comment line. Every substitution has already been applied. Confirm the bare line yourself
(`grep -nE '^[0-9a-f]{64}$' reproduce/METHOD_ID`) and work the closing checklist from the end of the script:
supersession note, regenerate SNARK fixtures, `check-versions.sh`, `check-utreexo.sh`, `check-spec.sh`, cut
the release, deploy the wasm, `check-deployed-verifier.sh`.

**What the script will not do:**

1. Write the **supersession note** into `reproduce/METHOD_ID` (why the id moved and what it cost).
2. **Regenerate `prover/testdata/snark/*.snark`** per `prover/testdata/snark/README.md`. They are proofs by
   the old guest and cannot be re-pointed; until then `snark-verify` / `ci_snark_verify.sh` fail, as they
   should. Needs Groth16 on a **CPU** host (it crashed on every CUDA build tested, #20; not re-measured).
3. Check the wasm and published verifiers **by embedded id** (§2).

**Sites that must change with the id** (each fails looking like something else):

- [ ] `reproduce/METHOD_ID`, FIRST; `reproduce/LINEAGE.tsv` (`scripts/lineage.sh --write`).
- [ ] `CHANGELOG.md`, marked **re-baseline**.
- [ ] hazync.org's pins, including the program-id table in `devs/index.html` (§3.4).
- [ ] `verifier/src/lib.rs` and `verifier-ffi/src/lib.rs` `METHOD_ID_HEX` (literals; `check-versions.sh` fails
      on drift). Published verifier binaries come from `release-sign.yml`: cut a release.
- [ ] `verifier-wasm` embeds `METHOD_ID_HEX`: the served `.wasm` is a pinned artifact and, left stale, rejects
      every new proof.
- [ ] `prover/testdata/snark/*.snark`.
- [ ] **The archive bridge's binary**: it produces the bundles everyone consumes; missing it stalled the board.
- [ ] Docs stating the current id (`docs/OPERATIONS.md`, `SECURITY.md`, `README.md`); `check-versions.sh` enforces.

**Ride-along worth batching into any re-baseline:** journal byte-packing (was #22). risc0 serde commits each
`u8` as a 32-bit word, so a 32-byte Utreexo root costs 128 B; packing saves 96 B per root, ~20% on a
genesis-anchored `[1..1000]` wrap (3,441 → ~2,770 B) and ~25% projected full-chain (~5,360 → ~4,020 B), an
inferred two-point fit. Not worth a re-baseline alone.

**The coordinator swap.** The coordinator derives its expected id from its **own** `HAZYNC_HOST` binary
(`expected_method_id()`, served at `/api/meta`): new binary in, board cleared, workers restarted. Read the real
paths off the unit with `systemctl show` (not `systemctl cat`, which prints superseded drop-in lines; see
[Backup & restore](../coordinator/deploy/RUNBOOK.md#backup--restore)):

```bash
systemctl show hazync-coordinator -p WorkingDirectory -p Environment | tr ' ' '\n' \
  | grep -E 'WorkingDirectory|COORD_DB|COORD_PROOFS|COORD_SPINE|HAZYNC_HOST'
```

Production: `COORD_DB=/var/lib/hazync/coordinator.db`, `COORD_PROOFS=/var/lib/hazync/proofs`,
`HAZYNC_HOST=/usr/local/bin/hazync-host`, checkout `/opt/hazync` (moved from `/root` on 2026-08-02, #58).
Coordinator and bridge both resolve `/usr/local/bin/hazync-host`: one path to swap.

```bash
# 1. BACK UP FIRST (the old ledger + receipts are the record of the previous baseline)
COORD_DB=/var/lib/hazync/coordinator.db COORD_PROOFS=/var/lib/hazync/proofs \
  BACKUP_DIR=/var/lib/hazync/backups /opt/hazync/coordinator/deploy/backup.sh
cd /var/lib/hazync/backups/<STAMP> && sha256sum -c SHA256SUMS    # verify before relying on it
#    Without BACKUP_REMOTE the snapshot is on the SAME disk: copy the DB off-box anyway.

# 2. Stop BOTH services, swap the host (KEEP the old one: it re-verifies archived proofs)
systemctl stop hazync-coordinator hazync-bridge
cp /usr/local/bin/hazync-host /root/hazync-host.bak.<OLD_ID_PREFIX>
install -m755 ./host-new /usr/local/bin/hazync-host
/usr/local/bin/hazync-host method-id                             # MUST equal reproduce/METHOD_ID

# 3. Clear the board: archive, never delete
mv /var/lib/hazync/coordinator.db /var/lib/hazync/coordinator.db.<OLD_ID_PREFIX>
mv /var/lib/hazync/proofs /var/lib/hazync/proofs.<OLD_ID_PREFIX>
mkdir /var/lib/hazync/proofs && chown hazync:hazync /var/lib/hazync/proofs
#    THE SPINE TOO: read COORD_SPINE from the unit (production overrides the default)
SPINE=$(systemctl show hazync-coordinator -p Environment --value | tr ' ' '\n' \
        | grep -oP 'COORD_SPINE=\K.*')
SPINE=${SPINE:-/opt/hazync/coordinator/spine}
echo "spine is at: $SPINE"          # CHECK THIS before moving anything
mv "$SPINE" "$SPINE.<OLD_ID_PREFIX>"
mkdir "$SPINE" && chown hazync:hazync "$SPINE"

# 4. Start BOTH: init_db() reseeds the open ranges; the frontier restarts at 0
systemctl start hazync-coordinator hazync-bridge
curl -s localhost:8899/api/meta      # method_id == the new id, frontier == 0

# 5. Verify no component was left behind
./scripts/check-deployment.sh --local
```

**Then purge every prover's bundle cache.** The contributor CLI caches by height (`BUNDLE_DIR/bundle_<h>.json`)
and never re-fetches an existing file, so a stale bundle keeps failing after the bridge is fixed:

```bash
./coordinator/run-workers.sh 4 --stop           # stops loops AND children (bare pkill misses `python3 ./hazync-worker run`)
rm -rf "$BUNDLE_DIR" ~/.hazync/bundles          # whatever BUNDLE_DIR the workers use
./coordinator/run-workers.sh 4                   # re-fetches; refuses to start on an id mismatch
```

Confirm a bundle re-fetched (fresh mtime, `txs` present). Provers pre-flight with `hazync selftest` against
the new `/api/meta` id, so update every worker's `HAZYNC_HOST` too.

---

## 4 · Release pitfalls (each broke or nearly broke a release)

libzync on RISC Zero:

- **The wasm's bytes depend on the host Rust.** Rust 1.99.0 gives the published `446fdaeb…`; 1.97.1 gives
  `a3a85b7f…`. `build.sh` pins 1.99.0 since 2026-11-12; a new pin means a new published sha (§2).
- **`dist/` must hold exactly the release assets.** It is never cleaned, so a previous release's file or a stray
  build output stops step 5 of §3.2; move it out rather than adding it to the list.
- **The Windows host comes from a `windows-prove.yml` run of the release commit.** Dispatch it before releasing;
  its artifact expires after 14 days.
- **A byte-checked CUDA host is not a working one** (v0.26.1, v0.27.0): both published a Linux CUDA host built from
  a warm target that mixed two layouts of sppark's `stream_t` and segfaulted on its first GPU step; every check on
  the GPU-less release box passed. Release builds are now clean, and step 4b requires the real-GPU gate (§3.2).
- **Blackwell workstation cards JIT on first prove.** The release CUDA host has no sm_120 SASS, so an RTX PRO 6000
  spends about 10 minutes compiling PTX on its first prove on a fresh machine (§3.2). It is not a hang.

The first design (record; several still apply to any release):

- **Stale id read off an old binary** (v0.16.0, three times): exit code + mtime before `method-id` (§2).
- **Non-canonical build paths** (2026-08-03): three ids from one tree; only `/hazync-zkvm` is publishable.
- **Size/sha256/PGP do not detect a stale id**: check embedded id (§2).
- **`make_latest` silently not applied** (v0.15.0): a single PATCH with `draft=false` + `make_latest=true`
  published but left `latest` on the previous tag; a second PATCH with only `make_latest=true` fixed it.
  `gh release edit --draft=false` on a draft did nothing and reported no error.
- **`/latest/download/` CDN caches** for minutes: served the old verifier (1,723,592 B vs 1,726,504 B), both
  passing sha256 against their own manifest; only the embedded id told them apart (§3.3).
- **CUDA release build needs ≥ 25 GB free** (`df -h /`; 21 GB is NOT enough): it went 21 → 4.4 GB at
  **3.7 GB/min** during the toolkit unpack, nearly filling root on a box running services. Reclaim with
  `docker system prune -af` (5.3 GB), `/usr/local/cuda-13.x` (~4.8 GB; the release build brings CUDA 12 in its
  container because risc0-sys's kernels did not compile under CUDA 13, per `prover/build-release.sh`), `~/.hazync/receipts`
  (~3.7 GB for 17k; local copies only).
- **groth16 is ~5 GB; set `RZUP_TIMEOUT` and `SKIP_GROTH16=1`.** `build-release.sh` forwards `RZUP_TIMEOUT`
  only when the caller sets it; at the default the download burns 3 x 300 s of retries (non-fatal: groth16 is a
  runtime rzup component the host does not link). Measured 2026-09-18: **5,314,631,872 bytes** in four files
  (`stark_verify_final.zkey` 3,620,786,504; `preprocessed_coeffs.bin` 1,442,123,704;
  `stark_verify_graph.bin` 251,721,088; `fuzzed_msm_results.bin` 576). ⛔ 488 MB is the Rust toolchain, not
  groth16. Even `RZUP_TIMEOUT=7200` needs ~740 KB/s for two hours:
  `RZUP_TIMEOUT=7200 ./prover/build-release.sh cpu`.
- **Bridge left on the old host** (v0.10.0 stall): it emitted bundles without `txs` and every prover panicked
  with "missing field `txs`". Swap both, run `check-deployment.sh --local`.
- **Old-guest spine left live** (2026-08-02, again 2026-08-03): `COORD_SPINE` is untracked and survives
  `git checkout`; production sets `/var/lib/hazync/spine`, so archiving the default moved an empty directory.
  Only symptom: `spine_hi 8156` with proven 0 / frontier 0, and `/api/spine/proof` failing the new verifier.
- **Ownership** (2026-08-02): services run as user `hazync` since #58; anything recreated by hand must be
  chowned, including `/var/lib/hazync` itself, or sqlite fails with "unable to open database file".
- **Stale prover bundle caches**: purge them; the coordinator served the right bundle all along.
- **Wasm deployed out of step** with the board reset rejects one board or the other: deploy together.
