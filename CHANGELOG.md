# Changelog

**The GitHub releases are canonical:** <https://github.com/hazync/hazync/releases>. This file is an
index of them — one entry per tag, newest first, each summarised from that release's title and body and
nothing else. Dates are the GitHub publication date (UTC).

Maintenance: add the new entry here in the same change that publishes the release notes. An entry marked
**re-baseline** moved the guest image id, so every proof made under the previous id stops verifying; the full
id history, with the commit that produced each id, is [`reproduce/LINEAGE.tsv`](reproduce/LINEAGE.tsv).
Copies of Hazync v1's release bodies (up to v0.22.1) are kept in [`docs/history/releases/`](docs/history/releases/);
Hazync v2's release notes are in [`docs/`](docs/README.md).

Releases up to v0.22.1 are **Hazync v1** (the original per-signature CORE design, image `37987b85` since v0.21.0);
v0.23.0 onwards are **Hazync v2** (the libzync engine).

## v1.0.3 — 2026-12-22 — folding keeps up with proving — image unchanged (`f59101e1`)
A release for provers; the image, the keys and every proof are unchanged from v1.0.2, and the provers are
byte-identical. The verifier, the deposit, liveness and statement zApp tools and the browser verifier change: they now
report the bitcoin in the unspent coins as well as their count, so a page can show Bitcoin's supply, proven, at any
block (re-recorded in `reproduce/verifiers.expected`). Fold workers on one pod each have their own scratch folder,
so they no longer delete each other's inputs, and `HAZYNC_FOLD_WORKERS` sets how many of a `MODE=mixed` pod's workers
fold; `HAZYNC_SPINE_MIN_WIDTH` lets the anchoring worker wait for a wide folded piece instead of a step per small one.
One anchor at a time: the board hands out an anchor lease (`POST /api/spinelease`), and a worker asked to anchor while
another key holds it folds instead of racing it for the same piece.
The Linux worker opens a header, the board's progress and a menu (with settings and help) at a terminal, and stays
plain for pods and scripts; `hazync pick` shows the frontier again. The Windows app shows the session's proved and
folded counts. New: `hazync headers` (menu 6) proves every Bitcoin header, block 0 to 975,278, on your own machine
and shows your time against the measured ones; the release now carries its 78 MB input, `hazync-headers-0-975278.stream`,
and the worker checks it and the header-chain key against pins before using them. The board gains a read-only
explorer data service behind `/api/x/*` for hazync.org's new pages, and pages the operator when a zApp is down or far
behind the proof. Notes: the
[release page](https://github.com/hazync/hazync/releases/tag/v1.0.3).

## v1.0.2 — 2026-12-20 — fixes to the Windows app and around the prover — image unchanged (`f59101e1`)
A fixes release; the image, the keys and every proof are unchanged from v1.0.1, and the provers are byte-identical.
The Windows app now gets as far as proving on the live board: its engine check, the worker's verifying key, a crash
before the board's first genesis proof and the worker's text encoding are fixed. The verifier's usage text and bundle
token say hazync, the RunPod image's `latest` tag moves only to a signed, promoted release, and the board's service
settings are kept in the repo. Sponsorship and coin check are back on the new board. Notes: the
[release page](https://github.com/hazync/hazync/releases/tag/v1.0.2).

## v1.0.1 — 2026-12-19 — the first full release: Bitcoin validity proofs from Core's own consensus code, in the OpenVM zkVM — image unchanged (`f59101e1`)
The first full release. [releases/latest](https://github.com/hazync/hazync/releases/latest) and the Windows app
updater move onto it from v0.27.1. The core image is unchanged from v1.0.0-beta.3 and v1.0.0-rc.1, so their proofs
still verify. The verifier prints `HAZYNC_VERIFY_*` verdicts (renamed from `SWIFTSYNC_VERIFY_*`, a host-side change
only) and answers `--version`. Ships provers for Linux and Windows (CPU and CUDA), the verifier for Linux, Linux ARM and
the browser, a sample proof you can verify with only the download, the eight zyncAPPs, the image keys, the coordinator
and worker, a GPG-signed SHA256SUMS, and a RunPod template for proving on a rented GPU under your own name. The header
chain and deposit proofs verify from genesis; the core chain reads PROVEN FROM GENESIS (a valid chain from genesis, not
yet compared with your chain) until the public genesis re-prove reaches Bitcoin's cumulative work and the checkpoint,
which begins now. Notes: the
[release page](https://github.com/hazync/hazync/releases/tag/v1.0.1).

## v1.0.0-rc.1 — 2026-12-14 — release candidate for 1.0: image unchanged (`f59101e1`)
A pre-release. The release candidate for 1.0.0, with the core image unchanged from v1.0.0-beta.3: the fixes from the
release-driver and whole-project reviews (the driver's tag-resume and verify checks, the engine board installer, a
stall-watchdog fix, multi-GPU work spread one block per card, a verifier `--version`, and a shipped sample proof so a
stranger can verify with only the download). Notes: the
[release page](https://github.com/hazync/hazync/releases/tag/v1.0.0-rc.1).

## v1.0.0-beta.3 — 2026-12-10 — **re-baseline** — third beta: the worst-case block now fits (new core image `f59101e1`)
A pre-release. The core image moves, so v1.0.0-beta.1 and v1.0.0-beta.2 proofs stop verifying; the board starts again from
block 1 at 1.0.0 in any case. A valid block can carry about 162 MB of spent coins across its inputs; before this beta every
chunk of such a block received all of them, more than the engine's memory, so the block could not be proved. Now each chunk
receives only the coins its own inputs spend, and all 2,032 chunks of the worst-case block run inside memory, with no change
to what a proof means — each chunk is still checked against the coin log and the final step still reconciles every chunk of a
transaction (#829, fixes #816). A chunk that reaches the engine's cost limit now fails loudly and is split again instead of
finishing with no result (#834, fixes #832); the batch signature check no longer leaks about 3 KB per signature, checking the
same signatures (#838, fixes #833). A worker keeps its claim while an engine prove is working, so a long block is not given
away mid-proof (#836); the utreexo and hints checks cache the core image instead of loading it each time (#827, fixes #818);
the Windows app shows the Hazync logo on the window and taskbar (#837). serde_json is 1.0.157 everywhere, for
RUSTSEC-2026-0649 and -0650 — hostile JSON could crash a verifier or a prover, but could never make a false proof verify —
which also moves the handover verifier image to `28bdc153` (key pin `efd2e60b`, security parameters unchanged at 100 bits)
(#850). Notes: the [release page](https://github.com/hazync/hazync/releases/tag/v1.0.0-beta.3).

## v1.0.0-beta.2 — 2026-12-04 — second beta: the fixes from a whole-project review; images unchanged (`b65280b6`)
A pre-release. The proving images and keys are unchanged, so beta.1's proofs and verdicts stand. Eight reviewers each tried
to make a false statement verify, and nobody could; what the review found is fixed: release signing (the installer's packed
files are checked against the signed ones, the Windows zips are signed only if they match a CI build of the release commit,
the release gate counts only runs of the commit's own workflow), the utreexo library takes only the published key for the
published images, a deposit check reads PROVEN FROM GENESIS TO h at the fully validated height, the Windows app no longer
hangs on a full disk, and the board's handling of failing blocks and reorgs (a failing block stays parked; workers fetch
current inputs; the preparation no longer needs memory for its whole history on a restart; tip following re-proves from a
fork). Notes: the [release page](https://github.com/hazync/hazync/releases/tag/v1.0.0-beta.2).

## v1.0.0-beta.1 — 2026-12-02 — first beta of 1.0: the OpenVM engine, 10-15x faster on real blocks — **re-baseline** (`b65280b6`)
A pre-release. Every Hazync proof is now made by an OpenVM v2.1.0 engine proving the same chain state as before, on Linux
and Windows, on CPU and on GPUs from a GTX 1080 Ti to an RTX PRO 6000 Blackwell. Same card, same block against v0.27.1:
block 962,000 in 49.2 s against 577.9 s on an RTX PRO 6000 (11.7x), the header chain 0 to 975,278 in 277 s against
5,969.5 s (21.5x). Everything is signed, and every Linux binary, browser module and image rebuilds byte for byte from
source. The Windows app updater and the "latest" links stay on v0.27.1 until 1.0.0. Notes: the
[release page](https://github.com/hazync/hazync/releases/tag/v1.0.0-beta.1).

## v0.27.1 — 2026-11-21 — fix release: the Linux GPU prover works again; images unchanged (`46666b6f`)
The images are unchanged (mainnet `46666b6f`, signet `01a80f17`, headers `de54b94f`). The Linux CUDA host of v0.26.1 and
v0.27.0 stopped on its first GPU step: a stale sppark build cache mixed two layouts of one structure (#739's header change);
v0.27.1's host is built clean, and the vendored GPU crates rebuild when a shared header changes. Every release is now proved
on real GPUs before it ships (#781): a Linux gate proves blocks 170 and 200,000 on one pre-Blackwell and one Blackwell card,
and the Windows host proves block 170 on a real card. The Linux verifiers run on glibc 2.34 (Ubuntu 22.04, Debian 12) again.
Also: the header-chain follower expects `de54b94f` (#773), the measured cost curve (#782), cycle profiles of block 962,000
(#778), docs (#775, #776, #780), the rig's Core download retries (#777). Notes: [`docs/RELEASE_NOTES_v0.27.1.md`](docs/RELEASE_NOTES_v0.27.1.md).

## v0.27.0 — 2026-11-20 — zyncAPPs and reorg handling; image unchanged (`46666b6f`)
The core images are unchanged (mainnet `46666b6f`, signet `01a80f17`). The header-chain zyncAPP moves to `de54b94f`: an
MMR of every block hash, so a block or a transaction in it can be checked against the proven chain; the whole chain to
975,278 proved again in one receipt; a verdict is OK only with a trusted tip; strict include JSON. An untrusted path
service (`hazync-headers-api`) backs the Block check. New zyncAPPs: SwiftSync hints (`1894f12e`), utreexo roots
(`27bea7da`) with a tip mode (`ab6f7a26`), and, with no guest of their own, assume, liveness, statement and deposit.
Reorg handling P1 to P6: undo records, detection at any depth, prep's and the coordinator's rewinds, offsite depth delay
and markers, the zAPP follower's rebuild, a website banner and an end-to-end harness; automatic rewinds stay off. The
verifier refuses trailing bytes, unknown fact fields and keys, and no longer aborts on malformed receipts. The Windows
app names a stale prover or client and fixes it, and updates itself from a PGP-verified release. RunPod callers move to
REST v2. The host decodes outside receipts strictly too; the Windows app picks the segment size from the card and shows
live GPU, CPU and RAM. PR CI skips the soundness pass when a PR cannot affect it; Actions are pinned to shas. Each
zyncAPP has its own WASM module; the website must ship the core and `zapp-headers` together. Notes: [`docs/RELEASE_NOTES_v0.27.0.md`](docs/RELEASE_NOTES_v0.27.0.md).

## v0.26.1 — 2026-11-17 — host, app and coordinator release; image unchanged (`46666b6f`)
The Windows app proves on more machines: a **CPU prover** ships in the installer (`hazync-host-x86_64-windows-cpu.zip`,
14 release assets; mainnet block 1 in 1,433 s on a 4-vCPU Windows runner), and **Pascal cards** (GTX 1050 Ti: block 1 in
197.7 s, verified) prove behind an opt-in, after the GPU code's system-scope atomics became device scope (#739, #727). The
installer ships the Visual C++ runtime beside the GPU prover; one worker per card, pinned by UUID; scheduled proving
(#725, #737); a stopped worker hands its block back (#753). Coordinator: release by claim (#753), the genesis spine
bootstraps on a fresh board (#752), the per-IP key cap applies (#738), the sponsor bot rides out a read-only hiccup
(#746). The WASM verifier refuses a frame length that would wrap (#735; wasm `996f1ed6`), built reproducibly in a
published, digest-pinned image (#751, #755). Notes: [`docs/RELEASE_NOTES_v0.26.1.md`](docs/RELEASE_NOTES_v0.26.1.md).

## v0.26.0 — 2026-11-16 — re-baseline `8888d59c` → `46666b6f` (the board proves again from genesis)
A new image whose block leaves commit each block's **undo data** (#729): per input of every non-coinbase transaction,
SHA-256 of the spent coin's (height, coinbase flag, amount, script), and per block SHA-256 of those, in a new `0x05`
block leaf ([`docs/libzync/UNDO.md`](docs/libzync/UNDO.md)); measured +0.35% to +2.46% of a block's executed cycles on
11 real mainnet blocks. `ChainState` and the genesis anchors are unchanged. Mainnet `46666b6f` and signet `01a80f17` start
their chains at genesis (empty lineages) and the board resets; the header-chain zyncAPP `2db34e12` is unchanged. No
consensus-rule change; same RISC Zero 3.1.0. Also built and tested, not used by this release: the **handover**, so a
later image can continue a chain without re-proving it, including across a RISC Zero upgrade by checking the previous
version's spine with a vendored copy of its recursion circuit (its fast form cannot be proved because of a RISC Zero
3.1.0 Poseidon2 bug, risc0#3427; with software hashing a cross-version handover was proved on a GPU in 280 s). Only
upgrades that are not soundness fixes may be handed over ([`docs/HANDOVER.md`](docs/HANDOVER.md)). The verifier keeps
`8888d59c` and checks a receipt by it as that image. The sponsor bot skips a release still being signed instead of
latching off (#728). The verifier's minimum chain work is Bitcoin Core v32.1's. The host derives the BIP30-tracked
coin flag as the guest does (#736): the previous host left it unset from block 147,396, so prep restarts from genesis.
Notes: [`docs/RELEASE_NOTES_v0.26.0.md`](docs/RELEASE_NOTES_v0.26.0.md).
<https://github.com/hazync/hazync/releases/tag/v0.26.0>

## v0.25.0 — 2026-11-14
Hazync v2 with **a Windows installer**: `hazync-setup-x86_64-windows.exe`, built and signed with the release, so
a release now has 13 assets. **The images are unchanged** (mainnet `8888d59c`, signet `d4210dae`, headers `2db34e12`),
so proofs made under v0.24.0 stay valid and the board does not restart. It also has release-integrity hardening,
verifier and prep fixes, board fixes, the board server's post-switch fixes, and quinn-udp 0.5.16
(RUSTSEC-2026-0538).
Notes: [`docs/RELEASE_NOTES_v0.25.0.md`](docs/RELEASE_NOTES_v0.25.0.md).
<https://github.com/hazync/hazync/releases/tag/v0.25.0>

## v0.24.0 — 2026-11-12 — re-baseline `863c9ce3` → `8888d59c`
Hazync v2 (the libzync engine) on **RISC Zero 3.1.0**, which fixes soundness bugs in the zkVM's proof system. No
guest source changed; every image id moved because the guest links risc0's new crates: mainnet `8888d59c`, signet
`d4210dae`, and the header-chain zyncAPP `2db34e12`, which proved the whole header chain (genesis to 975,278) in one
proof in 59.4 min on one RTX PRO 6000. Verifiers built on 3.1.0 refuse every 3.0.x receipt, so v0.23.0's proofs must
be re-made; `run-workers.sh` loops started on v0.23.0 must be restarted. The board starts again from genesis under
`8888d59c`. Same asset names as v0.23.0.
Notes: [`docs/RELEASE_NOTES_v0.24.0.md`](docs/RELEASE_NOTES_v0.24.0.md).
<https://github.com/hazync/hazync/releases/tag/v0.24.0>

## v0.23.0 — 2026-11-11 — re-baseline `37987b85` → `863c9ce3` — **withdrawn**
⚠ **Withdrawn, do not deploy: use v0.24.0.** It was built on RISC Zero 3.0.5, whose soundness bugs 3.1.0 fixes.
The first release of Hazync v2, the libzync engine, replacing Hazync v1's per-signature CORE guest: a block is proved
as independent pieces that join into one proof, signatures are checked in batches, and the verifier gains a third
answer (exit `2`, DEMO: valid from genesis, not yet at minimum chain work). Adds the native Windows CUDA host
(`hazync-host-x86_64-windows-cuda.zip`). Its verifier refuses Hazync v1 proofs; v0.22.1 still verifies them.
Notes: [`docs/RELEASE_NOTES_v0.23.0.md`](docs/RELEASE_NOTES_v0.23.0.md).
<https://github.com/hazync/hazync/releases/tag/v0.23.0>

## v0.22.1 — 2026-09-29
The aggregate's `TOTAL` double-counted execution, so tip-block fleet sizing was wrong by roughly three times; it is
now one whole-block timer. `[rtt]` names the card that sent a join; `/api/state` no longer ships the full
verified-range list by default. The last Hazync v1 release, and the one that still verifies v1 proofs. Not a
re-baseline. <https://github.com/hazync/hazync/releases/tag/v0.22.1>

## v0.22.0 — 2026-09-27
Hazync can be paid: block sponsorship (on-chain or Lightning, proved by a bot that rents a card) and donations are
live. The bridge follows the chain head (`FINALITY` defaults to 0) with reorg detection; the tip aggregate is chosen
by its measured link. Not a re-baseline. <https://github.com/hazync/hazync/releases/tag/v0.22.0>

## v0.21.7 — 2026-09-19
A board block across many cards, and the height cap comes off. `seg-serve` serves a mode-6 bridge range so a
board block gets N cards and still emits the `KIND_RANGE` receipt the coordinator accepts (#361, #364), and
`hazync run --distributed` drives the whole thing from one command (#408); `seg-connect` reconnects after a
dropped link instead of exiting (#402); the shell says plainly that a loopback bind means remote workers cannot
attach (#401); the bridge's height cap is removed and free space is watched hourly (#398, #399), though the
bridge still stops short of the tip on current hardware (#350); any bundle in
the gap can be rebuilt on demand from a checkpoint rung (#374, #377, #378, #383); sponsorship payments run
through BTCPay (#371, #372); key rotation is off unless `ROTATE_ENABLED=1` (#311, #348); offsite mirroring
handles files over 5 GB and stops paging on a throttled listing (#390, #393, #403). Not a re-baseline.
<https://github.com/hazync/hazync/releases/tag/v0.21.7>

## v0.21.6 — 2026-09-15
Workers move to api.hazync.org, and folders stop colliding. The worker's default coordinator is
`https://api.hazync.org` (#332); folders get 32 candidates and 60 s fold claims for keys with proven work
(#334); a claim can no longer overwrite a just-proven block (#340); the worker no longer runs a prover from the
current directory (#337); the spine and sponsor keys are copied off the box, with a second copy of everything
in B2, and the chain is re-verified on a schedule (#331, #335, #336, #338). Not a re-baseline.
<https://github.com/hazync/hazync/releases/tag/v0.21.6>

## v0.21.5 — 2026-09-15
Claims that belong to their key, and workers that tell you when they stop. The worker signs its claims
(#323) and pushes to the prover's phone when it stops or cannot work (#326); the coordinator's claim grace,
per-key cap and re-take wait (#297, #319, #321) shipped live beforehand. Not a re-baseline.
<https://github.com/hazync/hazync/releases/tag/v0.21.5>

## v0.21.4 — 2026-09-13
A board that explains itself. Every change comes from block 39,413, which pinned the frontier for five hours
while the coordinator's only account was "a live worker is proving it". Host and coordinator only; not a
re-baseline. <https://github.com/hazync/hazync/releases/tag/v0.21.4>

## v0.21.3 — 2026-09-12
A board that frees itself — a frontier frozen for thirteen hours and a block no worker could prove — and
attribution for proving, folding and anchoring as three separate jobs. The CUDA host is rebuilt from this
release's source. Not a re-baseline. <https://github.com/hazync/hazync/releases/tag/v0.21.3>

## v0.21.2 — 2026-09-11
Reliability: workers that fail loudly (#261: a box with no usable GPU stops instead of claiming and
abandoning blocks), a spine that keeps up, an aggregate you can time. Not a re-baseline.
<https://github.com/hazync/hazync/releases/tag/v0.21.2>

## v0.21.1 — 2026-09-11
#119 fixed: a witness-generation bug in risc0's rv32im prover (`risc0-circuit-rv32im-sys` 4.0.3) made
receipts fail their own `verify()`. Not a re-baseline. <https://github.com/hazync/hazync/releases/tag/v0.21.1>

## v0.21.0 — 2026-09-07 — re-baseline `3867611d` → `37987b85`
Core becomes the guest that ships: the release binary proves with the CORE levers on. Every proof under the
previous id is invalid and the board reset. <https://github.com/hazync/hazync/releases/tag/v0.21.0>

## v0.20.0 — 2026-09-06 — re-baseline `1d6c3792` → `3867611d`
The coprocessor field backend, merged but not enabled: this release ships the stock guest, and the id moved
because guest source changed. <https://github.com/hazync/hazync/releases/tag/v0.20.0>

## v0.19.0 — 2026-08-25 — re-baseline `4722cec8` → `b62d2a60` → `1d6c3792`
Proving distributes end to end: the aggregate, not only segment proving, can be served to workers. Crosses
two baselines. <https://github.com/hazync/hazync/releases/tag/v0.19.0>

## v0.18.5 — 2026-08-08
Everything downloaded and run is signed (`run-workers.sh` and `server.py` join `SHA256SUMS.txt.asc`); the
coordinator half of federation. Not a re-baseline. <https://github.com/hazync/hazync/releases/tag/v0.18.5>

## v0.18.3 — 2026-08-07
Fixes from two audits, one following the published instructions as a stranger would; the contributor
quick-start now runs. Not a re-baseline. <https://github.com/hazync/hazync/releases/tag/v0.18.3>

## v0.18.2 — 2026-08-06
The OOM remedy message named the wrong cause (#97): two proves do not fit on one 46 GB card. Release tooling
fixed. Not a re-baseline. <https://github.com/hazync/hazync/releases/tag/v0.18.2>

## v0.18.1 — 2026-08-06
Bug fixes for failures that reported the wrong thing or nothing, including `hazync fold` never reporting why
it failed. Not a re-baseline. <https://github.com/hazync/hazync/releases/tag/v0.18.1>

## v0.18.0 — 2026-08-06
`host dump-snapshot`: the bridge's UTXO set at a proven height as a checkable artifact; verifier FFI and
release tooling changes. Not a re-baseline. <https://github.com/hazync/hazync/releases/tag/v0.18.0>

## v0.17.0 — 2026-08-04 — re-baseline `b161735a` → `4722cec8`
Audit #5 guest guards: two bounds checks and an integer accumulator. No consensus rule changed.
<https://github.com/hazync/hazync/releases/tag/v0.17.0>

## v0.16.0 — 2026-08-04 — re-baseline `dfc9eeda` → `b161735a`
The guest id no longer depends on the checkout path (#88). No consensus logic moved.
<https://github.com/hazync/hazync/releases/tag/v0.16.0>

## v0.15.0 — 2026-08-03 — re-baseline `71790584` → `dfc9eeda`
BIP30 closed by a coinbase-only SMT (#54): proven, not argued.
<https://github.com/hazync/hazync/releases/tag/v0.15.0>

## v0.14.0 — 2026-08-02 — re-baseline `be5e0528` → `71790584`
Two findings from the first external reviews, batched into one re-baseline.
<https://github.com/hazync/hazync/releases/tag/v0.14.0>

## v0.13.5 — 2026-08-02
External-review response: the release tag was interpolated into `run:` blocks of the job holding the signing
key, and is no longer. Host only. <https://github.com/hazync/hazync/releases/tag/v0.13.5>

## v0.13.4 — 2026-08-01
The documented from-source reproduce build works. Binaries byte-identical to v0.13.3.
<https://github.com/hazync/hazync/releases/tag/v0.13.4>

## v0.13.3 — 2026-08-01
Claims survive long proves (#52); bounded, visible provers. Only `hazync-worker` changes.
<https://github.com/hazync/hazync/releases/tag/v0.13.3>

## v0.13.2 — 2026-08-01
Folding builds a tree: it had been offering any adjacent pair (581 folds for 96 blocks). Mainly a coordinator
fix. <https://github.com/hazync/hazync/releases/tag/v0.13.2>

## v0.13.1 — 2026-08-01
A missing coordinator endpoint no longer reads as a rejected proof. Only `hazync-worker` changes.
<https://github.com/hazync/hazync/releases/tag/v0.13.1>

## v0.13.0 — 2026-07-31
Compute that accumulates: an incremental genesis-anchored spine (`host extend-spine`) and folding as a task.
<https://github.com/hazync/hazync/releases/tag/v0.13.0>

## v0.12.2 — 2026-07-31
The CPU prover proves: v0.12.1's CPU host was built without risc0's `prove` feature.
<https://github.com/hazync/hazync/releases/tag/v0.12.2>

## v0.12.1 — 2026-07-31
Work is claimed again, one block at a time. <https://github.com/hazync/hazync/releases/tag/v0.12.1>

## v0.12.0 — 2026-07-31 — re-baseline `3f52baff` → `85dc0b56` → `be5e0528`
Accumulator leaf/interior domain separation, then `ruint` 1.19.0 → 1.20.0 (RUSTSEC-2026-0220). The board
restarted from genesis. <https://github.com/hazync/hazync/releases/tag/v0.12.0>

## v0.11.0 — 2026-07-29
A proof you can check and a node that can act on it: the 1.6 MB standalone verifier (`verifier/`). Guest
unchanged. <https://github.com/hazync/hazync/releases/tag/v0.11.0>

## v0.10.0 — 2026-07-27 — re-baseline `68819a54` → `3f52baff`
`ECMULT_WINDOW_SIZE` 15 → 19 and backend-aware segment po2. Speed only.
<https://github.com/hazync/hazync/releases/tag/v0.10.0>

## v0.9.1 — 2026-07-26
Host-only fix for v0.9.0's bundle JSON round-trip bug, plus proof-party hardening.
<https://github.com/hazync/hazync/releases/tag/v0.9.1>

## v0.9.0 — 2026-07-26 — re-baseline `7a8b29e0` → `68819a54`
Witness byte-packing and per-transaction dedup: ~40% fewer guest cycles on big blocks, 37× smaller witnesses.
<https://github.com/hazync/hazync/releases/tag/v0.9.0>

## v0.8.0 — 2026-07-26 — re-baseline to `7a8b29e0`
The difficulty retarget runs Core's own `pow.cpp`, and every consensus constant comes from `chainparams.cpp`.
<https://github.com/hazync/hazync/releases/tag/v0.8.0>

## v0.7.2 — 2026-07-25
Host fix: in-block spend detection keyed on the coin leaf, not its txid.
<https://github.com/hazync/hazync/releases/tag/v0.7.2>

## v0.7.1 — 2026-07-24
BIP30 bridge handling: the overwrite witness for blocks 91842 and 91880. Host only.
<https://github.com/hazync/hazync/releases/tag/v0.7.1>

## v0.7.0 — 2026-07-24 — re-baseline `601d7ca2` → `36a0415d`
P2SH sigop over-count fix (reject-valid only) and a corrected CUDA binary.
<https://github.com/hazync/hazync/releases/tag/v0.7.0>

## v0.6.2 — 2026-07-24
Prover reliability: a host-side retry for risc0 4.0.5's segment-boundary preflight panic.
<https://github.com/hazync/hazync/releases/tag/v0.6.2>

## v0.6.1 — 2026-07-23
The archive-node bridge: one resident Utreexo forest and a ready-made witness per block, removing the
quadratic replay. <https://github.com/hazync/hazync/releases/tag/v0.6.1>

## v0.6.0 — 2026-07-22 — re-baseline `c029cee4` → `601d7ca2`
Round-8 audit: anchor-bound chain proofs and a gated witness commitment.
<https://github.com/hazync/hazync/releases/tag/v0.6.0>

## v0.5.2 — 2026-07-19
Docs currency and diagnostic completeness. Guest unchanged. <https://github.com/hazync/hazync/releases/tag/v0.5.2>

## v0.5.1 — 2026-07-19
Pre-release hardening: `verify-any` tells a forged proof from a guest-id mismatch. Guest unchanged.
<https://github.com/hazync/hazync/releases/tag/v0.5.1>

## v0.5.0 — 2026-07-19 — re-baseline `d1fc4065` → `c029cee4`
Minimal pure-Core guest: the dormant k256 experiment and an unreachable legacy mode removed.
<https://github.com/hazync/hazync/releases/tag/v0.5.0>

## v0.4.0 — 2026-07-18
Reproducible guest image id (`d1fc4065`): the guest is built at fixed paths in a hermetic container.
<https://github.com/hazync/hazync/releases/tag/v0.4.0>

## v0.3.0 — 2026-07-17
Round-6/7 hardening, including the coordinator height-splice fix (H9).
<https://github.com/hazync/hazync/releases/tag/v0.3.0>

## v0.2.0 — 2026-07-17
The Proof Party: the public coordinator and the `coordinator/hazync` contributor CLI.
<https://github.com/hazync/hazync/releases/tag/v0.2.0>

## v0.1.0 — 2026-07-16 (pre-release)
Research preview. <https://github.com/hazync/hazync/releases/tag/v0.1.0>
