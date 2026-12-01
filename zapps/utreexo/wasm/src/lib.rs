//! `zapp-utreexo-wasm`: the Utreexo roots zyncAPP's checks in a browser, by the same `zapp_utreexo::verify_utreexo_on` the
//! CLI uses. Raw ABI, no wasm-bindgen (as swiftsync-verify-wasm): the .wasm is a plain cargo output anyone can rebuild.
//!
//! ```text
//!   alloc(len) -> ptr              reserve len bytes for the caller to write the input frame into
//!   verify_utreexo(ptr, len) -> p  returns a pointer to [u32 LE length][UTF-8 JSON]
//!   image_id() -> p                the built-in utreexo image id, same encoding
//!   tip_image_id() -> p            the built-in utreexo TIP image id (UTREEXO_ZAPP.md §10), same encoding
//! ```
//! Input frame (little-endian): `[u64 now][u32 n][engine proof file][u32 n][image id hex]`
//! `[u32 n]["H:hash", block H from the page's own source, n = 0 for none][u32 n][the page's tip source for the core tip
//! T, in swiftsync_verify::TipClaim's grammar ("T:hash@<tip height>", "@<tip height>", or a bare "T:hash": a block of the
//! page's chain, not its tip height, so at most "tip-unchecked"), n = 0 for none]`
//! `[u32 n][network: "mainnet" or "signet", n = 0 for mainnet][u32 n][core image id hex][u32 n][the image's verifying
//! key file][u32 32][the key's pin: SHA-256 of that file, a constant the page is published with]`. The network is the
//! caller's: a proof of another network is FAIL. Engine proofs only since the cutover (27.11.2026). The PUBLISHED images
//! (reproduce/engine-release.tsv, since the Stage 4 freeze, 01.12.2026) are built in: an empty image id is the published
//! image of the proof's kind (utreexo, or utreexo-tip for a tip receipt), an empty key (n = 0, and the pin n = 0 too)
//! its built-in key, an empty core image id the network's published core image; a published id takes only its own key.
//! An image the page rebuilt itself: its id, its key and the key's pin. Optional last field, for tip mode:
//! `[u32 n][base image id hex]` (empty: the published utreexo image), then optionally (the base given empty for a base
//! proof) the own-image chunk `[u32 1][1]`: you built the images you name yourself. Without it an id named that is not a
//! published one caps the verdict at "demo" ("fail" and "not-on-your-chain" stay; `image_capped`; decided 29.11.2026).
//! A TIP receipt (the journal's kind word 'ZU' 2) is checked as a tip statement: the image id is then the tip image's,
//! the base image the built-in one unless named; its JSON adds `mode: "tip"`, `steps`, `from`, `base_height`,
//! `base_image`, and `n_live` is not reported.
//! The JSON's `verdict` is "current", "behind" (with `behind`, the block count), "tip-unchecked", "not-on-your-chain",
//! "demo" or "fail" (engine/VERIFIER.md "Verdicts", 28.11.2026; zapp_utreexo::place_and_judge says how block H and the
//! tip source give it); its `network` is the one checked; `image_source` is "builtin-pinned" (the published image) or
//! "caller" (an image id the page named that is not a published one: this checker does not know its code).
//! The JSON's `statement` {ok, what, holds_at, behind}: "ok" is true ONLY when the roots are proven AND the verdict is
//! "current"; under any other verdict proven roots are "ok": false, "holds_at": block H, "behind": n (null when
//! unknown) (engine/VERIFIER.md "Facts under a verdict").
//! The JSON's `roots` write an Empty root as the string "empty" (rustreexo's Display); the journal holds 32 zero bytes
//! for it. Either way a consumer must build `BitcoinNodeHash::Empty`, never the hash 00…00.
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
        let out = self.b.get(self.i..self.i.checked_add(n).ok_or("input frame truncated")?).ok_or("input frame truncated")?;
        self.i += n;
        Ok(out)
    }
    fn chunk(&mut self) -> Result<&'a [u8], String> {
        let n = u32::from_le_bytes(self.take(4)?.try_into().unwrap()) as usize;
        self.take(n)
    }
    fn text(&mut self, what: &str) -> Result<String, String> {
        std::str::from_utf8(self.chunk()?).map(|s| s.to_string()).map_err(|_| format!("{what}: not UTF-8"))
    }
}

/// An empty field is "not given"; anything else goes to the library, which judges it (a malformed one is FAIL there).
fn expect(s: String) -> Option<String> {
    Some(s.trim().to_string()).filter(|s| !s.is_empty())
}

#[no_mangle]
pub extern "C" fn verify_utreexo(ptr: *const u8, len: usize) -> *const u8 {
    let input = unsafe { std::slice::from_raw_parts(ptr, len) };
    #[allow(clippy::type_complexity)]
    let parsed = (|| -> Result<(u64, &[u8], String, Option<String>, Option<String>, String, String, &[u8], Option<[u8; 32]>, String, bool), String> {
        let mut f = Frame { b: input, i: 0 };
        let now = u64::from_le_bytes(f.take(8)?.try_into().unwrap());
        let r = f.chunk()?;
        let image = f.text("image id")?;
        let at = expect(f.text("expect-at")?);
        let tip = expect(f.text("expect-tip")?);
        let network = f.text("network")?;
        let core = f.text("core image id")?;
        let vk = f.chunk()?;
        // the pin: 32 bytes with a key; empty with no key (the published image's key is built in)
        let pin = match f.chunk()? { [] if vk.is_empty() => None, p => Some(<[u8; 32]>::try_from(p).map_err(|_| "the key's pin is 32 bytes".to_string())?) };
        let base = if f.i < input.len() { f.text("base image id")? } else { String::new() };
        // optional, after the base image id (give it empty to reach it), last: the own-image chunk (29.11.2026)
        let own = if f.i < input.len() { swiftsync_verify::own_image_chunk(f.chunk()?)? } else { false };
        if f.i != input.len() { return Err("input frame has trailing bytes".into()); }
        Ok((now, r, image, at, tip, network, core, vk, pin, base, own))
    })();
    let (now, r, image, at, tip, network, core, vk, pin, base, own) = match parsed { Ok(p) => p, Err(e) => return fail(e) };
    let network = if network.is_empty() { "mainnet".to_string() } else { network };
    let is_tip = zapp_utreexo::journal_kind(r) == Some(zapp_utreexo::KIND_UTREEXO_TIP);
    if !is_tip && !base.is_empty() { return fail("a base image id is only for a tip receipt".into()); }
    // the image: the one named, else the published image of the receipt's kind, its key built in
    let image = if image.trim().is_empty() {
        (if is_tip { zapp_utreexo::UTREEXO_TIP_IMAGE_ID } else { zapp_utreexo::UTREEXO_IMAGE_ID }).to_string()
    } else { image };
    let lid = image.trim().to_lowercase();
    let published = if lid == zapp_utreexo::UTREEXO_IMAGE_ID { Some("utreexo") } else if lid == zapp_utreexo::UTREEXO_TIP_IMAGE_ID { Some("utreexo-tip") } else { None };
    let builtin = published.and_then(zapp_utreexo::published_key);
    let key = match (pin, published, builtin) {
        // a published id takes only its own key (Fable f2 #3)
        (Some(_), Some(name), Some(k)) if vk != k.bytes => return fail(format!("the {name} image {lid} is a published one, with its own key built in: it takes no other key")),
        (Some(pin), _, _) => swiftsync_verify::EngineKey { bytes: vk, pin },
        (None, _, Some(k)) => k,
        (None, _, None) => return fail(format!("the image {lid} is not a published one: give its verifying key and the key's pin")),
    };
    let (at, tip) = (at.as_deref(), tip.as_deref());
    let (rep, tz) = if is_tip {
        let t = zapp_utreexo::verify_utreexo_tip_on_own(&network, r, &image, &key, &base, &core, now, at, tip, own);
        (t.report, t.tip)
    } else {
        (zapp_utreexo::verify_utreexo_on_own(&network, r, &image, &key, &core, now, at, tip, own), None)
    };
    let ok = rep.verdict != Verdict::Fail;
    let z = rep.statement.as_ref().filter(|_| ok);
    let tz = tz.as_ref().filter(|_| ok);
    // the roots' statement as a fact (engine/VERIFIER.md "Facts under a verdict", 29.11.2026): "ok" ONLY under CURRENT;
    // under any other verdict it held at block H ("holds_at") and "behind" says how far the core tip is behind (or null)
    let statement = match z {
        Some(z) => swiftsync_verify::FactStanding::of(true, rep.verdict, z.height).json(&format!("{}the utreexo roots at block {} {}",
            swiftsync_verify::FactStanding::note(rep.verdict, z.height), z.height, z.block_hash_hex())),
        None => swiftsync_verify::FactStanding::of(false, rep.verdict, 0).json("the receipt did not verify"),
    };
    let mut j = serde_json::json!({
        "verdict": rep.verdict.json(),
        "behind": rep.verdict.behind(), "proven_to": rep.verdict.proven_to(),
        "image": image.to_lowercase(),
        "image_source": rep.image_source,
        "image_capped": ok && rep.image_capped,
        "image_label": (rep.image_source == Some(zapp_utreexo::IMAGE_BUILTIN_UNPINNED)).then_some(zapp_utreexo::UTREEXO_IMAGE_LABEL),
        "checks": rep.checks.iter().map(|(ok, what)| serde_json::json!({"ok": ok, "what": what})).collect::<Vec<_>>(),
        "height": z.map(|z| z.height),
        "block_hash": z.map(|z| z.block_hash_hex()),
        "leaves": z.map(|z| z.leaves),
        "roots": z.map(|z| z.roots_hex()),
        "network": rep.network,
        "runs": z.map(|z| z.runs),
        "core_height": z.map(|z| z.core_height),
        "identity_checked": ok && rep.identity_checked,
        "statement": statement,
    });
    if is_tip {
        j["mode"] = "tip".into();
        j["steps"] = tz.map(|t| t.steps).into();
        j["from"] = tz.map(|t| t.from).into();
        j["base_height"] = tz.map(|t| t.base_height).into();
        j["base_image"] = base.to_lowercase().into();
    }
    ret(j.to_string())
}

#[no_mangle]
pub extern "C" fn image_id() -> *const u8 {
    ret(zapp_utreexo::UTREEXO_IMAGE_ID.to_string())
}

#[no_mangle]
pub extern "C" fn tip_image_id() -> *const u8 {
    ret(zapp_utreexo::UTREEXO_TIP_IMAGE_ID.to_string())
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
