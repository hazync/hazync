//! `swiftsync-verify --version` / `-V`: a stranger's first command (engine/stranger-test.sh step 1) must self-identify
//! as the ENGINE verifier and name the published image, with exit 0 — not a bare crate version, and never a
//! fall-through to usage() and `SWIFTSYNC_VERIFY_FAIL`, which reads as a broken download of the headline asset.
use std::process::Command;

fn run(flag: &str) -> (i32, String) {
    let o = Command::new(env!("CARGO_BIN_EXE_swiftsync-verify"))
        .arg(flag)
        .output()
        .unwrap();
    (
        o.status.code().unwrap_or(-1),
        String::from_utf8_lossy(&o.stdout).to_string() + &String::from_utf8_lossy(&o.stderr),
    )
}

#[test]
fn version_self_identifies_as_the_engine_verifier() {
    let mainnet = swiftsync_verify::Image::by_network("mainnet").expect("mainnet image").method_id_hex;
    for flag in ["--version", "-V"] {
        let (rc, out) = run(flag);
        assert_eq!(rc, 0, "{flag} should exit 0, got {rc}: {out}");
        assert!(!out.contains("HAZYNC_VERIFY_FAIL"), "{flag} must not look like a failure: {out}");
        assert!(out.contains("engine chain verifier"), "{flag} must self-identify as the engine verifier: {out}");
        let v = env!("CARGO_PKG_VERSION");
        assert!(out.contains(&format!("hazync-verify {v}")), "{flag} must print the crate version {v}: {out}");
        assert!(out.contains("(libzync engine)"), "{flag} must name the engine, not the retired crate: {out}");
        assert!(out.contains(mainnet), "{flag} must print the published mainnet image id {mainnet}: {out}");
    }
}

// Control: with NO recognised argument the binary still refuses (usage), so --version is a real added path, not the
// pre-existing fall-through. An unknown flag is bad arguments, exit non-zero.
#[test]
fn an_unknown_flag_still_fails() {
    let (rc, out) = run("--not-a-real-flag");
    assert_ne!(rc, 0, "an unknown flag must fail, got exit 0: {out}");
    assert!(out.contains("HAZYNC_VERIFY_FAIL"), "an unknown flag is still a usage failure: {out}");
}
