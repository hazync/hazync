//! verify_core on an ENGINE core proof (engine/VERIFIER.md): the engine chain's proof of block 200, its image record
//! carrying the verifying key, the tip compared with an expected block.
use swiftsync_verify::{Image, TipStatus, Verdict};
use zapp_corecheck::*;

const DIR: &str = concat!(env!("CARGO_MANIFEST_DIR"), "/../../swiftsync-verify/tests/data/engine200");
const TIP_200: &str = "000000008f1a7008320c16b8402b7f11e82951f44ca2663caf6860ab2eeef320";

fn rd(n: &str) -> Vec<u8> {
    std::fs::read(format!("{DIR}/{n}")).unwrap_or_else(|e| panic!("{DIR}/{n}: {e}"))
}

fn image() -> &'static Image {
    let id = String::from_utf8(rd("image_id")).unwrap();
    Image::by_network("mainnet").unwrap().with_method_id(id.trim()).unwrap().with_engine_key_unchecked(rd("vk.bin"))
}

#[test]
fn engine_core_proof_with_expect() {
    let (file, img) = (rd("proof.hze"), image());
    // the block and the tip height (h:hash@h): a bare h:hash states no tip height and leaves the tip unplaced (29.11.2026)
    assert_eq!(verify_core(&file, img, None, 1_800_000_000, Some(&format!("200:{TIP_200}"))).tip, TipStatus::Unchecked);
    let c = verify_core(&file, img, None, 1_800_000_000, Some(&format!("200:{TIP_200}@200")));
    for (ok, s) in &c.report.checks {
        eprintln!("  [{}] {s}", if *ok { "ok" } else { "FAIL" });
    }
    assert!(c.report.checks.iter().all(|(ok, _)| *ok));
    assert_eq!(c.report.verdict, Verdict::FromGenesis(200), "low work: at best demo");
    assert_eq!(c.tip, TipStatus::Current, "the expected block was compared and matched");
    assert_eq!(c.image.method_id_hex, img.method_id_hex);
    // another block expected: FAIL, naming the proof's tip
    let c = verify_core(&file, img, None, 1_800_000_000, Some("200:00000000000000000000000000000000000000000000000000000000000000aa"));
    assert_eq!(c.report.verdict, Verdict::Fail);
    assert_eq!(c.tip, TipStatus::NotOnYourChain);
    // the published id named alone: its key built in (since the freeze, 01.12.2026): DEMO (low work)
    let c = verify_core(&file, Image::by_network("mainnet").unwrap().with_method_id(img.method_id_hex).unwrap(), None, 1_800_000_000, None);
    assert_eq!(c.report.verdict, Verdict::FromGenesis(200), "{:?}", c.report.checks);
    // an image id that is not a published one, without its key: FAIL with the reason
    let c = verify_core(&file, Image::by_network("mainnet").unwrap().with_method_id(&"ab".repeat(32)).unwrap(), None, 1_800_000_000, None);
    assert_eq!(c.report.verdict, Verdict::Fail);
    assert!(c.report.checks.iter().any(|(ok, s)| !ok && s.contains("no engine verifying key")));
}

/// The verdicts (28.11.2026) on the real proof, under the mainnet record with no minimum work and no checkpoint (so the
/// chain 1..200 is valid): each tip source gives its verdict, and zapp_failed counts the NOT ON YOUR CHAIN tip line as no
/// failed check; the control, a source that is not in the grammar, is FAIL.
#[test]
fn every_verdict_on_a_zero_work_image() {
    let m = image();
    let zero: &'static Image = Box::leak(Box::new(Image {
        network: m.network, method_id_hex: m.method_id_hex, profile: m.profile, genesis_hash_hex: m.genesis_hash_hex,
        genesis_time: m.genesis_time, genesis_bits: m.genesis_bits, genesis_work: m.genesis_work,
        min_work_hex: "0000000000000000000000000000000000000000000000000000000000000000", genesis_anchor_hex: m.genesis_anchor_hex,
        checkpoint_height: 0, lineage: &[], engine_key: None, own_build: false,
    })).with_engine_key_unchecked(rd("vk.bin"));
    let file = rd("proof.hze");
    let other = format!("{}1", &TIP_200[..63]);
    for (e, want) in [
        (None, Verdict::TipUnchecked),
        // a bare h:hash names a block of the caller's chain, not its tip height (29.11.2026): never CURRENT
        (Some(format!("200:{TIP_200}")), Verdict::TipUnchecked),
        (Some(format!("200:{TIP_200}@200")), Verdict::Current),
        (Some(format!("200:{other}")), Verdict::NotOnYourChain),
        (Some(format!("199:{TIP_200}")), Verdict::TipUnchecked),
        (Some(format!("200:{TIP_200}@205")), Verdict::Behind(5)),
        (Some(format!("200:{other}@205")), Verdict::NotOnYourChain),
        (Some("@150".to_string()), Verdict::NotOnYourChain),
        (Some("200".to_string()), Verdict::Fail),
    ] {
        // the zero-work image carries the published core id (01.12.2026): the verdict above with --own-image
        // (image_for_own / as_own_build) and without it alike, never capped; the cap on a caller-named id is the core
        // verifier's test (caller_named_images_cap), as no real proof is of another id
        let c = verify_core(&file, zero.as_own_build(), None, 1_800_000_000, e.as_deref());
        assert_eq!(c.report.verdict, want, "{e:?}: {:?}", c.report.checks.last());
        assert_eq!(zapp_failed(&c.report, c.tip), want == Verdict::Fail, "{e:?}");
        let c = verify_core(&file, zero, None, 1_800_000_000, e.as_deref());
        assert_eq!(c.report.verdict, want, "{e:?} without --own-image: {:?}", c.report.checks.last());
        assert_eq!(zapp_failed(&c.report, c.tip), want == Verdict::Fail, "{e:?}");
        assert!(!c.report.image_capped, "{e:?}: a published image is never capped");
        assert!(c.report.checks.iter().any(|x| x.0 && x.1.contains("is the published one")), "{e:?}");
    }
}
