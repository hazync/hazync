//! The zero-confirmation zyncAPP's check (`zapp_zeroconf`): a proof that transaction T is valid for the block after a
//! proven tip, and that every coin it spends is unspent at that tip (prover/zyncapps/methods/zeroconf, the guest;
//! engine/zapps/zeroconf, its fixture and refusal cases). A merchant learns it before T confirms.
//!
//! [`verify_zeroconf`] checks the zAPP's ENGINE (OpenVM) proof under the zeroconf image's pinned key, then the
//! statement: that it is about the caller's T, and that it rests on a core chain the caller trusts. That is the core
//! verifier's policy (trusted core image and profile, lineage, genesis anchor, time-too-new, minimum work), plus the whole profile (as the hints zAPP, review
//! H5). Engine proofs only: this module is new with the engine (engine/VERIFIER.md).
//!
//! What CURRENT means (engine/VERIFIER.md "Verdicts"): T is CONSENSUS-valid for the block after the proven tip (Core's
//! transaction rules, scripts, coins unspent at that tip, and within one block's limits: its weight leaves room for a
//! header and a coinbase, its sigop cost within the block's), and that tip is the CURRENT tip of the caller's source
//! (`expect_tip`). It is NOT relay policy (standardness, minimum fee, dust, RBF: a T can be consensus-valid and still not
//! propagate), and NOT final: a conflicting transaction can still confirm first. BEHIND n: the proven tip is in the
//! caller's chain n blocks below its tip; T was valid for the block after the proven tip, and the n blocks since are
//! not covered: one of them may already spend T's coins (T then conflicts with a confirmed transaction). Not an answer
//! for the next block. TIP UNCHECKED: no source placed the tip; NOT ON YOUR CHAIN: the proven tip is not in the
//! caller's chain, so the coins' state there says nothing about the caller's. Nothing about a T whose inputs
//! come from unconfirmed parents (the guest refuses such a T).

use serde::{Deserialize, Serialize};
use swiftsync_verify::{anchor_id, hex, hex32, judge_tip, lineage_of, work_at_least, words, ChainState, EngineKey, Image,
                       TipStatus, Verdict, MAX_FUTURE_BLOCK_TIME};

/// The published zeroconf image's key file, built in (keys/zeroconf.vk; reproduce/engine-release.tsv, the Stage 4
/// freeze, 01.12.2026; the unit test `published_key_is_the_record` checks it against the record's pin). The zeroconf
/// guest is one image on every network (the network is the core statement's profile), so its one record serves all.
pub const PUBLISHED_VK: &[u8] = include_bytes!("../keys/zeroconf.vk");

/// The published zeroconf image's record (swiftsync_verify::ZAPP_IMAGES).
pub fn published() -> &'static swiftsync_verify::ZappImage {
    swiftsync_verify::ZappImage::by_name("zeroconf", "mainnet").expect("the zeroconf image is published")
}

/// The published zeroconf image's key, pinned to its record: the default when a caller names no image or key.
pub fn published_key() -> EngineKey<'static> {
    EngineKey { bytes: PUBLISHED_VK, pin: hex32(published().pin_hex).expect("a 64-hex pin") }
}

/// The statement's kind word, as the guest commits it (prover/zyncapps/methods/zeroconf: KIND_ZYNC_ZEROCONF): 'Z' 'Z'
/// 1. Its own since 27.11.2026; before, the coin zAPP's 0x5A43_0002, so only the image id told the two apart.
pub const KIND_ZEROCONF: u32 = 0x5A5A_0001;

/// The guest's committed statement, field for field and in order: the guests' word encoding (hazync-journal) of exactly
/// this struct.
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct ZeroconfStatement {
    pub kind: u32,
    pub core_id: [u32; 8],
    pub lineage: [u8; 32],
    pub anchor_id: [u8; 32],
    pub tip_height: u32,
    /// internal byte order
    pub tip_hash: [u8; 32],
    pub cum_work: [u8; 32],
    pub max_time: u32,
    pub profile: u32,
    /// internal byte order
    pub txid: [u8; 32],
    pub wtxid: [u8; 32],
    pub fee: i64,
    pub weight: i64,
    pub sigops: i64,
}

impl ZeroconfStatement {
    pub fn txid_hex(&self) -> String {
        disp(&self.txid)
    }
    pub fn wtxid_hex(&self) -> String {
        disp(&self.wtxid)
    }
    pub fn tip_hex(&self) -> String {
        disp(&self.tip_hash)
    }
}

/// Every check with its result, the verdict, and (unless FAIL) the statement.
#[derive(Debug)]
pub struct ZeroconfReport {
    pub checks: Vec<(bool, String)>,
    pub verdict: Verdict,
    pub statement: Option<ZeroconfStatement>,
    /// what the caller's source said about the proven tip (`expect_tip`: swiftsync_verify::TipClaim's grammar)
    pub tip: TipStatus,
    /// An image named on this call (the zeroconf image or the core image) is not a published one (the published ones
    /// are built in since the Stage 4 freeze), and the call did not state the caller built it: the verdict is capped at
    /// DEMO (29.11.2026).
    pub caller_image: bool,
    /// The verdict is DEMO ONLY because of that cap (uncapped it would be CURRENT, BEHIND or TIP UNCHECKED).
    pub image_capped: bool,
}

impl ZeroconfReport {
    fn check(&mut self, ok: bool, what: impl Into<String>) -> bool {
        self.checks.push((ok, what.into()));
        ok
    }
}

/// A hash in display order (as explorers and `getblockhash` print it), from internal byte order.
fn disp(b: &[u8; 32]) -> String {
    b.iter().rev().map(|x| format!("{x:02x}")).collect()
}

/// Verifies a zeroconf proof file. `image_hex`: the zeroconf image id, and `key` its verifying key (pinned: the key,
/// not the image id, authenticates an engine proof); `core`: the core image the caller trusts (its id, profile,
/// network, genesis anchor, minimum work; an engine build, node format 2); `anchor`: a trusted state the core chain
/// was proved from instead of genesis (the verdict is then at best DEMO); `now`: the caller's clock; `txid`: the
/// transaction the caller asks about, as explorers print it; `expect_tip`: the tip source from the caller's own header
/// chain, in swiftsync_verify::TipClaim's grammar ("<h>:<hash>@<tip>", "@<tip>", or a bare "<h>:<hash>": a
/// block of the caller's chain, not its tip height, at most TIP UNCHECKED). With
/// genesis as the anchor and the core chain at Core's minimum work and the image's checkpoint, the verdict is the tip's:
/// CURRENT, BEHIND n, TIP UNCHECKED (no source, or a bare claim) or NOT ON YOUR CHAIN; otherwise DEMO. A FAIL report carries no statement.
///
/// Caller-named images (decided 29.11.2026): an image that is not a published one (the published zeroconf and core images
/// are built in since the Stage 4 freeze, 01.12.2026: [`published`]) caps the verdict at DEMO (CURRENT, BEHIND, TIP
/// UNCHECKED; FAIL and NOT ON YOUR CHAIN stay) unless the call states the caller built them: ONE statement for both, the
/// core image's own-build flag (zapp_corecheck::image_for_own, Image::as_own_build; the CLI's `--own-image`, the WASM
/// frame's own-image chunk).
#[allow(clippy::too_many_arguments)]
pub fn verify_zeroconf(file: &[u8], image_hex: &str, key: &EngineKey, core: &Image, anchor: Option<&ChainState>, now: u64,
                       txid: &str, expect_tip: Option<&str>) -> ZeroconfReport {
    verify_zeroconf_asked(file, image_hex, key, core, anchor, now, Asked { txid, wtxid: None }, expect_tip)
}

/// [`verify_zeroconf`] with the wtxid of the caller's bytes too (`asked.wtxid`).
#[allow(clippy::too_many_arguments)]
pub fn verify_zeroconf_asked(file: &[u8], image_hex: &str, key: &EngineKey, core: &Image, anchor: Option<&ChainState>,
                             now: u64, asked: Asked, expect_tip: Option<&str>) -> ZeroconfReport {
    let mut rep = ZeroconfReport { checks: Vec::new(), verdict: Verdict::Fail, statement: None, tip: TipStatus::Unchecked,
                                   caller_image: false, image_capped: false };
    let Some(id) = hex32(image_hex) else {
        rep.check(false, format!("the zeroconf image id is 32 bytes of hex ({image_hex})"));
        return rep;
    };
    // the trusted core image must name an image (review R1-6 #4): a network record with none is no image to rest on
    if !rep.check(core.has_image(), format!("the trusted {} core image record names an image", core.network)) {
        return rep;
    }
    // the published zeroconf image carries its own key: a key under another pin is refused, as for a published core
    // record (Fable f2 #3); a caller-named id takes the caller's pinned key
    let is_published = swiftsync_verify::ZappImage::is_published_id(image_hex);
    if is_published && hex(&key.pin) != published().pin_hex {
        rep.check(false, format!("the zeroconf image {image_hex} is the published one, with its own verifying key (pin {}): \
                                  a key with another pin ({}) is refused; give that pin, or no key", published().pin_hex, hex(&key.pin)));
        return rep;
    }
    let journal = match engine_run(file, key, &id) {
        Ok(j) => {
            rep.check(true, format!("the engine proof verifies against the zeroconf image {image_hex} under the pinned key {}", hex(&key.pin)));
            // where the id came from (review R3-4 M1): the published image (built in since the Stage 4 freeze) is never
            // capped; a caller-named one is, unless the call states the caller built its images (the core image's flag
            // covers this one too). The core image caps on its own (check_statement).
            if is_published {
                rep.checks.push((true, swiftsync_verify::published_image_note("zeroconf image", image_hex)));
            } else {
                rep.checks.push((true, swiftsync_verify::image_note("zeroconf image", image_hex, core.own_build)));
                rep.caller_image = !core.own_build;
            }
            j
        }
        Err(e) => {
            rep.check(false, format!("the engine proof verifies against the zeroconf image {image_hex}: {e}"));
            return rep;
        }
    };
    // through decode_journal: its whole-words check first (review R1-6 #3; unreachable after the proof, but cheap)
    let z: ZeroconfStatement = match swiftsync_verify::decode_journal(&journal) {
        Ok(z) => z,
        Err(e) => {
            rep.check(false, format!("the journal is a zeroconf statement ({e})"));
            return rep;
        }
    };
    rep.check(journal.bytes.len() == 4 * 210, format!("the journal is exactly one statement ({} bytes, 840 expected)", journal.bytes.len()));
    check_statement(rep, z, core, anchor, now, asked, expect_tip)
}

/// Core's consensus limits for one block (consensus/consensus.h): a transaction above either can never be included,
/// so it is never "valid for the next block" (review R2-6 #1: the guest commits T's weight and sigop cost, Core's
/// GetTransactionWeight and GetTransactionSigOpCost, which only the BLOCK rules bound). The weight bound on T is the
/// block's less what every block needs besides T ([`min_block_overhead_weight`], review R4-3 L-1).
pub const MAX_BLOCK_WEIGHT: i64 = 4_000_000;

/// The least weight a block holding T needs besides T (review R4-3 L-1, 28.11.2026), in weight units (WU: 4 per
/// non-witness byte, 1 per witness byte), for block height `height` (the proven tip + 1) and whether T carries a
/// witness (its wtxid is not its txid). Every term is a minimum Core's block rules allow, so T at
/// `MAX_BLOCK_WEIGHT - min_block_overhead_weight(..)` can still be mined and T one WU above it never can:
///
/// - the header: 80 bytes = 320 WU;
/// - the transaction count: 2 (coinbase and T), a 1-byte CompactSize = 4 WU;
/// - a minimal coinbase, no witness: version 4 + input count 1 + the null prevout 36 + scriptSig length 1 + scriptSig
///   + sequence 4 + output count 1 + one output (value 8 + scriptPubKey length 1 + an empty scriptPubKey 0) + locktime 4
///   = 60 bytes + the scriptSig. The scriptSig starts with BIP34's height push (`CScript() << height`: OP_1..OP_16 for
///   1..16, one byte; else a push of the minimal CScriptNum, 1 + its length) and is at least 2 bytes (Core's
///   bad-cb-length, 2..100): max(2, the push). At heights 17..127 the push is 2 bytes, so the scriptSig 2, the coinbase
///   62 bytes = 248 WU, and the block's overhead 572 WU; at 970,001 (a 3-byte number) 64 bytes = 256 WU, overhead 580.
/// - T with a witness: the block must commit to the witnesses (BIP141), so the coinbase also carries the commitment
///   output (value 8 + length 1 + OP_RETURN 0x24 0xaa21a9ed and 32 bytes = 38: 47 bytes, which can be its only output, in
///   place of the 9-byte one: +38 bytes = +152 WU) and the 32-byte reserved value as its witness (the marker and flag 2
///   + one stack item: count 1 + length 1 + 32 = 36 witness bytes = 36 WU): +188 WU, the larger overhead, 760 WU at
///   heights 17..127 and 768 at 970,001.
pub fn min_block_overhead_weight(height: u32, witness: bool) -> i64 {
    let push = match height {
        1..=16 => 1,
        h => 1 + script_num_len(h as i64),
    };
    let coinbase = 60 + push.max(2);
    let base = 80 + 1 + coinbase + if witness { 38 } else { 0 };
    4 * base + if witness { 36 } else { 0 }
}

/// The length of `n` as a minimal CScriptNum (little-endian magnitude, a sign byte when the top bit is set), n >= 0.
fn script_num_len(n: i64) -> i64 {
    let (mut m, mut len, mut last) = (n, 0, 0);
    while m > 0 {
        last = m & 0xff;
        m >>= 8;
        len += 1;
    }
    len + i64::from(last & 0x80 != 0)
}
pub const MAX_BLOCK_SIGOPS_COST: i64 = 80_000;
/// Core's relay policy limits (policy/policy.h), reported, not enforced: a T above them is valid but will not relay.
pub const MAX_STANDARD_TX_WEIGHT: i64 = 400_000;
pub const MAX_STANDARD_TX_SIGOPS_COST: i64 = 16_000;

/// What the caller asks about: the txid, as explorers print it, and optionally the wtxid of the bytes the caller holds
/// (review R2-6 #3: the txid alone fixes T but not its witness).
#[derive(Clone, Copy, Debug)]
pub struct Asked<'a> {
    pub txid: &'a str,
    pub wtxid: Option<&'a str>,
}

/// The statement's own checks, on a statement whose proof `rep` already holds the checks of: the kind, the caller's
/// T, T's weight and sigop cost against one block's limits, and the core chain it rests on (the core verifier's
/// policy). Public so the policy can be tested on a statement without a proof.
#[allow(clippy::too_many_arguments)]
pub fn check_statement(mut rep: ZeroconfReport, z: ZeroconfStatement, core: &Image, anchor: Option<&ChainState>, now: u64,
                       asked: Asked, expect_tip: Option<&str>) -> ZeroconfReport {
    rep.check(z.kind == KIND_ZEROCONF, format!("a zeroconf statement (kind {:#x})", z.kind));
    // the caller's question: THIS transaction
    let want = asked.txid.trim().to_lowercase();
    rep.check(z.txid_hex() == want, format!("the proven transaction is {} (you asked about {want})", z.txid_hex()));
    if let Some(w) = asked.wtxid {
        let w = w.trim().to_lowercase();
        rep.check(z.wtxid_hex() == w, format!("the proven transaction's wtxid is {} (your bytes' wtxid {w})", z.wtxid_hex()));
    }
    // T has a witness when its wtxid is not its txid; the block after the proven tip is at tip_height + 1
    let witness = z.wtxid != z.txid;
    let room = MAX_BLOCK_WEIGHT - min_block_overhead_weight(z.tip_height.saturating_add(1), witness);
    rep.check((0..=room).contains(&z.weight),
              format!("T's weight {} fits one block beside its header and a coinbase (<= {room}: Core's MAX_BLOCK_WEIGHT {MAX_BLOCK_WEIGHT} less {} WU{})",
                      z.weight, MAX_BLOCK_WEIGHT - room, if witness { ", with the witness commitment" } else { "" }));
    rep.check((0..=MAX_BLOCK_SIGOPS_COST).contains(&z.sigops),
              format!("T's sigop cost {} fits one block (Core's MAX_BLOCK_SIGOPS_COST {MAX_BLOCK_SIGOPS_COST})", z.sigops));
    let standard = z.weight <= MAX_STANDARD_TX_WEIGHT && z.sigops <= MAX_STANDARD_TX_SIGOPS_COST;
    rep.checks.push((true, if standard {
        format!("within Core's relay limits for size and sigops (weight <= {MAX_STANDARD_TX_WEIGHT}, sigop cost <= {MAX_STANDARD_TX_SIGOPS_COST}); relay policy is not otherwise checked")
    } else {
        format!("ABOVE Core's relay limits (weight <= {MAX_STANDARD_TX_WEIGHT}, sigop cost <= {MAX_STANDARD_TX_SIGOPS_COST}): consensus-valid, but nodes will not relay it")
    }));
    // the core chain it rests on: the core verifier's policy
    let net = core.network;
    rep.check(words(&core.method_id()) == z.core_id, format!("rests on the trusted {net} core image {}", core.method_id_hex));
    if !core.is_published() {
        rep.checks.push((true, swiftsync_verify::image_note("core image", core.method_id_hex, core.own_build)));
    }
    rep.caller_image |= core.caps_verdict();
    rep.check(z.profile == core.profile, format!("core profile 0x{:x} == the image's 0x{:x} ({})", z.profile, core.profile,
                                                 swiftsync_verify::describe_profile(z.profile)));
    rep.check(z.lineage == [0u8; 32] || z.lineage == lineage_of(core.lineage), "the core lineage is zero or the image's");
    let (want, what) = match anchor {
        None => (hex32(core.genesis_anchor_hex).unwrap_or([0xff; 32]), format!("the {net} genesis")),
        Some(a) => (anchor_id(a), format!("the GIVEN anchor at height {} -- NOT genesis", a.height)),
    };
    rep.check(z.anchor_id == want, format!("the core chain is anchored at {what}"));
    rep.check(z.max_time as u64 <= now.saturating_add(MAX_FUTURE_BLOCK_TIME), "time-too-new: no core block more than 2 h ahead of this clock");
    // every other check's FAIL first; then the tip line (false for NOT ON YOUR CHAIN) and the verdict
    let failed = rep.checks.iter().any(|(ok, _)| !ok);
    let enough = work_at_least(&z.cum_work, core.min_work_hex) && z.tip_height >= core.checkpoint_height;
    rep.checks.push((true, (if enough { "the core chain reaches Core's minimum work and the checkpoint" } else { "the core chain is below Core's minimum work or the checkpoint" }).to_string()));
    let (status, line) = judge_tip(z.tip_height, &z.tip_hash, expect_tip);
    rep.checks.push(line);
    rep.tip = status;
    // the caller-image cap last: NOT ON YOUR CHAIN stays (a statement-level DEMO makes it FAIL)
    let v = Verdict::judge(failed, !enough || anchor.is_some(), &status);
    rep.verdict = v.cap_caller_image(rep.caller_image);
    rep.image_capped = rep.verdict != v;
    // PROVEN FROM GENESIS TO h (decided 01.12.2026): a DEMO whose only reason is the core chain from genesis below the
    // work or the checkpoint, on images not named by the caller
    rep.verdict = rep.verdict.or_genesis((!enough && anchor.is_none() && !rep.caller_image).then_some(z.tip_height));
    if rep.verdict != Verdict::Fail {
        rep.statement = Some(z);
    }
    rep
}

fn engine_run(file: &[u8], key: &EngineKey, id: &[u8; 32]) -> Result<swiftsync_verify::Journal, String> {
    if !swiftsync_verify::is_engine_proof(file) {
        return Err("not an engine proof file".into());
    }
    swiftsync_verify::engine_proof_journal(file, key, id)
}
