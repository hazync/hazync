//! `zapp-zeroconf-wasm`: the zero-confirmation zyncAPP (zapps/zeroconf/README.md) in a browser, a WASM module of its
//! own (docs/libzync/ZYNCAPPS.md §9), NOT part of the core verifier's hazync-verify.wasm. Same raw ABI as the core's
//! (no wasm-bindgen):
//!
//! ```text
//!   alloc(len) -> ptr              reserve len bytes for the caller to write the input frame into
//!   verify_zeroconf(ptr, len) -> p p points to [u32 LE length][UTF-8 JSON]. The call TAKES the input frame: ptr must
//!                                  be alloc(len)'s, written in full, and is freed before it returns (review R3-6 #5:
//!                                  a page verifying many times leaked a proof's worth of memory per call)
//!   zeroconf_image_id() -> p       the published zeroconf image id (reproduce/engine-release.tsv)
//!   free_result(p)                 frees a result p of either call once the caller has read it
//! ```
//!
//! `now` is the CALLER's clock (the glue passes this device's, Date.now()): a module has no clock of its own, so unlike
//! the CLI (which refuses a --now later than its clock) it cannot bound it. A page that lets a user type `now` lets them
//! move time-too-new; the glue's default does not.
//!
//! Input frame (little-endian): `[u8 network: 0 mainnet, 1 signet][u64 now]` then nine chunks `[u32 n][bytes]`: the
//! engine proof file (HZE1), the anchor ChainState JSON (n = 0: genesis), the zeroconf image id hex (n = 0: the
//! published one), the core image id hex (n = 0: the network's published core image; else an engine build: node format
//! 2), the txid as explorers print it, the wtxid of the caller's bytes (n = 0: not checked), the tip from the page's own
//! source in swiftsync_verify::TipClaim's grammar ("<h>:<hash>@<tip height>", "@<tip height>", or a bare "<h>:<hash>": a
//! block, not the tip height, so at most "tip-unchecked"; n = 0: none, then "tip-unchecked"), the zeroconf image's
//! verifying key file and its 32-byte pin (both n = 0: the published image's key, built in; for an image you rebuilt,
//! your build's key and its vk.sha256); optionally, last, the own-image chunk `[u32 1][1]`: you built both images you
//! name yourself. Without it an image you name that is not a published one caps the verdict at "demo" ("fail" and
//! "not-on-your-chain" stay; `image_capped`; 29.11.2026). The checks are zapp_zeroconf::verify_zeroconf_asked's, the CLI
//! zapp-zeroconf's: one implementation. Glue: zapp-zeroconf.js. The JSON's `verdict` is "current",
//! "behind" (with `behind`: the block count; T's spends in those blocks are not covered), "tip-unchecked",
//! "not-on-your-chain", "demo" or "fail" (engine/VERIFIER.md "Verdicts").

use swiftsync_verify::{ChainState, EngineKey, Verdict};

#[no_mangle]
pub extern "C" fn alloc(len: usize) -> *mut u8 {
    let mut buf = Vec::with_capacity(len);
    let ptr = buf.as_mut_ptr();
    std::mem::forget(buf);
    ptr
}

fn ret(s: String) -> *const u8 {
    let bytes = s.into_bytes();
    let mut out = Vec::with_capacity(4 + bytes.len());
    out.extend_from_slice(&(bytes.len() as u32).to_le_bytes());
    out.extend_from_slice(&bytes);
    // a boxed slice: exactly 4 + n bytes, so free_result can rebuild it from the length in front
    Box::into_raw(out.into_boxed_slice()) as *const u8
}

/// Frees a result of [`verify_zeroconf`] or [`zeroconf_image_id`] (its length is the u32 in front of it). Each result
/// is freed at most once, and only one of these two calls' results.
#[no_mangle]
pub extern "C" fn free_result(p: *mut u8) {
    if p.is_null() { return; }
    unsafe {
        let n = u32::from_le_bytes(std::slice::from_raw_parts(p, 4).try_into().unwrap()) as usize;
        drop(Box::from_raw(std::ptr::slice_from_raw_parts_mut(p, 4 + n)));
    }
}

fn fail(msg: String) -> *const u8 {
    ret(serde_json::json!({"verdict": "fail", "checks": [{"ok": false, "what": msg}]}).to_string())
}

struct Frame<'a> {
    b: &'a [u8],
    i: usize,
}

impl<'a> Frame<'a> {
    fn take(&mut self, n: usize) -> Result<&'a [u8], String> {
        let end = self.i.checked_add(n).ok_or("input frame truncated")?;
        let out = self.b.get(self.i..end).ok_or("input frame truncated")?;
        self.i = end;
        Ok(out)
    }
    fn chunk(&mut self) -> Result<&'a [u8], String> {
        let n = u32::from_le_bytes(self.take(4)?.try_into().unwrap()) as usize;
        self.take(n)
    }
}

fn text(b: &[u8], what: &str) -> Result<String, String> {
    std::str::from_utf8(b).map(|s| s.trim().to_string()).map_err(|_| format!("{what}: not UTF-8"))
}

/// The zero-confirmation zyncAPP, by the same `zapp_zeroconf::verify_zeroconf_asked` the CLI uses (frame: the module
/// doc above).
#[no_mangle]
pub extern "C" fn verify_zeroconf(ptr: *mut u8, len: usize) -> *const u8 {
    // the frame is ours from here (alloc(len) made it with capacity exactly len, and the caller wrote all len bytes);
    // dropped when this returns, after the report is built (review R3-6 #5)
    let owned = unsafe { Vec::from_raw_parts(ptr, len, len) };
    let input = &owned[..];
    type In<'a> = (&'static str, u64, [&'a [u8]; 9], bool);
    let parsed = (|| -> Result<In, String> {
        let mut f = Frame { b: input, i: 0 };
        let code = f.take(1)?[0];
        let now = u64::from_le_bytes(f.take(8)?.try_into().unwrap());
        let c = [f.chunk()?, f.chunk()?, f.chunk()?, f.chunk()?, f.chunk()?, f.chunk()?, f.chunk()?, f.chunk()?, f.chunk()?];
        // optional, last: the own-image chunk ([u32 1][1]: you built both images you name; 29.11.2026)
        let own = if f.i < input.len() { swiftsync_verify::own_image_chunk(f.chunk()?)? } else { false };
        if f.i != input.len() {
            return Err("input frame has trailing bytes".into());
        }
        let network = match code {
            0 => "mainnet",
            1 => "signet",
            n => return Err(format!("unknown network code {n}")),
        };
        Ok((network, now, c, own))
    })();
    let (network, now, c, own) = match parsed { Ok(p) => p, Err(e) => return fail(e) };
    let fields = (|| -> Result<_, String> {
        let (image, core, txid, wtxid, expect) =
            (text(c[2], "image id")?, text(c[3], "core image id")?, text(c[4], "txid")?, text(c[5], "wtxid")?, text(c[6], "expect")?);
        // the published zeroconf image (its key built in) when the frame names none; another id needs its key and pin
        let published = zapp_zeroconf::published();
        let image = if image.is_empty() { published.id_hex.to_string() } else { image.to_lowercase() };
        if txid.is_empty() {
            return Err("give the txid you are asking about".into());
        }
        let key = if c[7].is_empty() {
            if !c[8].is_empty() {
                return Err("a pin without its key file: give both, or neither for the published image".into());
            }
            if image != published.id_hex {
                return Err(format!("the zeroconf image {image} is not the published one: give its key file and pin"));
            }
            zapp_zeroconf::published_key()
        } else {
            let pin = <[u8; 32]>::try_from(c[8]).map_err(|_| "the key's pin is 32 bytes".to_string())?;
            EngineKey { bytes: c[7], pin }
        };
        let anchor: Option<ChainState> = if c[1].is_empty() { None } else {
            Some(serde_json::from_slice(c[1]).map_err(|e| format!("anchor is not a ChainState: {e}"))?)
        };
        // judged by the library (a malformed claim is a FAIL line there, naming the grammar)
        let tip = Some(expect).filter(|e| !e.is_empty());
        // the trusted core image: the network's published record (core id empty), or the record re-pointed at the core
        // image id (an engine build), as the CLI (the own-image chunk marks it the caller's own build: the one
        // statement covers the zeroconf image too)
        let img = zapp_corecheck::image_for_own(network, &core, true, true, own)?;
        Ok((image, txid, wtxid, anchor, tip, key, img))
    })();
    let (image, txid, wtxid, anchor, tip, key, img) = match fields { Ok(x) => x, Err(e) => return fail(e) };
    let rep = zapp_zeroconf::verify_zeroconf_asked(c[0], &image, &key, img, anchor.as_ref(), now,
                                                   zapp_zeroconf::Asked { txid: &txid, wtxid: (!wtxid.is_empty()).then_some(wtxid.as_str()) },
                                                   tip.as_deref());
    let z = rep.statement.as_ref().filter(|_| rep.verdict != Verdict::Fail);
    ret(serde_json::json!({
        "verdict": if z.is_some() { rep.verdict.json() } else { "fail" },
        "behind": rep.verdict.behind(), "proven_to": rep.verdict.proven_to(),
        "image_capped": rep.image_capped && z.is_some(),
        "network": network,
        "image": image,
        "checks": rep.checks.iter().map(|(ok, what)| serde_json::json!({"ok": ok, "what": what})).collect::<Vec<_>>(),
        "txid": z.map(|z| z.txid_hex()),
        "wtxid": z.map(|z| z.wtxid_hex()),
        "next_block": z.map(|z| z.tip_height + 1),
        "tip": z.map(|z| z.tip_hex()),
        "fee": z.map(|z| z.fee),
        "weight": z.map(|z| z.weight),
        "sigops": z.map(|z| z.sigops),
        "tip_checked": matches!(rep.tip, swiftsync_verify::TipStatus::Current | swiftsync_verify::TipStatus::Behind(_)) && z.is_some(),
    }).to_string())
}

/// The published zeroconf image id, for the page to display (reproduce/engine-release.tsv, since the Stage 4 freeze).
#[no_mangle]
pub extern "C" fn zeroconf_image_id() -> *const u8 {
    ret(zapp_zeroconf::published().id_hex.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;
    /// As every zAPP module's frame (review finding 7, feat/headers-mmr): a length near usize::MAX must not overflow.
    #[test]
    fn frame_take_does_not_overflow() {
        let b = [1u8, 2, 3];
        let mut f = Frame { b: &b, i: 1 };
        assert!(f.take(usize::MAX).is_err());
        assert_eq!(f.i, 1);
        assert_eq!(f.take(2).unwrap(), &[2, 3]);
        assert!(f.take(1).is_err());
    }
}

/// No randomness in verification: OpenVM's graph (engine/verify-core, through swiftsync-verify) names getrandom; built
/// with --cfg getrandom_backend="custom" (engine/scripts/wasm_ovm.sh), every call is refused.
mod no_rng {
    fn refuse(_: &mut [u8]) -> Result<(), getrandom02::Error> {
        Err(getrandom02::Error::UNSUPPORTED)
    }
    getrandom02::register_custom_getrandom!(refuse);
    #[no_mangle]
    unsafe extern "Rust" fn __getrandom_v03_custom(_dest: *mut u8, _len: usize) -> Result<(), getrandom03::Error> {
        Err(getrandom03::Error::UNSUPPORTED)
    }
}
