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
pub const CHILD_DAG_COMMIT_PRODUCTION: [u32; 8] =
    [0x11422bde, 0x1b2faf62, 0x57ef3a1c, 0x33da0213, 0x505f1d9a, 0x234c711f, 0x2a51bc65, 0x53e4dea2];

// EXPERIMENT ONLY (branch exp/security-128): the same commitment under engine/host/src/security.rs's "exp-max"
// parameters (HZ_SECURITY_PROFILE=exp-max; `hzengine child-dag` on keys made with HZ_GUEST_MEM_BITS=29). The guest takes it when built
// with `--cfg hz_exp_security` (hzengine build adds the flag under that profile); never in a release.
pub const CHILD_DAG_COMMIT_EXP_SECURITY: [u32; 8] =
    [0x3a3fd7c9, 0x77c262a4, 0x44794704, 0x291a9409, 0x05c77c80, 0x76d7f947, 0x2d401b7d, 0x4f25c540];

#[cfg(not(hz_exp_security))]
pub const CHILD_DAG_COMMIT: [u32; 8] = CHILD_DAG_COMMIT_PRODUCTION;
#[cfg(hz_exp_security)]
pub const CHILD_DAG_COMMIT: [u32; 8] = CHILD_DAG_COMMIT_EXP_SECURITY;
