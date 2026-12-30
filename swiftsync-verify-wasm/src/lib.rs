//! `swiftsync-verify-wasm`: the libzync chain-proof verifier in a browser. Local verification, not a
//! service: the proof and its facts are checked on the device, by the same `swiftsync_verify::verify` the CLI
//! uses, with no network. Raw ABI and no wasm-bindgen, for the reason ../history/verifier-wasm gives: the .wasm is a
//! plain cargo output anyone can rebuild and compare.
//!
//! ```text
//!   alloc(len) -> ptr        reserve len bytes for the caller to write the input frame into
//!   verify(ptr, len) -> p    returns a pointer to [u32 LE length][UTF-8 JSON]
//! ```
//!
//! Input frame (little-endian): `[u8 network: 0 mainnet, 1 signet; | 0x10 coin-log image, | 0x20 product image]`
//! `[u64 now, unix seconds][u32 n][receipt or .sspf bundle][u32 n][anchor JSON, n = 0 for genesis]`
//! `[u32 n][image id hex, n = 0 for the built-in id]`. The page supplies `now` because WebAssembly has no clock.
//! Engine (OpenVM) proofs only since the cutover (27.11.2026). Network bit 0x40: two chunks follow the image id,
//! `[u32 n][verifying key file][u32 32][the key's pin: SHA-256 of that file]`; a key whose SHA-256 is not the pin is
//! refused. The pin is a constant the page is published with, never computed from the key it fetched
//! (engine/VERIFIER.md: OpenVM's verifier trusts the key it is given). No engine image is published yet, so a frame
//! without the key is refused, with the reason. Optional, LAST (after the lineage chunk, given empty to reach it): the
//! own-image chunk `[u32 1][1]`: you built the image you name yourself. Without it an image id the frame names that is
//! not a published one caps the verdict at "demo" ("current", "behind" and "tip-unchecked" become "demo"; "fail" and
//! "not-on-your-chain" stay; a check says why), with it the verdicts are a published image's (decided 29.11.2026).
//!
//! The JSON always has `verdict` and `checks`: "current", "behind" (with `behind`: the block count), "tip-unchecked",
//! "not-on-your-chain", "from-genesis" (with `proven_to`: the height a chain from genesis is proven to, below Core's
//! minimum work and the checkpoint; 01.12.2026), "demo" or "fail", the CLI's 0 / 3 / 4 / 5 / 2 / 2 / 1 (engine/VERIFIER.md "Verdicts"). There is no
//! lookup here (a browser module has no network): `verify_frame` takes no tip source, so a valid chain is
//! "tip-unchecked" and the page shows the tip and work for the reader to compare; `verify_facts` takes the page's source
//! (`expect`, in swiftsync_verify::TipClaim's grammar).

use swiftsync_verify::{check_bundle, hex, verify, Bundle, ChainState, Image, Inputs, Report, Verdict, BUNDLE_MAGIC};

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
        // checked: on wasm32 a crafted chunk length near u32::MAX would wrap `i + n` (the wrapped range was refused by
        // `get` only by accident, and a debug build panicked); review of #724, finding 7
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

fn run(input: &[u8]) -> Result<(Report, &'static Image), String> {
    let mut f = Frame { b: input, i: 0 };
    let base = read_base(&mut f)?;
    let lineage = lineage_chunk(&mut f)?;
    let own = own_chunk(&mut f)?;
    if f.i != input.len() {
        return Err("input frame has trailing bytes".into());
    }
    run_base(base, lineage, own)
}

/// Optional, after the lineage chunk (give that empty to reach it), LAST in either frame: the own-image chunk
/// (swiftsync_verify::own_image_chunk: `[u32 1][1]` = you built the image you name yourself). Without it an image id the
/// frame names that is not a published one caps the verdict at "demo" (decided 29.11.2026, review R3-4 M1).
fn own_chunk(f: &mut Frame) -> Result<bool, String> {
    if f.i < f.b.len() { swiftsync_verify::own_image_chunk(f.chunk()?) } else { Ok(false) }
}

/// The frame's fixed head: network code, now, receipt, anchor JSON, image id; with code bit 0x40 the engine key and
/// its pin.
struct Base<'a> { code: u8, now: u64, receipt: &'a [u8], anchor_json: &'a [u8], image_hex: &'a [u8], key: Option<(&'a [u8], [u8; 32])> }

/// Network code bit: an engine (OpenVM) proof file, with its key and pin in the frame.
const ENGINE: u8 = 0x40;

fn read_base<'a>(f: &mut Frame<'a>) -> Result<Base<'a>, String> {
    let code = f.take(1)?[0];
    let now = u64::from_le_bytes(f.take(8)?.try_into().unwrap());
    let (receipt, anchor_json, image_hex) = (f.chunk()?, f.chunk()?, f.chunk()?);
    let key = if code & ENGINE != 0 {
        let vk = f.chunk()?;
        let pin: [u8; 32] = f.chunk()?.try_into().map_err(|_| "the key's pin is not 32 bytes")?;
        Some((vk, pin))
    } else {
        None
    };
    Ok(Base { code, now, receipt, anchor_json, image_hex, key })
}

/// Optional, LAST in either frame: the image's lineage (docs/HANDOVER.md). In verify_facts' frame it follows the facts
/// and expect chunks. Before 15.11.2026 it was read right after the image id there too, so the facts JSON was taken
/// for a lineage and every verifyFacts call (and every verify with an expected tip) failed.
fn lineage_chunk<'a>(f: &mut Frame<'a>) -> Result<&'a [u8], String> {
    if f.i < f.b.len() { f.chunk() } else { Ok(&[][..]) }
}

fn run_base(b: Base, lineage_txt: &[u8], own: bool) -> Result<(Report, &'static Image), String> {
    let Base { code, now, receipt, anchor_json, image_hex, key } = b;
    // Network code: 0 mainnet, 1 signet; bit 0x10 = a coin-log image (COINLOG.md), whose proofs carry coin facts.
    // bit 0x20 = the product image (coin log, counting trie, live-coin hash), whose proofs carry trie facts.
    let coinlog = code & 0x10 != 0;
    let product = code & 0x20 != 0;
    let network = match code & !(0x30 | ENGINE) {
        0 => "mainnet",
        1 => "signet",
        n => return Err(format!("unknown network code {n}")),
    };
    // Optional, last: the image's lineage (docs/HANDOVER.md), for an image the built-in table does not list. Text,
    // one handover per comma, oldest first: `<image hex>:<first height>[:<predecessor RISC Zero verifier digest hex>]`.
    let h = std::str::from_utf8(image_hex).map_err(|_| "image id is not text")?.trim().to_lowercase();
    // A built-in image by id (an earlier or the current image of the chain, with its own lineage), else the
    // network's current image, re-pointed at the stated id.
    let mut image = match Image::by_id(network, &h) {
        Some(i) if !h.is_empty() => i,
        _ => {
            let i = Image::by_network(network).ok_or("no built-in image")?;
            if h.is_empty() { i } else { i.with_method_id(&h).ok_or("image id is not 64 hex characters")? }
        }
    };
    if coinlog {
        image = image.with_coinlog();
    }
    if product {
        image = image.with_product();
    }
    if own {
        image = image.as_own_build();
    }
    if !lineage_txt.is_empty() {
        let t = std::str::from_utf8(lineage_txt).map_err(|_| "lineage is not text")?;
        let mut list = Vec::new();
        for e in t.split(',').map(str::trim).filter(|e| !e.is_empty()) {
            let bad = || format!("lineage entry {e:?}: want <image hex>:<height>[:<verifier hex>]");
            let mut it = e.split(':');
            let id = swiftsync_verify::hex32(&it.next().ok_or_else(bad)?.to_lowercase()).ok_or_else(bad)?;
            let first_height: u32 = it.next().ok_or_else(bad)?.parse().map_err(|_| bad())?;
            let verifier = match it.next() {
                None => swiftsync_verify::pin::SAME_ZKVM,
                Some(x) => swiftsync_verify::hex32(&x.to_lowercase()).ok_or_else(bad)?,
            };
            if it.next().is_some() { return Err(bad()); }
            list.push(swiftsync_verify::Handover {
                image: swiftsync_verify::image_words(id), first_height, verifier,
            });
        }
        image = image.with_lineage(list);
    }
    let anchor: Option<ChainState> = if anchor_json.is_empty() {
        None
    } else {
        Some(serde_json::from_slice(anchor_json).map_err(|e| format!("anchor is not a ChainState: {e}"))?)
    };
    if let Some((vk, pin)) = key {
        image = image.with_pinned_engine_key(vk.to_vec(), &pin)
            .map_err(|_| String::from("the verifying key is not the image's pinned key (its SHA-256 is not the pin)"))?;
    } else if image.engine_key.is_none() {
        return Err("this image id has no built-in key (it is not a published one): give its verifying key and pin (network bit 0x40)".into());
    }
    let rep = if receipt.starts_with(BUNDLE_MAGIC) {
        check_bundle(&Bundle::decode(receipt)?, image, anchor, now)
    } else {
        verify(&Inputs { receipt, image, anchor, now })
    };
    Ok((rep, image))
}

#[no_mangle]
pub extern "C" fn verify_frame(ptr: *mut u8, len: usize) -> *const u8 {
    let input = unsafe { Vec::from_raw_parts(ptr, len, len) };
    match run(&input) {
        Err(e) => fail(e),
        Ok((rep, image)) => {
            let rev = |h: &[u8; 32]| {
                let mut r = *h;
                r.reverse();
                hex(&r)
            };
            // Only a journal that passed: under FAIL its fields are the prover's word (review round 3).
            let st = rep.state.as_ref().filter(|_| rep.verdict != Verdict::Fail);
            ret(serde_json::json!({
                "verdict": rep.verdict.json(),
                "behind": rep.verdict.behind(), "proven_to": rep.verdict.proven_to(),
                "image_capped": rep.image_capped,
                "image": image.method_id_hex,
                "network": image.network,
                "checks": rep.checks.iter().map(|(ok, what)| serde_json::json!({"ok": ok, "what": what})).collect::<Vec<_>>(),
                "height": st.map(|c| c.height),
                "tip": st.map(|c| rev(&c.tip_hash)),
                "chainwork": st.map(|c| rev(&c.cum_work)),
                "utxo_leaves": st.map(|c| c.utxo_leaves),
                // satoshis in the live coins at `height` (ChainState::utxo_value; below 2^53, so a JSON number is exact)
                "utxo_value": st.map(|c| c.utxo_value),
                "profile": st.map(|c| swiftsync_verify::describe_profile(c.profile)),
            }).to_string())
        }
    }
}

/// `verify_facts(ptr, len)`: the `verify_frame` input (network code | 0x10 for a coin-log image) followed by
/// `[u32 n][JSON {"coins": [CoinFact], "journeys": [CoinJourney], "tries": [TrieFact]}][u32 n][expect]`; expect
/// (empty for none: "tip-unchecked") is the tip from a source the PAGE trusts, in swiftsync_verify::TipClaim's grammar
/// ("<height>:<hash>@<tip height>" the block at the proof's height and the tip's height, "<height>:<hash>" a block of
/// the caller's chain with no tip height (at most "tip-unchecked"), "@<tip height>"), kept out of the facts JSON so a fact server cannot vouch for its own fork (an "expect" key inside it
/// is refused; cold review 11-06). Returns `verify_frame`'s JSON plus `facts`: one {ok, what} per fact, checked
/// against the verified state, as {ok, what, holds_at, behind}: "ok" is true ONLY when the fact holds AND the verdict
/// is "current" AND the fact is about the proof's tip; a fact that holds under any other verdict is "ok": false,
/// "holds_at": the proof's height, "behind": n under "behind" (0 under "current", null when unknown); a coin fact or
/// journey about block at below the tip H is "ok": false under every verdict, "holds_at": at, "behind": (H - at) + n
/// (H - at under "current"; Fable f2 #1), and both are null for a fact that does not hold
/// (engine/VERIFIER.md "Facts under a verdict"). A failed fact makes the verdict "fail", as `swiftsync-verify --coin` does.
#[no_mangle]
pub extern "C" fn verify_facts(ptr: *mut u8, len: usize) -> *const u8 {
    let input = unsafe { Vec::from_raw_parts(ptr, len, len) };
    let mut f = Frame { b: &input, i: 0 };
    let res = read_base(&mut f).and_then(|base| {
        let facts = f.chunk()?;
        let expect = std::str::from_utf8(f.chunk()?).map_err(|_| "expect: not UTF-8".to_string())?.trim().to_string();
        let lineage = lineage_chunk(&mut f)?;
        let own = own_chunk(&mut f)?;
        if f.i != input.len() {
            return Err("input frame has trailing bytes".to_string());
        }
        let r = run_base(base, lineage, own)?;
        let v: serde_json::Value = serde_json::from_slice(facts).map_err(|e| format!("facts JSON: {e}"))?;
        swiftsync_verify::check_facts_wrapper(&v)?;
        let coins: Vec<swiftsync_verify::CoinFact> = serde_json::from_value(v.get("coins").cloned().unwrap_or_else(|| serde_json::json!([])))
            .map_err(|e| format!("facts JSON coins: {e}"))?;
        let journeys: Vec<swiftsync_verify::CoinJourney> = serde_json::from_value(v.get("journeys").cloned().unwrap_or_else(|| serde_json::json!([])))
            .map_err(|e| format!("facts JSON journeys: {e}"))?;
        let tries: Vec<swiftsync_verify::TrieFact> = serde_json::from_value(v.get("tries").cloned().unwrap_or_else(|| serde_json::json!([])))
            .map_err(|e| format!("facts JSON tries: {e}"))?;
        let supplies: Vec<swiftsync_verify::SupplyFact> = serde_json::from_value(v.get("supplies").cloned().unwrap_or_else(|| serde_json::json!([])))
            .map_err(|e| format!("facts JSON supplies: {e}"))?;
        if v.get("expect").is_some() {
            return Err("\"expect\" inside the facts JSON is refused: pass the expected tip separately, from a source the page trusts".to_string());
        }
        let expect = Some(expect).filter(|e| !e.is_empty());
        Ok((r, coins, journeys, tries, supplies, expect))
    });
    match res {
        Err(e) => fail(e),
        Ok(((mut rep, image), coins, journeys, tries, supplies, expect)) => {
            let any = !coins.is_empty() || !journeys.is_empty() || !tries.is_empty() || !supplies.is_empty();
            // each supply that checked: (height, block hash as explorers print it, satoshis in the unspent coins after it)
            let mut proven_supply: Vec<(u32, String, u64)> = Vec::new();
            // each fact with the block it is about (Fable f2 #1): a coin fact or journey below the tip held there
            let mut out: Vec<(u32, Result<String, String>)> = Vec::new();
            if rep.verdict == Verdict::Fail {
                // the journal of a receipt that did not verify is the prover's word: nothing is checked against it
                if any {
                    out.push((0, Err("facts NOT checked: the receipt did not verify".to_string())));
                }
            } else if let Some(cs) = rep.state.as_ref() {
                let uf = rep.undo_from; // the block-leaf format by height (docs/libzync/UNDO.md)
                for c in &coins {
                    out.push((c.at, swiftsync_verify::check_coin_fact(cs, uf, c)));
                }
                for j in &journeys {
                    out.push((j.fact.at, swiftsync_verify::check_coin_journey(cs, uf, j)));
                }
                for t in &tries {
                    out.push((t.at, swiftsync_verify::check_trie_fact(cs, uf, t)));
                }
                for s in &supplies {
                    let r = swiftsync_verify::check_supply_fact(cs, uf, s).map(|(hash, sat)| {
                        let mut d = hash; d.reverse();
                        let disp: String = d.iter().map(|b| format!("{b:02x}")).collect();
                        proven_supply.push((s.height, disp.clone(), sat));
                        format!("the unspent coins after block {} {disp} hold {sat} sat", s.height)
                    });
                    out.push((s.height, r));
                }
            } else if any {
                out.push((0, Err("no verified state to check facts against".to_string())));
            }
            if out.iter().any(|r| r.1.is_err()) {
                rep.verdict = Verdict::Fail;
            }
            // the facts' FAIL first, then the tip against the page's source (ZYNCAPPS.md §8, adversarial review 11-03)
            swiftsync_verify::judge_report_tip(&mut rep, expect.as_deref());
            let h = rep.state.as_ref().map_or(0, |c| c.height);
            // A fact is "ok" ONLY when it holds and the verdict is CURRENT (29.11.2026): one that holds under BEHIND,
            // TIP UNCHECKED, NOT ON YOUR CHAIN or DEMO is "ok": false with "holds_at": the proof's height and "behind"
            // (n, or null when unknown), so a page gating on "ok" never acts on a stale or unplaced fact. A coin fact or
            // journey about block at < H is "ok": false under every verdict, "holds_at": at, "behind": (H - at) + n.
            let facts = swiftsync_verify::FactStanding::json_all(&out, rep.verdict, h);
            ret(serde_json::json!({
                "verdict": rep.verdict.json(),
                "behind": rep.verdict.behind(), "proven_to": rep.verdict.proven_to(),
                "image_capped": rep.image_capped,
                "image": image.method_id_hex,
                "network": image.network,
                "checks": rep.checks.iter().map(|(ok, what)| serde_json::json!({"ok": ok, "what": what})).collect::<Vec<_>>(),
                "height": rep.state.as_ref().filter(|_| rep.verdict != Verdict::Fail).map(|c| c.height),
                "facts": facts,
                // only when every fact checked (a FAIL voids them all, as it voids "height")
                "supplies": if rep.verdict == Verdict::Fail { Vec::new() } else {
                    proven_supply.iter().map(|(h, hash, sat)| serde_json::json!({"height": h, "hash": hash, "utxo_value": sat})).collect::<Vec<_>>()
                },
            }).to_string())
        }
    }
}

/// The published engine image id for a network code (0 mainnet, 1 signet), for the page to display; empty until one is.
#[no_mangle]
pub extern "C" fn image_id(network: u32) -> *const u8 {
    ret(match network {
        0 => Image::by_network("mainnet"),
        1 => Image::by_network("signet"),
        _ => None,
    }
    .map(|i| i.method_id_hex.to_string())
    .unwrap_or_default())
}

#[cfg(test)]
mod frame_tests {
    use super::Frame;

    /// The own-image chunk (29.11.2026) on the real engine proof of 1..200 (DEMO either way: low work). Its image is the
    /// published core image since the freeze (01.12.2026), never capped: the report names it published with or without
    /// the chunk. The chunk's frame rules stay: after an empty lineage chunk only, 0 or 1, nothing after it.
    #[test]
    fn the_own_image_chunk() {
        let d = concat!(env!("CARGO_MANIFEST_DIR"), "/../swiftsync-verify/tests/data/engine200");
        let rd = |n: &str| std::fs::read(format!("{d}/{n}")).unwrap();
        let (proof, vk) = (rd("proof.hze"), rd("vk.bin"));
        let id = String::from_utf8(rd("image_id")).unwrap().trim().to_string();
        let pin = swiftsync_verify::hex32(String::from_utf8(rd("vk.sha256")).unwrap().trim()).unwrap();
        let chunk = |b: &[u8]| [&(b.len() as u32).to_le_bytes()[..], b].concat();
        let frame = |tail: &[&[u8]]| {
            let mut f = vec![super::ENGINE];
            f.extend_from_slice(&1_790_000_000u64.to_le_bytes());
            for c in [&proof[..], b"", id.as_bytes(), &vk[..], &pin[..]] { f.extend(chunk(c)); }
            for c in tail { f.extend(chunk(c)); }
            f
        };
        let line = |r: &swiftsync_verify::Report, s: &str| r.checks.iter().any(|(ok, l)| *ok && l.contains(s));
        let published = |r: &swiftsync_verify::Report| r.verdict == swiftsync_verify::Verdict::FromGenesis(200) && !r.caller_image
            && !r.image_capped && line(r, "is the published one, built into this checker");
        let (r, _) = super::run(&frame(&[])).unwrap();
        assert!(published(&r), "{:?}", r.checks);
        let (r, _) = super::run(&frame(&[b"", &[1]])).unwrap();
        assert!(published(&r), "the byte 1: {:?}", r.checks);
        let (r, _) = super::run(&frame(&[b"", &[0]])).unwrap();
        assert!(published(&r), "the byte 0: {:?}", r.checks);
        assert!(super::run(&frame(&[b"", &[2]])).is_err(), "another byte is refused");
        assert!(super::run(&frame(&[b"", &[1], b""])).is_err(), "nothing after it");
    }

    #[test]
    fn take_refuses_a_length_that_would_wrap() {
        let b = [0u8; 8];
        let mut f = Frame { b: &b, i: usize::MAX - 2 };
        assert!(f.take(4).is_err());
        let mut f = Frame { b: &b, i: 4 };
        assert!(f.take(usize::MAX).is_err());
        let mut f = Frame { b: &b, i: 0 };
        assert_eq!(f.take(8).unwrap().len(), 8);
        assert!(f.take(1).is_err());
    }
}

/// No random source in this module (OpenVM's VM crate links rand; verification never draws from it: its challenges
/// are Fiat-Shamir hashes). Any call is refused, so randomness can never be silently predictable here.
/// No randomness in verification: OpenVM's graph names getrandom; every call is refused (engine/scripts/wasm_ovm.sh).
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
