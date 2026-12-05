// EXPERIMENT (branch exp/security-128): how far the per-circuit soundness of each proving layer can be raised by
// parameters alone, and the cheapest way there, by stark-backend v2.1.0's own SoundnessCalculator.
//
// For every verifying key of a keys dir (the app VM, leaf, internal, internal recursive, deferral circuits, hook) it
// keeps the circuit (AIRs, constraints, interactions, columns: calculate_from_vk reads them from the key) and swaps
// the parameters for each point of a grid: log_blowup, WHIR proximity regime, k_whir, query-phase grinding, and the
// query target T; the other grinding knobs (folding, mu, LogUp) are raised to the least value that brings their
// component to T (at most 30 bits: a grind is one BabyBear `sample_bits`, < 31 bits). Note: for the recursion layers
// a parameter change also changes the circuit (the verifier of a child with more queries is bigger), so the figures
// for those are an estimate until the new keys are measured with examples/soundness.rs.
//
//   cargo run --release --example security_sweep -- <keys dir> [targets, default 100,104,106,108,110,112,120,128]
//   HZ_SWEEP_QPOW=20 restricts the query-phase grinding to production's 20 bits.
#[path = "../src/security.rs"]
#[allow(dead_code)]
mod security;

use openvm_sdk::{fs::read_object_from_file, keygen::SdkCachedProvingKey, SC};
use openvm_sdk_config::SdkVmConfig;
use openvm_stark_backend::{keygen::types::MultiStarkVerifyingKey, soundness::SoundnessCalculator, WhirProximityStrategy};
use security::{rebuild, Knobs};

const MAX_POW: usize = 30;

/// HZ_SWEEP_QPOW (comma-separated): the query-phase grinding values to try (default 20,25,30). 20 is production's.
fn qpows() -> Vec<usize> {
    std::env::var("HZ_SWEEP_QPOW").unwrap_or("20,25,30".into()).split(',').map(|v| v.parse().expect("HZ_SWEEP_QPOW")).collect()
}

struct Row {
    k: Knobs,
    s: SoundnessCalculator,
    queries: Vec<usize>,
}

fn calc(vk: &MultiStarkVerifyingKey<SC>, k: &Knobs) -> (SoundnessCalculator, Vec<usize>) {
    let mut v = vk.clone();
    v.inner.params = rebuild(&vk.inner.params, k);
    let q = v.inner.params.whir.rounds.iter().map(|r| r.num_queries).collect();
    (SoundnessCalculator::calculate_from_vk(&v), q)
}

/// Least grinding on folding / mu / LogUp so those components reach `t` (each capped at MAX_POW).
fn tune(vk: &MultiStarkVerifyingKey<SC>, mut k: Knobs, t: f64) -> Row {
    k.folding_pow = 0;
    k.mu_pow = 0;
    k.logup_pow = 0;
    loop {
        let (s, _) = calc(vk, &k);
        let mut moved = false;
        if s.logup_bits < t && k.logup_pow < MAX_POW { k.logup_pow += 1; moved = true; }
        if s.whir_details.mu_batching_bits < t && k.mu_pow < MAX_POW { k.mu_pow += 1; moved = true; }
        if s.whir_details.fold_rbr_bits < t && k.folding_pow < MAX_POW { k.folding_pow += 1; moved = true; }
        if !moved {
            let (s, queries) = calc(vk, &k);
            return Row { k, s, queries };
        }
    }
}

fn prox(p: &WhirProximityStrategy) -> String {
    match p {
        WhirProximityStrategy::UniqueDecoding => "UD".into(),
        WhirProximityStrategy::ListDecoding { m } => format!("LD{m}"),
        WhirProximityStrategy::SplitUniqueList { m, list_start_round } => format!("S{m}@{list_start_round}"),
    }
}

fn line(tag: &str, r: &Row) -> String {
    let s = &r.s;
    let w = &s.whir_details;
    format!(
        "{tag:<10} blowup {} {:<4} k {} qpow {:>2} T {:>3} | fold {:>2} mu {:>2} logup {:>2} | queries {:?} (sum {}) | total {:.1} \
         (logup {:.1} gkr {:.1}/{:.1} zc {:.1} batch {:.1} stacked {:.1} whir {:.1} [mu {:.1} fold {:.1} ood {:.1} shift {:.1} query {:.1} gamma {:.1}])",
        r.k.log_blowup, prox(&r.k.proximity), r.k.k_whir, r.k.query_pow, r.k.query_target, r.k.folding_pow, r.k.mu_pow,
        r.k.logup_pow, r.queries, r.queries.iter().sum::<usize>(), s.total_bits, s.logup_bits, s.gkr_sumcheck_bits,
        s.gkr_batching_bits, s.zerocheck_sumcheck_bits, s.constraint_batching_bits, s.stacked_reduction_bits, s.whir_bits,
        w.mu_batching_bits, w.fold_rbr_bits, w.ood_rbr_bits, w.shift_rbr_bits, w.query_bits, w.gamma_batching_bits)
}

/// Cost order: prover work grows ~2x per blowup step (every committed trace is extended 2^log_blowup times), and a
/// larger k_whir changes the recursion circuit; then the total opened queries (proof size, recursive verifier size),
/// then the grinding.
fn cost(r: &Row, base_blowup: usize) -> (usize, usize, usize, usize) {
    (r.k.log_blowup - base_blowup, r.k.k_whir.abs_diff(4), r.queries.iter().sum(),
     r.k.folding_pow.max(r.k.mu_pow).max(r.k.logup_pow).max(r.k.query_pow))
}

fn sweep(name: &str, vk: &MultiStarkVerifyingKey<SC>, targets: &[usize]) {
    let base = &vk.inner.params;
    let (s0, q0) = (SoundnessCalculator::calculate_from_vk(vk), base.whir.rounds.iter().map(|r| r.num_queries).collect());
    println!("== {name}: log_stacked_height {} l_skip {} w_stack {}", base.log_stacked_height(), base.l_skip, base.w_stack);
    println!("{}", line("production", &Row { k: Knobs::of(base, 100), s: s0, queries: q0 }));
    let mut rows = vec![];
    for blowup in base.log_blowup..=base.log_blowup + 2 {
        for p in [WhirProximityStrategy::UniqueDecoding, WhirProximityStrategy::ListDecoding { m: 1 },
                  WhirProximityStrategy::ListDecoding { m: 2 }, WhirProximityStrategy::ListDecoding { m: 3 }] {
            // list decoding needs rho < (2m/(2m+1))^2 ... the calculator asserts on bad (rate, m); skip those
            if matches!(p, WhirProximityStrategy::ListDecoding { .. }) && blowup < 2 { continue; }
            for kw in [4usize, 5, 6] {
                for qpow in qpows() {
                    for &t in targets {
                        let k = Knobs { log_blowup: blowup, proximity: p, query_target: t, query_pow: qpow,
                                        folding_pow: 0, mu_pow: 0, logup_pow: 0, k_whir: kw };
                        let r = std::panic::catch_unwind(|| tune(vk, k, t as f64));
                        if let Ok(r) = r { rows.push(r); }
                    }
                }
            }
        }
    }
    let best = rows.iter().map(|r| r.s.total_bits).fold(0.0f64, f64::max);
    let best_k4 = rows.iter().filter(|r| r.k.k_whir == 4).map(|r| r.s.total_bits).fold(0.0f64, f64::max);
    println!("ceiling over the grid: {best:.2} bits (k_whir 4 only: {best_k4:.2})");
    for &t in targets {
        for (label, k4) in [("k4", true), ("any k", false)] {
            let mut ok: Vec<&Row> = rows.iter().filter(|r| r.s.total_bits >= t as f64 - 1e-9 && (!k4 || r.k.k_whir == 4)).collect();
            ok.sort_by_key(|r| cost(r, base.log_blowup));
            match ok.first() {
                Some(r) => println!("{}", line(&format!(">={t} {label}"), r)),
                None => println!(">={t} {label:<5} unreachable"),
            }
        }
    }
    // the cheapest config at the k=4 ceiling (rounded down to 0.1)
    let cap = (best_k4 * 10.0).floor() / 10.0;
    let mut ok: Vec<&Row> = rows.iter().filter(|r| r.k.k_whir == 4 && r.s.total_bits >= cap - 1e-9).collect();
    ok.sort_by_key(|r| cost(r, base.log_blowup));
    if let Some(r) = ok.first() { println!("{}", line("k4-ceiling", r)); }
    println!();
}

fn main() {
    let dir = std::path::PathBuf::from(std::env::args().nth(1).expect("security_sweep <keys dir> [targets]"));
    let targets: Vec<usize> = std::env::args().nth(2).unwrap_or("100,104,106,108,110,112,120,128".into())
        .split(',').map(|t| t.parse().expect("target")).collect();
    std::panic::set_hook(Box::new(|_| {}));
    let pk: SdkCachedProvingKey<SdkVmConfig> = read_object_from_file(dir.join("sdk.pk")).expect("sdk.pk");
    sweep("app VM", &pk.app_pk.app_vm_pk.vm_pk.get_vk(), &targets);
    sweep("leaf", &pk.agg_pk.prefix.leaf.get_vk(), &targets);
    sweep("internal (for leaf)", &pk.agg_pk.prefix.internal_for_leaf.get_vk(), &targets);
    sweep("internal recursive", &pk.agg_pk.internal_recursive.get_vk(), &targets);
    if let Some(d) = &pk.deferral_pk {
        for (i, c) in d.circuits.iter().enumerate() {
            sweep(&format!("deferral circuit {i}: leaf"), &c.agg_prefix_pk.leaf.get_vk(), &targets);
        }
        sweep("deferral hook", &d.def_hook_pk.get_vk(), &targets);
    }
}
