// The engine guest's C/C++ consensus path: Bitcoin Core v28.0 + patches 0001 0002 0009 0010 libzync/0101, Hazync's
// verify_input.cpp / core_tx_rules.cpp / core_block_rules.cpp / cshims.c, and libsecp v0.5.1 with the engine's batch +
// sqrt hooks, all laid out by engine/guest/base.sh at HZ_BASE. Same riscv32 gcc/g++ 13.2 and flags as
// prover/methods/guest/build.rs. SHA-256 (Core via core-0201, libsecp via secp-0202) calls OpenVM's
// zkvm_sha256_impl in its native state layout; there is no sys_sha_compress.
use std::process::Command;
// REVIEWED_CATCHES, reachable_catches, return_type_check: shared with prover/methods/guest/build.rs (Fable f1 L9).
include!(concat!(env!("CARGO_MANIFEST_DIR"), "/build_guards.rs"));
fn lib_dir(gcc: &str, q: &str) -> String {
    let o = Command::new(gcc).args(["-march=rv32im", "-mabi=ilp32", q]).output().unwrap();
    std::path::PathBuf::from(String::from_utf8_lossy(&o.stdout).trim()).parent().unwrap().to_string_lossy().into_owned()
}
fn main() {
    let target = std::env::var("TARGET").unwrap();
    if !target.starts_with("riscv32") { return; }
    let base = std::env::var("HZ_BASE").expect("HZ_BASE: the tree engine/guest/base.sh lays out");
    println!("cargo:rerun-if-env-changed=HZ_BASE");
    let hzc = std::env::var("CARGO_MANIFEST_DIR").unwrap();   // the copied guest dir: Hazync's own C/C++ sources
    let secp = format!("{base}/secp256k1");
    let bin = format!("{}/.risc0/cpp/bin", std::env::var("HOME").unwrap());
    let (gcc, gpp, ar) = (format!("{bin}/riscv32-unknown-elf-gcc"), format!("{bin}/riscv32-unknown-elf-g++"), format!("{bin}/riscv32-unknown-elf-gcc-ar"));
    let core = format!("{base}/bitcoin-core/src"); let shim = format!("{base}/coreshim");
    println!("cargo:rerun-if-env-changed=CARGO_FEATURE_BATCH_ECDSA");
    let feat = |f: &str| std::env::var(format!("CARGO_FEATURE_{f}")).is_ok();
    // Reproducible ids (engine/FEASIBILITY.md Q15): the build machine's paths reach the program through __FILE__
    // (Core's asserts) and the generated includes. Map the base tree and the assembled tree (guest dir ../../..,
    // which also holds target/) to fixed names, as the Rust side does with --remap-path-prefix (engine.rs build).
    let tree = std::fs::canonicalize(format!("{hzc}/../../..")).unwrap().to_string_lossy().into_owned();
    let base_c = std::fs::canonicalize(&base).unwrap().to_string_lossy().into_owned();
    let maps = [format!("-ffile-prefix-map={base_c}=/hz-base"), format!("-ffile-prefix-map={tree}=/hz-tree")];

    let mut s = cc::Build::new();
    for m in &maps { s.flag(m); }
    s.compiler(&gcc).archiver(&ar).flag("-march=rv32im").flag("-mabi=ilp32").opt_level(3).warnings(false)
        .flag("-fno-strict-aliasing").flag("-ffunction-sections").flag("-fdata-sections")
        .include(&secp).include(format!("{secp}/src")).include(format!("{secp}/include"))
        .define("ECMULT_WINDOW_SIZE", "15").define("ECMULT_GEN_KB", "22")
        .define("ENABLE_MODULE_SCHNORRSIG", "1").define("ENABLE_MODULE_EXTRAKEYS", "1")
        .define("USE_EXTERNAL_DEFAULT_CALLBACKS", "1")
        .file(format!("{secp}/src/secp256k1.c")).file(format!("{secp}/src/precomputed_ecmult.c"))
        .file(format!("{secp}/src/precomputed_ecmult_gen.c")).file(format!("{hzc}/cshims.c"));   // secp callbacks + abort come from main.rs
    // The batch hooks route ECDSA/BIP340/BIP341-tweak checks to batch_ecdsa_ovm.rs; the sqrt hook lifts keys on OpenVM's
    // modular extension. The engine has no other key lift, so the sqrt hook is unconditional.
    if feat("BATCH_ECDSA") { s.define("HAZYNC_BATCH_ECDSA", "1"); }
    s.define("HAZYNC_LIFTX_OVM", "1");
    s.define("HAZYNC_SHA_OVM", "1");   // secp-0202: libsecp's SHA-256 compression on OpenVM's extension
    s.compile("secp256k1");

    let tus = ["script/interpreter.cpp", "script/script.cpp", "script/script_error.cpp", "primitives/transaction.cpp",
        "pubkey.cpp", "hash.cpp", "uint256.cpp", "crypto/sha256.cpp", "crypto/sha512.cpp", "crypto/ripemd160.cpp",
        "crypto/sha1.cpp", "crypto/hmac_sha512.cpp", "util/strencodings.cpp", "crypto/hex_base.cpp",
        "consensus/tx_check.cpp", "consensus/merkle.cpp", "arith_uint256.cpp", "pow.cpp", "chain.cpp",
        "kernel/chainparams.cpp", "primitives/block.cpp", "util/chaintype.cpp", "util/moneystr.cpp"];
    let mut b = cc::Build::new();
    for m in &maps { b.flag(m); }
    b.cpp(true).compiler(&gpp).archiver(&ar).flag("-march=rv32im").flag("-mabi=ilp32").flag("-std=c++20")
        .flag("-fexceptions").flag("-fno-rtti").opt_level(3).warnings(false).flag("-fno-strict-aliasing")
        .flag("-ffunction-sections").flag("-fdata-sections")
        .include(&shim).include(&core).include(format!("{secp}/include"));
    // Hazync's Core-side levers (this driver calls verify_inputs_batch directly). Each is "a cheaper way to compute the
    // same bytes" (patches/libzync/0101). The libzync profile's list (libzync/src/profile.rs LIBZYNC_LEVERS) plus
    // HAZYNC_HASHWRITER_BUF, which the product's libzync image does not set (Fable f1 L7, 30.11.2026): on the engine
    // HashWriter's 512-byte staging path runs under every sighash and tagged hash, so what covers it is the engine's own
    // runs (Core's vectors, engine/results/core_vectors, and the block differentials), not the product's review.
    for d in ["HAZYNC_SHA_FASTPATH", "HAZYNC_SHA_D64_ACCEL", "HAZYNC_SHA_STREAM", "HAZYNC_HASHWRITER_BUF",
              "HAZYNC_LAZY_TXID", "HAZYNC_H160_MEMO", "HAZYNC_LEGACY_SIGHASH", "HAZYNC_D64_STREAM",
              "HAZYNC_RAW_TXID", "HAZYNC_PUBKEY_MEMO", "HAZYNC_LEAF_ONEBUF", "HAZYNC_TXDATA_LAZY", "HAZYNC_AGG_LITE", "HAZYNC_TX_ONCE"] { b.define(d, "1"); }
    // ⚠ `noscripts` is NOT a feature of the engine manifest (Cargo.toml.in): only an inherited environment variable can
    // set CARGO_FEATURE_NOSCRIPTS (cargo passes its environment to build scripts), as it can _BATCH_ECDSA, _REGTEST,
    // _SIGNET. Not silent: chain_profile() then reports assumevalid (bit 1, hz_no_scripts) and the image id moves, so a
    // pinned verifier refuses it (review R4-4 I-1). Build from a clean environment (reproduce/engine-ids.sh does).
    if std::env::var("CARGO_FEATURE_NOSCRIPTS").is_ok() { b.define("HAZYNC_NO_SCRIPTS", "1"); }
    println!("cargo:rerun-if-env-changed=CARGO_FEATURE_NOSCRIPTS");
    // The network, as prover/methods/guest/build.rs sets it: the C half (Core's chainparams, signet.cpp) follows the
    // cargo features the Rust half is built with, and HAZYNC_NETWORK must say the same (26.11.2026: a regtest build
    // without these defines ran Core's mainnet params under regtest Rust, and the guest's own check refused it,
    // "left: 144, right: 2016").
    println!("cargo:rerun-if-env-changed=HAZYNC_NETWORK");
    let regtest = std::env::var("CARGO_FEATURE_REGTEST").is_ok();
    let signet = std::env::var("CARGO_FEATURE_SIGNET").is_ok();
    let net = std::env::var("HAZYNC_NETWORK").unwrap_or_default();
    assert!(!(regtest && signet), "the guest's `regtest` and `signet` features are exclusive");
    assert_eq!(regtest, net == "regtest", "the guest's `regtest` feature and HAZYNC_NETWORK ({net:?}) disagree");
    assert_eq!(signet, net == "signet", "the guest's `signet` feature and HAZYNC_NETWORK ({net:?}) disagree");
    if regtest { b.define("HAZYNC_REGTEST", "1"); }
    // hazync#794, as prover/methods/guest/build.rs: the guest's C heap recycles freed blocks (src/c_heap.rs), and the C++
    // side keeps the legacy sighash cache's key where that free() clears it. A Core tree without patch 0101's hz_lsh_key
    // hunk must not build (it would leave the key unset).
    b.define("HAZYNC_C_HEAP_RECYCLE", "1");
    let interp = std::fs::read_to_string(format!("{core}/script/interpreter.cpp")).expect("read script/interpreter.cpp");
    assert!(interp.contains("hz_lsh_key[0] = c.vin_data;") && interp.contains("const void* hz_lsh_key[2] = {nullptr, nullptr};"),
        "{core}/script/interpreter.cpp lacks patches/libzync/0101's hz_lsh_key hunk (hazync#794): rebuild the engine base (engine/guest/base.sh)");
    if signet { b.define("HAZYNC_SIGNET", "1"); b.file(format!("{core}/signet.cpp")); }
    for t in tus { b.file(format!("{core}/{t}")); }
    b.file(format!("{hzc}/verify_input.cpp")).file(format!("{hzc}/core_tx_rules.cpp"));
    // core_block_rules.cpp #includes Core's functions lifted VERBATIM out of validation.cpp / pow.cpp, exactly as
    // prover/methods/guest/build.rs does (same signatures, same "\n}\n" end rule).
    let out_dir = std::env::var("OUT_DIR").unwrap();
    let validation = std::fs::read_to_string(format!("{core}/validation.cpp")).unwrap();
    let pow = std::fs::read_to_string(format!("{core}/pow.cpp")).unwrap();
    let mut inc = String::new();
    let lift = |src: &str, sig: &str, inc: &mut String| {
        let from = src.find(sig).unwrap_or_else(|| panic!("not found: {sig}"));
        let body = &src[from..]; let end = body.find("\n}\n").unwrap();
        inc.push_str(&body[..end + 3]); inc.push('\n');
    };
    lift(&pow, "unsigned int GetNextWorkRequired(const CBlockIndex* pindexLast, const CBlockHeader *pblock, const Consensus::Params& params)\n{", &mut inc);
    for sig in ["CAmount GetBlockSubsidy(int nHeight, const Consensus::Params& consensusParams)\n{",
                "static bool CheckWitnessMalleation(const CBlock& block, bool expect_witness_commitment, BlockValidationState& state)\n{",
                "static unsigned int GetBlockScriptFlags(const CBlockIndex& block_index, const ChainstateManager& chainman)\n{",
                "static bool ContextualCheckBlockHeader(const CBlockHeader& block, BlockValidationState& state, BlockManager& blockman, const ChainstateManager& chainman, const CBlockIndex* pindexPrev) EXCLUSIVE_LOCKS_REQUIRED(::cs_main)\n{",
                "static bool ContextualCheckBlock(const CBlock& block, BlockValidationState& state, const ChainstateManager& chainman, const CBlockIndex* pindexPrev)\n{"] {
        lift(&validation, sig, &mut inc);
    }
    std::fs::write(format!("{out_dir}/core_extract.inc"), inc).unwrap();
    b.include(&out_dir).file(format!("{hzc}/core_block_rules.cpp"));
    // The product build's two guards, on what THIS build compiles (Fable f1 L9, 30.11.2026).
    // I1: the C++ catch sites the guest can reach are exactly the reviewed ones (a caught exception turns a refusal
    // into "script false", so a new one must be reviewed first).
    {
        let mut roots: Vec<String> = tus.iter().map(|tu| format!("{core}/{tu}")).collect();
        roots.push(format!("{core}/signet.cpp"));
        for f in ["verify_input.cpp", "core_tx_rules.cpp", "core_block_rules.cpp"] { roots.push(format!("{hzc}/{f}")); }
        let dirs = vec![shim.clone(), core.clone(), format!("{secp}/include"), out_dir.clone()];
        let found = reachable_catches(&roots, &dirs);
        let want: Vec<(String, String)> = REVIEWED_CATCHES.iter().map(|(a, b)| (a.to_string(), b.to_string())).collect();
        assert!(found == want, "the C++ catch sites the engine guest can reach changed (a Core bump, a new source, an \
            engine patch?). The guest has no unwinding: each must be reviewed and listed in REVIEWED_CATCHES \
            (prover/methods/guest/build_guards.rs).\nfound: {found:#?}\nreviewed: {want:#?}");
    }
    // -Werror=return-type on our own C/C++, with the defines the real build used (the HAZYNC_* levers included).
    {
        let defs: Vec<String> = b.get_compiler().args().iter().map(|a| a.to_string_lossy().into_owned())
            .filter(|a| a.starts_with("-D")).collect();
        let mut args: Vec<String> = ["-I", &shim, "-I", &core, "-I", &format!("{secp}/include"), "-I", &secp,
            "-I", &format!("{secp}/src"), "-I", &out_dir].iter().map(|x| x.to_string()).collect();
        args.extend(["-DECMULT_WINDOW_SIZE=15", "-DECMULT_GEN_KB=22", "-DENABLE_MODULE_SCHNORRSIG=1",
            "-DENABLE_MODULE_EXTRAKEYS=1", "-DUSE_EXTERNAL_DEFAULT_CALLBACKS=1", "-DHAZYNC_LIFTX_OVM=1", "-DHAZYNC_SHA_OVM=1"]
            .iter().map(|x| x.to_string()));
        args.extend(defs);
        let cxx = &["-std=c++20", "-fexceptions", "-fno-rtti"][..];
        for f in ["verify_input.cpp", "core_tx_rules.cpp", "core_block_rules.cpp"] {
            return_type_check(&gpp, &format!("{hzc}/{f}"), cxx, &args, &out_dir);
        }
        let mut cargs = args.clone();
        if feat("BATCH_ECDSA") { cargs.push("-DHAZYNC_BATCH_ECDSA=1".into()); }
        return_type_check(&gcc, &format!("{hzc}/cshims.c"), &[], &cargs, &out_dir);
    }
    b.compile("core");
    let sd = lib_dir(&gcc, "-print-file-name=libstdc++.a"); let cd = lib_dir(&gcc, "-print-file-name=libc.a");
    let gd = lib_dir(&gcc, "-print-libgcc-file-name");
    for d in [sd, cd, gd] { println!("cargo:rustc-link-search=native={d}"); }
    for l in ["stdc++", "gcc", "c", "nosys"] { println!("cargo:rustc-link-lib=static={l}"); }
    println!("cargo:rustc-link-arg=--allow-multiple-definition");
}
