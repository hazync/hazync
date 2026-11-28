# Docs sweep for the engine (ROADMAP 6.6)

The user, 27.11.2026: every doc, the paper and the web pages are updated for the engine. Inventory made 27.11.2026:
files that mention RISC Zero, risc0, receipts, Groth16, the old image ids or v0.2x (count = matching lines).

**Left as written, on purpose:** dated records (docs/history/, docs/RELEASE_NOTES_*, CHANGELOG's released entries,
engine/results/, engine/FEASIBILITY.md, engine/CHANGES.md). They say what was true then; a record rewritten later is
no record. 81 files of the 145.

## A. What a reader runs: the verifiers and zAPPs (can be done now; the code is engine only since the cutover)

| file | lines | state |
|---|---|---|
| docs/libzync/UTREEXO_ZAPP.md | 88 | ◐ verifier parts done; the prover and follower sections (§5 zyncapp, §10.5-10.6) wait for Stage 3; measured sections are dated RISC Zero records |
| docs/libzync/ROADMAP.md | 52 | ✅ (superseded by engine/ROADMAP.md; kept as a record) |
| docs/libzync/LIBZYNC.md | 45 | ◐ status, §1, §7, §8 on the engine; §4-§6 are RISC Zero records (the engine's numbers are in engine/results); a full rewrite with the paper |
| docs/libzync/DEPOSIT_ZAPP.md | 42 | ✅ (§7 is a dated RISC Zero record; on-chain path: not built for the engine) |
| docs/libzync/ZAPP_TESTING.md | 40 | ✅ (a dated plan; engine note added: what carried over, what went) |
| docs/libzync/REORG.md | 32 | ◐ board design: note added; rewritten when the board moves to the engine (Stage 3) |
| docs/libzync/LIVENESS_ZAPP.md | 26 | ✅ (proof sizes from the engine vectors; check times and §8 are RISC Zero records) |
| docs/SOUNDNESS.md | 25 | ◐ engine note, the image check and the proof-system item; §1's id table waits for published engine ids (Stage 4) |
| docs/libzync/STATEMENT_ZAPP.md | 23 | ✅ (§8 shape B is a RISC Zero record) |
| docs/libzync/HINTS_ZAPP.md | 22 | ✅ (cycle and proving measurements are RISC Zero records) |
| docs/libzync/HANDOVER.md | 21 | ✅ (format unchanged; the RISC Zero cross-version path and §8 are records; engine: engine/HANDOVER.md) |
| docs/libzync/ZYNCAPPS.md | 18 | ✅ |
| docs/README.md | 18 | ✅ |
| SECURITY.md | 18 | ◐ engine note added; the supported-versions table changes with that release (6.1) |
| docs/libzync/ASSUME_ZAPPS.md | 16 | ✅ (§5 a dated RISC Zero record; finding: scripts/libzync/assume_check.sh passes no --image/--vk) |
| docs/HANDOVER.md | 16 | ◐ the board runbook: note added; rewritten for the engine with Stage 3 |
| THIRD_PARTY_NOTICES.md | 16 | ✅ (OpenVM, stark-backend, engine/journal, the engine guest patches added; the RISC Zero entries stay while prover/ builds on it) |
| README.md | 16 | ◐ engine note added; the page is rewritten for the release that ships the engine (6.1, the user's wording) |
| docs/libzync/UNDO.md | 14 | ✅ |
| docs/libzync/SWIFTSYNC_PROOFS.md | 14 | ✅ |
| swiftsync-verify/README.md | 11 | ✅ |
| docs/EXTERNAL_REVIEW.md | 8 | ◐ the check is the engine one (16/16 vectors run 27.11); §1 reproduce waits for the engine container build (4.1) |
| docs/libzync/PROOF_BUNDLE.md | 7 | ✅ (layout checked on the real engine bundle: L = 275,183, then HZE1) |
| docs/EXPLAINER.md | 7 | ◐ note added; the status lines near the end are rewritten with the release |
| docs/libzync/ZAPP_FOLLOWER.md | 6 | ◐ board follower: note added; rewritten with Stage 3 |
| docs/libzync/CONSENSUS_RULES.md | 6 | ✅ (the engine's patches and its Core-vector result added; the RISC Zero patch table kept, labelled) |
| swiftsync-verify-wasm/README.md | 5 | ✅ |
| .claude/skills/benchmark-infographic/SKILL.md | 4 | ✅ no change: it renders the evidence of past distributed-proof runs, whose artefacts are RISC Zero receipts |
| zapps/utreexo/wasm/README.md | 3 | ✅ |
| zapps/utreexo/README.md | 3 | ✅ |
| zapps/statement/wasm/README.md | 3 | ✅ |
| zapps/liveness/wasm/README.md | 3 | ✅ |
| swiftsync-verify/vectors/README.md | 3 | ✅ |
| docs/libzync/COINLOG.md | 3 | ✅ |
| zapps/hints/wasm/README.md | 2 | ✅ |
| zapps/headers/wasm/README.md | 2 | ✅ |
| zapps/deposit/wasm/README.md | 2 | ✅ |
| zapps/assume/wasm/README.md | 1 | ✅ |
| swiftsync-verify-ffi/README.md | 1 | ✅ |
| docs/libzync/PREP_MEMORY.md | 1 | ✅ no change: a dated measurement of the RISC Zero board's prep |

## B. Operations: board, coordinator, build, release, prover (after Stage 3, which changes what they describe)

| file | lines | state |
|---|---|---|
| docs/BUILD_AND_RELEASE.md | 77 | ◐ engine section at the top (C8 state, images and engine-release.tsv, the asset proposal, the engine GPU gate, what is still to write); the RISC Zero gate and clean-build sections labelled records. The flow (§2, §3) is rewritten when release.sh has its engine steps (3.6) and the release is cut (6.1) |
| docs/OPERATIONS.md | 68 | ◐ engine note (what is RISC Zero, the engine worker settings, the dry run, where the engine GPU numbers are); §3.1 engine worker line; §4/§5 marked records (tip_smoke, tools/milestone removed). §0/§3 rewritten when the engine board is deployed (6.3); the "current release" line (check-versions.sh) stays v0.27.1 until then |
| coordinator/deploy/libzync/RESET_v026.md | 63 | ✅ record note (the reset was done 16.11.2026; RISC Zero board; the engine board is the next release) |
| coordinator/deploy/RUNBOOK.md | 40 | ◐ engine note: the whole page is the RISC Zero board (proving stopped 26.11, read-only until 6.3), what runs of the engine on hazync-proof (prep only; coordinator unit not installed). The v2 section is replaced by the engine board's runbook with Stage 3 / 6.3 |
| CONTRIBUTING.md | 39 | ◐ engine note (board stopped, engine next release), the Windows engine measurements, the board-proof check pinned to v0.27.1's verifier (the next one reads engine proofs only). Rewritten for the release that moves the board (6.1/6.3) |
| scripts/zapp-regtest/README.md | 18 | ✅ engine note: chain, oracle and check.sh unchanged; receipts/, execute.sh, gpu/ labelled RISC Zero records; the engine re-prove is queued, not built |
| coordinator/README.md | 18 | ✅ engine note (no code change needed, the env, the dry run, the unit not installed, what went with C8); Groth16 sentence fixed. The MVP status section is a dated record |
| coordinator/deploy/libzync/SWITCH.md | 17 | ✅ record note |
| tools/win-gui/README.md | 15 | ◐ engine note at the top (the engine path is in the code and tests, not released; hzengine.exe measured on Windows on the 1080 Ti; what is left: the app on a real card, segment controls, CPU sentence, image id / pin at the freeze). Rewritten with 2.9 and the release |
| docs/COORDINATOR_REFERENCE.md | 15 | ◐ generated (scripts/gen-coordinator-reference.py from the code): not hand-edited. Its RISC Zero wording (segment watchdog settings, mode 6, receipts) changes with the code and the generator (C8 step 5 callers, in progress 28.11.2026) |
| coordinator/deploy/headers/README.md | 13 | ✅ engine note: a RISC Zero follower record (zyncapp headers-prove gone with C8 step 2); the engine follower is 3.4; the engine header proof's measured numbers |
| coordinator/deploy/utreexo/README.md | 11 | ✅ engine note: a RISC Zero follower record (the tip-prove call without --stream gone with C8 step 2); the engine follower is 3.4 |
| docs/COORDINATOR.md | 9 | ✅ engine paragraph in §1 (no code change, env, BOARD_ENGINE, dry run, unit not installed), segment coordinator gone, image id wording, the sponsor bot's engine boot (simulated pod only) |
| prover/README.md | 8 | ✅ (rewritten with C8 step 6) |
| docs/RUN_YOUR_OWN_COORDINATOR.md | 6 | ◐ engine note (what changes, no published image yet, deploy/engine units), the engine worker line. Rewritten with the release (no engine id to check against until the freeze) |
| coordinator/deploy/headers-api/README.md | 6 | ✅ engine note (no prover in the service; same MMR peaks on the engine) |
| tools/milestone/README.md | 5 | ✅ deleted with tools/milestone/ (C8: the RISC Zero milestone fleet scripts, replaced by tip_engine.py) |
| prover/host/tests/data/risc0_vectors/README.md | 2 | ✅ deleted with the RISC Zero receipt tests (C8 step 4) |
| coordinator/SEAM_FINDINGS.md | 2 | ✅ (receipt -> proof; verify-any on the engine prints the same line) |
| .github/pull_request_template.md | 2 | ✅ "Image id impact": the engine guest inputs and reproduce/engine-ids.sh; no published engine image before the freeze |
| .github/ISSUE_TEMPLATE/bug_report.md | 2 | ✅ (RISC Zero problems: reproduce with v0.27.1) |
| prover/testdata/libzync/README.md | 1 | ✅ (who reads it now; gpu-gate/ labelled the RISC Zero gate's record) |
| coordinator/deploy/dropins/README.md | 1 | ✅ no change: its one match is the drop-in file name hazync-coordinator-backup-receipts.conf |
| .github/ISSUE_TEMPLATE/prover_board_problem.md | 1 | ✅ (the live board is stopped; image ids from method-id with the engine keys; hzengine build instead of the segment size) |

Group B done 28.11.2026 (notes and corrections; nothing rewritten that describes a deployment not yet made). Checks:
scripts/check-versions.sh, gen-coordinator-reference.py --check and every relative link of the changed files.

## C. hazync.org (hazync-web): 21 pages + 404

**State 27.11.2026: ◐ DRAFTED, not approved, not deployed.** hazync-web branch `web/engine-draft` (623a7b6, from the
live banner branch): 14 pages changed (index, how-it-works with a new "The move to OpenVM" section, contribute, donate,
devs, explorer, headers, partners, and the six zAPP pages' commands and measurements). WORDING.md at the branch root
lists every before/after sentence, the 23 kinds of `[[ENGINE: ...]]` placeholders (release tag, image ids and key
fingerprints, board rate and per-block cost, browser check time, follower) and the screenshots. Waits for: the user's
wording approval, then the release (ids, wasm, deploy.sh).

Public text: drafted on a branch, wording approved by the user, deployed with the release (6.2/6.3). Pages with the
most RISC Zero / receipt mentions: zapps/utreexo 6, how-it-works 5, contribute 5, zapps/liveness 4, zapps/deposit 4,
devs 4. Beyond the words: every number (proof times, sizes, chain progress) and the verify page's module and inputs
(image id, key file, pin).

## D. The paper (private: ~/libzync-gpu/paper/DRAFT.md, never in the repo)

DRAFT.md (1,492 lines, 46 lines on RISC Zero / risc0, none on OpenVM). Its measurements move to the engine's
(engine/results/*, only measured numbers, no proving timeframe), and it describes Hazync as it is (no RISC Zero to
OpenVM history in the abstract or introduction; at most a later development section). Persona reviews after.

The change map, section by section with the engine evidence and what each waits for, is beside the draft (private:
~/libzync-gpu/paper/ENGINE_CHANGES.md, 27.11.2026). Order: the statement and soundness first (§1.1, §3, §9), the numbers
last, from the final image.

## Findings from group A (27.11.2026): code the docs had to contradict (all three FIXED, checked 28.11.2026)

- FIXED: `scripts/libzync/assume_check.sh` takes IMAGE, VK and VK_SHA256 and passes them to `zapp-assume`
  (`assume_check_200.out` is the engine run).
- FIXED: `DepositBundle::core_receipt`'s doc comment reads "an engine proof file, HZE1, hex" (the field's name is
  kept: it is the bundle format).
- FIXED: the engine's header chain 0..975,278 is a fixture (`zapps/headers/tests/data/engine975278/`); the header suite
  has OK and wrong-tip cases and the deposit suite reaches OK on the whole chain (40/40).
