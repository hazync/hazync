//! The hints zAPP's ENGINE proof in its verifier (engine/VERIFIER.md): the published hints image's proof for H = 200 over
//! the published core image's proof of mainnet 1..200 (tests/data/engine/README.md; `hzengine wasm-inputs` wrote the
//! file, key and pin), with the hints and undo-hash files the host derived; then the refusals.
use swiftsync_verify::{hex32, EngineKey, Image, TipStatus, Verdict};
use zapp_hints::*;

const D: &str = concat!(env!("CARGO_MANIFEST_DIR"), "/tests/data/engine");
const CORE_ID: &str = "f59101e1cd98679ece7a9a46b04de150fb7d5e891855b6fa9986869fb8b66ecb";
const H200: &str = "000000008f1a7008320c16b8402b7f11e82951f44ca2663caf6860ab2eeef320";
/// block 200's hash with its last digit changed: not block 200
const NOT_H200: &str = "000000008f1a7008320c16b8402b7f11e82951f44ca2663caf6860ab2eeef321";
const NOW: u64 = 1_800_000_000;

fn rd(n: &str) -> Vec<u8> {
    std::fs::read(format!("{D}/{n}")).unwrap_or_else(|e| panic!("{D}/{n}: {e}"))
}

fn txt(n: &str) -> String {
    String::from_utf8(rd(n)).unwrap().trim().to_string()
}

#[test]
fn engine_hints_200() {
    let (file, vk, id) = (rd("proof.hze"), rd("vk.bin"), txt("image_id"));
    let (hints, undo) = (rd("mainnet-200.hints"), rd("mainnet-200.undo"));
    let key = EngineKey { bytes: &vk, pin: hex32(&txt("vk.sha256")).unwrap() };
    let run = |f: &[u8], h: &[u8], u: Option<&[u8]>, id: &str, k: Option<&EngineKey>, core: &str, at: Option<(u32, &str)>| {
        let at = at.map(|(h, x)| format!("{h}:{x}"));
        verify_hints(f, h, u, id, k.unwrap(), core, &HintsAsk::default(), NOW, at.as_deref(), None)
    };
    let r = run(&file, &hints, Some(&undo), &id, Some(&key), CORE_ID, Some((200, H200)));
    for (ok, s) in &r.checks {
        eprintln!("  [{}] {}", if *ok { "ok" } else { "FAIL" }, &s[..s.len().min(160)]);
    }
    assert!(r.checks.iter().all(|(ok, _)| *ok));
    assert_eq!(r.verdict, Verdict::Demo, "200 blocks are below Core's minimum work");
    assert!(r.identity_checked);
    assert_eq!(r.statement.as_ref().unwrap().height, 200);
    let refused = |r: HintsReport, why: &str| assert_eq!(r.verdict, Verdict::Fail, "{why}");
    // the files: another hints file (one byte), another undo file (one byte)
    let mut h2 = hints.clone();
    *h2.last_mut().unwrap() ^= 1;
    refused(run(&file, &h2, Some(&undo), &id, Some(&key), CORE_ID, None), "a hints file that is not the proven one");
    let mut u2 = undo.clone();
    u2[0] ^= 1;
    refused(run(&file, &hints, Some(&u2), &id, Some(&key), CORE_ID, None), "an undo file that is not the proven one");
    // the chain: another block 200 (below the minimum work, a block not on your chain is FAIL)
    refused(run(&file, &hints, None, &id, Some(&key), CORE_ID, Some((200, NOT_H200))), "another block 200");
    // the proof: a journal bit, a proof byte, another image id, a pin that is not the key's, another core image
    let mut j = file.clone();
    let n = j.len() - 40;
    j[n] ^= 1;
    refused(run(&j, &hints, None, &id, Some(&key), CORE_ID, None), "journal changed");
    let mut p = file.clone();
    p[5000] ^= 1;
    refused(run(&p, &hints, None, &id, Some(&key), CORE_ID, None), "proof changed");
    refused(run(&file, &hints, None, CORE_ID, Some(&key), CORE_ID, None), "another image id");
    let bad = EngineKey { bytes: &vk, pin: [7u8; 32] };
    refused(run(&file, &hints, None, &id, Some(&bad), CORE_ID, None), "a pin that is not the key's");
    refused(run(&file, &hints, None, &id, Some(&key), &id, None), "another core image");
    // not an engine proof file (a RISC Zero receipt's first bytes); and a core image id that is not hex
    refused(run(&[1, 0, 0, 0, 9, 9], &hints, None, &id, Some(&key), CORE_ID, None), "not an engine proof");
    refused(run(&file, &hints, None, &id, Some(&key), "xyz", None), "a core image id that is not hex");
    // the published images (01.12.2026): the fixture's hints image IS the published one; the core id left empty is the
    // network's published core image; the built-in key is the fixture's; the published id takes no other key, even
    // one pinned to itself (Fable f2 #3)
    assert!(is_published_hints(&id) && published_key().unwrap().bytes == &vk[..]);
    let d = run(&file, &hints, Some(&undo), &id, published_key().as_ref(), "", Some((200, H200)));
    assert!(d.verdict == Verdict::Demo && d.checks.iter().all(|(ok, _)| *ok), "{:?}", d.checks);
    let mut forged = vk.clone();
    *forged.last_mut().unwrap() ^= 1;
    let fpin: [u8; 32] = { use sha2::Digest as _; sha2::Sha256::digest(&forged).into() };
    let r = run(&file, &hints, None, &id, Some(&EngineKey { bytes: &forged, pin: fpin }), CORE_ID, None);
    assert!(r.verdict == Verdict::Fail && r.checks.iter().any(|(ok, l)| !ok && l.contains("is the published one: only its own key")), "{:?}", r.checks);
}

/// Review R3-4: the node's network (L1) and format (L2) are the caller's; a missing undo file is said (L3); the report
/// says where each image came from (M1). Each of these fails on the code before the review.
#[test]
fn engine_hints_review_r3() {
    let (file, vk, id) = (rd("proof.hze"), rd("vk.bin"), txt("image_id"));
    let (hints, undo) = (rd("mainnet-200.hints"), rd("mainnet-200.undo"));
    let key = EngineKey { bytes: &vk, pin: hex32(&txt("vk.sha256")).unwrap() };
    let go = |ask: &HintsAsk, u: Option<&[u8]>| verify_hints(&file, &hints, u, &id, &key, CORE_ID, ask, NOW, Some(&format!("200:{H200}")), None);
    let base = go(&HintsAsk::default(), Some(&undo));
    assert_eq!(base.verdict, Verdict::Demo);
    let fmt = base.statement.as_ref().unwrap().format;
    let has = |r: &HintsReport, s: &str| r.checks.iter().any(|(ok, l)| *ok && l.contains(s));
    // M1 since the freeze (01.12.2026): both images here are the published ones, and the report says so
    assert!(has(&base, "the hints image") && has(&base, "is the published one, built into this checker") && !has(&base, "one you named"), "{:?}", base.checks);
    assert!(has(&base, "rests on the trusted mainnet core image"), "{:?}", base.checks);
    assert!(has(&base, "was not compared with the one your node reads: at most DEMO"), "{:?}", base.checks);
    // the node's format: the same passes (DEMO only for low work), the other one FAILs
    let same = go(&HintsAsk { network: "mainnet", format: Some(fmt), own_image: false }, Some(&undo));
    assert_eq!(same.verdict, Verdict::FromGenesis(200), "{:?}", same.checks);
    assert!(same.checks.iter().all(|(ok, _)| *ok));
    let other = if fmt == libzync::hints::FORMAT_BIP { libzync::hints::FORMAT_CRATE } else { libzync::hints::FORMAT_BIP };
    assert_eq!(go(&HintsAsk { network: "mainnet", format: Some(other), own_image: false }, Some(&undo)).verdict, Verdict::Fail);
    // the node's network: a mainnet proof is not a signet node's
    let sig = go(&HintsAsk { network: "signet", format: Some(fmt), own_image: false }, Some(&undo));
    assert_eq!(sig.verdict, Verdict::Fail);
    assert!(sig.checks.iter().any(|(ok, l)| !ok && l.contains("your node is on signet")), "{:?}", sig.checks);
    // no undo file: said, not silently skipped
    let nou = go(&HintsAsk::default(), None);
    assert!(has(&nou, "no undo-hash file given"), "{:?}", nou.checks);
    assert!(!has(&base, "no undo-hash file given"));
    // published images are never capped, with or without --own-image (the cap on caller-named images: every_verdict)
    let own = go(&HintsAsk { own_image: true, ..HintsAsk::default() }, Some(&undo));
    assert_eq!(own.verdict, Verdict::Demo, "low work: DEMO either way");
    assert!(has(&own, "is the published one, built into this checker") && !has(&own, "one you named"), "{:?}", own.checks);
    assert!(!own.caller_image && !base.caller_image && !base.image_capped);
    // the parsers the CLI and wasm use
    assert_eq!((parse_format("bip"), parse_format("crate"), parse_format("2"), parse_format("x")),
               (Some(libzync::hints::FORMAT_BIP), Some(libzync::hints::FORMAT_CRATE), Some(libzync::hints::FORMAT_CRATE), None));
}

/// The verdicts (28.11.2026, engine/VERIFIER.md "Verdicts") on the real proof's statement (H = T = 200), judged under the
/// mainnet record with no minimum work and no checkpoint, re-pointed at the core image: no real proof is past the minimum
/// work, so this is how CURRENT, BEHIND, TIP UNCHECKED and NOT ON YOUR CHAIN are reached; T > H by moving the statement's
/// core tip. Each with a control that must not reach it.
fn fact_ok(v: Verdict, h: u32) -> bool {
    swiftsync_verify::FactStanding::of(true, v, h).ok
}

#[test]
fn every_verdict() {
    let (file, vk, id) = (rd("proof.hze"), rd("vk.bin"), txt("image_id"));
    let hints = rd("mainnet-200.hints");
    let key = EngineKey { bytes: &vk, pin: hex32(&txt("vk.sha256")).unwrap() };
    let real = verify_hints(&file, &hints, None, &id, &key, CORE_ID, &HintsAsk::default(), NOW, None, None);
    let z0 = real.statement.clone().expect("a DEMO report carries the statement");
    let m = Image::by_network("mainnet").unwrap();
    let zero: &'static Image = Box::leak(Box::new(Image {
        network: m.network, method_id_hex: CORE_ID, profile: m.profile, genesis_hash_hex: m.genesis_hash_hex,
        genesis_time: m.genesis_time, genesis_bits: m.genesis_bits, genesis_work: m.genesis_work,
        min_work_hex: "0000000000000000000000000000000000000000000000000000000000000000", genesis_anchor_hex: m.genesis_anchor_hex,
        checkpoint_height: 0, lineage: &[], engine_key: None, own_build: false,
    }));
    let judge = |z: &HintsStatement, fmt: bool, at: Option<String>, tip: Option<String>| {
        let mut r = HintsReport { checks: Vec::new(), statement: None, verdict: Verdict::Fail, identity_checked: false, tip: TipStatus::Unchecked,
                                  caller_image: false, image_capped: false };
        // the core image is one this test names: its own build (--own-image), so the verdicts of a published one
        judge_chain(&mut r, z, zero.as_own_build(), NOW, fmt, at.as_deref(), tip.as_deref());
        (r.verdict, r)
    };
    // the same without --own-image (29.11.2026): the core image named caps CURRENT / BEHIND / TIP UNCHECKED at DEMO, and
    // a hints image named without it (rep.caller_image, as verify_hints sets it) caps under an own core image too
    let named = |z: &HintsStatement, at: Option<String>, tip: Option<String>, hints_named: bool, core: &'static Image| {
        let mut r = HintsReport { checks: Vec::new(), statement: None, verdict: Verdict::Fail, identity_checked: false, tip: TipStatus::Unchecked,
                                  caller_image: hints_named, image_capped: false };
        judge_chain(&mut r, z, core, NOW, true, at.as_deref(), tip.as_deref());
        r
    };
    let s = |x: &str| Some(x.to_string());
    let (h, w) = (format!("200:{H200}"), format!("200:{NOT_H200}"));
    // T = H: --expect alone is the tip claim; a bare H:hash places block H but states no tip height (29.11.2026)
    assert_eq!(judge(&z0, true, None, None).0, Verdict::TipUnchecked);
    let (v, r) = judge(&z0, true, s(&h), None);
    assert!(v == Verdict::TipUnchecked && r.identity_checked, "{:?}", r.checks);
    assert!(r.checks.iter().any(|(ok, l)| *ok && l.contains("TIP UNCHECKED") && l.contains("@<your tip height>")), "{:?}", r.checks);
    let (v, r) = judge(&z0, true, s(&format!("{h}@200")), None);
    assert!(v == Verdict::Current && r.identity_checked, "{:?}", r.checks);
    // the statement as the WASM module gives it: ok only under CURRENT, else ok false + holds_at 200 + behind
    for (claim, want) in [(format!("{h}@200"), Verdict::Current), (format!("{h}@207"), Verdict::Behind(7)), (h.clone(), Verdict::TipUnchecked)] {
        let (v, _) = judge(&z0, true, s(&claim), None);
        assert_eq!(v, want, "{claim}");
        let f = swiftsync_verify::FactStanding::of(true, v, z0.height);
        assert_eq!((f.ok, f.holds_at), (want == Verdict::Current, Some(200)), "{claim}: {f:?}");
        assert_eq!(f.behind, match want { Verdict::Current => Some(0), Verdict::Behind(n) => Some(n), _ => None }, "{claim}");
    }
    assert_eq!(judge(&z0, true, s(&format!("{h}@207")), None).0, Verdict::Behind(7));
    assert_eq!(judge(&z0, true, s(&w), None).0, Verdict::NotOnYourChain);
    // T = H: a bare block at another height is not block H (malformed), above or below (29.11.2026)
    assert_eq!(judge(&z0, true, s(&format!("199:{H200}")), None).0, Verdict::Fail);
    assert_eq!(judge(&z0, true, s(&format!("201:{H200}")), None).0, Verdict::Fail);
    assert_eq!(judge(&z0, true, None, s("@199")).0, Verdict::NotOnYourChain);
    assert_eq!(judge(&z0, true, s(&h), s(&w)).0, Verdict::NotOnYourChain, "a wrong tip given is judged also when T = H");
    assert_eq!(judge(&z0, true, s(&h), s("xyz")).0, Verdict::Fail, "a malformed tip source");
    // the core id above is the PUBLISHED one since the freeze (01.12.2026), never capped: a caller-named core id is a
    // statement re-pointed at another id ("ab" * 32), as judge_chain sees only the journal
    const NAMED_CORE: &str = "abababababababababababababababababababababababababababababababab";
    let zero_named: &'static Image = Box::leak(Box::new(Image { method_id_hex: NAMED_CORE, ..*zero }));
    let mut zn = z0.clone();
    zn.core_id = swiftsync_verify::words(&hex32(NAMED_CORE).unwrap());
    assert!(!zero.caps_verdict() && zero_named.caps_verdict());
    for (at, tip, want) in [(s(&format!("{h}@200")), None, Verdict::Current), (s(&format!("{h}@207")), None, Verdict::Behind(7)),
                            (s(&h), None, Verdict::TipUnchecked), (s(&w), None, Verdict::NotOnYourChain), (s(&h), s("xyz"), Verdict::Fail)] {
        let capped = if want.is_valid() { Verdict::Demo } else { want };
        for (hn, core, z) in [(false, zero_named, &zn), (true, zero_named.as_own_build(), &zn), (true, zero_named, &zn), (true, zero, &z0)] {
            let r = named(z, at.clone(), tip.clone(), hn, core);
            assert_eq!((r.verdict, r.image_capped), (capped, capped != want), "{at:?} {tip:?} (hints named {hn}, core {} own {})", core.method_id_hex, core.own_build);
            if want != Verdict::Fail { assert_eq!(fact_ok(r.verdict, z0.height), false, "a capped file is not current"); }
        }
        let r = named(&zn, at.clone(), tip.clone(), false, zero_named.as_own_build());
        assert_eq!(r.verdict, want, "{at:?} {tip:?}: both images the caller's own builds");
        // the published core image and the published hints image: never capped
        let r = named(&z0, at.clone(), tip.clone(), false, zero);
        assert_eq!((r.verdict, r.image_capped), (want, false), "{at:?} {tip:?}: both images published");
    }
    // the format not compared, or a failed check: DEMO, FAIL, whatever the tip
    assert_eq!(judge(&z0, false, s(&h), None).0, Verdict::Demo);
    assert_eq!(judge(&z0, false, s(&w), None).0, Verdict::Fail);
    let mut late = z0.clone();
    late.max_time = (NOW + 3 * 3600) as u32;
    assert_eq!(judge(&late, true, s(&h), None).0, Verdict::Fail);
    // T > H: the tip from its own source; block H must be placed too
    let mut t = z0.clone();
    t.core_height = 205;
    t.tip_hash = [0x22; 32];
    let th: String = t.tip_hash.iter().rev().map(|b| format!("{b:02x}")).collect();
    assert_eq!(judge(&t, true, s(&h), None).0, Verdict::TipUnchecked, "block H placed, the tip not");
    assert_eq!(judge(&t, true, s(&h), s(&format!("205:{th}@205"))).0, Verdict::Current);
    assert_eq!(judge(&t, true, s(&h), s(&format!("205:{th}"))).0, Verdict::TipUnchecked, "the tip named bare: no tip height");
    assert_eq!(judge(&t, true, s(&h), s(&format!("205:{th}@230"))).0, Verdict::Behind(25));
    assert_eq!(judge(&t, true, None, s(&format!("205:{th}@205"))).0, Verdict::TipUnchecked, "the tip placed, block H not");
    assert_eq!(judge(&t, true, s(&w), s(&format!("205:{th}"))).0, Verdict::NotOnYourChain, "another block H");
    assert_eq!(judge(&t, true, s(&format!("201:{H200}")), s(&format!("205:{th}"))).0, Verdict::Fail, "block H named at another height");
    assert_eq!(judge(&t, true, s(&h), s(&h)).0, Verdict::TipUnchecked, "block H named bare as the tip source: a block below T cannot place it");
    assert_eq!(judge(&t, true, s(&h), s("@204")).0, Verdict::NotOnYourChain, "a chain ending below T");
    // Fable f2 #9: T > H, the placement's @t is where your chain ends, used and not dropped. t < T: the core tip is not
    // in your chain (it was TIP UNCHECKED with identity_checked); t >= T: TIP UNCHECKED, the line says what to give; a
    // tip source with another tip height: the two disagree (FAIL)
    let (v, r) = judge(&t, true, s(&format!("{h}@203")), None);
    assert_eq!(v, Verdict::NotOnYourChain, "{:?}", r.checks);
    assert!(r.checks.iter().any(|(ok, l)| !ok && l.contains("your chain ends at block 203") && l.contains("below the core tip 205")), "{:?}", r.checks);
    let (v, r) = judge(&t, true, s(&format!("{h}@210")), None);
    assert_eq!(v, Verdict::TipUnchecked);
    assert!(r.checks.iter().any(|(ok, l)| *ok && l.contains("does not place the core tip 205") && l.contains("@210")), "{:?}", r.checks);
    assert_eq!(judge(&t, true, s(&format!("{h}@230")), s(&format!("205:{th}@230"))).0, Verdict::Behind(25), "the same tip height twice");
    assert_eq!(judge(&t, true, s(&format!("{h}@210")), s(&format!("205:{th}@230"))).0, Verdict::Fail, "two tip heights");
    assert_eq!(judge(&t, true, s(&format!("{h}@203")), s("@203")).0, Verdict::NotOnYourChain, "@203 twice");
    // Fable f2 notes: H <= T, and at H = T the file's block is the core tip's, checked by the reader too (a statement
    // the guest would never write: FAIL, whatever the tip source)
    let mut above = z0.clone();
    above.height = 201;
    let (v, r) = judge(&above, true, s(&format!("201:{H200}@201")), None);
    assert!(v == Verdict::Fail && r.checks.iter().any(|(ok, l)| !ok && l.contains("at or below the core tip")), "{:?}", r.checks);
    let mut other_tip = z0.clone();
    other_tip.tip_hash = [0x22; 32];
    let (v, r) = judge(&other_tip, true, s(&format!("{h}@200")), None);
    assert!(v == Verdict::Fail && r.checks.iter().any(|(ok, l)| !ok && l.contains("is the core tip's block")), "{:?}", r.checks);
}
