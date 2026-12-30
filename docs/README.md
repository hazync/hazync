# Hazync documentation

Bitcoin Core's own consensus code, executed inside a zkVM, so that a block's validity can be **proven once and
verified by anyone** without re-executing it. **Hazync** is libzync (`libzync/`, the guest in
`prover/methods/guest`), proved on the engine, OpenVM v2.1.0 ([`../engine/ENGINE.md`](../engine/ENGINE.md)), since
release v1.0.0-beta.1 (a pre-release, 02.12.2026; the core images moved in v1.0.0-beta.3): published images core
mainnet `f59101e1`, core signet `2834ce59` and the header-chain zyncAPP `77d89201`, with the other zyncAPPs' images
and every image's key pin in [`../reproduce/engine-release.tsv`](../reproduce/engine-release.tsv). The engine chain is
proved again from genesis, on the public board from 1.0.0; proofs made with the beta do not count toward it.

For the engine, start with [`../engine/ENGINE.md`](../engine/ENGINE.md) (the engine),
[`../engine/VERIFIER.md`](../engine/VERIFIER.md) (what a verifier checks on an engine proof, and its verdicts),
[`../engine/ROADMAP.md`](../engine/ROADMAP.md) (what is done and left), [`../engine/HANDOVER.md`](../engine/HANDOVER.md)
(across OpenVM versions) and [`../engine/CUTOVER.md`](../engine/CUTOVER.md) (how RISC Zero left the verifiers).

**libzync on RISC Zero** (3.1.0, releases v0.24.0 to v0.27.1) is the record before it: published images mainnet
`46666b6f` (v0.26.0 to v0.27.1: a chain from genesis whose block leaves commit each block's undo data,
[`libzync/UNDO.md`](libzync/UNDO.md)), signet `01a80f17`, and the header-chain zyncAPP `de54b94f` (v0.27.0, with an MMR
of every block hash; `2db34e12` before), with the other zyncAPPs' images in [`../reproduce/LIBZYNC_IDS`](../reproduce/LIBZYNC_IDS).
The public board ran it from 2026-11-12 until 26.11.2026 and stays up read-only; its proofs are checked with
v0.27.1's verifiers. Many pages below still describe that board, and say so at the top.

**The first design** (before 1.0), the original per-signature CORE guest (`37987b85`, last release v0.22.1), is documented in
[`history/`](history/README.md) and its code is in [`../history/`](../history/README.md). Those pages are the record
of the past and are not kept current.

## Start here

| | |
|---|---|
| [`../README.md`](../README.md) | what Hazync is and where it stands |
| [`EXPLAINER.md`](EXPLAINER.md) | Hazync in plain words |
| [`../CONTRIBUTING.md`](../CONTRIBUTING.md) | prove blocks on your GPU (Linux, Windows natively or via WSL2), verify a proof |
| [v1.0.2](https://github.com/hazync/hazync/releases/tag/v1.0.2) | the current release (20.12.2026): fixes to the Windows app, the verifier's naming, the RunPod image's tags and the board's settings; the image, keys and proofs are unchanged from v1.0.1 |
| [v1.0.1](https://github.com/hazync/hazync/releases/tag/v1.0.1) | the first full release (19.12.2026): the engine, every zyncAPP, Linux and Windows, a sample proof, image keys, all signed; core image `f59101e1`. [releases/latest](https://github.com/hazync/hazync/releases/latest) moves onto it |
| [v1.0.0-beta.3](https://github.com/hazync/hazync/releases/tag/v1.0.0-beta.3) | a pre-release (10.12.2026): the worst-case block fits in memory; a re-baseline, new core image `f59101e1` (beta.1/beta.2 proofs stop verifying) |
| [v1.0.0-beta.1](https://github.com/hazync/hazync/releases/tag/v1.0.0-beta.1) | the first beta (02.12.2026): the OpenVM engine, 10-15x faster on real blocks, every zyncAPP, Linux and Windows; its notes are on the release page. [releases/latest](https://github.com/hazync/hazync/releases/latest) stays on v0.27.1 until 1.0.0 |
| [`RELEASE_NOTES_v0.27.1.md`](RELEASE_NOTES_v0.27.1.md) | the last RISC Zero release: the Linux GPU prover fixed (a clean build), every release proved on real GPUs first, Linux verifiers on glibc 2.34; images unchanged |
| [`RELEASE_NOTES_v0.27.0.md`](RELEASE_NOTES_v0.27.0.md) | six zyncAPPs, the header-chain MMR, reorg handling P1–P6, a stricter verifier, the self-updating Windows app; image unchanged |
| [`RELEASE_NOTES_v0.26.1.md`](RELEASE_NOTES_v0.26.1.md) | the Windows CPU prover, Pascal cards, coordinator fixes; image unchanged |
| [`RELEASE_NOTES_v0.26.0.md`](RELEASE_NOTES_v0.26.0.md) | undo data in every block's proof, image `46666b6f`; the board proves again from genesis |
| [`RELEASE_NOTES_v0.25.0.md`](RELEASE_NOTES_v0.25.0.md) | the Windows installer; images unchanged |
| [`RELEASE_NOTES_v0.24.0.md`](RELEASE_NOTES_v0.24.0.md) | RISC Zero 3.1.0, the new image ids, the header chain in one proof |
| [`RELEASE_NOTES_v0.23.0.md`](RELEASE_NOTES_v0.23.0.md) | the first libzync release, **withdrawn** (RISC Zero 3.0.5); kept for what it says about the switch |
| [`../CHANGELOG.md`](../CHANGELOG.md) | every release, newest first |

## libzync: what it proves and how

| | |
|---|---|
| [`libzync/LIBZYNC.md`](libzync/LIBZYNC.md) | what it proves, how, what it measured, its limits: start here |
| [`libzync/SWIFTSYNC_PROOFS.md`](libzync/SWIFTSYNC_PROOFS.md) | the proof statement (`ChainState`) and every check a verifier makes (the name is historical) |
| [`libzync/CONSENSUS_RULES.md`](libzync/CONSENSUS_RULES.md) | Core's consensus rules, one by one: enforced, how, and by which test |
| [`libzync/COINLOG.md`](libzync/COINLOG.md) | the coin log: coin accounting sound at every block |
| [`libzync/UTREEXO_FORMAT.md`](libzync/UTREEXO_FORMAT.md) | the byte-exact coin leaf and the forest hashing (the name is historical) |
| [`libzync/HANDOVER.md`](libzync/HANDOVER.md) | the block forest, and how a new image continues a chain |
| [`libzync/ZYNCAPPS.md`](libzync/ZYNCAPPS.md) | zyncAPPs: separate guests that answer one question from a core proof |
| [`libzync/ZAPP_TESTING.md`](libzync/ZAPP_TESTING.md) | how the zyncAPPs were tested before v0.27.0: fuzzing, mutants, the regtest chain |
| [`libzync/HINTS_ZAPP.md`](libzync/HINTS_ZAPP.md), [`libzync/ASSUME_ZAPPS.md`](libzync/ASSUME_ZAPPS.md), [`libzync/LIVENESS_ZAPP.md`](libzync/LIVENESS_ZAPP.md), [`libzync/STATEMENT_ZAPP.md`](libzync/STATEMENT_ZAPP.md), [`libzync/DEPOSIT_ZAPP.md`](libzync/DEPOSIT_ZAPP.md), [`libzync/UTREEXO_ZAPP.md`](libzync/UTREEXO_ZAPP.md) | the zyncAPPs first released in v0.27.0 (on the engine in v1.0.0-beta.1): SwiftSync hints, assumevalid / assumeutxo, coin liveness, balance statement, deposit proof, Utreexo roots; the zero-confirmation zyncAPP, new with the engine, is [`../zapps/zeroconf/README.md`](../zapps/zeroconf/README.md) |
| [`libzync/UNDO.md`](libzync/UNDO.md) | the per-block undo-data commitment (v0.26.0 images) |
| [`libzync/REORG.md`](libzync/REORG.md), [`libzync/ZAPP_FOLLOWER.md`](libzync/ZAPP_FOLLOWER.md) | reorg handling for the RISC Zero board (P1–P6, released in v0.27.0, automatic rewinds off) and the zAPP follower; both move to the engine with the board |
| [`libzync/PROOF_BUNDLE.md`](libzync/PROOF_BUNDLE.md) | the proof bundle format |
| [`libzync/ROADMAP.md`](libzync/ROADMAP.md) | the RISC Zero roadmap as it stood (superseded by [`../engine/ROADMAP.md`](../engine/ROADMAP.md)) |

## Soundness and review

| | |
|---|---|
| [`SOUNDNESS.md`](SOUNDNESS.md) | what a Hazync proof rests on, and what would break it |
| [`EXTERNAL_REVIEW.md`](EXTERNAL_REVIEW.md) | a guide for an outside reviewer: where to start, what to try |
| [`../SECURITY.md`](../SECURITY.md) | security policy, reporting, supported versions, review status, where review is worth most |

## Running it

| | |
|---|---|
| [`RUN_YOUR_OWN_COORDINATOR.md`](RUN_YOUR_OWN_COORDINATOR.md) | standing up your own Hazync proof party |
| [`COORDINATOR.md`](COORDINATOR.md) | the coordinator: running your own, sponsorship, the sponsor bot |
| [`COORDINATOR_REFERENCE.md`](COORDINATOR_REFERENCE.md) | every coordinator route and setting, and the worker CLI, **generated from the code** (`scripts/gen-coordinator-reference.py`) |
| [`OPERATIONS.md`](OPERATIONS.md) | the operator's manual: §0 the live engine board (since 15.12.2026), with §0.2 the RISC Zero board as a record (stopped 26.11.2026, read-only), §3 board workers (both boards, and the engine worker); the rest is the first board's fleet reference (topology, multi-card fleets, tip runs) |
| [`BUILD_AND_RELEASE.md`](BUILD_AND_RELEASE.md) | builds, image ids and reproducibility, cutting a release |
| [`../coordinator/deploy/RUNBOOK.md`](../coordinator/deploy/RUNBOOK.md) | the public board's own box, day to day |
| [`libzync/PREP_MEMORY.md`](libzync/PREP_MEMORY.md) | where prep's memory goes on the board box, and the settings that keep a from-genesis run inside it |
| [`../coordinator/deploy/libzync/SWITCH.md`](../coordinator/deploy/libzync/SWITCH.md) | how the board moved from the first design to libzync on RISC Zero on 2026-11-12 |
| [`../coordinator/deploy/headers/README.md`](../coordinator/deploy/headers/README.md) | the RISC Zero header-chain follower; the engine's (live since 01.12.2026) is in `../coordinator/deploy/engine/` and [`../engine/results/headers_follow_live/`](../engine/results/headers_follow_live/RESULTS.md) |
| [`../coordinator/deploy/headers-api/README.md`](../coordinator/deploy/headers-api/README.md) | the untrusted path service behind the website's block and transaction check |
| [`../prover/README.md`](../prover/README.md) | the prover: layout, build, host commands |
| [`../swiftsync-verify/README.md`](../swiftsync-verify/README.md) | the standalone verifier: verdicts, options, test vectors |
| [`../tools/win-gui/README.md`](../tools/win-gui/README.md) | the Windows GUI for the prover |

## History: the first design (before 1.0)

| | |
|---|---|
| [`history/README.md`](history/README.md) | the development record, with its known-stale figures |
| [`history/OVERVIEW_CORE.md`](history/OVERVIEW_CORE.md), [`history/SPEC_CORE.md`](history/SPEC_CORE.md), [`history/SECURITY_MODEL_CORE.md`](history/SECURITY_MODEL_CORE.md), [`history/SECURITY_CORE.md`](history/SECURITY_CORE.md) | the original CORE system: overview and glossary, its normative spec (checked by `history/scripts/check-spec.sh` while CORE was current), threat model, and review status (moved 2026-11-08) |
| `history/*.md` | the 23 September-era documents merged in 2026-11-06, unchanged (e.g. `history/SOUNDNESS.md`, `history/PROVING.md`), plus the dated `STATUS`, the v0.21.7 pre-release trial, the field-backend and lift-x design notes. `history/EXPLAINER.md`, `history/SOUNDNESS.md`, `history/EXTERNAL_REVIEW.md` and `history/RUN_YOUR_OWN_COORDINATOR.md` are the first design's versions of the pages of the same name above |
| [`history/releases/`](history/releases/) | copies of the first design's release bodies (to v0.22.1) |
| [`history/SECURITY_AUDIT_LOG.md`](history/SECURITY_AUDIT_LOG.md) | the round-by-round security review record, indexed from `../SECURITY.md` |
| `../experimental/` | experiments and their results; `../history/experimental/libzync-bench/retired-docs/` holds libzync's retired design-B documents |

## ⛔ How to read a number in this repository

Every performance figure should say **what was measured, on what, and with what still unmeasured.** This project
has repeatedly been wrong by believing a projection, and the corrections are recorded rather than quietly edited out:

- a bigint2 projection of **7.53x** on the tip block measured **4.48x** (`history/TIP_BLOCK_BIGINT2_2026-08-28.md`)
- a field-backend projection of **3.67x** first measured **2.381x**: limb copies at the Rust/C boundary cost
  2,191 M cycles, 38% of the block, and removing them gave **3.836x** (`history/FIELD_BIGINT2_BACKEND.md`)
- `fe_sqrt` sized at **9.83%** from a flat profile was **6.17%** cumulative once the field ops beneath it were
  accelerated (`patches/0013` header)
- a packer whose model priced every chunk identically had an actual straggler of **1.563x** on real cycles, worse
  than not packing (`prover/host/src/main.rs`, packer notes)
- a CORE card count of **10** L40S, computed from measurements on two cards, became **~13** once an eight-card fleet
  was run (`history/BUILDS.md` §1, `history/BENCH_8xL40S_2026-09-08.md`)
- libzync against CORE was **~8.2x ESTIMATED** in card time by chaining two measurements on different cards; measured
  on one card and real mainnet state it is **7.0x** over blocks 200,000-300,000, from 2.7x on a small block to 15x
  (`../experimental/libzync-bench/results/CYCLES_REAL_STATE.md`)

**If a figure does not say how it was obtained, treat it as a projection.**
