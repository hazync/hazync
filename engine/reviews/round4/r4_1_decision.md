# R4-1 #1 decision: the child key's constraint DAG is not pinned. REAL. Fixed on `r4-1-dag-binding`

28.11.2026. Tested on hazync-coord (4 cores, 12-15). OpenVM v2.1.0 at `05f3b73` (**O/**), stark-backend v2.1.0 at `a6b4761` (**S/**).
Branch `r4-1-dag-binding` off `engine/openvm` `f6db3200`. It is not merged.

## Verdict

**The finding is real.** Nothing in the chain pins the constraint DAG that the verify-stark deferral circuit uses to check
a child, apart from the deferral input commitment. Before this branch, Hazync's guest took that commitment from the host
unchecked.

I measured it end to end. An attacker's host verified honest children under a **different** child-key DAG. The parent
proof was produced, and it verifies under the real, pinned key (below).

The fix: the guest folds the input commitment itself from the child's transcript commitment and a constant DAG
commitment. With the fix, the same attack is refused inside the guest.

## Evidence

### 1. The deciding test (the reviewer's experiment, done)

`forged_deferral_prover` (engine/host/src/engine.rs, feature `r41-forge`) starts from the real internal-recursive (IR)
key. It swaps the two operands of one `Add` node (AIR 0, node 123) in the child key's DAG. That is the same polynomial
but a different DAG. It keeps the real `pre_hash` and builds a `DeferredVerifyCpuProver` exactly as
`DeferralAggProver::verify_stark` does. Measured (/root/r41/probe1.log):

| | real child key | modified child key |
|---|---|---|
| verify-stark circuit vk `pre_hash` | `14e9fd4d…32ea664c` | `14e9fd4d…32ea664c` (**EQUAL**) |
| verify-stark circuit vk, all bytes (bitcode) | | **IDENTICAL** |
| child DAG cached commit (`get_cached_commit`) | `de2b4211…a2dee453` | `c20cff58…03981b22` |

So the deferral circuit's own key, and with it `def_circuit_commit`, the def-leaf / def-internal keys and the image id,
cannot tell the two child keys apart. Only the cached commitment differs, and it reaches the chain only through the
fold into the input commitment.

The code says the same:
- the circuit takes only shape data from the child key: `l_skip` and `max_constraint_degree` in
  `BatchConstraintModule::new`, O/crates/recursion/src/batch_constraint/mod.rs:156-200, and per-AIR widths and
  interaction counts in proof-shape;
- with `has_cached`, every DAG node is read from `builder.cached_mains()[0]`
  (O/crates/recursion/src/batch_constraint/expr_eval/symbolic_expression/air.rs:188-213);
- `SingleDeferralCircuitProver::circuit_commit` hashes key commitments only (O/crates/sdk/src/prover/deferral/single_circuit.rs:163-176).

### 2. Proof of concept on the pre-fix pattern

The selftest guest (engine/selftest-guest/src/recursion.rs) still does exactly what the platform guest did before this
branch: `verify_stark_unchecked(input_commit from the host)`, then it checks exe, vm and journal.

The run (/root/r41/r41run.sh, part B):
- built the selftest image on the rt29 keys;
- proved two leaves (value 1 and 2), each honestly;
- proved the node with `HZ_R41_FORGE=1`. The host's verify-stark deferral prover checked both leaves under the
  **modified** child DAG (cached commit `c20cff58…`), and the host passed the guest the input commitments folded with
  that commit.

Result:
- **The node proved** (rc 0, 405.5 s, journal 76 bytes).
- `hzengine verify`, with no forge and the real SDK, accepts the node under the pinned `agg.vk` and the image's baseline:
  `verify: OK (0.09 s), journal 76 bytes sha256 a1d9741c…`.

So a parent proof that verifies under the real key carries children that were checked under a constraint DAG the
attacker chose. The DAG here is equivalent, so the children are still honest. A *relaxed* DAG needs only one more thing:
a prover for the relaxed key. Nothing in the verifier would notice the difference.

The same `hzengine verify` also measured both host-side constant checks passing on an honest path:
- `CHILD_DAG_COMMIT` equals the SDK's `deferral_circuit_cached_commits(0)`;
- `CHILD_DAG_COMMIT` equals the baseline's `internal_recursive_vk_commit.cached_commit`.

I did not prove a relaxed DAG; that needs an IR prover for a relaxed key. I did not run the forged attack against the
**pre-fix product** image, because that would need a pre-fix host with the forge feature. The pre-fix platform guest's
`env::verify` and the selftest guest's `verify_child` do the same thing in the same order (opaque host input commitment,
`verify_stark_unchecked`, then exe / vm / journal checks), so the selftest result carries over.

### 3. The fix holds a real aggregate and refuses the forgery

The script is engine/reviews/round4/r4_1_test.sh, parts C to E.

**The fixed core image** was assembled from the branch and built with the pinned lock on the rt29 keys:
- image id `9bc551f8faade316128eea77e3bf627fd493da6a0de71d0f880e70ad998e06da`;
- exe `6f874061…`;
- vm `00e00077…`, unchanged, as expected.

**Honest run: blocks 1..2 from genesis** through the product host (/root/c8w/host_mainnet). Every in-guest
verification went through the new fold. This checks that the guest's Poseidon2 fold matches OpenVM's bit for bit; a
mismatch would have failed the deferral lookup.

| step | time | children verified in-guest |
|---|---|---|
| b1_trie | 191.5 s | 0 |
| b1_agg | 436.1 s | **1** |
| b2_trie | 187.2 s | 0 |
| b2_agg | 438.4 s | **2** |

- `LZ_PROVE_RANGE_DONE 1..=2 in 1424 s` (4 cores).
- `libzync-verify` on block_1 and block_2: every check `[ok]`, verdict DEMO (expected below the checkpoint), anchor genesis.

**Forged run: block 1 on the fixed image, `HZ_R41_FORGE=1`** (the attacker of section 2):
- b1_trie proved (194.8 s; no children).
- b1_agg was **refused**: `hzengine serve` exited 101. The guest's `CALL` asked for the input commitment it folded
  with the real DAG commitment, and the attacker's deferral state holds only the forged fold. The lookup failed at
  O/crates/vm/src/arch/deferral.rs:63 (`get_input`: `Option::unwrap()` on `None`). No proof was produced
  (`libzync-prove-range` rc 101).
- **This is not merely a host-side lookup failure.** An attacker who also inserted that key would still need a deferral
  proof whose input commitment is the honest fold. That needs a verify-stark proof whose cached commitment is the real
  DAG commitment, so the child must have been checked under the real constraints.

## The fix (branch `r4-1-dag-binding`)

- **Guest** (engine/platform/risc0-zkvm): control chunk 0 now carries each child's **transcript commitment** (`ts_commit`:
  8 canonical BabyBear elements, little-endian), not the folded value. `deferral_input_commit` computes
  `poseidon2_hash_slice(ts_commit || CHILD_DAG_COMMIT)` in-guest. This is OpenVM's fold (InputCommitAir:
  O/crates/continuations/src/circuit/deferral/inner/input/air.rs:127-186; host side O/guest-libs/verify-stark/circuit/src/extension.rs:90-97):
  a rate-8 overwrite sponge over the 16-wide BabyBear Poseidon2 (`default_babybear_poseidon2_16`, which is stark-sdk's
  `poseidon2_perm`), zero initial state, `ts` then the DAG commitment. The guest refuses a non-canonical element.
  The software Poseidon2 comes from plonky3 `=0.4.3`, the version stark-backend v2.1.0 pins. It costs two permutations
  per `env::verify`.
- **`CHILD_DAG_COMMIT`** (src/child_dag.rs, one file used by both guest and host) =
  `[0x11422bde, 0x1b2faf62, 0x57ef3a1c, 0x33da0213, 0x505f1d9a, 0x234c711f, 0x2a51bc65, 0x53e4dea2]`, the measured
  `deferral_circuit_cached_commits(0)` of the rt29 keys.
  - **No circularity.** `DeferralAggProver::verify_stark` derives the IR key from the aggregation and hook parameters
    and a dummy deferral circuit (O/crates/sdk/src/prover/deferral/agg.rs:195-252, 277-307). No guest is involved, so
    the constant does not move with the image. `HZ_GUEST_MEM_BITS` and `HZ_APP_LOG_STACKED_HEIGHT` change only the app
    key, not the IR key.
- **Host**: `raw_results_of` computes each child's `ts_commit` as get_raw_deferral_results does (`ts_commit_of`). It
  checks that `ts_commit` folds to the result's input commitment. It also checks that the SDK's cached commitment and
  every child baseline's `internal_recursive_vk_commit.cached_commit` equal `CHILD_DAG_COMMIT` before it proves. A wrong
  constant therefore fails loudly on the host, and in the guest it can only make proving fail, never accept.
  stream.rs and block.rs write `ts_commit` into the control chunk.
- **Locks**: reproduce/engine-locks.
  - core and handover-verifier: the 3 p3 edges added; core checked with `cargo metadata --locked`.
  - hints, utreexo, utreexo-tip, zeroconf, headers: extended by cargo; 25 packages added, every one at core.Cargo.lock's
    version, none removed.
  - The handover-verifier lock (patched OpenVM tree) was **not** build-checked.
- **Every engine image id moves**: core, its variants and every zAPP, because they all link the platform crate. Records
  and pins need a regeneration. That is the user's call with the merge.
- **Test feature** `r41-forge` (host only, off by default, never in a release build): `HZ_R41_FORGE=1` turns the host
  into the attacker above. It keeps the negative control reproducible.

## Not changed / left open

- **The selftest guest** (M1 test image, not a product image) keeps the vulnerable pattern. Section 2 uses it as the
  demonstration. It also no longer builds with `hzengine build` as it is (`remap_flags`: "no platform path"); the test
  used a copy with a dummy path line. It is not fixed here, because editing it moves its image for no product gain.
- **R4-2 F5 (the cached DAG trace's height)**:
  - **Contents.** The fix pins the committed matrix: the cached commitment must equal `CHILD_DAG_COMMIT`, which is the
    real DAG.
  - **Height.** The commitment does **not** by itself pin the height. A stacked commitment is a Merkle root over a
    matrix of fixed height 2^(l_skip+n_stack) (S/crates/stark-backend/src/prover/stacked_pcs.rs:18-60). The verifier
    takes the layout from the log heights the proof claims (S/crates/stark-backend/src/verifier/mod.rs:180-240). The
    same root can therefore be read at another claimed height whenever the stacked width comes out the same.
  - **What the fix does to F5.** It reduces F5 from "prover-chosen DAG" to "the real DAG's matrix, re-read at a
    prover-chosen height". Each re-reading is a fixed scramble of the real DAG's columns. The attacker cannot shape it,
    but I have not shown that every such scramble fails `SymbolicExpressionAir`'s lookups. The same residue applies to
    every cached DAG in OpenVM's recursion whose commitment is pinned by a constant (the VM path's leaf and IR layers),
    so it is an OpenVM-level property.
  - The reviewer's negative test (claim `log_height ± 1` for `CONSTRAINT_EVAL_AIR_ID` with the honest cached trace)
    remains the way to settle it. It needs a prover-side patch to the stacking layout and is not done here.
- **OpenVM**: their own example guest (O/examples/verify-stark/guest/src/main.rs) takes `input_commit` from stdin in the
  same way. Their SDK documents the fold as the caller's job (O/crates/sdk/src/lib.rs:288-307), and their book's
  statement for `verify_stark` holds only under the DAG inside `input_commit`. This is worth raising upstream, but that
  is the user's call: nothing was posted or sent.
