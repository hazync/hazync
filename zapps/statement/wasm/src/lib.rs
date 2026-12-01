//! `zapp-statement-wasm`: the balance statement zyncAPP's checker in a browser (docs/libzync/STATEMENT_ZAPP.md). The core
//! receipt is verified by `swiftsync_verify::verify` (the core verifier as a library), the statement by
//! `zapp_statement::check_statement`. Local: nothing leaves the device.
//!
//! ```text
//!   alloc(len) -> ptr                    reserve len bytes for the input frame
//!   verify_statement(ptr, len) -> p      [u32 LE length][UTF-8 JSON]
//! ```
//!
//! Input frame (little-endian): `[u8 network: 0 mainnet, 1 signet][u64 now, unix seconds][u32 n][receipt]`
//! `[u32 n][image id hex][u32 n][its verifying key file][u32 32][the key's pin][u32 n][statement JSON]`
//! `[u32 n][expect][u32 n][purpose][u32 n][nonce][u32 n][max age, blocks][u32 n][network tip height]`.
//! expect, purpose, nonce, the max age and the tip height come from the PAGE (the block it trusts, the challenge it gave
//! the holder, its recency policy and the tip it fetched), never from the statement's sender; each may be empty. expect
//! is in swiftsync_verify::TipClaim's grammar ("<height>:<hash>@<tip height>" the block at H and the tip's height, "@<tip
//! height>", or a bare "<height>:<hash>": a block of the page's chain, not its tip, so at most "tip-unchecked"); without it the verdict is at best "tip-unchecked", without the challenge at most "demo"; without a max age
//! (and a tip) `age_checked` is false and `statement.what` says so. Purpose and nonce are passed as given (not trimmed):
//! a statement with surrounding spaces is refused, as by the CLI. The JSON has `verdict` ("current", "behind" with
//! `behind` n: the balances as of block H, n blocks ago, "tip-unchecked", "not-on-your-chain", "demo", "fail";
//! engine/VERIFIER.md "Verdicts"), `checks`, `statement` {ok (true ONLY when it holds AND the verdict is "current"), what, holds_at (H when it holds, else null),
//! behind (n under "behind", 0 under "current", else null), total, scripts} (engine/VERIFIER.md "Facts under a verdict"),
//! `age_checked` and `demo_because`. Optional, last: the own-image chunk `[u32 1][1]`: you built the core image you name
//! yourself. Without it an image id the page names that is not a published one caps the verdict at "demo" ("fail" and
//! "not-on-your-chain" stay; `demo_because` says why; decided 29.11.2026).

use zapp_statement::{check_statement, Challenge, Statement};
use swiftsync_verify::{TipStatus, Verdict};

#[no_mangle]
pub extern "C" fn alloc(len: usize) -> *mut u8 {
    let mut buf = Vec::with_capacity(len);
    let ptr = buf.as_mut_ptr();
    std::mem::forget(buf);
    ptr
}

fn ret(s: String) -> *const u8 {
    let b = s.into_bytes();
    let mut out = Vec::with_capacity(4 + b.len());
    out.extend_from_slice(&(b.len() as u32).to_le_bytes());
    out.extend_from_slice(&b);
    let p = out.as_ptr();
    std::mem::forget(out);
    p
}

struct Frame<'a> { b: &'a [u8], i: usize }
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
    fn text(&mut self) -> Result<String, String> {
        Ok(self.raw()?.trim().to_string())
    }
    /// As given: for the purpose and nonce, which must be the signed bytes.
    fn raw(&mut self) -> Result<String, String> {
        Ok(std::str::from_utf8(self.chunk()?).map_err(|_| "not UTF-8".to_string())?.to_string())
    }
}

fn run(input: &[u8]) -> Result<serde_json::Value, String> {
    let mut f = Frame { b: input, i: 0 };
    let network = match f.take(1)?[0] { 0 => "mainnet", 1 => "signet", n => return Err(format!("unknown network code {n}")) };
    let now = u64::from_le_bytes(f.take(8)?.try_into().unwrap());
    let receipt = f.chunk()?;
    let image_hex = f.text()?.to_lowercase();
    let vk = f.chunk()?;
    let pin_b = f.chunk()?;
    let st: Statement = serde_json::from_slice(f.chunk()?).map_err(|e| format!("statement JSON: {e}"))?;
    let (expect, purpose, nonce) = (f.text()?, f.raw()?, f.raw()?);
    let num = |t: String, what: &str| -> Result<Option<u32>, String> {
        if t.is_empty() { Ok(None) } else { t.parse().map(Some).map_err(|_| format!("{what}: not a number")) }
    };
    let max_age = num(f.text()?, "max age")?;
    let tip_height = num(f.text()?, "tip height")?;
    // optional, last: the own-image chunk ([u32 1][1]: you built the core image you name; 29.11.2026)
    let own = if f.i < input.len() { swiftsync_verify::own_image_chunk(f.chunk()?)? } else { false };
    if f.i != input.len() {
        return Err("input frame has trailing bytes".into());
    }
    // the image as every zAPP resolves it: an empty id for the network's published one, its key built in (since the
    // Stage 4 freeze, 01.12.2026); a key given is taken only under its 32-byte pin; another id needs its key and pin
    let image = zapp_corecheck::image_for_own(network, &image_hex, false, false, own)?;
    let image = if !vk.is_empty() {
        let pin: [u8; 32] = pin_b.try_into().map_err(|_| "the key's pin is 32 bytes".to_string())?;
        zapp_corecheck::with_key(image, vk, &pin)?
    } else if image.engine_key.is_some() {
        if !pin_b.is_empty() { return Err("a pin without its key: give both, or neither for the published image".into()) }
        image
    } else {
        return Err("the image id is not a published one: give its verifying key and pin".into());
    };
    // the core proof and its tip judged against the page's source (`expect`, swiftsync_verify::TipClaim's grammar)
    let core = zapp_corecheck::verify_core(receipt, image, None, now, Some(expect.as_str()).filter(|e| !e.trim().is_empty()));
    let (mut rep, image, tip) = (core.report, core.image, core.tip);
    // the core's OWN DEMO (low work), not the caller-image cap, which statement_verdict applies last
    let core_demo = rep.statement_demo();
    let core_genesis = rep.genesis_height();
    let core_failed = zapp_corecheck::zapp_failed(&rep, tip);
    let mut why: Vec<&str> = Vec::new();
    let mut age_checked = false;
    let mut challenged = false;
    let statement = match rep.state.as_ref().filter(|_| rep.verdict != Verdict::Fail) {
        None => Err("statement NOT checked: the core check failed (the receipt, or its tip against expect)".to_string()),
        Some(cs) => {
            let ch = Challenge { purpose: Some(purpose.as_str()).filter(|p| !p.is_empty()),
                                 nonce: Some(nonce.as_str()).filter(|n| !n.is_empty()) };
            // the age from the tip the verdict judged (expect's @t: CURRENT is block H, BEHIND n is H + n); a separate
            // tip_height must agree with it (review round 5: it bounded the age while the verdict said BEHIND 300)
            let placed = match tip { TipStatus::Current => Some(cs.height), TipStatus::Behind(n) => cs.height.checked_add(n), _ => None };
            let age = match (max_age, tip_height, placed) {
                (None, _, _) => Ok(None),
                (Some(_), Some(t), Some(p)) if t != p => Err(format!("tip height {t} disagrees with expect's tip {p}: give one tip")),
                (Some(m), _, Some(p)) => zapp_statement::check_age(cs.height, p, m).map(Some),
                (Some(m), Some(t), None) => zapp_statement::check_age(cs.height, t, m).map(Some),
                (Some(_), None, None) => Err("max age given without the network's tip height".to_string()),
            };
            age.and_then(|age| check_statement(cs, rep.undo_from, &st, &ch).map(|c| (c, age))).map(|(mut c, age)| {
                match age {
                    Some(l) => { c.line = format!("{}; {l}", c.line); age_checked = true; }
                    None => c.line = format!("{}; its age is NOT checked (the coins may have moved since)", c.line),
                }
                challenged = c.challenged;
                c
            })
        }
    };
    // the verdict (engine/VERIFIER.md "Verdicts"): a statement not compared with the challenge is DEMO, as low work is
    let (v, w) = zapp_statement::statement_verdict(core_failed || statement.is_err(), core_demo, core_genesis, challenged, rep.caller_image, &tip);
    rep.verdict = v;
    why.extend(w);
    let h = rep.state.as_ref().map_or(0, |c| c.height);
    // the statement is "ok" ONLY when it holds and the verdict is CURRENT (29.11.2026): under any other verdict it is
    // "ok": false with "holds_at" (block H) and "behind" (n, or null), so a page gating on "ok" never takes it
    let stale = swiftsync_verify::FactStanding::note(rep.verdict, h);
    Ok(serde_json::json!({
        "verdict": rep.verdict.json(),
        "behind": rep.verdict.behind(), "proven_to": rep.verdict.proven_to(),
        "image": image.method_id_hex,
        "network": image.network,
        "checks": rep.checks.iter().map(|(ok, what)| serde_json::json!({"ok": ok, "what": what})).collect::<Vec<_>>(),
        "statement": match &statement {
            Ok(c) => {
                let mut j = swiftsync_verify::FactStanding::of(true, rep.verdict, h).json(&format!("{stale}{}", c.line));
                j["total"] = c.total.into();
                j["scripts"] = serde_json::json!(c.scripts);
                j
            }
            Err(e) => swiftsync_verify::FactStanding::of(false, rep.verdict, h).json(e),
        },
        "age_checked": age_checked,
        "demo_because": why,
    }))
}

#[no_mangle]
pub extern "C" fn verify_statement(ptr: *mut u8, len: usize) -> *const u8 {
    let input = unsafe { Vec::from_raw_parts(ptr, len, len) };
    ret(match run(&input) {
        Ok(v) => v.to_string(),
        Err(e) => serde_json::json!({"verdict": "fail", "checks": [{"ok": false, "what": e}], "statement": {"ok": false, "what": e, "holds_at": null, "behind": null}}).to_string(),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    /// Review finding 7 (feat/headers-mmr): `self.i + n` overflowed (a panic in a debug build) on a length near usize::MAX.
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
