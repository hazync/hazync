//! The Utreexo roots zyncAPP's checks (docs/libzync/UTREEXO_ZAPP.md §6): what a Utreexo node (Floresta) checks before
//! it starts from proven roots instead of a hard-coded `AssumeUtreexoValue`.
//!
//! The final run's receipt proves: after block `height` (hash `block_hash`) of the chain that a core receipt `core_id`
//! proved valid from genesis (scripts checked), Floresta's accumulator holds `leaves` leaves with these `roots`. The
//! earlier runs and the core receipt are assumptions of the final receipt, so its verification covers them. What the
//! zyncAPP could not know (which core images to trust, the genesis anchor, minimum work, the clock, and that block
//! `height` is the node's own) is checked here, with the core verifier's own tables (swiftsync-verify as a library).
use serde::{Deserialize, Serialize};
use swiftsync_verify::{hex, hex32, judge_tip, work_at_least, EngineKey, Image, Journal, TipClaim, TipStatus, Verdict, MAX_FUTURE_BLOCK_TIME};

/// Tip mode (UTREEXO_ZAPP.md §10): the newest roots a few blocks below the tip, a chain of steps from a base.
#[cfg(feature = "tip")]
mod tip;
#[cfg(feature = "tip")]
pub use tip::*;

/// The utreexo (base walk) image id this checker trusts by default: the PUBLISHED image (reproduce/engine-release.tsv,
/// the Stage 4 freeze, 01.12.2026; swiftsync_verify::ZAPP_IMAGES "utreexo"), its key built in ([`UTREEXO_VK`],
/// [`published_key`]). A reader who rebuilt another image gives its id and key. (00b2d1e8 was the RISC Zero image;
/// v0.27.1 checks it.)
pub const UTREEXO_IMAGE_ID: &str = "c43609d556968a5bddcc0fa5d54f609b4179320b2bc4c954a68a59d59fce0543";
/// How [`UTREEXO_IMAGE_ID`] is labelled wherever it is printed.
pub const UTREEXO_IMAGE_LABEL: &str = "the published utreexo image";
/// Whether [`UTREEXO_IMAGE_ID`] is a reproducible build (reproduce/engine-ids.expected) the release publishes. It is:
/// a proof under it gives the tip's verdict ([`image_source`] "builtin-pinned"), never capped.
pub const UTREEXO_IMAGE_PINNED: bool = true;
/// The published utreexo image's verifying key file (its SHA-256 is the published pin: `published_keys_are_the_records`).
pub const UTREEXO_VK: &[u8] = include_bytes!("../keys/utreexo.vk");
/// The published utreexo-tip image's verifying key file.
pub const UTREEXO_TIP_VK: &[u8] = include_bytes!("../keys/utreexo-tip.vk");

/// The built-in key of the published image `name` ("utreexo" or "utreexo-tip") on mainnet, checked against its
/// published pin (swiftsync_verify::ZappImage::key); None for any other name.
pub fn published_key(name: &str) -> Option<EngineKey<'static>> {
    let bytes = match name { "utreexo" => UTREEXO_VK, "utreexo-tip" => UTREEXO_TIP_VK, _ => return None };
    let k = swiftsync_verify::ZappImage::by_name(name, "mainnet")?.key(bytes)?;
    Some(EngineKey { bytes: k.bytes, pin: hex32(k.pin_hex)? })
}

/// A published utreexo / utreexo-tip id takes only its own key (Fable f2 #3: a published id never vouches for a caller's
/// key). Enforced here, in the library, as hints, headers, zeroconf and corecheck do (beta.1 review, 02.12.2026): it was
/// only in the CLI and WASM, so a Rust caller handing a forged key with a published id got the published image's
/// uncapped verdicts. Err names the refusal.
pub(crate) fn published_id_takes_own_key(image_hex: &str, key: &EngineKey) -> Result<(), String> {
    let lid = image_hex.trim().to_lowercase();
    // the tip image exists only with the `tip` feature (a base-only build compiles without it)
    #[cfg(feature = "tip")]
    let is_tip = lid == UTREEXO_TIP_IMAGE_ID;
    #[cfg(not(feature = "tip"))]
    let is_tip = false;
    let name = if lid == UTREEXO_IMAGE_ID { "utreexo" } else if is_tip { "utreexo-tip" } else { return Ok(()) };
    match published_key(name) {
        Some(k) if k.pin == key.pin => Ok(()),
        Some(k) => Err(format!("the {name} image {lid} is the published one: only its own key (pin {}) is taken, not one pinned {}",
                               hex(&k.pin), hex(&key.pin))),
        None => Err(format!("the built-in {name} key is not its published pin's")),
    }
}

/// The core image a call names: empty for the network's published core image (its key built in), else that id.
pub(crate) fn core_image(network: &str, core_image_hex: &str) -> Result<&'static Image, String> {
    let net = NETWORKS.contains(&network).then(|| Image::by_network(network)).flatten()
        .ok_or_else(|| format!("the network is mainnet or signet ({network:?})"))?;
    let h = core_image_hex.trim().to_lowercase();
    if h.is_empty() {
        return Ok(net);
    }
    cached_image((network.to_string(), h.clone(), false), || net.with_method_id(&h))?
        .ok_or_else(|| format!("the core image id is 64 hex digits ({core_image_hex})"))
}

/// `Image`'s `with_*` helpers leak a new `Image` per call, so a long-lived caller (a server, a page verifying many times)
/// would grow without bound (#818). One leaked `Image` per distinct request, cached, as `zapp_corecheck::image_for`.
pub(crate) const MAX_CACHED_IMAGES: usize = 64;
/// (network, core image id, own build) → the leaked Image.
type ImageCache = std::sync::Mutex<std::collections::HashMap<(String, String, bool), &'static Image>>;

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

/// The networks a caller can name (the core verifier's `Image` table has these two).
pub const NETWORKS: [&str; 2] = ["mainnet", "signet"];

/// Where the utreexo image `id` comes from, as the report and the JSON say it.
pub const IMAGE_BUILTIN_UNPINNED: &str = "builtin-unpinned";
pub const IMAGE_BUILTIN_PINNED: &str = "builtin-pinned";
/// An id the caller named (`--image`): this checker does not know its code; trusting it is the caller's choice (e.g.
/// an image they rebuilt themselves).
pub const IMAGE_CALLER: &str = "caller";

/// [`IMAGE_BUILTIN_UNPINNED`], [`IMAGE_BUILTIN_PINNED`] or [`IMAGE_CALLER`] for the utreexo image `id`. Only the
/// first caps the verdict at DEMO.
pub fn image_source(id: &[u8; 32]) -> &'static str {
    match (hex32(UTREEXO_IMAGE_ID).as_ref() == Some(id), UTREEXO_IMAGE_PINNED) {
        (true, false) => IMAGE_BUILTIN_UNPINNED,
        (true, true) => IMAGE_BUILTIN_PINNED,
        (false, _) => IMAGE_CALLER,
    }
}

/// The statement's kind word ('ZU', version 1), as libzync::utreexo_roots::KIND_UTREEXO.
pub const KIND_UTREEXO: u32 = libzync::utreexo_roots::KIND_UTREEXO;

/// The guest's statement, field for field and in order (the guests' word encoding, hazync-journal).
#[derive(Serialize, Deserialize, Clone, Debug, Default)]
pub struct UtreexoStatement {
    pub kind: u32,
    pub self_id: [u32; 8],
    pub network: u32,
    pub height: u32,
    pub to: u32,
    pub runs: u32,
    pub state_out: [u8; 32],
    pub done: u32,
    pub block_hash: [u8; 32],
    pub leaves: u64,
    pub roots: Vec<[u8; 32]>,
    pub n_live: u64,
    pub core_id: [u32; 8],
    pub lineage: [u8; 32],
    pub anchor_id: [u8; 32],
    pub core_height: u32,
    pub tip_hash: [u8; 32],
    pub cum_work: [u8; 32],
    pub max_time: u32,
    pub profile: u32,
}

impl UtreexoStatement {
    /// The block hash as `getblockhash` prints it.
    pub fn block_hash_hex(&self) -> String {
        disp(&self.block_hash)
    }
    /// The roots as rustreexo's Display and Floresta's `acchashes!` write them (the bytes in order); an Empty root as
    /// "empty" (rustreexo's own Display). ⚠ In the journal (the raw statement) an Empty root is 32 zero bytes; a reader
    /// must load those as `BitcoinNodeHash::Empty`, never as the hash 00…00 (a different root, a different Stump).
    pub fn roots_hex(&self) -> Vec<String> {
        self.roots.iter().map(|r| if *r == [0u8; 32] { "empty".to_string() } else { hex(r) }).collect()
    }
    /// Floresta's `AssumeUtreexoValue` (floresta-chain src/pruned_utreexo/chainparams.rs) as Rust source, under a comment
    /// line naming the network it is for (the struct has no network field; a value is only ever valid for one network's
    /// chainparams). Floresta's `acchashes!` only takes hex literals (an "empty" literal does not parse), so with an
    /// Empty root the list is written out with an explicit `BitcoinNodeHash::Empty` instead.
    pub fn floresta_rust(&self, network: &str) -> String {
        let has_empty = self.roots.iter().any(|r| *r == [0u8; 32]);
        let roots = if has_empty {
            let items: Vec<String> = self.roots.iter().map(|r| if *r == [0u8; 32] { "        BitcoinNodeHash::Empty,".to_string() }
                                                    else { format!("        \"{}\".parse::<BitcoinNodeHash>().unwrap(),", hex(r)) }).collect();
            format!("vec![\n{}\n    ]", items.join("\n"))
        } else {
            let items: Vec<String> = self.roots_hex().iter().map(|r| format!("        \"{r}\",")).collect();
            format!("acchashes![\n{}\n    ]\n    .to_vec()", items.join("\n"))
        };
        format!("// {network}: the accumulator after block {}\nAssumeUtreexoValue {{\n    height: {},\n    block_hash: bhash!(\"{}\"),\n    roots: {roots},\n    leaves: {},\n}}",
                self.height, self.height, self.block_hash_hex(), self.leaves)
    }
}

pub(crate) fn disp(b: &[u8; 32]) -> String {
    b.iter().rev().map(|x| format!("{x:02x}")).collect()
}

pub struct UtreexoReport {
    pub checks: Vec<(bool, String)>,
    pub statement: Option<UtreexoStatement>,
    pub verdict: Verdict,
    /// Block `height` was placed in the caller's chain (`expect_at` matched, or the tip claim covered it at T = H)
    pub identity_checked: bool,
    /// What the caller's tip source said about the core tip T (with the placement of block H: [`place_and_judge`])
    pub tip: TipStatus,
    /// The network the CALLER named (the one checked), never read from the proof.
    pub network: String,
    /// [`image_source`] of the utreexo image checked against ([`IMAGE_BUILTIN_UNPINNED`] caps the verdict at DEMO);
    /// None when the image id given is not 64 hex digits.
    pub image_source: Option<&'static str>,
    /// The verdict is DEMO ONLY because an image named on this call (the utreexo image, the core image; in tip mode the
    /// tip and base images too) is not a published one and the call did not state the caller built it
    /// (`--own-image`, the WASM frame's own-image chunk; decided 29.11.2026): uncapped it would be CURRENT, BEHIND or
    /// TIP UNCHECKED. FAIL and NOT ON YOUR CHAIN are never capped.
    pub image_capped: bool,
}

impl UtreexoReport {
    fn check(&mut self, ok: bool, what: impl Into<String>) -> bool {
        self.checks.push((ok, what.into()));
        ok
    }
}

/// Verifies the final run's proof on mainnet: [`verify_utreexo_on`]`("mainnet", ..)`, the default every zAPP takes
/// when the caller names no network.
pub fn verify_utreexo(receipt: &[u8], image_hex: &str, key: &EngineKey, core_image_hex: &str, now: u64,
                      expect_at: Option<&str>, expect_tip: Option<&str>) -> UtreexoReport {
    verify_utreexo_on("mainnet", receipt, image_hex, key, core_image_hex, now, expect_at, expect_tip)
}

/// Verifies the final run's proof for the network the CALLER names (`network`: "mainnet" or "signet"; a proof of
/// another network is FAIL, the proof never picks the network). `receipt`: an ENGINE (OpenVM) proof file of the utreexo
/// image `image_hex`, verified under its pinned `key` (engine/VERIFIER.md: the key, not the image id, authenticates it);
/// `core_image_hex`: the engine core image it rests on (node format 2: an engine zAPP proof can only rest on an engine
/// core proof, its child verified in the same VM); `now`: the checker's clock; `expect_at`: "H:hash" (as `getblockhash`
/// prints it) from the node's own header chain; `expect_tip`: the caller's tip source for the core tip T
/// (swiftsync_verify::TipClaim's grammar: "T:hash@<tip height>" a lookup's answer, "@<tip height>", or a bare "T:hash":
/// block T with no tip height, at most TIP UNCHECKED); [`place_and_judge`] says how the two give the verdict. The proof checks are here; everything after the journal is decoded is [`judge_verified_statement`]. A FAIL report
/// carries no statement. A RISC Zero receipt is checked with v0.27.1's verifier.
///
/// Caller-named images (decided 29.11.2026): an image id the caller names that is not a published one (the core image;
/// the utreexo image unless it is the pinned built-in one) caps the verdict at DEMO unless the call states the caller
/// built them: [`verify_utreexo_on_own`] (`own`: ONE statement for every image named on the call).
#[allow(clippy::too_many_arguments)]
pub fn verify_utreexo_on(network: &str, receipt: &[u8], image_hex: &str, key: &EngineKey, core_image_hex: &str, now: u64,
                         expect_at: Option<&str>, expect_tip: Option<&str>) -> UtreexoReport {
    verify_utreexo_on_own(network, receipt, image_hex, key, core_image_hex, now, expect_at, expect_tip, false)
}

/// [`verify_utreexo_on`], with `own`: the caller built the images it names (the utreexo image and the core image)
/// itself, so they give the verdicts of a published image (the core image marked Image::as_own_build, which
/// [`judge_verified_statement`] reads for the utreexo image too).
#[allow(clippy::too_many_arguments)]
pub fn verify_utreexo_on_own(network: &str, receipt: &[u8], image_hex: &str, key: &EngineKey, core_image_hex: &str, now: u64,
                             expect_at: Option<&str>, expect_tip: Option<&str>, own: bool) -> UtreexoReport {
    let mut rep = UtreexoReport { checks: Vec::new(), statement: None, verdict: Verdict::Fail, identity_checked: false, tip: TipStatus::Unchecked,
                                  network: network.to_string(), image_source: hex32(image_hex).as_ref().map(image_source), image_capped: false };
    let img = match core_image(network, core_image_hex) {
        Ok(i) => i,
        Err(e) => { rep.check(false, e); return rep; }
    };
    let img = if own { img.as_own_build() } else { img };
    let Some(id) = hex32(image_hex) else {
        rep.check(false, format!("the utreexo image id is 32 bytes of hex ({image_hex})"));
        return rep;
    };
    if let Err(e) = published_id_takes_own_key(image_hex, key) {
        rep.check(false, e);
        return rep;
    }
    let Some(journal) = proven_journal(&mut rep.checks, receipt, &id, &format!("the utreexo image {image_hex}"), key) else {
        return rep;
    };
    let z: UtreexoStatement = match swiftsync_verify::decode_journal(&journal) { // whole words first: a journal that is not panicked the decoder (Fable f2 notes)
        Ok(z) => z,
        Err(e) => { rep.check(false, format!("the journal is a utreexo statement ({e})")); return rep; }
    };
    let receipt_ok = rep.checks.iter().all(|c| c.0);
    let mut s = judge_verified_statement(z, &id, img, now, expect_at, expect_tip);
    s.checks.splice(0..0, rep.checks);
    if !receipt_ok {
        // the journal is not proven: nothing of it may reach a caller
        s.verdict = Verdict::Fail;
    }
    if s.verdict == Verdict::Fail {
        s.statement = None;
        s.identity_checked = false;
    }
    s
}

/// The final run's journal and the check that proves it (pushed to `checks`): an ENGINE proof file of image `id`
/// verified under the pinned key. None: the proof did not verify, and its journal may not be read at all.
pub(crate) fn proven_journal(checks: &mut Vec<(bool, String)>, file: &[u8], id: &[u8; 32], what: &str, key: &EngineKey) -> Option<Journal> {
    let r = if swiftsync_verify::is_engine_proof(file) { swiftsync_verify::engine_proof_journal(file, key, id) }
            else { Err("not an engine proof file (a RISC Zero receipt is checked with v0.27.1's verifier)".to_string()) };
    match r {
        Ok(j) => {
            checks.push((true, format!("the engine proof verifies against {what} under the pinned key {}", hex(&key.pin))));
            Some(j)
        }
        Err(e) => {
            checks.push((false, format!("the engine proof verifies against {what}: {e}")));
            None
        }
    }
}

/// The verdict on a decoded statement, a pure function of it: `id` the utreexo image its receipt verified under, `img`
/// the trusted core image of the caller's network (its `network` is the one checked), `now`, `expect_at`, `expect_tip`
/// as in [`verify_utreexo_on`]. FAIL if any check fails; DEMO below Core's minimum work or the checkpoint, or under the
/// unpinned built-in utreexo image ([`image_source`]); otherwise the tip's verdict ([`place_and_judge`]): CURRENT,
/// BEHIND n, TIP UNCHECKED or NOT ON YOUR CHAIN. ⚠ It sees only the journal: its verdict means nothing unless the
/// receipt was verified under `id` first, as [`verify_utreexo_on`] does (public so that tests can reach every branch).
/// Last, the caller-image cap (29.11.2026): a core image that is not a published one, or a utreexo image the caller
/// named ([`IMAGE_CALLER`]), unless `img` is the caller's own build (`img.own_build`, the call's one own-image
/// statement), caps CURRENT, BEHIND and TIP UNCHECKED at DEMO; FAIL and NOT ON YOUR CHAIN stay.
pub fn judge_verified_statement(z: UtreexoStatement, id: &[u8; 32], img: &Image, now: u64, expect_at: Option<&str>,
                        expect_tip: Option<&str>) -> UtreexoReport {
    let net = img.network;
    let mut rep = UtreexoReport { checks: Vec::new(), statement: None, verdict: Verdict::Fail, identity_checked: false, tip: TipStatus::Unchecked,
                                  network: net.to_string(), image_source: Some(image_source(id)), image_capped: false };
    rep.check(z.kind == KIND_UTREEXO, "a utreexo statement (kind 'ZU' 1)");
    rep.check(z.done == 1 && z.to == z.height, "the final run: it ended at H and checked the core receipt");
    // every earlier run was verified, inside the zkVM, under the id this statement commits: it must be this image
    rep.check(z.self_id == swiftsync_verify::words(id), "every run of the chain is this image (self_id)");
    rep.check(z.roots.len() as u32 == z.leaves.count_ones(), format!("{} roots for {} leaves (one per set bit)", z.roots.len(), z.leaves));
    // The one lineage check. A zero lineage: the core image proved 1..T alone, so every block carries its undo
    // commitment. A non-zero one (a handover, HANDOVER.md) is refused even when it is the image's own lineage
    // (`lineage_of(img.lineage)`): blocks before the handover were proved by another image. (Until 18.11.2026 a second
    // line also accepted the image's lineage; this check refused it first, so that line never decided anything.)
    rep.check(z.lineage == [0u8; 32], "one core image since genesis (every block 1..T carries the undo commitment)");
    match network_bits(net) {
        Some(b) => rep.check(z.network == b, format!("the proof is for {net}, the network asked for (its network word {}, {net}'s {b})", z.network)),
        None => rep.check(false, format!("the network is mainnet or signet ({net:?})")),
    };
    rep.check(swiftsync_verify::words(&img.method_id()) == z.core_id, format!("rests on the trusted {net} core image {}", img.method_id_hex));
    if !img.is_published() {
        rep.checks.push((true, swiftsync_verify::image_note("core image", img.method_id_hex, img.own_build)));
    } else {
        rep.checks.push((true, swiftsync_verify::published_image_note("core image", img.method_id_hex)));
    }
    rep.check(z.profile == img.profile, format!("core profile 0x{:x} == the {net} image's 0x{:x} ({})", z.profile, img.profile, swiftsync_verify::describe_profile(z.profile)));
    rep.check(hex32(img.genesis_anchor_hex) == Some(z.anchor_id), format!("anchored at the {net} genesis"));
    rep.check(z.max_time as u64 <= now.saturating_add(MAX_FUTURE_BLOCK_TIME), "time-too-new: no core block more than 2 h ahead of this clock");
    // the other checks' FAIL first: the tip line's `false` is NOT ON YOUR CHAIN, its own verdict
    let failed = rep.checks.iter().any(|(ok, _)| !ok);
    (rep.tip, rep.identity_checked) = place_and_judge(&mut rep.checks, "the roots are for", z.height, &z.block_hash, z.core_height,
                                                      &z.tip_hash, expect_at, expect_tip);
    let enough = work_at_least(&z.cum_work, img.min_work_hex) && z.core_height >= img.checkpoint_height;
    rep.checks.push((true, (if enough { "the core chain reaches Core's minimum work and the checkpoint" } else { "the core chain is below Core's minimum work or the checkpoint" }).to_string()));
    let src = image_source(id);
    if src == IMAGE_BUILTIN_UNPINNED {
        rep.checks.push((true, format!("the utreexo image {} is the built-in one ({UTREEXO_IMAGE_LABEL}): at most DEMO", hex(id))));
    } else if src == IMAGE_BUILTIN_PINNED {
        rep.checks.push((true, swiftsync_verify::published_image_note("utreexo image", &hex(id))));
    } else if src == IMAGE_CALLER {
        rep.checks.push((true, swiftsync_verify::image_note("utreexo image", &hex(id), img.own_build)));
    }
    // the caller-image cap last (NOT ON YOUR CHAIN stays; the unpinned built-in image is a DEMO of its own, as before)
    let caller = img.caps_verdict() || (src == IMAGE_CALLER && !img.own_build);
    let v = Verdict::judge(failed, !enough || src == IMAGE_BUILTIN_UNPINNED, &rep.tip);
    rep.verdict = v.cap_caller_image(caller);
    rep.image_capped = rep.verdict != v;
    // PROVEN FROM GENESIS TO h (decided 01.12.2026): a DEMO whose only reason is the core chain from genesis below the
    // work or the checkpoint, on images not named by the caller
    rep.verdict = rep.verdict.or_genesis((!enough && src != IMAGE_BUILTIN_UNPINNED && !caller).then_some(z.core_height));
    rep.statement = Some(z);
    rep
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

/// libzync::facts::Network::bits for the network's name (the statement's `network` word); None for a network this
/// checker has no image for.
pub(crate) fn network_bits(net: &str) -> Option<u32> {
    match net {
        "mainnet" => Some(libzync::facts::Network::Mainnet.bits()),
        "signet" => Some(libzync::facts::Network::Signet.bits()),
        _ => None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The built-in keys are the published records' (swiftsync_verify::ZAPP_IMAGES: the pin is the key file's SHA-256),
    /// and the built-in ids are the records' ids: a published id gives the tip's verdict ("builtin-pinned").
    #[test]
    fn published_keys_are_the_records() {
        for (name, id) in [("utreexo", UTREEXO_IMAGE_ID), ("utreexo-tip", "15b04231f3691f4258f6def4fc8f6492e75b191223784ae5b70aaff7192b92b3")] {
            let z = swiftsync_verify::ZappImage::by_name(name, "mainnet").expect("published");
            assert_eq!(z.id_hex, id, "{name}");
            let k = published_key(name).unwrap_or_else(|| panic!("{name}: the built-in key is not the published pin's"));
            assert_eq!(hex(&k.pin), z.pin_hex, "{name}");
        }
        assert!(published_key("hints").is_none());
        assert_eq!(image_source(&hex32(UTREEXO_IMAGE_ID).unwrap()), IMAGE_BUILTIN_PINNED);
        assert_eq!(image_source(&[0xab; 32]), IMAGE_CALLER);
    }

    /// A published id takes only its own key, in the library itself (beta.1 review, 02.12.2026): a caller's key with the
    /// published utreexo or utreexo-tip id is refused before the proof is read, by both entry points; the built-in key
    /// passes the rule, and a caller-named id is left to the caller's own pin.
    #[test]
    #[cfg(feature = "tip")] // it covers the tip image's key too
    fn published_id_takes_only_its_own_key() {
        let forged = EngineKey { bytes: b"a key that came with the proof", pin: [7u8; 32] };
        for id in [UTREEXO_IMAGE_ID, UTREEXO_TIP_IMAGE_ID] {
            let e = published_id_takes_own_key(id, &forged).expect_err("a forged key for a published id");
            assert!(e.contains("only its own key"), "{e}");
            assert!(published_id_takes_own_key(&id.to_uppercase(), &forged).is_err(), "case does not dodge it");
        }
        for name in ["utreexo", "utreexo-tip"] {
            let k = published_key(name).unwrap();
            let id = if name == "utreexo" { UTREEXO_IMAGE_ID } else { UTREEXO_TIP_IMAGE_ID };
            assert!(published_id_takes_own_key(id, &k).is_ok(), "{name}: its own key");
        }
        assert!(published_id_takes_own_key(&"ab".repeat(32), &forged).is_ok(), "a caller-named id: the caller's pin");
        let r = verify_utreexo_on_own("mainnet", b"not a proof", UTREEXO_IMAGE_ID, &forged, "", 0, None, None, false);
        assert_eq!(r.verdict, Verdict::Fail);
        assert!(r.checks.iter().any(|(ok, w)| !ok && w.contains("only its own key")), "{:?}", r.checks);
        let t = verify_utreexo_tip_on_own("mainnet", b"not a proof", UTREEXO_TIP_IMAGE_ID, &forged, "", "", 0, None, None, false);
        assert_eq!(t.report.verdict, Verdict::Fail);
        assert!(t.report.checks.iter().any(|(ok, w)| !ok && w.contains("only its own key")), "{:?}", t.report.checks);
    }

    #[test]
    fn floresta_source_form() {
        let z = UtreexoStatement { height: 3, leaves: 3, roots: vec![[1; 32], [0; 32]], ..Default::default() };
        assert_eq!(z.roots_hex()[1], "empty");
        let f = z.floresta_rust("mainnet");
        assert!(f.contains("leaves: 3,") && f.contains("BitcoinNodeHash::Empty,") && !f.contains("acchashes!") && !f.contains("\"empty\""), "{f}");
        let n = UtreexoStatement { height: 3, leaves: 3, roots: vec![[1; 32], [2; 32]], ..Default::default() };
        assert!(n.floresta_rust("signet").contains("acchashes![") && !n.floresta_rust("signet").contains("Empty"));
    }

    /// Bytes that are not an engine proof file: refused before any decoding (a RISC Zero receipt's bincode length
    /// prefix of 2^60, a file of zeros).
    #[test]
    fn hostile_bytes_are_refused() {
        let mut b = vec![0u8; 64];
        b[..8].copy_from_slice(&(1u64 << 60).to_le_bytes());
        let key = EngineKey { bytes: &[], pin: [0; 32] };
        for f in [&b[..], &vec![0u8; 4096][..]] {
            let r = verify_utreexo(f, &"ab".repeat(32), &key, &"cd".repeat(32), 1_800_000_000, None, None);
            assert_eq!(r.verdict, Verdict::Fail);
            assert!(r.statement.is_none());
        }
    }
}

#[cfg(test)]
mod image_cache_tests {
    /// #818: naming the same core image twice resolves to one Image, not a fresh leak per call.
    #[test]
    fn core_image_is_cached_per_id() {
        let id = "ab".repeat(32);
        let a = crate::core_image("mainnet", &id).unwrap();
        let b = crate::core_image("mainnet", &id.to_uppercase()).unwrap();
        assert!(std::ptr::eq(a, b));
        assert!(crate::core_image("mainnet", "xyz").is_err());
        assert!(std::ptr::eq(crate::core_image("mainnet", "").unwrap(), swiftsync_verify::Image::by_network("mainnet").unwrap()));
    }
}
