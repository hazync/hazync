//! hzengine: the Hazync proving engine's host on OpenVM 2.1 (see ../../ENGINE.md).
//!
//! One SDK, one VM config, one guest image. The SDK is self-recursive (DeferralAggProver::verify_stark): a proof of
//! the image can verify other proofs of the same image, including ones that already verified others.
//!
//! Files in the key directory (`--dir`):
//!   sdk.pk         cached proving keys (app + aggregation + deferral)
//!   openvm.toml    the VM config the guest is built against
//!   agg.vk         aggregation verifying key (what every proof verifies against)
//!   guest.vmexe    the built guest
//!   baseline.json  the guest's verification baseline (program + initial memory commitments)
//!   image.json     the guest's (exe, vm) commitments as the guest sees them, hex
//! A proof `P` is two files: P.proof.json (VersionedVmStarkProof) and P.journal (its journal bytes).
mod block;
mod capture;
mod elfgate;
mod engine;
mod security;
mod stream;
mod segpar;
mod selftest;
mod serve;

use std::path::PathBuf;

use clap::{Parser, Subcommand};
use eyre::Result;

#[derive(Parser)]
#[command(version, about = "Hazync proving engine (OpenVM 2.1)")]
struct Cli {
    #[command(subcommand)]
    cmd: Cmd,
}

#[derive(Subcommand)]
enum Cmd {
    /// Build every proving key and write the VM config.
    Keygen {
        #[arg(long)]
        dir: PathBuf,
    },
    /// EXPERIMENT (exp/security-128): print the verify-stark circuit's child DAG commitment of a keys dir (the
    /// guest's CHILD_DAG_COMMIT for those parameters), as 8 words for child_dag.rs.
    ChildDag {
        #[arg(long)]
        dir: PathBuf,
    },
    /// Build the guest against the keys; write the executable, its baseline and its image commitments.
    Build {
        #[arg(long)]
        dir: PathBuf,
        #[arg(long)]
        guest: PathBuf,
    },
    /// M1 self-test: prove a leaf committing `value`.
    SelftestLeaf {
        #[arg(long)]
        dir: PathBuf,
        #[arg(long)]
        value: u64,
        #[arg(long)]
        out: PathBuf,
    },
    /// M1 self-test: prove a node verifying two proofs of this image.
    SelftestNode {
        #[arg(long)]
        dir: PathBuf,
        #[arg(long)]
        left: PathBuf,
        #[arg(long)]
        right: PathBuf,
        #[arg(long)]
        out: PathBuf,
    },
    /// M1 negative control: a node over tampered inputs must be refused in-guest (execute only).
    SelftestNegative {
        #[arg(long)]
        dir: PathBuf,
        #[arg(long)]
        left: PathBuf,
        #[arg(long)]
        right: PathBuf,
        #[arg(long)]
        tamper: String,
    },
    /// Prove Hazync's guest from an input stream (the guests' word encoding); `--child` proofs are verified in-guest, in env::verify order.
    Prove {
        #[arg(long)]
        dir: PathBuf,
        #[arg(long)]
        input: PathBuf,
        #[arg(long)]
        child: Vec<PathBuf>,
        /// Put this image's id at bytes 4..36 of the stream (the core and join streams' self_id: a mode word, then the id).
        #[arg(long)]
        self_id: bool,
        /// Put this image's id at this byte of the stream instead (a zAPP stream's own layout, e.g. utreexo: 0).
        #[arg(long, conflicts_with = "self_id")]
        self_id_at: Option<usize>,
        #[arg(long)]
        out: PathBuf,
    },
    /// Execute Hazync's guest on a stream (no proof): journal, cost, instructions.
    Execute {
        #[arg(long)]
        dir: PathBuf,
        #[arg(long)]
        input: PathBuf,
        #[arg(long)]
        child: Vec<PathBuf>,
        #[arg(long)]
        self_id: bool,
        /// As prove's --self-id-at.
        #[arg(long, conflicts_with = "self_id")]
        self_id_at: Option<usize>,
        /// A collect run: no in-guest verification, and the guest cannot commit.
        #[arg(long)]
        dry: bool,
        #[arg(long)]
        journal: Option<PathBuf>,
        /// The guest's whole stdout (collect lines) goes here.
        #[arg(long)]
        log: Option<PathBuf>,
    },
    /// A whole block from `engine-export`: chunks, trie, and the aggregate verifying them all in-guest.
    ProveBlock {
        #[arg(long)]
        dir: PathBuf,
        #[arg(long)]
        export: PathBuf,
        #[arg(long)]
        out: PathBuf,
        /// Also verify every chunk/trie proof on its own (the aggregate verifies them anyway).
        #[arg(long)]
        verify_each: bool,
        /// Chunk + trie proofs on this many `serve` processes at once, spread over the visible GPUs (worker k on
        /// GPU k mod GPUs). Default: GPUs x (3 on a card of 40 GiB or more, else 1) (engine::default_gpu_share).
        #[arg(long)]
        workers: Option<usize>,
    },
    /// Print how many provers should share this process's GPU by default (3 on 40 GiB or more, else 1).
    GpuShare,
    /// Long-lived engine for the product host's prover backend: JSON requests on stdin, replies on stdout.
    Serve {
        #[arg(long)]
        dir: PathBuf,
    },
    /// Write image.json from baseline.json (what `build` does); with --check, compare it with an existing image.json.
    Image {
        #[arg(long)]
        dir: PathBuf,
        #[arg(long)]
        check: bool,
    },
    /// Write the published proof file `--out` (HZE1: the proof in OpenVM's plain encoding, then the journal), the file
    /// every verifier reads; it is checked by the readers' own verifier first. `--key`: also write the image's key file
    /// (its SHA-256, printed, is the pin a reader checks). Prints the image id and the pin.
    Pack {
        #[arg(long)]
        dir: PathBuf,
        #[arg(long)]
        proof: PathBuf,
        #[arg(long)]
        out: PathBuf,
        #[arg(long)]
        key: Option<PathBuf>,
    },
    /// Write the image's key file `--out` (vk.bin: the bytes `pack --key` writes, from agg.vk and baseline.json; no
    /// proof needed), after checking image.json is the baseline's. Prints the image id and the pin (its SHA-256).
    Key {
        #[arg(long)]
        dir: PathBuf,
        #[arg(long)]
        out: PathBuf,
    },
    /// Test inputs for the verifier builds (FEASIBILITY Q11): <out>/vk.bin, proof.hze and vk.sha256 (as `pack`), plus
    /// proof.bin, proof.zst and proof_bad.zst (one byte flipped) for the WASM probe and the negative controls.
    WasmInputs {
        #[arg(long)]
        dir: PathBuf,
        #[arg(long)]
        proof: PathBuf,
        #[arg(long)]
        out: PathBuf,
    },
    /// Verify a proof: STARK against agg.vk + baseline, its public values against its journal, and its image.
    Verify {
        #[arg(long)]
        dir: PathBuf,
        #[arg(long)]
        proof: PathBuf,
    },
}

fn main() -> Result<()> {
    // HZ_METRICS=<file.json> (a `--features profile` build): metrics, incl. guest instruction counts by function stack.
    if std::env::var("HZ_METRICS").is_ok() {
        let cli = Cli::parse();
        return openvm_stark_sdk::bench::run_with_metric_collection("HZ_METRICS", || run(cli));
    }
    openvm_stark_sdk::utils::setup_tracing();
    run(Cli::parse())
}

fn run(cli: Cli) -> Result<()> {
    match cli.cmd {
        Cmd::Keygen { dir } => engine::keygen(&dir),
        Cmd::ChildDag { dir } => engine::child_dag(&dir),
        Cmd::Build { dir, guest } => engine::build(&dir, &guest),
        Cmd::SelftestLeaf { dir, value, out } => selftest::leaf(&dir, value, &out),
        Cmd::SelftestNode { dir, left, right, out } => selftest::node(&dir, &left, &right, &out),
        Cmd::SelftestNegative { dir, left, right, tamper } => selftest::negative(&dir, &left, &right, &tamper),
        Cmd::Prove { dir, input, child, self_id, self_id_at, out } => stream::prove(&dir, &input, &child, self_at(self_id, self_id_at), &out),
        Cmd::Execute { dir, input, child, self_id, self_id_at, dry, journal, log } => stream::execute(&dir, &input, &child, self_at(self_id, self_id_at), dry, journal.as_deref(), log.as_deref()),
        Cmd::ProveBlock { dir, export, out, verify_each, workers } => block::prove_block(&dir, &export, &out, verify_each, workers.unwrap_or_else(|| engine::gpu_count() * engine::default_gpu_share())),
        Cmd::Serve { dir } => serve::serve(&dir),
        Cmd::GpuShare => {
            println!("{}", engine::default_gpu_share());
            Ok(())
        }
        Cmd::Image { dir, check } => {
            let img = engine::image_of(&engine::Engine::baseline(&dir)?);
            if check {
                let have = engine::Engine::image(&dir)?;
                eyre::ensure!(have == img, "image.json {have:?} != computed {img:?}");
                eprintln!("image.json matches the baseline: exe {} vm {}", img.exe, img.vm);
            } else {
                std::fs::write(dir.join("image.json"), serde_json::to_vec_pretty(&img)?)?;
                eprintln!("image: exe {} vm {}", img.exe, img.vm);
            }
            Ok(())
        }
        Cmd::Verify { dir, proof } => engine::verify(&dir, &proof),
        Cmd::WasmInputs { dir, proof, out } => engine::wasm_inputs(&dir, &proof, &out),
        Cmd::Pack { dir, proof, out, key } => engine::pack(&dir, &proof, &out, key.as_deref()),
        Cmd::Key { dir, out } => engine::key(&dir, &out),
    }
}

/// --self-id (the core streams' layout) or --self-id-at <byte>.
fn self_at(self_id: bool, at: Option<usize>) -> Option<usize> {
    at.or(self_id.then_some(stream::SELF_ID_AT))
}
