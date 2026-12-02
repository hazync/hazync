//! The utreexo zyncAPP's TIP statements (docs/libzync/UTREEXO_ZAPP.md §10): what a Floresta node checks before it
//! starts from the newest proven roots, a few blocks below the tip.
//!
//! A tip receipt proves: starting from a BASE (the utreexo image's walk from genesis to block `base_height`, which
//! rested on core image `base_core_id`), `steps` steps of the TIP image applied every block up to `height` to Floresta's
//! accumulator with rustreexo's `Stump::modify`, and block `height` (hash `block_hash`) lies on the chain that this
//! step's core receipt `core_id` proved valid from genesis to `core_height`. Every earlier step and the base are
//! assumptions of the newest receipt, so its verification covers them. What the guests could not know (which images to
//! trust, the anchor, minimum work, the clock, that block `height` is the node's own) is checked here.
use crate::{image_source, network_bits, place_and_judge, UtreexoReport, UtreexoStatement, IMAGE_BUILTIN_UNPINNED, IMAGE_CALLER,
            UTREEXO_IMAGE_LABEL};
use serde::{Deserialize, Serialize};
use swiftsync_verify::{hex, hex32, work_at_least, EngineKey, Image, TipStatus, Verdict, MAX_FUTURE_BLOCK_TIME};

/// The tip statement's kind word ('ZU', version 2; version 1 is the base).
pub const KIND_UTREEXO_TIP: u32 = 0x5A55_0002;

/// The utreexo TIP image id this checker trusts by default: the PUBLISHED image (reproduce/engine-release.tsv, the Stage 4
/// freeze, 01.12.2026; swiftsync_verify::ZAPP_IMAGES "utreexo-tip"), its key built in (crate::UTREEXO_TIP_VK).
/// (5ef26dfe was the RISC Zero image; v0.27.1 checks it.)
pub const UTREEXO_TIP_IMAGE_ID: &str = "15b04231f3691f4258f6def4fc8f6492e75b191223784ae5b70aaff7192b92b3";
/// Whether [`UTREEXO_TIP_IMAGE_ID`] is a reproducible build the release publishes: it is, so a proof under it is never capped.
pub const UTREEXO_TIP_IMAGE_PINNED: bool = true;

/// The tip guest's statement, field for field and in order (the guests' word encoding, hazync-journal).
#[derive(Serialize, Deserialize, Clone, Debug, Default)]
pub struct TipStatement {
    pub kind: u32,
    pub self_id: [u32; 8],
    pub base_id: [u32; 8],
    pub network: u32,
    pub base_height: u32,
    pub base_core_id: [u32; 8],
    pub steps: u32,
    pub from: u32,
    pub height: u32,
    pub block_hash: [u8; 32],
    pub leaves: u64,
    pub roots: Vec<[u8; 32]>,
    pub core_id: [u32; 8],
    pub lineage: [u8; 32],
    pub anchor_id: [u8; 32],
    pub core_height: u32,
    pub tip_hash: [u8; 32],
    pub cum_work: [u8; 32],
    pub max_time: u32,
    pub profile: u32,
}

impl TipStatement {
    /// The proven value in the base statement's shape (the fields Floresta's `AssumeUtreexoValue` has, and the core
    /// tip), for the printing helpers [`UtreexoStatement::roots_hex`] and [`UtreexoStatement::floresta_rust`].
    /// `runs` = steps; `n_live` is not known in tip mode (0).
    pub fn as_value(&self) -> UtreexoStatement {
        UtreexoStatement { kind: self.kind, self_id: self.self_id, network: self.network, height: self.height, to: self.height,
                           runs: self.steps, done: 1, block_hash: self.block_hash, leaves: self.leaves, roots: self.roots.clone(),
                           core_id: self.core_id, lineage: self.lineage, anchor_id: self.anchor_id, core_height: self.core_height,
                           tip_hash: self.tip_hash, cum_work: self.cum_work, max_time: self.max_time, profile: self.profile,
                           ..Default::default() }
    }
}

/// [`IMAGE_BUILTIN_UNPINNED`], `builtin-pinned` or [`IMAGE_CALLER`] for a tip image id.
pub fn tip_image_source(id: &[u8; 32]) -> &'static str {
    match (hex32(UTREEXO_TIP_IMAGE_ID).as_ref() == Some(id), UTREEXO_TIP_IMAGE_PINNED) {
        (true, false) => IMAGE_BUILTIN_UNPINNED,
        (true, true) => crate::IMAGE_BUILTIN_PINNED,
        (false, _) => IMAGE_CALLER,
    }
}

/// The kind word of a proof file's journal (unverified: only to pick which statement to check it as), by the engine
/// file's framing alone (no decoder runs). None for anything that is not an engine proof file.
pub fn journal_kind(receipt: &[u8]) -> Option<u32> {
    let j = swiftsync_verify::proof_journal(receipt).ok()?;
    j.bytes.get(..4).map(|b| u32::from_le_bytes(b.try_into().unwrap()))
}

pub struct TipReport {
    /// checks, verdict, identity, network and the TIP image's source; `statement` = [`TipStatement::as_value`]
    pub report: UtreexoReport,
    pub tip: Option<TipStatement>,
}

/// Verifies a tip proof for the network the CALLER names: an ENGINE proof file of the tip image `tip_image_hex` under
/// its pinned `key`; `base_image_hex`: the base utreexo image; the rest as [`crate::verify_utreexo_on`]. A FAIL report
/// carries no statement.
/// Caller-named images cap the verdict at DEMO unless the call states the caller built them: [`verify_utreexo_tip_on_own`].
#[allow(clippy::too_many_arguments)]
pub fn verify_utreexo_tip_on(network: &str, receipt: &[u8], tip_image_hex: &str, key: &EngineKey, base_image_hex: &str,
                             core_image_hex: &str, now: u64, expect_at: Option<&str>, expect_tip: Option<&str>) -> TipReport {
    verify_utreexo_tip_on_own(network, receipt, tip_image_hex, key, base_image_hex, core_image_hex, now, expect_at, expect_tip, false)
}

/// [`verify_utreexo_tip_on`], with `own`: the caller built the images it names (tip, base and core) itself (one
/// statement for all three, carried as the core image's own-build flag; decided 29.11.2026).
#[allow(clippy::too_many_arguments)]
pub fn verify_utreexo_tip_on_own(network: &str, receipt: &[u8], tip_image_hex: &str, key: &EngineKey, base_image_hex: &str,
                                 core_image_hex: &str, now: u64, expect_at: Option<&str>, expect_tip: Option<&str>, own: bool) -> TipReport {
    let mut rep = UtreexoReport { checks: Vec::new(), statement: None, verdict: Verdict::Fail, identity_checked: false, tip: TipStatus::Unchecked,
                                  network: network.to_string(), image_source: hex32(tip_image_hex).as_ref().map(tip_image_source), image_capped: false };
    let fail = |rep: UtreexoReport| TipReport { report: rep, tip: None };
    let img = match crate::core_image(network, core_image_hex) {
        Ok(i) => i,
        Err(e) => { rep_check(&mut rep, false, e); return fail(rep); }
    };
    let img = if own { img.as_own_build() } else { img };
    // no base image named: the published utreexo image's
    let base_image_hex = if base_image_hex.trim().is_empty() { crate::UTREEXO_IMAGE_ID } else { base_image_hex };
    let (Some(id), Some(base)) = (hex32(tip_image_hex), hex32(base_image_hex)) else {
        rep_check(&mut rep, false, format!("the tip and base image ids are 32 bytes of hex ({tip_image_hex}, {base_image_hex})"));
        return fail(rep);
    };
    if let Err(e) = crate::published_id_takes_own_key(tip_image_hex, key) {
        rep_check(&mut rep, false, e);
        return fail(rep);
    }
    let Some(journal) = crate::proven_journal(&mut rep.checks, receipt, &id, &format!("the utreexo tip image {tip_image_hex}"), key) else {
        return fail(rep);
    };
    let z: TipStatement = match swiftsync_verify::decode_journal(&journal) { // whole words first (Fable f2 notes)
        Ok(z) => z,
        Err(e) => { rep_check(&mut rep, false, format!("the journal is a utreexo tip statement ({e})")); return fail(rep); }
    };
    let receipt_ok = rep.checks.iter().all(|c| c.0);
    let mut s = judge_tip_statement(z, &id, &base, img, now, expect_at, expect_tip);
    s.report.checks.splice(0..0, rep.checks);
    if !receipt_ok {
        s.report.verdict = Verdict::Fail;
    }
    if s.report.verdict == Verdict::Fail {
        s.report.statement = None;
        s.report.identity_checked = false;
        s.tip = None;
    }
    s
}

fn rep_check(rep: &mut UtreexoReport, ok: bool, what: impl Into<String>) -> bool {
    rep.checks.push((ok, what.into()));
    ok
}

/// The verdict on a decoded tip statement (a pure function of it; its verdict means nothing unless the receipt verified
/// under `id` first, as [`verify_utreexo_tip_on`] does). FAIL if any check fails; DEMO below minimum work or the
/// checkpoint, or under the unpinned built-in tip or base image; otherwise the tip's verdict ([`place_and_judge`]:
/// CURRENT, BEHIND n, TIP UNCHECKED or NOT ON YOUR CHAIN). Last, the caller-image cap (29.11.2026): any of the tip, base
/// or core images named by the caller and not published, unless `img.own_build` (the call's one own-image statement),
/// caps CURRENT, BEHIND and TIP UNCHECKED at DEMO; FAIL and NOT ON YOUR CHAIN stay.
pub fn judge_tip_statement(z: TipStatement, id: &[u8; 32], base: &[u8; 32], img: &Image, now: u64, expect_at: Option<&str>,
                           expect_tip: Option<&str>) -> TipReport {
    let net = img.network;
    let mut rep = UtreexoReport { checks: Vec::new(), statement: None, verdict: Verdict::Fail, identity_checked: false, tip: TipStatus::Unchecked,
                                  network: net.to_string(), image_source: Some(tip_image_source(id)), image_capped: false };
    let core_words = swiftsync_verify::words(&img.method_id());
    rep_check(&mut rep, z.kind == KIND_UTREEXO_TIP, "a utreexo tip statement (kind 'ZU' 2)");
    // every earlier step was verified inside the zkVM under the self_id this statement commits: it must be this image
    rep_check(&mut rep, z.self_id == swiftsync_verify::words(id), "every step of the chain is this tip image (self_id)");
    rep_check(&mut rep, z.base_id == swiftsync_verify::words(base),
              format!("the chain starts from a walk of the trusted base image {}", hex(base)));
    rep_check(&mut rep, z.steps >= 1 && z.from < z.height && z.base_height <= z.from, format!("{} steps from the base at {} (the last from {} to {})", z.steps, z.base_height, z.from, z.height));
    rep_check(&mut rep, z.roots.len() as u32 == z.leaves.count_ones(), format!("{} roots for {} leaves (one per set bit)", z.roots.len(), z.leaves));
    match network_bits(net) {
        Some(b) => rep_check(&mut rep, z.network == b, format!("the proof is for {net}, the network asked for (its network word {}, {net}'s {b})", z.network)),
        None => rep_check(&mut rep, false, format!("the network is mainnet or signet ({net:?})")),
    };
    // the base's coin-state claims were bound by ITS core receipt: that image must be trusted too
    rep_check(&mut rep, z.base_core_id == core_words, format!("the base rested on the trusted {net} core image {}", img.method_id_hex));
    rep_check(&mut rep, z.core_id == core_words, format!("this step rests on the trusted {net} core image {}", img.method_id_hex));
    if !img.is_published() {
        rep.checks.push((true, swiftsync_verify::image_note("core image", img.method_id_hex, img.own_build)));
    } else {
        rep.checks.push((true, swiftsync_verify::published_image_note("core image", img.method_id_hex)));
    }
    // the core verifier's lineage rule: a step needs no undo commitment, so a handover lineage of the image is fine
    rep_check(&mut rep, z.lineage == [0u8; 32] || z.lineage == swiftsync_verify::lineage_of(img.lineage), "the core lineage is zero or the core image's own");
    rep_check(&mut rep, z.profile == img.profile, format!("core profile 0x{:x} == the {net} image's 0x{:x} ({})", z.profile, img.profile, swiftsync_verify::describe_profile(z.profile)));
    rep_check(&mut rep, hex32(img.genesis_anchor_hex) == Some(z.anchor_id), format!("anchored at the {net} genesis"));
    rep_check(&mut rep, z.max_time as u64 <= now.saturating_add(MAX_FUTURE_BLOCK_TIME), "time-too-new: no core block more than 2 h ahead of this clock");
    // the other checks' FAIL first: the tip line's `false` is NOT ON YOUR CHAIN, its own verdict
    let failed = rep.checks.iter().any(|(ok, _)| !ok);
    (rep.tip, rep.identity_checked) = place_and_judge(&mut rep.checks, "the roots are for", z.height, &z.block_hash, z.core_height,
                                                      &z.tip_hash, expect_at, expect_tip);
    let enough = work_at_least(&z.cum_work, img.min_work_hex) && z.core_height >= img.checkpoint_height;
    rep.checks.push((true, (if enough { "the core chain reaches Core's minimum work and the checkpoint" } else { "the core chain is below Core's minimum work or the checkpoint" }).to_string()));
    let (src, bsrc) = (tip_image_source(id), image_source(base));
    if src == IMAGE_BUILTIN_UNPINNED {
        rep.checks.push((true, format!("the tip image {} is the built-in one ({UTREEXO_IMAGE_LABEL}): at most DEMO", hex(id))));
    } else if src == crate::IMAGE_BUILTIN_PINNED {
        rep.checks.push((true, swiftsync_verify::published_image_note("utreexo-tip image", &hex(id))));
    } else if src == IMAGE_CALLER {
        rep.checks.push((true, swiftsync_verify::image_note("tip image", &hex(id), img.own_build)));
    }
    if bsrc == IMAGE_BUILTIN_UNPINNED {
        rep.checks.push((true, format!("the base image {} is the built-in one ({UTREEXO_IMAGE_LABEL}): at most DEMO", hex(base))));
    } else if bsrc == crate::IMAGE_BUILTIN_PINNED {
        rep.checks.push((true, swiftsync_verify::published_image_note("utreexo image (the base)", &hex(base))));
    } else if bsrc == IMAGE_CALLER {
        rep.checks.push((true, swiftsync_verify::image_note("base image", &hex(base), img.own_build)));
    }
    let pinned = src != IMAGE_BUILTIN_UNPINNED && bsrc != IMAGE_BUILTIN_UNPINNED;
    // the caller-image cap last (NOT ON YOUR CHAIN stays; an unpinned built-in image is a DEMO of its own, as before)
    let caller = img.caps_verdict() || ((src == IMAGE_CALLER || bsrc == IMAGE_CALLER) && !img.own_build);
    let v = Verdict::judge(failed, !enough || !pinned, &rep.tip);
    rep.verdict = v.cap_caller_image(caller);
    rep.image_capped = rep.verdict != v;
    // PROVEN FROM GENESIS TO h (decided 01.12.2026): a DEMO whose only reason is the core chain from genesis below the
    // work or the checkpoint, on images not named by the caller
    rep.verdict = rep.verdict.or_genesis((!enough && pinned && !caller).then_some(z.core_height));
    rep.statement = Some(z.as_value());
    TipReport { report: rep, tip: Some(z) }
}
