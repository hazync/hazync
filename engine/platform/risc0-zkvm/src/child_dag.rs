// Shared by the guest (this crate) and the host (engine/host/src/engine.rs, #[path]): plain Rust, no imports.
//
// The commitment to the constraint DAG of the child key the verify-stark deferral circuit checks a child proof under
// (OpenVM's internal-recursive key; review R4-1 #1). The circuit reads that DAG from a CACHED trace the prover commits
// per proof, so no key pins it; the def-leaf folds its commitment into the deferral input commitment,
//   input_commit = poseidon2_hash_slice(ts_commit || CHILD_DAG_COMMIT)
// (OpenVM InputCommitAir; host side get_raw_deferral_results), and the guest computes that fold itself with this
// constant, so a child verified under any other constraint set names a deferral the guest never asks for.
//
// It depends on the aggregation and hook parameters only (DeferralAggProver::verify_stark derives the key from a dummy
// deferral circuit), not on any guest, so it is no circularity in the image id. The host checks it against the SDK's
// Sdk::deferral_circuit_cached_commits(0) and every child's baseline internal_recursive_vk_commit.cached_commit before
// it proves; a wrong value here makes proving fail, never accept. 8 BabyBear elements, canonical.
pub const CHILD_DAG_COMMIT: [u32; 8] = [0, 0, 0, 0, 0, 0, 0, 0];
