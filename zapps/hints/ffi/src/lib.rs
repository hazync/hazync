//! C ABI for the SwiftSync hints zyncAPP (include/zapp_hints.h), moved out of swiftsync-verify-ffi on 15.11.2026: a
//! zAPP module of its own (docs/libzync/ZYNCAPPS.md §9). One implementation of the check: this calls the same
//! `zapp_hints::verify_hints` as the CLI and the WASM build. Bad input is an error, never a panic; and since the crate
//! is built with `panic = "abort"` (no unwinding, so no `catch_unwind`), a panic from a bug aborts the process rather
//! than unwinding into C.

use std::ffi::{c_char, CStr};
use swiftsync_verify::Verdict;

// the verdicts' codes are Verdict::exit_code (include/zapp_hints.h; engine/VERIFIER.md "Verdicts")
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

/// The result of `swiftsync_verify_hints` (only filled when the verdict is not FAIL).
#[repr(C)]
pub struct SwiftsyncHints {
    pub height: u32,
    pub block_hash: [u8; 32],
    pub format: u32,
    pub n_unspent: u64,
    pub unspent_value: u64,
}

/// See include/zapp_hints.h.
#[no_mangle]
#[allow(clippy::too_many_arguments)]
pub unsafe extern "C" fn swiftsync_verify_hints(receipt: *const u8, receipt_len: usize, file: *const u8, file_len: usize,
                                                undo: *const u8, undo_len: usize, image_hex: *const c_char,
                                                core_image_hex: *const c_char, vk: *const u8, vk_len: usize, vk_pin: *const u8,
                                                network: *const c_char, format: u32, now: u64, expect: *const c_char,
                                                out: *mut SwiftsyncHints, msg: *mut c_char, msg_len: usize) -> i32 {
    let fail = |m: &str| { write_msg(msg, msg_len, m); FAIL };
    // block H from the caller's chain; with T = H it is the tip claim too (swiftsync_verify::TipClaim's grammar), judged
    // by the library (a malformed one is FAIL there)
    let exp = if expect.is_null() { None } else {
        let Ok(e) = CStr::from_ptr(expect).to_str() else { return fail("expect is not UTF-8") };
        Some(e.trim().to_string()).filter(|e| !e.is_empty())
    };
    // the hints image, its key and the core image (engine/VERIFIER.md): NULL image_hex = the published hints image, its
    // key built in (since the Stage 4 freeze, 01.12.2026); NULL core_image_hex = the network's published core image
    let text = |p: *const c_char| -> Option<Option<String>> {
        if p.is_null() { Some(None) } else { CStr::from_ptr(p).to_str().ok().map(|s| Some(s.trim().to_string())) }
    };
    let (Some(image), Some(core)) = (text(image_hex), text(core_image_hex)) else {
        return fail("the hints image id and the core image id are UTF-8 (or NULL for the published ones)");
    };
    let image = image.unwrap_or_else(|| zapp_hints::published().id_hex.to_string());
    let core = core.unwrap_or_default();
    let key = if !vk.is_null() && vk_len != 0 && !vk_pin.is_null() {
        let (vkb, pin): (&[u8], [u8; 32]) = (slice(vk, vk_len), slice(vk_pin, 32).try_into().unwrap());
        use sha2::Digest as _;
        if <[u8; 32]>::from(sha2::Sha256::digest(vkb)) != pin {
            return fail("the verifying key is not the image's pinned key (its SHA-256 is not vk_pin)");
        }
        swiftsync_verify::EngineKey { bytes: vkb, pin }
    } else if zapp_hints::is_published_hints(&image) {
        let Some(k) = zapp_hints::published_key() else { return fail("the built-in hints key is not the published one") };
        k
    } else {
        return fail("an engine proof of a hints image that is not the published one needs its verifying key and the key's 32-byte pin");
    };
    // review R3-4 L1, L2: the node's network (NULL: mainnet) and the format it reads (0: not compared, at most DEMO)
    let net = if network.is_null() { "mainnet".to_string() } else {
        match CStr::from_ptr(network).to_str() { Ok(n) => n.to_string(), Err(_) => return fail("network is not UTF-8") }
    };
    if net != "mainnet" && net != "signet" { return fail("network: mainnet or signet"); }
    // bit 0x80 of format (ZAPP_HINTS_OWN_IMAGE): the caller built both images it names; else they cap the code at DEMO
    let own_image = format & u32::from(swiftsync_verify::OWN_IMAGE_BIT) != 0;
    let format = format & !u32::from(swiftsync_verify::OWN_IMAGE_BIT);
    let fmt = match format { 0 => None, 1 | 2 => Some(format), _ => return fail("format: 0 (not compared), 1 (bip) or 2 (crate), | 0x80 (own image)") };
    let u = slice(undo, undo_len);
    let rep = zapp_hints::verify_hints(slice(receipt, receipt_len), slice(file, file_len), (!u.is_empty()).then_some(u),
                                                    &image, &key, &core,
                                                    &zapp_hints::HintsAsk { network: &net, format: fmt, own_image }, now,
                                                    exp.as_deref(), None);
    if let (Some(z), false, false) = (&rep.statement, out.is_null(), rep.verdict == Verdict::Fail) {
        *out = SwiftsyncHints { height: z.height, block_hash: z.block_hash, format: z.format, n_unspent: z.n_unspent, unspent_value: z.unspent_value };
    }
    let undo_note = if u.is_empty() { "; undo hashes not checked" } else { "" };
    match rep.verdict {
        Verdict::Current => write_msg(msg, msg_len, &format!("CURRENT: the {net} hints file is proven for block H, the tip expect names (H:hash@H){undo_note}{}",
            if rep.checks.iter().any(|(ok, l)| *ok && l.contains("is an image you built yourself (--own-image)")) { " (under images you built yourself: ZAPP_HINTS_OWN_IMAGE)" } else { "" })),
        Verdict::Behind(n) => write_msg(msg, msg_len, &format!("BEHIND {n}: the {net} hints file is proven for block H, {n} block(s) below the tip expect names: the file stands while block H stays in your chain{undo_note}")),
        Verdict::TipUnchecked => write_msg(msg, msg_len, "TIP UNCHECKED: a proven hints file, but block H was not placed at your tip (no expect, or a bare H:hash: pass H:hash@<your tip height>), or the core tip is above H (this call takes no tip source: use the CLI's --expect-tip)"),
        Verdict::NotOnYourChain => write_msg(msg, msg_len, rep.checks.iter().find(|(ok, w)| !ok && w.contains("NOT ON YOUR CHAIN")).map(|(_, w)| w.as_str()).unwrap_or("NOT ON YOUR CHAIN")),
        Verdict::FromGenesis(g) => write_msg(msg, msg_len, &format!("PROVEN FROM GENESIS TO {g}: a proven hints file over a core chain proven from genesis to block {g}; the proof has not yet reached Core's minimum chainwork and the checkpoint, so it is not yet compared with your chain{undo_note}")),
        Verdict::Demo if rep.image_capped => write_msg(msg, msg_len, &format!("DEMO: a proven hints file, {}", swiftsync_verify::CAPPED_REASON)),
        Verdict::Demo => write_msg(msg, msg_len, "a proven hints file, but the format was not compared (format 0), or the core chain is below minimum work or the checkpoint"),
        Verdict::Fail => return fail(rep.checks.iter().find(|(ok, _)| !ok).map(|(_, w)| w.as_str()).unwrap_or("failed")),
    }
    rep.verdict.exit_code()
}
