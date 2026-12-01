//! The header-chain zAPP's ENGINE proofs in its verifier (engine/VERIFIER.md): the engine's proof of mainnet headers
//! 0..4,031 (keys-hdr, proved on CPU 26.11; `hzengine wasm-inputs` wrote the file, key and pin), checked by
//! verify_headers under the pinned key, the tip compared with block 4,031's hash; then the refusals.
use swiftsync_verify::{hex32, EngineKey, Verdict};
use zapp_headers::*;

const D: &str = concat!(env!("CARGO_MANIFEST_DIR"), "/tests/data/engine4031");
/// block 4,031 as explorers print it (the double SHA-256 of the 4,032nd header of the proved list)
const TIP: &str = "00000000f037ad09d0b05ee66b8c1da83030abaf909d2b1bf519c3c7d2cd3fdf";
/// block 4,031 as a tip source: the caller's current tip
static TIP4031: std::sync::LazyLock<String> = std::sync::LazyLock::new(|| format!("4031:{TIP}"));

fn rd(n: &str) -> Vec<u8> {
    std::fs::read(format!("{D}/{n}")).unwrap_or_else(|e| panic!("{D}/{n}: {e}"))
}

fn txt(n: &str) -> String {
    String::from_utf8(rd(n)).unwrap().trim().to_string()
}

#[test]
fn engine_header_chain_0_4031() {
    let (file, vk, id) = (rd("proof.hze"), rd("vk.bin"), txt("image_id"));
    let key = EngineKey { bytes: &vk, pin: hex32(&txt("vk.sha256")).unwrap() };
    let r = verify_headers(&[&file], &id, &key, 1_800_000_000, Some(&format!("{}@4031", *TIP4031)), None);
    for (ok, s) in &r.checks {
        eprintln!("  [{}] {}", if *ok { "ok" } else { "FAIL" }, &s[..s.len().min(160)]);
    }
    assert!(r.checks.iter().all(|(ok, _)| *ok));
    assert_eq!(r.verdict, Verdict::FromGenesis(4031), "4,032 headers are below Core's minimum work");
    assert_eq!(r.tip, swiftsync_verify::TipStatus::Current);
    assert_eq!(r.state.as_ref().unwrap().height, 4031);
    // a bare h:hash names a block of the caller's chain, not its tip height (29.11.2026): the tip unplaced
    assert_eq!(verify_headers(&[&file], &id, &key, 1_800_000_000, Some(TIP4031.as_str()), None).tip, swiftsync_verify::TipStatus::Unchecked);
    let refused = |r: &HeadersReport, why: &str| assert_eq!(r.verdict, Verdict::Fail, "{why}");
    // another expected tip
    refused(&verify_headers(&[&file], &id, &key, 1_800_000_000, Some(&format!("4031:{}", TIP.replace('f', "e"))), None), "another tip");
    // the journal (the file's tail) changed
    let mut j = file.clone();
    let n = j.len() - 20;
    j[n] ^= 1;
    refused(&verify_headers(&[&j], &id, &key, 1_800_000_000, None, None), "journal changed");
    // another pin; another image id
    let mut pin2 = key.pin;
    pin2[0] ^= 1;
    refused(&verify_headers(&[&file], &id, &EngineKey { bytes: &vk, pin: pin2 }, 1_800_000_000, None, None), "another pin");
    let mut id2 = id.clone().into_bytes();
    id2[0] = if id2[0] == b'0' { b'1' } else { b'0' };
    refused(&verify_headers(&[&file], std::str::from_utf8(&id2).unwrap(), &key, 1_800_000_000, None, None), "another image");
    // the same run twice: the second does not start where the first ended
    refused(&verify_headers(&[&file, &file], &id, &key, 1_800_000_000, None, None), "a run repeated");
    // a RISC Zero receipt's bytes
    refused(&verify_headers(&[&[1u8, 0, 0, 0, 9, 9][..]], &id, &key, 1_800_000_000, None, None), "not an engine file");
}
