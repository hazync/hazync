//! EXPERIMENT ONLY (branch exp/security-128; never a release): the proof system's parameters per proving layer,
//! switchable by HZ_SECURITY_PROFILE so the cost of a higher per-circuit soundness target can be measured.
//!
//!   unset / "production"  OpenVM's production functions, exactly as main builds (about 100 bits per circuit):
//!                         app_params_with_100_bits_security(h), AggregationSystemParams::default() (leaf, internal),
//!                         hook_params_with_100_bits_security(). Keys and image ids are main's.
//!   "exp-max"             the experiment: per layer, the highest round-by-round soundness stark-backend v2.1.0's
//!                         calculator credits on BabyBear^4, reached the cheapest way (EXP_* below; the derivation is
//!                         engine/results/security_128/RESULTS.md, from examples/security_sweep.rs).
//!
//! The parameters are part of every verifying key, so "exp-max" gives different keys, a different vm commitment, a
//! different CHILD_DAG_COMMIT (the guest must be built with `--cfg hz_exp_security`, which `build` adds under this
//! profile) and so a different image id. A proof made under one profile never verifies under the other's key.
use openvm_sdk::config::AggregationSystemParams;
use openvm_stark_backend::{SystemParams, WhirProximityStrategy};
use openvm_stark_sdk::config::{
    app_params_with_100_bits_security, hook_params_with_100_bits_security, WHIR_MAX_LOG_FINAL_POLY_LEN,
};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Profile {
    Production,
    ExpMax,
}

pub fn profile() -> Profile {
    match std::env::var("HZ_SECURITY_PROFILE").as_deref() {
        Err(_) | Ok("") | Ok("production") => Profile::Production,
        Ok("exp-max") => Profile::ExpMax,
        Ok(other) => panic!("HZ_SECURITY_PROFILE {other:?}: expected production or exp-max"),
    }
}

/// The knobs a layer's parameters are rebuilt from. Everything else (l_skip, n_stack, w_stack, the constraint degree,
/// LogUp's interaction bound and message length) stays the production value: those are fixed by OpenVM's circuits.
#[derive(Clone, Copy, Debug)]
pub struct Knobs {
    pub log_blowup: usize,
    pub proximity: WhirProximityStrategy,
    /// The bits the WHIR query count is chosen for (SystemParams::new's `security_bits`, which subtracts query_pow).
    pub query_target: usize,
    pub query_pow: usize,
    pub folding_pow: usize,
    pub mu_pow: usize,
    pub logup_pow: usize,
    pub k_whir: usize,
}

impl Knobs {
    pub fn of(p: &SystemParams, query_target: usize) -> Self {
        Knobs {
            log_blowup: p.log_blowup,
            proximity: p.whir.proximity,
            query_target,
            query_pow: p.whir.query_phase_pow_bits,
            folding_pow: p.whir.folding_pow_bits,
            mu_pow: p.whir.mu_pow_bits,
            logup_pow: p.logup.pow_bits,
            k_whir: p.whir.k,
        }
    }
}

/// `base` with the knobs replaced, through the same constructor the production functions use (SystemParams::new).
pub fn rebuild(base: &SystemParams, k: &Knobs) -> SystemParams {
    let mut logup = base.logup.clone();
    logup.pow_bits = k.logup_pow;
    SystemParams::new(
        k.log_blowup,
        base.l_skip,
        base.n_stack,
        base.w_stack,
        WHIR_MAX_LOG_FINAL_POLY_LEN,
        k.folding_pow,
        k.mu_pow,
        k.proximity,
        k.query_target,
        logup,
        base.max_constraint_degree,
        k.query_pow,
        k.k_whir,
    )
}

// The experiment's knobs per layer: each layer at the highest total the calculator credits with k_whir = 4, the
// production blowup and production query-phase grinding (20 bits), i.e. only more queries and more grinding in the
// earlier rounds (folding, mu, LogUp), and the internal and hook layers moved to unique decoding (under list decoding
// their out-of-domain term, which no grinding protects, stays lower). The ceiling is set by WHIR's OOD term,
// |F_ext| - (log_stacked_height - k_whir) + 1 = 124.6 - (h - 4): 104.6 (app, h 24), 107.6 (leaf, 21), 109.6
// (internal, 19), 108.6 (hook, 20). From `HZ_SWEEP_QPOW=20 security_sweep <published core keys>` (k4-ceiling rows).
pub const EXP_APP: Knobs = Knobs {
    log_blowup: 1, proximity: WhirProximityStrategy::UniqueDecoding, query_target: 105, query_pow: 20,
    folding_pow: 6, mu_pow: 18, logup_pow: 21, k_whir: 4,
};
pub const EXP_LEAF: Knobs = Knobs {
    log_blowup: 2, proximity: WhirProximityStrategy::UniqueDecoding, query_target: 108, query_pow: 20,
    folding_pow: 7, mu_pow: 19, logup_pow: 24, k_whir: 4,
};
pub const EXP_INTERNAL: Knobs = Knobs {
    log_blowup: 3, proximity: WhirProximityStrategy::UniqueDecoding, query_target: 109, query_pow: 20,
    folding_pow: 7, mu_pow: 17, logup_pow: 25, k_whir: 4,
};
pub const EXP_HOOK: Knobs = Knobs {
    log_blowup: 2, proximity: WhirProximityStrategy::UniqueDecoding, query_target: 109, query_pow: 20,
    folding_pow: 7, mu_pow: 14, logup_pow: 25, k_whir: 4,
};

pub fn app_params(log_stacked_height: usize) -> SystemParams {
    let base = app_params_with_100_bits_security(log_stacked_height);
    match profile() {
        Profile::Production => base,
        Profile::ExpMax => rebuild(&base, &EXP_APP),
    }
}

pub fn agg_params() -> AggregationSystemParams {
    let base = AggregationSystemParams::default();
    match profile() {
        Profile::Production => base,
        Profile::ExpMax => AggregationSystemParams {
            leaf: rebuild(&base.leaf, &EXP_LEAF),
            internal: rebuild(&base.internal, &EXP_INTERNAL),
        },
    }
}

pub fn hook_params() -> SystemParams {
    let base = hook_params_with_100_bits_security();
    match profile() {
        Profile::Production => base,
        Profile::ExpMax => rebuild(&base, &EXP_HOOK),
    }
}

/// Extra guest rustc flags for this profile (the guest's child_dag.rs constant).
pub fn guest_rustc_flags() -> Vec<String> {
    match profile() {
        Profile::Production => vec![],
        Profile::ExpMax => vec!["--cfg".into(), "hz_exp_security".into()],
    }
}
