//! `zapp-deposit-wasm`: the deposit-proof zyncAPP (docs/libzync/DEPOSIT_ZAPP.md) in a browser, a WASM module of its own
//! (docs/libzync/ZYNCAPPS.md §9), NOT part of the core verifier's hazync-verify.wasm (until 15.11.2026 it was the
//! core's `verify_deposit`). Same raw ABI as the core's (no wasm-bindgen): `alloc(len) -> ptr`,
//! `verify_deposit(ptr, len) -> p` with p pointing to [u32 LE length][UTF-8 JSON]. Glue: zapp-deposit.js.

use swiftsync_verify::{hex, Verdict};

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
    ret(serde_json::json!({"verdict": "fail", "accepted": false, "identity_checked": false, "statement": null,
                           "checks": [{"ok": false, "what": msg}]}).to_string())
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

/// The ask's keys. Any other key is refused (review 11-18): a misspelt constraint ("ammount", "min_dept") would otherwise
/// be dropped and the verdict could be accepted without that check. The CLI refuses an unknown flag the same way.
const ASK_KEYS: &[&str] = &["txid", "vout", "amount", "script", "op_return", "min_depth", "min_validated_depth",
                            "allow_pow_only_block", "expect", "max_tip_age", "require_identity", "allow_demo", "network"];

/// The caller's ask (a JSON object; see [`verify_deposit`]) and the network it names. A key that is present with null
/// is refused, never read as absent (review 11-18): JSON.stringify writes NaN and Infinity as null, so
/// `amount: parseInt('ten btc')` arrives as "amount": null, and reading that as absent would drop the amount check
/// (`min_depth: parseInt('')` would fall back to the default). A key left out (undefined in JS) takes its default.
fn parse_ask(v: &serde_json::Value) -> Result<(zapp_deposit::DepositAsk, String), String> {
    let o = v.as_object().ok_or("ask: not a JSON object")?;
    if let Some(k) = o.keys().find(|k| !ASK_KEYS.contains(&k.as_str())) {
        return Err(format!("ask: unknown key {k:?} (the keys are {})", ASK_KEYS.join(", ")));
    }
    if let Some(k) = o.iter().find(|(_, x)| x.is_null()).map(|(k, _)| k) {
        return Err(format!("ask: {k} is null (NaN and Infinity become null in JSON): give a value, or leave the key out for its default"));
    }
    let hexv = |k: &str| -> Result<Option<Vec<u8>>, String> {
        match &v[k] { serde_json::Value::Null => Ok(None),
                      x => x.as_str().and_then(swiftsync_verify::unhex).map(Some).ok_or(format!("ask: {k} is not hex")) }
    };
    let flag = |k: &str, d: bool| -> Result<bool, String> {
        match &v[k] { serde_json::Value::Null => Ok(d), x => x.as_bool().ok_or(format!("ask: {k} is not true or false")) }
    };
    let num = |k: &str| -> Result<Option<u64>, String> {
        match &v[k] { serde_json::Value::Null => Ok(None), x => x.as_u64().map(Some).ok_or(format!("ask: {k} is not a number")) }
    };
    let mut txid = v["txid"].as_str().and_then(|t| swiftsync_verify::hex32(&t.to_lowercase()))
        .ok_or("ask: txid (the transaction YOU ask about, 64 hex digits) is required")?;
    txid.reverse();
    // the claim itself is judged by the library (swiftsync_verify::TipClaim's grammar; a malformed one is a FAIL line)
    let expect_tip = match &v["expect"] {
        serde_json::Value::Null => None,
        x => Some(x.as_str().ok_or("ask: expect is a string (<height>:<hash>, <height>:<hash>@<tip height> or @<tip height>)")?.trim().to_string()),
    };
    let network = match &v["network"] {
        serde_json::Value::Null => "mainnet".to_string(),
        x => x.as_str().ok_or("ask: network is not a string")?.to_string(),
    };
    let vout = num("vout")?.map(|x| u32::try_from(x).map_err(|_| "ask: vout too large")).transpose()?;
    let ask = zapp_deposit::DepositAsk {
        txid, vout, amount: num("amount")?, script: hexv("script")?, op_return: hexv("op_return")?,
        min_depth: num("min_depth")?.unwrap_or(1), min_validated_depth: num("min_validated_depth")?.unwrap_or(1),
        allow_pow_only_block: flag("allow_pow_only_block", false)?, expect_tip,
        max_tip_age: num("max_tip_age")?,
        require_identity: flag("require_identity", true)?, allow_demo: flag("allow_demo", false)?,
    };
    Ok((ask, network))
}

/// The deposit-proof zyncAPP (docs/libzync/DEPOSIT_ZAPP.md), by the same `zapp_deposit::verify_deposit`
/// the CLI `zapp-deposit` uses. Input frame (little-endian): `[u64 now][u32 n][bundle JSON, as zapp-deposit build
/// writes it][u32 n][ask JSON]`. The ask is the CALLER's, never the bundle's: `{"txid" (as explorers print it), "vout"?,
/// "amount"? (sat), "script"? (hex), "op_return"? (hex payload), "min_depth"?, "min_validated_depth"? (default 1: the
/// deposit's own block fully validated), "allow_pow_only_block"? (needs "min_validated_depth": 0), "expect"? (the tip from a source the page trusts, in
/// swiftsync_verify::TipClaim's grammar: "height:hash@tip height", "@tip height", or a bare "height:hash", a block of the page's chain but not its tip height, at most "tip-unchecked"),
/// "max_tip_age"? (s), "require_identity"? (default true: without "expect" the deposit is not accepted), "allow_demo"?
/// (default false),
/// "network"?}`. Any other key is refused (a FAIL verdict naming it), as the CLI refuses an unknown flag; so is a key
/// given as null (NaN and Infinity become null in JSON): leave a key out for its default. The bundle is refused when it has a field its format does not name.
/// Then (engine proofs only since 27.11.2026) `[u32 n][core image id hex][u32 n][its verifying key file][u32 n][the key's
/// pin][u32 n][header-chain image id hex][u32 n][its key file][u32 n][its pin]`. An image's key and pin empty (n = 0)
/// with its id empty or the published one: the PUBLISHED image, its key built in (reproduce/engine-release.tsv, since the
/// Stage 4 freeze, 01.12.2026), the core's and the header chain's alike; a key needs its pin and its image id. Optional, last: the own-image chunk `[u32 1][1]`: you built
/// the images you name (core and header-chain; one statement for both) yourself. Without it an image id that is not a
/// published one caps the verdict at "demo" (so `accepted` is false; "fail" and "not-on-your-chain" stay; `image_capped`
/// true and a check says why; decided 29.11.2026).
///
/// `now` is the CALLER's clock (the glue passes the device's unless given one). Unlike the CLI, which refuses a `--now`
/// later than its own clock, the module has no clock to compare it with (wasm32-unknown-unknown, no imports): a page
/// that passes a `now` of its own choosing sets what "max_tip_age" and the receipts' time checks are measured against,
/// and is trusted for it as for "expect".
///
/// Output: `accepted`, THE ONE FIELD TO GATE ON: true only when every check passed, the tip proof has Core's minimum
/// chain work, and the verdict is "current" or "behind" (the deposit's block is in the source's chain, under "behind"
/// that many blocks deeper), or "tip-unchecked" when the page set "require_identity": false. Beside it `verdict`
/// ("current", "behind" with `behind` the block count, "tip-unchecked", "not-on-your-chain", "demo", "fail";
/// engine/VERIFIER.md "Verdicts"), `identity_checked`, `checks`, and `statement`: null unless the deposit is
/// accepted, or with "allow_demo" under any other verdict but "fail" (a DEMO chain is cheap to forge: a difficulty-1 fork shows the same checks),
/// with the block, the output checked, the tip, `validated_through` (the core tip), `confirmations`,
/// `validated_confirmations` and `block_fully_validated`.
#[no_mangle]
pub extern "C" fn verify_deposit(ptr: *const u8, len: usize) -> *const u8 {
    use zapp_deposit::{disp, DepositAsk, DepositBundle};
    let input = unsafe { std::slice::from_raw_parts(ptr, len) };
    #[allow(clippy::type_complexity)]
    let parsed = (|| -> Result<(u64, DepositBundle, DepositAsk, String, String, &[u8], Option<[u8; 32]>, String, Option<(&[u8], [u8; 32])>, bool), String> {
        let mut f = Frame { b: input, i: 0 };
        let now = u64::from_le_bytes(f.take(8)?.try_into().unwrap());
        let b: DepositBundle = serde_json::from_slice(f.chunk()?).map_err(|e| format!("bundle: not a deposit bundle ({e})"))?;
        let v: serde_json::Value = serde_json::from_slice(f.chunk()?).map_err(|e| format!("ask: not JSON ({e})"))?;
        // the core image id, its key and pin; the header-chain image id, its key and pin (n = 0: no header runs)
        let text = |b: &[u8]| std::str::from_utf8(b).map(|s| s.trim().to_lowercase()).map_err(|_| "image id: not UTF-8".to_string());
        let core = text(f.chunk()?)?;
        let cvk = f.chunk()?;
        let cpin = f.chunk()?;
        let cpin: Option<[u8; 32]> = if cpin.is_empty() { None } else { Some(cpin.try_into().map_err(|_| "the core key's pin is 32 bytes".to_string())?) };
        let himage = text(f.chunk()?)?;
        let hvk = f.chunk()?;
        let hpin = f.chunk()?;
        if hvk.is_empty() && !hpin.is_empty() { return Err("a header-chain pin without its key: give both, or neither for the published image".into()); }
        let hk = if hvk.is_empty() { None } else { Some((hvk, <[u8; 32]>::try_from(hpin).map_err(|_| "the header key's pin is 32 bytes".to_string())?)) };
        let own = if f.i < input.len() { swiftsync_verify::own_image_chunk(f.chunk()?)? } else { false };
        if f.i != input.len() { return Err("input frame has trailing bytes".into()); }
        let (ask, network) = parse_ask(&v)?;
        Ok((now, b, ask, network, core, cvk, cpin, himage, hk, own))
    })();
    let (now, b, ask, network, core, cvk, cpin, himage, hk, own) = match parsed { Ok(p) => p, Err(e) => return fail(e) };
    let resolved = match (cvk.is_empty(), cpin) {
        // no key: the network's published core image (an empty id, or the published id), its key built in
        (true, None) => zapp_corecheck::image_for_own(&network, &core, false, false, own).and_then(|i| match i.engine_key {
            Some(_) => Ok(i),
            None => Err("this core image id has no built-in key (it is not the published one): give its verifying key and pin".into()),
        }),
        (true, Some(_)) => Err("a core pin without its key: give both, or neither for the published image".into()),
        (false, None) => Err("the core key's pin is 32 bytes: your own build's vk.sha256".into()),
        (false, Some(_)) if core.is_empty() => Err("a core key needs its image id: the id of the image you rebuilt".into()),
        (false, Some(p)) => zapp_corecheck::image_for_own(&network, &core, false, false, own).and_then(|i| zapp_corecheck::with_key(i, cvk, &p)),
    };
    let image = match resolved {
        Ok(i) => i,
        Err(e) => return fail(e),
    };
    let hkey = hk.map(|(bytes, pin)| swiftsync_verify::EngineKey { bytes, pin });
    let rep = zapp_deposit::verify_deposit(&b, &ask, &network, image, &himage, hkey.as_ref(), now);
    ret(serde_json::json!({
        "verdict": rep.verdict.json(),
        "behind": rep.verdict.behind(), "proven_to": rep.verdict.proven_to(),
        "image_capped": rep.image_capped,
        "checks": rep.checks.iter().map(|(ok, what)| serde_json::json!({"ok": ok, "what": what})).collect::<Vec<_>>(),
        "accepted": rep.accepted,
        "identity_checked": rep.identity_checked,
        "statement": rep.statement.as_ref().filter(|_| rep.verdict != Verdict::Fail).map(|s| serde_json::json!({
            "txid": disp(&s.txid), "height": s.height, "block_hash": disp(&s.block_hash),
            "output": s.output.as_ref().map(|(n, v, spk)| serde_json::json!({"vout": n, "amount": v, "script": hex(spk)})),
            "tip_height": s.tip_height, "tip_hash": disp(&s.tip_hash), "tip_chainwork": disp(&s.tip_work),
            "validated_through": s.validated_through, "confirmations": s.confirmations,
            "validated_confirmations": s.validated_confirmations, "block_fully_validated": s.block_fully_validated,
            "core_image": s.core_image, "headers_image": s.headers_image,
        })),
    }).to_string())
}

#[cfg(test)]
mod tests {
    use super::*;
    const T: &str = "f4184fc596403b9d638783cf57adfe4c75c605f6356fbc91338530e9831e9e16";

    /// Review 11-18: a misspelt ask key is refused, not dropped (it would have dropped that check).
    #[test]
    fn ask_refuses_unknown_keys() {
        let ok = serde_json::json!({"txid": T, "vout": 0, "amount": 1000000000, "min_depth": 6, "expect": "1:00",
                                    "network": "mainnet", "allow_demo": false});
        let (a, n) = parse_ask(&ok).unwrap();
        assert_eq!((a.vout, a.amount, a.min_depth, a.allow_demo, n.as_str()), (Some(0), Some(1_000_000_000), 6, false, "mainnet"));
        for k in ["ammount", "min_dept", "op-return", "Amount", "expect_tip", ""] {
            let mut v = ok.clone();
            v[k] = serde_json::json!(1);
            let e = parse_ask(&v).err().unwrap_or_else(|| panic!("{k:?} accepted"));
            assert!(e.contains("unknown key"), "{k:?}: {e}");
        }
        for v in [serde_json::json!([T]), serde_json::json!(T), serde_json::json!(null)] {
            assert_eq!(parse_ask(&v).err().as_deref(), Some("ask: not a JSON object"));
        }
        assert!(parse_ask(&serde_json::json!({"txid": T, "network": 1})).unwrap_err().contains("network is not a string"));
        // review 11-18: an explicit null (JSON.stringify's NaN) is refused for every key, never read as absent
        for k in ASK_KEYS {
            let mut v = ok.clone();
            v[*k] = serde_json::Value::Null;
            let e = parse_ask(&v).err().unwrap_or_else(|| panic!("{k}: null accepted"));
            assert!(e.contains(&format!("ask: {k} is null")), "{k}: {e}");
        }
    }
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
