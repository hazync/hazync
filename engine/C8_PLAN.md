# C8: the RISC Zero prover out of the build (survey and plan, 28.11.2026)

engine/CUTOVER.md row C8. The user cleared the cutover on 27.11.2026. The board (3.2, 855a8d7a) and the tip and fold
tools (3.1, f5207731) drive the engine. This file is the survey, made before anything was removed, and the order of
the work. The frozen RISC Zero chain is not this branch's concern: its proofs stay checkable with the verifiers v0.27.1
released (ROADMAP 6.4).

## Survey: where RISC Zero is still built or used

Counted on engine/openvm at f5207731 (`/usr/bin/grep -c`).

| where | what | lines / refs | used by the engine path? |
|---|---|---|---|
| prover/Cargo.toml | the workspace: host, methods, zyncapps/methods, zyncapps/host; [patch] of six vendored crates (risc0-zkvm, risc0-circuit-rv32im-sys, -keccak, -keccak-sys, risc0-build-kernel, risc0-groth16-sys) and sppark | | the workspace builds the engine's driver (prover/host) |
| prover/methods (Cargo.toml, build.rs, src/lib.rs) | risc0-build of prover/methods/guest: METHOD_ELF, METHOD_ID, and `profile.rs` (LIBZYNC, NETWORK, COINLOG, TRIE, UTXOHASH, TXLOG, TEST_LINEAGE, LIBZYNC_ASSUMEVALID) | | YES: the profile constants (`methods::NETWORK` 20, `COINLOG` 18, `TRIE` 15, `TEST_LINEAGE` 4, ...) and `METHOD_ID` (76 refs: the default self_id, prep's lineage checks, `method-id`) |
| prover/host (14,325 lines) | risc0-zkvm 3.1.0 `prove` (+ `cuda`), risc0-binfmt, risc0-zkp: execution, proving, receipts, segments, the RISC Zero handover | Receipt 108, METHOD_ID 76, ExecutorEnv 43, ReceiptClaim 30, METHOD_ELF 27; by file: lz.rs 153, seg.rs 94, main.rs 65, lz_coord.rs 27, verify.rs 24, bench.rs 17, sink.rs 11, chunks.rs 10, prep.rs 8, trie.rs 7, engine_backend.rs 7 | the engine path is chosen per run by HAZYNC_ENGINE and interleaved with the RISC Zero path (lz.rs `lz_prove_range_cmd` l.1197-1780: `eng` branches; `lz_join_cmd`; `engine_export` executes the chunks on RISC Zero for their journals and cycles) |
| prover/host commands that are RISC Zero only | seg-* (seg.rs, 2,968 lines: the segment-distributed prover), segment-size, segment-mem, receipt-digest, exec-time, chunk-profile, agg-chunks, agg-exec-fake, prove-chunk, exec-chunk, journal-sha, signet-check-test, libzync-snark-wrap (Groth16), xver-selftest, xver-encode, libzync-handover (the RISC Zero cross-version handover), libzync-hints (hints by RISC Zero collect runs), core-vectors / core-vectors-export (bench.rs) | | no; but core-vectors and the regtest rig are CONSENSUS EVIDENCE (Core's 22,666 vectors, the 96-case rig): they must be ported to the engine before their RISC Zero runners go (engine/results/core_vectors used `engine-export` streams) |
| prover/zyncapps/methods (Cargo.toml, build.rs, src/lib.rs, guest/, hashbench/, triebench/) | risc0-build of the zAPP guests: ZYNCAPP_*_ELF / _ID | | no: engine/zapps/assemble_guest.sh reads each zAPP's sources and its Cargo.toml's [dependencies] only (keep those) |
| prover/zyncapps/host (3,277 lines; main.rs 75 refs) | ExecutorEnv / default_prover / receipts beside each `--stream` path | | the `--stream` paths (hints-prove, utreexo-prove, utreexo-tip-prove, zeroconf) are the engine's input writers |
| prover/methods/guest, prover/zyncapps/methods/<zAPP> | guest SOURCES | | YES: assembled for the engine (engine/guest/assemble.sh copies the whole guest dir, then replaces Cargo.toml / build.rs and deletes Cargo.lock) |
| vendor/risc0-*, vendor/sppark | the six patched crates | | only through the prover workspace's risc0 graph |
| history/verifier, verifier-ffi, verifier-wasm, rangestate | the first (CORE) design's verifiers, a record (history/README.md: not built, tested or run by CI); risc0-zkvm from crates.io | | no; only comments point at them |
| experimental/libzync-bench/* (host, methods, xver, statement, liveness-anon, deposit tools, ...) | RISC Zero bench crates and their scripts, the measurements' provenance | | no; records (own workspaces, crates.io risc0) |
| engine/journal/compat | the C1 check against risc0-zkvm 3.1.0 | | a one-off check, kept as the record of the byte-identity claim |
| accumulator, zapps/assume, zapps/utreexo (Cargo.toml mentions) | comments / dev notes | | check each: no risc0 dependency in their graphs since C4 (cargo tree) |
| reproduce/: libzync.Dockerfile, libzync-ids.sh, LIBZYNC_IDS, METHOD_ID, GUEST_ELF_SHA256, LINEAGE.tsv, pin-libzync-ids.py, Dockerfile | the RISC Zero images' reproducible build and pins | | no (engine: engine.Dockerfile, engine-ids.sh, engine-records) |
| CI: windows-prove.yml | builds host.exe WITH the RISC Zero guest embedded, checks it against LIBZYNC_IDS, proves block 1 | | the Windows CPU product host (release asset hazync-host-x86_64-windows-cpu.zip) comes from it today |
| CI: windows-installer.yml l.281-283, release-sign.yml l.103-120 | read LIBZYNC_IDS / METHOD_ID | | partly (the engine paths were added 28.11 beside them) |
| CI: adversarial.yml l.153 | reads LIBZYNC_IDS | | check |
| CI: cuda-arch-audit.yml, cuda-probe.yml | RISC Zero CUDA diagnostics | | no |
| prover/host/tests/data/risc0_vectors | RISC Zero receipts for the host's receipt tests | | no |
| THIRD_PARTY_NOTICES.md | RISC Zero entries | | while anything above builds on it |

## What goes, what stays

Goes: every RISC Zero execution / proving / receipt path in prover/host and prover/zyncapps/host; prover/methods'
risc0-build (the profile constants move to a build script with no zkVM in it, so they cannot drift from the engine
guest's: they are the same env vars and the same `libzync/src/profile.rs`); prover/zyncapps/methods; vendor/risc0-* and
vendor/sppark; the RISC Zero-only commands; history/verifier, verifier-ffi, verifier-wasm (and rangestate if only they use
it); reproduce's RISC Zero pins and Dockerfiles; the RISC Zero CI (windows-prove.yml's guest embed, cuda-arch-audit,
cuda-probe); the risc0_vectors tests; THIRD_PARTY_NOTICES' RISC Zero entries.

Stays: the guest sources (the engine assembles them); each zAPP guest's Cargo.toml (assemble_guest.sh reads its
[dependencies]); prover/host as the engine's driver (prep, engine-export, lz_prove_range on the engine, the board's
commands prove-range-bridge / fold-range / verify-any / method-id / seg-po2, reorg, rewind, reforest, bridge, the coin log
store, history); the zAPP hosts' `--stream` writers; experimental/ (records); engine/journal/compat (the record of C1).

## Order (each a commit with every suite passing)

1. **Serde without RISC Zero.** prover/host and prover/zyncapps/host encode and decode the guests' words with
   hazync-journal (byte-identical to risc0-zkvm 3.1.0's, engine/journal/compat), not `risc0_zkvm::serde`. Checked: the
   same bytes from both on every type the hosts write, while RISC Zero is still there to compare against.
2. **The zAPP host engine only.** prover/zyncapps/host keeps its `--stream` writers and its non-proving tools; the
   ExecutorEnv / prove / receipt paths, `id`, hashbench, triebench and headers-exec / headers-prove (the engine's header
   input is engine/zapps/headers' hdrtool.py) go; prover/zyncapps/methods goes. Checked: every `--stream` file
   byte-identical to the RISC Zero-era host's on the repo's fixtures.
3. **history/verifier\*.** Deleted with their comments' pointers updated (history/README.md).
4. **prover/host engine only** (the large one, several commits):
   a. the profile constants from a zkVM-free build script (`methods` becomes a profile crate: no guest build);
   b. `METHOD_ID` replaced: the host's image id is the engine's, from its key dir or verifying key
      (engine_backend::image_id_words / engine_image_words, as `method-id` already prints); prep's default self_id and
      `leaf_has_undo(&METHOD_ID, ...)` take that id (prep states are untrusted starting points; the engine path already
      overwrites self_id: lz.rs l.162-170);
   c. `engine-export` without RISC Zero: the chunk journals and the aggregate's inputs from `hzengine execute` (the
      engine's own chunk journals are identical to RISC Zero's: results/node_format2), cycles replaced by the engine's
      cost (the scheduler's ranking);
   d. the RISC Zero-only commands deleted (list above), after the core-vectors and regtest-rig runners are on the
      engine (they are consensus evidence and must not be lost);
   e. lz_prove_range / lz_join / hints: the RISC Zero branches deleted, the engine path made unconditional
      (HAZYNC_ENGINE required);
   f. risc0-zkvm, risc0-binfmt, risc0-zkp and the vendored crates out of the workspace.
   Checked at each step: the engine images' ids unchanged (the guest sources are not touched); `engine-export` streams
   byte-identical to before on the repo's block fixtures; the host's unit tests; the board dry run's commands on the
   box (prove-range-bridge, fold-range, verify-any, method-id) on blocks 1..8 as results/board_dryrun.
5. **CI and reproduce.** windows-prove.yml builds the CPU product host with no guest (the Windows driver), the RISC Zero
   pins and Dockerfiles go, release-sign / windows-installer / adversarial drop their LIBZYNC_IDS reads.
6. **Notices and docs.** THIRD_PARTY_NOTICES, CUTOVER.md C8 and its log.

## Decisions this needs (before step 4)

- Step 4d deletes the RISC Zero runners of two pieces of consensus evidence (Core's vectors and the regtest rig). Their
  engine ports come first: results/core_vectors already ran Core's 22,666 vectors on the engine image; the regtest
  rig's engine run is queued (ROADMAP: "the regtest harness re-proved on the engine").
- The Windows CPU product host (release asset) is built today by windows-prove.yml with the RISC Zero guest inside;
  after step 4 it is a plain Rust build, and its engine path on Windows is untested until the Xesktop session (2.9).

## Status

**Step 1 done (28.11.2026, bd10e3cd):** both hosts encode with hazync-journal. prover/host's test `sink::serde_identity`
writes the anchor state, the witness and three chunk splits of five real blocks (130,000, 140,000, 741,000, 962,000,
965,500) through hazync-journal and through risc0_zkvm::serde: byte-identical. Host suite 109 passed, 1 ignored.

**Step 2 done (28.11.2026):** prover/zyncapps/host writes engine streams only, and prover/zyncapps/methods (risc0-build,
the coin guest, hashbench, triebench) is gone; the zAPP guest directories (headers, hints, utreexo, utreexo-tip,
zeroconf) stay. Gone from the zAPP host: `id`, headers-exec, headers-prove, bench-hash, bench-trie, verify-zeroconf,
prove-coin, inspect-coin, verify-coin, hints-verify (a stub), and every RISC Zero prove / execute / receipt path; each
`*-prove` needs `--stream`; a core statement is an engine `.journal` or a state JSON. risc0-zkvm and bincode are out of
its graph. Checked: the RISC Zero-era host (the same source with RISC0_SKIP_BUILD=1, before the change) and the new one
write byte-identical streams for hints-prove at 200 and 150, HINTS_TAMPER=lineage and core_id, utreexo-prove at 200
and 100, UTREEXO_TAMPER=lineage, utreexo-tip-prove 101..200 (native and forest sources), prove-zeroconf (the regtest
fixture, record 0, 12,700 bytes), and the same core-info line (mainnet 1..200 blocks, the engine chain's state_200.json,
its utreexo base journal at 100). The engine journal of block 200 as the core input gives the same hints stream as the
state JSON. The binary is byte-identical before and after removing the methods crate from the workspace.

Left by step 2, RISC Zero harnesses that drive the removed execute / prove paths (run by hand, or by the RISC Zero CI
jobs below), to port to `--stream` + `hzengine execute` or delete with step 4d / 5:
scripts/libzync/hints_test.sh, scripts/libzync/hints_verify_test.sh, zapps/utreexo/tip-exec-tests.sh,
zapps/utreexo/tip-source-tests.sh, coordinator/deploy/utreexo (the follower, its check and tests) and
coordinator/deploy/headers/test/test_follow.sh (the RISC Zero followers: 3.4 rebuilds them on the engine),
reproduce/libzync-ids.sh (`zyncapp id`), and adversarial.yml's RISC Zero jobs (reproducible-image-id, libzync-hosts,
libzync-chain, libzync-blocks, libzync-vectors, libzync-rig, libzync-signet; they run on main and pull requests, not on
pushes to engine/openvm).

**Step 3 done (28.11.2026):** history/verifier, verifier-ffi and verifier-wasm deleted (the CORE design's verifiers, a
record that built on risc0-zkvm; nothing built, tested or ran them: history/README.md; v0.22.1 released them).
history/rangestate stays (no zkVM dependency; accumulator's comment points at it). Comments elsewhere that say "as
history/verifier-wasm/build.sh did" are left: they describe where a method came from.

**Step 4 done (28.11.2026, branch c8-step4: 4a dc5b2114, 4b-4e 089456a3, 4f fbd1f312; a Windows fix 969e90ee):**
prover/host is the engine's driver only. 4a: `methods` is a profile crate (no risc0-build, no METHOD_ELF / METHOD_ID).
4b: where a stream names this host's image (bytes 4..36 of an aggregate, a join, a trie combine) it is
engine_backend::image_id() (the board key's image, else the keys dir's image.json), never a constant; prep states and
the era rules take own_image() (that engine image, or none: zero, when no engine is set up; prep never runs the guest
and every reader re-stamps a prep state); build_full's demonstration anchor names no image (self_id zero, as genesis's;
a base step does not check the anchor's self_id). 4c: engine-export the engine path only (method_id = the engine image).
4d: deleted agg-exec-fake, journal-sha, libzync-snark-wrap, prove-chunk, segment-size, receipt-digest, seg-* (seg.rs,
2,968 lines), segment-mem, exec-time, chunk-profile, agg-chunks, core-vectors-export, xver-selftest, xver-encode,
libzync-handover, the #119 segment retry and the RISC0_PROVER / GPU-OOM hooks; ported to the engine instead: exec-chunk,
test-locks, test-merkle, signet-check-test; core-vectors is 818d978b's engine path only. 4e: libzync-prove-range, -join,
-hints, -verify and cl_synth_around engine only (HAZYNC_HANDOVER_RECEIPT and HAZYNC_RESUME refused by name); method-id
without an engine image exits 1, seg-po2 prints `engine`, verify-any without the board key refuses as a configuration
error. 4f: the workspace's [patch] and vendor/ (six risc0 crates and sppark) deleted; `cargo tree --workspace -e all`
has no risc0, sppark or bonsai crate; Cargo.lock 323 packages fewer, none changed version. Host tests 63 passed, 1
ignored (was 109 + 1: the seg.rs wire tests, the RISC Zero receipt-decoder tests, the risc0 serde identity test and
first_results' test went with their code; the identity test's five real blocks are pinned by SHA-256 instead,
sink::pinned_streams). No guest input changed (prover/methods/guest, libzync, coinbase-smt, engine/guest, engine/zapps,
patches: empty diff against engine/openvm), so no engine image id can move.

**Checked on hazync-coord (28.11.2026, engine/results/c8_step4_box, /root/c8s4, 4 cores):** the base host
(engine/openvm 7620ec78, RISC0_SKIP_BUILD=1 as the board dry run builds it; 2,594 s to build) against the new one
(c8-step4), one hzengine, image keys-ch (c7fe0eb8, the dry run's core image). engine-export of the repo's five real
blocks (130,000, 140,000, 741,000, 962,000 4 chunks, 965,500 5 chunks; new host at 199f4fde, with the cl_synth fix
below): every file byte-identical except agg.in, agg_collect.in and method_id, which differ only in the image id at
bytes 4..36 (base zero, new the engine image c7fe0eb8); 143 to 364 s a block. The board dry run's commands (new host
at b2dda1ea) on mainnet 1..8: prep 1..8 with leaf bundles, all 8 states and 8 bundles byte-identical; genesis tip
852c5c7e, method-id (board key and keys dir) c7fe0eb8, seg-po2 `engine` from both; prove-range-bridge 1 and 2 and
fold-range 1+2 from both hosts: the three journals IDENTICAL base vs new (fold JOURNAL_SHA256 676d6ea3...; leaves
722 / 745 s, fold 471 s on 4 cores); verify-any --check-end: RANGE-OK ... end=board for both leaves and the fold, the
same lines from both hosts; a journal byte and a proof byte refused as "forged, tampered or corrupt", block 2 as range 1
refused as not anchored, no board key a configuration error.

**cl_synth (199f4fde; engine/results/attack_export_stall, 83160e51):** the modelled coin log of engine-export now holds
at least twice the block's spends and places each by union-find "next free" (the positions linear probing gave, near-
linear): a block spending more earlier coins than the counts model (mem_k1140: 859 positions, 24,374 spends) looped
forever. Test cl_synth_tests: 5,000 spends against a 511-coin model finishes; without the fix no result in 60 s. The
five real blocks' exports above (run with the fix) are byte-identical to the base host's.

**Step 5 (part) done (24f7dd66):** windows-prove.yml builds the Windows driver host (CPU, MSVC, static CRT, no guest)
and checks it on Windows with no engine: imports, genesis tip, method-id's refusal and the board key's image, prep
1..200 then verify-any --check-end of the engine chain's proof of 1..200. Run 46156577125 (28.11.2026, on 24f7dd66):
the build, the import check, the genesis tip (852c5c7e...), method-id (refusal; c7fe0eb8... with the key) passed; prep
then panicked on Windows: fsync through a read-only handle ("Access is denied", a defect from before C8). Fixed in
969e90ee (a writable handle, prep.rs and reorg.rs), not re-run on Windows (one CI run allowed). cuda-arch-audit.yml
deleted (it audited the CUDA host artifact); cuda-probe.yml kept (no RISC Zero code in it). The accumulator-tests steps
of the deleted files went (test-prebuilt-guest.sh, check_seg_guards.sh, test_nvcc_flags.py, test_kernel_host_flags.py,
test-build-rerun.sh; b2dda1ea: no_proving_under_the_lock.py, test_guest_pin.py, the risc0_vectors data); check-guest-
inputs.sh lost its methods/build.rs check; ci_changes.py's selftest probes engine/guest/Cargo.toml.in (it failed since
before C8 on reproduce/METHOD_ID); test_proof_names.py takes a host with no default output name (cd96cf8a).
Local CI (engine/results/ci_local/runci.py, detached tree of fbd1f312, 450 steps of changes, dependency-audit,
libzync-tests, engine-tests, accumulator-tests, utreexo-follower, zapps): every failure but three was one of the
deleted code's checks, removed since (re-run each by hand on the head: pass). The three: libzync-tests[9] (the release
gate feeds RISC Zero receipts to the engine verifier: RISC Zero-shaped since before C8, ci_local/RESULTS.md),
accumulator-tests[62] (no xvfb here), accumulator-tests[182] test_worker_release.py's Ctrl-C case (passed twice when
re-run alone: a flake, no file of it changed).

**Step 5 NOT done (stopped: they need engine ports, a decision each):**
- adversarial.yml's heavy jobs (reproducible-image-id, libzync-hosts, -chain, -blocks, -vectors, -rig, -signet,
  soundness-suite) build reproduce/libzync.Dockerfile, which needs methods' risc0-build: they cannot run since step 4.
  Their drivers (scripts/libzync/ci/*.sh, negatives.py, experimental/libzync-bench/{leaf,join,prep,coord,handover,
  core_rules}) drive RISC Zero receipts and RISC0_DEV_MODE. Deleting them without engine ports would lose the
  consensus evidence they run (chain 1..200 vs the reference implementations, the join tree and its negatives, Core's
  vectors under forged hints, the rig against Core 28.0, signet from genesis, the reorg tests). Each needs its engine
  form (hzengine in the job, a metering image for HAZYNC_ENGINE_DEV=1, the CPU budget measured) first.
- reproduce/'s RISC Zero pins (METHOD_ID, LIBZYNC_IDS, GUEST_ELF_SHA256, LINEAGE.tsv, libzync.Dockerfile, Dockerfile,
  libzync-ids.sh, pin-libzync-ids.py): about 45 scripts read them (release.sh, windows-host.sh, check-dist.sh,
  check-versions.sh, check-release-verifiers.sh, the coordinator's check-spine.py, run-workers.sh, deploy/backup.sh,
  the heavy jobs). They go with the release tooling's engine steps (engine/RELEASE_TOOLING.md) and the ports above.
  release-sign.yml and windows-installer.yml read them from the TAG's tree (v0.27.1), so they keep working.
- Callers of deleted commands: done 28.11.2026, see "Callers of the deleted commands" below.

**Step 6 (part):** THIRD_PARTY_NOTICES (RISC Zero no longer built; the vendored crates' section a record; RISC Zero's
serde stays credited in engine/journal), prover/README.md.

**Callers of the deleted commands (28.11.2026).** Each ported to the engine or retired; what replaces it:
- coordinator/ RISC Zero tip pipeline (tip_smoke, tip_runner, tip_fleet, tip_driver, tip_controller, tip_harvest,
  tip_lifecycle, tip_run, tip_recruit, tip_board, tip_banks, tip_chain, tip_cost, tip_cpu, tip_dashboard,
  tip_economics, join_levels: seg-serve / seg-connect / prove-chunk fleets) and their 53 test files: retired, replaced
  by coordinator/tip_engine.py (one multi-GPU engine pod; its safeguards: lowest unproven block first, harvest before
  release, release by the run's prefix, signals as teardown, rented count not a floor, no price no run, the pinned
  check). Kept as shared helpers: tip_session.py (is_protected) and tip_stage.py (the ledger; its RISC Zero probe
  record removed), sponsor_bot.py, fold_rent.py. test_runpod_v2.py lost only its tip_smoke sections;
  test_undefined_names.py's control now unbinds tip_engine.log; test_worker_reorged.py lost its tip_board check.
- coordinator/hazync: `run --distributed` / `--workers=` (mode 6) refused before any claim (the engine proves a block
  on every GPU of one box, HAZYNC_ENGINE_GPUS); the spine's `libzync-handover` step at block H refused (the engine's
  handover is inside the guest, engine/HANDOVER.md). run-workers.sh MODE=distributed refused (--stop / --drain still
  run). Checked in test_worker_engine.py case 6; test_distributed_run.py retired.
- tools/milestone/ (the RISC Zero milestone fleet scripts), tools/live/mile3.sh and tipprep.sh: retired, replaced by
  tip_engine.py; test_shell_posture.py's milestone check went with them.
- scripts/gpu-benchmark.sh, scripts/gpu-stack-ab.sh (RISC Zero patch arms, prove-chunk / agg-chunks): retired; engine
  GPU measurements are `hzengine prove-block` runs (engine/scripts/pod/, engine/results/gpu_*).
- prover/build-release.sh: ported, builds the engine driver host (cpu; `cuda` refused: no CUDA backend since C8) in
  ubuntu:22.04 with prover/rust-toolchain.toml's rustc, no guest, no r0vm / Groth16; smoke = windows-prove.yml's checks
  on Linux (genesis tip, method-id, prep 1..200, verify-any --check-end of the engine200 proof, two forgeries refused).
- coordinator/verify-receipts.sh: ported, re-verifies a tip_engine run's range_<h>.bin with `verify-any` under the
  pinned key (receipt-digest gone; RISC Zero receipts are v0.27.1's verifier's).
- engine/scripts/negatives_engine.py: compares the engine with RISC Zero's RECORDED verdicts
  (results/negatives_962000: each chunk case's all_valid, the aggregate refusal line), no longer with itself. Not run
  here (needs hzengine keys).
- Left, each for its owner: scripts/libzync/ci/blocks.sh and negatives.py (agg-exec-fake; the heavy-job port, C8.5);
  scripts/zapp-regtest/execute.sh and gpu/pod/run.sh (HAZYNC_RESUME, refused by the host: the regtest harness's engine
  re-prove, queued); tools/win-gui (segment sizes; 2.9); engine/scripts/pod/run_multi.sh (prove-chunk / agg-chunks on
  the RELEASED v0.26.0 binary it downloads: still valid); coordinator/test_mode6_progress.py (the watchdog regex with a
  fake host, no real seg-serve); prover/host/src/lz.rs's coin-log message still suggests HAZYNC_RESUME=1, which the
  host refuses; docs (OPERATIONS.md, BUILD_AND_RELEASE.md, RUNBOOK.md, SWITCH.md, REORG.md, COORDINATOR.md, the
  benchmark-infographic skill): DOCS_SWEEP.md.

## C8.5: the heavy CI jobs on the engine (29.11.2026, branch c85-heavy)

adversarial.yml's eight heavy jobs keep their names (release-ci-gate.sh, ci_changes.py and branch protection name them)
and now run the engine. Measurements: engine/results/c85_heavy.

| job | runs now | was (RISC Zero) |
|---|---|---|
| reproducible-image-id | reproduce/engine-ids.sh in the pinned container for every image named in the new record reproduce/engine-ids.expected; the built lines must equal the recorded ones (no id in the workflow) | libzync.Dockerfile, reproduce/LIBZYNC_IDS |
| libzync-hosts | the release CPU hzengine (reproduce/hzengine-release.sh), the product host (prover/build-release.sh cpu, with its smoke test), regtest and signet hosts, the host unit tests, and engine-ids.sh (KEEP_KEYS, HZENGINE_BIN = that hzengine) for the core image (must be the record's core line) and three metering images (core-meter, core-regtest-meter, core-signet-meter: the core guest + bench-noverify); Core's vectors as guest cases | build-hosts.sh in the RISC Zero container |
| libzync-chain | chain.sh: mainnet 1..200 in the host's engine dev mode (HAZYNC_ENGINE_DEV=1, core-meter) vs coinlog_ref.py / block_forest_ref.py / undo_ref.py / the genesis anchor; leaf bundles (prep 1..200, leaves 198..200 from their bundles joined onto linear 197 == linear 200); a 16-leaf join tree and its four negatives (join/test_join.sh, ported to engine proofs); restamp and crash tests | the same on RISC0_DEV_MODE, plus coord_test.sh and the board handover rehearsal |
| libzync-blocks | blocks.sh: the ten edge blocks (hints, engine-export on the core image, the aggregate executed on core-meter), block 962,000's negatives against RISC Zero's recorded verdicts (engine/scripts/negatives_engine.py), the undo commitment and its control; the reorg tests (prep only, unchanged) | agg-exec-fake, negatives.py |
| libzync-vectors | vectors.sh: `host core-vectors` on the engine core image (818d978b), libsecp + honest + four forged-hint variants, 8 shards; every 4th case on a push or pull request, every case on the nightly schedule and a manual run | RISC Zero's executor |
| libzync-rig | rig.sh: rig.py against Core 28.0 in engine dev mode (core-regtest-meter), verdicts read by engine/scripts/rig_reclassify.py; 2 shards (RIG_SHARD, every other case each, the base chain in both); every case of a shard must run and AGREE | the rig + handover/run.sh (RISC Zero O -> N) |
| libzync-signet | signet.sh: signet 1..100 in engine dev mode (core-signet-meter) vs the references | RISC0_DEV_MODE on the published signet ELF |
| soundness-suite | the same gate; the BIP68 matrices through the engine core image (HAZYNC_ENGINE + _KEYS) | the published host's RISC Zero executor |

What made this fit a runner: hzengine's cost-metered execution (every `execute`) rebuilt the prover's VM instance on
each call (the SDK's app_prover: the proving key to the device, the program trace committed), ~25 s on 4 cores
whatever the guest did; engine/host/src/stream.rs now builds it once per process and reuses it (0.2 s an execute
after the first). Journals, cost and instruction counts identical to the SDK path on every execution compared
(c85_heavy). A process still loads its keys once (~80 s on hazync-coord's 4 cores).

Retired, each with its engine evidence elsewhere (not lost):
- scripts/libzync/ci/build-hosts.sh (the RISC Zero container's host build): the libzync-hosts steps above.
- scripts/libzync/ci/negatives.py (agg-exec-fake): engine/scripts/negatives_engine.py, the same edits, against RISC
  Zero's recorded verdicts (engine/results/negatives_962000).
- From CI, kept as records in experimental/libzync-bench: coord/coord_test.sh (verify-any's refusal of RISC Zero
  FakeReceipts; the engine board's refusals are engine/results/board_dryrun, real proofs), handover/board_rehearsal.sh
  and handover/run.sh (RISC Zero receipt handovers; the engine's handover is in-guest, engine/results/handover_step1..3),
  leaf/leaf_test.sh (its checks are chain.sh step 2 on engine proofs). Real proofs of any of these are a GPU gate's
  (engine/gpu-gate, the release GPU gate), not CI's.

Found on the way: reproduce/engine-ids.sh's handover-verifier build failed now and then ("cannot update the lock file
... --locked": 28.11.2026 on hazync-coord, twice on 29.11.2026 on the laptop, once alone). Cause: its guest's [patch]
tables named every OpenVM and stark-backend crate, and cargo records each unused one as [[patch.unused]] in an order that
changes from run to run (the effect hzengine-release.sh already avoids). engine/handover/assemble.sh now leaves out the
50 crates the pinned lock's graph never uses (engine/handover/unused-patches.txt); the pinned lock lost its
[[patch.unused]] entries and nothing else; the image is unchanged (7992e373 before review round 4's fixes, two container
builds after headers on the laptop; c7686741 after them).

Fixed on the way by the local run (engine/results/c85_heavy): blocks.sh and engine/scripts/negatives_engine.py ran
libzync-hints / engine-export without HAZYNC_ENGINE (required since step 4), and negatives_engine.py took an aggregate
that ended in an exit code (hzengine exits 0, EXECUTE_EXIT) as valid: it now needs EXECUTE_OK; prover/test_bip68_*.sh
read the verdict from the host's whole stdout, which on the engine starts with the engine's own line: they read the
LOCKS line. Not ported: blocks.sh's undo check on 962,000's aggregate log (the ten edge blocks keep the check, the
largest 5,569 inputs).

For the other branches: a guest change (r4-integration) moves ids: that merge must update reproduce/engine-ids.expected
from engine-ids.sh's output, or reproducible-image-id and libzync-hosts fail by design. No heavy step greps a reader
verdict (the `verdicts` merge, d819c8ff): the verdict-reading steps are libzync-tests' release gate (light).
