//! The SwiftSync hints zyncAPP (docs/libzync/HINTS_ZAPP.md): what a node checks before it trusts a downloaded hints file.
//! A zAPP module (docs/libzync/ZYNCAPPS.md §9): it uses the core verifier `swiftsync_verify` as a library and is not
//! part of it.
//!
//!
//! The receipt proves: the file whose SHA-256 is `hints_sha256` is the hints file (hintsfile.md, in `format`) for block
//! `height` of the chain a core receipt `core_id` proved valid from genesis (scripts checked), and `undo_sha256` is the
//! SHA-256 of that chain's per-block U0 undo hashes 1..height. The core receipt is an assumption of this one, so this
//! receipt's verification covers it; what the zyncAPP could not know (which core images to trust, the genesis anchor,
//! the network's work and checkpoint, the clock, and that block `height` is the node's own) is checked here, as for a
//! core proof.
use swiftsync_verify::{hex, hex32, judge_tip, work_at_least, EngineKey, Image, Journal, TipClaim, TipStatus, Verdict, MAX_FUTURE_BLOCK_TIME, PROFILE_SIGNET};
use serde::{Deserialize, Serialize};
use sha2::{Digest as _, Sha256};

/// The published hints image's verifying key, built in (reproduce/engine-release.tsv, the Stage 4 freeze, 01.12.2026):
/// checked against the published pin by [`published_key`] and the unit test. A reader who rebuilt another hints image
/// gives its id and key. (11c72c44 was the RISC Zero image; v0.27.1 checks it.)
pub const HINTS_VK: &[u8] = include_bytes!("../keys/hints.vk");

/// The published hints image's record (swiftsync_verify::ZAPP_IMAGES).
pub fn published() -> &'static swiftsync_verify::ZappImage {
    swiftsync_verify::ZappImage::by_name("hints", "mainnet").expect("the hints image is published")
}

/// The published hints image's key ([`HINTS_VK`]) under its published pin; None (never in a correct build: the unit
/// test) if the embedded bytes are not that key.
pub fn published_key() -> Option<EngineKey<'static>> {
    let k = published().key(HINTS_VK)?;
    Some(EngineKey { bytes: k.bytes, pin: hex32(k.pin_hex)? })
}

/// Is `image_hex` the published hints image?
pub fn is_published_hints(image_hex: &str) -> bool {
    published().id_hex.eq_ignore_ascii_case(image_hex.trim())
}

/// The guest's statement, field for field and in order (the guests' word encoding, hazync-journal).
#[derive(Serialize, Deserialize, Clone, Debug)]
pub struct HintsStatement {
    pub kind: u32,
    pub format: u32,
    pub height: u32,
    pub block_hash: [u8; 32],
    pub hints_sha256: [u8; 32],
    pub hints_len: u64,
    pub n_counted: u64,
    pub n_unspent: u64,
    pub unspent_value: u64,
    pub undo_from: u32,
    pub undo_sha256: [u8; 32],
    pub core_id: [u32; 8],
    pub lineage: [u8; 32],
    pub anchor_id: [u8; 32],
    pub core_height: u32,
    pub tip_hash: [u8; 32],
    pub cum_work: [u8; 32],
    pub max_time: u32,
    pub profile: u32,
}

pub struct HintsReport {
    pub checks: Vec<(bool, String)>,
    pub statement: Option<HintsStatement>,
    pub verdict: Verdict,
    /// Block `height` was placed in the caller's chain (`expect` matched, or the tip claim covered it at T = H)
    pub identity_checked: bool,
    /// What the caller's tip source said about the core tip T (with the placement of block H: [`place_and_judge`])
    pub tip: TipStatus,
    /// An image named on this call (the hints image or the core image) is not a published one, and the call did not state the caller built it ([`HintsAsk::own_image`]): the verdict is capped
    /// at DEMO (decided 29.11.2026).
    pub caller_image: bool,
    /// The verdict is DEMO ONLY because of that cap (uncapped it would be CURRENT, BEHIND or TIP UNCHECKED).
    pub image_capped: bool,
}

impl HintsReport {
    pub fn check(&mut self, ok: bool, what: impl Into<String>) -> bool {
        self.checks.push((ok, what.into()));
        ok
    }
}

/// What the reader's NODE expects (review R3-4 L1, L2): the network it runs on, and the hints format it reads. Both are
/// the caller's, never the proof's: a genuine hints file for another network, or in the other bit order, is a FAIL.
#[derive(Clone, Copy, Debug)]
pub struct HintsAsk<'a> {
    /// "mainnet" or "signet": compared with the network the proof's core chain is on.
    pub network: &'a str,
    /// The format the node reads ([`libzync::hints::FORMAT_BIP`] or [`libzync::hints::FORMAT_CRATE`]): compared with the
    /// proven file's. None: not compared, and the verdict is at most DEMO (a proven file in the other bit order would be
    /// misread, and the SwiftSync sync it was meant to save would fail at its end).
    pub format: Option<u32>,
    /// The caller built the images it names on this call (the hints image and the core image) itself (`--own-image`, the
    /// C ABI's format bit 0x80, the WASM frame's own-image chunk): the verdicts of a published image. Without it an
    /// image that is not a published one caps the verdict at DEMO; FAIL and NOT ON YOUR CHAIN stay (decided 29.11.2026).
    /// No effect on a published image.
    pub own_image: bool,
}

impl Default for HintsAsk<'_> {
    fn default() -> Self {
        HintsAsk { network: "mainnet", format: None, own_image: false }
    }
}

/// A format's name as the CLI flag spells it.
pub fn format_name(f: u32) -> &'static str {
    match f { libzync::hints::FORMAT_BIP => "bip", libzync::hints::FORMAT_CRATE => "crate", _ => "unknown" }
}

/// The CLI / wasm spelling of a format ("bip" or "crate", or the number 1 / 2).
pub fn parse_format(s: &str) -> Option<u32> {
    match s { "bip" | "1" => Some(libzync::hints::FORMAT_BIP), "crate" | "2" => Some(libzync::hints::FORMAT_CRATE), _ => None }
}

fn disp(b: &[u8; 32]) -> String {
    b.iter().rev().map(|x| format!("{x:02x}")).collect()
}

/// Verifies a hints proof and the file (and optionally the undo-hash file) it is for. `receipt`: an ENGINE (OpenVM)
/// proof file of the hints image `image_hex`, verified under its pinned `key` (engine/VERIFIER.md: the key, not the image
/// id, authenticates it; the published hints image takes only its own key: [`published_key`]); `core_image_hex`: the
/// engine core image it rests on, empty for the network's published core image (node format 2: an engine zAPP proof can
/// only rest on an engine core proof, its child verified in the same VM); `now`: the verifier's clock; `expect`: "H:hash"
/// (as `getblockhash` prints it) from the node's own header chain; `expect_tip`: the caller's tip source for the core tip
/// T (swiftsync_verify::TipClaim's grammar), judged whenever given (also when T = H); [`place_and_judge`] says how the
/// two give the verdict; `ask`: the node's network and the format it reads. A RISC Zero receipt is checked with
/// v0.27.1's verifier.
#[allow(clippy::too_many_arguments)]
pub fn verify_hints(receipt: &[u8], file: &[u8], undo: Option<&[u8]>, image_hex: &str, key: &EngineKey, core_image_hex: &str,
                    ask: &HintsAsk, now: u64, expect: Option<&str>, expect_tip: Option<&str>) -> HintsReport {
    let mut rep = HintsReport { checks: Vec::new(), statement: None, verdict: Verdict::Fail, identity_checked: false, tip: TipStatus::Unchecked,
                                caller_image: false, image_capped: false };
    let Some(id) = hex32(image_hex) else {
        rep.check(false, format!("the hints image id is 32 bytes of hex ({image_hex})"));
        return rep;
    };
    // the published hints image takes only its own key (Fable f2 #3: a published id never vouches for a caller's key)
    let published = is_published_hints(image_hex);
    if published && hex(&key.pin) != self::published().pin_hex {
        rep.check(false, format!("the hints image {image_hex} is the published one: only its own key (pin {}) is taken, not one pinned {}",
                                 self::published().pin_hex, hex(&key.pin)));
        return rep;
    }
    let journal = match engine_run(receipt, key, &id) {
        Ok(j) => {
            rep.check(true, format!("the engine proof verifies against the hints image {image_hex} under the pinned key {}", hex(&key.pin)));
            // the published image is never capped; any other is the caller's (review R3-4 M1), capped at DEMO unless the
            // call states the caller built it (29.11.2026)
            if published {
                rep.checks.push((true, swiftsync_verify::published_image_note("hints image", image_hex)));
            } else {
                rep.checks.push((true, swiftsync_verify::image_note("hints image", image_hex, ask.own_image)));
                rep.caller_image = !ask.own_image;
            }
            j
        }
        Err(e) => { rep.check(false, format!("the engine proof verifies against the hints image {image_hex}: {e}")); return rep; }
    };
    let z: HintsStatement = match swiftsync_verify::decode_journal(&journal) { // whole words first: a journal that is not panicked the decoder (Fable f2 notes)
        Ok(z) => z,
        Err(e) => { rep.check(false, format!("the journal is a hints statement ({e})")); return rep; }
    };
    rep.check(z.kind == libzync::hints::KIND_HINTS, "a hints statement (kind 'ZH' 1)");
    rep.check(z.format == libzync::hints::FORMAT_BIP || z.format == libzync::hints::FORMAT_CRATE, format!("a known hints format ({})", z.format));
    let format_ok = match ask.format {
        Some(f) => rep.check(z.format == f, format!("the file is in the format your node reads ({}, {}; the file is {}, {})",
                                                      format_name(f), f, format_name(z.format), z.format)),
        None => { rep.checks.push((true, format!("the file's format ({}, {}) was not compared with the one your node reads: at most DEMO",
                                                 format_name(z.format), z.format))); false }
    };
    let fs: [u8; 32] = Sha256::digest(file).into();
    rep.check(fs == z.hints_sha256 && file.len() as u64 == z.hints_len,
              format!("the file is the proven one (sha256 {}, {} bytes; proven {}, {} bytes)", hex(&fs), file.len(), hex(&z.hints_sha256), z.hints_len));
    // decoded only once it is the proven file (review H1): a hostile header can then not reach the decoder at all
    if fs == z.hints_sha256 && file.len() as u64 == z.hints_len {
        let dec = libzync::hints::decode_file(file, z.format);
        rep.check(dec.as_ref().is_some_and(|(h, l)| *h == z.height && l.iter().map(|x| x.len() as u64).sum::<u64>() == z.n_unspent),
                  format!("the file decodes (strictly) to blocks 1..{} and {} unspent indices", z.height, z.n_unspent));
    }
    if let Some(u) = undo {
        let us: [u8; 32] = Sha256::digest(u).into();
        rep.check(u.len() == 32 * z.height as usize && us == z.undo_sha256, format!("the undo-hash file is the proven one (sha256 {})", hex(&z.undo_sha256)));
    } else {
        // review R3-4 L3: say so, so an OK is not read as covering the undo hashes too
        rep.checks.push((true, format!("no undo-hash file given: the undo hashes (proven sha256 {}) were not checked", hex(&z.undo_sha256))));
    }
    rep.check(z.undo_from == 1 && z.lineage == [0u8; 32], "every block 1..H carries the undo commitment (one core image since genesis)");
    // the core statement, as for a core proof, on the network the CALLER's node runs (review R3-4 L1)
    let net = if z.profile & PROFILE_SIGNET != 0 { "signet" } else { "mainnet" };
    if !rep.check(net == ask.network, format!("the proof's core chain is {net}; your node is on {}", ask.network)) {
        return rep;
    }
    let core_hex = core_image_hex.trim().to_lowercase();
    // the call's own-image statement covers the core image too; cached, as the with_* helpers leak (#818)
    let img = core_image(net, &core_hex, ask.own_image);
    let img = match img {
        Ok(Some(i)) => i,
        Ok(None) => {
            rep.check(false, format!("the core image id is 64 hex digits ({core_image_hex})"));
            return rep;
        }
        Err(e) => {
            rep.check(false, e);
            return rep;
        }
    };
    judge_chain(&mut rep, &z, img, now, format_ok, expect, expect_tip);
    rep.statement = Some(z);
    rep
}

/// The chain half of the verdict, on a decoded statement `z` (public so that tests reach every verdict: no real proof is
/// past the minimum work): the trusted core image `img` (its id, profile and genesis anchor), the clock, then where the
/// proof sits in the caller's chain ([`place_and_judge`]). FAIL if any check failed; DEMO below Core's minimum work or
/// the checkpoint, or with the format not compared (`format_ok` false); otherwise CURRENT, BEHIND n, TIP UNCHECKED or
/// NOT ON YOUR CHAIN. ⚠ It sees only the journal: its verdict means nothing unless the proof verified first, as
/// [`verify_hints`] does. Last, the caller-image cap (29.11.2026): `img` not a published image and not the caller's own
/// build ([`Image::caps_verdict`]), or `rep.caller_image` already set (the hints image): CURRENT, BEHIND, TIP UNCHECKED
/// become DEMO; FAIL and NOT ON YOUR CHAIN stay.
#[allow(clippy::too_many_arguments)]
pub fn judge_chain(rep: &mut HintsReport, z: &HintsStatement, img: &Image, now: u64, format_ok: bool, expect: Option<&str>,
                   expect_tip: Option<&str>) {
    let net = img.network;
    rep.check(swiftsync_verify::words(&img.method_id()) == z.core_id, format!("rests on the trusted {net} core image {}", img.method_id_hex));
    if !img.is_published() {
        rep.checks.push((true, swiftsync_verify::image_note("core image", img.method_id_hex, img.own_build)));
    } else {
        rep.checks.push((true, swiftsync_verify::published_image_note("core image", img.method_id_hex)));
    }
    rep.caller_image |= img.caps_verdict();
    // the whole profile, as the core verifier compares it (review H5): network, scripts checked, coin log, trie, live hash
    rep.check(z.profile == img.profile, format!("core profile 0x{:x} == the image's 0x{:x} ({})", z.profile, img.profile, swiftsync_verify::describe_profile(z.profile)));
    rep.check(hex32(img.genesis_anchor_hex) == Some(z.anchor_id), format!("anchored at the {net} genesis"));
    rep.check(z.max_time as u64 <= now.saturating_add(MAX_FUTURE_BLOCK_TIME), "time-too-new: no core block more than 2 h ahead of this clock");
    // what the guest guarantees, checked here too rather than relied on (Fable f2 notes): the file's block H is on the
    // core chain to T, so H <= T, and at H = T it is T's block
    if rep.check(z.height <= z.core_height, format!("the file's block {} is at or below the core tip {}", z.height, z.core_height))
        && z.height == z.core_height {
        rep.check(z.block_hash == z.tip_hash, format!("the file's block {} is the core tip's block", z.height));
    }
    // the other checks' FAIL first: the tip line's `false` is NOT ON YOUR CHAIN, its own verdict. A core tip given is
    // ALWAYS judged, also when T = H (review 11-16: it was ignored then, so a wrong --expect-tip passed); when T = H the
    // expect for H is the tip claim if no tip is given
    let failed = rep.checks.iter().any(|(ok, _)| !ok);
    (rep.tip, rep.identity_checked) = place_and_judge(&mut rep.checks, "the file is for", z.height, &z.block_hash, z.core_height,
                                                      &z.tip_hash, expect, expect_tip);
    let enough = work_at_least(&z.cum_work, img.min_work_hex) && z.core_height >= img.checkpoint_height;
    rep.checks.push((true, (if enough { "the core chain reaches Core's minimum work and the checkpoint" } else { "the core chain is below Core's minimum work or the checkpoint" }).to_string()));
    let v = Verdict::judge(failed, !enough || !format_ok, &rep.tip);
    rep.verdict = v.cap_caller_image(rep.caller_image);
    rep.image_capped = rep.verdict != v;
    // PROVEN FROM GENESIS TO h (decided 01.12.2026): a DEMO whose only reason is the core chain from genesis below the
    // work or the checkpoint, on images not named by the caller
    rep.verdict = rep.verdict.or_genesis((!enough && format_ok && !rep.caller_image).then_some(z.core_height));
}

/// Where a statement about block H (`height`, `block_hash`) over a core chain to T (`core_height`, `tip_hash`) sits in
/// the caller's chain (engine/VERIFIER.md "Verdicts", 28.11.2026). `expect_at`: block H from the caller's chain
/// (PLACEMENT: `<H>:<hash>`, or `<H>:<hash>@<tip height>`); `expect_tip`: the caller's tip source for T, in
/// swiftsync_verify::TipClaim's grammar. Without `expect_tip`, when T = H, `expect_at` is the tip claim itself (so
/// `--expect H:hash@t` alone places block H and says your tip is t: CURRENT or BEHIND; a bare `--expect H:hash` places
/// block H but states no tip height: TIP UNCHECKED, decided 29.11.2026). Pushes the placement line (when it is a line of its own) and
/// the tip line, both AFTER the caller has taken its other checks' FAIL, and returns the tip's status and whether block
/// H was placed. Block H not in the caller's chain is NOT ON YOUR CHAIN; a tip placed (CURRENT, BEHIND) while block H
/// is not (T > H and no `expect_at`) is TIP UNCHECKED: where the proof sits in the caller's chain is one question, asked
/// of both blocks. A placement at another height, or a claim not in the grammar, is malformed (FAIL).
pub fn place_and_judge(checks: &mut Vec<(bool, String)>, what: &str, height: u32, block_hash: &[u8; 32], core_height: u32,
                       tip_hash: &[u8; 32], expect_at: Option<&str>, expect_tip: Option<&str>) -> (TipStatus, bool) {
    let shown = disp(block_hash);
    let at_is_tip = expect_tip.is_none() && core_height == height;
    let (mut malformed, mut not_on, mut placed) = (false, false, false);
    if let Some(e) = expect_at.filter(|_| !at_is_tip) {
        match TipClaim::parse(e) {
            Some(TipClaim::Tip { height: h, hash }) | Some(TipClaim::InChain { height: h, hash, .. }) if h == height => {
                placed = hash == shown;
                not_on = !placed;
                checks.push((placed, if placed { format!("block {h} is {hash} (your header chain): {what} block {height}") }
                    else { format!("NOT ON YOUR CHAIN: your block {h} is {hash}; {what} block {height} {shown}") }));
                // the placement's `@t` says where the caller's chain ends: used, not dropped (Fable f2 #9)
                if let (true, Some(TipClaim::InChain { tip: t, .. })) = (placed, TipClaim::parse(e)) {
                    (malformed, not_on) = judge_at_tip(checks, t, core_height, expect_tip);
                }
            }
            Some(TipClaim::Tip { height: h, .. }) | Some(TipClaim::InChain { height: h, .. }) => {
                malformed = true;
                checks.push((false, format!("--expect {e:?} is about block {h}; {what} block {height}: name block {height}")));
            }
            _ => {
                malformed = true;
                checks.push((false, format!("--expect {e:?}: want <height>:<64 hex digits>")));
            }
        }
    }
    // T = H: expect_at is block H's placement AND the tip claim. A bare block at another height places neither (it is
    // not block H, and names no tip height): malformed, as a placement at another height is when T > H (29.11.2026)
    if let (true, Some(e)) = (at_is_tip, expect_at) {
        if let Some(TipClaim::Tip { height: h, .. }) = TipClaim::parse(e).filter(|c| matches!(c, TipClaim::Tip { height: h, .. } if *h != height)) {
            malformed = true;
            checks.push((false, format!("--expect {e:?} is about block {h}; {what} block {height}: name block {height}")));
        }
    }
    let claim = expect_tip.or(if at_is_tip { expect_at } else { None });
    let (mut status, line) = judge_tip(core_height, tip_hash, claim);
    checks.push((line.0, format!("the core tip: {}", line.1)));
    // block H (= T) is placed by any claim that names it: also a bare H:hash, whose tip status is TIP UNCHECKED (it
    // states no tip height), so the placement is kept while the tip stays unplaced
    let names_tip = matches!(claim.and_then(TipClaim::parse), Some(TipClaim::Tip { height: h, hash }) if h == core_height && hash == disp(tip_hash));
    if at_is_tip && (matches!(status, TipStatus::Current | TipStatus::Behind(_)) || names_tip) {
        placed = true;
    }
    if malformed {
        status = TipStatus::Malformed;
    } else if not_on && status != TipStatus::Malformed {
        status = TipStatus::NotOnYourChain;
    } else if matches!(status, TipStatus::Current | TipStatus::Behind(_)) && !placed {
        checks.push((true, format!("TIP UNCHECKED: block {height} {shown} ({what}) was not compared with your chain: give --expect {height}:<your block {height}> (or --bitcoin-cli / --mempool)")));
        status = TipStatus::Unchecked;
    }
    (status, placed)
}

/// The `@t` of a placement `H:hash@t` when the core tip T is above H (Fable f2 #9): the caller's chain ends at block t.
/// t < T: the core tip is not in it (NOT ON YOUR CHAIN). t >= T: a height alone cannot place block T (TIP UNCHECKED
/// stays, and the line says what to give). A tip source that states another tip height than t: the two disagree
/// (malformed). Returns (malformed, not on your chain).
fn judge_at_tip(checks: &mut Vec<(bool, String)>, t: u32, core_height: u32, expect_tip: Option<&str>) -> (bool, bool) {
    let stated = match expect_tip.and_then(TipClaim::parse) {
        Some(TipClaim::InChain { tip, .. }) | Some(TipClaim::Ends { tip }) => Some(tip),
        _ => None,
    };
    if let Some(t2) = stated.filter(|t2| *t2 != t) {
        checks.push((false, format!("--expect says your tip is block {t}, --expect-tip says block {t2}: give one tip height")));
        return (true, false);
    }
    if t < core_height {
        checks.push((false, format!("NOT ON YOUR CHAIN: your chain ends at block {t} (the @{t} of --expect), below the core tip {core_height}")));
        return (false, true);
    }
    if expect_tip.is_none() {
        checks.push((true, format!("your tip height {t} (the @{t} of --expect) does not place the core tip {core_height} by itself: \
give --expect-tip {core_height}:<your block {core_height}>@{t}")));
    }
    (false, false)
}

fn engine_run(file: &[u8], key: &EngineKey, id: &[u8; 32]) -> Result<Journal, String> {
    if !swiftsync_verify::is_engine_proof(file) {
        return Err("not an engine proof file".into());
    }
    swiftsync_verify::engine_proof_journal(file, key, id)
}

/// `Image`'s `with_*` helpers leak a new `Image` per call, so a long-lived caller (a server, a page verifying many times)
/// would grow without bound (#818). One leaked `Image` per distinct request, cached, as `zapp_corecheck::image_for`.
pub(crate) const MAX_CACHED_IMAGES: usize = 64;
/// (network, core image id, own build) → the leaked Image.
type ImageCache = std::sync::Mutex<std::collections::HashMap<(String, String, bool), &'static Image>>;

/// The core image a call names: `core_hex` empty for the network's published core image, else that id; `own` the call's
/// statement that the caller built it. The published image itself leaks nothing (it is the built-in table's), so it is
/// never cached and never refused (#843: it counted against MAX_CACHED_IMAGES, and after that many distinct ids every
/// call was refused, the default included; utreexo's core_image exempts it the same way).
fn core_image(net: &str, core_hex: &str, own: bool) -> Result<Option<&'static Image>, String> {
    if core_hex.is_empty() && !own {
        return Ok(Image::by_network(net));
    }
    cached_image((net.to_string(), core_hex.to_string(), own), || {
        let i = Image::by_network(net).and_then(|i| if core_hex.is_empty() { Some(i) } else { i.with_method_id(core_hex) })?;
        Some(if own { i.as_own_build() } else { i })
    })
}

fn cached_image(key: (String, String, bool), make: impl FnOnce() -> Option<&'static Image>) -> Result<Option<&'static Image>, String> {
    use std::collections::HashMap;
    use std::sync::{Mutex, OnceLock};
    static CACHE: OnceLock<ImageCache> = OnceLock::new();
    let mut c = CACHE.get_or_init(|| Mutex::new(HashMap::new())).lock().unwrap_or_else(|e| e.into_inner());
    if let Some(i) = c.get(&key) {
        return Ok(Some(i));
    }
    if c.len() >= MAX_CACHED_IMAGES {
        return Err(format!("this process has already resolved {MAX_CACHED_IMAGES} distinct core images: refusing another \
                            (each is kept for the life of the process)"));
    }
    let Some(i) = make() else { return Ok(None) };
    c.insert(key, i);
    Ok(Some(i))
}

#[cfg(test)]
mod tests {
    use super::*;
    /// The embedded key is the published hints image's (its SHA-256 is the published pin), and the id is the record's.
    #[test]
    fn the_built_in_key_is_the_published_one() {
        let k = published_key().expect("keys/hints.vk is the published hints image's key");
        assert_eq!(hex(&k.pin), published().pin_hex);
        assert!(is_published_hints(published().id_hex) && is_published_hints(&published().id_hex.to_uppercase()));
        assert!(!is_published_hints(&"ab".repeat(32)));
    }

    /// The genesis anchors the hints guest pins are the core's table (review H2, H4).
    #[test]
    fn the_guests_genesis_anchors_are_the_cores() {
        let g = include_str!("../../../prover/zyncapps/methods/hints/src/main.rs");
        for net in ["mainnet", "signet"] {
            let a = Image::by_network(net).unwrap().genesis_anchor_hex;
            let c = if net == "mainnet" { "MAINNET_ANCHOR" } else { "SIGNET_ANCHOR" };
            assert!(g.contains(&format!("const {c}: [u8; 32] = hex32(\"{a}\");")), "the hints guest's {c} is not the {net} genesis anchor");
        }
    }
}

#[cfg(test)]
mod image_cache_tests {
    /// #818: the same (network, core image, own) resolves to one Image, not a fresh leak per call.
    #[test]
    fn core_image_is_cached() {
        let id = "cd".repeat(32);
        let mk = |own: bool| super::cached_image(("mainnet".into(), id.clone(), own), || {
            let i = swiftsync_verify::Image::by_network("mainnet")?.with_method_id(&id)?;
            Some(if own { i.as_own_build() } else { i })
        }).unwrap().unwrap();
        assert!(std::ptr::eq(mk(false), mk(false)));
        assert!(std::ptr::eq(mk(true), mk(true)));
        assert!(!std::ptr::eq(mk(false), mk(true)));
    }

    /// #843: once the cache is full of distinct ids, a new id is refused but the network's published core image (no id
    /// named) still resolves, to the built-in one. The cache is the process's, shared with core_image_is_cached: that
    /// test's two keys are cached here first, so it only ever hits, whichever test runs first.
    #[test]
    fn the_default_core_image_is_never_refused() {
        let id = "cd".repeat(32);
        for own in [false, true] {
            super::core_image("mainnet", &id, own).unwrap().unwrap();
        }
        let mut k = 0u32;
        while super::core_image("mainnet", &format!("{k:064x}"), false).is_ok() {
            k += 1;
            assert!(k <= super::MAX_CACHED_IMAGES as u32, "the cache never filled");
        }
        assert!(super::core_image("mainnet", &format!("{:064x}", u32::MAX), false).is_err(), "a new id is refused when full");
        for net in ["mainnet", "signet"] {
            let i = super::core_image(net, "", false).expect("the default is not refused").unwrap();
            assert!(std::ptr::eq(i, swiftsync_verify::Image::by_network(net).unwrap()));
        }
    }
}
