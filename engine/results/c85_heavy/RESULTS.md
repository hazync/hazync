# C8.5: the heavy CI jobs on the engine (29.11.2026)

engine/C8_PLAN.md "C8.5". hazync-coord, /root/c85, 4 cores (taskset 0-3, DOCKER_CPUS=4), load below 10; the laptop
(WSL2) for the image ids. Scripts here: setup.sh (the builds), m1.sh (the measurements), ci.sh (the local CI run).

## The builds (setup.sh, commit 1ff17489)

| what | result | time |
|---|---|---|
| reproduce/hzengine-release.sh, VARIANTS=cpu | built, lock 97f895f8 (the pinned one) | 410 s (warm cargo cache) |
| prover/build-release.sh cpu | built, its smoke test passed (genesis tip, method-id, prep 1..200, verify-any end=board, two forgeries refused) | 171 s |
| engine-ids.sh KEEP_KEYS=1 HZENGINE_BIN=(the release hzengine), IMAGES="core core-meter core-regtest-meter core-signet-meter" | keygen with the release hzengine gave the reference keys (sdk.pk f0155abe, agg.vk 15d415ec, openvm.toml 75b745db); core 755f5c5a (exe 0ee7ff3e, vmexe c0301de5: the recorded line, byte for byte); core-meter 1a7d9b08; core-regtest-meter 194cf134 (= the C8 agent's keys-rtm, built natively with its own hzengine, results/c8_export_compare s2.out); core-signet-meter 199487c3 | 698 s |

## The cached VM instance (engine/host/src/stream.rs; m1.sh, commit 2d4b23fc)

E0 = the release hzengine of 1ff17489 (the SDK's execute_metered_cost per call), E1 = the same with the cached
instance. Same host, same keys (core 755f5c5a), same inputs.

| run | E0 | E1 |
|---|---|---|
| test-locks (one process: key load + one execute) | 80 s | 83 s |
| core-vectors, 61 cases (every 377th), libsecp: 9 executes | 615 s (each execute ~25 s) | 100 s (each 0.2 s) |
| core-vectors, the same, forged hints (variant 0): 18 executes | 902 s | 107 s |
| verdicts | 61 agree (2 by a guest abort), 0 differ, both paths | the same lines |
| the 27 executions' journals; their cost, instruction count and journal sha256 lines | | 0 differ; identical |
| mainnet 1..10, dev mode (core-meter), libzync-prove-range | 1,219 s (~120 s a block) | 119 s; all 20 files (10 journals, 10 states) byte-identical to E0's |

## Local CI of the heavy jobs (ci.sh: runci.py over a fresh detached tree)

Run 1 (ci.out: tree 0648cfc9, the round-4 ids recorded) and run 2 (ci2.out: tree 4d6ab396, the blocks / negatives fix
below). event = push (vectors: every 4th case; shard 0 of 8 here).

| job | steps | result | time on the box |
|---|---|---|---|
| changes | 1 | pass | 0 s |
| reproducible-image-id | 3 | pass: all eight images built in one container equal reproduce/engine-ids.expected (REPRODUCIBLE_ENGINE_IDS_OK 8) | 1,355 s |
| libzync-hosts | 6 | pass: hzengine (release CPU) 402 s, host_m + its smoke test 159 s, regtest + signet hosts and the host unit tests (HOST_UNIT_OK 64 passed, 0 failed) 334 s, core + three metering images 662 s (core = the record's line), Core's vectors 22,666 / 1,420 base | ~26 min; artifact 448 MB |
| libzync-chain | 1 | pass, chain: ALL PASSED (mainnet 1..200 in dev mode at 2.4 s a block, 603 s; coin log, forest + its control, undo hash on all 5 blocks with inputs, genesis anchor 852c5c7e; prep with bundles; leaves 198..200 + joins == linear 200; 16-leaf join tree root IDENTICAL, gap / swapped / twice / tampered anchor refused with the guest's message; restamp; crash + control) | 4,033 s |
| libzync-blocks | 6 | run 1: the edge blocks FAILED (blocks.sh ran libzync-hints without HAZYNC_ENGINE, which the host needs since C8; negatives_engine.py the same for hints and engine-export): fixed (4d6ab396). Run 2: pass, blocks: ALL PASSED (the ten edge blocks valid, aggregate journals 2,616 / 3,688 / 3,816 / 3,708 / 4,352 / 4,364 / 4,748 / 4,880 / 4,112 / 4,244 B, the sizes engine/results/edge_blocks recorded; NEGATIVES_ENGINE_OK, every case as RISC Zero's record; undo == undo_ref.py on all ten and its control), the five reorg steps | 5,441 s + 120 s |
| libzync-signet | 1 | pass, signet: ALL PASSED (1..100, coin log, forest) | 325 s |
| soundness-suite | 6 | gate (RUNCI_NEEDS: all success), Core base, chainparams, retarget: pass. BIP68 both FAILED: the scripts parsed rc from the host's whole stdout, which on the engine has an `engine: ... serving keys` line first; fixed (read the LOCKS line only) and re-run alone on the same hosts: LOCK-MATRIX TEST PASS (6/6), REAL-TX TEST PASS | 486 + 243 s (the failing runs) |
| libzync-vectors (shard 0) | 1 | pass: libsecp 709 agree (24 by a guest abort), honest 709, forged / -odd / -rn / -mixed 45 each, 0 differ | 898 s |
| libzync-rig | 2 | FAILED at once: rig.py's bitcoind could not bind its fixed RPC port 18990 (another run's bitcoind on the box holds it; not a CI condition). Re-run alone in its own network namespace (`unshare -n`), every case unsharded: rig.py "RIG 97 cases, 87 agree, 10 to look at" (guest refusals whose text is in the engine's logs), rig_reclassify.py "97 of 97 cases ran: AGREE 97", rig: ALL PASSED (rig.sh at 0648cfc9+, the same driver as the shards) | 06:15-08:47, ~2.5 h, ~90-150 s a case; hence 2 shards in CI |
| engine-tests | 6 | pass (engine/journal, sha2-test, batch-test, msm-test, engine/host 356 s with the cached-VM change, test-txparse.sh) | ~9 min |


Not measured: the scheduled / manual full vectors run (every case; shard 0 of the push sample, every 4th case, took 898 s);
a GitHub runner's times (4 cores, no other load: the box's numbers above were taken at load 8 to 12).
