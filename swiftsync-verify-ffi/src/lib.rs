//! C ABI for `swiftsync-verify` (include/swiftsync_verify.h). One implementation of the checks: this calls the same
//! `swiftsync_verify::verify` / `check_bundle` as the CLI and the WASM build. No panics cross the boundary: input is
//! validated, and the library itself does not panic on input (see swiftsync-verify/src/lib.rs).

use std::ffi::{c_char, CStr};
use swiftsync_verify::{check_bundle, verify, Bundle, ChainState, Image, Inputs, Verdict, BUNDLE_MAGIC};

#[repr(C)]
pub struct SwiftsyncResult {
    pub height: u32,
    pub tip_hash: [u8; 32],
    pub chainwork: [u8; 32],
    pub utxo_leaves: u64,
    pub profile: u32,
}

// The verdicts' codes (include/swiftsync_verify.h, engine/VERIFIER.md "Verdicts"): Verdict::exit_code, as the CLI's.
const FAIL: i32 = 1;

unsafe fn slice<'a>(p: *const u8, n: usize) -> &'a [u8] {
    if p.is_null() || n == 0 { &[] } else { std::slice::from_raw_parts(p, n) }
}

unsafe fn write_msg(msg: *mut c_char, len: usize, s: &str) {
    if msg.is_null() || len == 0 {
        return;
    }
    let b = s.as_bytes();
    let n = b.len().min(len - 1);
    std::ptr::copy_nonoverlapping(b.as_ptr(), msg as *mut u8, n);
    *msg.add(n) = 0;
}

/// See include/swiftsync_verify.h.
#[no_mangle]
pub unsafe extern "C" fn swiftsync_verify(receipt: *const u8, receipt_len: usize,
                                          network: u8, now: u64, image_hex: *const c_char, anchor_json: *const c_char,
                                          out: *mut SwiftsyncResult, msg: *mut c_char, msg_len: usize) -> i32 {
    swiftsync_verify_facts(receipt, receipt_len, network, now, image_hex, anchor_json, std::ptr::null(), std::ptr::null(),
                           out, msg, msg_len)
}

/// As `swiftsync_verify`, plus zyncAPP facts (ZYNCAPPS.md §8): `facts_json` (NUL-terminated, may be NULL) is
/// `{"coins": [CoinFact], "journeys": [CoinJourney], "tries": [TrieFact]}`, each checked against the verified state (the
/// tip claim is `expect`, a separate argument). Any fact that does not hold is FAIL, with its reason in `msg`; the facts
/// are current only under CURRENT (0): under another code they held at `out->height` only (engine/VERIFIER.md "Facts
/// under a verdict").
#[no_mangle]
#[allow(clippy::too_many_arguments)]
pub unsafe extern "C" fn swiftsync_verify_facts(receipt: *const u8, receipt_len: usize,
                                                network: u8, now: u64, image_hex: *const c_char, anchor_json: *const c_char,
                                                facts_json: *const c_char, expect: *const c_char,
                                                out: *mut SwiftsyncResult, msg: *mut c_char, msg_len: usize) -> i32 {
    verify_inner(receipt, receipt_len, network, now, image_hex, anchor_json, None, facts_json, expect, out, msg, msg_len)
}

/// As `swiftsync_verify_facts`, with the engine image's key (engine/VERIFIER.md): `vk`/`vk_len` is the image's verifying key file and `vk_pin` its 32-byte SHA-256, which the caller must hold
/// as the image's PUBLISHED pin (never computed from the key it was handed: OpenVM's verifier trusts the key it gets).
#[no_mangle]
#[allow(clippy::too_many_arguments)]
pub unsafe extern "C" fn swiftsync_verify_engine_facts(proof: *const u8, proof_len: usize,
                                                       network: u8, now: u64, image_hex: *const c_char, anchor_json: *const c_char,
                                                       vk: *const u8, vk_len: usize, vk_pin: *const u8,
                                                       facts_json: *const c_char, expect: *const c_char,
                                                       out: *mut SwiftsyncResult, msg: *mut c_char, msg_len: usize) -> i32 {
    if vk.is_null() || vk_len == 0 || vk_pin.is_null() {
        write_msg(msg, msg_len, "an engine proof needs its verifying key and the key's 32-byte pin");
        return FAIL;
    }
    let mut pin = [0u8; 32];
    pin.copy_from_slice(slice(vk_pin, 32));
    verify_inner(proof, proof_len, network, now, image_hex, anchor_json, Some((slice(vk, vk_len), pin)), facts_json, expect,
                 out, msg, msg_len)
}

#[allow(clippy::too_many_arguments)]
unsafe fn verify_inner(receipt: *const u8, receipt_len: usize, network: u8, now: u64, image_hex: *const c_char,
                       anchor_json: *const c_char, key: Option<(&[u8], [u8; 32])>, facts_json: *const c_char,
                       expect: *const c_char, out: *mut SwiftsyncResult, msg: *mut c_char, msg_len: usize) -> i32 {
    let fail = |m: &str| { write_msg(msg, msg_len, m); FAIL };
    // network: 0 mainnet, 1 signet; bit 0x10 = a coin-log image (the one whose proofs carry coin facts); bit 0x20 = the
    // product image (coin log, counting trie, live-coin hash: the one whose proofs carry trie facts).
    // bit 0x80 (SWIFTSYNC_IMG_OWN): the caller built the image it names itself; without it a caller-named image caps
    // the verdict at DEMO (decided 29.11.2026, review R3-4 M1)
    let own = network & swiftsync_verify::OWN_IMAGE_BIT != 0;
    let Some(mut image) = Image::by_network(match network & !(0x30 | swiftsync_verify::OWN_IMAGE_BIT) { 0 => "mainnet", 1 => "signet", _ => "" }) else {
        return fail("unknown network");
    };
    if network & 0x10 != 0 {
        image = image.with_coinlog();
    }
    if network & 0x20 != 0 {
        image = image.with_product();
    }
    if !image_hex.is_null() {
        let Ok(h) = CStr::from_ptr(image_hex).to_str() else { return fail("image id is not UTF-8") };
        let Some(i) = image.with_method_id(&h.trim().to_lowercase()) else { return fail("image id is not 64 hex digits") };
        image = i;
    }
    if own {
        image = image.as_own_build();
    }
    let anchor: Option<ChainState> = if anchor_json.is_null() {
        None
    } else {
        match serde_json::from_slice(CStr::from_ptr(anchor_json).to_bytes()) {
            Ok(a) => Some(a),
            Err(e) => return fail(&format!("anchor is not a ChainState: {e}")),
        }
    };
    let receipt = slice(receipt, receipt_len);
    // Engine proofs only (engine/CUTOVER.md). The key: the caller's (swiftsync_verify_engine_facts), accepted only as
    // exactly the bytes its pin names, else the record's: the published image's key built in (since the Stage 4
    // freeze); an image id the caller names that has no key of its own is refused, with the reason.
    if let Some((vk, pin)) = key {
        image = match image.with_pinned_engine_key(vk.to_vec(), &pin) {
            Ok(i) => i,
            Err(_) => return fail("the verifying key is not the image's pinned key (its SHA-256 is not vk_pin)"),
        };
    } else if swiftsync_verify::is_engine_proof(receipt) && image.engine_key.is_none() {
        return fail("this image id has no built-in key (it is not a published one): call swiftsync_verify_engine_facts with the image id, its verifying key and pin");
    }
    let rep = if receipt.starts_with(BUNDLE_MAGIC) {
        match Bundle::decode(receipt) {
            Ok(b) => check_bundle(&b, image, anchor, now),
            Err(e) => return fail(&e),
        }
    } else {
        verify(&Inputs { receipt, image, anchor, now })
    };
    let mut rep = rep;
    // Step 7: `expect`, the integrator's tip claim from its OWN trusted source (engine/VERIFIER.md's grammar: "h:hash@t" its
    // block h and tip height t, "h:hash" a block of its chain (no tip height: at most TIP UNCHECKED), "@t"),
    // checked whenever it is given, with facts or without (round 9: without facts it was silently ignored).
    let expect_s: Option<String> = if expect.is_null() { None } else {
        match CStr::from_ptr(expect).to_str() { Ok(e) => Some(e.trim().to_string()).filter(|e| !e.is_empty()), Err(_) => return fail("expect is not UTF-8") }
    };
    if !facts_json.is_null() {
        let v: serde_json::Value = match serde_json::from_slice(CStr::from_ptr(facts_json).to_bytes()) {
            Ok(v) => v,
            Err(e) => return fail(&format!("facts JSON: {e}")),
        };
        if let Err(e) = swiftsync_verify::check_facts_wrapper(&v) { return fail(&e); }
        // supply facts are the browser's (the WASM): refused here rather than checked as none
        if v.get("supplies").is_some() { return fail("facts JSON: \"supplies\" is not checked by the C ABI; use the WASM verifier"); }
        let coins: Vec<swiftsync_verify::CoinFact> = match serde_json::from_value(v.get("coins").cloned().unwrap_or_else(|| serde_json::json!([]))) {
            Ok(c) => c,
            Err(e) => return fail(&format!("facts JSON coins: {e}")),
        };
        let journeys: Vec<swiftsync_verify::CoinJourney> = match serde_json::from_value(v.get("journeys").cloned().unwrap_or_else(|| serde_json::json!([]))) {
            Ok(j) => j,
            Err(e) => return fail(&format!("facts JSON journeys: {e}")),
        };
        let tries: Vec<swiftsync_verify::TrieFact> = match serde_json::from_value(v.get("tries").cloned().unwrap_or_else(|| serde_json::json!([]))) {
            Ok(t) => t,
            Err(e) => return fail(&format!("facts JSON tries: {e}")),
        };
        // Facts need the tip compared with the network (step 7): `expect` ("h:hash"), a SEPARATE argument from the
        // integrator's own trusted source. Inside the facts JSON it would be the fact server vouching for its own fork
        // (cold review 11-06), so it is refused there. Without a match the verdict is at most DEMO.
        if v.get("expect").is_some() { return fail("\"expect\" inside the facts JSON is refused: the expected tip is the integrator's own trusted source (its node, an explorer), passed separately, never the fact server's word"); }
        let any = !coins.is_empty() || !journeys.is_empty() || !tries.is_empty();
        let uf = rep.undo_from; // the block-leaf format by height (docs/libzync/UNDO.md)
        match rep.state.as_ref().filter(|_| rep.verdict != Verdict::Fail) {
            Some(cs) => {
                for c in &coins {
                    let r = at_the_tip(cs, c.at).and_then(|_| swiftsync_verify::check_coin_fact(cs, uf, c));
                    rep.checks.push((r.is_ok(), r.unwrap_or_else(|e| e)));
                }
                for j in &journeys {
                    let r = at_the_tip(cs, j.fact.at).and_then(|_| swiftsync_verify::check_coin_journey(cs, uf, j));
                    rep.checks.push((r.is_ok(), r.unwrap_or_else(|e| e)));
                }
                for t in &tries {
                    let r = trie_check(cs, uf, t);
                    rep.checks.push((r.is_ok(), r.unwrap_or_else(|e| e)));
                }
            }
            None if any => rep.checks.push((false, "facts NOT checked: the receipt did not verify".into())),
            None => {}
        }
    }
    // the facts' FAIL first, then the tip against `expect` ("h:hash@t" or "@t" a lookup's answer, "h:hash" a block of
    // your chain: swiftsync_verify::TipClaim), whenever it is given, with facts or without (round 9)
    let status = swiftsync_verify::judge_report_tip(&mut rep, expect_s.as_deref());
    // Only a journal that passed: under FAIL its fields are the prover's word (review round 3). NOT ON YOUR CHAIN fills
    // it too: valid blocks, whose tip the caller's source does not hold.
    if let (Some(cs), false, false) = (&rep.state, out.is_null(), rep.verdict == Verdict::Fail) {
        *out = SwiftsyncResult { height: cs.height, tip_hash: cs.tip_hash, chainwork: cs.cum_work,
                                 utxo_leaves: cs.utxo_leaves, profile: cs.profile };
    }
    let code = rep.verdict.exit_code();
    match rep.verdict {
        Verdict::Current => write_msg(msg, msg_len, "CURRENT: proven from genesis, and the tip is the tip expect names (h:hash@h)"),
        Verdict::Behind(n) => write_msg(msg, msg_len, &format!("BEHIND {n}: proven from genesis, and the tip is in the chain expect names, {n} block(s) below its tip: a stale proof, it shows nothing after out->height")),
        // the tip line says why: no expect, or a bare h:hash that names a block but not your tip height
        Verdict::TipUnchecked => write_msg(msg, msg_len, &match expect_s {
            None => "TIP UNCHECKED: proven from genesis; the tip was compared with no source: out->tip_hash must be the block at out->height on your own node (pass expect \"h:hash@<your tip height>\")".to_string(),
            Some(_) => format!("proven from genesis; {}", rep.checks.last().map(|c| c.1.as_str()).unwrap_or("TIP UNCHECKED")),
        }),
        Verdict::NotOnYourChain => write_msg(msg, msg_len, rep.checks.last().map(|c| c.1.as_str()).unwrap_or("NOT ON YOUR CHAIN")),
        Verdict::FromGenesis(g) => write_msg(msg, msg_len, &format!("PROVEN FROM GENESIS TO {g}: a valid chain from genesis to block {g}; the proof has not yet reached Core's minimum chainwork and the checkpoint, so it is not yet compared with your chain")),
        Verdict::Demo if rep.image_capped => write_msg(msg, msg_len, &format!("DEMO: a valid chain, {}", swiftsync_verify::capped_reason())),
        Verdict::Demo => write_msg(msg, msg_len, &format!("a valid chain, but from a given anchor, below minimum work, or below the checkpoint height: not shown to be the network's{}",
            match status { swiftsync_verify::TipStatus::Current => "; its tip is the one expect names", swiftsync_verify::TipStatus::Behind(_) => "; its tip is in the chain expect names", _ => "" })),
        Verdict::Fail => return fail(rep.checks.iter().find(|(ok, _)| !ok).map(|(_, w)| w.as_str()).unwrap_or("failed")),
    }
    code
}

/// The published engine image ids, NUL-terminated, by network (0 mainnet, 1 signet): reproduce/engine-release.tsv's
/// (v1.0.0-beta.3, 07.12.2026); `ids_match_the_library` checks them against the built-in records.
static IDS: [Option<&str>; 2] = [
    Some("f59101e1cd98679ece7a9a46b04de150fb7d5e891855b6fa9986869fb8b66ecb\0"),
    Some("2834ce59d238a994e4d3e433dcac6a638f77ce5b6a3d4a7b9407c313f0f543d6\0"),
];

/// See include/swiftsync_verify.h.
#[no_mangle]
pub extern "C" fn swiftsync_image_id(network: u8) -> *const c_char {
    match IDS.get(network as usize) {
        Some(Some(s)) => s.as_ptr() as *const c_char,
        _ => std::ptr::null(),
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn ids_match_the_library() {
        for (k, n) in ["mainnet", "signet"].iter().enumerate() {
            let rec = swiftsync_verify::Image::by_network(n).unwrap().method_id_hex;
            assert_eq!(super::IDS[k].map(|s| s.trim_end_matches('\0')).unwrap_or(""), rec);
            assert_eq!(super::swiftsync_image_id(k as u8).is_null(), rec.is_empty());
        }
    }
}

/// The C result has no per-fact output: its 0 (CURRENT) says every fact holds at the caller's tip. A coin fact or journey
/// about a block below the proof's tip held there, not necessarily at the tip (an unspent coin may have been spent
/// since), so this interface refuses it (FAIL, with the reason), instead of returning 0 for it (Fable f2 #1). The CLI
/// and the WASM `verify_facts` check such a fact and mark it NOT CURRENT with the block it held at.
fn at_the_tip(cs: &ChainState, at: u32) -> Result<(), String> {
    if at < cs.height {
        return Err(format!("a coin fact about block {at}, below the proof's tip {}: the C ABI takes facts at the tip only \
(its result cannot say a fact held at an earlier block; the CLI and the WASM verify_facts mark such a fact NOT CURRENT)", cs.height));
    }
    Ok(())
}

/// The C result carries no answer, so a trie fact must CLAIM one (its "expect") for OK to mean anything.
fn trie_check(cs: &swiftsync_verify::ChainState, undo_from: u32, t: &swiftsync_verify::TrieFact) -> Result<String, String> {
    match &t.expect {
        None => Err(format!("trie fact ({}) without \"expect\": the C ABI returns only whether a claim holds", t.kind)),
        Some(_) => swiftsync_verify::check_trie_fact(cs, undo_from, t),
    }
}

#[cfg(test)]
mod trie_tests {
    use super::*;

    /// Fable f2 #1: the C ABI has no per-fact output, so a journey about block 180 of the real proof to 200 is refused
    /// (it returned the proof's code, as if it held at the tip); the journey about the tip is the control (DEMO: 200
    /// blocks are below the minimum work).
    #[test]
    fn a_fact_below_the_tip_is_refused() {
        let d = concat!(env!("CARGO_MANIFEST_DIR"), "/../swiftsync-verify/tests/data/engine200/");
        let rd = |f: &str| std::fs::read(format!("{d}{f}")).unwrap();
        let (proof, vk) = (rd("proof.hze"), rd("vk.bin"));
        let pin = swiftsync_verify::hex32(String::from_utf8(rd("vk.sha256")).unwrap().split_whitespace().next().unwrap()).unwrap();
        let id = std::ffi::CString::new(String::from_utf8(rd("image_id")).unwrap().trim()).unwrap();
        let call = |j: &str| {
            let j = String::from_utf8(rd(j)).unwrap();
            let facts = std::ffi::CString::new(format!(r#"{{"journeys": [{j}]}}"#)).unwrap();
            let mut out = std::mem::MaybeUninit::<SwiftsyncResult>::zeroed();
            let mut msg = [0 as c_char; 512];
            let rc = unsafe { swiftsync_verify_engine_facts(proof.as_ptr(), proof.len(), 0x20 | 0x80, 1_800_000_000, id.as_ptr(),
                std::ptr::null(), vk.as_ptr(), vk.len(), pin.as_ptr(), facts.as_ptr(), std::ptr::null(),
                out.as_mut_ptr(), msg.as_mut_ptr(), msg.len()) };
            (rc, unsafe { CStr::from_ptr(msg.as_ptr()) }.to_string_lossy().to_string())
        };
        let (rc, m) = call("journey_hal_170.json");
        assert_eq!(rc, Verdict::Demo.exit_code(), "the control: {m}");
        let (rc, m) = call("journey_change_170_at180.json");
        assert_eq!(rc, FAIL, "{m}");
        assert!(m.contains("about block 180, below the proof's tip 200"), "{m}");
    }

    #[test]
    fn an_expect_inside_the_facts_json_is_refused() {
        // the trusted tip is the integrator's own argument; inside the server's facts it would vouch for a fork
        let facts = std::ffi::CString::new(r#"{"tries": [], "expect": "1:00"}"#).unwrap();
        let mut out = std::mem::MaybeUninit::<SwiftsyncResult>::zeroed();
        let mut msg = [0 as c_char; 256];
        let rc = unsafe { swiftsync_verify_facts(b"junk".as_ptr(), 4, 1, 0, std::ptr::null(), std::ptr::null(),
                                                 facts.as_ptr(), std::ptr::null(), out.as_mut_ptr(), msg.as_mut_ptr(), msg.len()) };
        let m = unsafe { CStr::from_ptr(msg.as_ptr()) }.to_string_lossy().to_string();
        assert_eq!(rc, FAIL);
        assert!(m.contains("refused"), "{m}");
    }

    #[test]
    fn an_unknown_key_in_the_facts_json_is_refused() {
        // `{"trie": [...]}` was read as no facts at all: on a full-work proof with a matching expect, OK with nothing checked
        for (facts, why) in [(r#"{"trie": []}"#, "unknown key \"trie\""), (r#"{"tries": [], "coins": [], "journey": []}"#, "unknown key \"journey\""),
                             ("[]", "not an object"), ("null", "not an object")] {
            let c = std::ffi::CString::new(facts).unwrap();
            let mut out = std::mem::MaybeUninit::<SwiftsyncResult>::zeroed();
            let mut msg = [0 as c_char; 256];
            let rc = unsafe { swiftsync_verify_facts(b"junk".as_ptr(), 4, 1, 0, std::ptr::null(), std::ptr::null(),
                                                     c.as_ptr(), std::ptr::null(), out.as_mut_ptr(), msg.as_mut_ptr(), msg.len()) };
            let m = unsafe { CStr::from_ptr(msg.as_ptr()) }.to_string_lossy().to_string();
            assert_eq!(rc, FAIL, "{facts}");
            assert!(m.contains(why), "{facts}: {m}");
        }
    }

    #[test]
    fn an_unknown_field_in_a_trie_fact_is_refused() {
        // a misspelled "expect" must not turn a claim into a question; refused while the facts JSON is read
        let fact = r#"{"kind": "balance", "at": 1, "script_pubkey": "00", "txid": null, "vout": null, "proof": "", "expected": "never"}"#;
        let facts = std::ffi::CString::new(format!(r#"{{"tries": [{fact}]}}"#)).unwrap();
        let mut out = std::mem::MaybeUninit::<SwiftsyncResult>::zeroed();
        let mut msg = [0 as c_char; 256];
        let rc = unsafe { swiftsync_verify_facts(b"junk".as_ptr(), 4, 1, 0, std::ptr::null(), std::ptr::null(),
                                                 facts.as_ptr(), std::ptr::null(), out.as_mut_ptr(), msg.as_mut_ptr(), msg.len()) };
        let m = unsafe { CStr::from_ptr(msg.as_ptr()) }.to_string_lossy().to_string();
        assert_eq!(rc, FAIL);
        assert!(m.contains("facts JSON tries") && m.contains("unknown field") && m.contains("expected"), "{m}");
        // control: the same fact without the extra field gets past the facts JSON (it fails later, on the junk receipt)
        let ok = fact.replace(r#", "expected": "never""#, r#", "expect": "never""#);
        let facts = std::ffi::CString::new(format!(r#"{{"tries": [{ok}]}}"#)).unwrap();
        let rc = unsafe { swiftsync_verify_facts(b"junk".as_ptr(), 4, 1, 0, std::ptr::null(), std::ptr::null(),
                                                 facts.as_ptr(), std::ptr::null(), out.as_mut_ptr(), msg.as_mut_ptr(), msg.len()) };
        let m = unsafe { CStr::from_ptr(msg.as_ptr()) }.to_string_lossy().to_string();
        assert!(!m.contains("facts JSON"), "rc {rc}: {m}");
    }

    #[test]
    fn trie_facts_need_a_claim_and_a_false_claim_fails() {
        use libzync::trie_fact::coin_key;
        let a = b"\x00\x14aaaaaaaaaaaaaaaaaaaa".to_vec();
        let disp = "11".repeat(31) + "22";
        let mut txid = [0x11u8; 32];
        txid[31] = 0x22;
        txid.reverse();
        let mut st = libzync::trie_store::TrieStore::new(true);
        st.apply(&[], &[(coin_key(&a, &txid, 0), None, 500)]).unwrap();
        st.height = 1;
        let mut cs = swiftsync_verify::genesis_anchor(&swiftsync_verify::IMAGES[0]);
        cs.profile |= swiftsync_verify::PROFILE_COINLOG | swiftsync_verify::PROFILE_TRIE | swiftsync_verify::PROFILE_NODE2;
        cs.height = 1;
        cs.trie_root = libzync::coinlog::h_of(&st.root());
        // an ABSENT answer (vout 5) needs no creating transaction; one the trie holds does (TrieFact::origin)
        let f = swiftsync_verify::make_trie_fact(&st, "coin", &a, Some(&disp), Some(5)).unwrap();
        { let r = trie_check(&cs, swiftsync_verify::pin::NO_UNDO, &f); assert!(r.is_ok(), "{r:?}"); }
        let mut q = f.clone();
        q.expect = None;
        assert!(trie_check(&cs, swiftsync_verify::pin::NO_UNDO, &q).unwrap_err().contains("without"));
        let mut l = f.clone();
        l.expect = Some("unspent:500".into());
        assert!(trie_check(&cs, swiftsync_verify::pin::NO_UNDO, &l).is_err());
        let held = swiftsync_verify::make_trie_fact(&st, "coin", &a, Some(&disp), Some(0)).unwrap();
        assert!(trie_check(&cs, swiftsync_verify::pin::NO_UNDO, &held).unwrap_err().contains("origin"));
    }
}
