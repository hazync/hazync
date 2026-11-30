//! The verdict paths of this zAPP's library, one test per way a FAIL could become DEMO or OK, or a DEMO OK
//! (docs/libzync/ZAPP_TESTING.md §3.5, the cargo-mutants pass of 17.11.2026): `verify_liveness` and
//! `check_liveness_fact` end to end on the engine chain's real mainnet 1..200 proof (DEMO: below minimum work), and under
//! an image with no minimum work and no checkpoint (every verdict: CURRENT, BEHIND, TIP UNCHECKED, NOT ON YOUR CHAIN,
//! 28.11.2026). Each assertion names the check it holds in place.

use swiftsync_verify::*;
use zapp_liveness::*;

const T9: &str = "0437cd7f8525ceed2324359c2d0ba26006d92d856a9c20fa0241106ee5a597c9";
const T170: &str = "f4184fc596403b9d638783cf57adfe4c75c605f6356fbc91338530e9831e9e16";
const H200: &str = "000000008f1a7008320c16b8402b7f11e82951f44ca2663caf6860ab2eeef320";

fn zapp_file(f: &str) -> Vec<u8> {
    std::fs::read(format!("{}/vectors/engine/{f}", env!("CARGO_MANIFEST_DIR"))).unwrap()
}

fn core_file(f: &str) -> Vec<u8> {
    std::fs::read(format!("{}/../../swiftsync-verify/vectors/{f}", env!("CARGO_MANIFEST_DIR"))).unwrap()
}

fn receipt_1_200() -> Vec<u8> {
    core_file("mainnet_1_200_engine.hze")
}

fn image_1_200() -> &'static Image {
    let id = String::from_utf8(core_file("mainnet_1_200_engine.image_id")).unwrap();
    zapp_corecheck::with_key(image_for("mainnet", id.trim(), false, false).unwrap(), &core_file("mainnet_1_200_engine.vk"), &{ use sha2::Digest as _; <[u8; 32]>::from(sha2::Sha256::digest(core_file("mainnet_1_200_engine.vk"))) }).unwrap()
}

/// A proof file's bytes as the C ABI and WASM take them: lower-case hex.
fn proof_hex(f: &str) -> String {
    hex(&liveness_bytes(&zapp_file(f)).unwrap())
}

fn fact(f: &str, ask: String) -> LivenessFact {
    LivenessFact { proof: proof_hex(f), ask }
}

fn state() -> (ChainState, u32) {
    let r = verify(&Inputs { receipt: &receipt_1_200(), image: image_1_200(), anchor: None, now: 1_800_000_000 });
    (r.state.unwrap(), r.undo_from)
}

/// `script=` and `coinbase=` given twice are refused, as `value=` and `created=` are (one spelling per question).
#[test]
fn repeated_script_or_coinbase_options_are_refused() {
    for bad in [format!("{T170}:0@200,script=00,script=00"), format!("{T170}:0@200,coinbase=0,coinbase=0")] {
        assert!(LivenessAsk::parse(&bad).unwrap_err().contains("repeated"), "{bad}");
    }
}

/// A state whose image has no coin log (profile bit 4 clear) proves nothing about a coin.
#[test]
fn a_chain_without_the_coin_log_is_refused() {
    let (mut cs, uf) = state();
    let ask = LivenessAsk::parse(&format!("{T170}:0@200=unspent")).unwrap();
    let b = liveness_bytes(&zapp_file("b170_0_at200.hex")).unwrap();
    check_liveness(&cs, uf, &b, &ask).unwrap();
    cs.profile &= !PROFILE_COINLOG;
    assert!(check_liveness(&cs, uf, &b, &ask).unwrap_err().contains("coin log"));
}

/// check_liveness_fact: a true claim holds (as "<token>: <line>"), a false one does not, and `need_claim` refuses a
/// question that claims nothing while accepting one that does.
#[test]
fn liveness_facts_hold_only_when_true() {
    let (cs, uf) = state();
    let ok = check_liveness_fact(&cs, uf, &fact("b9_0_at200.hex", format!("{T9}:0@200=spent:170:1:0")), true).unwrap();
    assert!(ok.starts_with("spent:170:1:0: coin ") && ok.contains("SPENT at height 170"), "{ok}");
    let e = check_liveness_fact(&cs, uf, &fact("b9_0_at200.hex", format!("{T9}:0@200=unspent")), true).unwrap_err();
    assert!(e.contains("the proof shows spent:170:1:0"), "{e}");
    let e = check_liveness_fact(&cs, uf, &fact("b9_0_at200.hex", format!("{T9}:0@200")), true).unwrap_err();
    assert!(e.contains("claims no answer"), "{e}");
    let ok = check_liveness_fact(&cs, uf, &fact("b9_0_at200.hex", format!("{T9}:0@200")), false).unwrap();
    assert!(ok.starts_with("spent:170:1:0: "), "{ok}");
    // the fact's proof: lower-case hex only; a question that does not parse
    let mut f = fact("b9_0_at200.hex", format!("{T9}:0@200=spent"));
    f.proof = f.proof.to_uppercase();
    assert!(check_liveness_fact(&cs, uf, &f, true).is_err());
    assert!(check_liveness_fact(&cs, uf, &fact("b9_0_at200.hex", format!("{T9}:0")), true).is_err());
}

/// verify_liveness on the real 1..200 proof: DEMO (below minimum work) with true facts, FAIL with any false one or a
/// receipt that does not verify, and the facts' results reported one per fact.
#[test]
fn verify_liveness_on_the_real_proof() {
    let r = receipt_1_200();
    let img = image_1_200();
    let now = 1_800_000_000;
    let good = [fact("b9_0_at200.hex", format!("{T9}:0@200=spent:170:1:0")), fact("b170_0_at200.hex", format!("{T170}:0@tip=unspent"))];
    let o = verify_liveness(&r, img, None, now, &good, None, true);
    assert_eq!(o.report.verdict, Verdict::Demo, "{:?} {:?}", o.report.checks, o.facts);
    assert!(o.facts.len() == 2 && o.facts.iter().all(|f| f.is_ok()), "{:?}", o.facts);
    assert_eq!(o.tip, TipStatus::Unchecked);
    // the tip expected: still DEMO (low work), now with the tip placed (h:hash@h); a bare h:hash names a block of the
    // caller's chain, not its tip height: the tip unplaced (29.11.2026)
    let o = verify_liveness(&r, img, None, now, &good, Some(&format!("200:{H200}@200")), true);
    assert_eq!((o.report.verdict, o.tip), (Verdict::Demo, TipStatus::Current), "{:?}", o.report.checks);
    let o = verify_liveness(&r, img, None, now, &good, Some(&format!("200:{H200}")), true);
    assert_eq!((o.report.verdict, o.tip), (Verdict::Demo, TipStatus::Unchecked), "{:?}", o.report.checks);
    // one false fact among true ones: FAIL, the false one an Err
    let bad = [good[0].clone(), fact("b170_0_at200.hex", format!("{T170}:0@tip=spent"))];
    let o = verify_liveness(&r, img, None, now, &bad, None, true);
    assert_eq!(o.report.verdict, Verdict::Fail);
    assert!(o.facts[0].is_ok() && o.facts[1].is_err(), "{:?}", o.facts);
    // a fact that claims nothing where a claim is needed: FAIL
    let o = verify_liveness(&r, img, None, now, &[fact("b9_0_at200.hex", format!("{T9}:0@200"))], None, true);
    assert_eq!(o.report.verdict, Verdict::Fail);
    // a wrong expected tip: FAIL, and no fact is checked against that state
    let o = verify_liveness(&r, img, None, now, &good, Some(&format!("200:{}1", &H200[..63])), true);
    assert_eq!(o.report.verdict, Verdict::Fail);
    assert!(o.facts.iter().all(|f| f.as_ref().is_err_and(|e| e.contains("NOT checked"))), "{:?}", o.facts);
    // a receipt that does not verify: FAIL, nothing checked
    let mut t = r.clone();
    let n = t.len();
    t[n / 2] ^= 1;
    let o = verify_liveness(&t, img, None, now, &good, None, true);
    assert_eq!(o.report.verdict, Verdict::Fail);
    assert!(o.facts.iter().all(|f| f.is_err()), "{:?}", o.facts);
    // no facts: the core verdict as it is
    let o = verify_liveness(&r, img, None, now, &[], None, true);
    assert!(o.report.verdict == Verdict::Demo && o.facts.is_empty());
}

/// The mainnet record with no minimum work and no checkpoint, with the 1..200 key: the chain is valid, so the verdicts
/// past DEMO are reachable on the real proof.
fn zero_work_image() -> &'static Image {
    let m = image_1_200();
    Box::leak(Box::new(Image {
        network: m.network, method_id_hex: m.method_id_hex, profile: m.profile, genesis_hash_hex: m.genesis_hash_hex,
        genesis_time: m.genesis_time, genesis_bits: m.genesis_bits, genesis_work: m.genesis_work,
        min_work_hex: "0000000000000000000000000000000000000000000000000000000000000000", genesis_anchor_hex: m.genesis_anchor_hex,
        checkpoint_height: 0, lineage: &[], engine_key: None, own_build: false,
    })).with_engine_key_unchecked(core_file("mainnet_1_200_engine.vk"))
}

/// Every verdict (28.11.2026) with true facts on a valid chain: CURRENT, BEHIND n, TIP UNCHECKED and NOT ON YOUR CHAIN
/// by the caller's tip source (the facts are checked under each: they hold on this chain), and the controls: a false
/// fact is FAIL under every source, and a malformed source is FAIL.
#[test]
fn every_verdict_on_a_valid_chain() {
    // the zero-work image is caller-named: with --own-image the verdicts below; without it capped (29.11.2026)
    let (r, named, now) = (receipt_1_200(), zero_work_image(), 1_800_000_000);
    let img = named.as_own_build();
    let good = [fact("b9_0_at200.hex", format!("{T9}:0@200=spent:170:1:0")), fact("b170_0_at200.hex", format!("{T170}:0@tip=unspent"))];
    let bad = [good[0].clone(), fact("b170_0_at200.hex", format!("{T170}:0@tip=spent"))];
    let other = format!("{}1", &H200[..63]);
    for (e, want) in [
        // a bare h:hash at the proof's tip: on the caller's chain, its tip height not known (29.11.2026)
        (Some(format!("200:{H200}")), Verdict::TipUnchecked),
        (Some(format!("200:{H200}@200")), Verdict::Current),
        (Some(format!("200:{H200}@203")), Verdict::Behind(3)),
        (Some(format!("200:{other}")), Verdict::NotOnYourChain),
        (Some(format!("199:{H200}")), Verdict::TipUnchecked),
        (None, Verdict::TipUnchecked),
        (Some(format!("201:{other}")), Verdict::TipUnchecked),
        (Some(format!("200:{other}@203")), Verdict::NotOnYourChain),
        (Some("@180".to_string()), Verdict::NotOnYourChain),
        (Some("200:xyz".to_string()), Verdict::Fail),
    ] {
        let o = verify_liveness(&r, img, None, now, &good, e.as_deref(), true);
        assert_eq!(o.report.verdict, want, "{e:?}: {:?} {:?}", o.report.checks.last(), o.facts);
        assert_eq!(o.report.verdict.exit_code(), want.exit_code());
        if want != Verdict::Fail { assert!(o.facts.iter().all(|f| f.is_ok()), "{e:?}: {:?}", o.facts); }
        // as the WASM module gives them: ok ONLY under CURRENT; under any other verdict ok false, holds_at 200, behind n
        if want != Verdict::Fail {
            for f in FactStanding::json_all(&o.facts_with_heights(), o.report.verdict, 200) {
                assert_eq!(f["ok"], want == Verdict::Current, "{e:?}: {f}");
                assert_eq!(f["holds_at"], 200, "{e:?}: {f}");
                assert_eq!(f["behind"], match want { Verdict::Current => 0.into(), Verdict::Behind(n) => n.into(), _ => serde_json::Value::Null }, "{e:?}: {f}");
            }
        }
        assert_eq!(verify_liveness(&r, img, None, now, &bad, e.as_deref(), true).report.verdict, Verdict::Fail, "a false fact under {e:?}");
        // the same image named without --own-image: CURRENT, BEHIND, TIP UNCHECKED cap at DEMO; FAIL and NOT ON YOUR CHAIN stay
        let capped = match want { Verdict::Current | Verdict::Behind(_) | Verdict::TipUnchecked => Verdict::Demo, v => v };
        let o = verify_liveness(&r, named, None, now, &good, e.as_deref(), true);
        assert_eq!(o.report.verdict, capped, "{e:?} under the caller-named image: {:?}", o.report.checks.last());
        assert_eq!(o.report.image_capped, capped != want, "{e:?}");
        if want != Verdict::Fail {
            assert!(o.report.checks.iter().any(|c| c.0 && c.1.contains("at most DEMO") && c.1.contains("--own-image")), "{e:?}");
            for f in FactStanding::json_all(&o.facts_with_heights(), o.report.verdict, 200) {
                assert_eq!((f["ok"].clone(), f["holds_at"].clone()), (false.into(), 200.into()), "{e:?}: a capped fact is not current: {f}");
            }
        }
        assert_eq!(verify_liveness(&r, named, None, now, &bad, e.as_deref(), true).report.verdict, Verdict::Fail, "a false fact under {e:?}");
    }
}

/// Fable f2 #2: a question about block 169 of the proof to 200 (block 9's coin, UNSPENT after 169, spent in 170) held at
/// 169 only: under CURRENT it is ok: false, holds_at 169, behind 31 (it was ok: true, holds_at 200); the question at the
/// tip is the control.
#[test]
fn a_question_below_the_tip_is_not_current() {
    let (r, img, now) = (receipt_1_200(), zero_work_image().as_own_build(), 1_800_000_000);
    let facts = [fact("b9_0_at169.hex", format!("{T9}:0@169=unspent")), fact("b170_0_at200.hex", format!("{T170}:0@tip=unspent"))];
    for (e, want, behind) in [(format!("200:{H200}@200"), Verdict::Current, Some(31)), (format!("200:{H200}@203"), Verdict::Behind(3), Some(34)),
                              (format!("200:{H200}"), Verdict::TipUnchecked, None)] {
        let o = verify_liveness(&r, img, None, now, &facts, Some(&e), true);
        assert_eq!(o.report.verdict, want, "{e}: {:?}", o.report.checks);
        assert_eq!(o.facts_at, vec![169, 200]);
        let j = FactStanding::json_all(&o.facts_with_heights(), o.report.verdict, 200);
        assert_eq!((j[0]["ok"].clone(), j[0]["holds_at"].clone(), j[0]["behind"].clone()), (false.into(), 169.into(), serde_json::json!(behind)), "{e}: {}", j[0]);
        assert!(j[0]["what"].as_str().unwrap().starts_with("NOT CURRENT: holds as of block 169"), "{e}: {}", j[0]);
        assert_eq!((j[1]["ok"].clone(), j[1]["holds_at"].clone()), ((want == Verdict::Current).into(), 200.into()), "{e}: {}", j[1]);
    }
}
