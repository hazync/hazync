# Docs sweep for the engine (ROADMAP 6.6)

The user, 27.11.2026: every doc, the paper and the web pages are updated for the engine. Inventory made 27.11.2026:
files that mention RISC Zero, risc0, receipts, Groth16, the old image ids or v0.2x (count = matching lines).

**Left as written, on purpose:** dated records (docs/history/, docs/RELEASE_NOTES_*, CHANGELOG's released entries,
engine/results/, engine/FEASIBILITY.md, engine/CHANGES.md). They say what was true then; a record rewritten later is
no record. 81 files of the 145.

## A. What a reader runs: the verifiers and zAPPs (can be done now; the code is engine only since the cutover)

| file | lines | state |
|---|---|---|
| docs/libzync/UTREEXO_ZAPP.md | 88 | ◐ 02.12.2026 (after v1.0.0-beta.1): status, §4, §10.7 and the CLI: published images built in, the FROM_GENESIS verdict; §5 the engine prove form (`--stream`, then `hzengine prove`); §6 the engine proof size. Left: the follower sections (§10.5-10.6) wait for the engine utreexo follower (3.4); §7/§8 are RISC Zero records |
| docs/libzync/ROADMAP.md | 52 | ✅ (superseded by engine/ROADMAP.md; kept as a record) |
| docs/libzync/LIBZYNC.md | 45 | ◐ 02.12.2026 (after v1.0.0-beta.1): intro, §2 verdicts (PROVEN FROM GENESIS TO h), §7, §8 (container build, the verify command) for the published engine. §4-§6 stay RISC Zero records (engine numbers: engine/results); a full rewrite with the paper |
| docs/libzync/DEPOSIT_ZAPP.md | 42 | ✅ (§7 is a dated RISC Zero record; on-chain path: not built for the engine) |
| docs/libzync/ZAPP_TESTING.md | 40 | ✅ (a dated plan; engine note added: what carried over, what went) |
| docs/libzync/REORG.md | 32 | ◐ 02.12.2026 (after v1.0.0-beta.1): note updated: the beta did not move the board; rewritten when the board moves to the engine (1.0.0) |
| docs/libzync/LIVENESS_ZAPP.md | 26 | ✅ (proof sizes from the engine vectors; check times and §8 are RISC Zero records) |
| docs/SOUNDNESS.md | 25 | ✅ 02.12.2026 (after v1.0.0-beta.1): §1 the engine's published ids and key pins, the RISC Zero ids kept as a labelled record; the engine profiles 0xf1/0xf5; §3 the verdict set; §4 the audit and the container rebuild; §5/§6 |
| docs/libzync/STATEMENT_ZAPP.md | 23 | ✅ (§8 shape B is a RISC Zero record) |
| docs/libzync/HINTS_ZAPP.md | 22 | ✅ (cycle and proving measurements are RISC Zero records) |
| docs/libzync/HANDOVER.md | 21 | ✅ (format unchanged; the RISC Zero cross-version path and §8 are records; engine: engine/HANDOVER.md) |
| docs/libzync/ZYNCAPPS.md | 18 | ✅ |
| docs/README.md | 18 | ✅ (02.12.2026 (after v1.0.0-beta.1): the engine as current with its ids; the RISC Zero board as the record; the release table) |
| SECURITY.md | 18 | ✅ (PR #798: the engine, the supported-versions table with v1.0.0-beta.1) |
| docs/libzync/ASSUME_ZAPPS.md | 16 | ✅ (§5 a dated RISC Zero record; finding: scripts/libzync/assume_check.sh passes no --image/--vk) |
| docs/HANDOVER.md | 16 | ◐ 02.12.2026 (after v1.0.0-beta.1): marked the RISC Zero record; the handover-verifier image and keys are published, no engine handover made on a published chain. Rewritten with the board (1.0.0) |
| THIRD_PARTY_NOTICES.md | 16 | ✅ (OpenVM, stark-backend, engine/journal, the engine guest patches added; the RISC Zero entries stay while prover/ builds on it) |
| README.md | 16 | ✅ 02.12.2026 (after v1.0.0-beta.1): the program (the published engine ids), where it stands (the beta's measured speeds, header chain, 1..200, zyncAPPs, Windows), not yet, how to help, the release table; the RISC Zero board as history. scripts/check-versions.sh now requires the engine core id here |
| docs/libzync/UNDO.md | 14 | ✅ |
| docs/libzync/SWIFTSYNC_PROOFS.md | 14 | ✅ |
| swiftsync-verify/README.md | 11 | ✅ |
| docs/EXTERNAL_REVIEW.md | 8 | ✅ 02.12.2026 (after v1.0.0-beta.1): the check runs on the published image (18/18 vectors, PROVEN FROM GENESIS TO 200), §1 reproduces the engine ids (engine-ids.sh vs engine-release.tsv), the engine batch-signature files, the engine review rounds |
| docs/libzync/PROOF_BUNDLE.md | 7 | ✅ (layout checked on the real engine bundle: L = 275,183, then HZE1) |
| docs/EXPLAINER.md | 7 | ✅ 02.12.2026 (after v1.0.0-beta.1): a section on the new engine (measured speeds), the zAPP list with zeroconf, the status lines for the beta and 1.0.0 |
| docs/libzync/ZAPP_FOLLOWER.md | 6 | ◐ 02.12.2026 (after v1.0.0-beta.1): note updated (only the engine header follower runs); rewritten with the board (1.0.0) |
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
| docs/BUILD_AND_RELEASE.md | 77 | ✅ 02.12.2026 (after v1.0.0-beta.1): the top section is the engine release as cut (v1.0.0-beta.1, 49 assets, the gate's times); §2, §3.2 (to release-sign.yml), §3.4, §3.5 labelled RISC Zero records; §3.3 the pre-release `latest` rule. engine/RELEASE_TOOLING.md and scripts/release-assets.txt got a dated note that their prep and PENDING notes are records |
| docs/OPERATIONS.md | 68 | ◐ 02.12.2026 (after v1.0.0-beta.1): engine note (the beta, the same-card comparison, what runs on hazync-proof); §0 labelled a record (stopped 26.11.2026); the canonical id described as the RISC Zero chain's; the current-release line names v1.0.0-beta.1 (PR #798). §0/§3 rewritten when the engine board is deployed (6.3) |
| coordinator/deploy/libzync/RESET_v026.md | 63 | ✅ record note (the reset was done 16.11.2026; RISC Zero board; the engine board is the next release) |
| coordinator/deploy/RUNBOOK.md | 40 | ◐ 02.12.2026 (after v1.0.0-beta.1): engine note: the beta, the 1.0.0 cutover, the live engine header follower (not served publicly). The page stays the RISC Zero board's until 6.3 |
| CONTRIBUTING.md | 39 | ◐ 02.12.2026 (after v1.0.0-beta.1): the notes: the board ran (stopped 26.11.2026), the beta and what it ships, beta proofs do not count, the board on the engine at 1.0.0, the beta's Windows times; the verifier lines. The body is the RISC Zero board's guide until it is rewritten for 1.0.0 |
| scripts/zapp-regtest/README.md | 18 | ✅ engine note: chain, oracle and check.sh unchanged; receipts/, execute.sh, gpu/ labelled RISC Zero records; the engine re-prove is queued, not built |
| coordinator/README.md | 18 | ✅ (02.12.2026 (after v1.0.0-beta.1): 1.0.0 deploys the engine board) |
| coordinator/deploy/libzync/SWITCH.md | 17 | ✅ record note |
| tools/win-gui/README.md | 15 | ◐ 02.12.2026 (after v1.0.0-beta.1): the app's engine records (supervisor.py), the beta ships the installer and the engine zips, no self-update to a beta, the beta's Windows times. Left (code, not docs): the segment-size controls and the CPU sentence are still RISC Zero's (engine/WINDOWS_TEST.md) |
| docs/COORDINATOR_REFERENCE.md | 15 | ◐ generated: `gen-coordinator-reference.py --check` passes 02.12.2026; it changes with the code at the board move |
| coordinator/deploy/headers/README.md | 13 | ✅ engine note: a RISC Zero follower record (zyncapp headers-prove gone with C8 step 2); the engine follower is 3.4; the engine header proof's measured numbers |
| coordinator/deploy/utreexo/README.md | 11 | ✅ engine note: a RISC Zero follower record (the tip-prove call without --stream gone with C8 step 2); the engine follower is 3.4 |
| docs/COORDINATOR.md | 9 | ✅ (02.12.2026 (after v1.0.0-beta.1): 1.0.0 deploys the engine board under the published core image) |
| prover/README.md | 8 | ✅ (rewritten with C8 step 6) |
| docs/RUN_YOUR_OWN_COORDINATOR.md | 6 | ◐ 02.12.2026 (after v1.0.0-beta.1): the beta's assets and the core record (b65280b6 / 550a26cf), the RISC Zero range of "latest" (v0.26.0 to v0.27.1), the worker example. Rewritten with the board (1.0.0) |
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

## After v1.0.0-beta.1 (02.12.2026)

The release made statements false across the docs: "no engine image is published yet / until the Stage 4 freeze",
"the next release ships the engine", the RISC Zero ids and v0.27.x as current, DEMO where a published image now reads
PROVEN FROM GENESIS TO h. Fixed in the rows above and in the files group A had marked ✅: docs/libzync/ASSUME_ZAPPS.md,
DEPOSIT_ZAPP.md, HINTS_ZAPP.md, LIVENESS_ZAPP.md, STATEMENT_ZAPP.md, SWIFTSYNC_PROOFS.md, ZYNCAPPS.md (the published
images built in, the verdict lists); swiftsync-verify/README.md, its vectors/README.md, swiftsync-verify-ffi/README.md,
swiftsync-verify-wasm/README.md (the built-in records, the released module); zapps/zeroconf/README.md (its WASM module
shipped). Earlier: SECURITY.md and zapps/utreexo/README.md (PR #798), docs/TESTING_THE_BETA.md (PR #801).

Still waiting, on purpose: what describes the board, the coordinator box and the followers (OPERATIONS §0/§3,
RUNBOOK, CONTRIBUTING's body, RUN_YOUR_OWN_COORDINATOR, docs/HANDOVER.md, REORG, ZAPP_FOLLOWER) is rewritten when the
board moves to the engine at 1.0.0 (6.3), not before: nothing here describes a deployment not yet made. Dated test
lines in the zAPP pages that read "the best verdict is DEMO" are records of runs under caller-named images (27.11.2026)
and stay. Checks run 02.12.2026: scripts/check-versions.sh, gen-coordinator-reference.py --check, every relative link
of the changed files.

## Done at the cutover (15.12.2026, v1.0.1)

The board moved to the engine (v1.0.1). The deferred set above was brought up to date for it, present tense where the
engine board is live and installed and the RISC Zero board marked retired: CONTRIBUTING's body (the engine prover flow
— host + `hazync-engine` + `hazync-keys-core`, image `f59101e1`, HZE1 proofs, the v1.0.1 verifier, `HZ_SEG_MEM_GB`,
Blackwell native on Linux and Windows; the open Proof Party model kept, per the user, with sponsor/donate alongside),
OPERATIONS §0/§3, coordinator/deploy/RUNBOOK.md, docs/RUN_YOUR_OWN_COORDINATOR.md, docs/HANDOVER.md, docs/libzync/REORG.md,
docs/libzync/ZAPP_FOLLOWER.md, and the coordinator/README.md + docs/COORDINATOR.md notes; docs/libzync/LIBZYNC.md's
status line too. The engine board runs the full stack on hazync-proof (coordinator, prep, fetch, the reorg backstop
and checks — check-reorg ran green, rehearsed on signet with a reorg rewind — offsite backups, the leaf pruner). The
pieces that come online only as the board proves up toward the tip (the tip and utreexo followers; the board-at-scale
GPU dry run) are flagged rather than described (engine/BOARD_ENGINE.md), and those bodies stay the RISC Zero board's
design and measurements as a record until the engine equivalents land. The board's public API front is switched over
at launch. Checks: scripts/check-versions.sh, every relative link of the changed files.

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
