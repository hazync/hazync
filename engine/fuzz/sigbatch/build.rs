// Builds the sides of the batch-signature differential fuzz (README.md):
//  * ENGINE libsecp: v0.5.1 + engine/guest/secp-0201 + secp-0202, with engine/guest/build.rs's defines, exactly as
//    engine/guest/difftest builds it (that harness covers the direct path; this one covers the HINTED batch path).
//  * PRISTINE libsecp: v0.5.1 unpatched, its symbols renamed `pristine_*` so both link.
//  * The Rust half of the hooks, from the SHIPPED text (../../guest/batch_ecdsa_ovm.rs + msm_ovm.rs, edits.py's
//    hz_fe_sqrt), plus the positive controls: the files before review round 1 (../../guest/batch-test/old/) and two
//    one-line breaks of the shipped file. Every module keeps its own statics; src/main.rs picks one per run.
//  * Two probe copies of msm_ovm.rs (shipped, old) whose window size a test can force (the MSM pass).
use std::{env, fs, path::{Path, PathBuf}, process::Command};

const V051: &str = "642c885b6102725e25623738529895a95addc4f4";

fn run(c: &mut Command) -> String {
    let o = c.output().unwrap_or_else(|e| panic!("{c:?}: {e}"));
    assert!(o.status.success(), "{c:?} failed: {}", String::from_utf8_lossy(&o.stderr));
    String::from_utf8_lossy(&o.stdout).into_owned()
}
fn git(dir: &Path) -> Command { let mut c = Command::new("git"); c.arg("-C").arg(dir); c }
fn checkout(src: &str, dst: &Path) {
    if dst.exists() { fs::remove_dir_all(dst).unwrap(); }
    run(Command::new("git").args(["clone", "-q", "--no-checkout", src]).arg(dst));
    run(git(dst).args(["-c", "advice.detachedHead=false", "checkout", "-q", V051]));
    assert_eq!(run(git(dst).args(["rev-parse", "HEAD"])).trim(), V051);
    assert_eq!(run(git(dst).args(["status", "--porcelain"])).trim(), "", "{dst:?} is not pristine");
}
fn strip(s: &str) -> String { s.lines().filter(|l| !l.trim_start().starts_with("//!")).collect::<Vec<_>>().join("\n") }
fn once(s: &str, from: &str, to: &str, what: &str) -> String {
    assert_eq!(s.matches(from).count(), 1, "build.rs: `{what}` must occur exactly once in the text");
    s.replacen(from, to, 1)
}
/// A batch module: batch_ecdsa_ovm.rs with its msm_ovm.rs inlined, `#[no_mangle]` dropped (src/main.rs dispatches).
fn batch_module(dir: &Path) -> String {
    let b = fs::read_to_string(dir.join("batch_ecdsa_ovm.rs")).unwrap();
    let m = fs::read_to_string(dir.join("msm_ovm.rs")).unwrap();
    let b = once(&b, "#[path = \"msm_ovm.rs\"]\nmod msm;", &format!("mod msm {{\n{}\n}}", strip(&m)), "mod msm");
    let b = once(&b, "#[no_mangle]\npub unsafe extern \"C\" fn hazync_batch_defer(", "pub unsafe extern \"C\" fn hazync_batch_defer(", "#[no_mangle] hazync_batch_defer");
    strip(&b)
}
/// An msm module whose window size src/main.rs can force (crate::FORCE_C, 0 = the file's own choice); returns the
/// text and the top of the file's window range.
fn msm_probe(path: &Path) -> (String, usize) {
    let m = fs::read_to_string(path).unwrap();
    let i = m.find("let c = (1..=").expect("the window choice moved") + "let c = (1..=".len();
    let top: String = m[i..].chars().take_while(|c| c.is_ascii_digit()).collect();
    let from = format!("let c = (1..={top}usize).min_by_key(|&c| cost(&bits, c)).unwrap();");
    let to = format!("let c = match crate::FORCE_C.load(core::sync::atomic::Ordering::Relaxed) {{ 0 => (1..={top}usize).min_by_key(|&c| cost(&bits, c)).unwrap(), f => f }};");
    (once(&strip(&m), &from, &to, &from), top.parse().unwrap())
}

fn main() {
    let here = PathBuf::from(env::var("CARGO_MANIFEST_DIR").unwrap());
    let out = PathBuf::from(env::var("OUT_DIR").unwrap());
    let guest = here.join("../../guest");
    let old = guest.join("batch-test/old");
    for f in ["batch_ecdsa_ovm.rs", "msm_ovm.rs", "edits.py", "secp-0201-openvm-batch-liftx.patch", "secp-0202-sha-openvm-native.patch",
              "batch-test/old/batch_ecdsa_ovm.rs", "batch-test/old/msm_ovm.rs", "difftest/src/shim.c"] {
        println!("cargo:rerun-if-changed={}", guest.join(f).display());
    }
    println!("cargo:rerun-if-changed=build.rs");
    println!("cargo:rerun-if-env-changed=HZ_SECP_REPO");

    // ---- libsecp: two checkouts of v0.5.1 (as difftest/build.rs) ----
    let home = env::var("HOME").unwrap();
    let cache = format!("{home}/.cache/hz-libzync-base/secp256k1");
    let src = env::var("HZ_SECP_REPO").ok().or_else(|| Path::new(&cache).join(".git").exists().then(|| cache.clone()))
        .unwrap_or_else(|| "https://github.com/bitcoin-core/secp256k1.git".into());
    let pristine = out.join("secp-pristine");
    let engine = out.join("secp-engine");
    checkout(&src, &pristine);
    checkout(&src, &engine);
    for p in ["secp-0201-openvm-batch-liftx.patch", "secp-0202-sha-openvm-native.patch"] {
        let p = guest.join(p).canonicalize().unwrap();
        run(git(&engine).arg("apply").arg("--check").arg(&p));
        run(git(&engine).arg("apply").arg(&p));
    }
    fs::write(out.join("secp_source.txt"), format!("{src} @ {V051}\n")).unwrap();
    let files = |d: &Path| ["src/secp256k1.c", "src/precomputed_ecmult.c", "src/precomputed_ecmult_gen.c"].map(|f| d.join(f));
    let base = |d: &Path| {
        let mut b = cc::Build::new();
        b.include(d).include(d.join("src")).include(d.join("include")).opt_level(3).warnings(false)
            .define("ENABLE_MODULE_SCHNORRSIG", "1").define("ENABLE_MODULE_EXTRAKEYS", "1");
        b
    };
    let mut e = base(&engine);
    e.define("ECMULT_WINDOW_SIZE", "15").define("ECMULT_GEN_KB", "22").define("USE_EXTERNAL_DEFAULT_CALLBACKS", "1")
        .define("HAZYNC_BATCH_ECDSA", "1").define("HAZYNC_LIFTX_OVM", "1").define("HAZYNC_SHA_OVM", "1")
        .define("USE_FORCE_WIDEMUL_INT64", "1").flag("-fno-strict-aliasing");
    for f in files(&engine) { e.file(f); }
    e.file(guest.join("difftest/src/shim.c"));
    e.compile("secp_engine");
    let mut p = base(&pristine);
    for f in files(&pristine) { p.file(f); }
    let objs = p.compile_intermediates();
    let rel = out.join("pristine_rel.o");
    run(Command::new("ld").arg("-r").arg("-o").arg(&rel).args(&objs));
    let syms: Vec<String> = run(Command::new("nm").args(["-g", "--defined-only", "-j"]).arg(&rel))
        .lines().map(|l| l.trim().to_string()).filter(|l| !l.is_empty()).collect();
    assert!(syms.iter().any(|s| s == "secp256k1_ecdsa_verify"));
    fs::write(out.join("pristine.syms"), syms.iter().map(|s| format!("{s} pristine_{s}\n")).collect::<String>()).unwrap();
    let ren = out.join("pristine_ren.o");
    run(Command::new("objcopy").arg(format!("--redefine-syms={}", out.join("pristine.syms").display())).arg(&rel).arg(&ren));
    let lib = out.join("libsecp_pristine.a");
    let _ = fs::remove_file(&lib);
    run(Command::new("ar").arg("crs").arg(&lib).arg(&ren));
    println!("cargo:rustc-link-search=native={}", out.display());
    println!("cargo:rustc-link-lib=static=secp_pristine");

    // ---- the batch modules: shipped, old (before review round 1), two one-line controls ----
    let shipped = batch_module(&guest);
    fs::write(out.join("batch_shipped.rs"), &shipped).unwrap();
    fs::write(out.join("batch_old.rs"), batch_module(&old)).unwrap();
    // control A: the hinted path without the per-signature acceptance test (a deferred R need not match r / parity)
    let a = "    if !accept_r(kind, x.as_le_bytes(), y.as_le_bytes(), &rr_s, &le(&rl)) { FALLBACK += 1; return 0; }\n";
    fs::write(out.join("batch_ctl_no_accept_r.rs"), once(&shipped, a, "", "the hinted accept_r line")).unwrap();
    // control B: review R1-3 #1 alone: from_xy maps (0,0) to the identity, which the MSM drops
    fs::write(out.join("batch_ctl_from_xy.rs"),
        once(&shipped, "P::from_xy_nonidentity(x.clone(), y.clone())", "P::from_xy(x.clone(), y.clone())", "from_xy_nonidentity")).unwrap();

    // ---- MSM probes ----
    let (ms, ms_top) = msm_probe(&guest.join("msm_ovm.rs"));
    let (mo, mo_top) = msm_probe(&old.join("msm_ovm.rs"));
    fs::write(out.join("msm_shipped_probe.rs"), ms).unwrap();
    fs::write(out.join("msm_old_probe.rs"), mo).unwrap();
    println!("cargo:rustc-env=HZ_MSM_TOP_SHIPPED={ms_top}");
    println!("cargo:rustc-env=HZ_MSM_TOP_OLD={mo_top}");

    // ---- hz_fe_sqrt from edits.py (OpenVM's hinted Sqrt has no host implementation: x.sqrt() -> host_sqrt) ----
    let ed = fs::read_to_string(guest.join("edits.py")).unwrap();
    let start = "#[no_mangle]\npub unsafe extern \"C\" fn hz_fe_sqrt(";
    assert_eq!(ed.matches(start).count(), 1, "edits.py: hz_fe_sqrt moved");
    let i = ed.find(start).unwrap();
    let j = i + ed[i..].find("\n}\n").expect("edits.py: hz_fe_sqrt's end") + 3;
    let sq = once(&ed[i + "#[no_mangle]\n".len()..j], "match x.sqrt() {", "match crate::host_sqrt(&x) {", "x.sqrt()");
    fs::write(out.join("hz_fe_sqrt.rs"), sq).unwrap();

    // ---- FFI to both libraries ----
    let fns: &[(&str, &str, &str)] = &[
        ("context_create", "flags: u32", "*mut c_void"),
        ("ec_pubkey_parse", "ctx: *const c_void, pk: *mut u8, input: *const u8, len: usize", "i32"),
        ("ec_pubkey_serialize", "ctx: *const c_void, out: *mut u8, len: *mut usize, pk: *const u8, flags: u32", "i32"),
        ("ec_pubkey_create", "ctx: *const c_void, pk: *mut u8, sk: *const u8", "i32"),
        ("ecdsa_signature_parse_compact", "ctx: *const c_void, sig: *mut u8, input64: *const u8", "i32"),
        ("ecdsa_signature_serialize_compact", "ctx: *const c_void, out64: *mut u8, sig: *const u8", "i32"),
        ("ecdsa_signature_normalize", "ctx: *const c_void, out: *mut u8, sig: *const u8", "i32"),
        ("ecdsa_verify", "ctx: *const c_void, sig: *const u8, msg32: *const u8, pk: *const u8", "i32"),
        ("ecdsa_sign", "ctx: *const c_void, sig: *mut u8, msg32: *const u8, sk: *const u8, noncefp: *const c_void, ndata: *const c_void", "i32"),
        ("xonly_pubkey_parse", "ctx: *const c_void, xpk: *mut u8, input32: *const u8", "i32"),
        ("xonly_pubkey_serialize", "ctx: *const c_void, out32: *mut u8, xpk: *const u8", "i32"),
        ("xonly_pubkey_tweak_add_check", "ctx: *const c_void, tweaked32: *const u8, parity: i32, xpk: *const u8, tweak32: *const u8", "i32"),
        ("keypair_create", "ctx: *const c_void, kp: *mut u8, sk: *const u8", "i32"),
        ("keypair_xonly_pub", "ctx: *const c_void, xpk: *mut u8, parity: *mut i32, kp: *const u8", "i32"),
        ("schnorrsig_sign32", "ctx: *const c_void, sig64: *mut u8, msg32: *const u8, kp: *const u8, aux32: *const u8", "i32"),
        ("schnorrsig_verify", "ctx: *const c_void, sig64: *const u8, msg: *const u8, len: usize, xpk: *const u8", "i32"),
    ];
    let mut f = String::from("use core::ffi::c_void;\n");
    for (lib, pre) in [("engine", ""), ("pristine", "pristine_")] {
        f += &format!("pub mod {lib} {{\n    use super::*;\n    extern \"C\" {{\n");
        for (n, a, r) in fns { f += &format!("        #[link_name = \"{pre}secp256k1_{n}\"] pub fn {n}({a}) -> {r};\n"); }
        f += "    }\n    pub fn lib() -> super::Lib { super::Lib {\n";
        for (n, _, _) in fns { f += &format!("        {n},\n"); }
        f += "    } }\n}\n";
    }
    f += "pub struct Lib {\n";
    for (n, a, r) in fns {
        let tys: Vec<&str> = a.split(", ").map(|x| x.split_once(": ").unwrap().1).collect();
        f += &format!("    pub {n}: unsafe extern \"C\" fn({}) -> {r},\n", tys.join(", "));
    }
    f += "}\n";
    fs::write(out.join("ffi.rs"), f).unwrap();
}
