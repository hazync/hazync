# R4-1: does the deferral key commitment pin the whole child verifier key?

Reviewer: independent, read-only. Hazync at `566a9cbe` (scratchpad `r4tree`). OpenVM v2.1.0 at `05f3b73` (abbreviated **O/**). stark-backend v2.1.0 at `a6b4761` (**S/**). Hazync paths are relative to the repo root.

## Short answer

**Almost, but not entirely.** One thing is not pinned by any key commitment: the child verifier's **own** constraint set. This is the constraint DAG of the internal-recursive (IR) key that the verify-stark deferral circuit uses to check a child proof. That DAG is a **cached trace the prover commits to**. The only thing that ties it to the real IR key is that its commitment gets folded into the deferral **input commitment**. Hazync's guest takes that input commitment from the host as an opaque 32-byte value and never checks it.

If the DAG really is free (I did not build a proof of concept), a malicious prover can verify a "child" under a constraint set of its own choosing. It can then make `env::verify` accept any (image, journal) pair.

Everything else asked about **is** pinned, either through the deferral keys' commitments or through the image id:

- the child's IR key pre-hash and its grandchild's cached commit;
- `def_hook_commit` (the deferral hook key commitment);
- the deferral circuit's own key;
- the def-leaf and def-internal-for-leaf keys;
- `memory_dimensions` and `num_user_pvs`.

## Findings, by severity

### R4-1 #1: the child IR key's constraint DAG is prover-chosen; it is bound only through the opaque input commitment

**Severity: Critical if confirmed. Confidence: medium (about 65%).** I am confident about the binding analysis. I have not shown that a forged DAG can actually be proved end to end.

#### Mechanism

1. **The verify-stark circuit is built with `has_cached: true`.** The child key's DAG is not a fixed (preprocessed) part of the circuit. It is a cached main trace committed separately for each proof:
   - `O/guest-libs/verify-stark/circuit/src/prover/mod.rs:143-154` (`VerifierConfig { …, has_cached: true }`, `child_vk_pcs_data = commit_child_vk(…)`) and the same again at `:195-203`;
   - `O/crates/recursion/src/batch_constraint/mod.rs:354`: the in-circuit `DagCommitSubAir`, which would hash the DAG inside the circuit, exists **only when `!has_cached`**;
   - `O/crates/recursion/src/batch_constraint/expr_eval/symbolic_expression/air.rs:126-127, 188-213`: with a cached trace, every DAG node (kind, constants, column refs, `is_constraint`) is read from `builder.cached_mains()[0]`.
   - In stark-backend, cached-trace commitments are part of the proof (`trace_vdata[*].cached_commitments`). They are not part of the key.

2. **No AIR in the circuit can check its own cached commitment.** The constants in `DeferredVerifyPvsAir` pin different things:
   - the **child** proof's `CONSTRAINT_EVAL` cached commit. That is the *grandchild* key's DAG, the one the child used. It must equal the constant IR commit at depth > 1, or `internal_for_leaf_vk_commit` (which goes into `app_vm_commit`) at depth 1 (`O/guest-libs/verify-stark/circuit/src/verifier/air.rs:216-261`);
   - the child key's `vk_pre_hash`, as a constant (`:240-250`).

3. **The pre-hash does not stand in for the DAG.**
   - It does hash the whole key, DAG included (`S/crates/stark-backend/src/keygen/mod.rs:193-216`).
   - But in-circuit it is only *observed into the transcript*. Proof-shape sends it on `pre_hash_bus` and it is observed as a commitment (`O/crates/recursion/src/proof_shape/proof_shape/air.rs:758-766`, `O/crates/recursion/src/proof_shape/mod.rs:161`). The natively run verifier does the same (`S/crates/stark-backend/src/verifier/mod.rs:129`).
   - Nothing in the circuit recomputes it from the cached DAG. This is exactly why OpenVM's `VkCommit` carries `cached_commit` and `vk_pre_hash` as two separate fields.

4. **The only binding is the fold into the input commitment.** At the def-leaf layer, `InputCommitAir` folds the deferral-circuit proof's cached commitments into its `input_commit`. The result is `folded = hash_slice(ts_commit ‖ cached_commit)`:
   - in-circuit: `O/crates/continuations/src/circuit/deferral/inner/input/air.rs:127-140, 152-186`;
   - host side: `O/crates/sdk/src/prover/deferral/single_circuit.rs:95-114` and `O/guest-libs/verify-stark/circuit/src/extension.rs:90-97`.

   The SDK says plainly that this value is the caller's job: "Derives the cached commits that the deferral circuit at `def_idx` expects **callers to fold** into its input commit" (`O/crates/sdk/src/lib.rs:288-307`).

   Compare the other layers. The hook's cached trace is pinned by a constant in its parent: `AggProver::new(…, Some(hook_cached_commit))` (`O/crates/sdk/src/prover/deferral/agg.rs:68-77`). The VM path's leaf DAG is exposed as `app_vk_commit.cached_commit` and checked against the baseline. The deferral circuit's DAG gets **neither** treatment.

5. **Hazync's guest uses the folded commitment unchecked.**
   - The commitments come from stdin control chunk 0 (`engine/platform/risc0-zkvm/src/lib.rs:72-79`) and are passed straight to `verify_stark_unchecked::<0>(&commit)` (`:162-165`).
   - The guest checks only `sha256(exe‖vm) == image` and `pvs == sha256(journal)` (`:166-176`).
   - The host does the fold with the honest cached commit (`engine/host/src/engine.rs:293-297, 315-318`). A malicious prover simply does not.
   - `engine/selftest-guest/src/recursion.rs:33-41` says the commitment "binds nothing by itself". Round 3 (R3-1 #4, `engine/reviews/round3/r3_1_openvm_circuits.md:158-163`) rated it Informational on the same reasoning. **That reasoning misses that the input commitment also carries the DAG commitment, and so the identity of the key the child was verified under.**

Nothing a reader can see repairs this. `def_hook_commit`, `def_circuit_commit`, the image id and the pinned `vk.bin` all fix keys whose *own* constraints are fixed, but none of them fixes the DAG inside this one cached trace.

#### Concrete attack (not built)

1. Make a key `V'` with the same shape as the real IR key: the same AIR list, widths, public-value counts and degrees, but with the verifier AIRs' constraints removed or relaxed. Alternatively, use any legitimate IR key of the same shape.
2. Under `V'`, prove a fake "child" whose public values are:
   - `program_commit`, `initial_root`, `initial_pc` = Hazync's image;
   - `app/leaf/i4l` key commits = Hazync's;
   - `internal_flag = 2`, depth ≥ 2, `internal_recursive_vk_commit` = the real constant;
   - a `CONSTRAINT_EVAL` cached commit = the real IR DAG commitment. This is public data, so it can be committed and opened honestly;
   - `deferral_flag = 0`;
   - user public values = `sha256(J*)` for a forged journal `J*`, Merkle-placed under a `final_root` of the attacker's choosing.
3. Build `DeferredVerifyProver` with `child_vk = V'`. The circuit, and therefore the def-circuit key, is unchanged as long as `V'` has the same shape. Prove it.
   - The def-leaf folds `cc' = commit(DAG(V'))`, so `folded' = hash_slice(ts' ‖ cc')`.
4. Feed `folded'` to the parent guest in control chunk 0 and `J*` as the child journal. Every guest assertion passes. The hook and the IR layer aggregate it normally, and the top proof verifies under the pinned key.
   - **Result:** the parent's journal attests a child statement that was never proved, such as a forged chunk or block result. The whole chain proof is only as sound as this.

#### Cheap decisive experiment (run it before fixing)

Build two `DeferredVerifyProver`s: one from the real IR key, and one from a same-shape IR key from a different setup (for example, a different hook-params seed). Compare the def-circuit `vk.pre_hash`.

- **Equal:** the child key really is chosen by the cached trace, and #1 is confirmed in principle.
- **Different:** the circuit's shape constants pin more than I credit, and #1 drops to "unproven".

#### Fix

Do not take the folded commitment from the host.

- Have the guest read the raw `ts_commit` (the 8-element compressed transcript state) for each child, and compute `input_commit = poseidon2_hash_slice(ts_commit ‖ IR_DAG_COMMIT)` in-guest.
- `IR_DAG_COMMIT` is a guest constant: `Sdk::deferral_circuit_cached_commits(0)[0]`.
  - This constant does not depend on the app executable, so it does not make the image circular. The IR key comes from `DeferralAggProver::verify_stark`'s dummy derivation (`O/crates/sdk/src/prover/deferral/agg.rs:195-252`).
  - At keygen, check on the host that it equals `baseline.internal_recursive_vk_commit.cached_commit`. I expect it does, but did not verify.
- This needs BabyBear Poseidon2 in the guest (software is fine: two permutations per child).
- Add a negative control: an input commitment folded with a different cached commit must fail to prove.
- Report the issue upstream as well. OpenVM's own example guest (`O/examples/verify-stark/guest/src/main.rs`) reads `input_commit` from stdin the same way. OpenVM's book claims "there exists a proof matching `input_commit` that verifies" (`O/docs/vocs/docs/pages/book/guest-libraries/verify-stark.mdx`). That holds only under the DAG committed *inside* `input_commit`.

### R4-1 #2: the image id does not bind the top-level key or the reader-side baseline; the vk.bin pin is necessary and enough for the top level

**Severity: Informational. This is already handled; the pin is correct. Confidence: high.**

`image_id = sha256(app_exe_commit ‖ app_vm_commit)` (`engine/verify-core/src/lib.rs:140-162`).

**What it binds:**
- `app_exe_commit` covers the program, `initial_state` and `initial_pc`.
  - `initial_state` includes the deferral address space seed: each circuit's `def_circuit_commit` is written into initial memory (`O/extensions/deferral/transpiler/src/lib.rs:110-124`, added by `O/crates/sdk-config/src/lib.rs:211-215` from `vm_config.deferral`, set at `engine/host/src/engine.rs:107-113`).
- `app_vm_commit = hash_slice(app, leaf, internal_for_leaf key commits)`. Each one is (DAG cached commit, pre_hash), and a pre_hash covers the whole key.

**What it does not bind:**
- the top `mvk` (the IR key the native verifier uses);
- `baseline.internal_recursive_vk_commit`;
- `baseline.expected_def_hook_commit`;
- the baseline's copies of `memory_dimensions` and `num_user_pvs`, although these also shape the app key;
- any root or halo2 key. These are unused here: readers verify the internal-recursive STARK.

**The reader side.**
- `verify_full_bytes` pins the whole key file by SHA-256 before using it (`engine/verify-core/src/lib.rs:182-188`). That covers `mvk` and the entire baseline, so the gaps above are closed for the top proof, provided `vk_sha256` reaches readers out of band (`swiftsync-verify/src/lib.rs:108-113, 145-149`).
- Without the pin, a forged `mvk` could output any commitments, as the crate doc says.

**Inside the recursion,** the child's IR key commit, the expected `def_hook_commit`, `memory_dimensions`, `num_user_pvs` and `def_idx` are **constants of the verify-stark circuit** (`O/guest-libs/verify-stark/circuit/src/lib.rs:48-56, 73-92`; `verifier/air.rs:122-125, 240-261, 364`).
- Those constants are in its DAG and pre-hash.
- The pre-hash is in `def_circuit_commit` (`O/crates/sdk/src/prover/deferral/single_circuit.rs:163-176`), which is in initial memory, which is in `app_exe_commit`, which is in the image id.
- So for in-guest verification, **the image id does bind the deferral setup**, apart from #1.

### R4-1 #3: what `expected_def_hook_commit` covers, and what it leaves to `def_circuit_commit`

**Severity: Informational. Confidence: high.**

**How it is computed (SDK).**
- `def_hook_commit = vm_or_hook_commit()` of the deferral-path `AggProver` (`O/crates/sdk/src/prover/deferral/agg.rs:110-112`).
- That is `hash_slice` of (hook key commit, def-path leaf key commit, def-path internal-for-leaf key commit), each as `get_vk_commit(false)` = (child DAG cached commit, child pre_hash) (`O/crates/sdk/src/prover/agg.rs:167-181`).
- It is derived from a **dummy** deferral circuit (`agg.rs:277-307`), and `verify_stark` asserts that the real hook key's pre-hash and cached commit match the dummy's (`agg.rs:232-244`). So the hook key does not depend on which deferral circuits exist.
- Hazync takes it from `Sdk::def_hook_commit()` into the baseline (`O/crates/sdk/src/lib.rs:189-195, 819-822`) and uses it in segpar (`engine/host/src/segpar.rs:262`).

**What it binds:** the hook key, and the def-path leaf and internal-for-leaf keys, completely (DAG + pre-hash).

**What it does not bind,** and what binds each instead:

| Not bound by `def_hook_commit` | Bound by |
|---|---|
| The per-circuit chain: the verify-stark circuit key, def-leaf, def-internal-for-leaf, def-internal-recursive | `def_circuit_commit` |
| The def-path IR key, a "universal copy" of the VM IR key (`agg.rs:208-216`) | `baseline.internal_recursive_vk_commit` and the IR circuit constants |

**Where `def_circuit_commit` is enforced.** The hook computes it in-circuit from its child's key commits and puts it into `initial_acc_hash` (`O/crates/continuations/src/circuit/deferral/hook/verifier/air.rs:194-262`; spec `O/docs/vocs/docs/pages/specs/architecture/deferral.mdx:27, 106-116`). That is Merkle-checked against the VM's `initial_root`, so it must equal the seed in the image's initial memory.

**Where it is constrained in-circuit:**
- the IR layer computes `def_hook_commit` itself when `internal_flag = 2, deferral_flag = 1`, and propagates it with `flag = 2` (`O/crates/continuations/src/circuit/inner/verifier/air.rs:551-660`);
- for a child verified in-guest, `DeferredVerifyPvsAir::eval_deferrals` checks it against the constant when the flag is 2 (`verifier/air.rs:483-490`).

**Where it is checked natively:** for the reader's top proof, `O/crates/verify/src/lib.rs:290-296`.

### R4-1 #4: a proof with no deferrals cannot carry a journal that reflects children

**Severity: none (sound). Confidence: high**, provided Poseidon2 is collision-resistant.

**Is `expected_def_hook_commit` checked when there are no deferrals?** Hazync always runs with `Some(…)`, so the `flag = 0` branch applies:

| | Native (reader) | In-circuit (child) |
|---|---|---|
| `def_hook_commit`, both acc hashes, `depth` forced to zero | `O/crates/verify/src/lib.rs:274-289` | `verifier/air.rs:497-503` |
| `node_idx = 0` | `:301-303` | `:503` |
| Deferral Merkle proofs required | `:305-316` | |
| Deferral address space unchanged between `initial_root` and `final_root` | `O/crates/verify/src/deferral.rs:86-128` (siblings below `address_height` equal; leaf next to the accumulators = `compress(0,0)` in both) | `O/crates/continuations/src/circuit/root/def_paths/air.rs:148-195` (`is_unset` ⇒ node commits equal while inside the deferral address space) |

Any other flag value is refused (`lib.rs:297-299`; in-circuit `air.rs:483-484`). With `None`, any deferral data at all is refused (`lib.rs:317-322`).

**Can a prover claim no deferrals and still reflect children?** No.
- A `CALL` rewrites `input_acc ← π(input_acc, input_commit)`, where the seed is `def_circuit_commit` (`O/docs/vocs/docs/pages/specs/architecture/deferral.mdx:25-38`). That changes the deferral address space, so `flag = 0` cannot be proved after any `CALL`.
- Hazync's `env::verify` always goes through `verify_stark_unchecked`, which does `CALL` then `OUTPUT`. The two exits from this path both fail to produce a proof that passes the journal check:
  - **dry runs:** a dry run is host-selectable (flag bit 1), but `finalize` asserts `!dry` before it reveals anything (`engine/platform/risc0-zkvm/src/lib.rs:209-211`);
  - **no `finalize`:** a guest that never reaches `finalize` reveals nothing, and `pvs = sha256(journal)` then fails.
- The metering build has its own image and a tagged public value (`:217-220`).
- So a "no-deferral" proof whose journal reflects children cannot be made. Under #1, a malicious prover would not need this route anyway.

## What I could not verify

- **Whether a forged DAG can actually be proved end to end (#1).** The verifier sub-circuit takes shape constants from `child_vk` (`S::new(child_vk, …)`). I did not trace every module (proof-shape, GKR and interaction folding, constraint folding) to rule out a constant, such as a per-AIR constraint or node count, that would stop a *useful* forgery. Run the pre-hash-equality experiment above; that is the deciding test.
- **The IR DAG commitment.** I did not check that the verify-stark prover's `get_cached_commit()` equals `baseline.internal_recursive_vk_commit.cached_commit` (same key, same internal params, so probably yes).
- **The exact leaf layout in the `flag = 0` Merkle check,** that is, which cells the `compress(0,0)` leaf covers. I relied on the sibling-equality argument.
- **GPU and CUDA trace generation paths.** Not reviewed; the soundness question is about the AIRs.
- **Hazync's guest build and transpile path.** I did not confirm that every built image goes through `SdkVmConfig::transpiler()`, so that the `def_circuit_commit` seed is in initial memory. A missing seed would fail proving rather than weaken soundness.
- **How `vk_sha256` pins are distributed to readers** beyond `swiftsync-verify`'s compiled-in records.
