# R4-2: OpenVM memory argument, program bus and execution bus (constraint level)

Reviewer: independent, read-only. Hazync at `r4tree` commit 566a9cbe. OpenVM v2.1.0 (`05f3b73e`), stark-backend v2.1.0 (`a6b4761`).
Paths below: `ovm/` = `~/.cargo/git/checkouts/openvm-e4fe658744a82733/05f3b73/`, `sb/` = `~/.cargo/git/checkouts/stark-backend-708f1155344bec0c/a6b4761/`, `hz/` = the r4tree.
v2.0.0 baseline for the diff: `15a7ab6b release: v2.0.0 (#3000)` in the same checkout (no tags in the cargo checkout; the release commits are in the log).

## Verdict

For the configuration Hazync uses, I found **no exploitable soundness bug** in the memory argument, the program bus, the execution bus, the segment connector or the range checkers. I re-derived the argument from the constraints instead of taking it from the audit:

- **Instruction not in the committed program:** not possible.
- **Skipped or reordered instructions:** not possible.
- **Stale or never-written memory reads:** not possible. A cell nobody wrote reads its committed initial value, which is the correct semantics.
- **Wrong memory state across a segment boundary:** not possible.
- **Exit code or public values other than the ones executed:** not possible.

The reasons, with evidence, are in the section "Constraint-level argument" below.

Two corrections to what earlier rounds assumed:

1. **The v2.0.0 zkSecurity audit does not cover most of these components.** In phase 1 the openvm scope was the diff from v1.5.0 (continuations excluded). Phase 2 covered continuations and deferral. Phase 4 covered the rc.1 diff, including the 4-to-8 boundary split.
   - `crates/vm/src/system/program/*`, `arch/execution.rs`, `memory/merkle/air.rs` and `memory/offline_checker/*` are not in its file lists. The only VM-system files listed are `connector/mod.rs`, `memory/merkle/public_values.rs` and `system/mod.rs` (audit PDF p. 7). `persistent.rs` is discussed only for the 4-to-8 split (p. 30-31).
   - Their basis is the v1.x Cantina audits, the v1.7.0 `MemoryMerkleAir` fix and my own re-derivation below. It is not the v2.0.0 report. (F1)
2. **v2.0.0 to v2.1.0 did change these paths.**
   - The ProgramAir cached trace in v2.0.x did not pin its height under SWIRL stacking. v2.1.0 fixes this with #3158. (F2)
   - The v2.0.x transpiler turned LLVM's `UNIMP` trap into a NOP, and v2.0.x ignored a `std` main's error status. (F3)
   - Several continuations circuits were hardened after the audit. (F4)
   - All of these are fixed in the v2.1.0 that Hazync's image is built with. They matter only for a v2.0.x **predecessor** image, which today exists only as a guarded test record.

## Configuration reviewed

`hz/engine/host/src/engine.rs:30-43, 88-130`:

- **Extensions:** rv32i, rv32m, io, sha2, modular (secp256k1 p and n), ecc (Secp256k1Point, a=0, b=7), plus the verify-stark deferral circuit (`engine.rs:107-112`).
- **System config:** `vm_config.system = Default::default()` (`engine.rs:93`). That gives `MemoryConfig::new(3, .., POINTER_MAX_BITS=29, timestamp_max_bits=29, decomp=17)` (`ovm/crates/vm/src/arch/config.rs:187-197`), 32 user public values, and a persistent (Merkle) boundary.
- **Optional overrides:** `HZ_GUEST_MEM_BITS` shrinks `pointer_max_bits` to 24..29; `HZ_APP_LOG_STACKED_HEIGHT` sets the stacked height to 16..24. Both are keygen-only and recorded in the keys.
- **Readers' check:** `verify_full_bytes` (`hz/engine/verify-core/src/lib.rs:181-187`) checks the pin, then `verify_vm_stark_proof_decoded`, which does the STARK check and then `verify_vm_stark_proof_pvs` (`ovm/crates/verify/src/lib.rs:53-130`). After that it checks the image id and that pvs == SHA-256(journal), one byte per element.

## Findings (ranked)

| # | Severity for Hazync | Status | Title |
|---|---|---|---|
| F1 | Medium (assurance gap; no bug) | open, process | The memory, program and execution argument was not re-audited in v2.0.0 |
| F2 | Low (v2.0.x only; not reachable for Hazync's v2.1.0 image) | fixed in v2.1.0 | ProgramAir cached-trace height was not bound in v2.0.x |
| F3 | Low today (test-only predecessor); **High** for any released v2.0.x predecessor | fixed in v2.1.0 | v2.0.x `UNIMP` became NOP; `std` main error status ignored |
| F4 | Info | fixed in v2.1.0 | Continuations hardening after the audit (internal_flag, required AIRs, UnsetPvs, WHIR query_idx, CommitBytes) |
| F5 | Open question (unknown severity, low prior) | not verified | Recursion `SymbolicExpressionAir` cached trace has no height markers like ProgramAir's |
| F6 | Info | n/a | v2.0.x padding-PC collision could only make a TERMINATE(exit 1) reachable |
| F7 | Info | n/a | Chip-level invariants this argument depends on, and what I spot-checked |

### F1: the memory, program and execution argument was not re-audited in v2.0.0 (Medium, process)

Evidence is in the audit PDF (`ovm/audits/v2/v2.0.0-zksecurity-report.pdf`):

- **p. 3-7, scope.** Phase 1 openvm scope = "the diff from v1.5.0 to the new branch, excluding continuations, the deferral framework, the halo2 static verifier, and SDK updates". The VM-system files listed are only `system/connector/mod.rs`, `system/memory/merkle/public_values.rs` and `system/mod.rs`. Phase 2 = continuations + deferral. Phase 4 = the rc.1 diff (SHA-2, Keccak, removal of the memory access adapters).
- **p. 30-31.** The audit reviewed the new 4-to-8 boundary split and the sparse-subtree reuse "and found them consistent". It also states the execution-bus model: "anchored by the connector, every instruction advances the timestamp by a positive amount, and all timestamps are bounded". It does not review `ProgramAir`, the `ExecutionBridge`, `MemoryMerkleAir` or the offline checker as code.

So "the v2.0.0 audit says the memory argument and the program and execution buses are sound" overstates what the report says. I re-derived the argument below for v2.1.0 and found it holds. F2 is an example of what fell between the audits: a v2 (SWIRL) change in how a cached trace binds its height, in a file no v2 audit listed.

Recommendation: cite the v1.x Cantina reports (`ovm/audits/v1/`), the v1.7.0 changelog fix and this note for these components, not the v2.0.0 report.

### F2: the ProgramAir cached trace did not bind its height in v2.0.x (fixed in v2.1.0 by #3158; Low for Hazync)

**Mechanism.**
- In SWIRL a cached trace is committed as part of a stacked matrix. Columns are laid end to end in stacked columns of height 2^(l_skip+n_stack) (`sb/crates/stark-backend/src/prover/stacked_pcs.rs:144-184`).
- The trace's `log_height` comes from the proof (`TraceVData`). For a non-preprocessed AIR the verifier only puts it into the transcript (`sb/crates/stark-backend/src/verifier/mod.rs:139-147`). Only preprocessed traces are pinned to a vk height (`:141-145`).
- ProgramAir is a cached, non-preprocessed trace. Its commitment is the `program_commit` the baseline pins. In v2.0.x nothing in the AIR pinned its height: the AIR was only `add_key_with_lookups(exec_cols, exec_freq)`.
- So the same committed cells could be read as a table of a different height, which is a different instruction set.
- v2.1.0 adds `exec_end = 1 + is_last_row` and `exec_start = is_first_row` on every row, padding included (`ovm/crates/vm/src/system/program/air.rs:76-79`; commit 12ff80c1, "ensure ProgramAir's cached trace stacking is unique"). Any other height puts a 2 or a 0 where these force 1, so the table is unique.

**Attack sketch on v2.0.x, and why it does not reach Hazync.**
- Claim height 2^(h+1) for a 2^h-row program.
- The reinterpreted rows are (pc_r, a_r, c_r, e_r, g_r, 0, 0, 0, 0) and (opcode_r, b_r, d_r, f_r, 0, ...).
- A real instruction with a=c=e=g=0 (e.g. `addi x0,x0,0`) then reads as `TERMINATE` with exit code 0 at its pc.
- But every instruction the prover executes must be a row of the reinterpreted table. Real RV32 opcodes (global index >= 0x200) are not in it. The fake opcodes are operand values (register pointers 0..124), so in practice only TERMINATE and PHANTOM rows exist.
- The best case is therefore a "successful" run of (almost) nothing, whose user public values are the initial AS-3 contents (zeros). Hazync requires pvs == SHA-256(journal), so this needs a SHA-256 preimage of 0^256. **Not exploitable against Hazync, even on v2.0.x.**

Confidence: medium on the mechanism (layout read from code, not run); high that Hazync's v2.1.0 image is unaffected.

The fix changes the program commitment, so v2.0.x and v2.1.0 images of the same ELF have different ids. That is expected.

### F3: v2.0.x turned `UNIMP` into a NOP and ignored a `std` main's error status (fixed in v2.1.0; High for a released v2.0.x predecessor, Low today)

- **4f1cb3f9.** v2.0.x transpiled every `CSRRW x0, csr, x0` to `nop()`. That includes `0xc0001073`, which is LLVM's `unimp` trap for `unreachable`, `abort` and `__builtin_trap`. Execution fell through the trap. v2.1.0 maps all of opcode 0x73 (CSR and SYSTEM) to `unimp()` = TERMINATE(exit 2) (`ovm/extensions/rv32im/transpiler/src/lib.rs:44-49`; `ovm/crates/toolchain/transpiler/src/util.rs:153-159`).
- **42939225.** v2.0.x `__start` ignored the C-ABI return of Rust's `std` main, so `Err` or a nonzero `ExitCode` ended successfully. v2.1.0 panics on nonzero (`ovm/crates/toolchain/openvm/src/lib.rs:107-116`). Hazync's guest uses `openvm` with `features = ["std"]` (`hz/engine/guest/Cargo.toml.in:53`).

These are properties of the committed program, so they are not covered by any circuit audit. In a v2.0.x-built image, a consensus `assert`/`abort` in Bitcoin Core's C++, or a Rust `unreachable`, does not halt. Execution continues into whatever code follows. Hazync's current image is built with v2.1.0 (`hz/engine/host/Cargo.toml:23-34`, `Cargo.toml.in:53-56`), so it is not affected.

The handover path can verify proofs of a v2.0.2 predecessor inside the guest (`hz/engine/guest/assemble.sh:69-88`, feature `ovm-xver-v2_0_2`). Such a predecessor would carry both bugs, and F2.
- Today the only v2.0.2 record is `hz/reproduce/engine-records/37adf7e2….json` with `"test": true`.
- `check_xver_provenance.py:60` already confines test records to `lineage/test.rs`.

Recommendation: also refuse any non-test record whose `"openvm"` is below v2.1.0, so a future rehearsal cannot become a released predecessor by mistake.

### F4: continuations hardening between v2.0.0 and v2.1.0 (Info, fixed)

Circuit changes on the continuations path after the audit:

- **#3123 / #3133.** `internal_flag` is now forced to the circuit's own layer type in `VerifierPvsAir` and `DeferralVerifierPvsAir` (`ovm/crates/continuations/src/circuit/inner/verifier/air.rs:348`; `…/deferral/inner/verifier/air.rs:271`). In v2.0.x a layer's own `internal_flag` public value was only constrained through its children's rows.
- **#3124.** All verifier-circuit AIRs are required at keygen.
- **#3126.** `UnsetPvsAir` forces `is_valid = 0` when it has no public values (`…/inner/unset/air.rs:48-52`).
- **#3092.** WHIR Merkle-verify messages carry `query_idx` (`ovm/crates/recursion/src/transcript/merkle_verify/air.rs`).
- **CommitBytes** decode and deserialize now reject non-canonical bytes (`ovm/crates/continuations/src/commit_bytes.rs`).

None of these touch the VM-level buses. They are why the v2.0.0 audit's continuations conclusions should be read as applying to v2.1.0 plus these fixes. The host-side checks Hazync relies on (`ovm/crates/verify/src/lib.rs:95-129`: user-pvs Merkle proof, program_commit, initial_root, initial_pc, `exit_code == 0 && is_terminate == 1`, `internal_flag == 2`, vk commits) are unchanged in substance.

### F5: open question on the recursion `SymbolicExpressionAir` cached trace height (not verified)

- The only other AIR with a cached trace is `SymbolicExpressionAir` (`ovm/crates/recursion/src/batch_constraint/expr_eval/symbolic_expression/air.rs:142-148`). It holds the child-vk constraint DAG. Its cached commit is what the host compares with `internal_for_leaf_vk_commit` / `internal_recursive_vk_commit.cached_commit` (`ovm/crates/verify/src/lib.rs:186-243`).
- Like ProgramAir before #3158, its `log_height` comes from the proof. Its cached columns (`air.rs:75-88`) have no start or end markers and no first-row or last-row constraints.
- #3158 pinned only ProgramAir. I did not establish whether another constraint (bus counts against `AirShapeBus`, node indices, `constraint_idx`) fixes the height. A wrong height would make the recursive verifier evaluate a scrambled DAG, which is not obviously harmless.
- My prior is low, because the cell contents are fixed by honest keygen and a reinterpretation mixes flag columns with index columns. But this sits in the recursion layer, outside this note's scope, and I did not settle it.

Recommendation: ask OpenVM directly, or have the recursion reviewer settle it with a negative test: re-prove the outer layer claiming `log_height ± 1` for CONSTRAINT_EVAL_AIR_ID.

### F6: v2.0.x padding PCs could collide in sparse programs (Info)

f9c94e03: v2.0.x placed padding at `pc_base + packed_len * 4`, which can equal a real pc after a hole. Padding is `TERMINATE` with exit code 1 (`ovm/crates/vm/src/system/program/trace.rs:156-161`). A collision only makes a TERMINATE(1) reachable at that pc. Exit 1 cannot be aggregated (`vm_pvs/air.rs:139-148` forces exit 0 when terminating and 42 when suspended) and is refused by the host check (`verify/src/lib.rs:127`). It was a liveness and correctness bug, not a soundness one. It is fixed in v2.1.0 (`trace.rs:121-129`).

### F7: chip-level invariants this argument depends on (Info; spot-checked, not fully re-verified)

The bus argument is sound only if every chip:

- (a) gates its memory interactions with the same boolean `enabled` as its execution and program interactions, or ties them to an instruction row's timestamp;
- (b) advances the timestamp by at most its interaction count, the "timestamp-growth bound" (`ovm/docs/vocs/docs/pages/specs/architecture/memory.mdx:109-166`; the table covers HintStore, Sha2Main and DeferralOutput, all used by Hazync);
- (c) range-checks every pointer it computes below 2^pointer_max_bits, so no field wrap can alias a valid address;
- (d) range-checks every byte it writes, so "memory holds bytes" stays true.

What I checked:

- **Loadstore.** Aligned pointer below 2^29 (`ovm/extensions/rv32im/circuit/src/adapters/loadstore.rs:168-203`). Load address space in {0,1,2}, store in {2,3,4}, both instruction operands bound by the program bus (`:205-211`).
- **Heap adapters.** Top-limb range check (`ovm/extensions/rv32-adapters/src/vec_heap.rs:173-191`). Unaligned heap pointers are not rejected there, but they cannot balance against the aligned-only boundary (liveness only).
- **SHA-2 main chip.** Pointer top limbs range-checked, delta `C::TIMESTAMP_DELTA` (`ovm/extensions/sha2/circuit/src/sha2_chips/main_chip/air.rs:215-251`).
- **HintStore.** Writes byte-checked (`ovm/extensions/rv32im/circuit/src/hintstore/mod.rs:218-236`).
- **Deferral OUTPUT.** Writes byte-checked, pointer top byte checked (`ovm/extensions/deferral/circuit/src/output/air.rs:233-345`).

Not re-verified: the internal multi-row timestamp chaining of SHA-2 and Deferral, x0 write suppression, and the algebra/ecc core chips. Their extension-circuit code is **byte-identical** between v2.0.0 and v2.1.0 (`git diff --stat 15a7ab6b 05f3b73e -- extensions/*/circuit extensions/rv32-adapters extensions/deferral` is empty apart from two Cargo.toml lines).

## Constraint-level argument (what holds, with evidence)

### Bus framework (stark-backend)

- **Fingerprint.** Message fields, then `bus_index + 1`, under powers of `beta` (`sb/crates/stark-backend/src/verifier/batch_constraints.rs:350-362`). `BusIndex = u16`, so `p - 1` cannot be represented and messages on different buses or of different lengths cannot be made equal (`interaction/mod.rs:12-13`). Every Hazync-relevant bus also has a single fixed message length:
  - memory: 2 + 4 + 1
  - execution: 2
  - program: 9
  - merkle: 4 + 8
  - compression: 24 (Poseidon2 key = 16 inputs + 8 outputs, `ovm/crates/vm/src/system/poseidon2/air.rs:66-76`)
- **Interaction count.** Permutation sends and receives and lookup queries carry `count_weight = 1`; lookup keys carry 0 (`interaction/mod.rs:91-123, 149-213`). The verifier rejects `sum(height * weights) >= max_interaction_count = p` (`sb/crates/stark-backend/src/verifier/mod.rs:111-123`; `sb/crates/stark-sdk/src/config/log_up_params.rs:24`). So every multiplicity is a true integer below p, and lookups are a sub-multiset of keys. Both later arguments use this.

### Program bus: only committed instructions execute

- **Every executing chip looks up its own instruction.** `ExecutionBridgeInteractor::eval` does a program-bus lookup of `(from_pc, opcode, a..g)` with the same `enabled` it uses for the execution-bus receive and send (`ovm/crates/vm/src/arch/execution.rs:485-503`). The only other execution-bus user is the connector (`grep` over crates/vm, extensions, circuits). It looks up `(final_pc, TERMINATE, 0, 0, exit_code)` exactly when it terminates, with multiplicity `is_begin * next.is_terminate`, both boolean (`ovm/crates/vm/src/system/connector/mod.rs:182, 192-213`).
- **The key table is the committed program.** It is ProgramAir's cached trace (`program/air.rs:66-86`). At the leaf, `VmPvsAir` receives that cached commit from the proof-shape module as `program_commit` (`ovm/crates/continuations/src/circuit/inner/vm_pvs/air.rs:276-285`). Every row must carry the output `program_commit` (`:342-347`). Internal layers pass it up through public values (`:189-201`). The host compares it with the pinned baseline (`ovm/crates/verify/src/lib.rs:107`).
- **The table's height is pinned** in v2.1.0 (F2).

### Execution bus: one path, no skips, no reordering, no loops

- **Anchor.** The connector receives `(final_pc, final_ts)` and sends `(initial_pc, 1)` (`connector/mod.rs:188, 200-205`). Exactly two rows are forced by `is_begin` (`:192-198`). `final_ts < 2^29` is range-checked on both rows (`:215-226`).
- **Steps.** Every chip row receives `(pc, t)` and sends `(pc', t + delta)` with a constant or constrained `delta >= 1`. `pc'` is fixed by the chip's semantics (`execution.rs:430-468`).
- **No cycles.** By the interaction bound, a cycle would need total `delta ≡ 0 (mod p)`, so total `delta >= p`. The growth bound makes that at least p interactions, which the verifier rejects.
- **One path.** With one source and one sink, the integer flow decomposes into exactly one path from `(initial_pc, 1)` to `(final_pc, final_ts)`. So no instruction can be skipped, duplicated, reordered or executed "off-path". All path timestamps are integers in [1, 2^29).

### Memory: reads return the last write

- **Offline checker.** Every access receives `(as, ptr, prev_data, prev_ts)`, sends `(as, ptr, data, ts)`, and asserts `ts - prev_ts - 1` in [0, 2^29) through two range-checked limbs (17 + 12 bits) (`ovm/crates/vm/src/system/memory/offline_checker/bridge.rs:291-333`; `ovm/crates/circuits/primitives/src/assert_less_than/mod.rs:112-158`).
- **Ordering holds.** Every send timestamp is either a path timestamp in [1, 2^29) or the boundary's 0. A receive at a wrapped `prev_ts` (for example p - k) has no matching send. So `prev_ts < ts` holds as integers. All accesses of one cell then form a single chain from its boundary-initial send to its boundary-final receive, and each read returns the previous write.
- **Boundary.** One row per touched 8-cell chunk and direction (`ovm/crates/vm/src/system/memory/persistent.rs:79-142`).
  - Initial rows have all block timestamps 0 (`:93-98`).
  - Values are bound to the leaf hash `Poseidon2(values || 0^8)[..8]` through the compression bus (`:112-119`).
  - Each 4-cell half goes on the memory bus at `leaf_label * 8 + {0, 4}` with its own timestamp (`:121-141`).
  - Untouched halves balance only if the final value equals the initial value at timestamp 0.
- **Merkle AIR** (`ovm/crates/vm/src/system/memory/merkle/air.rs:40-203`):
  - Exactly two root rows, the first with direction +1 and the second with -1 (`:76-112`).
  - Root labels are zero (`:85-92`).
  - Roots are bound to the public values `initial_root` and `final_root` (`:128-140`).
  - Heights decrease by at most 1 and labels double on the way down. With overall height 3 + 26 = 29 < 31, labels are canonical.
  - The v1.7.0 fix forbids expansion below the leaf layer: `parent_height * parent_height_inv = 1` (`:120-123`).
  - Untouched subtrees in the final tree must reference the identical initial node (`left/right_direction_different`, `:51-60, 171-201`). A node cannot be both expanded and referenced: the count at that node would be +1.
  - Each leaf therefore appears at most once per tree. Initial and final leaves of the same chunk are forced to exist together by the memory-bus chain.
  - The Poseidon2 periphery constrains `output = P(input)[..8]` for every key it serves (`ovm/crates/vm/src/system/poseidon2/air.rs:52-77`).
- **Address range.** The address space label is `as - 1` inside a 2^3 tree, so AS 0 can never be a memory cell. Pointers are `label * 8 + off < 2^29`, so no field aliasing.

### Segment boundaries, exit code and public values

- **Each segment starts fresh.** Timestamp 1 at the connector, timestamp 0 at the boundary, initial memory = `initial_root`.
- **Adjacent segments match** (`vm_pvs/air.rs:150-157`):
  - `final_pc(i) = initial_pc(i+1)`
  - `final_root(i) = initial_root(i+1)`
- **Exit codes** (`vm_pvs/air.rs:135-148`):
  - Only the last child may terminate, and a terminating child must have exit code 0.
  - A non-terminating child must have exit code 42.
- **Outputs.** First and last rows give the output initial and final state (`vm_pvs/air.rs:316-340`). The connector public values and the Merkle public values are received from the proof-shape module per child (`:203-270`).
- **Host check.** `initial_root == baseline.initial_state`, `initial_pc == baseline.initial_pc`, `exit_code == 0 && is_terminate == 1` (`ovm/crates/verify/src/lib.rs:113-129`).
- **User public values.** Proved by a Merkle path of fixed length `overall_height - pv_height` from AS-3 offset 0 to `final_root` (`ovm/crates/vm/src/system/memory/merkle/public_values.rs:87-128`). The length is then forced to `num_user_pvs = 32` (`verify/src/lib.rs:97-104`). Hazync additionally requires each element to be below 256 and to equal SHA-256(journal) (`hz/engine/verify-core/src/lib.rs:171-176`).

### Range checkers

All three are self-enumerating, non-preprocessed tables whose heights are forced.

- **VariableRangeChecker** (`ovm/crates/circuits/primitives/src/var_range/mod.rs:73-127`). `value + 2^max_bits = row + 1`. A wrap is allowed only at `value = 2^max_bits - 1`, and the last row must reach `(0, R+1)` with `mult = 0`. Exactly {(v, b) : v < 2^b, b <= 17} plus one inert row; a value that overshoots can never wrap again.
- **BitwiseOperationLookup** (`bitwise_op_lookup/mod.rs:69-145`). Boolean bit decompositions, combined index +1 per row from 0 to 2^16 - 1. The XOR is computed from the bits.
- **RangeTupleChecker** (`range_tuple/mod.rs:101-160`). A lexicographic counter. T6 forces "column 0 steps iff column 1 wraps" (I checked the polynomial by hand, including the wrap-around row). Overshooting a coordinate makes the last-row equality unreachable within the interaction bound.

## v2.0.0 to v2.1.0 diff on the reviewed paths

`git diff --stat 15a7ab6b 05f3b73e` on the reviewed paths:

| Path | Change | Effect |
|---|---|---|
| `crates/vm/src/system/program/air.rs`, `trace.rs` (+ CUDA) | `ProgramCachedCols` with `exec_end`/`exec_start` (#3158); padding PCs start after `program.len()` (f9c94e03) | F2, F6. Changes `program_commit` and app_exe_commit |
| `crates/vm/src/system/memory/merkle/public_values.rs` | `decode_with_limits` (bounded lengths) | Decoder DoS hardening; `verify` unchanged |
| `crates/vm/src/system/memory/controller/dimensions.rs` | `derive(PartialEq, Eq)` | none |
| `crates/vm/src/system/phantom/mod.rs` | unknown discriminant returns an error instead of panicking | executor only |
| `crates/vm/src/arch/vm.rs`, `execution_mode/metered/*` | segmentation metering includes constraint-eval buffers | prover only |
| `persistent.rs`, `merkle/air.rs`, `offline_checker/*`, `connector/mod.rs`, `arch/execution.rs`, `system/poseidon2/*` | **no change** | conclusions carry over |
| `crates/circuits/primitives/src/*` | `var_range/cuda.rs` comment only | none |
| `extensions/{rv32im,sha2,algebra,ecc}/circuit`, `rv32-adapters`, `deferral/circuit` | **no change** | conclusions carry over |
| `extensions/rv32im/transpiler` | 0x73 always `unimp` (4f1cb3f9) | F3 |
| `crates/toolchain/openvm` | `std` main status honoured (42939225) | F3 |
| `crates/continuations/src/circuit/*`, `crates/recursion/*` | F4 items | F4 |
| guest-libs algebra/ecc/ecdsa | reduction checks before bytes/parity/decompression (22d52810, 20f70a4c, f737054b) | guest-library soundness; outside this note, flag to the ECC reviewer |

stark-backend v2.0.0 (`16d60de`) to v2.1.0 (`a6b4761`):

- vk-aware proof decoding (`src/decode.rs`, new, length limits);
- memory metering;
- CUDA pinned pool and `mont_t` inverse carry (GPU prover only);
- a comment in `verifier/whir.rs`.

No verifier-logic change on the paths above.

**Do the audit's conclusions still hold?**
- **Yes** for what the v2.0.0 audit actually reviewed: the 4-to-8 boundary split, the connector, public-value openings and continuations, in the last case together with F4. Those files are unchanged or only hardened.
- **Superseded** for ProgramAir. The v2.1.0 constraint is stronger than what any audit reviewed.
- **Not applicable** to the components the report never covered (F1). For v2.1.0 they rest on the derivation above.

## Could not verify

- F5: whether the recursion `SymbolicExpressionAir` cached trace height is pinned.
- The SWIRL protocol itself (GKR LogUp, stacked reduction, WHIR), taken from the audit's phase 1 and the certified Lean verifier added in v2.1.0. The fingerprint and the trace-height bound were checked in code.
- Multi-row internal timestamp chaining in Sha2Main and DeferralOutput, x0 write suppression, and the algebra and ecc core arithmetic. Their code is unchanged since v2.0.0 (F7).
- That the CUDA ProgramAir and range-checker trace generators produce the same cached trace and commit as the CPU ones. A mismatch would break liveness or image reproducibility, not soundness, because the verifier only sees the pinned commit.
- Exploitability of F2 on v2.0.x was reasoned through, not run.
