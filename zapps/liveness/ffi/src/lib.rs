//! C ABI for the coin-liveness zyncAPP (include/zapp_liveness.h), moved out of swiftsync-verify-ffi's facts JSON
//! (`"liveness"`) on 15.11.2026: a zAPP module of its own (docs/libzync/ZYNCAPPS.md §9). One implementation of the
//! check: this calls the same `zapp_liveness::verify_liveness` as the CLI and the WASM build. Bad input is an error,
//! never a panic; and since the crate is built with `panic = "abort"` (no unwinding, so no `catch_unwind`), a panic
//! from a bug aborts the process rather than unwinding into C.

use std::ffi::{c_char, CStr};
use swiftsync_verify::{ChainState, Verdict};

// The verdicts' codes are Verdict::exit_code, as the CLI's (include/zapp_liveness.h, engine/VERIFIER.md "Verdicts").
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

unsafe fn text<'a>(p: *const c_char, what: &str) -> Result<Option<&'a str>, String> {
    if p.is_null() { return Ok(None); }
    CStr::from_ptr(p).to_str().map(Some).map_err(|_| format!("{what} is not UTF-8"))
}

/// See include/zapp_liveness.h.
#[no_mangle]
#[allow(clippy::too_many_arguments)]
pub unsafe extern "C" fn zapp_liveness_verify(receipt: *const u8, receipt_len: usize, network: u8, now: u64,
                                              image_hex: *const c_char, vk: *const u8, vk_len: usize, vk_pin: *const u8,
                                              anchor_json: *const c_char,
                                              facts_json: *const c_char, expect: *const c_char,
                                              msg: *mut c_char, msg_len: usize) -> i32 {
    let fail = |m: &str| { write_msg(msg, msg_len, m); FAIL };
    // bit 0x80 (ZAPP_LIVENESS_OWN_IMAGE): the caller built the core image it names; else that image caps the code at DEMO
    let own = network & swiftsync_verify::OWN_IMAGE_BIT != 0;
    let net = match network & !(0x30 | swiftsync_verify::OWN_IMAGE_BIT) { 0 => "mainnet", 1 => "signet", _ => return fail("unknown network") };
    let (image_hex, anchor_json, facts_json, expect) =
        match (text(image_hex, "image id"), text(anchor_json, "anchor"), text(facts_json, "facts JSON"), text(expect, "expect")) {
            (Ok(a), Ok(b), Ok(c), Ok(d)) => (a, b, c, d),
            (Err(e), ..) | (_, Err(e), ..) | (_, _, Err(e), _) | (.., Err(e)) => return fail(&e),
        };
    // the core image (engine/VERIFIER.md): NULL / empty for the network's published one, its key built in (since the
    // Stage 4 freeze, 01.12.2026); a key given is taken only under the caller's pin; another id needs its key and pin
    let image = match zapp_liveness::image_for_own(net, image_hex.unwrap_or(""), network & 0x10 != 0, network & 0x20 != 0, own) {
        Ok(i) => i,
        Err(e) => return fail(&e),
    };
    let image = if !vk.is_null() && vk_len != 0 {
        if vk_pin.is_null() { return fail("a verifying key needs its 32-byte pin") }
        let pin: [u8; 32] = slice(vk_pin, 32).try_into().unwrap();
        match zapp_corecheck::with_key(image, slice(vk, vk_len), &pin) { Ok(i) => i, Err(e) => return fail(&e) }
    } else if image.engine_key.is_some() {
        image
    } else {
        return fail("the image id is not a published one: give its verifying key and the key's 32-byte pin");
    };
    let anchor: Option<ChainState> = match anchor_json.map(serde_json::from_str) {
        None => None,
        Some(Ok(a)) => Some(a),
        Some(Err(e)) => return fail(&format!("anchor is not a ChainState: {e}")),
    };
    // {"liveness": [{"proof": "<hex>", "ask": "<question>"}]} and no other key (zapp_liveness::facts_from_json); an
    // "expect" inside it is the fact server vouching for its own fork (cold review 11-06): refused, as in the core's.
    let facts = match facts_json {
        None => return fail("no facts JSON: give {\"liveness\": [...]}"),
        Some(j) => match zapp_liveness::facts_from_json(j.as_bytes()) { Ok(f) => f, Err(e) => return fail(&e) },
    };
    let o = zapp_liveness::verify_liveness(slice(receipt, receipt_len), image, anchor, now, &facts, expect, true);
    // no per-fact output here: 0 says every claim holds at the caller's tip, so a question about a block below the
    // proof's tip (it held there, an "unspent" may have been spent since) is refused, not returned as the proof's code
    // (Fable f2 #2). The CLI and the WASM module mark such a fact NOT CURRENT with the block it held at.
    if let Some(cs) = o.report.state.as_ref().filter(|_| o.report.verdict != Verdict::Fail) {
        if let Some(at) = o.facts_at.iter().find(|a| **a < cs.height) {
            return fail(&format!("a liveness question about block {at}, below the proof's tip {}: this interface takes questions \
at the tip only (@{} or @tip; its result cannot say a claim held at an earlier block)", cs.height, cs.height));
        }
    }
    let v = o.report.verdict;
    match v {
        Verdict::Current => write_msg(msg, msg_len, "CURRENT: every liveness claim holds on the proven chain, its tip the tip expect names (h:hash@h)"),
        Verdict::Behind(n) => write_msg(msg, msg_len, &format!("BEHIND {n}: every liveness claim holds on the proven chain, whose tip is in expect's chain {n} block(s) below its tip: an \"unspent\" is as of the proof's tip, a spend in the {n} block(s) since is not covered")),
        Verdict::TipUnchecked => write_msg(msg, msg_len, &format!("TIP UNCHECKED: the liveness claims hold on the proven chain, but {} (pass expect \"h:hash@<your tip height>\")", swiftsync_verify::TIP_UNPLACED)),
        Verdict::NotOnYourChain => write_msg(msg, msg_len, &format!("the liveness claims hold on valid blocks whose tip is not in expect's chain: {}",
            o.report.checks.last().map(|c| c.1.as_str()).unwrap_or("NOT ON YOUR CHAIN"))),
        Verdict::FromGenesis(g) => write_msg(msg, msg_len, &format!("PROVEN FROM GENESIS TO {g}: the liveness claims hold on a chain proven from genesis to block {g}; the proof has not yet reached Core's minimum chainwork and the checkpoint, so it is not yet compared with your chain")),
        Verdict::Demo if o.report.image_capped => write_msg(msg, msg_len, &format!("DEMO: the liveness claims hold on a valid chain, {}", swiftsync_verify::capped_reason())),
        Verdict::Demo => write_msg(msg, msg_len, "the liveness claims hold, but the chain is not shown to be the network's (below minimum work or the checkpoint, or from an anchor)"),
        Verdict::Fail => return fail(o.report.checks.iter().filter(|(ok, _)| !ok).map(|(_, w)| w.as_str())
            .chain(o.facts.iter().filter_map(|r| r.as_ref().err().map(|e| e.as_str()))).next().unwrap_or("failed")),
    }
    v.exit_code()
}
