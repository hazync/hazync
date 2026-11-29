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

@CI@
