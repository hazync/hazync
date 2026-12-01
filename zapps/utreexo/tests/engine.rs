//! The utreexo zAPP's ENGINE proofs in its verifier (engine/VERIFIER.md): the engine's base (roots after block 100)
//! and a tip step 100 -> 150 on it, both over keys-ch's core proof of mainnet 1..200, checked under their pinned keys
//! by the statement checks; then the refusals. `--features tip`.
#![cfg(feature = "tip")]
use swiftsync_verify::{hex32, EngineKey, Verdict};
use zapp_utreexo::*;

const D: &str = concat!(env!("CARGO_MANIFEST_DIR"), "/tests/data/engine");
const BASE_ID: &str = "c43609d556968a5bddcc0fa5d54f609b4179320b2bc4c954a68a59d59fce0543";
const TIP_ID: &str = "15b04231f3691f4258f6def4fc8f6492e75b191223784ae5b70aaff7192b92b3";
const CORE_ID: &str = "b65280b6ca504eded846fcae266a0ea463841f05930176de879d020f5d695bb2";
const BASE_PIN: &str = "5cb55df3bc44ee547cf9c15d84f8718e88aca563faf09a5f58a4b8f8bb966fe8";
const TIP_PIN: &str = "255e13c9ef87f3e827bfecf31dd80cc93f2eb0c759c66dd8ab62b3d6e0092e73";
// mainnet blocks as explorers print them
const H100: &str = "000000007bc154e0fa7ea32218a72fe2c1bb9f86cf8c9ebf9a715ed27fdb229a";
const H150: &str = "000000009ca75733b4cf527fe193b919201a2ed38c9e147a5665fdfade551f4d";
const H200: &str = "000000008f1a7008320c16b8402b7f11e82951f44ca2663caf6860ab2eeef320";
const NOW: u64 = 1_800_000_000;

fn rd(n: &str) -> Vec<u8> {
    std::fs::read(format!("{D}/{n}")).unwrap_or_else(|e| panic!("{D}/{n}: {e}"))
}

fn show(checks: &[(bool, String)]) {
    for (ok, s) in checks {
        eprintln!("  [{}] {}", if *ok { "ok" } else { "FAIL" }, &s[..s.len().min(160)]);
    }
}

#[test]
fn engine_base_100() {
    let (file, vk) = (rd("base100.hze"), rd("base100.vk"));
    let key = EngineKey { bytes: &vk, pin: hex32(BASE_PIN).unwrap() };
    let base = |f: &[u8], id: &str, k: &EngineKey, at: Option<(u32, &str)>, tip: Option<(u32, &str)>| {
        let s = |e: Option<(u32, &str)>| e.map(|(h, x)| format!("{h}:{x}"));
        verify_utreexo_on("mainnet", f, id, k, CORE_ID, NOW, s(at).as_deref(), s(tip).as_deref())
    };
    let r = base(&file, BASE_ID, &key, Some((100, H100)), Some((200, H200)));
    show(&r.checks);
    assert!(r.checks.iter().all(|(ok, _)| *ok));
    assert_eq!(r.verdict, Verdict::FromGenesis(200), "a chain of 200 blocks is below Core's minimum work");
    let z = r.statement.as_ref().unwrap();
    assert_eq!((z.height, z.core_height), (100, 200));
    assert!(r.identity_checked);
    let refused = |r: UtreexoReport, why: &str| {
        assert_eq!(r.verdict, Verdict::Fail, "{why}");
        assert!(r.statement.is_none(), "{why}: a FAIL report carries no statement");
    };
    // another block at 100, another core tip (below the minimum work, a block not on your chain is FAIL)
    refused(base(&file, BASE_ID, &key, Some((100, H150)), Some((200, H200))), "another block 100");
    refused(base(&file, BASE_ID, &key, Some((100, H100)), Some((200, H150))), "another core tip");
    // the journal (the file's tail) changed
    let mut j = file.clone();
    let n = j.len() - 40;
    j[n] ^= 1;
    refused(base(&j, BASE_ID, &key, None, None), "journal changed");
    // a byte of the proof changed
    let mut p = file.clone();
    p[5000] ^= 1;
    refused(base(&p, BASE_ID, &key, None, None), "proof changed");
    // another image id, the wrong pin, another image's key
    refused(base(&file, TIP_ID, &key, None, None), "another image id");
    let bad = EngineKey { bytes: &vk, pin: hex32(TIP_PIN).unwrap() };
    refused(base(&file, BASE_ID, &bad, None, None), "a pin that is not the key's");
    let tvk = rd("step150.vk");
    let other = EngineKey { bytes: &tvk, pin: hex32(TIP_PIN).unwrap() };
    refused(base(&file, BASE_ID, &other, None, None), "the tip image's key for the base proof");
    // the tip step's proof where the base belongs (its own key: a real proof, but not a base statement of this image)
    refused(base(&rd("step150.hze"), TIP_ID, &other, None, None), "a tip proof as a base");
    // another core image trusted
    refused(verify_utreexo_on("mainnet", &file, BASE_ID, &key, TIP_ID, NOW, None, None), "another core image");
    // the wrong network
    refused(verify_utreexo_on("signet", &file, BASE_ID, &key, CORE_ID, NOW, None, None), "signet");
    // not an engine proof file
    refused(verify_utreexo_on("mainnet", &[1, 0, 0, 0, 9], BASE_ID, &key, CORE_ID, NOW, None, None), "not an engine proof file");
}

#[test]
fn engine_tip_step_150() {
    let (file, vk) = (rd("step150.hze"), rd("step150.vk"));
    let key = EngineKey { bytes: &vk, pin: hex32(TIP_PIN).unwrap() };
    let tip = |f: &[u8], base: &str, at: Option<(u32, &str)>| {
        let at = at.map(|(h, x)| format!("{h}:{x}"));
        verify_utreexo_tip_on("mainnet", f, TIP_ID, &key, base, CORE_ID, NOW, at.as_deref(), Some(&format!("200:{H200}")))
    };
    let r = tip(&file, BASE_ID, Some((150, H150)));
    show(&r.report.checks);
    assert!(r.report.checks.iter().all(|(ok, _)| *ok));
    assert_eq!(r.report.verdict, Verdict::FromGenesis(200));
    assert_eq!(r.report.statement.as_ref().unwrap().height, 150);
    assert!(r.tip.is_some());
    let refused = |r: TipReport, why: &str| {
        assert_eq!(r.report.verdict, Verdict::Fail, "{why}");
        assert!(r.report.statement.is_none() && r.tip.is_none(), "{why}");
    };
    refused(tip(&file, BASE_ID, Some((150, H100))), "another block 150");
    refused(tip(&file, TIP_ID, Some((150, H150))), "another base image");
    let mut j = file.clone();
    let n = j.len() - 40;
    j[n] ^= 1;
    refused(tip(&j, BASE_ID, None), "journal changed");
}
