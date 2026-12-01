//! `zapp-headers-wasm`: the header-chain zyncAPP (ROADMAP K1, N3) in a browser, a WASM module of its own
//! (docs/libzync/ZYNCAPPS.md §9), NOT part of the core verifier's hazync-verify.wasm (until 15.11.2026 it was the
//! core's `verify_headers`). Same raw ABI as the core's (no wasm-bindgen): `alloc(len) -> ptr`,
//! `verify_headers(ptr, len) -> p` with p pointing to [u32 LE length][UTF-8 JSON], `headers_image_id() -> p`.
//! Glue: zapp-headers.js. The JSON's `verdict` (engine/VERIFIER.md "Verdicts"): "current", "behind" (with `behind`, the
//! block count), "tip-unchecked", "not-on-your-chain", "demo" or "fail"; `expect` is the page's tip source in
//! swiftsync_verify::TipClaim's grammar ("<h>:<hash>", "<h>:<hash>@<tip height>", "@<tip height>").

use swiftsync_verify::Verdict;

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
    let ptr = out.as_ptr();
    std::mem::forget(out);
    ptr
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

/// The header-chain zyncAPP (ROADMAP K1, N3), by the same `zapp_headers::verify_headers` the CLI
/// `zapp-headers` uses. Input frame (little-endian): `[u64 now][u32 count]` then count times
/// `[u32 n][receipt]` (the first from genesis, each next one starting where the one before ended), then
/// `[u32 n][image id hex][u32 n]["height:hash" from a source the page trusts, n = 0 for none][u32 n][the image's
/// verifying key file][u32 32][the key's pin: SHA-256 of that file, your own build's vk.sha256]`; the id, the key and the
/// pin all empty (n = 0), or the published id with an empty key and pin: the PUBLISHED headers image, its key built in
/// (reproduce/engine-release.tsv, since the Stage 4 freeze, 01.12.2026). Optionally
/// followed by `[u32 n][include JSON, n = 0 for none]`: `{"height", "hash" (as explorers print it), "path"
/// (MMR hashes as zyncapp headers-mmr-path prints them), "txid"? and "tx"?, both or neither: the transaction asked
/// about (as explorers print it; the CALLER's, never the service's) and the path service's /tx answer (pos, header,
/// raw, branch, coinbase, coinbase_branch; zapp_headers::TxInclusion::from_json, which does not read the
/// answer's own txid: the raw transaction must hash to the asked one)}`. Those keys only, each once; in `tx` the /tx
/// answer's documented keys only (zapp_headers::parse_include_json, review 11-18). Optional, after the include chunk
/// (give it empty to reach it), last: the own-image chunk `[u32 1][1]`: you built the headers image you name yourself.
/// An id that is not the published one caps the verdict at "demo" without it ("fail" and "not-on-your-chain" stay;
/// `image_capped` true when the cap lowered it; decided 29.11.2026); the published image is never capped.
///
/// Output beside verdict, checks, height, hash, chainwork, max_time, mmr_root, identity_checked:
///   `included`: null when nothing was asked; true ONLY when the verdict is "current" or "behind" and the block (and
///   transaction) is on the chain: Core's minimum work AND the tip placed in the source's chain (identity_checked; a
///   bare `expect` h:hash does not place it, 29.11.2026); a DEMO, "tip-unchecked" or "not-on-your-chain" chain never
///   gives true (a block on a BEHIND chain stays included: it is only deeper in the source's chain).
///   `included_demo`: null when nothing was asked; true when the verdict is "demo" or "from-genesis" (or another
///   verdict that does not place the tip at yours) and the inclusion checks passed.
///   `inclusion`: `{height, hash, txid}` of what was shown (txid null for a block alone), non-null only when no check
///   failed (read it with the verdict, as `included` / `included_demo` do).
#[no_mangle]
pub extern "C" fn verify_headers(ptr: *const u8, len: usize) -> *const u8 {
    let input = unsafe { std::slice::from_raw_parts(ptr, len) };
    #[allow(clippy::type_complexity)]
    let parsed = (|| -> Result<(u64, Vec<&[u8]>, String, String, &[u8], Option<[u8; 32]>, Option<zapp_headers::Inclusion>, bool), String> {
        let mut f = Frame { b: input, i: 0 };
        let now = u64::from_le_bytes(f.take(8)?.try_into().unwrap());
        let n = u32::from_le_bytes(f.take(4)?.try_into().unwrap()) as usize;
        if n == 0 || n > 4096 { return Err(format!("{n} receipts: give 1 to 4096")); }
        let mut rs = Vec::with_capacity(n);
        for _ in 0..n { rs.push(f.chunk()?); }
        let image = std::str::from_utf8(f.chunk()?).map_err(|_| "image id: not UTF-8")?.to_string();
        let expect = std::str::from_utf8(f.chunk()?).map_err(|_| "expect: not UTF-8")?.to_string();
        let vk = f.chunk()?;
        let pin = f.chunk()?;
        let pin: Option<[u8; 32]> = if pin.is_empty() { None } else { Some(pin.try_into().map_err(|_| "the key's pin is 32 bytes")?) };
        let include = if f.i == input.len() { None } else {
            let j = f.chunk()?;
            if j.is_empty() { None } else { Some(parse_include(j)?) }
        };
        let own = if f.i < input.len() { swiftsync_verify::own_image_chunk(f.chunk()?)? } else { false };
        if f.i != input.len() { return Err("input frame has trailing bytes".into()); }
        Ok((now, rs, image, expect, vk, pin, include, own))
    })();
    let (now, rs, image, expect, vk, pin, include, own) = match parsed { Ok(p) => p, Err(e) => return fail(e) };
    let (pub_id, pub_key) = zapp_headers::published_key();
    let (image, key) = match (vk.is_empty(), pin) {
        // no key: the published image, by an empty id or its own
        (true, None) if image.trim().is_empty() || zapp_headers::is_published(&image) => (pub_id.to_string(), pub_key),
        (true, None) => return fail("this headers image id has no built-in key (it is not the published one): give its verifying key and pin".into()),
        (true, Some(_)) => return fail("a pin without its key: give both, or neither for the published image".into()),
        (false, None) => return fail("the key's pin is 32 bytes: your own build's vk.sha256".into()),
        (false, Some(_)) if image.trim().is_empty() => return fail("a key needs its image id: the id of the image you rebuilt".into()),
        (false, Some(p)) => (image, swiftsync_verify::EngineKey { bytes: vk, pin: p }),
    };
    // judged by the library: a malformed source is a FAIL line there, naming the grammar
    let exp = Some(expect.trim()).filter(|e| !e.is_empty());
    let rep = zapp_headers::verify_headers_own(&rs, &image, &key, now, exp, include.as_ref(), own);
    // a chain whose tip no source placed is "tip-unchecked", never "current" (review 11-16's gate is the verdict itself),
    // and `included` is true only on a chain placed in the source's (current or behind)
    let verdict = rep.verdict;
    let ok = verdict != Verdict::Fail;
    let placed = matches!(verdict, Verdict::Current | Verdict::Behind(_));
    let s = rep.state.as_ref().filter(|_| ok);
    ret(serde_json::json!({
        "verdict": verdict.json(),
        "behind": verdict.behind(), "proven_to": verdict.proven_to(),
        "image_capped": rep.image_capped && verdict == Verdict::Demo,
        "image": image,
        "checks": rep.checks.iter().map(|(ok, what)| serde_json::json!({"ok": ok, "what": what})).collect::<Vec<_>>(),
        "height": s.map(|s| s.height),
        "hash": s.map(|s| s.hash_hex()),
        "chainwork": s.map(|s| s.work_hex()),
        "max_time": s.map(|s| s.max_time),
        "mmr_root": s.map(|s| s.mmr_root_hex()),
        "identity_checked": ok && matches!(rep.tip, swiftsync_verify::TipStatus::Current | swiftsync_verify::TipStatus::Behind(_)),
        // the block (and transaction) asked for is on a chain with Core's minimum work whose tip is in the source's
        // chain (current or behind); null when none was asked
        "included": include.as_ref().map(|_| placed && rep.included.is_some()),
        // ...on a valid chain not placed in yours (demo, tip-unchecked, not-on-your-chain): shown, but not a claim
        // about your chain
        "included_demo": include.as_ref().map(|_| ok && !placed && rep.included.is_some()),
        "inclusion": rep.included.as_ref().filter(|_| ok).map(|i| serde_json::json!({
            "height": i.height, "hash": i.hash_hex(), "txid": i.txid_hex(),
        })),
    }).to_string())
}

fn parse_include(j: &[u8]) -> Result<zapp_headers::Inclusion, String> {
    // strict: only the documented keys, each once (zapp_headers::parse_include_json, review 11-18)
    zapp_headers::parse_include_json(j)
}

/// The published header-chain image id, for the page to display (reproduce/engine-release.tsv).
#[no_mangle]
pub extern "C" fn headers_image_id() -> *const u8 {
    ret(zapp_headers::published_image().id_hex.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;
    /// Review finding 7: `self.i + n` overflowed (a panic in a debug build) on a length near usize::MAX.
    #[test]
    fn frame_take_does_not_overflow() {
        let b = [1u8, 2, 3];
        let mut f = Frame { b: &b, i: 1 };
        assert!(f.take(usize::MAX).is_err());
        assert_eq!(f.i, 1);
        assert_eq!(f.take(2).unwrap(), &[2, 3]);
        assert!(f.take(1).is_err());
    }
    #[test]
    fn include_txid_and_tx_go_together() {
        let base = r#"{"height": 1, "hash": "00000000839a8e6886ab5951d76f411475428afc90947ee320161bbf18eb6048", "path": []"#;
        assert!(parse_include(format!("{base}}}").as_bytes()).is_ok());
        let e = parse_include(format!(r#"{base}, "tx": {{}}}}"#).as_bytes()).unwrap_err();
        assert!(e.contains("tx needs txid"), "{e}");
        let e = parse_include(format!(r#"{base}, "txid": "00"}}"#).as_bytes()).unwrap_err();
        assert!(e.contains("txid needs tx"), "{e}");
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
