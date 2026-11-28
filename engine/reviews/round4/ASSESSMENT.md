# Round 4: assessment (28.11.2026)

Six reports (r4_1 .. r4_6) at 566a9cbe. One POSSIBLY CRITICAL finding (R4-1 #1), being settled first; everything else
is Low / Info: OpenVM's memory argument and buses hold for Hazync's configuration (R4-2, derived from the
constraints); the speculative chunk applies Core's next-block rules (R4-3); the engine assembly changes no rule (R4-4,
with runs); no stale cache hit is reachable and the C++ helpers match Core v28 (R4-5); the direct signature path
returns libsecp's verdict on every input (R4-6, reading; the differential test runs beside).

## Being settled first

| # | finding | checked by me | state |
|---|---|---|---|
| R4-1 #1 | the guest takes each child's deferral INPUT COMMITMENT from the host unchecked (engine/platform/risc0-zkvm/src/lib.rs st(): `commits` from the control chunk; verify(): verify_stark_unchecked(&commit)); the commitment is what folds in the child key's constraint-DAG commit (a cached trace of the verify-stark circuit, has_cached: true); OpenVM's SDK says callers must do that fold (deferral_circuit_cached_commits). If nothing else pins the DAG, a child proved under relaxed constraints passes every guest check: every join, aggregate, zAPP and handover would be forgeable. Reviewer confidence ~65%, no PoC. | YES, both halves read: the shim passes the host's commit through; OpenVM's guest API takes input_commit as given (guest-libs/verify-stark/guest/src/lib.rs) and its own example host supplies it (examples/verify-stark) | a dedicated agent runs the deciding test (same-shape keys -> same verify-stark key?) and, if real, builds the fix on branch r4-1-dag-binding: the guest computes the input commit from the transcript commit and the expected DAG commit as a guest CONSTANT, with a forged-fold negative. Reopens R3-1 #4 (rated Info). Possibly an OpenVM-level hazard (their example does the same): disclosure is the user's call, privately; nothing sent |
| R4-2 F5 | the recursion's SymbolicExpressionAir cached trace has a prover-chosen height, no markers (cf. ProgramAir #3158) | no (handed to the R4-1 agent: the same cached DAG trace) | settled with R4-1 #1 |

## To fix (batched with R4-1's image change: every image id moves once)

| # | finding | decision |
|---|---|---|
| R4-3 L-1 | zeroconf reader allows T up to 4,000,000 WU; a block also needs a header and a coinbase (>= ~580-768 WU) | tighten the reader's bound by the minimum header + coinbase weight (with the derivation in a comment), test at and over it |
| R4-3 L-2 | zeroconf guest has no height floor: below SegwitHeight a witness T is accepted (Core: unexpected-witness); DEMO only (OK needs tip >= 970,000) | the guest requires c_height >= the network's SegwitHeight (and so >= CSV); zeroconf image change |
| R4-4 L-1 | shim env::read_slice_ref's n * size_of::<T>() wraps on rv32 (no overflow checks in release); harmless today | checked_mul, panic on overflow (all images) |
| R4-4 L-2 | assembly anchor checks are Python asserts (gone under -O) | explicit checks with sys.exit; refuse to run with PYTHONOPTIMIZE |
| R4-4 I-2 / R4-6 F4 | raw limbs of OpenVM extension outputs used without assert_reduced (batch_ecdsa_ovm.rs:72,83) | add assert_reduced (core image) |
| R4-5 F2 | 0101's static_assert / if constexpr (cache only for CTransaction) only under HAZYNC_C_HEAP_RECYCLE | make it unconditional |
| R4-5 F1 | allocator pairing only checked at start-up (aligned new via newlib memalign vs c_heap free; newlib's malloc linked) | an `nm` gate on the final ELF in the build (no aligned new, no newlib malloc reachable), or define aligned new/delete on c_heap |
| R4-6 F3 | a hinted check after finish() would return 1 unchecked (no call site today) | clear HINTS inside finish() |
| R4-2 F3 | OpenVM v2.0.x had real bugs (unimp a no-op; std main's error ignored; ProgramAir height): a v2.0.2 predecessor would inherit them | check_xver_provenance.py refuses any non-test record built on OpenVM < v2.1.0 |

## Docs / paper

| # | finding | decision |
|---|---|---|
| R4-2 F1 | "assumed from the v2.0.0 audit" is wrong for ProgramAir, execution.rs, the Merkle AIR, the offline checker: not in that audit's scope | correct the paper's trust list and engine/results/security_params: their basis is the v1.x audits, the v1.7.0 fix and round 4's derivation |
| R4-6 F1 | a prover can force all_valid = false for a valid block (known: R2-4 #3, R1-3 #4) | say plainly in the paper and docs that "not proven" is never evidence of invalidity |
| R4-5 F3, F4; R4-4 I-1, I-3, I-4 | comments overstating what protects the cache; NOSCRIPTS env; exit(0); main's early return | comment fixes; I-4 noted for any new guest |

## Noted, no change

R4-1 #2-#4 (the vk.bin pin is required and enough for the top proof; what expected_def_hook_commit covers; a proof
with no deferrals cannot carry a child-reflecting journal); R4-2 F2, F4, F6, F7; R4-3 I-1..I-3 (incl. the txlog path:
off in release images, sound if enabled); R4-6 F2.

## Final round

Reads only the diff from 566a9cbe to the freeze commit (which will include R4-1's fix and the batch above), plus the
settled release and signing path.

## Status (28.11.2026 evening)

| # | state |
|---|---|
| R4-1 #1 | **CONFIRMED REAL** (r4_1_decision.md on branch r4-1-dag-binding): a child key with its constraint DAG changed gives an IDENTICAL verify-stark circuit key, def_circuit_commit and image id; only the DAG commit differs, and the guest took the folded input commitment from the host. PoC on hazync-coord: a node proved by an attacker host with both children verified under the modified DAG, accepted by `hzengine verify` under the pinned agg.vk. **Fix** (reviewed by me): the guest computes poseidon2_hash_slice(ts_commit || CHILD_DAG_COMMIT) itself (engine/platform/risc0-zkvm child_dag.rs; host checks the constant against the SDK and every child baseline); honest blocks 1..2 proved and verified with it (the fold matches OpenVM's bit for bit); the forged run refused (no proof). Every image id moves (core 9bc551f8...). Exposure: none (no engine chain or proof released or relied on). Being integrated with the batch on branch r4-integration. OpenVM-level: their example guest and SDK leave the fold to callers: a private disclosure is the user's call; nothing sent. |
| R4-2 F5 | the cached DAG trace's HEIGHT is not pinned by the commitment; residue after the fix: the real committed data read at another height (not attacker-chosen); negative test (claim log_height +/- 1) being written on r4-integration |
| R4-3 L-1 | **fixed** on the verdicts branch (13206a7e, 28.11.2026): T may weigh at most 4,000,000 WU less the minimum header + coinbase weight (zapps/zeroconf/src/lib.rs `min_block_overhead_weight`, the derivation in its comment: header 320 WU, tx count 4 WU, a minimal coinbase with the BIP34 height push and one output; with a witness, the commitment output and the 32-byte reserved value: 572 WU without a witness and 760 WU with one at heights 17..127, 580 / 768 at 970,001); tested at and one over the bound with and without a witness; the 80,000 sigop bound unchanged. The zeroconf module is fd6b8986 |
