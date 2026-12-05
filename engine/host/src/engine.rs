//! The SDK, keys, guest build, proving with child proofs, and verification.
use std::{path::Path, slice, sync::Arc};

use eyre::{ensure, eyre, Result, WrapErr};
use openvm_build::GuestOptions;
use openvm_sdk::{
    config::{AggregationSystemParams, AppConfig},
    fs::{read_from_file_json, read_object_from_file, write_object_to_file, write_to_file_json},
    keygen::SdkCachedProvingKey,
    openvm_circuit::arch::instructions::exe::VmExe,
    prover::DeferralAggProver,
    types::{VerificationBaselineJson, VersionedVmStarkProof},
    DeferralInput, Sdk, StdIn, F, SC,
};
use openvm_sdk_config::{deferral::SupportedDeferral, SdkVmConfig};
use openvm_stark_backend::keygen::types::MultiStarkVerifyingKey;
use openvm_stark_sdk::config::MAX_APP_LOG_STACKED_HEIGHT;
// EXPERIMENT (exp/security-128): every layer's parameters come from security.rs (HZ_SECURITY_PROFILE)
use crate::security::{app_params, hook_params};
use openvm_verify_stark_circuit::extension::get_raw_deferral_results;
use openvm_verify_stark_host::{
    vk::{VerificationBaseline, VmStarkVerifyingKey},
    VmStarkProof,
};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

/// The extensions Hazync's consensus code needs: RV32IM, I/O, SHA-256, and secp256k1 (field p, order n, curve).
/// Deferral is added on top in `sdk_config`.
pub const BASE_CONFIG: &str = r#"
[app_vm_config.rv32i]
[app_vm_config.rv32m]
[app_vm_config.io]
[app_vm_config.sha2]
[app_vm_config.modular]
supported_moduli = ["115792089237316195423570985008687907853269984665640564039457584007908834671663", "115792089237316195423570985008687907852837564279074904382605163141518161494337"]
[[app_vm_config.ecc.supported_curves]]
struct_name = "Secp256k1Point"
modulus = "115792089237316195423570985008687907853269984665640564039457584007908834671663"
scalar = "115792089237316195423570985008687907852837564279074904382605163141518161494337"
a = "0"
b = "7"
"#;

/// Index of the verify-stark deferral circuit (the only one); the guest's `recursion::VERIFY_STARK`.
pub const VERIFY_STARK_DEF_IDX: usize = 0;

/// The child-key DAG commitment the guest folds into every deferral input commitment (review R4-1 #1): the platform
/// crate's constant, the same source file.
#[allow(dead_code)]
#[path = "../../platform/risc0-zkvm/src/child_dag.rs"]
mod child_dag;
pub use child_dag::{CHILD_DAG_COMMIT_EXP_SECURITY, CHILD_DAG_COMMIT_PRODUCTION};

/// The guest's CHILD_DAG_COMMIT under this run's security profile (child_dag.rs carries both; the guest picks by
/// `--cfg hz_exp_security`, which `build` passes under the experiment profile).
pub fn child_dag_commit() -> [u32; 8] {
    match crate::security::profile() {
        crate::security::Profile::Production => CHILD_DAG_COMMIT_PRODUCTION,
        crate::security::Profile::ExpMax => CHILD_DAG_COMMIT_EXP_SECURITY,
    }
}

fn digest_of(words: [u32; 8]) -> openvm_stark_sdk::config::baby_bear_poseidon2::Digest {
    use openvm_stark_backend::p3_field::PrimeCharacteristicRing;
    words.map(F::from_u32)
}

fn digest_bytes(d: &[F]) -> Vec<u8> {
    use openvm_stark_backend::p3_field::PrimeField32;
    d.iter().flat_map(|f| f.as_canonical_u32().to_le_bytes()).collect()
}

/// A child's transcript commitment, exactly as openvm-verify-stark-circuit's get_raw_deferral_results derives it
/// before folding (the verify-stark circuit's public `input_commit`): the native verifier's final sponge state,
/// compressed. Verifies the proof as it goes.
fn ts_commit_of(vk: &VmStarkVerifyingKey, proof: &VmStarkProof) -> Result<openvm_stark_sdk::config::baby_bear_poseidon2::Digest> {
    use openvm_stark_backend::TranscriptHistory;
    use openvm_stark_sdk::config::baby_bear_poseidon2::{default_duplex_sponge_recorder, poseidon2_compress_with_capacity};
    let config = SC::default_from_params(vk.mvk.inner.params.clone());
    let mut ts = default_duplex_sponge_recorder();
    openvm_stark_backend::verifier::verify(&config, &vk.mvk, &proof.inner, &mut ts)?;
    let st = *ts.into_log().perm_results().last().ok_or_else(|| eyre!("empty transcript"))?;
    Ok(poseidon2_compress_with_capacity(st[..8].try_into().unwrap(), st[8..].try_into().unwrap()).0)
}

/// TEST ONLY (feature r41-forge, review R4-1 #1 negative control): HZ_R41_FORGE=1 makes this host an attacker's. Its
/// verify-stark deferral prover checks children under a child key whose constraint DAG differs from the real one
/// (one Add node's operands swapped: the same polynomial, a different DAG and so a different cached commitment), with
/// the real key's pre-hash and everything else unchanged. The verify-stark circuit's own key is unchanged (checked), so
/// its proofs aggregate as before; only the cached commitment folded into each input commitment moves.
#[cfg(feature = "r41-forge")]
pub fn forged_deferral_prover(memory_dimensions: openvm_sdk::openvm_circuit::system::memory::dimensions::MemoryDimensions,
    num_user_pvs: usize) -> Result<DeferralAggProver> {
    use openvm_stark_backend::air_builders::symbolic::SymbolicExpressionNode;
    use openvm_verify_stark_circuit::prover::{DeferredVerifyCpuCircuitProver, DeferredVerifyCpuProver};
    let mut dap = DeferralAggProver::verify_stark(&agg_params(), hook_params(), memory_dimensions, num_user_pvs);
    let irp = &dap.agg_prover.internal_recursive_prover;
    let ir_vk = irp.get_vk();
    let ir_cc = irp.get_self_vk_pcs_data().ok_or_else(|| eyre!("no IR pcs data"))?.commitment.into();
    let hook = dap.agg_prover.vm_or_hook_commit();
    let mut v = ir_vk.as_ref().clone();
    let mut done = None;
    'outer: for (a, avk) in v.inner.per_air.iter_mut().enumerate() {
        for (n, node) in avk.symbolic_constraints.constraints.nodes.iter_mut().enumerate() {
            if let SymbolicExpressionNode::Add { left_idx, right_idx, .. } = node {
                if left_idx != right_idx {
                    std::mem::swap(left_idx, right_idx);
                    done = Some((a, n));
                    break 'outer;
                }
            }
        }
    }
    let (a, n) = done.ok_or_else(|| eyre!("no Add node to swap"))?;
    let forged = DeferredVerifyCpuProver::new::<openvm_stark_sdk::config::baby_bear_poseidon2::BabyBearPoseidon2CpuEngine>(
        Arc::new(v), ir_cc, agg_params().internal, memory_dimensions, num_user_pvs, Some(hook.into()), VERIFY_STARK_DEF_IDX);
    let mdcp = Arc::get_mut(&mut dap.multi_deferral_circuit_prover).ok_or_else(|| eyre!("deferral prover shared"))?;
    let real = &mdcp.single_circuit_provers[VERIFY_STARK_DEF_IDX].def_circuit_prover;
    let (real_vk, forged_vk) = (real.get_vk(), forged.get_vk());
    let real_cc = real.cached_commits();
    eprintln!("R41 forge: swapped Add operands at air {a} node {n} of the child (internal-recursive) key");
    eprintln!("R41 forge: verify-stark circuit vk pre_hash real {} forged {} -> {}",
        hex::encode(digest_bytes(&real_vk.pre_hash)), hex::encode(digest_bytes(&forged_vk.pre_hash)),
        if real_vk.pre_hash == forged_vk.pre_hash { "EQUAL" } else { "DIFFERENT" });
    let same_vk = bitcode::serialize(real_vk.as_ref())? == bitcode::serialize(forged_vk.as_ref())?;
    eprintln!("R41 forge: verify-stark circuit vk bytes {}", if same_vk { "IDENTICAL" } else { "DIFFERENT" });
    eprintln!("R41 forge: child DAG cached commit real {} forged {}",
        hex::encode(digest_bytes(&Into::<openvm_stark_sdk::config::baby_bear_poseidon2::Digest>::into(real_cc[0].clone()))),
        hex::encode(digest_bytes(&forged.get_cached_commit())));
    mdcp.single_circuit_provers[VERIFY_STARK_DEF_IDX].def_circuit_prover = Box::new(DeferredVerifyCpuCircuitProver::new(forged));
    Ok(dap)
}

/// The image as the guest sees it: the (exe, vm) commitments a verify_stark call returns for its proofs.
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub struct Image {
    pub exe: String,
    pub vm: String,
}

impl Image {
    pub fn exe_bytes(&self) -> [u8; 32] {
        hex::decode(&self.exe).unwrap().try_into().unwrap()
    }
    pub fn vm_bytes(&self) -> [u8; 32] {
        hex::decode(&self.vm).unwrap().try_into().unwrap()
    }
}

/// HZ_LEAF_CHILDREN (app segment proofs per leaf proof, OpenVM's default and maximum 4) and HZ_INTERNAL_CHILDREN
/// (proofs per internal proof, default and maximum 3): prover-side only. Each layer's GPU memory peak grows with the
/// proofs it verifies at once (results/gpu_a40_memory), so a small card uses fewer. None: both unset.
fn tree_config_from_env() -> Result<Option<openvm_sdk::config::AggregationTreeConfig>> {
    let get = |k: &str| std::env::var(k).ok().and_then(|v| v.parse::<usize>().ok());
    let (leaf, internal) = (get("HZ_LEAF_CHILDREN"), get("HZ_INTERNAL_CHILDREN"));
    if leaf.is_none() && internal.is_none() { return Ok(None); }
    let mut t = openvm_sdk::config::AggregationTreeConfig::default();
    if let Some(n) = leaf {
        ensure!((1..=openvm_sdk::config::MAX_NUM_CHILDREN_LEAF).contains(&n), "HZ_LEAF_CHILDREN {n} outside 1..=4");
        t.num_children_leaf = n;
    }
    if let Some(n) = internal {
        ensure!((2..=openvm_sdk::config::MAX_NUM_CHILDREN_INTERNAL).contains(&n), "HZ_INTERNAL_CHILDREN {n} outside 2..=3");
        t.num_children_internal = n;
    }
    Ok(Some(t))
}

fn agg_params() -> AggregationSystemParams {
    crate::security::agg_params()
}

/// A fresh SDK: the self-recursive deferral setup and the VM config built on it.
fn new_sdk() -> Result<(Sdk, SdkVmConfig)> {
    let mut vm_config = SdkVmConfig::from_toml(BASE_CONFIG).wrap_err("base config")?;
    // The SDK's default system config, as OpenVM's own examples build it: it reserves the deferral address space's
    // cells, which a TOML without a [system] table leaves at zero (deferral's initial memory then has nowhere to go).
    vm_config.system = Default::default();
    // The guest's address space (OpenVM's 2^29 by default). HZ_GUEST_MEM_BITS (keygen only; it is in the keys, so it
    // changes the image id): every segment proof puts the whole space on the GPU as a dense image with its Merkle tree
    // (+4.5 GiB at 29, "set initial memory", results/gpu_a40_memory), so a smaller space lowers the memory floor. The
    // guest's openvm-platform MEM_BITS must be the same, so its allocator stops at the same limit.
    if let Some(bits) = std::env::var("HZ_GUEST_MEM_BITS").ok().and_then(|v| v.parse::<usize>().ok()) {
        ensure!((24..=29).contains(&bits), "HZ_GUEST_MEM_BITS {bits} outside 24..=29");
        let mc = &mut vm_config.system.config.memory_config;
        mc.pointer_max_bits = bits;
        mc.addr_spaces[openvm_sdk::openvm_circuit::arch::instructions::riscv::RV32_MEMORY_AS as usize].num_cells = 1 << bits;
        eprintln!("guest address space: 2^{bits} bytes");
    }
    let memory_dimensions = vm_config.system.config.memory_config.memory_dimensions();
    let num_user_pvs = vm_config.system.config.num_public_values;
    let agg = agg_params();
    let deferral_agg_prover =
        DeferralAggProver::verify_stark(&agg, hook_params(), memory_dimensions, num_user_pvs);
    vm_config.deferral = Some(
        deferral_agg_prover
            .multi_deferral_circuit_prover
            .make_config(vec![SupportedDeferral::VerifyStark]),
    );
    let vm_config = vm_config.optimize();
    // The app proofs' stacked height (all traces are committed in columns of 2^h rows): OpenVM's 24 by default.
    // HZ_APP_LOG_STACKED_HEIGHT (keygen only; it is in the keys, so it changes the image id): a smaller height lowers
    // the GPU memory floor (~6.6 GB at 24, results/gpu_a40_memory) at the cost of more, smaller segments.
    let h = std::env::var("HZ_APP_LOG_STACKED_HEIGHT").ok().and_then(|v| v.parse::<usize>().ok()).unwrap_or(MAX_APP_LOG_STACKED_HEIGHT);
    ensure!((16..=MAX_APP_LOG_STACKED_HEIGHT).contains(&h), "HZ_APP_LOG_STACKED_HEIGHT {h} outside 16..={MAX_APP_LOG_STACKED_HEIGHT}");
    if h != MAX_APP_LOG_STACKED_HEIGHT { eprintln!("app log stacked height: {h}"); }
    let app_params = app_params(h);
    eprintln!("security profile: {:?}", crate::security::profile());
    let sdk = Sdk::builder()
        .app_config(AppConfig::new(vm_config.clone(), app_params))
        .agg_params(agg)
        .deferral_agg_prover(deferral_agg_prover)
        .build()?;
    Ok((sdk, vm_config))
}

pub fn keygen(dir: &Path) -> Result<()> {
    std::fs::create_dir_all(dir)?;
    let t = std::time::Instant::now();
    let (sdk, vm_config) = new_sdk()?;
    let _ = sdk.app_keygen();
    let _ = sdk.agg_pk();
    let cached: SdkCachedProvingKey<SdkVmConfig> = sdk.cached_proving_key()?;
    write_object_to_file(dir.join("sdk.pk"), cached)?;
    std::fs::write(dir.join("openvm.toml"), vm_config.to_toml()?)?;
    write_object_to_file(dir.join("agg.vk"), sdk.agg_vk().as_ref().clone())?;
    eprintln!("keygen: {:.1} s", t.elapsed().as_secs_f64());
    Ok(())
}

/// Memory of the GPU this process proves on, GiB (the first of CUDA_VISIBLE_DEVICES, via nvidia-smi). None on a CPU
/// build or without nvidia-smi.
pub fn gpu_mem_gib() -> Option<f64> {
    if !cfg!(feature = "cuda") {
        return None;
    }
    let dev = std::env::var("CUDA_VISIBLE_DEVICES").ok().and_then(|v| v.split(',').next().map(str::to_string)).unwrap_or_else(|| "0".into());
    let o = std::process::Command::new("nvidia-smi").args(["--query-gpu=memory.total", "--format=csv,noheader,nounits", "-i", &dev]).output().ok()?;
    let mib: f64 = String::from_utf8_lossy(&o.stdout).trim().lines().next()?.trim().parse().ok()?;
    Some(mib / 1024.0)
}

/// GPUs visible to this process: HZ_GPUS, else nvidia-smi's count (within CUDA_VISIBLE_DEVICES when set). 1 on CPU.
pub fn gpu_count() -> usize {
    if let Some(n) = std::env::var("HZ_GPUS").ok().and_then(|v| v.parse::<usize>().ok()) {
        return n.max(1);
    }
    if !cfg!(feature = "cuda") {
        return 1;
    }
    if let Ok(v) = std::env::var("CUDA_VISIBLE_DEVICES") {
        return v.split(',').filter(|x| !x.trim().is_empty()).count().max(1);
    }
    std::process::Command::new("nvidia-smi").arg("-L").output().ok()
        .map(|o| String::from_utf8_lossy(&o.stdout).lines().filter(|l| l.starts_with("GPU ")).count())
        .unwrap_or(1).max(1)
}

/// The cards the defaults below were measured on (A6000, 48 GB: results/gpu_a6000_tuning) and anything larger.
const BIG_CARD_GIB: f64 = 40.0;

/// How many provers share one GPU by default: 3 on a card of 40 GiB or more (976,379: 240 s with 1, 194 s with 2,
/// 183 s with 3 on an A6000; one prover's host work overlaps another's GPU work), else 1 (unmeasured).
pub fn default_gpu_share() -> usize {
    match gpu_mem_gib() { Some(m) if m >= BIG_CARD_GIB => 3, _ => 1 }
}

/// HZ_GPU_SHARE: how many provers this process shares its GPU with, itself included (set by whoever starts them:
/// prove-block --workers, the product host's engine pool). Default 1.
pub fn gpu_share() -> usize {
    std::env::var("HZ_GPU_SHARE").ok().and_then(|v| v.parse().ok()).unwrap_or(1).max(1)
}

/// The segment cap, GiB. HZ_SEG_MEM_GB when set. Else, on a card of 40 GiB or more: memory / share - 4, at most 24
/// (A6000: 24 alone, 20 for two, 12 for three — each the measured setting; 32 makes the prover refuse its own trace,
/// "nonzero root sum"). On a smaller GPU: memory / share - 7, at least 4 (GTX 1080 Ti, 11 GiB, Windows, 28.11.2026:
/// OpenVM's default cap ran block 976,379's chunk provers out of memory; 4 GiB proved it with ~6.5-7.2 GiB in use, so a
/// segment needs roughly its cap plus 3 GiB, and WDDM keeps part of the card; 16-32 GiB cards: not yet measured).
/// CPU (no GPU): [`cpu_seg_cap_gib`] from the machine's available memory.
pub fn seg_cap_gib(share: usize) -> Option<usize> {
    if let Some(gb) = std::env::var("HZ_SEG_MEM_GB").ok().and_then(|v| v.parse::<usize>().ok()) {
        return Some(gb);
    }
    let Some(m) = gpu_mem_gib() else { return cpu_seg_cap_gib(share) };
    // nvidia-smi gives an A6000 as 49,140 MiB (47.99 GiB): round, so 3 provers get the measured 12, not 11
    let per = (m / share as f64).round() as usize;
    if m >= BIG_CARD_GIB {
        Some(per.saturating_sub(4).clamp(4, 24))
    } else {
        Some(per.saturating_sub(7).max(4))
    }
}

/// A CPU prove's peak memory at segment cap `cap` GiB, predicted from engine/results/cpu_segment_cap (29.11.2026, 4
/// cores): a 50-block utreexo step 8 GiB -> 24.0, 4 -> 12.8, 2 -> 7.6 GiB (below 2 a floor of ~6 GiB stays while the time
/// grows steeply); a heavy core chunk (block 962,000's chunk 0, cost 3.5G) 8 -> 26.4, 4 -> 13.4 GiB. 3.3 x cap + 1.7 GiB
/// lies above every measured point (28.1 / 14.9 / 8.3 GiB).
pub fn cpu_peak_gib(cap: usize) -> f64 {
    3.3 * cap as f64 + 1.7
}

/// The CPU segment cap (no GPU), GiB: the largest of 8 / 4 / 2 whose predicted peak fits in 75% of this prover's share
/// of the AVAILABLE memory (MemAvailable on Linux, GlobalMemoryStatusEx on Windows), so OpenVM's default (one segment
/// for a whole 50-block step: 45.1 GiB) no longer exhausts a desktop. Below that 2 GiB, with a warning: nothing smaller
/// saves memory worth its time, and a small input may still fit (the cap is chosen before the input's size is known).
/// Unknown memory (another OS): OpenVM's default, said on stderr.
pub fn cpu_seg_cap_gib(share: usize) -> Option<usize> {
    let Some(avail) = avail_mem_gib() else {
        eprintln!("CPU segment cap: available memory unknown on this system: OpenVM's default (set HZ_SEG_MEM_GB to cap it)");
        return None;
    };
    match cpu_cap_for(avail, share) {
        (c, true) => {
            eprintln!("CPU segment cap {c} GiB: {avail:.1} GiB available / {share} prover(s), predicted peak {:.1} GiB \
                       (engine/results/cpu_segment_cap)", cpu_peak_gib(c));
            Some(c)
        }
        (_, false) => {
            eprintln!("WARNING: CPU segment cap 2 GiB, but only {avail:.1} GiB available / {share} prover(s): a large input \
                       (a 50-block utreexo step peaked at 7.6 GiB at this cap) may run out of memory; free memory or \
                       prove on a bigger machine (engine/results/cpu_segment_cap)");
            Some(2)
        }
    }
}

/// The CPU cap for `avail` GiB available and `share` provers: (cap, whether its predicted peak fits the 75% budget).
pub fn cpu_cap_for(avail: f64, share: usize) -> (usize, bool) {
    let budget = 0.75 * avail / share.max(1) as f64;
    [8, 4, 2].into_iter().find(|&c| cpu_peak_gib(c) <= budget).map_or((2, false), |c| (c, true))
}

#[cfg(test)]
mod cpu_cap_tests {
    use super::*;
    #[test]
    fn cpu_cap_boundaries() {
        // 8 GiB needs 28.1 GiB of budget = 37.47 GiB available; 4: 14.9 / 0.75 = 19.87; 2: 8.3 / 0.75 = 11.07
        assert_eq!(cpu_cap_for(62.0, 1), (8, true));
        assert_eq!(cpu_cap_for(37.6, 1), (8, true));
        assert_eq!(cpu_cap_for(37.3, 1), (4, true));
        assert_eq!(cpu_cap_for(20.0, 1), (4, true));
        assert_eq!(cpu_cap_for(19.7, 1), (2, true));
        assert_eq!(cpu_cap_for(11.2, 1), (2, true));
        assert_eq!(cpu_cap_for(10.9, 1), (2, false));
        assert_eq!(cpu_cap_for(6.0, 1), (2, false));
        // shared: two provers on 62 GiB each get 23.25 GiB of budget: 4
        assert_eq!(cpu_cap_for(62.0, 2), (4, true));
        assert_eq!(cpu_cap_for(62.0, 0), (8, true));
    }
}

/// Available physical memory, GiB: what can be allocated without swapping (Linux MemAvailable; Windows ullAvailPhys).
pub fn avail_mem_gib() -> Option<f64> {
    #[cfg(target_os = "linux")]
    {
        let m = std::fs::read_to_string("/proc/meminfo").ok()?;
        let kb: f64 = m.lines().find_map(|l| l.strip_prefix("MemAvailable:"))?.trim().trim_end_matches("kB").trim().parse().ok()?;
        return Some(kb / (1024.0 * 1024.0));
    }
    #[cfg(windows)]
    {
        use windows_sys::Win32::System::SystemInformation::{GlobalMemoryStatusEx, MEMORYSTATUSEX};
        let mut st: MEMORYSTATUSEX = unsafe { std::mem::zeroed() };
        st.dwLength = std::mem::size_of::<MEMORYSTATUSEX>() as u32;
        if unsafe { GlobalMemoryStatusEx(&mut st) } == 0 {
            return None;
        }
        return Some(st.ullAvailPhys as f64 / (1u64 << 30) as f64);
    }
    #[allow(unreachable_code)]
    None
}

/// The engine's loaded state: SDK from cached keys, plus the guest once built.
pub struct Engine {
    pub sdk: Sdk,
    pub agg_vk: Arc<MultiStarkVerifyingKey<SC>>,
    /// The keys dir holds a METERING image (built with the guest feature `bench-noverify`: env::verify accepts without
    /// a proof). Its public values are the domain-separated [`bench_pvs`], never sha256(journal), so no proof of it can
    /// pass as a reader's proof of any journal (review R1-1 #1). Marked by the file BENCH_NOVERIFY in the keys dir.
    pub bench: bool,
}

/// The guest's tag for a metering image's public values (engine/platform/risc0-zkvm BENCH_TAG; the same bytes).
pub const BENCH_TAG: &[u8] = b"hazync/bench-noverify/v1";
pub const BENCH_MARK: &str = "BENCH_NOVERIFY";

/// A metering image's public values: sha256(BENCH_TAG || journal).
pub fn bench_pvs(journal: &[u8]) -> [u8; 32] {
    let mut h = Sha256::new();
    h.update(BENCH_TAG);
    h.update(journal);
    h.finalize().into()
}

impl Engine {
    /// The public values a proof of this keys dir's image commits for `journal`.
    pub fn pvs_of(&self, journal: &[u8]) -> [u8; 32] {
        if self.bench { bench_pvs(journal) } else { Sha256::digest(journal).into() }
    }
}

impl Engine {
    pub fn load(dir: &Path) -> Result<Self> {
        let mut cached: SdkCachedProvingKey<SdkVmConfig> =
            read_object_from_file(dir.join("sdk.pk")).wrap_err("sdk.pk (run keygen)")?;
        // The prover's per-segment trace memory cap (OpenVM default 15 GiB, sized for 24 GB cards). Fewer, larger
        // segments hash each touched memory page fewer times (Poseidon2 was 39% of a chunk's trace cells,
        // results/profile_chunk). Prover-side only: not serialized, not in any key or commitment. See seg_cap_gib.
        // HZ_SEG_MEM_MB (MiB, finer than the GiB setting; for small cards, results/gpu_a40_memory) wins when set.
        let mb = std::env::var("HZ_SEG_MEM_MB").ok().and_then(|v| v.parse::<usize>().ok());
        let cap = match mb {
            Some(m) => { ensure!(m >= 256, "HZ_SEG_MEM_MB {m} below 256"); Some((m << 20, format!("{m} MiB"))) }
            None => seg_cap_gib(gpu_share()).map(|gb| (gb << 30, format!("{gb} GiB"))),
        };
        if let Some((bytes, shown)) = cap {
            std::sync::Arc::get_mut(&mut cached.app_pk.app_vm_pk).expect("sdk.pk: unshared key").vm_config.system.config.segmentation_max_memory = bytes;
            eprintln!("segmentation max memory: {shown}");
        }
        #[cfg(feature = "r41-forge")]
        if std::env::var("HZ_R41_FORGE").as_deref() == Ok("1") {
            let SdkCachedProvingKey { app_pk, agg_pk, .. } = cached;
            let vm = &app_pk.app_vm_pk.vm_config;
            let dap = forged_deferral_prover(vm.system.config.memory_config.memory_dimensions(), vm.system.config.num_public_values)?;
            let sdk = Sdk::builder().app_pk(app_pk).agg_pk(agg_pk).deferral_agg_prover(dap).build()?;
            let agg_vk = sdk.agg_vk();
            return Ok(Engine { sdk, agg_vk, bench: dir.join(BENCH_MARK).exists() });
        }
        let sdk = match tree_config_from_env()? {
            None => Sdk::from_deferral_cached_proving_key(cached)?,
            // A proving-time aggregation tree (HZ_LEAF_CHILDREN / HZ_INTERNAL_CHILDREN; in no key): the SDK from the cached
            // app and aggregation keys plus that tree. OpenVM's cached-key constructor takes no tree config and the
            // function it uses for the cached deferral keys is crate-private, so the deferral prover is rebuilt with
            // the public constructor keygen uses, and must give exactly the deferral config the app key carries.
            Some(tree) => {
                let SdkCachedProvingKey { app_pk, agg_pk, .. } = cached;
                let vm = &app_pk.app_vm_pk.vm_config;
                let dap = DeferralAggProver::verify_stark(&agg_params(), hook_params(),
                    vm.system.config.memory_config.memory_dimensions(), vm.system.config.num_public_values);
                let regenerated = dap.multi_deferral_circuit_prover.make_config(vec![SupportedDeferral::VerifyStark]);
                let want = vm.deferral.as_ref().ok_or_else(|| eyre!("sdk.pk: the app key has no deferral config"))?;
                ensure!(bitcode::serialize(&regenerated)? == bitcode::serialize(want)?,
                        "the rebuilt deferral prover does not match the app key's deferral config");
                eprintln!("aggregation tree: {} children per leaf, {} per internal", tree.num_children_leaf, tree.num_children_internal);
                Sdk::builder().app_pk(app_pk).agg_pk(agg_pk).agg_tree_config(tree).deferral_agg_prover(dap).build()?
            }
        };
        let agg_vk = sdk.agg_vk();
        Ok(Engine { sdk, agg_vk, bench: dir.join(BENCH_MARK).exists() })
    }

    pub fn exe(dir: &Path) -> Result<Arc<VmExe<F>>> {
        read_object_from_file(dir.join("guest.vmexe")).wrap_err("guest.vmexe (run build)")
    }

    pub fn baseline(dir: &Path) -> Result<VerificationBaseline> {
        let b: VerificationBaselineJson = read_from_file_json(dir.join("baseline.json"))?;
        Ok(b.into())
    }

    pub fn image(dir: &Path) -> Result<Image> {
        Ok(serde_json::from_slice(&std::fs::read(dir.join("image.json"))?)?)
    }

    fn child_vk(&self, baseline: VerificationBaseline) -> VmStarkVerifyingKey {
        VmStarkVerifyingKey { mvk: self.agg_vk.as_ref().clone(), baseline }
    }

    /// The cached commitment the verify-stark deferral circuit's proofs carry (its child key's constraint DAG), which
    /// the def-leaf folds into each input commitment. It must be the guest's CHILD_DAG_COMMIT, or no in-guest
    /// verification can prove (the guest folds the constant; review R4-1 #1).
    pub fn verify_stark_cached_commit(&self) -> Result<openvm_stark_sdk::config::baby_bear_poseidon2::Digest> {
        use openvm_stark_backend::p3_field::PrimeField32;
        let mut c = self.sdk.deferral_circuit_cached_commits(VERIFY_STARK_DEF_IDX)?;
        ensure!(c.len() == 1, "expected one verify-stark cached commit");
        let c: openvm_stark_sdk::config::baby_bear_poseidon2::Digest = c.pop().unwrap().into();
        #[cfg(feature = "r41-forge")]
        if std::env::var("HZ_R41_FORGE").as_deref() == Ok("1") { return Ok(c); }
        ensure!(c == digest_of(child_dag_commit()),
            "the verify-stark circuit's child DAG commitment {} (words {:?}) is not the guest's CHILD_DAG_COMMIT {} (engine/platform/risc0-zkvm/src/child_dag.rs)",
            hex::encode(digest_bytes(&c)), c.iter().map(|x| format!("{:#010x}", x.as_canonical_u32())).collect::<Vec<_>>(),
            hex::encode(digest_bytes(&digest_of(child_dag_commit()))));
        Ok(c)
    }

    /// For each child proof: its deferral input commitment (what the guest passes to verify_stark) and the
    /// (exe, vm, user public values) the guest will get back.
    pub fn child_calls(&self, baseline: &VerificationBaseline, children: &[VmStarkProof]) -> Result<Vec<ChildCall>> {
        let bs: Vec<&VerificationBaseline> = children.iter().map(|_| baseline).collect();
        self.child_calls_of(&bs, children)
    }

    /// Each child's raw deferral result, checked under ITS image's baseline (`baselines[i]` for `children[i]`).
    /// get_raw_deferral_results works proof by proof: the baseline enters only its host-side check of the proof's
    /// public values (verify_vm_stark_proof_pvs: the proof is of that executable); the STARK is verified under the VM's
    /// key and the input commit is the VM-level cached commit's. So children of several images on the SAME VM can be
    /// verified in one run (a utreexo tip step: the previous utreexo statement and the core); each result carries its
    /// own exe and vm commitments, which the guest binds to the id it asks env::verify for.
    /// Each raw result comes with the child's transcript commitment (what the guest is given; it folds the input
    /// commitment itself), checked to fold with the circuit's cached commitment to the result's input commitment.
    fn raw_results_of(&self, baselines: &[&VerificationBaseline], children: &[VmStarkProof])
        -> Result<Vec<(openvm_deferral_circuit::RawDeferralResult, [u8; 32])>> {
        ensure!(baselines.len() == children.len(), "one baseline per child");
        let cc = self.verify_stark_cached_commit()?;
        let mut raw = Vec::with_capacity(children.len());
        for (b, p) in baselines.iter().zip(children) {
            #[cfg(feature = "r41-forge")]
            let forge = std::env::var("HZ_R41_FORGE").as_deref() == Ok("1");
            #[cfg(not(feature = "r41-forge"))]
            let forge = false;
            // the child's key is the VM's internal-recursive key: its DAG commitment is the guest's constant too
            ensure!(forge || b.internal_recursive_vk_commit.cached_commit == cc,
                "the child's baseline internal-recursive DAG commitment is not the verify-stark circuit's");
            let vk = self.child_vk((*b).clone());
            let mut r = get_raw_deferral_results(&vk, slice::from_ref(p), cc)?;
            ensure!(r.len() == 1, "one deferral result per child");
            let r = r.pop().unwrap();
            let ts = ts_commit_of(&vk, p)?;
            let folded = openvm_recursion_circuit::utils::poseidon2_hash_slice(&[ts, cc].concat()).0;
            ensure!(digest_bytes(&folded) == r.input, "the transcript commitment does not fold to the deferral input commitment");
            raw.push((r, digest_bytes(&ts).try_into().unwrap()));
        }
        Ok(raw)
    }

    /// As `child_calls`, each child under its own image's baseline.
    pub fn child_calls_of(&self, baselines: &[&VerificationBaseline], children: &[VmStarkProof]) -> Result<Vec<ChildCall>> {
        let raw = self.raw_results_of(baselines, children)?;
        raw.into_iter()
            .map(|(r, ts_commit)| {
                let input_commit: [u8; 32] = r.input.clone().try_into().map_err(|_| eyre!("input commit size"))?;
                let o = &r.output_raw;
                ensure!(o.len() >= 64, "deferral output too short");
                Ok(ChildCall {
                    input_commit,
                    ts_commit,
                    exe: o[..32].try_into().unwrap(),
                    vm: o[32..64].try_into().unwrap(),
                    pvs: o[64..].chunks_exact(4).map(|b| b[0]).collect(),
                })
            })
            .collect()
    }

    /// Attach the deferral data for `children` (in the order the guest verifies them) to `stdin`; returns the
    /// prover's deferral inputs.
    pub fn attach_children(
        &self,
        baseline: &VerificationBaseline,
        stdin: &mut StdIn,
        children: &[VmStarkProof],
    ) -> Result<Vec<DeferralInput>> {
        let bs: Vec<&VerificationBaseline> = children.iter().map(|_| baseline).collect();
        self.attach_children_of(&bs, stdin, children)
    }

    /// As `attach_children`, each child under its own image's baseline: the deferral state is OpenVM's
    /// get_deferral_state, built from the per-child raw results (`raw_results_of`) instead of one baseline's.
    pub fn attach_children_of(
        &self,
        baselines: &[&VerificationBaseline],
        stdin: &mut StdIn,
        children: &[VmStarkProof],
    ) -> Result<Vec<DeferralInput>> {
        if children.is_empty() {
            stdin.deferrals = vec![Default::default()];
            return Ok(vec![DeferralInput::default()]);
        }
        let raw = self.raw_results_of(baselines, children)?.into_iter().map(|(r, _)| r).collect();
        let results = openvm_deferral_circuit::generate_deferral_results(
            raw, VERIFY_STARK_DEF_IDX as u32, &openvm_deferral_circuit::poseidon2::deferral_poseidon2_chip::<F>());
        stdin.deferrals = vec![openvm_sdk::openvm_circuit::arch::deferral::DeferralState::new(results)];
        Ok(vec![DeferralInput::from_inputs(children)])
    }

    /// Execute with `emit` stdin (journal printed), then prove with `prove` stdin. Returns proof + journal.
    pub fn prove(
        &self,
        exe: Arc<VmExe<F>>,
        emit: StdIn,
        prove: StdIn,
        def_inputs: &[DeferralInput],
    ) -> Result<(VmStarkProof, Vec<u8>)> {
        self.prove_known(exe, Some(emit), None, prove, def_inputs)
    }

    /// As `prove`; with `known` (a journal from an earlier execution of the same input) the emit pass is skipped and
    /// the proof's public values are checked against it instead.
    pub fn prove_known(
        &self,
        exe: Arc<VmExe<F>>,
        emit: Option<StdIn>,
        known: Option<Vec<u8>>,
        prove: StdIn,
        def_inputs: &[DeferralInput],
    ) -> Result<(VmStarkProof, Vec<u8>)> {
        let t = std::time::Instant::now();
        let journal = match (known, emit) {
            (Some(j), _) => j,
            (None, Some(emit)) => {
                let (pvs, out) = crate::capture::stdout_of(|| self.sdk.execute(exe.clone(), emit));
                let pvs = pvs?;
                let journal = crate::capture::journal_of(&out);
                ensure!(pvs == self.pvs_of(&journal).as_slice(), "emitted journal does not match the public values");
                eprintln!("execute: {:.1} s, journal {} bytes", t.elapsed().as_secs_f64(), journal.len());
                journal
            }
            (None, None) => eyre::bail!("prove: neither a known journal nor an emit pass"),
        };
        let t = std::time::Instant::now();
        // segpar's chain with no workers (it releases the app VM's device key before aggregation, the GPU memory
        // peak); HZ_SDK_PROVE=1: the SDK's own StarkProver::prove
        let (proof, baseline) = if std::env::var("HZ_SDK_PROVE").as_deref() == Ok("1") {
            self.sdk.prove(exe, prove, def_inputs)?
        } else {
            crate::segpar::prove(self, exe, prove, def_inputs, &std::env::temp_dir().join(format!("hz-prove-{}.stdin", std::process::id())), &[])?
        };
        eprintln!("prove: {:.1} s", t.elapsed().as_secs_f64());
        let c = self.child_calls(&baseline, slice::from_ref(&proof))?.pop().unwrap();
        ensure!(c.pvs == self.pvs_of(&journal).as_slice(), "the proof's public values are not sha256(journal)");
        Ok((proof, journal))
    }
}

impl Engine {
    /// As `prove`, with the app proof's segments spread over `workers` and this process (segpar).
    pub fn prove_split(
        &self,
        exe: Arc<VmExe<F>>,
        emit: StdIn,
        prove: StdIn,
        def_inputs: &[DeferralInput],
        stdin_file: &Path,
        workers: &[&crate::block::Worker],
    ) -> Result<(VmStarkProof, Vec<u8>)> {
        let t = std::time::Instant::now();
        let (pvs, out) = crate::capture::stdout_of(|| self.sdk.execute(exe.clone(), emit));
        let pvs = pvs?;
        let journal = crate::capture::journal_of(&out);
        ensure!(pvs == self.pvs_of(&journal).as_slice(), "emitted journal does not match the public values");
        eprintln!("execute: {:.1} s, journal {} bytes", t.elapsed().as_secs_f64(), journal.len());
        let t = std::time::Instant::now();
        let (proof, baseline) = crate::segpar::prove(self, exe, prove, def_inputs, stdin_file, workers)?;
        eprintln!("prove (segpar): {:.1} s", t.elapsed().as_secs_f64());
        let c = self.child_calls(&baseline, slice::from_ref(&proof))?.pop().unwrap();
        ensure!(c.pvs == self.pvs_of(&journal).as_slice(), "the proof's public values are not sha256(journal)");
        Ok((proof, journal))
    }
}

pub struct ChildCall {
    /// the deferral input commitment (the selftest guest takes it; the platform guest folds its own from ts_commit)
    pub input_commit: [u8; 32],
    /// the child's transcript commitment: what the platform guest's control chunk carries (review R4-1 #1)
    pub ts_commit: [u8; 32],
    pub exe: [u8; 32],
    pub vm: [u8; 32],
    pub pvs: Vec<u8>,
}

/// Reproducible ids (engine/FEASIBILITY.md Q15): two builds of the same source on different paths gave different exe
/// commitments, because file paths reach the program (panic locations, std's sources). Map every machine-specific root
/// to a fixed name: CARGO_HOME, RUSTUP_HOME and the guest's TREE, everything it reads by path. The core guest
/// (<tree>/prover/methods/guest) #[path]-includes libzync and coinbase-smt from beside it, so its tree is the directory
/// three above it; any other guest (a zAPP, the headers zAPP, the handover verifier) is its own tree, at any depth.
/// (Until 30.11.2026 every guest's tree was guest/../../..: for a zAPP that was a directory above it, so where it was
/// assembled reached its id. The C/C++ half maps its own, engine/guest/build.rs: the core guest only.)
/// Cargo also hashes a path dependency's location into its -C metadata (symbol names), which --remap-path-prefix does
/// not touch: relative to the workspace root for a dependency inside it, the absolute path for one outside (cargo's
/// SourceId::stable_hash). So the engine crates are copied INTO the guest (hz-platform/, engine/platform/copy_into.sh),
/// as are the OpenVM trees a guest patches in, and a path dependency outside the guest's tree is refused here: the id
/// would depend on where it sits (measured 27.11.2026: the engine kit's path moved the core exe; ROADMAP 4.1).
fn remap_flags(guest: &Path) -> Result<Vec<String>> {
    let home = std::env::var("HOME").unwrap_or_default();
    let canon = |p: String| std::fs::canonicalize(&p).map(|c| c.to_string_lossy().into_owned()).unwrap_or(p);
    let cargo = canon(std::env::var("CARGO_HOME").unwrap_or(format!("{home}/.cargo")));
    let rustup = canon(std::env::var("RUSTUP_HOME").unwrap_or(format!("{home}/.rustup")));
    let guest = std::fs::canonicalize(guest).wrap_err_with(|| format!("guest dir {}", guest.display()))?;
    let tree = canon(guest_tree(&guest).to_string_lossy().into_owned());
    let toml = std::fs::read_to_string(guest.join("Cargo.toml"))?;
    let outside: Vec<String> = toml.lines().filter(|l| !l.trim_start().starts_with('#'))
        .filter_map(|l| l.split("path = \"").nth(1).and_then(|r| r.split('"').next()))
        .filter(|p| !canon(guest.join(p).to_string_lossy().into_owned()).starts_with(&format!("{tree}/")))
        .map(str::to_string).collect();
    ensure!(outside.is_empty(), "guest Cargo.toml: path dependencies outside the guest's tree {tree} (their location would reach the image id; \
                                 copy them into the guest): {}", outside.join(", "));
    Ok([(cargo, "/hz-cargo"), (rustup, "/hz-rustup"), (tree, "/hz-tree")]
        .iter().map(|(from, to)| format!("--remap-path-prefix={from}={to}")).collect())
}

/// The directory a guest's sources are remapped from (remap_flags): three above the core guest, else the guest itself.
fn guest_tree(guest: &Path) -> std::path::PathBuf {
    if guest.ends_with("prover/methods/guest") { guest.join("../../..") } else { guest.to_path_buf() }
}

/// EXPERIMENT (exp/security-128): the verify-stark circuit's child DAG commitment under a keys dir's parameters.
pub fn child_dag(dir: &Path) -> Result<()> {
    use openvm_stark_backend::p3_field::PrimeField32;
    let e = Engine::load(dir)?;
    let mut c = e.sdk.deferral_circuit_cached_commits(VERIFY_STARK_DEF_IDX)?;
    ensure!(c.len() == 1, "expected one verify-stark cached commit");
    let c: openvm_stark_sdk::config::baby_bear_poseidon2::Digest = c.pop().unwrap().into();
    let words: Vec<String> = c.iter().map(|x| format!("{:#010x}", x.as_canonical_u32())).collect();
    println!("child_dag [{}]", words.join(", "));
    println!("profile {:?}: the guest's constant {}", crate::security::profile(),
             if c == digest_of(child_dag_commit()) { "matches" } else { "DIFFERS" });
    Ok(())
}

pub fn build(dir: &Path, guest: &Path) -> Result<()> {
    let e = Engine::load(dir)?;
    let t = std::time::Instant::now();
    // HZ_GUEST_FEATURES (comma-separated): extra guest features, e.g. the metering-only `bench-noverify`
    let feats: Vec<String> = std::env::var("HZ_GUEST_FEATURES").map(|v| v.split(',').filter(|f| !f.is_empty()).map(str::to_string).collect()).unwrap_or_default();
    if !feats.is_empty() {
        eprintln!("guest features: {}", feats.join(","));
    }
    let bench = feats.iter().any(|f| f == "bench-noverify");
    let mut flags = remap_flags(guest)?;
    flags.extend(crate::security::guest_rustc_flags());
    let opts = GuestOptions { rustc_flags: flags, ..GuestOptions::default() }.with_features(feats);
    let profile = opts.profile.clone().unwrap_or_else(|| "release".into());
    e.sdk.build(opts, guest, &None, None)?;
    // the ELF the SDK just built and decoded, read again from where it put it (openvm-sdk Sdk::build's own lookup), so
    // the bytes the allocator gate checks (review R4-5 F1) are the bytes that become the image
    let pkg = openvm_build::get_package(guest);
    let elf_dir = openvm_build::get_dir_with_profile(openvm_build::get_target_dir(&pkg.manifest_path), &profile, false);
    let elf_path = openvm_build::find_unique_executable(guest, &elf_dir, &None)?;
    let elf = std::fs::read(&elf_path).wrap_err_with(|| format!("the guest ELF {}", elf_path.display()))?;
    let n = crate::elfgate::check(&elf).map_err(|m| eyre!("{}: {m}", elf_path.display()))?;
    eprintln!("build: allocator gate passed ({n} defined symbols, none of {} forbidden)", crate::elfgate::FORBIDDEN.len());
    let exe = e.sdk.convert_to_exe(&elf[..])?;
    let prover = e.sdk.prover(exe.clone())?;
    let baseline = prover.generate_baseline();
    write_object_to_file(dir.join("guest.vmexe"), exe.clone())?;
    // the metering marker follows the build (review R1-1 #1): present exactly when this image has bench-noverify
    if bench {
        std::fs::write(dir.join(BENCH_MARK), "metering image (guest feature bench-noverify): never a reader's image\n")?;
    } else if dir.join(BENCH_MARK).exists() {
        std::fs::remove_file(dir.join(BENCH_MARK))?;
    }
    write_to_file_json(dir.join("baseline.json"), VerificationBaselineJson::from(baseline.clone()))?;
    let img = image_of(&baseline);
    std::fs::write(dir.join("image.json"), serde_json::to_vec_pretty(&img)?)?;
    eprintln!("build: {:.1} s; image exe {} vm {}", t.elapsed().as_secs_f64(), img.exe, img.vm);
    Ok(())
}

/// The image as the guest sees it (the bytes a verify_stark call returns for a proof of it), from the baseline alone:
/// exe = the executable commitment (program, initial memory, entry pc), vm = poseidon2 over the app, leaf and
/// internal-for-leaf vk commitments; each field element as 4 little-endian bytes. The same computation as
/// openvm-verify-stark-circuit's output_raw_from_proof; `record_image` checks it against a real proof.
pub fn image_of(baseline: &VerificationBaseline) -> Image {
    use openvm_stark_backend::p3_field::PrimeField32;
    let exe = baseline.app_exe_commit();
    let parts = [
        baseline.app_vk_commit.cached_commit, baseline.app_vk_commit.vk_pre_hash,
        baseline.leaf_vk_commit.cached_commit, baseline.leaf_vk_commit.vk_pre_hash,
        baseline.internal_for_leaf_vk_commit.cached_commit, baseline.internal_for_leaf_vk_commit.vk_pre_hash,
    ];
    let vm = openvm_recursion_circuit::utils::poseidon2_hash_slice(&parts.into_iter().flatten().collect::<Vec<_>>()).0;
    let bytes = |d: &[F]| -> String { hex::encode(d.iter().flat_map(|f| f.as_canonical_u32().to_le_bytes()).collect::<Vec<u8>>()) };
    Image { exe: bytes(&exe), vm: bytes(&vm) }
}

/// Check a real proof's (exe, vm) against image.json (written by `build`), or write it if absent.
pub fn record_image(dir: &Path, e: &Engine, proof: &VmStarkProof) -> Result<Image> {
    let baseline = Engine::baseline(dir)?;
    let c = e.child_calls(&baseline, slice::from_ref(proof))?.pop().unwrap();
    let img = Image { exe: hex::encode(c.exe), vm: hex::encode(c.vm) };
    if let Ok(have) = Engine::image(dir) {
        ensure!(have == img, "image.json ({have:?}) is not what a proof of this guest carries ({img:?})");
        return Ok(img);
    }
    std::fs::write(dir.join("image.json"), serde_json::to_vec_pretty(&img)?)?;
    eprintln!("image: exe {} vm {}", img.exe, img.vm);
    Ok(img)
}

pub fn write_proof(out: &Path, proof: VmStarkProof, journal: &[u8]) -> Result<()> {
    let v = VersionedVmStarkProof::new(proof)?;
    write_to_file_json(with_ext(out, "proof.json"), v)?;
    std::fs::write(with_ext(out, "journal"), journal)?;
    Ok(())
}

/// A proof as P.proof.json + P.journal, or, when `p` is itself a file starting with the HZE1 magic, that one file (the
/// board's and the readers' proof file: `pack`), decoded under this engine's key.
pub fn read_proof(e: &Engine, baseline: &VerificationBaseline, p: &Path) -> Result<(VmStarkProof, Vec<u8>)> {
    if p.is_file() {
        let f = std::fs::read(p)?;
        if hazync_engine_verify::is_engine_proof(&f) {
            let (pr, j) = hazync_engine_verify::unpack(&f).map_err(|x| eyre!("{}: {x}", p.display()))?;
            let proof = VmStarkProof::decode_from_bytes_using_vk(e.agg_vk.as_ref(), baseline, pr)
                .wrap_err_with(|| format!("{}: the proof does not decode under this key", p.display()))?;
            return Ok((proof, j.to_vec()));
        }
    }
    let v: VersionedVmStarkProof = read_from_file_json(with_ext(p, "proof.json"))?;
    let proof = v.decode_using_vk(&e.agg_vk, baseline)?;
    let journal = std::fs::read(with_ext(p, "journal"))?;
    Ok((proof, journal))
}

pub fn with_ext(p: &Path, ext: &str) -> std::path::PathBuf {
    let mut s = p.as_os_str().to_owned();
    s.push(".");
    s.push(ext);
    s.into()
}

/// See `Cmd::Pack`: the published proof file (HZE1: OpenVM's plain encoding of the proof, then the journal), checked
/// by the readers' own verifier (engine/verify-core) before it is written; the key file and its pin with `--key`.
/// Needs only agg.vk and baseline.json (not the proving keys).
pub fn pack(dir: &Path, proof_path: &Path, out: &Path, key_out: Option<&Path>) -> Result<()> {
    ensure!(!dir.join(BENCH_MARK).exists(), "{}: a metering image ({BENCH_MARK}): its proofs are never a reader's file", dir.display());
    let mvk: MultiStarkVerifyingKey<SC> = read_object_from_file(dir.join("agg.vk")).wrap_err("agg.vk")?;
    let mvk = Arc::new(mvk);
    let baseline = Engine::baseline(dir)?;
    let v: VersionedVmStarkProof = read_from_file_json(with_ext(proof_path, "proof.json"))?;
    let proof = v.decode_using_vk(&mvk, &baseline)?;
    let journal = std::fs::read(with_ext(proof_path, "journal"))?;
    let img = image_of(&baseline);
    if let Ok(have) = Engine::image(dir) {
        ensure!(have == img, "image.json {have:?} is not the baseline's {img:?}");
    }
    let (file, key, pin, id) = pack_bytes(mvk.as_ref(), baseline, &proof, &journal)?;
    let enc_len = file.len() - 8 - journal.len();
    std::fs::write(out, &file)?;
    if let Some(k) = key_out {
        std::fs::write(k, &key)?;
    }
    eprintln!("pack: {} ({} bytes: proof {}, journal {}), verified as the readers verify it", out.display(), file.len(), enc_len, journal.len());
    println!("image {}", hex::encode(id));
    println!("key_pin {}{}", hex::encode(pin), key_out.map(|k| format!(" ({}, {} bytes)", k.display(), key.len())).unwrap_or_default());
    Ok(())
}

/// The image's key file (what `pack --key` writes and every reader pins) and its SHA-256, the pin: one function for
/// both, so the published key is the packed proofs' key byte for byte.
pub fn key_bytes(mvk: &MultiStarkVerifyingKey<SC>, baseline: VerificationBaseline) -> Result<(Vec<u8>, [u8; 32])> {
    let key = bitcode::serialize(&VmStarkVerifyingKey { mvk: mvk.clone(), baseline })?;
    let pin: [u8; 32] = Sha256::digest(&key).into();
    Ok((key, pin))
}

/// See `Cmd::Key`: the key file from the key directory alone (agg.vk + baseline.json), no proof needed.
pub fn key(dir: &Path, out: &Path) -> Result<()> {
    ensure!(!dir.join(BENCH_MARK).exists(), "{}: a metering image ({BENCH_MARK}): never a reader's key", dir.display());
    let mvk: MultiStarkVerifyingKey<SC> = read_object_from_file(dir.join("agg.vk")).wrap_err("agg.vk")?;
    let baseline = Engine::baseline(dir)?;
    let img = image_of(&baseline);
    let have = Engine::image(dir).wrap_err("image.json")?;
    ensure!(have == img, "image.json {have:?} is not the baseline's {img:?}");
    let id = crate::stream::image_id(&img);
    let (key, pin) = key_bytes(&mvk, baseline)?;
    std::fs::write(out, &key)?;
    println!("image {}", hex::encode(id));
    println!("key_pin {} ({}, {} bytes)", hex::encode(pin), out.display(), key.len());
    Ok(())
}

/// See `Cmd::WasmInputs`.
pub fn wasm_inputs(dir: &Path, proof_path: &Path, out: &Path) -> Result<()> {
    ensure!(!dir.join(BENCH_MARK).exists(), "{}: a metering image ({BENCH_MARK}): its proofs are never a reader's file", dir.display());
    use openvm_stark_backend::codec::Encode;
    let e = Engine::load(dir)?;
    let baseline = Engine::baseline(dir)?;
    let (proof, journal) = read_proof(&e, &baseline, proof_path)?;
    std::fs::create_dir_all(out)?;
    let vk = VmStarkVerifyingKey { mvk: e.agg_vk.as_ref().clone(), baseline };
    std::fs::write(out.join("vk.bin"), bitcode::serialize(&vk)?)?;
    let mut enc = Vec::new();
    proof.encode(&mut enc)?;
    let z = zstd::encode_all(&enc[..], 19)?;
    std::fs::write(out.join("proof.zst"), &z)?;
    // the engine proof file the verifiers read (engine/verify-core: HZE1, proof, journal), and the key's pin
    // plain encoding in the proof file (no zstd in any verifier build); proof.bin beside it for the wasm probe
    std::fs::write(out.join("proof.hze"), hazync_engine_verify::pack(&enc, &journal))?;
    std::fs::write(out.join("proof.bin"), &enc)?;
    std::fs::write(out.join("vk.sha256"), format!("{}\n", hex::encode(Sha256::digest(std::fs::read(out.join("vk.bin"))?))))?;
    let mut bad = enc.clone();
    let k = bad.len() / 2;
    bad[k] ^= 1;
    std::fs::write(out.join("proof_bad.zst"), zstd::encode_all(&bad[..], 19)?)?;
    // the native verifier on exactly these bytes, for comparison with the WASM build
    let t = std::time::Instant::now();
    let ok = openvm_verify_stark_host::verify_vm_stark_proof(&vk, &z).is_ok();
    let bad_ok = openvm_verify_stark_host::verify_vm_stark_proof(&vk, &std::fs::read(out.join("proof_bad.zst"))?).is_ok();
    eprintln!("wasm inputs: vk {} bytes, proof {} bytes encoded / {} zstd; native verify {} ({:.3} s), flipped byte {}",
              std::fs::metadata(out.join("vk.bin"))?.len(), enc.len(), z.len(), ok, t.elapsed().as_secs_f64(), bad_ok);
    Ok(())
}

pub fn verify(dir: &Path, proof_path: &Path) -> Result<()> {
    let e = Engine::load(dir)?;
    let baseline = Engine::baseline(dir)?;
    let (proof, journal) = read_proof(&e, &baseline, proof_path)?;
    let t = std::time::Instant::now();
    Sdk::verify_proof(e.agg_vk.as_ref().clone(), baseline.clone(), &proof)?;
    let c = e.child_calls(&baseline, slice::from_ref(&proof))?.pop().unwrap();
    ensure!(c.pvs == e.pvs_of(&journal).as_slice(), "public values are not sha256(journal)");
    if e.bench {
        eprintln!("verify: a METERING image ({BENCH_MARK}): its public values are tagged, no reader accepts this proof");
    }
    if let Ok(img) = Engine::image(dir) {
        ensure!(c.exe == img.exe_bytes() && c.vm == img.vm_bytes(), "proof is not of the recorded image");
    }
    eprintln!("verify: OK ({:.2} s), journal {} bytes sha256 {}", t.elapsed().as_secs_f64(), journal.len(), hex::encode(&c.pvs));
    Ok(())
}

/// The HZE1 file of a proof (OpenVM's plain encoding, then the journal), the key file, its pin and the image id,
/// checked by the readers' own verifier (engine/verify-core) first: a file that would fail is never returned.
pub fn pack_bytes(mvk: &MultiStarkVerifyingKey<SC>, baseline: VerificationBaseline, proof: &VmStarkProof, journal: &[u8])
    -> Result<(Vec<u8>, Vec<u8>, [u8; 32], [u8; 32])> {
    use openvm_stark_backend::codec::Encode;
    let mut enc = Vec::new();
    proof.encode(&mut enc)?;
    let id = crate::stream::image_id(&image_of(&baseline));
    let (key, pin) = key_bytes(mvk, baseline)?;
    let file = hazync_engine_verify::pack(&enc, journal);
    let (p, j) = hazync_engine_verify::unpack(&file).map_err(|e| eyre!("pack: {e}"))?;
    hazync_engine_verify::verify_full_bytes(&key, &pin, p, j, &id).map_err(|e| eyre!("pack: the readers' verifier refuses it: {e}"))?;
    Ok((file, key, pin, id))
}
