//! The tip statement's verdict as a pure function of the statement (judge_tip_statement, UTREEXO_ZAPP.md §10.7): CURRENT
//! from a statement built here (no real receipt reaches it: all are below minimum work), and each check failing alone.
#![cfg(feature = "tip")]
use swiftsync_verify::{hex, hex32, words, Image, Verdict};
use zapp_utreexo::*;

const NOW: u64 = 1_800_000_000;
/// Neither the built-in tip nor the built-in base id: statements under them may reach CURRENT.
const TIP: [u8; 32] = [7; 32];
const BASE: [u8; 32] = [9; 32];

fn disp(b: &[u8; 32]) -> String {
    b.iter().rev().map(|x| format!("{x:02x}")).collect()
}

/// The network's record, stated as the caller's own build (`--own-image`, 29.11.2026): the utreexo images these tests
/// name are the caller's, so without that statement every verdict past DEMO is capped ([`named`]).
fn img(net: &str) -> &'static Image {
    Image::by_network(net).unwrap().as_own_build()
}

/// The network's record without the own-image statement: the caller-named images cap the verdict at DEMO.
#[allow(dead_code)]
fn named(net: &str) -> &'static Image {
    Image::by_network(net).unwrap()
}

fn good(net: &str) -> TipStatement {
    let i = img(net);
    let h = i.checkpoint_height;
    let mut w = hex32(i.min_work_hex).unwrap();
    w.reverse();
    TipStatement {
        kind: KIND_UTREEXO_TIP,
        self_id: words(&TIP),
        base_id: words(&BASE),
        network: if net == "signet" { 4 } else { 0 },
        base_height: 100,
        base_core_id: words(&i.method_id()),
        steps: 3,
        from: h - 6,
        height: h,
        block_hash: [0x11; 32],
        leaves: 3,
        roots: vec![[1; 32], [0; 32]],
        core_id: words(&i.method_id()),
        anchor_id: hex32(i.genesis_anchor_hex).unwrap(),
        core_height: h,
        tip_hash: [0x11; 32],
        cum_work: w,
        max_time: NOW as u32,
        profile: i.profile,
        ..Default::default()
    }
}

/// The tip given as the caller's tip (`h:hash@h`): a bare `h:hash` states no tip height (29.11.2026).
fn v(net: &str, z: TipStatement, tip: Option<(u32, String)>) -> Verdict {
    vs(net, z, tip.map(|(h, x)| format!("{h}:{x}@{h}")))
}

/// As [`v`], the tip source in TipClaim's grammar. With T = H and no tip source, block H is named with the caller's tip
/// at H (`H:hash@H`), the tip claim; otherwise bare: a placement's `@t` says where the caller's chain ends, and `@H`
/// beside a tip source or below T contradicts it since Fable f2 #9 (it was dropped).
fn vs(net: &str, z: TipStatement, tip: Option<String>) -> Verdict {
    let a = if z.height == z.core_height && tip.is_none() { format!("{}:{}@{}", z.height, disp(&z.block_hash), z.height) }
            else { format!("{}:{}", z.height, disp(&z.block_hash)) };
    judge_tip_statement(z, &TIP, &BASE, img(net), NOW, Some(&a), tip.as_deref()).report.verdict
}

#[test]
fn current_is_reachable_on_both_networks() {
    for net in ["mainnet", "signet"] {
        assert_eq!(v(net, good(net), None), Verdict::Current, "{net}");
        // T = H, block H named bare: placed, but no tip height stated (29.11.2026)
        let z = good(net);
        let a = format!("{}:{}", z.height, disp(&z.block_hash));
        let r = judge_tip_statement(z, &TIP, &BASE, img(net), NOW, Some(&a), None);
        assert_eq!(r.report.verdict, Verdict::TipUnchecked, "{net}: a bare H:hash");
        assert!(r.report.identity_checked, "{net}: block H placed by the bare form");
        // without --own-image (29.11.2026): the tip and base images named cap CURRENT at DEMO; NOT ON YOUR CHAIN stays
        let z = good(net);
        let a = format!("{}:{}@{}", z.height, disp(&z.block_hash), z.height);
        let r = judge_tip_statement(z.clone(), &TIP, &BASE, named(net), NOW, Some(&a), None).report;
        assert_eq!((r.verdict, r.image_capped), (Verdict::Demo, true), "{net}: {:?}", r.checks);
        assert!(r.checks.iter().any(|c| c.0 && c.1.contains("the tip image") && c.1.contains("at most DEMO")), "{:?}", r.checks);
        assert!(r.checks.iter().any(|c| c.0 && c.1.contains("the base image") && c.1.contains("is one you named")), "{:?}", r.checks);
        let r = judge_tip_statement(z.clone(), &TIP, &BASE, img(net), NOW, Some(&a), None).report;
        assert!(r.checks.iter().any(|c| c.1.contains("the tip image") && c.1.contains("an image you built yourself (--own-image)")), "{:?}", r.checks);
        let off = format!("{}:{}", z.height, "00".repeat(32));
        let r = judge_tip_statement(z, &TIP, &BASE, named(net), NOW, Some(&off), None).report;
        assert_eq!((r.verdict, r.image_capped), (Verdict::NotOnYourChain, false), "{net}: NOT ON YOUR CHAIN stays");
    }
}

#[test]
fn each_check_fails_alone() {
    let cases: Vec<(&str, fn(&mut TipStatement))> = vec![
        ("kind 'ZU' 1 (a base)", |z| z.kind = KIND_UTREEXO),
        ("another tip image", |z| z.self_id[0] ^= 1),
        ("another base image", |z| z.base_id[0] ^= 1),
        ("zero steps", |z| z.steps = 0),
        ("from = height", |z| z.from = z.height),
        ("base above from", |z| z.base_height = z.from + 1),
        ("a root missing", |z| { z.roots.pop(); }),
        ("signet's network word", |z| z.network = 4),
        ("the base on another core image", |z| z.base_core_id[0] ^= 1),
        ("this step on another core image", |z| z.core_id[0] ^= 1),
        ("a foreign lineage", |z| z.lineage = [5; 32]),
        ("another profile", |z| z.profile ^= 2),
        ("another anchor", |z| z.anchor_id[0] ^= 1),
        ("a block 3 h ahead", |z| z.max_time = (NOW + 3 * 3600) as u32),
    ];
    for (what, f) in cases {
        let mut z = good("mainnet");
        f(&mut z);
        assert_eq!(v("mainnet", z, None), Verdict::Fail, "{what}");
    }
}

#[test]
fn demo_paths() {
    let i = img("mainnet");
    // below minimum work
    let mut z = good("mainnet");
    z.cum_work = [0; 32];
    assert_eq!(v("mainnet", z, None), Verdict::FromGenesis(i.checkpoint_height));
    // below minimum work, a tip in your chain: PROVEN FROM GENESIS (DEMO before 01.12.2026); a tip not on it: FAIL
    let mut z = good("mainnet");
    z.cum_work = [0; 32];
    assert_eq!(vs("mainnet", z.clone(), Some(format!("{}:{}@{}", i.checkpoint_height, disp(&[0x11; 32]), i.checkpoint_height + 2))), Verdict::FromGenesis(i.checkpoint_height));
    assert_eq!(v("mainnet", z, Some((i.checkpoint_height, disp(&[0x12; 32])))), Verdict::Fail);
}

/// The tip verdicts (28.11.2026): T > H, each tip source gives its verdict; block H not named is TIP UNCHECKED.
#[test]
fn tip_verdicts() {
    let i = img("mainnet");
    let t = i.checkpoint_height;
    let mut z = good("mainnet");
    z.height -= 3;
    z.from -= 3;
    let th = disp(&[0x11; 32]);
    assert_eq!(v("mainnet", z.clone(), None), Verdict::TipUnchecked, "no tip named");
    assert_eq!(v("mainnet", z.clone(), Some((t, th.clone()))), Verdict::Current);
    assert_eq!(vs("mainnet", z.clone(), Some(format!("{t}:{th}"))), Verdict::TipUnchecked, "the tip named bare: on your chain, your tip height not known");
    assert_eq!(vs("mainnet", z.clone(), Some(format!("{t}:{}", disp(&[0x12; 32])))), Verdict::NotOnYourChain, "bare, another block at T");
    assert_eq!(vs("mainnet", z.clone(), Some(format!("{t}:{th}@{}", t + 9))), Verdict::Behind(9));
    assert_eq!(v("mainnet", z.clone(), Some((t, disp(&[0x12; 32])))), Verdict::NotOnYourChain);
    assert_eq!(vs("mainnet", z.clone(), Some(format!("@{}", t - 1))), Verdict::NotOnYourChain);
    assert_eq!(vs("mainnet", z.clone(), Some("200".into())), Verdict::Fail, "a malformed tip source");
    // block H not named (T = H and T > H): TIP UNCHECKED, whatever the tip
    let r = judge_tip_statement(good("mainnet"), &TIP, &BASE, i, NOW, None, None);
    assert_eq!(r.report.verdict, Verdict::TipUnchecked);
    let r = judge_tip_statement(z, &TIP, &BASE, i, NOW, None, Some(&format!("{t}:{th}")));
    assert_eq!(r.report.verdict, Verdict::TipUnchecked);
}

#[test]
fn the_value_view_is_floresta_s() {
    let z = good("mainnet");
    let f = z.as_value().floresta_rust("mainnet");
    assert!(f.contains("BitcoinNodeHash::Empty,") && f.contains("leaves: 3,"), "{f}");
}

/// The built-in ids are the published images (reproduce/engine-release.tsv, 01.12.2026): pinned, never capped; any
/// other id is the caller's.
#[test]
fn built_in_ids_are_the_published_images() {
    assert_eq!(Some(UTREEXO_IMAGE_ID), swiftsync_verify::ZappImage::by_name("utreexo", "mainnet").map(|z| z.id_hex));
    assert_eq!(Some(UTREEXO_TIP_IMAGE_ID), swiftsync_verify::ZappImage::by_name("utreexo-tip", "mainnet").map(|z| z.id_hex));
    assert!(UTREEXO_IMAGE_PINNED && UTREEXO_TIP_IMAGE_PINNED);
    assert_eq!(image_source(&hex32(UTREEXO_IMAGE_ID).unwrap()), IMAGE_BUILTIN_PINNED);
    assert_eq!(tip_image_source(&hex32(UTREEXO_TIP_IMAGE_ID).unwrap()), IMAGE_BUILTIN_PINNED);
    assert_eq!(image_source(&TIP), IMAGE_CALLER);
    assert_eq!(tip_image_source(&TIP), IMAGE_CALLER);
}

/// Review H1: a composite receipt nested 300,000 levels deep (each level: no segments, one assumption receipt that is
/// again composite) must be refused before any decoding. Decoding it first overflowed the stack (abort, exit 134).
pub fn nested_composite(levels: usize) -> Vec<u8> {
    let mut b = 0u32.to_le_bytes().to_vec(); // InnerReceipt::Composite
    for _ in 0..levels {
        b.extend_from_slice(&0u64.to_le_bytes()); // segments: []
        b.extend_from_slice(&1u64.to_le_bytes()); // assumption_receipts: [one]
        b.extend_from_slice(&0u32.to_le_bytes()); // InnerAssumptionReceipt::Composite
    }
    b
}

#[test]
fn a_deeply_nested_composite_receipt_is_refused_without_decoding() {
    let r = nested_composite(300_000);
    assert_eq!(journal_kind(&r), None);
    // not an engine proof file: refused before any decoding
    let key = swiftsync_verify::EngineKey { bytes: &[], pin: [0; 32] };
    let rep = verify_utreexo_tip_on("mainnet", &r, &hex(&TIP), &key, &hex(&BASE), &hex(&BASE), NOW, None, None);
    assert_eq!(rep.report.verdict, Verdict::Fail);
    assert!(rep.report.checks.iter().any(|c| !c.0 && c.1.contains("not an engine proof file")), "{:?}", rep.report.checks);
    assert_eq!(verify_utreexo(&r, &hex(&TIP), &key, &hex(&BASE), NOW, None, None).verdict, Verdict::Fail);
}
