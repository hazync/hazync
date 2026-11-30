// Build-time guards shared by this build script and the engine guest's (engine/guest/build.rs includes this file from
// the assembled copy of this directory; Fable f1 L9, 30.11.2026: the engine build had neither). Plain items, no `use`
// outside the functions, so it can be include!()d into either.

/// I1 (2026-11-05): every C++ `catch` the guest can reach, PINNED. The guest has no C++ unwinding: a throw aborts it.
/// Where Core catches an exception and REJECTS, the abort rejects too (no proof); a Core catch that recovers and
/// CONTINUES would make a valid block abort (a liveness gap). Both sites below reject the block (reviewed):
///   - script/interpreter.cpp, EvalScript: catch (...) -> SCRIPT_ERR_UNKNOWN_ERROR, and every EvalScript caller in
///     VerifyScript then fails the input (Core's own script_tests: 68 such cases agree, core_vectors/RESULT_*).
///   - signet.cpp, SignetTxs::Create: a malformed solution -> nullopt -> CheckSignetBlockSolution false.
/// (Core's logging.h catches and continues, but coreshim/logging.h replaces it: the walk below resolves headers as the
/// compiler does, shim first.) A new, moved-to-another-file or changed catch (a Core bump, a new source) fails the
/// build until it is reviewed and listed here.
const REVIEWED_CATCHES: &[(&str, &str)] = &[
    ("script/interpreter.cpp", "catch (...)"),
    ("signet.cpp", "} catch (const std::exception&) {"),
];

/// Every `catch (` line in `roots` and everything they #include, resolved against `dirs` in order (system headers,
/// found in none, are skipped). Returns (path relative to its include dir, trimmed line), sorted.
fn reachable_catches(roots: &[String], dirs: &[String]) -> Vec<(String, String)> {
    use std::collections::BTreeSet;
    let rel = |p: &std::path::Path| -> String {
        for d in dirs {
            if let Ok(r) = p.strip_prefix(d) { return r.to_string_lossy().into_owned(); }
        }
        p.file_name().unwrap().to_string_lossy().into_owned()
    };
    let mut seen: BTreeSet<std::path::PathBuf> = BTreeSet::new();
    let mut todo: Vec<std::path::PathBuf> = roots.iter().map(std::path::PathBuf::from).collect();
    let mut out: BTreeSet<(String, String)> = BTreeSet::new();
    while let Some(f) = todo.pop() {
        let Ok(f) = f.canonicalize() else { continue };
        if !seen.insert(f.clone()) { continue; }
        let src = std::fs::read_to_string(&f).unwrap_or_else(|e| panic!("catch audit: {}: {e}", f.display()));
        for line in src.lines() {
            let t = line.trim();
            if t.starts_with("//") { continue; }
            if t.contains("catch (") || t.contains("catch(") { out.insert((rel(&f), t.to_string())); }
            let Some(rest) = t.strip_prefix("#include") else { continue };
            let rest = rest.trim();
            let (quoted, name) = match rest.chars().next() {
                Some('"') => (true, rest[1..].split('"').next().unwrap_or("")),
                Some('<') => (false, rest[1..].split('>').next().unwrap_or("")),
                _ => continue,
            };
            let mut cands: Vec<std::path::PathBuf> = Vec::new();
            if quoted { cands.push(f.parent().unwrap().join(name)); }
            cands.extend(dirs.iter().map(|d| std::path::Path::new(d).join(name)));
            if let Some(c) = cands.into_iter().find(|c| c.is_file()) { todo.push(c); }
        }
    }
    out.into_iter().collect()
}

/// The return-type check (see the product build.rs, "Tell cargo what this build actually depends on"): the real build
/// passes -w, which hides UB in our own sources, so each of OUR files is compiled once more with only
/// -Werror=return-type, the objects thrown away. `args` are the real build's arch, include and define flags.
#[allow(dead_code)]
fn return_type_check(compiler: &str, src: &str, lang: &[&str], args: &[String], out: &str) {
    let mut c = std::process::Command::new(compiler);
    c.args(["-march=rv32im", "-mabi=ilp32", "-O3", "-fno-strict-aliasing"]).args(lang)
        .args(["-Werror=return-type", "-Wreturn-type"]).args(args)
        .args(["-c", src, "-o", &format!("{out}/warncheck.o")]);
    let st = c.status().expect("run the guest warning check");
    assert!(st.success(), "guest warning check FAILED on {src} (see the diagnostic above). This compile exists because \
        the real build passes -w, which hides UB in our own sources. Fix the source; do not remove this check.");
}
