# The first engine release: a proposal for 6.1 (27.11.2026)

## Decided 30.11.2026: the sequence, and the checklist from every source

The sequence: freeze, then **v1.0.0-beta.1** (a GitHub pre-release: never "latest", so the Windows app's updater and the
/latest/ links stay on v0.27.1; signed, reproducible and gated like a release), then review rounds and testing (beta.2
and on as fixes land), then **v1.0.0-rc.1**, then **v1.0.0** with the board's restart from genesis, the website and the
GitHub About. The board does not restart on a beta: a guest fix moves the image id. One proof per block: no multi-block
proofs (decided 30.11.2026: "every block was proven independently").

The checklist below merges the open issues, engine/ROADMAP.md, this plan's open items and the review assessments
(30.11.2026; the first freeze list came from the reviews alone and missed issue #793 and roadmap 4.1).

**Before v1.0.0-beta.1 (the freeze)**
- CI green on the merged tree (GitHub; the box covered the jobs while snapshot.ubuntu.com was failing).
- #793: self-test modes 8/9/10 out of the release image (branch fix/793-selftest-modes), with roadmap 4.1's
  layout-independent remap; both move image ids once, re-recorded together.
- The Linux product host's recorded, rebuilt hash and the CPU-only Windows engine zip (branch freeze/host-repro).
- Pre-release tags through the tooling: release.sh marks a beta or rc a pre-release, never "latest"; the app orders
  1.0.0-beta.N < 1.0.0-rc.N < 1.0.0 and reads beta/rc manifest tags (branch freeze/prerelease-versions); release.sh publishes
  -beta.N / -rc.N with --prerelease, reads the flag back, refuses any other suffix, and its step 8 checks the
  pre-release is NOT latest and that /download/<tag>/ serves its verifier (branch freeze/prerelease-publish, 01.12.2026;
  scripts/test-release-driver.sh F).
- The fuzz harnesses and their CI step (branch freeze/fuzz).
- At the freeze: the Windows app's CANONICAL_ENGINE_VK_PIN; the engine200 fixture re-made by the published core image;
  the verifiers' built-in records; reproduce/engine-release.tsv; roadmap 4.4's security parameters on the frozen images.
  engine/gpu-gate b170 (export + anchor) must be remade under the new core (engine/gpu-gate/README.md; beta.3's gate
  failed on the beta.1 export, 08.12.2026).
- The release box: qemu-aarch64 and libc6-arm64-cross (release.sh step 1). Installed on hazync-coord 01.12.2026 (qemu-user
  8.2.2, libc6-arm64-cross, and libgcc-s1-arm64-cross, which the verifier also needs: step 1 now checks it); a built
  aarch64 verifier runs there under qemu.

**During the beta**
- A targeted review of the code written after the review rounds (release driver, build scripts, #793, the remap), and
  more review rounds.
- Roadmap 1.7: OpenVM v2.1.0's changes since its audit (asked of OpenVM 30.11.2026; our own look too).
- Signet tip following (A), mainnet tip timing (B), the era benchmark across cards and CPU.
- Roadmap 3.2: the board on the engine, booted on a real pod and run at scale, before it restarts at v1.0.0.

**Where the beta stands (06.12.2026).** v1.0.0-beta.2 is out (04.12.2026, same images and keys as beta.1). Done
since: the review round on the open fixes; mainnet prep's automatic reorg rewind (#831); the board installer and its
signet reorg rehearsal (#835); the 128-bit measurement (roadmap 4.4). beta.3 carries the fixes now in review: #816's
per-chunk prevouts (#829: moves core, core-signet and zeroconf, so a new image to approve), the cost-cap failure and
re-split (#834), the worker watchdog for engine proves (#836), the collect-log heap growth on heavy inputs (#833), and
the Windows app's icon and resource-panel layout (#837). Still to do during the beta: the review round on beta.3's new
image, OpenVM's answer on 1.7, mainnet tip timing (B), the board dry run, and the Windows gates.

**At v1.0.0:** rc.1 first; then the board restart, the website (wording approved 30.11.2026), the GitHub About, the paper
and Delving. With the release, the RunPod prover image (docs/RUNPOD.md: publish-pod-image.yml builds
ghcr.io/hazync/hazync-prover:v1.0.0 from the signed assets; the package made public once) and, after the GPU pod test
in tools/runpod/GPU_POD_TEST.md and with the user's approval, the public template (tools/runpod/runpod-template.py --apply).

A draft to go through with the user (feedback: no release without discussing its contents). Nothing here is decided;
the scripts are unchanged until it is.

## Two ways to ship

| | A. verifiers and provers now, chain proving in public | B. after Gate 5 (the engine chain at the tip) |
|---|---|---|
| what ships | engine-only verifiers (CLI, wasm, every zAPP), the engine prover (hzengine + host), the board on the engine | the same, plus the published proof of the whole chain |
| a reader's verdict on the day | DEMO on the core chain until the re-prove passes Core's minimum work and the checkpoint; OK for the header chain (proved) and deposits bound to it | OK |
| what it needs first | Gate 3 (dry run), Gate 4 (frozen images, review rounds, the user's image approval) | also Gate 5 (the re-prove: budget 5.2, the user's) |

Both need Gate 4: a release publishes image ids, and nothing on the soundness path may change after that.

## Assets (today's list, scripts/release-assets.txt, and what changes)

| asset | now | engine release |
|---|---|---|
| hazync-host-x86_64-linux-gnu, -cuda | the product host with the RISC Zero guest embedded | the product host as the engine's driver (prep, export, board commands); RISC Zero backend gone (CUTOVER C8) |
| (new) hazync-engine-x86_64-linux-gnu, -cuda | - | hzengine, the OpenVM prover (CPU; CUDA 12.9) |
| (new) hazync-engine-keys-<image>.tar | - | per published image: agg.vk, baseline.json, openvm.toml, sdk.pk, guest.vmexe (keys-ch today: 1.6 MB pk, 96 KB vk, 31.9 MB vmexe), from reproduce/engine-ids.sh, so anyone can rebuild and compare |
| hazync-verify-x86_64-linux-gnu, hazync-verify.wasm, .js | the libzync verifier (RISC Zero) | engine only (C2-C5); the wasm 1,241,166 -> 423,774 bytes |
| (new) the zAPP CLIs and wasm modules | built from source | to decide: ship them, or keep "build from source" |
| hazync-host-x86_64-windows-cuda/-cpu.zip, the installer | Windows | needs 2.9 (Windows on the engine; parked by the user): left out, or shipped as before for the old chain? |
| (new) hazync-engine-x86_64-windows-cuda.zip, -cpu.zip | - | hzengine.exe for Windows, CUDA and CPU only (the CPU zip approved 30.11.2026), from engine-windows.yml, fetched by scripts/windows-engine.sh |
| hazync-worker, coordinator, run-workers | proof party | engine-aware worker (3.2) |
| hazync-verify-aarch64 (sign job) | built in CI | engine verifier for aarch64 (CI minutes: ask) |

Published with the assets: the image records (id, key pin, profile, anchor, checkpoint) in swiftsync-verify's IMAGES
and each zAPP's, the wasm shas on the site and in deploy.sh, and engine/results/reproduce_engine's commands for a
reader to reproduce the ids.

## Gates (3.6)

- CI gate: scripts/release-ci-gate.sh, which since Fable f3 #7 (30.11.2026) requires the engine suites too:
  `zapps` (every zapps/*/test.sh and wasm pin), `engine-tests` (hzengine's unit tests, the batched signature check,
  MSM) and `utreexo-follower`, beside the core jobs; `libzync-vectors` only from a FULL run (the nightly schedule or a
  dispatch of adversarial at the release commit: a push runs every 4th vector); only GitHub Actions' check runs count.
  release-sign.yml's `release-gate` applies the same script to the tag's commit, and refuses a commit not on main.
  CI minutes cost money: the user approves the runs.
- GPU gate (feedback: the exact binaries prove real blocks on a real Linux GPU, Blackwell included, before a
  release): the release's hzengine CUDA build proves a block and the header chain on an RTX PRO 6000 (the 268.0 s
  reference) and on one Ada/Ampere card (the A6000's 722.0 s). scripts/release-gpu-gate*.sh need the engine path.
- Windows (feedback: a Windows card too): only if Windows ships (2.9).
- check-deployment / check-deployed-verifier: the new artefacts and the site's wasm sha.

## Decided (user, 27.11.2026)

- **No release before a lot of audits and reviews** (Gate 4's review rounds, 4.2, and the audit question 1.7).
- **Order: reviews -> release -> the chain proved from genesis in public** (way A). "Obviously we can't prove the
  entire chain from genesis on our own. That comes after the release which comes after the reviews." So the release
  ships verifiers and provers with the core chain at DEMO until the public re-prove passes Core's minimum work and the
  checkpoint; the header chain (proved) and deposits bound to it are OK from day one.
- **Windows in**: 2.9 (Windows on the engine: rebuild, prove on Xesktop's PRO 6000, then the 1050 Ti laptop) is no
  longer parked; it is part of the first release, with the Windows GPU gate.
- **Full package**: every zAPP CLI and wasm module ships as a release asset, in the signed manifest.
- **Version v1.0.0**, if the reviews go well and the user is happy with them.
- **28.11.2026 (user):** (1) the old product host's CUDA build is DROPPED from the release assets (hzengine proves; the
  product host stays for prep, export and the board); (2) the zeroconf zAPP NEEDS a browser (wasm) module before the
  release, like every other zAPP.

## For the freeze (open)

- **Caller-named images** (review round 3, R3-4 M1): decided 29.11.2026: an image id the caller names (not a published
  record) caps the verdict at DEMO unless the caller states they built it (`--own-image`; the C ABIs' bit 0x80, the
  WASM frames' own-image chunk); NOT ON YOUR CHAIN and FAIL stay. **Done (branch own-image, 29.11.2026)** in every
  reader, the followers and the release gate (engine/VERIFIER.md "Caller-named images"). The zAPP wasm modules and
  swiftsync-verify-wasm change bytes: re-pin with the other reader fixes.
- **The Windows app's key pin** (CANONICAL_ENGINE_VK_PIN, tools/win-gui) and image id are set with the published records.
  **Done (freeze/publish, 01.12.2026):** b65280b6 / 550a26cf, test_engine.py checks them against the records.
- **check-release-verifiers.sh's published-image case** (Fable f3 #15): it asserts `imageId('mainnet') === ''`
  ("none published") and proves its fixture with `--own-image`. At the freeze it must flip to the core record, and
  test the published-image path a user takes, not only a caller-named one. **Done (freeze/publish, 01.12.2026):**
  imageId('mainnet') is the published image, the fixture verifies with no id or key (CLI --published and the WASM).
- **From the release-path review F3** (Fable, 30.11.2026; fixed on branch fable/release: #1 workflow side, #2, #3, #7,
  #8, #9, #10, #11, #13, #15). Open, with the proposals in that branch's report: the repository settings of #1 (the
  `release` environment holding the key, a required reviewer, a `v*` tag ruleset: docs/BUILD_AND_RELEASE.md);
  #4 the verifier and zAPP CLIs built from `git archive` on fresh volumes, their hashes recorded and rebuilt in CI;
  #5 the engine steps of release.sh (a fatal gpg check against the pinned fingerprint, the two CI-built assets fetched
  and tested after signing, no tag moved); #6 a CI job (hzengine-cuda-reproducible, under the same `changes` gate as libzync-hosts) rebuilding the CUDA hzengine against its record, confirmed 30.11.2026;
  #12 the Windows engine zip's fetch step (run conclusion, head SHA, default inputs); its workflow side is done on
  branch freeze/windows-pinning (below).
- **Fable f3 #12, the Windows binaries' pinning** (branch freeze/windows-pinning, 30.11.2026).
  - Done in engine-windows.yml: checkout without persisted credentials; Rust 1.97.1, the Linux release's (was
    1.91.1); the MSVC toolset pinned to 14.44 by default (was "the newest CUDA 12.9 supports"); any non-default
    dispatch input (`cuda_arch`, `toolset`, `cuda`) names both artifacts `*-nonrelease`; binaries uploaded only when
    every step passed (a failed run uploads its logs alone, as `hzengine-windows-build-logs-failed`); each artifact
    carries BUILD-INFO.txt (commit, run, image version, cl.exe, NVCC_CCBIN, nvcc, rustc, the lock's sha256, the inputs
    and the sha256 of every file), printed in the log too.
  - Done in windows-installer.yml: checkout without persisted credentials; pyinstaller, cryptography and all eight of
    their dependencies installed `--require-hashes` from tools/win-gui/installer/requirements-build.txt (the wheels
    run 46366773899 resolved on windows-2022 / Python 3.12.7; hashes from PyPI's JSON API, checked by a local
    `pip download --platform win_amd64 --python-version 3.12 --require-hashes`); Inno Setup 6.7.1 always installed
    from jrsoftware/issrc's release by sha256 into the run's own folder (was the image's copy, or choco by version);
    the copied Visual C++ runtime DLLs must carry a valid Microsoft Authenticode signature, and their versions and
    hashes are logged; the key tarball's members are checked with release-sign.yml's rules
    (tools/win-gui/installer/extract_keys.py) before anything is written; the install check now compares the
    installed hazync-worker and every DLL (cudart64_12.dll, the VC runtime) with what was packed, and refuses an
    installed DLL that was not.
  - Cannot be pinned on GitHub's windows-2022 runner, and recorded instead: the runner image itself (it moves weekly)
    and so the Visual Studio 2022 install. Microsoft services the 14.44 toolset in place (folder 14.44.35207 held
    cl.exe 19.44.35230 in run 46267029347), so the compiler's build number moves under a fixed toolset; the VC runtime
    DLLs the installer ships are that image's redist (14.44.35112 in run 46366773899), with no versioned download to
    pin them to; pip itself is the one setup-python leaves (26.3). Windows 2025 / Visual Studio 2026 is no way out: its
    14.5x toolset is one CUDA 12.9 refuses (#631). A self-hosted Windows builder, or a second build compared byte for
    byte, would close this; neither exists (open).
  - **The release driver's fetch step** (written on freeze/release-driver: scripts/windows-engine.sh, below) takes the Windows engine zips only from an
    engine-windows run whose conclusion is `success`, whose head SHA is the release commit, and whose inputs were the
    defaults: artifacts named exactly `hzengine-windows-x86_64-cuda` / `-cpu`, never `*-nonrelease`; and it should
    check each file against that artifact's BUILD-INFO.txt.
- **Fable f3 #5, the engine release driver: written (branch freeze/release-driver, 30.11.2026).** scripts/release.sh's
  RISC Zero steps are gone and the unconditional refusal with them; the steps are in docs/BUILD_AND_RELEASE.md ("The
  engine release driver"). The step 7 signature check is fatal unless GOOD by the pinned fingerprint
  (scripts/release-gpg-check.sh, `--status-fd`: GOODSIG and VALIDSIG by 777FE81F...B928, no BADSIG / ERRSIG / expired /
  revoked; the key's presence asked separately, and step 1 requires it); the aarch64 verifier and the installer are
  downloaded and tested after signing (step 7b); step 8 runs the served verifier on a real proof against the published
  image instead of grepping an id; no tag is ever moved (recovery: release-sign.yml again for the same tag); every
  staged asset is checked against its record before publishing, an asset with no rule refused
  (scripts/release_records.py). The Windows engine zip's fetch step (#12's release side) is scripts/windows-engine.sh:
  an engine-windows run of this repository, conclusion success, head SHA the release commit, artifacts named exactly
  hzengine-windows-x86_64-cuda and -cpu (both, once each), none *-nonrelease, every file as the artifact's
  BUILD-INFO.txt records it with the release inputs; it needs freeze/windows-pinning's engine-windows.yml (BUILD-INFO.txt,
  the -nonrelease names). release-sign.yml's aarch64 job checks the tag's core record (image id and key pin) on a real
  proof instead of the RISC Zero id. Tested without publishing by scripts/test-release-driver.sh (`--control` fails).
  Still needed before it can run: the Stage 4 records, the verifiers' built-in records, and the engine200 fixture
  re-made by the published core image (steps 1, 4, 7b, 8 and the aarch64 job require a proof by that image).
- **From review round 5** (29.11.2026; each assessed, none reachable before a release, since release.sh refuses at
  preflight):
  - hzengine's CPU and CUDA hashes recorded in the tree, and a CI job that rebuilds and compares (CPU per PR, CUDA on
    dispatch); package-release checks HZENGINE_BUILD's lock, patch and Dockerfile hashes against the commit; the nvcc
    wrapper refuses a compile it cannot seed (`--output-file`, `-o=`). **Done (branch release-harden, 29.11.2026)**:
    reproduce/hzengine.expected, CI job hzengine-reproducible (CPU, on libzync-hosts' build), package-release's recipe
    and record checks, the refusing wrapper (CUDA build passes with it). **30.11.2026 (Fable f3 #6, freeze/cuda-repro)**:
    CI job hzengine-cuda-reproducible rebuilds the CUDA one from scratch on a GitHub-hosted runner (no GPU) wherever the
    CPU check runs, and the release CI gate requires it. Its first run (46410605313, commit cd2e3b48) built eb96f2e9,
    the recorded bytes: the CUDA hash is confirmed on a second machine (the job took 37 min).
  - The key pin (vk.bin SHA-256) in engine-ids.expected's line format, reproducible-image-id with EXPORT_KEYS=1, and
    release-sign checks the pin in each verifier, as it does the id. **Done (release-harden)**; the verifier pin check
    is PENDING like the id check (no engine verifier embeds either yet).
  - The key tarball's agg.vk / baseline.json re-checked by `hzengine key` (same vk.bin).
  - `scripts/gpu_code_archs.py --require 61,70,75,80,86,89,90,120` at the end of hzengine-release.sh's CUDA build and
    in engine-windows.yml (test on a real CUDA build first); engine-windows refuses a non-default `cuda_arch`. (The Windows check ran on GitHub 29.11.2026: passed.)
    **Done 29.11.2026 (a7dd3613)**: hzengine-release.sh requires HZENGINE_BUILD's cuda_arch in every module (tested on
    a real release CUDA build: passes with its own list, refuses it for a missing sm_90); engine-windows checks its exe
    the same way and WARNS on a non-default list (a dispatch may build fewer: not a release artefact).
  - The Windows hzengine with a pinned lock and `--locked` (Rust 1.91.1 vs Linux 1.97.1); the zAPP and verifier CLIs
    built from the snapshot apt source and the hash-pinned rustup-init; their hashes recorded and rebuilt on a
    second machine. **Done (release-harden)** but the hashes and the second machine: the Windows lock is the Linux
    pinned lock (measured on Linux with 1.91.1 and 1.97.1). **Windows run 46267029347 (16cb9f2d, 29.11.2026): success**: the lock check passed (97f895f8), the CUDA and CPU exe built `--locked`, gpu_code_archs on the exe: all 11 modules hold sm_61..sm_120 incl. sm_90, no system-scope atomic in 90 images; the CPU exe runs (the new memory call compiled).
  - release-sign: per-job permissions (the build job `contents: read`, the upload in a small job of its own);
    release.sh `--verify-only` compares with the staged files or says it did not. **Done (release-harden)**.
  - engine/handover/assemble.sh asserts no name in unused-patches.txt is in the pinned lock. **Done (eaabd796)**.
  - Optional: engine-ids.sh compares CHILD_DAG_COMMIT with a fresh keygen; the release script refuses the
    `r41-forge` feature. The r41-forge refusal **done (a7dd3613)**; the keygen comparison open.
  - The statement WASM's max-age check from the tip claim, not the page's separate tip_height (moves its pin).
    **Done (7e4f6a93, pin 8fbda136 on two machines)**, the CLI too.
  - Decided 29.11.2026 ("as exact as possible"): a bare `--expect h:hash` never gives CURRENT; facts are `ok: true`
    only under CURRENT, with `holds_at` / `behind` otherwise. **Done (a43232e8)**.

## From the beta.1 review (02.12.2026)

A whole-project review of v1.0.0-beta.1 (3f300611): ten area reviewers, each critical or high finding put to a skeptic.
No finding in the soundness code (the OpenVM layer, batch signatures and SHA, block rules, coin log and trie, joins and
handover, the verifier and its verdicts). Findings, and where each stands:

- **Release integrity (fixed, branch fix/signing-inputs):**
  - (high, confirmed) on a first signing the installer packed the release's assets as downloaded, unchecked: an asset
    swapped and restored around build-installer was packed and signed. windows-installer.yml now writes
    installer-inputs.sha256 (every packed input) into the installer's artifact; sign refuses unless the installer it
    signs is this run's build and every packed input is, byte for byte, the asset it signs. beta.1 checked after the
    fact: the packed key files equal the signed tarball's, the packed executables the signed zips' sizes.
  - the three Windows zips were signed after an "exactly one hzengine.exe" check only. A read-only windows-provenance
    job re-derives the zip of every qualifying CI run of the gated commit (windows-engine.sh / windows-host.sh fetch,
    CI_ONLY_RUN / ci_artifacts.py select --only-run); sign refuses a zip that is none of them. beta.1's three zips are
    byte for byte the re-derived ones.
  - the release CI gate read github-actions check runs from pull_request runs, whose workflow file comes from the merge
    with the PR's base (a branch a writer controls). Only adversarial.yml runs on push, schedule or workflow_dispatch
    count now; beta.1 still gates green on those.
- **The board (before the 1.0.0 restart):** parked ranges handed out again (claim()'s INSERT OR REPLACE resets
  attempts); a worker's cached leaf reused after a reorg (409 reorged read as success, the block held for CLAIM_TTL);
  the engine coordinator unit without HAZYNC_LZ_STATE_DIR (reorg handling off, folds and spine steps refused once leaves
  are pruned); sync_from_peers trusting a peer's range id; the worker's bundle cache unbounded.
- **beta.2:** zapp_utreexo's library entry points take any key for the published utreexo ids (the CLI and WASM check
  it); the deposit verdict's PROVEN FROM GENESIS names the header tip, not the validated height; the Windows app stops
  reading a worker's output after a failed log write (the worker then blocks).

## rc.1 pre-tag checklist (11.12.2026)

The single list of what v1.0.0-rc.1 needs before the tag, from every source (open issues, open PRs, this plan, the
roadmap's gates, the review rounds). rc.1 is "every issue PR except the external node-sync umbrella #819–#825"; then
the gates below; then v1.0.0 (board restart, website, GitHub About, paper, Delving) is a separate step after rc.1.

**Code (the merge train) — done or landing.** #857 (keystone), #856 (fix-844 watchdog), #835 (board installer), #840
(RunPod template) are merged. #854 (fix-842 prevouts cache key), #855 (fix-843 hints default-image), #828 (batched trie
apply + reorg-auto units) are fixed and finishing CI; merge each when green. #842/#843 close with #854/#855. No other
issue PR is open; #819–#825 are out of rc.1 by decision.

**Gates (must pass on the actual rc.1 binaries, before the tag):**

- **Era benchmark (ROADMAP 5.1).** ~50 blocks across every era and transaction type, the automatic chunk sizing checked
  on each kind, run as a benchmark once the candidate is near — for the cost model and the paper. The cost-model terms
  are fitted (results/cost_model_scripts) and the new splits executed; the benchmark run itself is what is left.
- **GPU gate (ROADMAP 3.6, RELEASE_PLAN Gates).** The release's CUDA hzengine proves a block and the header chain on an
  RTX PRO 6000 (268.0 s reference) and on one Ada/Ampere card (A6000, 722.0 s), verified on Linux. The exact released
  binaries, not a rebuild.
- **Windows gate via Xesktop (ROADMAP 2.9 c/d; engine/WINDOWS_TEST.md).** Needs an Xesktop RDP session the user starts
  (the box dials hazync-proof's `xtunnel` account, approved then deleted). Steps 1–3 (block 170 CUDA, verify on Linux,
  the whole header chain) are done on a GTX 1080 Ti (28.11, results/pascal_1080ti). Left in a session:
  - step 4: the Windows app itself drives the engine on a real Windows machine (host.exe + hzengine.exe + keys\, Setup
    tab says it proves with the engine);
  - step 5: the CPU-only Windows prove (block 170 on the processor), and replace the app's CPU sentence / CPU_BLOCK1_S,
    which still quote a RISC Zero figure (tools/win-gui/supervisor.py);
  - step 6: the GTX 1050 Ti laptop, the small-card option (2.8 / 2.9 d).
- **Board dry run (Gate 3 / ROADMAP 3.2).** The signet board rehearsal is done (#835, results/board_signet_rehearsal).
  The dry run itself remains: the board claiming, proving and folding from genesis at low heights, the zAPPs served and
  the web verifier live.
- **OpenVM v2.1.0 audit-delta (ROADMAP 1.7, Gate 4).** Is v2.1.0's post-audit diff reviewed, and do the 1.x ECC/algebra
  audits carry to 2.x. The external question was asked 30.11; the answer is a Gate-4 blocker.
- **Pod test (#840).** The one-shot RunPod-template test ($8 cap) via publish-pod-image.yml now that #840 is merged — the
  released image, not a hand-built one (project_runpod_template_test_plan).
- **Stranger test (NOT previously enumerated here; added 11.12.2026).** A newcomer walks the *published* rc.1 page with
  no inside knowledge — downloads the released verifier (and keys), checks SHA256SUMS.txt is PGP-signed and matches,
  verifies the chain and proves a block — in a pristine environment. Precedent: #211 (v0.20), #766 (v0.27.0), the
  libzync run of 11-12 that found the verifier-default defect (libzync ROADMAP O8). The only script today is the
  RISC-Zero/libzync-era history/scripts/stranger-test.sh; rc.1 needs an engine-era version (engine/stranger-test.sh,
  DRAFT 11.12.2026) walking the engine release's assets and commands. The test runs the README's own commands verbatim,
  so the README must point at rc.1 first (see release hygiene).

**Release hygiene (at or just before the tag):**

- **A full CI gate run at the rc.1 commit** (scripts/release-ci-gate.sh): libzync-vectors and every shard count only
  from a FULL run (the nightly schedule or a dispatch of adversarial at the commit), not an ordinary push. CI minutes
  cost money — the user approves the run.
- **Docs current for rc.1.** README and the "how you can help" path still point at beta.1/beta.2; a stranger runs those
  commands verbatim, so they must name rc.1 and its assets before the stranger test is meaningful. CHANGELOG, the site
  wasm shas and deploy.sh updated with the release.
- **Reproducible records re-recorded only if the image moves.** rc.1 so far is image-neutral (core image f59101e1,
  method-id unchanged): host.expected and verifiers.expected were re-recorded for #854/#855/#828 and need nothing more
  unless a late change moves a binary. If the engine image does change, re-record hzengine (host.expected,
  hzengine.expected, hzengine-cuda-reproducible), the engine keys and reproduce/engine-ids.expected at the freeze.
- **The user's calls at the tag:** release notes in the user's voice (ROADMAP 6.1); the GitHub About text (approved
  30.11); approving the `release` environment's sign job; the aarch64 verifier CI build (CI minutes). No release before
  the review rounds and the 1.7 audit (user, 27.11).

**After the tag (not rc.1):** deploy and check-deployed (scripts/check-deployment.sh, check-deployed-verifier.sh; sweep
with no name filter — merged is not deployed); the genesis re-prove in public (Stage 5, way A: the core chain is DEMO
until the public re-prove passes Core's minimum work and the checkpoint); then v1.0.0.
