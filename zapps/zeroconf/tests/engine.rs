//! The zeroconf zAPP's ENGINE proof in its verifier: the fixture's T (engine/zapps/zeroconf/fixture: Core v31.1
//! accepts it at 110) proved valid for block 111 on the regtest harness's tip 110, by the published zeroconf image
//! (154551da..., v1.0.0-beta.3, 07.12.2026) with REAL children: the core proof of block 110 by the same source's regtest
//! core (core-regtest 01ac439d..., the chain 1..110 proved from genesis) and the speculative chunk. Then the refusals.
use swiftsync_verify::{hex32, ChainState, EngineKey, Image, TipStatus, Verdict};
use zapp_zeroconf::*;

const D: &str = concat!(env!("CARGO_MANIFEST_DIR"), "/tests/data/engine");
/// the published zeroconf image (v1.0.0-beta.3, reproduce/engine-release.tsv; its own kind 0x5A5A0001)
const ZC_ID: &str = "154551daf9d9fe013507dcfc9e6897bc922370ad597fb27dec8fde4b3c9d097b";
/// core-regtest of the same source, cec9d5a5 (reproduce/engine-ids.sh, built only when named; never a release image)
const CORE_ID: &str = "01ac439d8309fb354702623a134b5f6c4cad0b39dff6e49b894ead4adc6a3e69";
/// the harness's block 110, as getblockhash prints it (scripts/zapp-regtest/oracle/snap_110.json, Core's own)
const TIP: &str = "2d5cc9c833f072d2744d26a9354e94111e77d05669b5004f7d68641c42ae9d53";
const TXID: &str = "6c00b169f8895e0a7027c2f74753041f979f44d15015d12310913a3f140dbf38";
const NOW: u64 = 1_800_000_000;
/// the harness's tip 110 as a tip source: the caller's current tip
static TIP110: std::sync::LazyLock<String> = std::sync::LazyLock::new(|| format!("110:{TIP}"));

fn rd(n: &str) -> Vec<u8> {
    std::fs::read(format!("{D}/{n}")).unwrap_or_else(|e| panic!("{D}/{n}: {e}"))
}

/// The regtest harness's core image as an engine build: zapps/corecheck's REGTEST_IMAGE (tests only) with core-regtest's
/// id and node format 2 (profile 0xf9, as the fixture's chunk and the prep states carry it). TESTS ONLY.
fn core() -> &'static Image {
    Box::leak(Box::new(Image {
        network: "regtest",
        method_id_hex: CORE_ID,
        profile: 0xf9,
        genesis_hash_hex: "0f9188f13cb7b2c71f2a335e3a4fc328bf5beb436012afca590b1a11466e2206",
        genesis_time: 1_296_688_602,
        genesis_bits: 0x207f_ffff,
        genesis_work: 2,
        min_work_hex: "0000000000000000000000000000000000000000000000000000000000000000",
        genesis_anchor_hex: "99509fc506d022f06dfd72bb146fc894718ce8047e69e10b201e1a78d4bccf63",
        checkpoint_height: 0,
        lineage: &[],
        engine_key: None,
        own_build: false,
    }))
}

/// The published zeroconf image (v1.0.0-beta.3): its built-in key is the record's (pin), the fixture's proof is of it, and
/// the report names it published. A key under another pin is refused before the proof is read (Fable f2 #3), and the
/// built-in key does not vouch for another id.
#[test]
fn published_key_is_the_record() {
    let p = published();
    assert_eq!((p.id_hex, p.pin_hex), (ZC_ID, "a592d1a433db98392bf53c9096fc672ca5767b6bb46bf10f33410916b5ac2d05"));
    assert!(p.key(PUBLISHED_VK).is_some(), "keys/zeroconf.vk is the published pin's");
    assert_eq!(PUBLISHED_VK, &rd("vk.bin")[..], "the fixture's key is the published one");
    let file = rd("proof.hze");
    let r = verify_zeroconf(&file, ZC_ID, &published_key(), core(), None, NOW, TXID, None);
    assert!(r.checks.iter().all(|(ok, _)| *ok), "{:?}", r.checks);
    assert!(r.checks.iter().any(|(ok, l)| *ok && l.contains("zeroconf image") && l.contains("is the published one")), "{:?}", r.checks);
    assert!(!r.checks.iter().any(|(_, l)| l.contains("zeroconf image") && l.contains("one you named")), "{:?}", r.checks);
    // the core here is the regtest harness's caller-named image: it still caps (DEMO), the zeroconf image does not
    assert_eq!(r.verdict, Verdict::Demo);
    // another pin with the published id: refused, with the reason
    let other = vec![7u8; 10];
    let k2 = EngineKey { bytes: &other, pin: { use sha2::Digest as _; sha2::Sha256::digest(&other).into() } };
    let r = verify_zeroconf(&file, ZC_ID, &k2, core(), None, NOW, TXID, None);
    assert!(r.verdict == Verdict::Fail && r.checks.iter().any(|(ok, l)| !ok && l.contains("is the published one, with its own verifying key")), "{:?}", r.checks);
    // the built-in key under another id: the proof does not verify against that id
    let r = verify_zeroconf(&file, &"ab".repeat(32), &published_key(), core(), None, NOW, TXID, None);
    assert_eq!(r.verdict, Verdict::Fail);
}

#[test]
fn engine_zeroconf_t_at_110() {
    let (file, vk) = (rd("proof.hze"), rd("vk.bin"));
    let pin = hex32(String::from_utf8(rd("vk.sha256")).unwrap().trim()).unwrap();
    let key = EngineKey { bytes: &vk, pin };
    let anchor: ChainState = serde_json::from_slice(&rd("anchor_state_109.json")).unwrap();
    let t: serde_json::Value = serde_json::from_slice(&rd("T.json")).unwrap();
    assert_eq!(t["txid"], TXID);
    let run = |f: &[u8], id: &str, k: &EngineKey, img: &Image, a: Option<&ChainState>, txid: &str, tip: Option<&str>| {
        verify_zeroconf(f, id, k, img, a, NOW, txid, tip)
    };
    let r = run(&file, ZC_ID, &key, core(), None, TXID, Some(&format!("{}@110", *TIP110)));
    for (ok, s) in &r.checks {
        eprintln!("  [{}] {}", if *ok { "ok" } else { "FAIL" }, &s[..s.len().min(160)]);
    }
    assert!(r.checks.iter().all(|(ok, _)| *ok));
    assert_eq!(r.verdict, Verdict::Demo, "images the call names: at most DEMO");
    assert_eq!(r.tip, TipStatus::Current);
    // anchored at genesis (the fixture source's regtest chain 1..110): with --own-image the verdict is the tip's
    assert_eq!(run(&file, ZC_ID, &key, core().as_own_build(), None, TXID, Some(&format!("{}@110", *TIP110))).verdict, Verdict::Current);
    // a bare h:hash names a block of the caller's chain, not its tip height (29.11.2026): the tip unplaced
    assert_eq!(run(&file, ZC_ID, &key, core(), None, TXID, Some(TIP110.as_str())).tip, TipStatus::Unchecked);
    let z = r.statement.as_ref().unwrap();
    assert_eq!((z.tip_height, z.fee, z.weight, z.sigops), (110, 10_000, 1_031, 1), "T's fee, weight and sigops (Core's)");
    assert_eq!(z.wtxid_hex(), t["wtxid"].as_str().unwrap());
    assert_eq!(z.kind, KIND_ZEROCONF);
    // without a tip from the caller's own chain: DEMO (images named), never CURRENT
    assert_eq!(run(&file, ZC_ID, &key, core(), None, TXID, None).verdict, Verdict::Demo);

    let refused = |r: ZeroconfReport, why: &str| {
        assert_eq!(r.verdict, Verdict::Fail, "{why}");
        assert!(r.statement.is_none(), "{why}: a FAIL report carries no statement");
    };
    // the question: another transaction
    refused(run(&file, ZC_ID, &key, core(), None, &TXID.replace('6', "7"), None), "another txid");
    // the chain: an anchor given (the proof's is genesis), another anchor state
    // another tip at 110: NOT ON YOUR CHAIN (genesis-anchored, so no statement-level DEMO turns it into FAIL; the
    // caller-image cap leaves it)
    assert_eq!(run(&file, ZC_ID, &key, core(), None, TXID, Some(&format!("110:{}", TIP.replace('d', "e")))).verdict, Verdict::NotOnYourChain, "another tip");
    refused(run(&file, ZC_ID, &key, core(), Some(&anchor), TXID, None), "an anchor given (prep's state at 109): the proof is anchored at genesis");
    let mut a2 = anchor.clone();
    a2.height += 1;
    refused(run(&file, ZC_ID, &key, core(), Some(&a2), TXID, None), "another anchor state");
    // the trusted core image: another id, another profile (the RISC Zero build's, node format 1)
    let other = Box::leak(Box::new(Image { method_id_hex: ZC_ID, ..*core() }));
    refused(run(&file, ZC_ID, &key, other, None, TXID, None), "another core image");
    let node1 = Box::leak(Box::new(Image { profile: 0x79, ..*core() }));
    refused(run(&file, ZC_ID, &key, node1, None, TXID, None), "the core profile without node format 2");
    // a core record that names no image (review R1-6 #4): refused, not compared with a zero id
    let noimg = Box::leak(Box::new(Image { method_id_hex: "", ..*core() }));
    let r = run(&file, ZC_ID, &key, noimg, None, TXID, None);
    assert!(r.checks.iter().any(|(ok, s)| !ok && s.contains("names an image")), "{:?}", r.checks);
    refused(r, "a core record with no image");
    // the clock: a core block more than 2 h ahead
    refused(verify_zeroconf(&file, ZC_ID, &key, core(), None, 1_296_000_000, TXID, None), "time-too-new");
    // the proof: a journal bit, a proof byte, another image id, a pin not the key's, another image's key
    let mut j = file.clone();
    let n = j.len() - 60;
    j[n] ^= 1;
    refused(run(&j, ZC_ID, &key, core(), None, TXID, None), "journal changed");
    let mut p = file.clone();
    p[5000] ^= 1;
    refused(run(&p, ZC_ID, &key, core(), None, TXID, None), "proof changed");
    refused(run(&file, CORE_ID, &key, core(), None, TXID, None), "another image id");
    let bad = EngineKey { bytes: &vk, pin: [7u8; 32] };
    refused(run(&file, ZC_ID, &bad, core(), None, TXID, None), "a pin that is not the key's");
    // the same proof by the image before 27.11.2026 (keys-z-zeroconf2), which committed the coin zAPP's kind: a real
    // proof under its own key and image, refused for its kind alone
    let (ok_file, ok_vk) = (rd("old_kind/proof.hze"), rd("old_kind/vk.bin"));
    let old_key = EngineKey { bytes: &ok_vk, pin: { use sha2::Digest as _; sha2::Sha256::digest(&ok_vk).into() } };
    let r = run(&ok_file, "e1e5aaf58889dedcc2fa8f02496a772a49b2387f4031d4d46946151e44b32aff", &old_key, core(), None, TXID, None);
    assert!(r.checks.iter().any(|(ok, s)| !ok && s.contains("kind 0x5a430002")), "{:?}", r.checks);
    refused(r, "the old shared kind");
    // not an engine proof at all
    refused(run(&rd("T.json"), ZC_ID, &key, core(), None, TXID, None), "not an engine proof file");
}

/// Review R2-6: the statement's own limits and the wtxid, on the REAL proof's statement with one field changed
/// (a real proof of a T above a block's weight or sigop-cost limit is impractical: the guest proves any T the block
/// rules would only refuse at the block level, so the reader is where the bound belongs). Before the fix the reader
/// read neither weight nor sigops (zapps/zeroconf/src/lib.rs at 0382bb3f): every case below passed it.
#[test]
fn statement_limits_and_wtxid() {
    let (file, vk) = (rd("proof.hze"), rd("vk.bin"));
    let pin = hex32(String::from_utf8(rd("vk.sha256")).unwrap().trim()).unwrap();
    let key = EngineKey { bytes: &vk, pin };
    let t: serde_json::Value = serde_json::from_slice(&rd("T.json")).unwrap();
    let wtxid = t["wtxid"].as_str().unwrap();
    let z = verify_zeroconf(&file, ZC_ID, &key, core(), None, NOW, TXID, Some(TIP110.as_str())).statement.unwrap();
    let empty = || ZeroconfReport { checks: Vec::new(), verdict: Verdict::Fail, statement: None, tip: TipStatus::Unchecked, caller_image: false, image_capped: false };
    let run = |z: &ZeroconfStatement, w: Option<&str>| {
        check_statement(empty(), z.clone(), core(), None, NOW, Asked { txid: TXID, wtxid: w }, Some(TIP110.as_str()))
    };
    // the real statement: DEMO (images the call names), with and without its wtxid
    assert_eq!(run(&z, None).verdict, Verdict::Demo);
    assert_eq!(run(&z, Some(wtxid)).verdict, Verdict::Demo);
    // the proof through verify_zeroconf_asked: the same
    let r = verify_zeroconf_asked(&file, ZC_ID, &key, core(), None, NOW, Asked { txid: TXID, wtxid: Some(wtxid) }, Some(TIP110.as_str()));
    assert_eq!(r.verdict, Verdict::Demo);
    // another wtxid: FAIL
    let r = run(&z, Some(&wtxid.replace('a', "b")));
    assert_eq!(r.verdict, Verdict::Fail);
    assert!(r.checks.iter().any(|(ok, s)| !ok && s.contains("wtxid")));
    // at each limit: still fine; one above: FAIL. The weight's limit leaves room for a header and a minimal coinbase
    // (review R4-3 L-1): block 111, so the BIP34 push is 2 bytes; T has a witness (its wtxid is not its txid), so the
    // coinbase also carries the witness commitment: 760 WU; without a witness 572 WU.
    assert_ne!(z.wtxid, z.txid, "the fixture's T carries a witness");
    let room = MAX_BLOCK_WEIGHT - 760;
    assert_eq!(MAX_BLOCK_WEIGHT - min_block_overhead_weight(111, true), room);
    for (w, s, ok) in [(room, 1, true), (room + 1, 1, false), (MAX_BLOCK_WEIGHT, 1, false), (1_031, MAX_BLOCK_SIGOPS_COST, true),
                       (1_031, MAX_BLOCK_SIGOPS_COST + 1, false), (-1, 1, false), (1_031, -1, false)] {
        let r = run(&ZeroconfStatement { weight: w, sigops: s, ..z.clone() }, None);
        assert_eq!(r.verdict != Verdict::Fail, ok, "weight {w} sigops {s}: {:?}", r.checks);
    }
    // the same T without a witness (wtxid = txid): 572 WU of overhead, so 188 WU more room
    let nw = ZeroconfStatement { wtxid: z.txid, ..z.clone() };
    for (w, ok) in [(MAX_BLOCK_WEIGHT - 572, true), (MAX_BLOCK_WEIGHT - 571, false)] {
        assert_eq!(run(&ZeroconfStatement { weight: w, ..nw.clone() }, None).verdict != Verdict::Fail, ok, "no witness, weight {w}");
    }
    // above the RELAY limits but inside a block's: reported, not refused
    let r = run(&ZeroconfStatement { weight: MAX_STANDARD_TX_WEIGHT + 1, ..z.clone() }, None);
    assert_eq!(r.verdict, Verdict::Demo);
    assert!(r.checks.iter().any(|(ok, s)| *ok && s.contains("will not relay")));
}

/// The overhead by height (review R4-3 L-1): the BIP34 push is OP_N to 16, then a push of the minimal CScriptNum.
#[test]
fn block_overhead_by_height() {
    for (h, nw, w) in [(1, 572, 760), (16, 572, 760), (17, 572, 760), (127, 572, 760), (128, 576, 764), (32_767, 576, 764),
                       (32_768, 580, 768), (970_001, 580, 768), (8_388_607, 580, 768), (8_388_608, 584, 772)] {
        assert_eq!((min_block_overhead_weight(h, false), min_block_overhead_weight(h, true)), (nw, w), "height {h}");
    }
}

/// Every verdict (28.11.2026) on the REAL proof's statement with its anchor made genesis's (the proof's own rests on the
/// state at 109, which caps it at DEMO): the regtest core image has no minimum work and no checkpoint, so the tip
/// source alone decides; a malformed source is the failing control.
#[test]
fn every_verdict_on_the_statement() {
    let (file, vk) = (rd("proof.hze"), rd("vk.bin"));
    let pin = hex32(String::from_utf8(rd("vk.sha256")).unwrap().trim()).unwrap();
    let key = EngineKey { bytes: &vk, pin };
    let anchor: ChainState = serde_json::from_slice(&rd("anchor_state_109.json")).unwrap();
    let z = verify_zeroconf(&file, ZC_ID, &key, core(), None, NOW, TXID, None).statement.unwrap();
    assert_eq!(z.anchor_id, hex32(core().genesis_anchor_hex).unwrap(), "the proof's own anchor is genesis");
    let g = z.clone();
    let empty = || ZeroconfReport { checks: Vec::new(), verdict: Verdict::Fail, statement: None, tip: TipStatus::Unchecked, caller_image: false, image_capped: false };
    let other = format!("110:{}", TIP.replace('d', "e"));
    for (tip, want) in [(None, Verdict::TipUnchecked), (Some(TIP110.clone()), Verdict::TipUnchecked),
                        (Some(format!("{}@110", *TIP110)), Verdict::Current), (Some(format!("109:{TIP}")), Verdict::TipUnchecked),
                        (Some(format!("{}@113", *TIP110)), Verdict::Behind(3)), (Some(other), Verdict::NotOnYourChain),
                        (Some("@100".into()), Verdict::NotOnYourChain), (Some(format!("111:{TIP}")), Verdict::TipUnchecked),
                        (Some("110:xyz".into()), Verdict::Fail)] {
        // the core image is one this test names: with --own-image (as_own_build) the verdict above ...
        let r = check_statement(empty(), g.clone(), core().as_own_build(), None, NOW, Asked { txid: TXID, wtxid: None }, tip.as_deref());
        assert_eq!(r.verdict, want, "{tip:?}: {:?}", r.checks.last());
        assert_eq!(r.statement.is_some(), want != Verdict::Fail, "{tip:?}");
        // ... and without it capped at DEMO (29.11.2026): CURRENT, BEHIND, TIP UNCHECKED -> DEMO; FAIL, NOT ON YOUR CHAIN stay
        let capped = if want.is_valid() { Verdict::Demo } else { want };
        let r = check_statement(empty(), g.clone(), core(), None, NOW, Asked { txid: TXID, wtxid: None }, tip.as_deref());
        assert_eq!((r.verdict, r.image_capped), (capped, capped != want), "{tip:?} under the caller-named image: {:?}", r.checks.last());
        assert_eq!(r.statement.is_some(), want != Verdict::Fail, "{tip:?}");
        assert!(r.checks.iter().any(|c| c.0 && c.1.contains("at most DEMO") && c.1.contains("--own-image")), "{tip:?}");
        // the zeroconf image the call names caps too: a report that carries its cap (verify_zeroconf_asked sets it) stays
        // capped even under an own core image only when the call did not state it (one flag covers both images)
        let mut named = empty();
        named.caller_image = true;
        let r = check_statement(named, g.clone(), core().as_own_build(), None, NOW, Asked { txid: TXID, wtxid: None }, tip.as_deref());
        assert_eq!(r.verdict, capped, "{tip:?} under a caller-named zeroconf image");
    }
    // an anchor given that is not the proof's (prep's state at 109): FAIL, whatever tip in the chain
    let r = check_statement(empty(), z, core(), Some(&anchor), NOW, Asked { txid: TXID, wtxid: None }, Some(&format!("{}@113", *TIP110)));
    assert_eq!(r.verdict, Verdict::Fail);
}
