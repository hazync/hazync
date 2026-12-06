//! Proving Hazync's guest (the product guest built for the engine, engine/guest) from an input stream: the guests' word
//! encoding (engine/journal, risc0's serde format, which the guests keep).
//!
//! stdin chunk 0 = control (emit, n, the transcript commitment of each child proof, in the order the guest's
//! env::verify calls consume them); chunk 1 = the stream. See engine/platform/risc0-zkvm.
use std::path::{Path, PathBuf};

use eyre::{ensure, Result};
use openvm_sdk::StdIn;
use sha2::{Digest, Sha256};

use crate::engine::{read_proof, record_image, write_proof, Engine, Image};

/// The image id the guest's env::verify compares against: sha256(exe || vm), as 8 little-endian words' bytes.
pub fn image_id(img: &Image) -> [u8; 32] {
    let mut pre = Vec::with_capacity(64);
    pre.extend_from_slice(&img.exe_bytes());
    pre.extend_from_slice(&img.vm_bytes());
    Sha256::digest(&pre).into()
}

fn control(emit: bool, commits: &[[u8; 32]]) -> Vec<u8> {
    control_flags(emit as u32, commits)
}

/// flags: bit 0 emit (print the journal), bit 1 dry (no env::verify; can never commit; collect runs only).
fn control_flags(flags: u32, commits: &[[u8; 32]]) -> Vec<u8> {
    let mut c = Vec::with_capacity(8 + 32 * commits.len());
    c.extend_from_slice(&flags.to_le_bytes());
    c.extend_from_slice(&(commits.len() as u32).to_le_bytes());
    for x in commits {
        c.extend_from_slice(x);
    }
    c
}

/// Where the core streams carry their own image id, self_id (a mode word, then the id).
pub const SELF_ID_AT: usize = 4;

/// This image's id into `stream` at byte `at` (32 bytes, the id's 8 words little-endian, as the guest reads them).
fn put_self_id(dir: &Path, stream: &mut [u8], at: usize) -> Result<()> {
    let img = Engine::image(dir)?;
    ensure!(at % 4 == 0 && stream.len() >= at + 32, "no room for a self id at byte {at} of a {}-byte stream", stream.len());
    stream[at..at + 32].copy_from_slice(&image_id(&img));
    Ok(())
}

pub fn prove(dir: &Path, input: &Path, children: &[PathBuf], self_id_at: Option<usize>, out: &Path) -> Result<()> {
    let e = Engine::load(dir)?;
    prove_with(&e, dir, input, children, self_id_at, out)
}

pub fn prove_with(e: &Engine, dir: &Path, input: &Path, children: &[PathBuf], self_id_at: Option<usize>, out: &Path) -> Result<()> {
    prove_with_known(e, dir, input, children, self_id_at, None, out)
}

/// `known`: the journal an execution of this same input committed (skips the emit pass; checked against the proof).
/// The image each child proof is of: this one (`dir`), or HZ_CHILD_KEYS for other images on the SAME VM (a zyncAPP
/// verifying a core proof): one keys dir for every child, or a comma-separated list, one per child in --child order
/// (a utreexo tip step: the previous utreexo statement's image, then the core's). Each child is decoded, checked and
/// attached against its own image's baseline; the aggregation key is the VM's, so it is shared.
fn child_keys(dir: &Path, own: &openvm_verify_stark_host::vk::VerificationBaseline, n: usize)
    -> Result<Vec<(std::path::PathBuf, openvm_verify_stark_host::vk::VerificationBaseline)>> {
    let dirs: Vec<std::path::PathBuf> = match std::env::var("HZ_CHILD_KEYS") {
        Err(_) => return Ok(vec![(dir.to_path_buf(), own.clone()); n]),
        Ok(s) => {
            let v: Vec<std::path::PathBuf> = s.split(',').map(std::path::PathBuf::from).collect();
            ensure!(v.len() == 1 || v.len() == n, "HZ_CHILD_KEYS names {} images for {n} children", v.len());
            if v.len() == 1 { vec![v[0].clone(); n] } else { v }
        }
    };
    let mut out: Vec<(std::path::PathBuf, openvm_verify_stark_host::vk::VerificationBaseline)> = Vec::with_capacity(n);
    for d in dirs {
        let b = match out.iter().find(|(x, _)| *x == d) { Some((_, b)) => b.clone(), None => Engine::baseline(&d)? };
        eprintln!("child {}: a proof of the image in {}", out.len(), d.display());
        out.push((d, b));
    }
    Ok(out)
}

pub fn prove_with_known(e: &Engine, dir: &Path, input: &Path, children: &[PathBuf], self_id_at: Option<usize>, known: Option<&Path>, out: &Path) -> Result<()> {
    let exe = Engine::exe(dir)?;
    let baseline = Engine::baseline(dir)?;
    let ck = child_keys(dir, &baseline, children.len())?;
    let cb: Vec<&openvm_verify_stark_host::vk::VerificationBaseline> = ck.iter().map(|(_, b)| b).collect();
    let mut stream = std::fs::read(input)?;
    let mut proofs = Vec::new();
    for (c, b) in children.iter().zip(&cb) {
        proofs.push(read_proof(e, b, c)?.0);
    }
    let calls = e.child_calls_of(&cb, &proofs)?;
    for ((c, p), (d, _)) in calls.iter().zip(children).zip(&ck) {
        let img = Engine::image(d)?;
        ensure!(c.exe == img.exe_bytes() && c.vm == img.vm_bytes(), "{}: not a proof of the image in {}", p.display(), d.display());
    }
    if let Some(at) = self_id_at {
        // The product host writes its RISC Zero METHOD_ID at bytes 4..36 (mode word, then the id; SELF_ID_AT); a zAPP
        // stream names its own offset (utreexo: 0). The engine's id goes there.
        put_self_id(dir, &mut stream, at)?;
    }
    let commits: Vec<[u8; 32]> = calls.iter().map(|c| c.ts_commit).collect();
    let mk = |emit| {
        let mut s = StdIn::default();
        s.write_bytes(&control(emit, &commits));
        s.write_bytes(&stream);
        s
    };
    let (mut emit, mut prv) = (mk(true), mk(false));
    e.attach_children_of(&cb, &mut emit, &proofs)?;
    let defs = e.attach_children_of(&cb, &mut prv, &proofs)?;
    let known = known.map(std::fs::read).transpose()?;
    let emit = if known.is_some() { None } else { Some(emit) };
    let (proof, journal) = e.prove_known(exe, emit, known, prv, &defs)?;
    if Engine::image(dir).is_err() {
        record_image(dir, e, &proof)?;
    }
    eprintln!("journal sha256 {}", hex::encode(Sha256::digest(&journal)));
    write_proof(out, proof, &journal)
}

// CPU builds only (review round 5): on the CUDA build the instance holds the app proving key and the committed program
// trace on the card for the life of a `serve` process, which then proves on the same card with segment caps tuned to a
// few GiB of headroom. The CUDA build meters through the SDK's own call, as before C8.5.
#[cfg(not(feature = "cuda"))]
type CostVb = openvm_sdk_config::SdkVmCpuBuilder;
#[cfg(not(feature = "cuda"))]
type CostInst = openvm_sdk::openvm_circuit::arch::VmInstance<openvm_sdk::DefaultStarkEngine, CostVb>;

#[cfg(not(feature = "cuda"))]
thread_local! {
    /// The VM instance a cost-metered execution runs on, made once per process for its guest (keyed by the SHA-256 of
    /// guest.vmexe) and reused. `Sdk::execute_metered_cost` builds a new one on every call (`app_prover`: the proving
    /// key moved to the device and the program trace committed), which is nothing the execution needs and was ~50 s of
    /// every execution on 2 cores, whatever its length (measured 28.11.2026: 92,242 instructions 50.9 s, 10,002,673
    /// instructions 49.1 s; CUTOVER C8.5). The same calls as the SDK's, on the same proving key and executable: the same
    /// public values, cost and instruction count (checked against the SDK path, engine/results/c85_heavy).
    static COST_VM: std::cell::RefCell<Option<([u8; 32], CostInst)>> = const { std::cell::RefCell::new(None) };
}

/// OpenVM's metered-cost execution STOPS (suspends, and returns Ok) once the run's cost passes its cap,
/// `DEFAULT_MAX_COST` = 100 x 15 GiB = 1.61e12 trace cells, without finishing the program (hazync#832): no journal, no
/// error. `execute_with` turns that into a loud failure carrying [`COST_CAP_MARK`], which the product host re-splits
/// on, as it re-splits a chunk that ran out of guest memory (#794). The cap bounds only this execution mode (the prove
/// path's pure execution and segmentation have none), so it is kept, not raised: one rule for the CPU and the CUDA
/// build (whose SDK call cannot be given another cap).
pub const COST_CAP_DEFAULT: u64 = openvm_sdk::openvm_circuit::arch::execution_mode::metered_cost::DEFAULT_MAX_COST;
/// The text a run stopped by the cost cap fails with (the product host's lz::is_cost_cap reads it).
pub const COST_CAP_MARK: &str = "GUEST STOPPED AT THE COST CAP";

/// The cap this process meters under: OpenVM's default; `HZ_COST_CAP=<trace cells>` lowers it (a TEST HOOK, CPU build
/// only: it makes the cap reachable on an ordinary block; it can only make runs fail, never pass).
pub fn cost_cap() -> u64 {
    std::env::var("HZ_COST_CAP").ok().and_then(|v| v.parse::<u64>().ok()).filter(|&c| c > 0)
        .map_or(COST_CAP_DEFAULT, |c| c.min(COST_CAP_DEFAULT))
}

/// `Sdk::execute_metered_cost` on this process's cached instance: (public values, (cost, instructions)).
#[cfg(not(feature = "cuda"))]
fn metered_cost(e: &Engine, dir: &Path, exe: std::sync::Arc<openvm_sdk::openvm_circuit::arch::instructions::exe::VmExe<openvm_sdk::F>>, s: StdIn)
    -> Result<(Vec<u8>, (u64, u64))> {
    use openvm_sdk::openvm_circuit::system::memory::merkle::public_values::extract_public_values;
    let key: [u8; 32] = Sha256::digest(std::fs::read(dir.join("guest.vmexe"))?).into();
    COST_VM.with(|c| {
        let mut c = c.borrow_mut();
        if c.as_ref().map_or(true, |(k, _)| *k != key) {
            *c = None;
            let inst = openvm_sdk::prover::vm::new_local_prover::<openvm_sdk::DefaultStarkEngine, CostVb>(
                CostVb::default(), &e.sdk.app_pk().app_vm_pk, exe)?;
            *c = Some((key, inst));
        }
        let inst = &c.as_ref().expect("just set").1;
        let exe = inst.exe().clone();
        let ctx = inst.vm.build_metered_cost_ctx().with_max_execution_cost(cost_cap());
        let interp = inst.vm.metered_cost_interpreter(&exe)?;
        let (ctx, st) = interp.execute_metered_cost(s, ctx)?;
        let pvs = extract_public_values(inst.vm.config().as_ref().num_public_values, &st.memory.memory);
        Ok((pvs, (ctx.cost, ctx.instret)))
    })
}

/// Execute only (no proof). `children` are verified in-guest as in `prove`. Writes the guest's whole stdout to `log`
/// (a collect run's ECMH/coin-log/trie lines), the journal to `journal_out` when the run committed one. A run that ends
/// in env::exit(code) prints HZEXIT:<code>; that is reported as `exit <code>` and is not an error here.
pub struct ExecOut {
    pub exit: Option<String>,
    pub cost: u64,
    pub instret: u64,
}

pub fn execute(dir: &Path, input: &Path, children: &[PathBuf], self_id_at: Option<usize>, dry: bool, journal_out: Option<&Path>, log: Option<&Path>) -> Result<()> {
    let e = Engine::load(dir)?;
    let o = execute_with(&e, dir, input, children, self_id_at, dry, journal_out, log)?;
    match o.exit {
        None => println!("EXECUTE_OK"),
        Some(c) => println!("EXECUTE_EXIT {c}"),
    }
    Ok(())
}

/// The journal a run printed, or the error that says why it is not accepted. A cost above the cap is the cap error
/// whether or not a journal was printed (hazync#832). OpenVM suspends a run as soon as its cost passes the cap (the
/// interpreter checks before every instruction), so cost > cap is a run stopped short of its terminate instruction
/// (or, at the very edge, one whose last instruction crossed it). `finalize` (engine/platform/risc0-zkvm/src/lib.rs)
/// prints `HZJ:` as its last step, but main's return and terminate still follow it: a run suspended there printed a
/// complete journal yet never finished. Accepting it would rest on `finalize` staying the guest's last work; refusing
/// it only turns a run within a few instructions of the cap into the same loud failure (and, for a chunk, a re-split).
/// At or below the cap, a missing journal is a run that ended without committing.
pub fn no_journal_is_an_error(out: &str, cost: u64, cap: u64) -> Result<Vec<u8>> {
    if cost > cap {
        eyre::bail!(
            "{COST_CAP_MARK}: the run's cost passed the engine's metered-cost cap ({cost} > {cap} trace cells) and OpenVM \
             stopped it unfinished; run less in one execution (fewer inputs, chunks or proofs)");
    }
    crate::capture::try_journal_of(out)?
        .ok_or_else(|| eyre::eyre!("the guest emitted no journal (cost {cost}, at most the cap {cap}): the run did not finish"))
}

pub fn execute_with(e: &Engine, dir: &Path, input: &Path, children: &[PathBuf], self_id_at: Option<usize>, dry: bool, journal_out: Option<&Path>, log: Option<&Path>) -> Result<ExecOut> {
    ensure!(!dry || children.is_empty(), "a dry run takes no proofs");
    let exe = Engine::exe(dir)?;
    let baseline = Engine::baseline(dir)?;
    let ck = child_keys(dir, &baseline, children.len())?;
    let cb: Vec<&openvm_verify_stark_host::vk::VerificationBaseline> = ck.iter().map(|(_, b)| b).collect();
    let mut stream = std::fs::read(input)?;
    let mut proofs = Vec::new();
    for (c, b) in children.iter().zip(&cb) {
        proofs.push(read_proof(e, b, c)?.0);
    }
    let calls = e.child_calls_of(&cb, &proofs)?;
    if let Some(at) = self_id_at {
        put_self_id(dir, &mut stream, at)?;
    }
    let commits: Vec<[u8; 32]> = calls.iter().map(|c| c.ts_commit).collect();
    let mut s = StdIn::default();
    s.write_bytes(&control_flags(1 | if dry { 2 } else { 0 }, &commits));
    s.write_bytes(&stream);
    e.attach_children_of(&cb, &mut s, &proofs)?;
    let t = std::time::Instant::now();
    if std::env::var("HZ_SEGMENTS").is_ok() {
        // how the prover would segment this run (HZ_SEG_MEM_GB changes it)
        // and what the segments cost: trace cells by circuit, as executed and padded to powers of two
        let (_, segs) = crate::capture::stdout_of(|| e.sdk.execute_metered(exe.clone(), s.clone())).0?;
        let pk = &e.sdk.app_pk().app_vm_pk.vm_pk;
        let w: Vec<u64> = pk.per_air.iter().map(|a| a.vk.params.width.total_width() as u64).collect();
        let it: Vec<u64> = pk.per_air.iter().map(|a| a.vk.symbolic_constraints.interactions.len() as u64).collect();
        let (mut un, mut pad, mut iun, mut ipad) = (0u64, 0u64, 0u64, 0u64);
        for sg in &segs {
            for (i, &h) in sg.trace_heights.iter().enumerate() {
                let h = h as u64;
                let p = if h == 0 { 0 } else { h.next_power_of_two() };
                un += h * w[i];
                pad += p * w[i];
                iun += h * it[i];
                ipad += p * it[i];
            }
        }
        eprintln!(
            "segments: {} | main cells {un} padded {pad} ({:.1}% padding) | interaction rows {iun} padded {ipad} ({:.1}%)",
            segs.len(),
            100.0 * (pad - un) as f64 / pad.max(1) as f64,
            100.0 * (ipad - iun) as f64 / ipad.max(1) as f64
        );
    }
    #[cfg(not(feature = "cuda"))]
    let (r, out) = crate::capture::stdout_of(|| metered_cost(e, dir, exe.clone(), s));
    #[cfg(feature = "cuda")]
    let (r, out) = crate::capture::stdout_of(|| e.sdk.execute_metered_cost(exe.clone(), s));
    if let Some(p) = log {
        std::fs::write(p, out.lines().filter(|l| !l.starts_with("HZJ:")).collect::<Vec<_>>().join("\n") + "\n")?;
    }
    let exit = out.lines().find_map(|l| l.strip_prefix("HZEXIT:")).map(|c| c.trim().to_string());
    match (r, exit) {
        (Ok((pvs, (cost, instret))), _) => {
            // A finished run printed its journal; one that did not finish was stopped by the cost cap (hazync#832):
            // OpenVM returns Ok either way, so this is where it fails, loudly, never as a run without a journal.
            #[cfg(not(feature = "cuda"))]
            let cap = cost_cap();
            #[cfg(feature = "cuda")]
            let cap = COST_CAP_DEFAULT;
            let journal = no_journal_is_an_error(&out, cost, cap)?;
            ensure!(pvs == e.pvs_of(&journal).as_slice(), "journal does not match the public values");
            eprintln!("execute: {:.1} s, cost {cost}, instructions {instret}, journal {} bytes sha256 {}",
                      t.elapsed().as_secs_f64(), journal.len(), hex::encode(Sha256::digest(&journal)));
            if let Some(p) = journal_out {
                std::fs::write(p, &journal)?;
            }
            Ok(ExecOut { exit: None, cost, instret })
        }
        (Err(_), Some(code)) => {
            eprintln!("execute: {:.1} s, guest exit {code} (no journal)", t.elapsed().as_secs_f64());
            Ok(ExecOut { exit: Some(code), cost: 0, instret: 0 })
        }
        (Err(err), None) => Err(err.into()),
    }
}

#[cfg(test)]
mod cost_cap_tests {
    //! hazync#832: a run OpenVM stopped at the metered-cost cap is a loud failure, never a run without a journal.
    use super::*;

    #[test]
    fn a_run_without_a_journal_fails_and_names_the_cap() {
        let j = no_journal_is_an_error("BATCHREC0 x\nHZJ:0a0b\n", 10, 100).unwrap();
        assert_eq!(j, vec![0x0a, 0x0b]);
        let e = format!("{:#}", no_journal_is_an_error("BATCHREC0 x\n", 101, 100).unwrap_err());
        assert!(e.contains(COST_CAP_MARK) && e.contains("101 > 100"), "{e}");
        let e = format!("{:#}", no_journal_is_an_error("BATCHREC0 x\n", 99, 100).unwrap_err());
        assert!(!e.contains(COST_CAP_MARK) && e.contains("no journal"), "{e}");
        // a run suspended past the cap after its journal line is still unfinished: the cap error, not its journal
        let e = format!("{:#}", no_journal_is_an_error("BATCHREC0 x\nHZJ:0a0b\n", 101, 100).unwrap_err());
        assert!(e.contains(COST_CAP_MARK) && e.contains("101 > 100"), "{e}");
        // a malformed journal line is an error, not a panic
        assert!(no_journal_is_an_error("HZJ:zz\n", 10, 100).is_err());
    }

    #[test]
    fn the_cap_is_openvm_s_and_the_hook_only_lowers_it() {
        assert_eq!(COST_CAP_DEFAULT, 100 * (15u64 << 30));
        // (cost_cap reads HZ_COST_CAP; set in this test only, read back, cleared)
        std::env::set_var("HZ_COST_CAP", "1000");
        assert_eq!(cost_cap(), 1000);
        std::env::set_var("HZ_COST_CAP", u64::MAX.to_string());
        assert_eq!(cost_cap(), COST_CAP_DEFAULT);
        std::env::remove_var("HZ_COST_CAP");
        assert_eq!(cost_cap(), COST_CAP_DEFAULT);
    }
}
