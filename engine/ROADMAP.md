# OpenVM engine: roadmap to deployment (26.11.2026)

The path from today's branch (`engine/openvm`) to Hazync running on the engine. **Six stages, each with a gate**: a stage
starts only when the previous gate's evidence is committed (a results/ entry or a log), never on "should work".
**[U]** marks a decision or action that is the user's. Status: ✅ done, ◐ in progress, ☐ not started.

Order (user 26.11): **gates first** (Stage 1 before more porting).

Ground rules (the user's): no release without discussing its contents; many review rounds, in different ways, before
any image freeze; only measured numbers; merged is not deployed (every stage ends deployed AND checked).

---

## Stage 1: correctness gates (the engine proves what RISC Zero proves, and refuses what it refuses)

| # | task | status | evidence |
|---|---|---|---|
| 1.1 | Guest memory: #794 C-heap recycling on the engine | ✅ | results/c_heap (+1% cost, journals identical) |
| 1.2 | tap_small (block 127's one input) PROVED with the C heap at 2^29 | ✅ (and tap_full) | results/q7_attack_blocks |
| 1.3 | light_only proved with the C heap ✅; mem_k1140 proved at 2^29 (2x PRO 6000, 1,484 s, 16 chunks) ✅ | ✅ | results/q7_attack_blocks |
| 1.4 | Node format 2 (trie / coin log) adopted, both provers agree | ✅ | results/node_format2 |
| 1.5 | **Final-image re-run** (format 2 + C heap): Core's vectors ✅ (identical), the rig ✅ 97/97 (tap_heap_794 AGREE), edge blocks ✅ 10/10, mem_k1140 ✅ proved (16 chunks, 2x PRO 6000, 1,484 s; end state = RISC Zero's except the image id); 962,000 negatives ✅ (all 12, NEGATIVES_ENGINE_OK) | ✅ | results/core_vectors, rig_engine, edge_blocks, q7_attack_blocks, negatives_962000 |
| 1.6 | Block 2,016 | ✅ identical (its file is prover/testdata/libzync/edge/block_2016.json) | results/edge_blocks |
| 1.7 | **[U]** OpenVM audit coverage: is v2.1.0's post-audit diff reviewed; do the 1.x ECC/algebra audits hold for 2.x. **User 26.11: later (park until Stage 4)**; gate 1 passes without it, gate 4 needs it | ☐ | FEASIBILITY Q1 (diff sizes measured) |
| 1.8 | 512 MiB stated as a design limit: the guest's worst-case memory per chunk measured with the C heap: **62.9 MiB worst (mem_k1140)**, tap_small 4.6 MiB; the docs statement to adopt | ✅ (ENGINE.md "Guest memory: a design limit") | results/guest_memory |

**Gate 1:** every row ✅ but 1.7 (the audit question, moved to gate 4 by the user 26.11), the final image's evidence
committed. **Status 26.11.2026 evening: PASSED** (1.1-1.6 and 1.8 ✅, evidence in results/).

## Stage 2: the code

| # | task | status | evidence |
|---|---|---|---|
| 2.1 | Core guest on the engine: chunks, trie, aggregate, recursion, segpar, memory levers | ✅ | ENGINE.md, results/* |
| 2.2 | Engine chain from genesis through the product host | ✅ (1..200) | results/zapp_hints |
| 2.3 | zAPP guests: headers ✅ (whole chain, 22.4x), hints ✅ end to end, utreexo base ✅ PROVED on the engine, utreexo-tip ✅ proved on it, a step on a step too (journals = RISC Zero's except the ids); `--stream` in every zAPP host ✅ (RISC Zero inputs unchanged, checked); zeroconf ✅: FINISHED as a zAPP on the engine (guest parser fixed; regtest fixture accepted by Core v31.1; statement = T's on the metering image; 8 negatives refused; PROVED with real child proofs on CPU, statement = T's; a spent input and an unconfirmed parent refused, each with its own chunk, Core's verdicts recorded) | ✅ | results/zapp_headers, zapp_hints, zapp_utreexo |
| 2.4 | Verifier: swiftsync-verify / corecheck accept ENGINE proofs (OpenVM's verifier + image + journal checks, as engine/wasm-verify's verify_full), native and WASM. **User 26.11: engine proofs only.** Done behind `--features engine`: library (key PINNED in the image record), CLI, C ABI, WASM (Node), corecheck, coin facts; the RISC Zero front REMOVED 27.11 (engine/CUTOVER.md C2-C3: engine only, risc0-zkvm out of the graph, the core module 1,241,166 -> 423,774 bytes); left: engine image records (Stage 4 freeze) | ◐ | engine/VERIFIER.md |
| 2.5 | Verifier-side zAPPs on engine proofs: assume ✅, deposit ✅ (core alone, and bound to the header zAPP's engine proof), liveness ✅, statement ✅ (library tests on the engine chain 1..200), utreexo ✅ (its own engine proofs: base 100 and a tip step 100 -> 150, library and CLI `--vk`), hints ✅ (its own engine proof for H = 200, library and CLI `--vk`); zeroconf ✅ (new module zapps/zeroconf, engine only: the real proof accepted, 13 refusals); zeroconf CLI ✅ (11 cases) and its own kind 0x5A5A0001 ✅ (re-proved with real children; the old kind refused); every zAPP verifier and its wasm module engine only 27.11 (CUTOVER.md C4-C5, pins checked on two machines) | ✅ | engine/VERIFIER.md |
| 2.6 | Handover across OpenVM versions: step 1 ✅ (verifier in-guest, 15.6B); step 2 ✅ (ovm-xver: block 200 PROVED as a handover from keys-ch's 199, 3 negatives refused in-guest); step 3 ✅ (a REAL handover v2.0.2 -> v2.1.0: block 200 PROVED from v2.0.2's proof of 199, state byte-identical, 3 negatives refused in-guest) | ✅ | engine/HANDOVER.md, results/handover_step1, handover_step2, handover_step3 |
| 2.7 | hzengine as a product component: CLI surface, errors, logs; host flags the engine path left RISC Zero-shaped (rig text, chunk overrides: fixed 26.11) audited. First audit 27.11: 3 fixed (serve refuses unknown fields, its op list, the host names a dead server with its exit status); 5 open for the user or the cutover (names, a `pack` command, self-tests, panics, log level) | ◐ | results/product_component/AUDIT.md |
| 2.8 | Small cards (2^26, 4 GB): an EXPERIMENTAL build option, documented as unable to prove some adversarial blocks **28.11:** an 11 GB card (GTX 1080 Ti) proves at the automatic 4 GiB cap (no build option needed down to 11 GB); 4 GB cards (2^26) not yet measured on the engine. | ◐ | results/gpu_a40_memory |
| 2.9 | Windows: rebuild with the current engine; prove on Xesktop (PRO 6000), then the 1050 Ti laptop (small-card option). **User 27.11: Windows is IN the first release** (engine/RELEASE_PLAN.md). Steps: (a) CI build of today's hzengine.exe (the 25.11 build, run 45660566592, 28 min, predates HZE1 and the board commands) and of the product host for Windows with the engine path (CI minutes: the user approves each run; Windows bills 2x); (b) Xesktop session (the user starts it and pastes the setup over RDP, as 09.11): prove block 170 and the header chain (Linux PRO 6000 Workstation reference 268.0 s), verify on Linux; (c) the Windows app on the engine; (d) the 1050 Ti laptop with the small-card option (2.8). ◐ 28.11: (c) the app drives the engine (hzengine.exe + keys\ beside host.exe: tools/win-gui supervisor.engine_sidecar, test_engine.py), the installer packs that layout from an engine release, engine-windows.yml builds a CPU hzengine.exe too; the Xesktop checklist is engine/WINDOWS_TEST.md **28.11 (b) DONE on a GTX 1080 Ti** (Xesktop, Windows 10; the PRO 6000 not needed): the whole header chain on one card 3,894 s and block 976,379 on six cards 405.6 s, both verified on Linux (results/pascal_1080ti); it took engine/ci/stark-backend-pascal.patch (VPMM reservation, the 64 KB kernel gated, OpenVM's unfused-path race fixed) and the small-card segment cap (d7c9bdd1). Left: the app itself on a real Windows machine, the CPU-only Windows prove (unfinished at 39 min), the driver host's fsync fix (969e90ee) on Windows. **29.11:** engine-windows run 46267029347 at 16cb9f2d passed (the lock check, `--locked`, gpu_code_archs on the exe: every module sm_61..sm_120, no system-scope atomic); the CPU cap now reads available memory (GlobalMemoryStatusEx) on Windows too. | ◐ | Q12 |

**Gate 2:** every zAPP and verifier passes its own test suite on engine proofs; handover rehearsal passes with its
negative controls.

## Stage 3: infrastructure (everything that touches proofs moves)

| # | task | status |
|---|---|---|
| 3.1 | Tip pipeline on the engine: detection -> hints -> prove -> verified, live, timed end to end (FEASIBILITY Q17). ◐ 28.11: coordinator/tip_engine.py (one multi-GPU pod, blocks in height order, pinned check here, harvest before release) + fold_rent.py on engine pods, tested on simulated pods; the GPU run waits for 3.3's prep at the tip (plan in STAGE3.md 3.1). 02.12.2026: signet tip test on the v1.0.0-beta.1 artefacts (release CUDA hzengine, core-signet 4d7e85ba): 1x RTX A6000, 17/17 blocks proved and verified here under the pin, node -> verified median 51 s, worst 82 s, ~$1.96 (engine/results/signet_tip_test, with run A1 of 30.11: 59/60, the 60th a signet reorg the controller cannot follow) | ◐ |
| 3.2 | Board / coordinator (coordinator/server.py, sponsor_bot.py, run-workers.sh, spine loop): engine workers, the engine's proof format, the pod image (CUDA 12.9, glibc 2.35 host build) ◐ 28.11: gap list engine/BOARD_ENGINE.md; run-workers engine preflight, worker stops on an engine box that cannot prove, sponsor bot engine pods (simulated-pod test), engine coordinator unit (not installed); open: the real-pod boot, the release hzengine's ldd, the board at scale (3.3), tip/fold renters (3.1) | ◐ |
| 3.3 | Prep (NOT a release blocker, user 29.11: it only has to stay ahead of the re-prove from genesis): leaf bundles, the trie store and history in node format 2 (regenerated from genesis) **Running since 27.11** on hazync-proof (hazync-engine-prep / -fetch, node format 2 from genesis): at block 394,000 on 28.11 evening, 0.62 blocks/s and falling with height (results/prep_format2). | ◐ |
| 3.4 | Path services (zync-path, zync-serve) and the headers follower on engine proofs  **Note 28.11:** since C8 the zAPP host writes the step stream and stops; the utreexo tip follower must itself check each step's statement (roots, leaves, block, previous height) against its own replay and only then move `<cache>.pending` into place (the host did this before C8; engine/zapps harness 41c15c90 does it in the tests) ◐ 28.11 (s34-services): zync-serve `--proof` (HZE1, pinned key, history checked to be the proven chain), the headers follower (real CPU runs after the engine base, 22 checks) and the utreexo follower (statement check before the `.pending` commit; logic CI 113 checks + 12 controls; real step proof does not fit the laptop: `--execute` run, 18 checks) on HZE1; engine/STAGE3.md 3.4. **01.12.2026: the headers follower INSTALLED and LIVE on hazync-proof** (published image 77d89201; engine/results/headers_follow_live). Left: the utreexo real tip-step proof on a bigger box, serving the headers pub/ publicly | ◐ |
| 3.5 | Web: hazync.org verifier page with the engine WASM (verify_full), the headers page | ☐ |
| 3.6 | Release tooling: package-release.sh, release gates (CI, GPU gate on a real Linux GPU incl. Blackwell, and Windows when 2.9 lands), check-deployment / check-deployed-verifier for the new artefacts. ◐ 28.11: engine asset list (a proposal), packaging, the engine GPU gate (Linux + Windows) and the signing identity check written and tested; release.sh refuses until its engine build/identity steps exist (engine/RELEASE_TOOLING.md). **29.11 (review round 5):** the CI gate requires every shard; the re-sign check fails closed; per-job permissions; the build's recipe record shipped and signed; the CUDA build reads its own architectures; key pins and hzengine hashes checked (RELEASE_PLAN "From review round 5") | ◐ |
| 3.7 | RunPod scripts: GraphQL -> REST v2 before Jan 2027. Found done 27.11 (sponsor_bot and rp.py on v2; coordinator/test_runpod_v2.py passes, its repo sweep finds no GraphQL call but the balance query, which v2 lacks; experimental/ exempt, marked "port before reuse"). Left: the balance query, when v2 has one | ◐ |

**Gate 3:** a dry run of the whole system on the engine (tip blocks proved live, board claiming, zAPPs served, web
verifier checking), with the old system untouched. **User 29.11.2026: the release does not wait for prep (3.3).** The
re-prove starts from genesis and climbs; prep, far ahead, only has to stay ahead of it. So the release's Gate 3 is the
board claiming, proving and folding from genesis at low heights, the zAPPs served and the web verifier; live tip
blocks (3.1) need prep at the tip and come when the proven chain nears it. **User 29.11.2026: tip following is proved
BEFORE the release, two ways:** (A) real tip following on SIGNET end to end (a new signet block detected, hinted,
proved on the engine, verified and chained onto signet's chain proved from genesis, live; signet's prep is small);
(B) MAINNET tip timing: each new mainnet block proved as it arrives (standalone inputs, as the era benchmark), inside
the 10-minute gate. (C) real mainnet tip following needs mainnet prep at the tip: after the release, or sooner with a
bigger prep box (the user's call, quoted first).

## Stage 4: freeze

| # | task |
|---|---|
| 4.1 | Reproducible container build of every engine image (core, each zAPP, handover verifier); ids pinned like reproduce/LIBZYNC_IDS; two machines agree. ◐ 27.11: reproduce/engine.Dockerfile + engine-ids.sh build core and zeroconf; laptop and hazync-coord agree byte for byte and equal the box's references (c7fe0eb8, 1ee5f2d7); two build paths reach the exe (the kit path, a zAPP guest's location): results/reproduce_engine **Later 27.11:** all eight images (core, core-signet, zeroconf, hints, utreexo, utreexo-tip, headers, handover verifier) build in the container, twice on the laptop identical, each equal to its build-box reference (core-signet has none); the assemble scripts write the pinned lock. **28.11:** all eight in the container on hazync-coord (b203967a) equal the laptop's container builds (core e3729469, core-signet 848c4dd3, the rest unchanged); apt / curl retries in the Dockerfile. Since then: zeroconf 132969d8 (977439f0), core 755f5c5a (5cb6724e, two machines). **28.11 (r4-integration 2753ddeb, review round 4 fixes):** every id moves: core a9a65f56, core-signet 3f1055bc, zeroconf 79626375, hints ba54c0ec, utreexo 3d6c4538, utreexo-tip 652ae7f1, headers f80ff27c, handover verifier c7686741 (vm 00e00077 unchanged; results/reproduce_engine). **29.11:** the eight key pins added to engine-ids.expected (one machine; CI checks them), the ids unchanged after round 5's fixes (rebuilt at 4cdb9905); the hzengine release hashes recorded (reproduce/hzengine.expected, CI job hzengine-reproducible). **30.11 (with hazync#793, one move):** the layout-independent remap: the engine crates copied into each guest, remap_flags maps the guest's own tree; every id moved (core badae144, core-signet 44da6c59, zeroconf 60f49da3, hints 4b871b42, utreexo c43609d5, utreexo-tip 15b04231, headers 77d89201, handover verifier 0559de2b); the reference layout and LAYOUT=alt give all eight lines identical on hazync-coord; control: the old zeroconf moved with the layout (79626375 vs 4128faee), the old core did not (results/reproduce_engine). Left: a second machine for these ids, a third machine, a second host toolchain, a second machine for the hzengine CUDA hash. **30.11.2026:** that second machine is CI (hzengine-cuda-reproducible, run 46410605313: eb96f2e9, the recorded bytes) **01.12:** after 08f9e2fe (mode 16 under selftest) core b65280b6 and core-signet 4d7e85ba; S1 and S2 (LAYOUT=alt) on hazync-coord identical for all eight; second machine to come. |
| 4.2 | **[U]** Review rounds of the soundness code, in several ways: the compat layer (engine/platform), guest edits (edits.py, coinlog_ovm.py), the C heap, node format 2, segpar, the handover mode; findings fixed and re-reviewed  **Rounds 1-3 done 27-28.11** (engine/reviews/round1-3, 18 reviewer reports): round 1 found and fixed a batch-signature forgery from the port; rounds 2-3 found no statement forgery; every finding assessed and fixed or noted (ASSESSMENT.md each). **Round 4 (28.11)** found and fixed a deferral binding hole (details withheld until the dependency's disclosure); **round 5 (29.11, the final round on round 4's diff + the release path)** found no way to prove a false statement or get a false CURRENT; its findings fixed or on RELEASE_PLAN's freeze list (engine/reviews/round5). More rounds before the freeze if the user wants them. | ◐ |
| 4.3 | The OpenVM patch set minimised; MSVC, WASM, nozstd and nologging patches offered upstream. **27.11: inventoried** (engine/OPENVM_PATCHES.md): none touches a constraint, key or verifier check; 39 verifier-side lines (3 patches), MSVC prover-only; upstream offers drafted, sending is the user's call |
| 4.4 | Security parameters and versions recorded (OpenVM / stark-backend tags, 100-bit params). **27.11: recorded** (results/security_params): stark-backend's own calculator on every key of the core and headers images gives 100.0-100.1 bits; the app VM inside every stated assumption. **02.12: redone on the published images** (results/security_params_published): all 8 released key tarballs (pins and image ids checked against reproduce/engine-release.tsv), 11 keys each incl. the pinned vk.bin, 100.0-100.1 bits, identical to 27.11 (one VM config, identical sdk.pk across images) |

**Gate 4:** an image id the user approves for the re-prove; nothing on the soundness path changes after it.

## Stage 5: re-prove from genesis

**User 27.11: this comes AFTER the release (Stage 6).** Order: reviews (Gate 4) -> release (6.1-6.3) -> the chain
proved from genesis in public, on the released provers (this stage). We cannot prove the whole chain on our own.

| # | task |
|---|---|
| 5.1 | Cost estimate refined: ~50 more blocks across eras and transaction types; the automatic chunk sizing checked on each kind (user, 26.11). **User 29.11: run as a benchmark across many blocks of every era once a release candidate is near (before the release), for the paper too.** **Found 26.11: the cost model misses heavy scripts by 17,000-24,000x (tap_small, tap_full) and splits mem_k1140 60x unevenly** (results/guest_memory). **27.11: three terms added** (results/cost_model_scripts): executed-script bytes past 520 (11,600 / byte), each input its SHARE of the transaction instead of all of it, and the legacy position (37 / byte), fitted on all 47 measured chunks: engine / predicted now 3.70-4.53 on every multi-input block and attack (was 1.19 to 24,519); ordinary chunk error unchanged or better; mem_k1140's new split ~1.38 straggler computed from measured per-input costs (5.35 measured before). **28.11: the new splits executed** (hazync-coord, same images as v1, v1 reproduced to the unit): straggler 364292 1.83 -> 1.05, mem_k1140 5.35 -> 1.09 (longest chunk 283.6 G -> 57.8 G engine), 419328 1.10 -> 1.05, 388381 1.01 -> 1.01, 481824 1.06 -> 1.08; block totals within 0.14%; every chunk journal identical to RISC Zero's. Left: the ~50 blocks |
| 5.2 | **[U]** Budget and schedule (cards, board, sponsors) |
| 5.3 | The re-prove, with checkpoints and the spine; progress public |
| 5.4 | **User 26.11: STOP the RISC Zero chain now**: it freezes at its current tip; all proving budget goes to the engine. Its proofs stay verifiable; read-only services stay up until cutover |

**Gate 5:** the engine chain at the tip, verified by the released verifiers. (After the release: Stage 6 below runs first.)

## Stage 6: release and cutover

| # | task |
|---|---|
| 6.1 | **[U]** Release contents discussed; release notes in the user's voice. **27.11 decided:** no release before many audits and reviews; Windows in; full package (every zAPP CLI and module); v1.0.0 if the reviews go well (engine/RELEASE_PLAN.md) |
| 6.2 | Release (CI + GPU gates), deploy, check deployed (sweep with no name filter) |
| 6.3 | Cutover: board, path services, web, docs point at the engine chain |
| 6.4 | The RISC Zero chain's services retired (its proofs stay verifiable with its released verifiers) |
| 6.5 | Delving / paper updates (the user's plan) |
| 6.6 | **User 27.11: update ALL docs, the paper and the web pages for the engine.** Every README, docs/, CLAUDE.md-level docs, module docs, the paper (private, ~/libzync-gpu/paper, never in the repo), hazync.org pages (public text: wording approved by the user before deploy). Inventory in engine/DOCS_SWEEP.md; drafts can start now, published with the release |
