// The shipped hook text, as engine/guest/difftest/build.rs and ../../sigbatch/build.rs take it: batch_ecdsa_ovm.rs with
// msm_ovm.rs inlined, and hz_fe_sqrt cut out of edits.py with its one substitution (OpenVM's hinted Sqrt has no host
// implementation: x.sqrt() -> crate::host_sqrt(&x)).
use std::{env, fs, path::PathBuf};
fn strip(s: &str) -> String { s.lines().filter(|l| !l.trim_start().starts_with("//!")).collect::<Vec<_>>().join("\n") }
fn once(s: &str, from: &str, to: &str) -> String {
    assert_eq!(s.matches(from).count(), 1, "build.rs: `{from}` must occur exactly once in the shipped text");
    s.replacen(from, to, 1)
}
fn main() {
    let here = PathBuf::from(env::var("CARGO_MANIFEST_DIR").unwrap());
    let out = PathBuf::from(env::var("OUT_DIR").unwrap());
    let guest = here.join("../../../guest");
    for f in ["batch_ecdsa_ovm.rs", "msm_ovm.rs", "edits.py"] { println!("cargo:rerun-if-changed={}", guest.join(f).display()); }
    let b = fs::read_to_string(guest.join("batch_ecdsa_ovm.rs")).unwrap();
    let m = fs::read_to_string(guest.join("msm_ovm.rs")).unwrap();
    let b = once(&b, "#[path = \"msm_ovm.rs\"]\nmod msm;", &format!("mod msm {{\n{}\n}}", strip(&m)));
    fs::write(out.join("batch.rs"), strip(&b)).unwrap();   // keeps its #[no_mangle] hazync_batch_defer
    let ed = fs::read_to_string(guest.join("edits.py")).unwrap();
    let start = "#[no_mangle]\npub unsafe extern \"C\" fn hz_fe_sqrt(";
    let i = ed.find(start).expect("edits.py: hz_fe_sqrt moved");
    assert_eq!(ed.matches(start).count(), 1);
    let j = i + ed[i..].find("\n}\n").expect("edits.py: hz_fe_sqrt's end") + 3;
    fs::write(out.join("hz_fe_sqrt.rs"), once(&ed[i..j], "match x.sqrt() {", "match crate::host_sqrt(&x) {")).unwrap();
}
