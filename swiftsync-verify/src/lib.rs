//! `swiftsync-verify`: the checks a user runs before trusting a libzync chain proof, and the facts (coins, the
//! counting trie) checked against the state it proves. One implementation, shared by the CLI, the C ABI and WASM.
//! (The name is historical: the SwiftSync hints file, design B, was retired in E2. The proofs need none.)
//!
//! Given an engine (OpenVM) proof file R, the network's record with an image id and its pinned key, and optionally a
//! trusted anchor state, [`verify`] checks the proof, its journal, the profile, the anchor, the block forest and time-too-new, and returns every check with its result,
//! the proven chain's tip and work (whose identity with the network's chain a caller checks against a source it
//! trusts), and one of three verdicts:
//!   - `Ok`:   a genesis-anchored proof of a chain with enough work;
//!   - `Demo`: every check passed, but against a SUPPLIED anchor, or below the minimum work / checkpoint;
//!   - `Fail`: anything else, including unreadable inputs.
//!
//! It never panics on input: a malformed proof file or anchor is a failed check. Engine proofs only since the cutover
//! (27.11.2026, engine/CUTOVER.md): the RISC Zero chain's receipts are checked with v0.27.1's verifier.

use serde::{Deserialize, Serialize};
pub use hazync_journal::Journal;

/// The published core images (reproduce/engine-release.tsv; v1.0.0-beta.3, 07.12.2026: engine-ids.expected's lines).
pub const CORE_MAINNET_ID: &str = "f59101e1cd98679ece7a9a46b04de150fb7d5e891855b6fa9986869fb8b66ecb";
pub const CORE_MAINNET_PIN: &str = "69ed5f10c30eb46991ef7179c808e0bb2f8c4146ea6b8420dde5c4240dd2a3ea";
pub const CORE_MAINNET_VK: &[u8] = include_bytes!("../keys/core-mainnet.vk");
pub const CORE_SIGNET_ID: &str = "2834ce59d238a994e4d3e433dcac6a638f77ce5b6a3d4a7b9407c313f0f543d6";
pub const CORE_SIGNET_PIN: &str = "b264316dd5b5742763300ab03d658e8175d5276f6730921317704e87516f0091";
pub const CORE_SIGNET_VK: &[u8] = include_bytes!("../keys/core-signet.vk");

/// A published zAPP image (reproduce/engine-release.tsv): its name, network, id and key pin. The key bytes are not here
/// (each would add 96 KB to every verifier and wasm module): the zAPP's own crate embeds its key file and checks it
/// against this pin ([`ZappImage::key`]).
#[derive(Clone, Copy, Debug)]
pub struct ZappImage {
    pub name: &'static str,
    pub network: &'static str,
    pub id_hex: &'static str,
    pub pin_hex: &'static str,
}

/// Every published zAPP image (reproduce/engine-release.tsv; zeroconf moved for v1.0.0-beta.3, 07.12.2026).
pub const ZAPP_IMAGES: &[ZappImage] = &[
    ZappImage { name: "zeroconf", network: "mainnet", id_hex: "154551daf9d9fe013507dcfc9e6897bc922370ad597fb27dec8fde4b3c9d097b", pin_hex: "a592d1a433db98392bf53c9096fc672ca5767b6bb46bf10f33410916b5ac2d05" },
    ZappImage { name: "hints", network: "mainnet", id_hex: "4b871b42b6319aef5dcf23bf59c1f7d066a824f9c504dd3779f2d5d069136585", pin_hex: "66ef9c748930270fae313d46e17a07dba11b2f26b299225746c8103d618c29a9" },
    ZappImage { name: "utreexo", network: "mainnet", id_hex: "c43609d556968a5bddcc0fa5d54f609b4179320b2bc4c954a68a59d59fce0543", pin_hex: "5cb55df3bc44ee547cf9c15d84f8718e88aca563faf09a5f58a4b8f8bb966fe8" },
    ZappImage { name: "utreexo-tip", network: "mainnet", id_hex: "15b04231f3691f4258f6def4fc8f6492e75b191223784ae5b70aaff7192b92b3", pin_hex: "255e13c9ef87f3e827bfecf31dd80cc93f2eb0c759c66dd8ab62b3d6e0092e73" },
    ZappImage { name: "headers", network: "mainnet", id_hex: "77d89201bec893277dba2b3d22c28288219956cf7913c36717534fbfa2b48cfe", pin_hex: "856061133fa2c437cf3b6385f30ebfc03eb29b44222055b0bd1fb70e501180bb" },
    ZappImage { name: "handover-verifier", network: "mainnet", id_hex: "28bdc153bb9ba8e997f738848925a34dc2937ca918268ca83b08e6f8b2344332", pin_hex: "efd2e60b7376566cde87f582138c5a54fd45e7122d408781ec7380276993221c" },
];

impl ZappImage {
    /// The published image of this zAPP on this network.
    pub fn by_name(name: &str, network: &str) -> Option<&'static ZappImage> {
        ZAPP_IMAGES.iter().find(|z| z.name == name && z.network == network)
    }
    /// Is this id a published zAPP image (any network)?
    pub fn is_published_id(id_hex: &str) -> bool {
        ZAPP_IMAGES.iter().any(|z| z.id_hex.eq_ignore_ascii_case(id_hex))
    }
    /// The key bytes a zAPP crate embeds for this image, checked against the published pin: None if they are not its key.
    pub fn key(&self, bytes: &'static [u8]) -> Option<EngineVk> {
        use sha2::Digest as _;
        (hex(&sha2::Sha256::digest(bytes)) == self.pin_hex).then_some(EngineVk { bytes, pin_hex: self.pin_hex })
    }
}

/// One record per network: its parameters, and the engine image a proof of its chain is checked against. Since the
/// Stage 4 freeze (01.12.2026, v1.0.0-beta.1) each network's record is the PUBLISHED image (reproduce/engine-release.tsv),
/// its verifying key embedded (keys/*.vk; the unit test `published_keys_are_the_records` checks each file against its
/// pin). A reader who rebuilt another image gives its id and key ([`Image::with_method_id`],
/// [`Image::with_pinned_engine_key`]); after a handover the new image is appended after the one it continues.
pub const IMAGES: &[Image] = &[
    Image {
        network: "mainnet",
        method_id_hex: CORE_MAINNET_ID,
        profile: PROFILE_LIBZYNC | PROFILE_COINLOG | PROFILE_TRIE | PROFILE_UTXOHASH | PROFILE_NODE2,
        genesis_hash_hex: "000000000019d6689c085ae165831e934ff763ae46a2a6c172b3f1b60a8ce26f",
        genesis_time: 1_231_006_505,
        genesis_bits: 0x1d00_ffff,
        genesis_work: 4_295_032_833,
        // Bitcoin Core v32.1 src/kernel/chainparams.cpp, consensus.nMinimumChainWork (mainnet; assumevalid 966143).
        min_work_hex: "000000000000000000000000000000000000000145ec036acc5ba740052af1a0",
        genesis_anchor_hex: "852c5c7e009317c2dd232dcf9b1a9e2babd58df324add461a6ff61824f390167",
        // The guest's pinned checkpoint (prover/methods/guest/src/checkpoint.rs): block 970000 = 000000000000000000014e6a9bad5f954f266cfb3e8f63f8c2fb7967f29b5a07.
        checkpoint_height: 970_000,
        lineage: &[],
        engine_key: Some(EngineVk { bytes: CORE_MAINNET_VK, pin_hex: CORE_MAINNET_PIN }),
        own_build: false,
    },
    Image {
        network: "signet",
        method_id_hex: CORE_SIGNET_ID,
        profile: PROFILE_LIBZYNC | PROFILE_SIGNET | PROFILE_COINLOG | PROFILE_TRIE | PROFILE_UTXOHASH | PROFILE_NODE2,
        genesis_hash_hex: "00000008819873e925422c1ff0f99f7cc9bbb232af63a077a480a3633bee1ef6",
        genesis_time: 1_598_918_400,
        genesis_bits: 0x1e03_77ae,
        genesis_work: 4_838_420,
        // Bitcoin Core v32.1 src/kernel/chainparams.cpp, consensus.nMinimumChainWork (default signet; assumevalid 321295).
        min_work_hex: "00000000000000000000000000000000000000000000000000001090e9dc1520",
        genesis_anchor_hex: "3b67ead0618b7786b001525b68c7b088405d6a577292838361cc07e5bb938827",
        // The guest's pinned checkpoint (prover/methods/guest/src/checkpoint.rs): block 325000 = 000000057a363b7d1d713167191e272744532b507d919c81ec5a2c57e306fcd4.
        checkpoint_height: 325_000,
        lineage: &[],
        engine_key: Some(EngineVk { bytes: CORE_SIGNET_VK, pin_hex: CORE_SIGNET_PIN }),
        own_build: false,
    },
];

pub const KIND_CHAIN: u32 = 0xC4A1_0012;
/// The ChainState layout this crate reads (the guest's CHAIN_STATE_VERSION). Later versions only append fields.
pub const CHAIN_STATE_VERSION: u32 = 2;
pub const PROFILE_LIBZYNC: u32 = 1;
pub const PROFILE_ASSUMEVALID: u32 = 2;
pub const PROFILE_SIGNET: u32 = 4;
/// The coin log (docs/libzync/COINLOG.md): no hints file, sound at every block.
pub const PROFILE_COINLOG: u32 = 16;
/// The counting trie (libzync/src/ttree.rs): `trie_root` is its root; absence, history and balance facts ([`TrieFact`]).
pub const PROFILE_TRIE: u32 = 32;
/// The live-coin multiset hash (instant IBD): `live_set` / `live_hash` hash the unspent coins.
pub const PROFILE_UTXOHASH: u32 = 64;
/// Node format 2 (libzync::facts::PROFILE_NODE2): the coin log's and trie's nodes as COINLOG.md §2 (26.11.2026).
pub const PROFILE_NODE2: u32 = 128;
/// Core's MAX_FUTURE_BLOCK_TIME.
pub const MAX_FUTURE_BLOCK_TIME: u64 = 2 * 60 * 60;

pub struct Image {
    pub network: &'static str,
    pub method_id_hex: &'static str,
    pub profile: u32,
    /// Display order, as `getblockhash 0` prints it.
    pub genesis_hash_hex: &'static str,
    pub genesis_time: u32,
    pub genesis_bits: u32,
    /// Core's GetBlockProof(genesis_bits) = 2^256 / (target + 1); checked by the unit test.
    pub genesis_work: u128,
    /// Core's `nMinimumChainWork` for the network, 64 hex digits big-endian as chainparams writes it. A proof below it is
    /// a valid chain from genesis but no evidence that it is THE chain (a low-work fork costs little to mine), so the
    /// verdict is at best `Demo`.
    pub min_work_hex: &'static str,
    /// The network's genesis `anchor_id`, PINNED: dsha256 of the genesis ChainState journal in the layout of the first
    /// image of the network's chain (version 2, kind 0xC4A1_0012). A chain keeps its anchor_id across every handover,
    /// including one that appends fields, so a later reader must not recompute it in its own layout (review 11-03).
    /// The unit test `genesis_anchors_are_pinned` checks it against [`genesis_anchor`].
    pub genesis_anchor_hex: &'static str,
    /// The height of the checkpoint the image pins (the guest refuses any other block there). Below it a proof does not
    /// show that its chain contains the checkpoint, so the verdict is at best `Demo`, as for low work.
    pub checkpoint_height: u32,
    /// The handovers this image's source pins, oldest first (HANDOVER.md). A proof by this image carries either a
    /// zero lineage (one image since genesis) or the digest of exactly this list.
    pub lineage: &'static [Handover],
    /// An engine (OpenVM) image's verifying key and its pin; None until one is published or given. With it, [`verify`] checks an
    /// engine proof file itself (engine/VERIFIER.md), so every caller (corecheck and the zAPPs) gets engine proofs from
    /// the record alone. A published engine image embeds its key here; a reader's own rebuild sets it with
    /// [`Image::with_pinned_engine_key`].
    pub engine_key: Option<EngineVk>,
    /// The caller stated it built this image itself (`--own-image`, the C ABI's and WASM frames' own-image flag;
    /// [`Image::as_own_build`]): a caller-named image then gives the verdicts of a published one. Without it a
    /// caller-named image caps the verdict at DEMO ([`Image::caps_verdict`], decided 29.11.2026, review R3-4 M1).
    /// Meaningless for a published image, which is never capped.
    pub own_build: bool,
}

/// An engine image's verifying key file and its pin (SHA-256 of the file, 64 hex). The pin, not the image id,
/// authenticates the key: OpenVM's verifier trusts the key it is given (engine/VERIFIER.md).
#[derive(Clone, Copy, Debug)]
pub struct EngineVk {
    pub bytes: &'static [u8],
    pub pin_hex: &'static str,
}

impl Image {
    /// The network's CURRENT image: the last entry for it. After a handover the table lists the new image after the
    /// one it continues (whose own proofs stay verifiable by id, [`Image::by_id`]).
    pub fn by_network(name: &str) -> Option<&'static Image> {
        IMAGES.iter().rev().find(|i| i.network == name)
    }
    /// A built-in image by its id (64 hex characters): a reader holding a proof by an earlier image of the chain.
    pub fn by_id(network: &str, method_id_hex: &str) -> Option<&'static Image> {
        let h = method_id_hex.to_lowercase();
        IMAGES.iter().find(|i| i.network == network && i.method_id_hex == h)
    }
    /// The network's parameters with another image id: for a reader who rebuilt M themselves (§5 step 9), or
    /// an older image. Leaked so it can live in `Inputs` like the built-in table.
    pub fn with_method_id(&'static self, hex: &str) -> Option<&'static Image> {
        hex32(hex)?;
        // another id: the caller's statement that they built this one is made again for it ([`Image::as_own_build`]),
        // and a key the record carries is its own id's, not this one's (Fable f2 #3): the caller gives this id's
        let engine_key = if hex.eq_ignore_ascii_case(self.method_id_hex) { self.engine_key } else { None };
        Some(Box::leak(Box::new(Image { method_id_hex: Box::leak(hex.to_string().into_boxed_str()), own_build: false, engine_key, ..*self })))
    }
    /// The same image with a stated lineage: for a reader who rebuilt an image that pins one.
    pub fn with_lineage(&'static self, list: Vec<Handover>) -> &'static Image {
        Box::leak(Box::new(Image { lineage: Box::leak(list.into_boxed_slice()), ..*self }))
    }
    /// The same image built as the coin log (profile bit 4, docs/libzync/COINLOG.md): no hints file.
    pub fn with_coinlog(&'static self) -> &'static Image {
        Box::leak(Box::new(Image { profile: self.profile | PROFILE_COINLOG, ..*self }))
    }
    /// The product image (E2): coin log, counting trie and live-coin hash (profile bits 4, 5, 6). No hints file.
    pub fn with_product(&'static self) -> &'static Image {
        Box::leak(Box::new(Image { profile: self.profile | PROFILE_COINLOG | PROFILE_TRIE | PROFILE_UTXOHASH, ..*self }))
    }
    /// The same image with this verifying key, TRUSTED AS GIVEN (pinned to its own SHA-256, which binds nothing): only
    /// for bytes the caller already authenticated, or tests. A reader uses [`Image::with_pinned_engine_key`] (review R2-5 #1).
    pub fn with_engine_key_unchecked(&'static self, bytes: Vec<u8>) -> &'static Image {
        use sha2::Digest as _;
        let pin = hex(&sha2::Sha256::digest(&bytes));
        let k = EngineVk { bytes: Box::leak(bytes.into_boxed_slice()), pin_hex: Box::leak(pin.into_boxed_str()) };
        Box::leak(Box::new(Image { profile: self.profile | PROFILE_NODE2, engine_key: Some(k), ..*self }))
    }
    /// The same image as an engine (OpenVM) build: node format 2 (profile bit 7), what every engine guest computes.
    pub fn with_node2(&'static self) -> &'static Image {
        Box::leak(Box::new(Image { profile: self.profile | PROFILE_NODE2, ..*self }))
    }
    /// The image id's 32 bytes; all zero for a network record with no image (no proof verifies against it).
    pub fn method_id(&self) -> [u8; 32] {
        hex32(self.method_id_hex).unwrap_or([0; 32])
    }
    /// Does the record name an image (a published one, or the id a reader gave)?
    pub fn has_image(&self) -> bool {
        hex32(self.method_id_hex).is_some()
    }
    /// Is the image one of this verifier's built-in, published records (not an id a reader gave)? Since the Stage 4
    /// freeze (01.12.2026) the core images of reproduce/engine-release.tsv are. Every report says where the id came from (review R3-4 M1).
    pub fn is_published(&self) -> bool {
        self.has_image() && Image::by_id(self.network, self.method_id_hex).is_some_and(|i| i.has_image())
    }
    /// The same image, stated by the caller to be their own build (`--own-image`): its verdicts are those of a
    /// published image. Leaked like the other with_* helpers (a long-lived caller caches: zapp_corecheck::image_for).
    pub fn as_own_build(&'static self) -> &'static Image {
        if self.own_build { self } else { Box::leak(Box::new(Image { own_build: true, ..*self })) }
    }
    /// Does this image cap the verdict at DEMO (decided 29.11.2026, review R3-4 M1)? An image id the CALLER named, not a
    /// published one, without the caller's statement that they built it ([`Image::as_own_build`]): the reader cannot
    /// know which code such an id stands for, so a valid chain under it is not shown to be the network's program.
    pub fn caps_verdict(&self) -> bool {
        self.has_image() && !self.is_published() && !self.own_build
    }
    /// The first height whose block leaf carries an undo hash (docs/libzync/UNDO.md) in a chain this image proved with
    /// its whole lineage, or [`pin::NO_UNDO`]: from the image that proved each block (`pin::leaf_has_undo`). A proof by
    /// this image with a ZERO lineage (it proved the chain from genesis alone) is [`undo_from_of`]`(id, &[])`.
    pub fn undo_from(&self) -> u32 {
        undo_from_of(&words(&self.method_id()), self.lineage)
    }
}

/// [`pin::undo_from`] for a tip proof by `image` whose `lineage` field commits `list` (empty for a zero lineage).
pub fn undo_from_of(image: &[u32; 8], list: &[Handover]) -> u32 {
    pin::undo_from(image, list)
}

/// The libzync guest's committed state, field for field and in order (§3 of the proposal). The journal is
/// the guests' word encoding (hazync-journal: RISC Zero's serde format) of exactly this struct.
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
pub struct ChainState {
    pub kind: u32,
    /// [`CHAIN_STATE_VERSION`]. 0 in a JSON written before the field.
    #[serde(default)]
    pub version: u32,
    pub tip_hash: [u8; 32],
    pub utxo_roots: Vec<Option<[u8; 32]>>,
    pub utxo_leaves: u64,
    /// Satoshis held by the coin forest: at H, the UTXO set's total amount.
    #[serde(default)]
    pub utxo_value: u64,
    pub cum_work: [u8; 32],
    pub height: u32,
    pub prev_nbits: u32,
    pub prev_time: u32,
    pub epoch_start: u32,
    pub recent_times: Vec<u32>,
    pub anchor_id: [u8; 32],
    pub self_id: [u32; 8],
    /// The multiset hash of the LIVE coins (profile bit 6, instant IBD): 0 = the identity, 1 = `live_hash` is the point.
    /// The serde aliases read a JSON written before E2 renamed the retired SwiftSync design B's fields.
    #[serde(alias = "ss_set")]
    pub live_set: u32,
    #[serde(alias = "ss_acc")]
    pub live_hash: [u32; 16],
    /// The counting trie's root (profile bit 5): absence, history and balance facts ([`TrieFact`]).
    #[serde(alias = "ss_hints")]
    pub trie_root: [u8; 32],
    pub smt_root: [u8; 32],
    pub max_time: u32,
    pub profile: u32,
    /// One leaf per block, genesis first: see [`block_in_chain`] and docs/libzync/HANDOVER.md.
    #[serde(default)]
    pub block_roots: Vec<Option<[u8; 32]>>,
    #[serde(default)]
    pub block_leaves: u64,
    /// Zero for a chain that has been one image since genesis; see [`lineage_of`].
    #[serde(default)]
    pub lineage: [u8; 32],
}

/// The guest's own definitions of a handover, a block leaf and a lineage step.
pub mod pin {
    include!("../../prover/methods/guest/src/handover_pin.rs");
}
pub use pin::Handover;

fn sha256(b: &[u8]) -> [u8; 32] {
    use sha2::{Digest as _, Sha256};
    Sha256::digest(b).into()
}

/// The lineage digest of a list of handovers, oldest first.
pub fn lineage_of(list: &[Handover]) -> [u8; 32] {
    list.iter().fold([0u8; 32], |l, h| { let (p, n) = pin::lineage_step(&l, h); sha256(&p[..n]) })
}

/// A block's coin-state digest: the coin commitment (roots, leaf count, total value) after that block.
pub fn utxo_state(leaves: u64, value: u64, roots: &[Option<[u8; 32]>]) -> [u8; 32] {
    let mut p: Vec<u8> = Vec::new();
    pin::utxo_state_preimage(leaves, value, roots, &mut |b: &[u8]| p.extend_from_slice(b));
    sha256(&p)
}

/// The coin-state digest of a proven state's own tip: what its last block leaf commits.
pub fn utxo_state_of(cs: &ChainState) -> [u8; 32] {
    utxo_state(cs.utxo_leaves, cs.utxo_value, &cs.utxo_roots)
}

/// One block as the block forest holds it: its hash (internal byte order), its coin-state digest ([`utxo_state`]) and,
/// for a block whose leaf commits one, its undo hash (docs/libzync/UNDO.md).
pub type BlockEntry = ([u8; 32], [u8; 32], Option<[u8; 32]>);

/// A block's 0x02 leaf in the block forest (block 0, and every block a pre-undo image proved).
pub fn block_leaf(hash: &[u8; 32], height: u32, state: &[u8; 32]) -> [u8; 32] {
    sha256(&pin::block_leaf_preimage(hash, height, state))
}

/// A block's 0x05 leaf, which commits its undo hash (every block an image with the commitment proved).
pub fn block_leaf_undo(hash: &[u8; 32], height: u32, state: &[u8; 32], undo: &[u8; 32]) -> [u8; 32] {
    sha256(&pin::block_leaf_undo_preimage(hash, height, state, undo))
}

/// The leaf of a [`BlockEntry`] at `height`: the 0x05 leaf when it has an undo hash, else the 0x02 one.
pub fn entry_leaf(b: &BlockEntry, height: u32) -> [u8; 32] {
    match &b.2 { Some(u) => block_leaf_undo(&b.0, height, &b.1, u), None => block_leaf(&b.0, height, &b.1) }
}

/// A block's undo hash from its spent coins, block order: (creation height, coinbase flag, amount, scriptPubKey) per
/// input of every non-coinbase transaction, as Core's undo data (`CBlockUndo`) holds them.
pub fn undo_hash<'a>(coins: impl IntoIterator<Item = (u32, bool, u64, &'a [u8])>) -> [u8; 32] {
    let mut u = libzync::undo::UndoHasher::new();
    for (h, cb, v, spk) in coins { u.coin(h, cb, v, spk); }
    u.finish()
}

fn forest_parent(l: &[u8; 32], r: &[u8; 32]) -> [u8; 32] {
    let mut p = [0u8; 65];
    p[0] = 0x01;
    p[1..33].copy_from_slice(l);
    p[33..65].copy_from_slice(r);
    sha256(&p)
}

/// Where leaf `pos` sits in a forest of `leaves`: (tree height, position inside that tree). Trees run largest first,
/// the order `Stump::add` builds them in. None if there is no such leaf.
fn locate(leaves: u64, pos: u64) -> Option<(u32, u64)> {
    let mut offset = 0u64;
    for h in (0..64).rev() {
        if (leaves >> h) & 1 == 1 {
            if pos < offset + (1 << h) {
                return Some((h, pos - offset));
            }
            offset += 1 << h;
        }
    }
    None
}

/// Does this proven state commit to block `hash` at `height`, with coin state `state` after it (and, for a block whose
/// leaf commits one, undo hash `undo`)? `path` is the sibling hashes, lowest first. A proof of the tip checks any
/// earlier block, and its coin state and undo hash, this way, with no node and no per-block proving. `cs` must have
/// passed [`verify`], and `undo_from` is that report's ([`Report::undo_from`]): the leaf format is selected by height,
/// from the image that proved the block, so `undo` must be given exactly for heights at or above it. (The two formats
/// differ in tag and length, so a wrong choice could never open a leaf anyway; the rule makes the answer definite.)
pub fn block_in_chain(cs: &ChainState, undo_from: u32, height: u32, hash: &[u8; 32], state: &[u8; 32], undo: Option<&[u8; 32]>,
                      path: &[[u8; 32]]) -> bool {
    libzync::coinlog::use_format_of(cs.profile);   // this proof's node format (COINLOG.md §2)
    if (height >= undo_from) != undo.is_some() {
        return false;
    }
    // libzync's check, which also requires the roots present to match the leaf count's bits (review round 2).
    libzync::undo::block_in_chain_any(&cs.block_roots, cs.block_leaves, hash, height, state, undo, path)
}

/// Why a block opening needs or refuses an undo hash, for an error message.
fn undo_rule(undo_from: u32, height: u32) -> String {
    if undo_from == pin::NO_UNDO {
        "this chain's images have no undo-data commitment: give no undo hash".into()
    } else if height >= undo_from {
        format!("block {height}'s leaf commits its undo hash (from block {undo_from} on): give `undo`")
    } else {
        format!("block {height} was proved by an image without the undo-data commitment (it starts at {undo_from}): give no undo hash")
    }
}

/// The block forest over `blocks` (index = height): the roots a proof at the last height commits.
pub fn block_forest(hashes: &[BlockEntry]) -> (Vec<Option<[u8; 32]>>, u64) {
    let mut roots: Vec<Option<[u8; 32]>> = Vec::new();
    for (i, b) in hashes.iter().enumerate() {
        let (mut node, mut h) = (entry_leaf(b, i as u32), 0);
        while roots.get(h).copied().flatten().is_some() {
            node = forest_parent(&roots[h].take().unwrap(), &node);
            h += 1;
        }
        if h >= roots.len() {
            roots.resize(h + 1, None);
        }
        roots[h] = Some(node);
    }
    while roots.last() == Some(&None) {
        roots.pop();
    }
    (roots, hashes.len() as u64)
}

/// The path for the block at `height` in the forest over `hashes`: what a block-proof server hands out.
pub fn block_path(hashes: &[BlockEntry], height: u32) -> Option<Vec<[u8; 32]>> {
    let (tree, mut pos) = locate(hashes.len() as u64, height as u64)?;
    let start = height as u64 - pos;
    let mut level: Vec<[u8; 32]> = hashes[start as usize..(start + (1u64 << tree)) as usize].iter().enumerate()
        .map(|(i, b)| entry_leaf(b, start as u32 + i as u32)).collect();
    let mut path = Vec::with_capacity(tree as usize);
    for _ in 0..tree {
        path.push(level[(pos ^ 1) as usize]);
        level = level.chunks_exact(2).map(|c| forest_parent(&c[0], &c[1])).collect();
        pos >>= 1;
    }
    Some(path)
}

/// What a reader says about a proof (engine/VERIFIER.md "Verdicts", decided 28.11.2026). A proof alone cannot know it is
/// stale: whether its tip is the network's CURRENT tip is a question for a tip source the reader trusts (`--expect`,
/// `--bitcoin-cli`, `--mempool`, the headers zAPP), so the verdict of a valid chain says what that source said.
///
/// - `Current`: valid from genesis, past the checkpoint and the minimum work, and its tip IS the source's current tip.
/// - `Behind(n)`: as `Current`, but the source's chain is `n` blocks further on: the proof's tip is in the source's
///   chain at a lower height. A stale proof: it still proves the chain to its own tip, and nothing after it.
/// - `TipUnchecked`: valid and past the checkpoint, but no source placed its tip (none given, or one that cannot
///   answer: an `--expect` above the proof's height).
/// - `NotOnYourChain`: valid blocks, but the proof's tip is not in the source's chain (a fork, privately mined blocks,
///   or a source still syncing below it). A failure for anything that depends on the tip.
/// - `FromGenesis(h)`: a valid chain from genesis to block h on a PUBLISHED image, every check passed, that has not yet
///   reached Core's minimum chainwork and the image's checkpoint (decided 01.12.2026: what the public re-prove from
///   genesis reads as until it passes them). Not compared with a tip source: a tip NOT on the source's chain is FAIL.
/// - `Demo`: a valid chain from a supplied anchor, or under an image the caller named, or below the minimum work or the
///   checkpoint for any reason of a reader's own besides the core chain's.
/// - `Fail`: anything else (a check failed, bad input, a source that failed or disagreed with another).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Verdict {
    Current,
    Behind(u32),
    TipUnchecked,
    NotOnYourChain,
    FromGenesis(u32),
    Demo,
    Fail,
}

impl Verdict {
    /// The documented exit codes (engine/VERIFIER.md "Verdicts"): CURRENT 0, FAIL 1, DEMO and PROVEN FROM GENESIS 2,
    /// BEHIND 3, TIP UNCHECKED 4, NOT ON YOUR CHAIN 5. Only CURRENT is 0.
    pub fn exit_code(self) -> i32 {
        match self {
            Verdict::Current => 0,
            Verdict::Fail => 1,
            Verdict::Demo | Verdict::FromGenesis(_) => 2,
            Verdict::Behind(_) => 3,
            Verdict::TipUnchecked => 4,
            Verdict::NotOnYourChain => 5,
        }
    }

    /// The suffix of a CLI's verdict line (`<PREFIX>_<token>: ...`): CURRENT, BEHIND, TIP_UNCHECKED, NOT_ON_YOUR_CHAIN,
    /// FROM_GENESIS, DEMO, FAIL.
    pub fn token(self) -> &'static str {
        match self {
            Verdict::Current => "CURRENT",
            Verdict::Behind(_) => "BEHIND",
            Verdict::TipUnchecked => "TIP_UNCHECKED",
            Verdict::NotOnYourChain => "NOT_ON_YOUR_CHAIN",
            Verdict::FromGenesis(_) => "FROM_GENESIS",
            Verdict::Demo => "DEMO",
            Verdict::Fail => "FAIL",
        }
    }

    /// The verdict as a WASM module's JSON `verdict` names it: "current", "behind", "tip-unchecked",
    /// "not-on-your-chain", "from-genesis", "demo", "fail" (a BEHIND count is the JSON's `behind`, [`Verdict::behind`]; a
    /// FROM GENESIS height its `proven_to`, [`Verdict::proven_to`]).
    pub fn json(self) -> &'static str {
        match self {
            Verdict::Current => "current",
            Verdict::Behind(_) => "behind",
            Verdict::TipUnchecked => "tip-unchecked",
            Verdict::NotOnYourChain => "not-on-your-chain",
            Verdict::FromGenesis(_) => "from-genesis",
            Verdict::Demo => "demo",
            Verdict::Fail => "fail",
        }
    }

    /// As a person reads it: "CURRENT", "BEHIND 12", "TIP UNCHECKED", "NOT ON YOUR CHAIN", "PROVEN FROM GENESIS TO 812345",
    /// "DEMO", "FAIL".
    pub fn name(self) -> String {
        match self {
            Verdict::Behind(n) => format!("BEHIND {n}"),
            Verdict::FromGenesis(h) => format!("PROVEN FROM GENESIS TO {h}"),
            v => v.token().replace('_', " "),
        }
    }

    /// `Some(n)` for `Behind(n)`, else None (the JSON's `behind`).
    pub fn behind(self) -> Option<u32> {
        match self {
            Verdict::Behind(n) => Some(n),
            _ => None,
        }
    }

    /// `Some(h)` for `FromGenesis(h)`, else None (the JSON's `proven_to`).
    pub fn proven_to(self) -> Option<u32> {
        match self {
            Verdict::FromGenesis(h) => Some(h),
            _ => None,
        }
    }

    /// A DEMO whose only reason is a chain from genesis on a published image that has not yet reached Core's minimum
    /// chainwork and the checkpoint becomes PROVEN FROM GENESIS TO h (decided 01.12.2026). `genesis` is `Some(h)` only
    /// then: the caller passes None for an anchored start, a caller-named image (applied AFTER
    /// [`Verdict::cap_caller_image`], so the cap's DEMO stays), or any DEMO reason of its own besides the chain's work.
    /// Every other verdict is unchanged: FAIL (a tip not on your chain under a low-work chain included) stays FAIL.
    pub fn or_genesis(self, genesis: Option<u32>) -> Verdict {
        match (self, genesis) {
            (Verdict::Demo, Some(h)) => Verdict::FromGenesis(h),
            (v, _) => v,
        }
    }

    /// A valid chain from genesis past the checkpoint and the minimum work, whatever its tip: CURRENT, BEHIND or
    /// TIP UNCHECKED (today's facts hold on it; NOT ON YOUR CHAIN, DEMO and FAIL are not).
    pub fn is_valid(self) -> bool {
        matches!(self, Verdict::Current | Verdict::Behind(_) | Verdict::TipUnchecked)
    }

    /// The verdict under a caller-named image (decided 29.11.2026, review R3-4 M1): with `caller_image` (an image the
    /// caller named, not a published one, and no `--own-image`) CURRENT, BEHIND n and TIP UNCHECKED become DEMO (not
    /// shown to be the network's program); FAIL, DEMO and NOT ON YOUR CHAIN stay (NOT ON YOUR CHAIN is already a failure
    /// for anything tip-dependent: the more severe of the two is kept). Applied LAST, after [`Verdict::judge`], so the
    /// cap never turns NOT ON YOUR CHAIN into FAIL as a statement-level DEMO does.
    pub fn cap_caller_image(self, caller_image: bool) -> Verdict {
        match self {
            Verdict::Current | Verdict::Behind(_) | Verdict::TipUnchecked | Verdict::FromGenesis(_) if caller_image => Verdict::Demo,
            v => v,
        }
    }

    /// The verdict a reader gives: `failed` (any check other than the tip's failed), `demo` (a supplied anchor, below the
    /// minimum work or the checkpoint, or another reason of the reader's for DEMO), and what the tip source said.
    /// A malformed or self-contradicting source is FAIL. Under DEMO a tip that is not on the source's chain is FAIL, as
    /// any failed identity check was before 28.11.2026; any other tip leaves DEMO.
    pub fn judge(failed: bool, demo: bool, tip: &TipStatus) -> Verdict {
        match (failed, demo, tip) {
            (true, _, _) | (_, _, TipStatus::Malformed) => Verdict::Fail,
            (_, true, TipStatus::NotOnYourChain) => Verdict::Fail,
            (_, true, _) => Verdict::Demo,
            (_, false, TipStatus::Current) => Verdict::Current,
            (_, false, TipStatus::Behind(n)) => Verdict::Behind(*n),
            (_, false, TipStatus::Unchecked) => Verdict::TipUnchecked,
            (_, false, TipStatus::NotOnYourChain) => Verdict::NotOnYourChain,
        }
    }
}

/// How a fact (a coin, a balance, a statement) stands under a verdict (engine/VERIFIER.md "Facts under a verdict",
/// decided 29.11.2026): `ok` is true ONLY when the fact holds AND the verdict is CURRENT, so a page or script that gates
/// on `ok` never acts on a stale or unplaced fact. A fact that holds under any other verdict is `ok: false` with
/// `holds_at` (the height it held at: the proof's height H, or the lower block a fact is about) and `behind` (how far
/// below the caller's tip that is: n under BEHIND n, 0 under CURRENT, plus H - at for a fact about block at < H; None
/// when unknown); a fact about a block below the tip is never `ok` ([`FactStanding::of_at`], Fable f2 #1); a fact that
/// does not hold, or was not checked, has neither.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct FactStanding {
    pub ok: bool,
    pub holds_at: Option<u32>,
    pub behind: Option<u32>,
}

impl FactStanding {
    /// A fact about the proof's tip `height` that `holds` (or not), under `verdict`: [`FactStanding::of_at`] at `height`.
    pub fn of(holds: bool, verdict: Verdict, height: u32) -> FactStanding {
        FactStanding::of_at(holds, verdict, height, height)
    }

    /// A fact about block `at` of the proven chain to `height` (a coin fact or journey opened below the tip, a liveness
    /// question `@at`) that `holds` (or not), under `verdict` (Fable f2 #1, #2). It held at `at`, not necessarily at
    /// `height`: an unspent coin may have been spent in the blocks between. So below the tip it is never `ok`, whatever
    /// the verdict: `holds_at` is `at`, and `behind` counts from `at` to the caller's tip: (height - at) + n under
    /// BEHIND n, height - at under CURRENT, None when the tip was not placed. At the tip (`at == height`) nothing
    /// changes: `ok` only under CURRENT.
    pub fn of_at(holds: bool, verdict: Verdict, height: u32, at: u32) -> FactStanding {
        if !holds {
            return FactStanding { ok: false, holds_at: None, behind: None };
        }
        let below = height.saturating_sub(at);
        let behind = match verdict {
            Verdict::Current => Some(below),
            Verdict::Behind(n) => Some(below.saturating_add(n)),
            _ => None,
        };
        FactStanding { ok: verdict == Verdict::Current && below == 0, holds_at: Some(height.min(at)), behind }
    }

    /// The fact as a WASM module's JSON gives it: `{"ok", "what", "holds_at", "behind"}` (the last two null when
    /// absent), an object a caller may add its own fields to.
    pub fn json(&self, what: &str) -> serde_json::Value {
        serde_json::json!({"ok": self.ok, "what": what, "holds_at": self.holds_at, "behind": self.behind})
    }

    /// What a fact's line says before its own text under `verdict`: nothing under CURRENT; under any other verdict
    /// "NOT CURRENT: holds at block H ...: " and why (a WASM module's fact `what`, a CLI's fact line).
    pub fn note(verdict: Verdict, height: u32) -> String {
        FactStanding::note_at(verdict, height, height)
    }

    /// [`FactStanding::note`] for a fact about block `at` of the proven chain to `height` ([`FactStanding::of_at`]):
    /// below the tip it starts "NOT CURRENT: holds as of block <at>" under every verdict, CURRENT too.
    pub fn note_at(verdict: Verdict, height: u32, at: u32) -> String {
        let below = height.saturating_sub(at);
        if below > 0 {
            return match verdict {
                Verdict::Current => format!("NOT CURRENT: holds as of block {at}, {below} block(s) below the proof's tip {height}, which is \
your source's tip (it may have changed since: an unspent coin may have been spent): "),
                Verdict::Behind(n) => format!("NOT CURRENT: holds as of block {at}, {} block(s) below your source's tip ({below} below the \
proof's tip {height}, which is {n} below yours; it may have changed since: an unspent coin may have been spent): ", below.saturating_add(n)),
                Verdict::TipUnchecked => format!("NOT CURRENT: holds as of block {at}, {below} block(s) below the proof's tip {height}, and \
the proof's tip was not placed at your tip (pass expect {height}:<hash>@<your tip height>): "),
                v => FactStanding::note_at(v, at, at),
            };
        }
        let h = height;
        match verdict {
            Verdict::Current => String::new(),
            Verdict::Behind(n) => format!("NOT CURRENT: holds as of block {h}, {n} block(s) below your source's tip (it may have \
changed since: an unspent coin may have been spent, a balance moved): "),
            Verdict::TipUnchecked => format!("NOT CURRENT: holds at block {h}, but the proof's tip was not placed at your tip (pass \
expect {h}:<hash>@<your tip height>): "),
            Verdict::NotOnYourChain => format!("NOT CURRENT: holds at block {h} of this chain, but its tip is NOT in your source's chain: "),
            Verdict::FromGenesis(g) => format!("NOT CURRENT: holds at block {h} of a chain proven from genesis to block {g}, which has not yet \
reached Core's minimum chainwork and the checkpoint, so it is not yet compared with your chain: "),
            Verdict::Demo | Verdict::Fail => format!("NOT CURRENT: holds at block {h} of this chain, but the chain is not shown to be the \
network's: "),
        }
    }

    /// Facts checked against a verified state, each with the block it is about (`at`: the proof's tip `height`, or a
    /// block below it; Ok: the fact's line, it holds; Err: why it does not), as a WASM module's `facts` gives them under
    /// `verdict` ([`FactStanding::json`] of [`FactStanding::of_at`], [`FactStanding::note_at`] before a holding fact's
    /// line).
    pub fn json_all(facts: &[(u32, Result<String, String>)], verdict: Verdict, height: u32) -> Vec<serde_json::Value> {
        facts.iter().map(|(at, r)| match r {
            Ok(w) => FactStanding::of_at(true, verdict, height, *at).json(&format!("{}{w}", FactStanding::note_at(verdict, height, *at))),
            Err(w) => FactStanding::of_at(false, verdict, height, *at).json(w),
        }).collect()
    }

    /// A CLI's marker for the fact's line: "ok" (holds, CURRENT), "FAIL" (does not hold), or, for a fact that holds
    /// under another verdict, "NOT CURRENT: holds at block H" (", n behind" under BEHIND).
    pub fn mark(&self) -> String {
        match (self.ok, self.holds_at) {
            (true, _) => "ok".into(),
            (false, None) => "FAIL".into(),
            (false, Some(h)) => match self.behind {
                Some(n) => format!("NOT CURRENT: holds at block {h}, {n} behind"),
                None => format!("NOT CURRENT: holds at block {h}"),
            },
        }
    }
}

/// What a tip source said, as every reader takes it (its `expect` / `expect_tip` string, the C ABI's and the WASM frames'
/// too): one grammar, so a CLI's lookups and a caller's own source mean the same.
///
/// - `<h>:<hash>` (bare): block h of the source's chain is `hash` (display order, as `getblockhash` prints it). It names
///   a block, NOT the source's tip height (decided 29.11.2026): it can say the proof's tip is in the chain (TIP
///   UNCHECKED) or is not (NOT ON YOUR CHAIN), never CURRENT.
/// - `<h>:<hash>@<t>`: the source's block at h is `hash`, and its tip is block t (t >= h). What a node
///   (`getblockhash h`, `getblockcount`) or an explorer (`/block-height/h`, `/blocks/tip/height`) gives. The only form
///   that states a tip height, so the only one that can give CURRENT (t = h) or BEHIND (t > h).
/// - `@<t>`: the source's chain ends at block t: it has no block above t.
///
/// Heights are canonical decimal ([`canonical_decimal`]); a hash is exactly 64 hex digits, either case.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum TipClaim {
    Tip { height: u32, hash: String },
    InChain { height: u32, hash: String, tip: u32 },
    Ends { tip: u32 },
}

impl TipClaim {
    /// None unless `s` is one of the three forms exactly (a block at h above the tip t is refused: it contradicts itself).
    pub fn parse(s: &str) -> Option<TipClaim> {
        let s = s.trim();
        let num = |h: &str| canonical_decimal(h).then(|| h.parse::<u32>().ok()).flatten();
        match s.split_once('@') {
            Some(("", t)) => Some(TipClaim::Ends { tip: num(t)? }),
            Some((e, t)) => {
                let (height, hash) = parse_expect(e)?;
                let tip = num(t)?;
                (tip >= height).then_some(TipClaim::InChain { height, hash, tip })
            }
            None => parse_expect(s).map(|(height, hash)| TipClaim::Tip { height, hash }),
        }
    }
}

impl std::fmt::Display for TipClaim {
    fn fmt(&self, f: &mut std::fmt::Formatter) -> std::fmt::Result {
        match self {
            TipClaim::Tip { height, hash } => write!(f, "{height}:{hash}"),
            TipClaim::InChain { height, hash, tip } => write!(f, "{height}:{hash}@{tip}"),
            TipClaim::Ends { tip } => write!(f, "@{tip}"),
        }
    }
}

/// What [`judge_tip`] found: the tip's status as a source placed it.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum TipStatus {
    /// The proof's tip is the source's current tip.
    Current,
    /// The proof's tip is in the source's chain, this many blocks below its tip.
    Behind(u32),
    /// No source, or one that cannot place the tip.
    Unchecked,
    /// The proof's tip is not in the source's chain.
    NotOnYourChain,
    /// The claim is not in the grammar, or is about another height than a lookup must be.
    Malformed,
}

/// How a reader with no source, or one that cannot place the tip, tells its user to check it.
pub const TIP_HOW: &str = "give a source that can place it: --bitcoin-cli (your node) or --mempool (an explorer), or \
--expect <height>:<hash>@<your tip height> (your block at the proof's height, and your tip's height)";

/// What a reader's TIP UNCHECKED line says of the tip when no source stated where it stands: none was given, or a bare
/// `h:hash`, which names a block of the caller's chain but not its tip height.
pub const TIP_UNPLACED: &str = "its tip was not placed at your current tip (no source, or a bare <height>:<hash>, which \
names a block of your chain but not your tip height)";

/// What a tip source said about a proof's tip `tip` (internal byte order) at `height`, judged: the status and one check
/// line saying why. The line's `ok` is false for NOT ON YOUR CHAIN and for a malformed claim; a reader computes its
/// other checks' FAIL before it adds this line ([`Verdict::judge`]).
pub fn judge_tip(height: u32, tip: &[u8; 32], claim: Option<&str>) -> (TipStatus, (bool, String)) {
    let mut r = *tip;
    r.reverse();
    let shown: String = r.iter().map(|b| format!("{b:02x}")).collect();
    let Some(c) = claim.map(str::trim).filter(|c| !c.is_empty()) else {
        return (TipStatus::Unchecked, (true, format!("TIP UNCHECKED: the proof's tip is block {height} {shown}, compared with no \
source: whether it is the network's current tip, or on your chain at all, is not known; {TIP_HOW}")));
    };
    let Some(claim) = TipClaim::parse(c) else {
        return (TipStatus::Malformed, (false, format!("tip source {c:?}: want <height>:<hash>, <height>:<hash>@<tip height> \
or @<tip height>")));
    };
    let not_on = |why: String| (TipStatus::NotOnYourChain, (false, format!("NOT ON YOUR CHAIN: {why}")));
    match claim {
        // a bare `h:hash` names a block of the caller's chain, not its tip height: it can place the proof's tip in the
        // chain or out of it, never say how far the chain runs past it (decided 29.11.2026)
        TipClaim::Tip { height: h, hash } if h == height && hash == shown => (TipStatus::Unchecked, (true, format!("TIP \
UNCHECKED: block {h} {hash}, the proof's tip, is on your chain; how far your tip is past it is not known: pass \
{h}:{hash}@<your tip height>, or --bitcoin-cli / --mempool"))),
        TipClaim::Tip { height: h, hash } if h == height =>
            not_on(format!("your block {h} is {hash}; the proof's tip is block {height} {shown}, another block at that height")),
        TipClaim::Tip { height: h, hash } => (TipStatus::Unchecked, (true, format!("TIP UNCHECKED: your block {h} {hash} is \
not at the proof's height: the proof's tip is block {height} {shown}, and a block at another height cannot say whether \
it is in your chain; {TIP_HOW}"))),
        TipClaim::InChain { height: h, .. } if h != height => (TipStatus::Malformed, (false, format!("tip source {c:?} is \
about block {h}; the proof's tip is block {height}: a lookup must be about the proof's height"))),
        TipClaim::InChain { hash, tip: t, .. } if hash != shown =>
            not_on(format!("your source's block {height} is {hash} (its tip block {t}); the proof's tip is {shown}, another \
block at that height")),
        TipClaim::InChain { tip: t, .. } if t == height =>
            (TipStatus::Current, (true, format!("CURRENT: your source's tip is block {height} {shown}, the proof's tip"))),
        TipClaim::InChain { tip: t, .. } => (TipStatus::Behind(t - height), (true, format!("BEHIND {}: the proof's tip, block \
{height} {shown}, is in your source's chain, whose tip is block {t}: the proof shows the chain to block {height} and \
nothing after it", t - height))),
        TipClaim::Ends { tip: t } if t < height => not_on(format!("your source's chain ends at block {t}; the proof's tip is \
block {height} {shown}, above it (a fork, privately mined blocks, or your source is still syncing)")),
        TipClaim::Ends { tip: t } => (TipStatus::Malformed, (false, format!("tip source {c:?}: a chain ending at block {t} \
has a block {height}: ask it for that block"))),
    }
}

/// A verified report's tip judged against a source's `claim` ([`TipClaim`]'s grammar; None: no source): its other
/// checks' FAIL taken first, the tip line added, the verdict set by [`Verdict::judge`]. What the core CLI, its C ABI, its
/// WASM module and every zAPP resting on a core proof do with a report. A report with no state stays FAIL.
pub fn judge_report_tip(rep: &mut Report, claim: Option<&str>) -> TipStatus {
    let failed = rep.verdict == Verdict::Fail || rep.failed();
    // a DEMO of the statement's own (an anchor, low work), not the caller-image cap, which is applied after the tip
    let demo = rep.statement_demo();
    // PROVEN FROM GENESIS TO h stays that when the tip leaves a DEMO (a tip not on your chain still makes it FAIL)
    let genesis = rep.genesis_height();
    let Some(cs) = rep.state.as_ref() else {
        rep.set_verdict(Verdict::Fail);
        return TipStatus::Unchecked;
    };
    let (status, line) = judge_tip(cs.height, &cs.tip_hash, claim);
    rep.checks.push(line);
    rep.set_verdict(Verdict::judge(failed, demo, &status));
    rep.verdict = rep.verdict.or_genesis(genesis);
    status
}

/// One lookup source's answer for a proof at `height`: its tip height, and its block at `height` (None: its chain ends
/// below). [`merge_lookups`] turns several into one [`TipClaim`].
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Lookup {
    pub source: String,
    pub tip: u32,
    pub at_height: Option<String>,
}

/// The sources' answers as one claim: every source that has a block at `height` must name the same one, and either
/// all have it or none (a source whose chain ends below a block another has is a disagreement, not a verdict); the
/// tip is the highest any source gives (so BEHIND counts from the newest tip seen). Err: no answer, or they disagree.
pub fn merge_lookups(height: u32, answers: &[Lookup]) -> Result<TipClaim, String> {
    let first = answers.first().ok_or("no source answered")?;
    let tip = answers.iter().map(|a| a.tip).max().unwrap_or(first.tip);
    for a in answers {
        if a.at_height.is_none() && a.tip >= height {
            return Err(format!("{}: its tip is block {}, but it gave no block {height}", a.source, a.tip));
        }
        if a.at_height != first.at_height {
            let say = |l: &Lookup| l.at_height.as_ref().map_or(format!("its chain ends at block {}", l.tip), |x| format!("block {height} is {x}"));
            return Err(format!("{} says {}, {} says {}: the sources disagree", first.source, say(first), a.source, say(a)));
        }
    }
    Ok(match &first.at_height {
        Some(hash) => TipClaim::InChain { height, hash: hash.clone(), tip },
        None => TipClaim::Ends { tip },
    })
}

pub struct Report {
    pub checks: Vec<(bool, String)>,
    /// The chain's work is below the image's `min_work_hex` (the reason for a `Demo` verdict without an anchor).
    pub low_work: bool,
    /// The decoded journal, when the receipt held one.
    pub state: Option<ChainState>,
    pub verdict: Verdict,
    /// The first height whose block leaf commits an undo hash in the verified chain (docs/libzync/UNDO.md), from the
    /// image that verified it and the lineage its proof commits; [`pin::NO_UNDO`] if none. Fact checks take it.
    pub undo_from: u32,
    /// The proof was checked against an image the caller named, not a published one, without `--own-image`
    /// ([`Image::caps_verdict`]): the verdict is capped at DEMO ([`Verdict::cap_caller_image`]).
    pub caller_image: bool,
    /// The verdict is DEMO ONLY because of that cap: uncapped it would be CURRENT, BEHIND or TIP UNCHECKED.
    pub image_capped: bool,
}

impl Report {
    /// Set the verdict, capped at DEMO under a caller-named image ([`Report::caller_image`]), and record whether the
    /// cap is what made it DEMO ([`Report::image_capped`]). Every place that sets a core report's final verdict uses it.
    pub fn set_verdict(&mut self, v: Verdict) {
        self.image_capped = self.caller_image && v.is_valid();
        self.verdict = v.cap_caller_image(self.caller_image);
    }
    /// DEMO for a reason of the statement's own (a supplied anchor, below the minimum work or the checkpoint), not the
    /// caller-image cap: what a reader that re-judges the verdict passes to [`Verdict::judge`] as `demo`.
    pub fn statement_demo(&self) -> bool {
        matches!(self.verdict, Verdict::Demo | Verdict::FromGenesis(_)) && !self.image_capped
    }
    /// `Some(h)` when the verdict is PROVEN FROM GENESIS TO h: what a reader that re-judges this report passes to
    /// [`Verdict::or_genesis`] (None when it adds a DEMO reason of its own).
    pub fn genesis_height(&self) -> Option<u32> {
        self.verdict.proven_to()
    }
    fn check(&mut self, ok: bool, what: impl Into<String>) -> bool {
        self.checks.push((ok, what.into()));
        ok
    }
    fn failed(&self) -> bool {
        self.checks.iter().any(|(ok, _)| !ok)
    }
}

/// Everything the verifier is given. `now` is the verifier's own clock (unix seconds), for step 11.
pub struct Inputs<'a> {
    pub receipt: &'a [u8],
    pub image: &'static Image,
    /// A trusted state to check `anchor_id` against instead of genesis: the verdict is then at best `Demo`.
    pub anchor: Option<ChainState>,
    pub now: u64,
}

/// An engine image's verifying key, as the caller holds it: the key file's bytes and its PIN (SHA-256 of the file), from
/// the image's published record or, for an image the reader rebuilt, from the reader's own build. The pin is what
/// authenticates the key: OpenVM verifies the STARK under the key's `mvk`, which neither the baseline nor the image id
/// binds (engine/VERIFIER.md), so a key is accepted only as exactly these pinned bytes.
pub struct EngineKey<'a> {
    pub bytes: &'a [u8],
    pub pin: [u8; 32],
}

/// Does the file start with the engine proof magic (`HZE1`, engine/verify-core)? Checked before any decoder sees it.
pub fn is_engine_proof(file: &[u8]) -> bool {
    file.len() >= 4 && &file[..4] == b"HZE1"
}

/// The journal a proof file carries, NOT verified: for a tool that builds on a proof it has already verified (a zAPP
/// bundle builder). An engine proof file (engine/verify-core's layout: `HZE1`, the proof's length u32 LE, the proof,
/// then the journal), by its framing alone.
pub fn proof_journal(file: &[u8]) -> Result<Journal, String> {
    if !is_engine_proof(file) {
        return Err("not an engine proof file (HZE1)".into());
    }
    let n = file.get(4..8).map(|b| u32::from_le_bytes(b.try_into().unwrap()) as usize).ok_or("engine proof: truncated")?;
    let rest = &file[8..];
    if n == 0 || n > rest.len() {
        return Err("engine proof: the proof length runs past the file".into());
    }
    Ok(Journal::new(rest[n..].to_vec()))
}

/// [`verify`] for an engine (OpenVM) proof file: steps 1 and 8 by OpenVM's verifier under the pinned key (the STARK,
/// the image id recomputed from the key, the public values = SHA-256(journal)), then the same statement checks.
pub fn verify_engine(inp: &Inputs, key: &EngineKey) -> Report {
    let mut rep = Report { checks: Vec::new(), state: None, verdict: Verdict::Fail, low_work: false, undo_from: pin::NO_UNDO, caller_image: false, image_capped: false };
    let m = inp.image.method_id();
    let journal = match engine_front(inp, &m, key, &mut rep) {
        Some(j) => j,
        None => return rep,
    };
    statement_checks(inp, &m, &journal, rep)
}

/// Steps 1 and 8 for an engine proof file. Returns the journal only when the proof verified: unlike a RISC Zero
/// receipt, whose journal is part of the proof object, the file's journal is just bytes next to the proof until the
/// public values are checked against it.
fn engine_front(inp: &Inputs, m: &[u8; 32], key: &EngineKey, rep: &mut Report) -> Option<Journal> {
    if let Err(e) = hazync_engine_verify::unpack(inp.receipt) {
        rep.check(false, format!("the file is an engine proof ({e})"));
        return None;
    }
    let r = engine_proof_journal(inp.receipt, key, m);
    let ok = rep.check(r.is_ok(), format!("engine proof verifies against image {} ({}) under the pinned key {}{}",
                       inp.image.method_id_hex, inp.image.network, hex(&key.pin),
                       r.as_ref().err().map(|e| format!(": {e}")).unwrap_or_default()));
    if ok && !inp.image.is_published() {
        rep.checks.push((true, image_note("core image", inp.image.method_id_hex, inp.image.own_build)));
        rep.caller_image = inp.image.caps_verdict();
    } else if ok {
        rep.checks.push((true, published_image_note("core image", inp.image.method_id_hex)));
    }
    if ok { r.ok() } else { None }
}

/// The line every reader adds for a PUBLISHED image (reproduce/engine-release.tsv, built into the reader since the Stage 4
/// freeze): where the id came from, as [`caller_image_note`] says it for one the caller named (review R3-4 M1).
pub fn published_image_note(what: &str, id_hex: &str) -> String {
    format!("the {what} {} is the published one, built into this checker", id_hex.to_lowercase())
}

/// The line every reader adds for an image id the CALLER named rather than one built into the reader (review R3-4 M1):
/// the reader cannot know which code such an id stands for, so the verdict is capped at DEMO (decided 29.11.2026)
/// unless the caller states they built it ([`own_image_note`]). `what`: "core image", "hints image", ...
pub fn caller_image_note(what: &str, id_hex: &str) -> String {
    format!("the {what} {} is one you named, not a published one: this checker does not know its code, so the verdict is \
at most DEMO; if you built it yourself, say so ({OWN_IMAGE_HOW}) for the verdicts of a published one", id_hex.to_lowercase())
}

/// How a caller states it built the images it names: the CLIs' flag, the C ABIs' bit, the WASM frames' last chunk.
pub const OWN_IMAGE_HOW: &str = "--own-image; the C ABI's own-image bit 0x80, the WASM frame's own-image chunk";

/// The C ABIs' own-image bit, ORed into the network argument (into `format` for the hints C ABI, whose network is a
/// string): the caller built the images it names on that call itself ([`Image::as_own_build`]). An older library
/// refuses the bit (an unknown network or format: FAIL), never ignores it.
pub const OWN_IMAGE_BIT: u8 = 0x80;

/// The WASM frames' own-image chunk, read as the frame's LAST chunk (after every optional one, which a caller then gives
/// empty): absent or empty, or the single byte 0, for no statement; the single byte 1 for "I built the images I name on
/// this call myself". Anything else is refused, so a malformed frame never reads as either.
pub fn own_image_chunk(c: &[u8]) -> Result<bool, String> {
    match c {
        [] | [0] => Ok(false),
        [1] => Ok(true),
        _ => Err("the own-image chunk is one byte, 0 or 1".into()),
    }
}

/// The line for a caller-named image the caller stated it built itself (`--own-image`): not capped.
pub fn own_image_note(what: &str, id_hex: &str) -> String {
    format!("the {what} {} is an image you built yourself (--own-image): verdicts as for a published one", id_hex.to_lowercase())
}

/// [`own_image_note`] when `own`, else [`caller_image_note`]: the line for a caller-named image.
pub fn image_note(what: &str, id_hex: &str, own: bool) -> String {
    if own { own_image_note(what, id_hex) } else { caller_image_note(what, id_hex) }
}

/// The verdict line's reason under the cap: what a CLI / C ABI / WASM module says for a DEMO that is DEMO only because
/// of it ([`OWN_IMAGE_HOW`] spelled out, so it can be a `&'static str`).
pub const CAPPED_REASON: &str = "under an image you named, not a published one: at most DEMO (the reader does not know its \
code); if you built it yourself, say so (--own-image; the C ABI's own-image bit 0x80, the WASM frame's own-image chunk)";

/// [`CAPPED_REASON`] as a String.
pub fn capped_reason() -> String {
    CAPPED_REASON.to_string()
}

/// Any engine proof file (a core proof or a zAPP's) checked against image `image_id` under the pinned `key`: the
/// journal when it verifies (OpenVM's STARK under the pinned key, the image id from the key, the public values =
/// SHA-256(journal)), else why not. What engine/VERIFIER.md calls the engine front, for callers with their own
/// statement type (the header-chain zAPP).
pub fn engine_proof_journal(file: &[u8], key: &EngineKey, image_id: &[u8]) -> Result<Journal, String> {
    use hazync_engine_verify as ev;
    let (proof, journal) = ev::unpack(file).map_err(|e| e.to_string())?;
    ev::verify_full_bytes(key.bytes, &key.pin, proof, journal, image_id).map_err(|e| e.to_string())?;
    Ok(Journal::new(journal.to_vec()))
}

/// The journal decoded as `T` (the guests' word encoding, hazync-journal). Its `from_slice` PANICS on a byte length
/// that is not a whole number of words when the bytes are word-aligned ("failed to cast or read slice as [u32]"), so
/// the length is checked first.
pub fn decode_journal<T: serde::de::DeserializeOwned>(j: &Journal) -> Result<T, String> {
    if j.bytes.len() % 4 != 0 {
        return Err(format!("the journal is {} bytes, not whole words", j.bytes.len()));
    }
    j.decode().map_err(|e| e.to_string())
}

/// Checks a proof file against the image record `inp.image`: an engine (OpenVM) proof under the key the record holds
/// (published, or the reader's own build's, [`Image::with_pinned_engine_key`]), then steps 2-12. Anything else is a FAIL with
/// the reason: a RISC Zero receipt (v0.27.1's verifier checks those), a record with no image, or no key.
pub fn verify(inp: &Inputs) -> Report {
    let mut rep = Report { checks: Vec::new(), state: None, verdict: Verdict::Fail, low_work: false, undo_from: pin::NO_UNDO, caller_image: false, image_capped: false };
    if !is_engine_proof(inp.receipt) {
        rep.check(false, "the file is an engine (OpenVM) proof (HZE1); a RISC Zero receipt is checked with v0.27.1's verifier");
        return rep;
    }
    if !inp.image.has_image() {
        rep.check(false, format!("no engine image is published for {} yet: give the image id and its key", inp.image.network));
        return rep;
    }
    let Some(k) = inp.image.engine_key else {
        rep.check(false, format!("image {} ({}) has no engine verifying key: give that build's key", inp.image.method_id_hex,
                                 inp.image.network));
        return rep;
    };
    let Some(pin) = hex32(k.pin_hex) else {
        rep.check(false, "the image's engine key pin is not 64 hex digits");
        return rep;
    };
    verify_engine(inp, &EngineKey { bytes: k.bytes, pin })
}

/// Steps 2-12, which do not depend on the prover: the journal (from a verified proof of image `m`) as the image's
/// ChainState, and everything checked on it (engine/VERIFIER.md). `rep` already holds the proof's own checks.
fn statement_checks(inp: &Inputs, m: &[u8; 32], journal: &Journal, mut rep: Report) -> Report {
    let m = *m;
    // Step 2: the journal is this image's ChainState.
    let cs: ChainState = match decode_journal(journal) {
        Ok(c) => c,
        Err(e) => {
            rep.check(false, format!("journal is a ChainState ({e})"));
            return rep;
        }
    };
    // Every path checked below in the node format this proof's roots are in (format 1 before 26.11.2026, COINLOG.md §2).
    libzync::coinlog::use_format_of(cs.profile);
    // A later version only appends fields (HANDOVER.md §2), so this reader checks the prefix it knows.
    rep.check(cs.kind == KIND_CHAIN && cs.version >= CHAIN_STATE_VERSION && cs.self_id == words(&m),
              format!("journal is a ChainState v{} committed by this image (kind, version, self_id)", cs.version));

    // Step 9: what the image checked.
    rep.check(cs.profile == inp.image.profile, format!("profile 0x{:x} == 0x{:x} ({})", cs.profile,
              inp.image.profile, describe_profile(cs.profile)));

    // Step 11: time-too-new on this verifier's clock.
    rep.check(cs.max_time as u64 <= inp.now.saturating_add(MAX_FUTURE_BLOCK_TIME), format!(
        "time-too-new: largest block time {} <= this clock {} + {} s", cs.max_time, inp.now, MAX_FUTURE_BLOCK_TIME));

    // The block forest: one leaf per block, in the shape that leaf count forces.
    let shape = (0..64).all(|i| ((cs.block_leaves >> i) & 1 == 1) == cs.block_roots.get(i).copied().flatten().is_some());
    rep.check(cs.block_leaves == cs.height as u64 + 1 && shape,
              format!("block forest has one leaf per block ({} leaves at height {})", cs.block_leaves, cs.height));

    // The lineage: an image can only ever commit zero or its own pinned list. A list the reader did not state fails.
    let full = lineage_of(inp.image.lineage);
    rep.check(cs.lineage == [0; 32] || cs.lineage == full, format!("lineage {} is this image's ({} handover(s) stated)",
              hex(&cs.lineage), inp.image.lineage.len()));
    // The block-leaf format by height: a zero lineage = this image proved every block; else its stated list.
    rep.undo_from = undo_from_of(&words(&m), if cs.lineage == [0; 32] { &[] } else { inp.image.lineage });

    // Step 3: anchored at genesis (or at the supplied state, which can only ever give Demo).
    let (want, what) = match &inp.anchor {
        None => (hex32(inp.image.genesis_anchor_hex).unwrap_or([0xff; 32]), "genesis".to_string()),
        Some(a) => (anchor_id(a), format!("the GIVEN anchor at height {} -- NOT genesis", a.height)),
    };
    rep.check(cs.anchor_id == want, format!("anchor_id is {what}"));

    // The coin log is sound at every block: nothing to close at H. A design-B image (a SwiftSync hints file closed
    // the commitment at H) is retired: its proofs are not checked.
    rep.check(inp.image.profile & PROFILE_COINLOG != 0, "the image keeps its coins in the coin log (design B, the hints-file images, is retired)");
    // The live-coin hash (bit 6) and the trie root (bit 5), or zero without them.
    if inp.image.profile & PROFILE_UTXOHASH == 0 {
        rep.check(cs.live_set == 0 && cs.live_hash == [0; 16], "live-coin hash unused in this image (live_set == 0)");
    }
    if inp.image.profile & PROFILE_TRIE == 0 {
        rep.check(cs.trie_root == [0; 32], "trie root unused in this image (trie_root == 0)");
    }
    // Not a failed check: the chain may be valid, it just does not carry the work that makes it the network's chain.
    let enough_work = work_at_least(&cs.cum_work, inp.image.min_work_hex);
    rep.checks.push((true, format!("cum_work 0x{} {} Core's nMinimumChainWork 0x{}{}", work_be_hex(&cs.cum_work),
        if enough_work { ">=" } else { "<" }, inp.image.min_work_hex,
        if enough_work { "" } else { " -- a valid chain, but NOT shown to be the network's: verdict at best PROVEN FROM GENESIS (DEMO from an anchor or under a caller-named image)" })));
    let past_checkpoint = cs.height >= inp.image.checkpoint_height;
    rep.checks.push((true, format!("height {} {} the image's checkpoint height {}{}", cs.height,
        if past_checkpoint { ">=" } else { "<" }, inp.image.checkpoint_height,
        if past_checkpoint { ": the chain contains the pinned checkpoint block" } else { " -- the pinned checkpoint is not reached: verdict at best PROVEN FROM GENESIS (DEMO from an anchor or under a caller-named image)" })));
    let enough_work = enough_work && past_checkpoint;
    rep.low_work = !enough_work;
    // The tip is not compared here: no source is given to `verify`. A valid chain is TIP UNCHECKED until a reader
    // judges its tip against a source ([`judge_tip`], [`Verdict::judge`]).
    let v = if rep.failed() {
        Verdict::Fail
    } else if inp.anchor.is_some() || !enough_work {
        Verdict::Demo
    } else {
        Verdict::TipUnchecked
    };
    // capped at DEMO under a caller-named image without --own-image (engine_front set caller_image)
    rep.set_verdict(v);
    // from genesis on a published image, the work or the checkpoint its only shortfall: PROVEN FROM GENESIS TO H
    rep.verdict = rep.verdict.or_genesis(genesis_shortfall(inp.anchor.is_some(), rep.caller_image, rep.low_work, cs.height));
    rep.state = Some(cs);
    rep
}

/// The core verdict's PROVEN FROM GENESIS case (decided 01.12.2026): `Some(height)` only for a chain from genesis (no
/// supplied anchor), under an image that is not caller-named, whose one shortfall is the work or the checkpoint; what
/// [`verify`] passes to [`Verdict::or_genesis`]. An anchored start, a caller-named image or enough work: None (DEMO,
/// the cap's DEMO, or the tip's verdict, as before).
pub fn genesis_shortfall(anchored: bool, caller_image: bool, low_work: bool, height: u32) -> Option<u32> {
    (!anchored && !caller_image && low_work).then_some(height)
}

pub fn describe_profile(p: u32) -> String {
    format!("{}, {}, {}{}",
            if p & PROFILE_LIBZYNC != 0 { "libzync" } else { "canonical" },
            if p & PROFILE_ASSUMEVALID != 0 { "ASSUMEVALID: scripts and signatures NOT checked" } else { "scripts checked" },
            if p & PROFILE_SIGNET != 0 { "signet" } else if p & 8 != 0 { "regtest" } else { "mainnet" },
            if p & PROFILE_COINLOG != 0 { ", coin log" } else { "" })
        + if p & PROFILE_TRIE != 0 { ", counting trie" } else { "" }
        + if p & PROFILE_UTXOHASH != 0 { ", live-coin hash" } else { "" }
        + if p & PROFILE_NODE2 != 0 { ", node format 2" } else { "" }
}

/// cum_work as 64 hex digits big-endian (chainwork as Core prints it).
pub fn work_be_hex(w: &[u8; 32]) -> String {
    let mut r = *w;
    r.reverse();
    hex(&r)
}

/// cum_work (32 bytes little-endian) >= a big-endian hex threshold.
pub fn work_at_least(w: &[u8; 32], min_be_hex: &str) -> bool {
    let Some(mut m) = hex32(min_be_hex) else { return false };
    m.reverse();
    (0..32).rev().map(|i| w[i].cmp(&m[i])).find(|o| o.is_ne()).map_or(true, |o| o.is_gt())
}

/// The network's genesis ChainState for this image (§5 step 3).
pub fn genesis_anchor(img: &Image) -> ChainState {
    let mut tip = hex32(img.genesis_hash_hex).expect("IMAGES holds valid hex");
    tip.reverse();
    ChainState {
        kind: KIND_CHAIN,
        version: CHAIN_STATE_VERSION,
        tip_hash: tip,
        utxo_roots: vec![None],
        utxo_leaves: 0,
        utxo_value: 0,
        cum_work: {
            let mut w = [0u8; 32];
            w[..16].copy_from_slice(&img.genesis_work.to_le_bytes());
            w
        },
        height: 0,
        prev_nbits: img.genesis_bits,
        prev_time: img.genesis_time,
        epoch_start: img.genesis_time,
        recent_times: vec![img.genesis_time],
        anchor_id: [0; 32],
        // Zero, not this image: anchor_id must stay the same across a handover (HANDOVER.md).
        self_id: [0; 8],
        live_set: 0,
        live_hash: [0; 16],
        trie_root: [0; 32],
        smt_root: empty_smt_root(),
        max_time: img.genesis_time,
        profile: 0,
        block_roots: vec![Some(block_leaf(&tip, 0, &utxo_state(0, 0, &[])))],
        block_leaves: 1,
        lineage: [0; 32],
    }
}

/// The guest's link digest of a state: dsha256 of its journal encoding with `anchor_id` zeroed. What the guest commits
/// as `anchor_id` after a base step on it (ROADMAP H-B). The genesis state's anchor_id is zero: unchanged for it.
pub fn anchor_id(s: &ChainState) -> [u8; 32] {
    use sha2::{Digest as _, Sha256};
    let mut z = s.clone();
    z.anchor_id = [0; 32];
    let words = hazync_journal::serde::to_vec(&z).expect("ChainState serialises");
    let bytes: Vec<u8> = words.iter().flat_map(|w| w.to_le_bytes()).collect();
    Sha256::digest(Sha256::digest(bytes)).into()
}

/// The empty coinbase-SMT root: e_0 = 0^32, e_{d+1} = SHA-256(0x11 ‖ e_d ‖ e_d), 256 levels.
pub fn empty_smt_root() -> [u8; 32] {
    use sha2::{Digest as _, Sha256};
    let mut e = [0u8; 32];
    for _ in 0..256 {
        let mut h = Sha256::new();
        h.update([0x11]);
        h.update(e);
        h.update(e);
        e = h.finalize().into();
    }
    e
}

/// An image id (32 bytes) in the guest's u32x8 form.
pub fn words(d: &[u8; 32]) -> [u32; 8] {
    hazync_journal::id_words(d)
}

/// An image id as printed (32 bytes) in the guest's u32x8 form.
pub fn image_words(id: [u8; 32]) -> [u32; 8] {
    words(&id)
}

pub fn hex(b: &[u8]) -> String {
    b.iter().map(|x| format!("{x:02x}")).collect()
}

pub fn hex32(s: &str) -> Option<[u8; 32]> {
    // hex digits only: from_str_radix also takes a leading '+', so the printed string could differ from the bytes
    if s.len() != 64 || !s.bytes().all(|b| b.is_ascii_hexdigit()) {
        return None;
    }
    let mut out = [0u8; 32];
    for (i, o) in out.iter_mut().enumerate() {
        *o = u8::from_str_radix(s.get(2 * i..2 * i + 2)?, 16).ok()?;
    }
    Some(out)
}

/// `--expect <height>:<hash>`: the height and the hash, lowercased. None unless the height is canonical decimal (digits
/// only, no sign, no leading zero: `+200` and `0200` are refused, as `u32::parse` alone would read them as 200) and the
/// hash is exactly 64 hex digits (either case: a hash a person copied).
pub fn parse_expect(e: &str) -> Option<(u32, String)> {
    let (h, x) = e.split_once(':')?;
    let x = x.to_lowercase();
    (canonical_decimal(h) && x.len() == 64 && x.bytes().all(|b| b.is_ascii_hexdigit())).then_some((h.parse().ok()?, x))
}

/// A height as a person writes it: digits only, no sign, no leading zero ("0" itself is fine). What every `expect`
/// height is checked with before it is parsed (`u32::parse` / `i64::parse` alone take `+200` and `0200`).
pub fn canonical_decimal(h: &str) -> bool {
    !h.is_empty() && h.bytes().all(|b| b.is_ascii_digit()) && (h == "0" || !h.starts_with('0'))
}

/// Chain identity (SWIFTSYNC_PROOFS.md step 7): `claimed` (display order, as `getblockhash` prints it) is the block at
/// `claimed_height`, and the proof's tip is `tip` (internal order) at `height`. Only the tip can be checked.
pub fn identity_matches(claimed_height: u32, claimed: &str, height: u32, tip: &[u8; 32]) -> bool {
    let mut r = *tip;
    r.reverse();
    let shown: String = r.iter().map(|b| format!("{b:02x}")).collect();
    claimed_height == height && claimed.len() == 64 && claimed == shown
}

/// A coin fact (docs/libzync/ZYNCAPPS.md §8): what `zync-path coin` writes and `swiftsync-verify --coin` checks against
/// a verified tip proof. Hashes are hex, internal byte order. Unknown fields are refused, as for every fact type
/// ([`TrieFact`] says why and what it means for adding one).
#[derive(Serialize, Deserialize, Clone, Debug)]
#[serde(deny_unknown_fields)]
pub struct CoinFact {
    /// The height whose coin state the fact is about: the proof's tip, or an earlier block opened through the forest.
    pub at: u32,
    /// The coin's position in the coin log (birth order).
    pub pos: u64,
    /// The coin's unspent leaf (UTREEXO_FORMAT.md §2).
    pub coin: String,
    /// (height, tx position, input) of the spend, if the coin was spent by `at`.
    pub spent_by: Option<(u32, u32, u32)>,
    /// The coin's path in the log at `at`, bottom-up.
    pub path: Vec<String>,
    /// The coin log after `at`: leaf count, live value, roots (index = level). Unused when `at` is the tip.
    pub log_leaves: u64,
    pub log_value: u64,
    pub log_roots: Vec<Option<String>>,
    /// When `at` is below the tip: the block at `at` (hash) and its path in the tip's block forest.
    pub block: Option<(String, Vec<String>)>,
    /// With `block`, for a block whose leaf commits one: its undo hash, hex (docs/libzync/UNDO.md).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub block_undo: Option<String>,
    /// The coin `coin` is the leaf OF: its fields, from the caller's own coin or from the server (either is sound: a
    /// flipped leaf can never equal a coin leaf, so a lying preimage simply fails). Required for an UNSPENT answer: the check proves only that a 32-byte value is the log's leaf at `pos`,
    /// and once a coin is spent that leaf is its spent-leaf hash, which an UNSPENT check cannot tell from a coin leaf
    /// (round 11). A SPENT answer is bound already (the spent leaf hashes `coin` with the spender). A journey
    /// (CoinJourney, from the creating transaction) binds the coin without this.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub preimage: Option<CoinPreimage>,
}

/// The fields a coin leaf commits (UTREEXO_FORMAT.md §2; libzync::facts::coin_leaf). Unknown fields are refused.
#[derive(Serialize, Deserialize, Clone, Debug)]
#[serde(deny_unknown_fields)]
pub struct CoinPreimage {
    /// as block explorers print it
    pub txid: String,
    pub vout: u32,
    pub value: u64,
    /// hex
    pub script_pubkey: String,
    /// the block that created the coin
    pub height: u32,
    pub coinbase: bool,
    /// tracked by the BIP30 tree (UTREEXO_FORMAT.md §2a)
    pub tracked: bool,
    /// the median time past of the creating block's parent
    pub creation_mtp: u32,
}

fn hexes(v: &[String]) -> Option<Vec<[u8; 32]>> {
    v.iter().map(|x| hex32(&x.to_lowercase())).collect()
}

/// Checks a coin fact against a state that passed [`verify`] (and must be a coin-log chain). Ok: one line saying what
/// it proves.
pub fn check_coin_fact(cs: &ChainState, undo_from: u32, f: &CoinFact) -> Result<String, String> {
    libzync::coinlog::use_format_of(cs.profile);   // this proof's node format (COINLOG.md §2)
    // the coin the leaf is of (round 11): required for UNSPENT, checked whenever given
    let coin = hex32(&f.coin.to_lowercase()).ok_or("coin: not 64 hex digits")?;
    let bound = match &f.preimage {
        Some(p) => {
            let mut t = hex32(&p.txid.to_lowercase()).ok_or("preimage txid: not 64 hex digits")?;
            t.reverse();
            let spk = unhex(&p.script_pubkey).ok_or("preimage script_pubkey: not hex")?;
            let leaf = libzync::facts::coin_leaf(&t, p.vout, p.value, &spk, p.height, p.coinbase, p.tracked, p.creation_mtp);
            if leaf != coin { return Err("coin: not the leaf of the coin in `preimage`".into()); }
            true
        }
        None => false,
    };
    if f.spent_by.is_none() && !bound {
        return Err("an UNSPENT answer needs the coin it is about (`preimage`, from your own coin, or a journey): a spent coin's flipped leaf passes the position check too".into());
    }
    coin_fact_position(cs, undo_from, f)
}

/// The position half of [`check_coin_fact`]: `coin` is the log's leaf at `pos` (unspent) or flipped by `spent_by`, in
/// the state at `at`. It does NOT say `coin` is a coin's leaf; the caller binds that (preimage or journey).
fn coin_fact_position(cs: &ChainState, undo_from: u32, f: &CoinFact) -> Result<String, String> {
    libzync::coinlog::use_format_of(cs.profile);   // this proof's node format (COINLOG.md §2)
    if cs.profile & PROFILE_COINLOG == 0 {
        return Err("the proof is not a coin-log chain: coin facts need the coin log".into());
    }
    let coin = hex32(&f.coin.to_lowercase()).ok_or("coin: not 64 hex digits")?;
    let path = hexes(&f.path).ok_or("path: not 64-hex-digit hashes")?;
    let (roots, n, block_line) = if f.at == cs.height {
        if f.block.is_some() || f.block_undo.is_some() {
            return Err("a fact at the tip carries no block opening".into());
        }
        (cs.utxo_roots.clone(), cs.utxo_leaves, String::new())
    } else if f.at < cs.height {
        let roots: Vec<Option<[u8; 32]>> = f.log_roots.iter()
            .map(|r| r.as_ref().map(|x| hex32(&x.to_lowercase()).ok_or("log_roots: not 64 hex digits")).transpose())
            .collect::<Result<_, _>>()?;
        let (bh, bp) = f.block.as_ref().ok_or("a fact below the tip needs the block opening")?;
        let bh = hex32(&bh.to_lowercase()).ok_or("block hash: not 64 hex digits")?;
        let bp = hexes(bp).ok_or("block path: not 64-hex-digit hashes")?;
        let state = utxo_state(f.log_leaves, f.log_value, &roots);
        let undo = f.block_undo.as_ref().map(|u| hex32(&u.to_lowercase()).ok_or("block_undo: not 64 hex digits")).transpose()?;
        if (f.at >= undo_from) != undo.is_some() {
            return Err(undo_rule(undo_from, f.at));
        }
        if !block_in_chain(cs, undo_from, f.at, &bh, &state, undo.as_ref(), &bp) {
            return Err(format!("block {} with that coin state{} is not in the proof's block forest", f.at,
                               if undo.is_some() { " and undo hash" } else { "" }));
        }
        let mut d = bh;
        d.reverse();
        (roots, f.log_leaves, format!(" (block {} {}{}, in the proof's chain to {})", f.at, hex(&d),
                                      undo.map(|u| format!(", undo hash {}", hex(&u))).unwrap_or_default(), cs.height))
    } else {
        return Err(format!("at {} is above the proof's tip {}", f.at, cs.height));
    };
    let roots = normalize_roots(roots);
    match f.spent_by {
        None if libzync::facts::coin_unspent(&roots, n, f.pos, &coin, &path) =>
            Ok(format!("coin {}{} at log position {} is UNSPENT at height {}{block_line}", f.coin,
                       f.preimage.as_ref().map(|p| format!(" ({}:{})", p.txid, p.vout)).unwrap_or_default(), f.pos, f.at)),
        Some((h, t, v)) if h <= f.at && libzync::facts::coin_spent_by(&roots, n, f.pos, &coin, h, t, v, &path) =>
            Ok(format!("coin {} at log position {} was SPENT at height {h} by transaction {t} input {v} (state at {}){block_line}", f.coin, f.pos, f.at)),
        _ => Err(format!("coin {} is not at log position {} in the state it names", f.coin, f.pos)),
    }
}

/// A counting-trie fact (E2): a question about the proof's TIP and the trie proof that answers it (libzync::trie_fact).
/// `zync-path trie ...` writes one from a run's `state_<h>.trie`; `swiftsync-verify --trie` checks it.
/// An unknown field is refused, not ignored, here and in every fact type it carries or sits beside ([`TxFact`],
/// [`CoinFact`], [`CoinPreimage`], [`CoinJourney`]) and in the facts wrapper ([`check_facts_wrapper`]): a misspelled
/// `expect` ("expected", "Expect") would otherwise turn a claim into a question that cannot fail, and a misspelled
/// `origin` would read as no origin. Every producer (`zync-path`, zync-serve) serialises these structs, so it writes
/// only these fields.
/// ⛔ So a NEW field is a breaking change for old verifiers: they refuse a fact that carries it. Ship the verifiers
/// (CLI, C ABI, the published WASM) that know the field before any producer writes it.
#[derive(Serialize, Deserialize, Clone, Debug)]
#[serde(deny_unknown_fields)]
pub struct TrieFact {
    /// "coin" (unspent / spent by / absent), "balance" (unspent count and value) or "history" (every coin ever paid)
    pub kind: String,
    /// The proof's tip the fact is about.
    pub at: u32,
    /// The output script, hex.
    pub script_pubkey: String,
    /// For "coin": the txid as block explorers print it, and the output index.
    #[serde(default)]
    pub txid: Option<String>,
    #[serde(default)]
    pub vout: Option<u32>,
    /// The trie pruned to the question, as little-endian u32 words, hex.
    pub proof: String,
    /// The CLAIMED answer, which the check must reproduce or refuse ([`trie_verdict`]): for "coin" `absent`,
    /// `unspent:<sat>` or `spent:<sat>:<height>:<tx>:<input>`; for "balance" / "history" `never` or `<count>:<sat>`.
    /// Without it the fact is a question: the check states the answer but cannot refuse it (the C ABI demands it).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub expect: Option<String>,
    /// For "coin" answers UNSPENT or SPENT: the creating transaction ([`TxFact`]), required. The trie's coin key is the
    /// txid with the output index XORed into its first 4 bytes (the guest's `okey`), so (txid, vout) and
    /// (txid ^ d, vout ^ d) share a key: alone, a trie leaf does not show WHICH outpoint it is. The transaction, in a
    /// proven block, with this txid and an output at `vout` paying this script this value, does (an alias would need a
    /// real transaction whose txid is another's with its first 4 bytes changed). An ABSENT answer needs none: no key,
    /// no coin with that outpoint (cold review 11-06).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub origin: Option<TxFact>,
}

/// The keys the facts JSON of the C ABI and the WASM may have (`{"coins": [...], "journeys": [...], "tries": [...]}`).
/// Any other key, or a value that is not an object, is refused, not ignored: `{"trie": [...]}` would otherwise check
/// ZERO facts and the verdict would stand on the proof alone. `expect` passes here so that the caller's own refusal of
/// it (the trusted tip is never the fact server's word) is the message given.
pub fn check_facts_wrapper(v: &serde_json::Value) -> Result<(), String> {
    let o = v.as_object().ok_or("facts JSON: not an object ({\"coins\": [...], \"journeys\": [...], \"tries\": [...]})")?;
    match o.keys().find(|k| !["coins", "journeys", "tries", "supplies", "expect"].contains(&k.as_str())) {
        Some(k) => Err(format!("facts JSON: unknown key {k:?} (the keys are coins, journeys, tries and supplies)")),
        None => Ok(()),
    }
}

/// The canonical answer token of a coin state (see [`TrieFact::expect`]).
pub fn coin_verdict(s: &libzync::trie_fact::CoinState) -> String {
    use libzync::trie_fact::CoinState::*;
    match s {
        Absent => "absent".into(),
        Unspent { value } => format!("unspent:{value}"),
        Spent { value, by } => format!("spent:{value}:{}:{}:{}", by.height, by.tx, by.vin),
    }
}

/// The canonical answer token of a balance (see [`TrieFact::expect`]).
pub fn balance_verdict(b: Option<(u64, u64)>) -> String {
    match b { None => "never".into(), Some((c, v)) => format!("{c}:{v}") }
}

fn coin_state_line(s: &libzync::trie_fact::CoinState) -> String {
    use libzync::trie_fact::CoinState::*;
    match s {
        Absent => "ABSENT (no coin with this outpoint was ever paid to THIS script; the trie never files unspendable outputs or the genesis coinbase)".into(),
        Unspent { value } => format!("UNSPENT, {value} sat"),
        Spent { value, by } => format!("SPENT at height {} by transaction {} input {}, {value} sat", by.height, by.tx, by.vin),
    }
}

/// Checks a trie fact against a state that passed [`verify`] (and is a trie chain): its proof holds and, when it claims
/// an answer (`expect`), the proof gives that answer. Ok: what it proves.
pub fn check_trie_fact(cs: &ChainState, undo_from: u32, f: &TrieFact) -> Result<String, String> {
    libzync::coinlog::use_format_of(cs.profile);   // this proof's node format (COINLOG.md §2)
    let (got, line) = trie_verdict(cs, undo_from, f)?;
    match &f.expect {
        Some(want) if *want != got => Err(format!("the fact claims {want:?}, its proof gives {got:?}: {line}")),
        _ => Ok(line),
    }
}

/// The answer a trie fact's proof gives, as its token, and the line saying what it proves. Err: the proof does not hold.
pub fn trie_verdict(cs: &ChainState, undo_from: u32, f: &TrieFact) -> Result<(String, String), String> {
    libzync::coinlog::use_format_of(cs.profile);   // this proof's node format (COINLOG.md §2)
    use libzync::trie_fact as tf;
    if cs.profile & PROFILE_TRIE == 0 {
        return Err("the proof is not a counting-trie chain".into());
    }
    if f.at != cs.height {
        return Err(format!("the fact is about height {}, the proof's tip is {} (trie facts are at the tip)", f.at, cs.height));
    }
    let spk = unhex(&f.script_pubkey).ok_or("script_pubkey: not hex")?;
    let pb = unhex(&f.proof).ok_or("proof: not hex")?;
    if pb.len() % 4 != 0 { return Err("proof: not whole words".into()); }
    let proof: Vec<u32> = pb.chunks_exact(4).map(|c| u32::from_le_bytes(c.try_into().unwrap())).collect();
    let root = libzync::coinlog::w_of(&cs.trie_root);
    let e = |x: tf::FactErr| format!("the trie proof does not hold against the proof's trie root ({x:?})");
    let sh = tf::script_hash(&spk);
    match f.kind.as_str() {
        "coin" => {
            let tx = f.txid.as_deref().and_then(|t| hex32(&t.to_lowercase())).ok_or("coin: txid (64 hex digits)")?;
            let mut txid = tx;
            txid.reverse();
            let vout = f.vout.ok_or("coin: vout")?;
            let s = tf::coin(&proof, &root, &tf::coin_key(&spk, &txid, vout)).map_err(e)?;
            // A coin the trie holds: bind the outpoint to a real transaction (see TrieFact::origin).
            let value = match &s { tf::CoinState::Absent => None,
                                    tf::CoinState::Unspent { value } | tf::CoinState::Spent { value, .. } => Some(*value) };
            if let Some(value) = value {
                let o = f.origin.as_ref().ok_or("coin: the trie holds a coin under this key, but which outpoint it is needs the creating transaction (`origin`, a tx fact)")?;
                let (otxid, view) = check_tx_fact(cs, undo_from, o).map_err(|x| format!("origin: {x}"))?;
                if otxid != txid { return Err("origin: that transaction's txid is not this coin's".into()); }
                match view.outputs.get(vout as usize) {
                    Some((v, script)) if *v == value && *script == spk => {}
                    Some(_) => return Err(format!("origin: output {vout} does not pay this script {value} sat")),
                    None => return Err(format!("origin: the transaction has no output {vout}")),
                }
            }
            Ok((coin_verdict(&s), format!("coin {}:{vout} to script {} is {} at height {}", f.txid.as_deref().unwrap_or(""), f.script_pubkey, coin_state_line(&s), cs.height)))
        }
        "balance" => Ok(match tf::balance(&proof, &root, &sh).map_err(e)? {
            None => (balance_verdict(None), format!("script {} has NEVER been paid a spendable coin (height {})", f.script_pubkey, cs.height)),
            Some(b) => (balance_verdict(Some((b.count, b.value))),
                        format!("script {} holds {} unspent coin(s), {} sat, at height {}", f.script_pubkey, b.count, b.value, cs.height)),
        }),
        "history" => Ok(match tf::history(&proof, &root, &sh).map_err(e)? {
            None => (balance_verdict(None), format!("script {} has NEVER been paid a spendable coin (height {})", f.script_pubkey, cs.height)),
            Some((b, coins)) => {
                let spent = coins.iter().filter(|c| matches!(c.state, tf::CoinState::Spent { .. })).count();
                (balance_verdict(Some((b.count, b.value))),
                 format!("script {}: complete history at height {}: {} coin(s) ever paid, {spent} spent, {} unspent holding {} sat",
                         f.script_pubkey, cs.height, coins.len(), b.count, b.value))
            }
        }),
        k => Err(format!("kind {k:?}: want coin, balance or history")),
    }
}

/// The producer side (zync-path / zync-serve): a [`TrieFact`] from a run's trie snapshot at its tip. `txid` as explorers
/// print it. Holds no secret and proves nothing by itself: a wrong proof simply fails `check_trie_fact`.
pub fn make_trie_fact(st: &libzync::trie_store::TrieStore, kind: &str, script_pubkey: &[u8], txid: Option<&str>, vout: Option<u32>)
                      -> Result<TrieFact, String> {
    libzync::coinlog::set_node_format(2);   // a producer builds in node format 2, the engine chain's, whatever this thread last verified (review R1-4 B3)
    use libzync::trie_fact as tf;
    // the answer, from the proof itself against the store's root, goes into the fact as its claim (`expect`)
    let root = st.root();
    let fe = |x: tf::FactErr| format!("the store's own proof does not hold ({x:?})");
    let (proof, expect) = match kind {
        "coin" => {
            let mut t = txid.and_then(|t| hex32(&t.to_lowercase())).ok_or("coin: txid (64 hex digits)")?;
            t.reverse();
            let k = tf::coin_key(script_pubkey, &t, vout.ok_or("coin: vout")?);
            let p = st.prove_coins(&[k]);
            let v = coin_verdict(&tf::coin(&p, &root, &k).map_err(fe)?);
            (p, v)
        }
        "balance" => {
            let sh = tf::script_hash(script_pubkey);
            let p = st.prove_addr(&sh);
            let v = balance_verdict(tf::balance(&p, &root, &sh).map_err(fe)?.map(|b| (b.count, b.value)));
            (p, v)
        }
        "history" => {
            let sh = tf::script_hash(script_pubkey);
            let p = st.prove_history(&sh);
            let v = balance_verdict(tf::history(&p, &root, &sh).map_err(fe)?.map(|(b, _)| (b.count, b.value)));
            (p, v)
        }
        k => return Err(format!("kind {k:?}: want coin, balance or history")),
    };
    Ok(TrieFact {
        kind: kind.into(), at: st.height as u32, script_pubkey: hex(script_pubkey),
        txid: txid.map(|t| t.to_lowercase()), vout,
        proof: hex(&proof.iter().flat_map(|w| w.to_le_bytes()).collect::<Vec<u8>>()),
        expect: Some(expect),
        origin: None,
    })
}

/// Lower or upper case hex to bytes.
pub fn unhex(s: &str) -> Option<Vec<u8>> {
    if s.len() % 2 != 0 || !s.bytes().all(|b| b.is_ascii_hexdigit()) { return None; }
    (0..s.len()).step_by(2).map(|i| u8::from_str_radix(s.get(i..i + 2)?, 16).ok()).collect()
}

/// A transaction in a proven block (ZYNCAPPS.md §8): the block's header and coin state, its path in the proof's block
/// forest, and the transaction's Merkle branch. Unknown fields are refused.
#[derive(Serialize, Deserialize, Clone, Debug)]
#[serde(deny_unknown_fields)]
pub struct TxFact {
    pub height: u32,
    /// The 80-byte header, hex.
    pub header: String,
    /// The coin-state digest after this block (`utxo_state`), hex.
    pub state: String,
    /// For a block whose leaf commits one: the block's undo hash, hex (docs/libzync/UNDO.md).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub undo: Option<String>,
    pub block_path: Vec<String>,
    /// The transaction, hex, with or without witness.
    pub tx: String,
    /// Its position in the block (coinbase 0) and its Merkle branch, bottom-up.
    pub index: u32,
    pub branch: Vec<String>,
    /// The block's coinbase (hex) and ITS branch: they bind the tree's depth (libzync::facts::tx_in_block).
    pub coinbase: String,
    pub coinbase_branch: Vec<String>,
}

/// Checks that the transaction is at `index` of the block at `height` of the proven chain. Ok: its txid and parse.
pub fn check_tx_fact(cs: &ChainState, undo_from: u32, f: &TxFact) -> Result<([u8; 32], libzync::facts::TxView), String> {
    libzync::coinlog::use_format_of(cs.profile);   // this proof's node format (COINLOG.md §2)
    let header: [u8; 80] = unhex(&f.header).and_then(|h| h.try_into().ok()).ok_or("header: not 80 bytes of hex")?;
    let state = hex32(&f.state.to_lowercase()).ok_or("state: not 64 hex digits")?;
    let bp = hexes(&f.block_path).ok_or("block_path: not 64-hex-digit hashes")?;
    let hash = libzync::facts::header_hash(&header);
    let undo = f.undo.as_ref().map(|u| hex32(&u.to_lowercase()).ok_or("undo: not 64 hex digits")).transpose()?;
    if (f.height >= undo_from) != undo.is_some() {
        return Err(undo_rule(undo_from, f.height));
    }
    if !block_in_chain(cs, undo_from, f.height, &hash, &state, undo.as_ref(), &bp) {
        return Err(format!("block {} with that header and state{} is not in the proof's block forest", f.height,
                           if undo.is_some() { " and undo hash" } else { "" }));
    }
    let raw = unhex(&f.tx).ok_or("tx: not hex")?;
    let mut o = 0;
    let view = libzync::facts::parse_tx(&raw, &mut o).filter(|_| o == raw.len()).ok_or("tx: not one transaction")?;
    let br = hexes(&f.branch).ok_or("branch: not 64-hex-digit hashes")?;
    let cb = unhex(&f.coinbase).ok_or("coinbase: not hex")?;
    let cbb = hexes(&f.coinbase_branch).ok_or("coinbase_branch: not 64-hex-digit hashes")?;
    let txid = libzync::facts::tx_in_block(&header, &view.stripped, f.index, &br, &cb, &cbb)
        .ok_or_else(|| format!("tx is not at position {} of block {}", f.index, f.height))?;
    Ok((txid, view))
}

/// Bitcoin's supply after a proven block: the coin totals after block `height` (the preimage of its coin-state digest)
/// and the block's path in the proof's block forest. Checked, it shows that the unspent coins after that block hold
/// `utxo_value` satoshis, for any block the proof covers, not only its tip. Unknown fields are refused.
#[derive(Serialize, Deserialize, Clone, Debug)]
#[serde(deny_unknown_fields)]
pub struct SupplyFact {
    pub height: u32,
    /// The block's hash as block explorers print it (what its block-forest leaf commits).
    pub hash: String,
    /// The coin log's leaf count and total value (satoshis) after the block, as in [`ChainState`], and its roots: only
    /// the present ones (one per set bit of the leaf count), highest level first, as the coin-state digest takes them.
    pub utxo_leaves: u64,
    pub utxo_value: u64,
    pub utxo_roots: Vec<String>,
    /// For a block whose leaf commits one: the block's undo hash, hex (docs/libzync/UNDO.md).
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub undo: Option<String>,
    pub block_path: Vec<String>,
}

/// The producer side: a [`SupplyFact`] for block `height` of a run's history (records 0..=tip, `tip` the proof's height),
/// The proof then opens it in its block forest ([`check_supply_fact`]).
pub fn supply_fact(recs: &[libzync::history::Rec], height: u32, tip: u32) -> Result<SupplyFact, String> {
    let r = libzync::history::replay(recs, height, tip).map_err(|e| e.to_string())?;
    let (path, _) = libzync::history::block_path(&r.block_leaves, height as u64);
    let h = |b: &[u8; 32]| b.iter().map(|x| format!("{x:02x}")).collect::<String>();
    Ok(SupplyFact {
        height, hash: { let mut b = recs[height as usize].hash; b.reverse(); h(&b) },
        utxo_leaves: r.log.len(), utxo_value: r.value,
        utxo_roots: r.log.roots().iter().rev().flatten().map(h).collect(),
        undo: r.undos[height as usize].as_ref().map(h),
        block_path: path.iter().map(h).collect(),
    })
}

/// Checks a [`SupplyFact`] against a verified state. Ok: the block's hash and the satoshis in the unspent coins after it.
pub fn check_supply_fact(cs: &ChainState, undo_from: u32, f: &SupplyFact) -> Result<([u8; 32], u64), String> {
    libzync::coinlog::use_format_of(cs.profile);
    if f.height > cs.height {
        return Err(format!("block {} is above the proof's tip {}", f.height, cs.height));
    }
    let mut hash = hex32(&f.hash.to_lowercase()).ok_or("hash: not 64 hex digits")?;
    hash.reverse();
    if f.utxo_roots.len() != f.utxo_leaves.count_ones() as usize {
        return Err(format!("utxo_roots: {} given, a log of {} coins has {}", f.utxo_roots.len(), f.utxo_leaves, f.utxo_leaves.count_ones()));
    }
    let mut given = f.utxo_roots.iter().map(|x| hex32(&x.to_lowercase()).ok_or("utxo_roots: not 64 hex digits")).collect::<Result<Vec<_>, _>>()?.into_iter();
    let mut roots: Vec<Option<[u8; 32]>> = (0..64).map(|_| None).collect();
    for l in (0..64).rev() {
        if (f.utxo_leaves >> l) & 1 == 1 { roots[l] = given.next(); }
    }
    let bp = hexes(&f.block_path).ok_or("block_path: not 64-hex-digit hashes")?;
    let undo = f.undo.as_ref().map(|u| hex32(&u.to_lowercase()).ok_or("undo: not 64 hex digits")).transpose()?;
    if (f.height >= undo_from) != undo.is_some() {
        return Err(undo_rule(undo_from, f.height));
    }
    let state = utxo_state(f.utxo_leaves, f.utxo_value, &roots);
    if !block_in_chain(cs, undo_from, f.height, &hash, &state, undo.as_ref(), &bp) {
        return Err(format!("block {} with those coin totals is not in the proof's block forest", f.height));
    }
    Ok((hash, f.utxo_value))
}

/// One hop of a coin's journey: the transaction that created it, the coin's state in the log, and (if spent) the
/// transaction that spent it. `tracked` and `creation_mtp` complete the coin leaf (UTREEXO_FORMAT.md §2); a wrong
/// value gives a leaf the log does not hold, so they are checked, not trusted. Unknown fields are refused.
#[derive(Serialize, Deserialize, Clone, Debug)]
#[serde(deny_unknown_fields)]
pub struct CoinJourney {
    pub origin: TxFact,
    pub vout: u32,
    pub tracked: bool,
    pub creation_mtp: u32,
    pub fact: CoinFact,
    pub spend: Option<TxFact>,
}

pub fn check_coin_journey(cs: &ChainState, undo_from: u32, j: &CoinJourney) -> Result<String, String> {
    libzync::coinlog::use_format_of(cs.profile);   // this proof's node format (COINLOG.md §2)
    let (txid, view) = check_tx_fact(cs, undo_from, &j.origin).map_err(|e| format!("origin: {e}"))?;
    let (value, spk) = view.outputs.get(j.vout as usize).ok_or("origin: no such output")?;
    let leaf = libzync::facts::coin_leaf(&txid, j.vout, *value, spk, j.origin.height, j.origin.index == 0, j.tracked, j.creation_mtp);
    if hex(&leaf) != j.fact.coin.to_lowercase() {
        return Err("the origin output's coin leaf is not the fact's coin".into());
    }
    // the journey has already bound `coin` to the origin's output (the leaf recomputed from the transaction), so only
    // the position half is needed here (round 12: check_coin_fact's preimage rule refused every unspent journey)
    let line = coin_fact_position(cs, undo_from, &j.fact)?;
    let mut d = txid;
    d.reverse();
    let mut out = format!("{}:{} ({value} sat) created at height {} -- {line}", hex(&d), j.vout, j.origin.height);
    match (j.fact.spent_by, &j.spend) {
        (None, None) => {}
        (Some((h, t, v)), Some(sp)) => {
            let (sid, sview) = check_tx_fact(cs, undo_from, sp).map_err(|e| format!("spend: {e}"))?;
            if sp.height != h || sp.index != t {
                return Err("spend: not the transaction the log names".into());
            }
            if sview.inputs.get(v as usize) != Some(&(txid, j.vout)) {
                return Err("spend: that input does not spend this coin".into());
            }
            let mut d = sid;
            d.reverse();
            out += &format!("; spent by {} input {v}", hex(&d));
        }
        (Some(_), None) => return Err("the coin was spent: the journey needs the spending transaction".into()),
        (None, Some(_)) => return Err("the coin is unspent: a spending transaction makes no sense".into()),
    }
    Ok(out)
}

fn normalize_roots(mut r: Vec<Option<[u8; 32]>>) -> Vec<Option<[u8; 32]>> {
    while r.last() == Some(&None) {
        r.pop();
    }
    r
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Real-run check (no receipt): HAZYNC_TRIE_STATE=<state_h.json> HAZYNC_TRIE_FACTS=<fact.json>,... cargo test -- --ignored
    #[test]
    #[ignore]
    fn trie_facts_against_a_run_state() {
        let st: ChainState = serde_json::from_slice(&std::fs::read(std::env::var("HAZYNC_TRIE_STATE").unwrap()).unwrap()).unwrap();
        for p in std::env::var("HAZYNC_TRIE_FACTS").unwrap().split(',') {
            let f: TrieFact = serde_json::from_slice(&std::fs::read(p).unwrap()).unwrap();
            println!("{p}: {}", check_trie_fact(&st, pin::NO_UNDO, &f).unwrap());
        }
    }

    #[test]
    fn trie_facts_round_trip_and_refuse() {
        use libzync::trie_fact::coin_key;
        let a = b"\x00\x14aaaaaaaaaaaaaaaaaaaa".to_vec();
        let txid_disp = "11".repeat(31) + "22";
        let mut txid = hex32(&txid_disp).unwrap();
        txid.reverse();
        let sp = |h: u32| -> [u32; 8] { [h, 1, 0, 0, 0, 0, 0, 0] };
        let mut st = libzync::trie_store::TrieStore::new(true);
        st.apply(&[], &[(coin_key(&a, &txid, 0), None, 500), (coin_key(&a, &txid, 1), None, 70)]).unwrap();
        st.apply(&[(coin_key(&a, &txid, 0), sp(2))], &[]).unwrap();
        st.height = 2;
        let mut cs = genesis_anchor(&IMAGES[0]);
        cs.profile |= PROFILE_NODE2;   // a synthetic state, built in node format 2 (this thread's default)
        cs.profile |= PROFILE_COINLOG | PROFILE_TRIE;
        cs.height = 2;
        cs.trie_root = libzync::coinlog::h_of(&st.root());

        let f = make_trie_fact(&st, "coin", &a, Some(&txid_disp), Some(0)).unwrap();
        // a coin the trie HOLDS needs its creating transaction (TrieFact::origin; with one: coin_journey_end_to_end)
        assert!(check_trie_fact(&cs, pin::NO_UNDO, &f).unwrap_err().contains("origin"), "spent coin without an origin");
        let f1 = make_trie_fact(&st, "coin", &a, Some(&txid_disp), Some(1)).unwrap();
        assert!(check_trie_fact(&cs, pin::NO_UNDO, &f1).unwrap_err().contains("origin"), "unspent coin without an origin");
        let f9 = make_trie_fact(&st, "coin", &a, Some(&txid_disp), Some(9)).unwrap();
        assert!(check_trie_fact(&cs, pin::NO_UNDO, &f9).unwrap().contains("ABSENT"));
        let b = make_trie_fact(&st, "balance", &a, None, None).unwrap();
        assert!(check_trie_fact(&cs, pin::NO_UNDO, &b).unwrap().contains("1 unspent coin(s), 70 sat"));
        let hst = make_trie_fact(&st, "history", &a, None, None).unwrap();
        assert!(check_trie_fact(&cs, pin::NO_UNDO, &hst).unwrap().contains("2 coin(s) ever paid, 1 spent"));
        let n = make_trie_fact(&st, "balance", b"\x6a", None, None).unwrap();
        assert!(check_trie_fact(&cs, pin::NO_UNDO, &n).unwrap().contains("NEVER"));
        // the fact's own claim (txid / vout / script) is what is checked, not the proof's: a swapped question fails
        let mut sw = f.clone();
        sw.vout = Some(1);
        assert!(check_trie_fact(&cs, pin::NO_UNDO, &sw).is_err(), "a coin proof answers only for its own coin");
        // another root, another height, a chain without the trie: refused
        let mut c2 = cs.clone();
        c2.trie_root[0] ^= 1;
        assert!(check_trie_fact(&c2, pin::NO_UNDO, &f).is_err());
        let mut c3 = cs.clone();
        c3.height = 3;
        assert!(check_trie_fact(&c3, pin::NO_UNDO, &f).is_err());
        let mut c4 = cs.clone();
        c4.profile &= !PROFILE_TRIE;
        assert!(check_trie_fact(&c4, pin::NO_UNDO, &f).is_err());
        let mut bad = f.clone();
        bad.proof.replace_range(8..10, if &bad.proof[8..10] == "00" { "01" } else { "00" });
        assert!(check_trie_fact(&cs, pin::NO_UNDO, &bad).is_err());

        // the producer writes the answer as the claim; a false claim is refused; no claim = a question (answered)
        assert_eq!(f.expect.as_deref(), Some("spent:500:2:1:0"));
        assert_eq!(f1.expect.as_deref(), Some("unspent:70"));
        assert_eq!(f9.expect.as_deref(), Some("absent"));
        assert_eq!(b.expect.as_deref(), Some("1:70"));
        assert_eq!(hst.expect.as_deref(), Some("1:70"));
        assert_eq!(n.expect.as_deref(), Some("never"));
        // lies about an absent coin are refused by the claim check (a held coin is refused before it without an origin)
        for lie in ["unspent:500", "spent:500:2:1:1", "spent:501:2:1:0"] {
            let mut l = f9.clone();
            l.expect = Some(lie.into());
            assert!(check_trie_fact(&cs, pin::NO_UNDO, &l).unwrap_err().contains("claims"), "{lie}");
        }
        let mut l = f.clone();
        l.expect = Some("absent".into());
        assert!(check_trie_fact(&cs, pin::NO_UNDO, &l).is_err(), "a held coin claimed absent");
        let mut l = b.clone();
        l.expect = Some("1:71".into());
        assert!(check_trie_fact(&cs, pin::NO_UNDO, &l).is_err());
        let mut l = n.clone();
        l.expect = Some("0:0".into());
        assert!(check_trie_fact(&cs, pin::NO_UNDO, &l).is_err(), "never-paid is not a zero balance claim");
        let mut q = f9.clone();
        q.expect = None;
        assert!(check_trie_fact(&cs, pin::NO_UNDO, &q).unwrap().contains("ABSENT"), "a question (no claim) is answered");
        // the JSON without the field still reads (facts written before it)
        let mut j = serde_json::to_value(&q).unwrap();
        j.as_object_mut().unwrap().remove("expect");
        assert!(serde_json::from_value::<TrieFact>(j).unwrap().expect.is_none());
    }

    #[test]
    fn trie_fact_json_refuses_unknown_fields() {
        let a = b"\x00\x14aaaaaaaaaaaaaaaaaaaa".to_vec();
        let txid_disp = "11".repeat(31) + "22";
        let mut txid = hex32(&txid_disp).unwrap();
        txid.reverse();
        let mut st = libzync::trie_store::TrieStore::new(true);
        st.apply(&[], &[(libzync::trie_fact::coin_key(&a, &txid, 0), None, 500)]).unwrap();
        st.height = 1;
        // what the producers write reads back: every kind, with and without the optional fields
        for f in [make_trie_fact(&st, "coin", &a, Some(&txid_disp), Some(0)).unwrap(),
                  make_trie_fact(&st, "coin", &a, Some(&txid_disp), Some(9)).unwrap(),
                  make_trie_fact(&st, "balance", &a, None, None).unwrap(),
                  make_trie_fact(&st, "history", &a, None, None).unwrap()] {
            let s = serde_json::to_string(&f).unwrap();
            let back: TrieFact = serde_json::from_str(&s).unwrap_or_else(|e| panic!("{s}: {e}"));
            assert_eq!(serde_json::to_string(&back).unwrap(), s);
            let mut q = f.clone();
            q.expect = None;
            serde_json::from_str::<TrieFact>(&serde_json::to_string(&q).unwrap()).unwrap();
        }
        // an unknown field, at the top level, is refused: a misspelled claim must not read as no claim
        let f = make_trie_fact(&st, "coin", &a, Some(&txid_disp), Some(9)).unwrap();
        for (k, v) in [("expected", serde_json::json!("unspent:500")), ("Expect", serde_json::json!("absent")),
                       ("origins", serde_json::json!({})), ("note", serde_json::json!("hi"))] {
            let mut j = serde_json::to_value(&f).unwrap();
            j.as_object_mut().unwrap().insert(k.into(), v);
            let e = serde_json::from_value::<TrieFact>(j).unwrap_err().to_string();
            assert!(e.contains("unknown field") && e.contains(k), "{k}: {e}");
        }
    }

    #[test]
    fn coin_facts_from_history() {
        use libzync::history::{block_path, replay, Rec};
        let h = |i: u64| -> [u8; 32] { sha256(&i.to_le_bytes()) };
        let recs = vec![
            Rec { height: 0, hash: h(1000), value: 0, flips: vec![], appends: vec![], undo: None },
            Rec { height: 1, hash: h(1001), value: 30, flips: vec![], appends: vec![h(0), h(1), h(2)], undo: None },
            Rec { height: 2, hash: h(1002), value: 40, flips: vec![(1, 1, 0)], appends: vec![h(3), h(4)], undo: None },
            Rec { height: 3, hash: h(1003), value: 35, flips: vec![(0, 1, 2)], appends: vec![h(5)], undo: None },
        ];
        let tip = replay(&recs, 3, 3).unwrap();
        let mut cs = genesis_anchor(&IMAGES[0]);
        cs.profile |= PROFILE_NODE2;   // a synthetic state, built in node format 2 (this thread's default)
        let broots = block_path(&tip.block_leaves, 0).1;
        cs.profile |= PROFILE_COINLOG;
        cs.height = 3;
        cs.utxo_roots = tip.log.roots();
        cs.utxo_leaves = tip.log.len();
        cs.block_roots = broots;
        cs.block_leaves = 4;
        let fact = |at: u32, pos: u64| -> CoinFact {
            let r = replay(&recs, at, 3).unwrap();
            CoinFact {
                at, pos, coin: hex(&r.coins[pos as usize]), spent_by: r.spenders.get(&pos).copied(),
                path: r.log.path(pos).iter().map(|x| hex(x)).collect(), log_leaves: r.log.len(), log_value: r.value,
                log_roots: r.log.roots().iter().map(|x| x.map(|h| hex(&h))).collect(),
                block: (at < 3).then(|| (hex(&recs[at as usize].hash), block_path(&r.block_leaves, at as u64).0.iter().map(|x| hex(x)).collect())),
                block_undo: None, preimage: None,
            }
        };
        assert!(check_coin_fact(&cs, pin::NO_UNDO, &fact(3, 0)).unwrap().contains("SPENT at height 3 by transaction 1 input 2"));
        // an UNSPENT answer with no coin bound is refused (round 11); the position logic is checked below directly
        assert!(check_coin_fact(&cs, pin::NO_UNDO, &fact(3, 5)).unwrap_err().contains("preimage"));
        let check_coin_fact = coin_fact_position; // these leaves are synthetic: no preimage exists for them
        assert!(check_coin_fact(&cs, pin::NO_UNDO, &fact(3, 5)).unwrap().contains("UNSPENT at height 3"));
        // coin 0 was still unspent after block 2
        assert!(check_coin_fact(&cs, pin::NO_UNDO, &fact(2, 0)).unwrap().contains("UNSPENT at height 2"));
        // lies: unspent at the tip, a wrong spender, a wrong block state, above the tip
        let mut f = fact(3, 0);
        f.spent_by = None;
        assert!(check_coin_fact(&cs, pin::NO_UNDO, &f).is_err());
        let mut f = fact(3, 0);
        f.spent_by = Some((3, 1, 1));
        assert!(check_coin_fact(&cs, pin::NO_UNDO, &f).is_err());
        let mut f = fact(2, 0);
        f.log_value += 1;
        assert!(check_coin_fact(&cs, pin::NO_UNDO, &f).is_err());
        let mut f = fact(2, 0);
        f.at = 4;
        assert!(check_coin_fact(&cs, pin::NO_UNDO, &f).is_err());
        let mut f = fact(3, 5);
        f.block = Some((hex(&h(1003)), vec![]));
        assert!(check_coin_fact(&cs, pin::NO_UNDO, &f).is_err());
        cs.profile &= !PROFILE_COINLOG;
        assert!(check_coin_fact(&cs, pin::NO_UNDO, &fact(3, 5)).is_err());
    }

    #[test]
    fn coin_journey_end_to_end() {
        use libzync::facts::{coin_leaf, header_hash, merkle_branch, parse_tx, txid};
        use libzync::history::{block_path, replay, Rec};
        // legacy txs: version, 1 input, outputs, locktime
        let mk = |prev: [u8; 32], vout: u32, outs: &[(u64, &[u8])]| -> Vec<u8> {
            let mut t = 1u32.to_le_bytes().to_vec();
            t.push(1);
            t.extend_from_slice(&prev);
            t.extend_from_slice(&vout.to_le_bytes());
            t.extend_from_slice(&[2, 0x51, 0x51]);
            t.extend_from_slice(&0xffff_ffffu32.to_le_bytes());
            t.push(outs.len() as u8);
            for (v, spk) in outs {
                t.extend_from_slice(&v.to_le_bytes());
                t.push(spk.len() as u8);
                t.extend_from_slice(spk);
            }
            t.extend_from_slice(&[0; 4]);
            t
        };
        let cb1 = mk([0; 32], 0xffff_ffff, &[(50, b"\x51\x52\x60")]); // 65 bytes: a 64-byte tx is refused by design
        let id1 = txid(&parse_tx(&cb1, &mut 0).unwrap());
        let cb2 = mk([0; 32], 0xffff_ffff, &[(51, b"\x53")]);
        let sp = mk(id1, 0, &[(40, b"\x54\x55\x56")]);
        let id_cb2 = txid(&parse_tx(&cb2, &mut 0).unwrap());
        let id_sp = txid(&parse_tx(&sp, &mut 0).unwrap());
        let header = |prev: [u8; 32], root: [u8; 32]| -> [u8; 80] {
            let mut h = [0u8; 80];
            h[4..36].copy_from_slice(&prev);
            h[36..68].copy_from_slice(&root);
            h
        };
        let h1 = header([9; 32], id1);
        let mut p = [0u8; 64];
        p[..32].copy_from_slice(&id_cb2);
        p[32..].copy_from_slice(&id_sp);
        let root2: [u8; 32] = sha256(&sha256(&p));
        let h2 = header(header_hash(&h1), root2);
        let mtp1 = 1_231_006_505u32;
        let leaf_a = coin_leaf(&id1, 0, 50, b"\x51\x52\x60", 1, true, false, mtp1);
        let leaf_b = coin_leaf(&id_cb2, 0, 51, b"\x53", 2, true, false, 777);
        let leaf_c = coin_leaf(&id_sp, 0, 40, b"\x54\x55\x56", 2, false, false, 777);
        let recs = vec![
            Rec { height: 0, hash: [7; 32], value: 0, flips: vec![], appends: vec![], undo: None },
            Rec { height: 1, hash: header_hash(&h1), value: 50, flips: vec![], appends: vec![leaf_a], undo: None },
            Rec { height: 2, hash: header_hash(&h2), value: 91, flips: vec![(0, 1, 0)], appends: vec![leaf_b, leaf_c], undo: None },
        ];
        let r = replay(&recs, 2, 2).unwrap();
        let mut cs = genesis_anchor(&IMAGES[0]);
        cs.profile |= PROFILE_NODE2;   // a synthetic state, built in node format 2 (this thread's default)
        cs.profile |= PROFILE_COINLOG;
        cs.height = 2;
        cs.utxo_roots = r.log.roots();
        cs.utxo_leaves = r.log.len();
        cs.block_roots = block_path(&r.block_leaves, 0).1;
        cs.block_leaves = 3;
        let txf = |h: u32, hdr: &[u8; 80], ids: &[[u8; 32]], raw: &[u8], index: usize, cb: &[u8]| TxFact {
            height: h, header: hex(hdr), state: hex(&r.states[h as usize]), undo: None,
            block_path: block_path(&r.block_leaves, h as u64).0.iter().map(|x| hex(x)).collect(),
            tx: hex(raw), index: index as u32, branch: merkle_branch(ids, index).iter().map(|x| hex(x)).collect(),
            coinbase: hex(cb), coinbase_branch: merkle_branch(ids, 0).iter().map(|x| hex(x)).collect(),
        };
        let j = CoinJourney {
            origin: txf(1, &h1, &[id1], &cb1, 0, &cb1), vout: 0, tracked: false, creation_mtp: mtp1,
            fact: CoinFact {
                at: 2, pos: 0, coin: hex(&leaf_a), spent_by: r.spenders.get(&0).copied(),
                path: r.log.path(0).iter().map(|x| hex(x)).collect(), log_leaves: r.log.len(), log_value: r.value,
                log_roots: r.log.roots().iter().map(|x| x.map(|h| hex(&h))).collect(), block: None, block_undo: None, preimage: None },
            spend: Some(txf(2, &h2, &[id_cb2, id_sp], &sp, 1, &cb2)),
        };
        let ok = check_coin_journey(&cs, pin::NO_UNDO, &j).unwrap();
        assert!(ok.contains("(50 sat) created at height 1") && ok.contains("SPENT at height 2 by transaction 1 input 0"), "{ok}");
        // refusals
        let mut b = j.clone();
        b.creation_mtp += 1;
        assert!(check_coin_journey(&cs, pin::NO_UNDO, &b).is_err(), "wrong mtp");
        let mut b = j.clone();
        b.spend = Some(txf(2, &h2, &[id_cb2, id_sp], &cb2, 0, &cb2));
        assert!(check_coin_journey(&cs, pin::NO_UNDO, &b).is_err(), "a spend tx that is not the one the log names");
        let mut b = j.clone();
        b.spend = None;
        assert!(check_coin_journey(&cs, pin::NO_UNDO, &b).is_err(), "spent but no spend tx");
        let mut b = j.clone();
        b.origin.index = 1;
        assert!(check_coin_journey(&cs, pin::NO_UNDO, &b).is_err(), "wrong position in the block");
        let mut b = j.clone();
        b.spend.as_mut().unwrap().coinbase_branch.clear();
        assert!(check_coin_journey(&cs, pin::NO_UNDO, &b).is_err(), "a coinbase branch of another depth");
        let mut b = j.clone();
        b.origin.state = hex(&r.states[2]);
        assert!(check_coin_journey(&cs, pin::NO_UNDO, &b).is_err(), "wrong block state");

        // An UNSPENT journey (round 12: the preimage rule had refused every one; the journey binds the coin itself):
        // block 2's coinbase output, unspent at the tip
        let uj = CoinJourney {
            origin: txf(2, &h2, &[id_cb2, id_sp], &cb2, 0, &cb2), vout: 0, tracked: false, creation_mtp: 777,
            fact: CoinFact {
                at: 2, pos: 1, coin: hex(&leaf_b), spent_by: None,
                path: r.log.path(1).iter().map(|x| hex(x)).collect(), log_leaves: r.log.len(), log_value: r.value,
                log_roots: r.log.roots().iter().map(|x| x.map(|h| hex(&h))).collect(), block: None, block_undo: None, preimage: None,
            },
            spend: None,
        };
        let ok = check_coin_journey(&cs, pin::NO_UNDO, &uj).unwrap();
        assert!(ok.contains("UNSPENT at height 2"), "{ok}");
        // ... and an unspent journey for the SPENT coin (its flipped leaf at the tip) still fails
        let mut bad = j.clone();
        bad.spend = None;
        bad.fact.spent_by = None;
        assert!(check_coin_journey(&cs, pin::NO_UNDO, &bad).is_err(), "a spent coin's journey claimed unspent");

        // A standalone coin fact binds the coin by its preimage (round 11): with the coin's fields it holds; the
        // SPENT coin's flipped leaf presented as an unspent coin is refused, with or without the real preimage.
        let pre = CoinPreimage { txid: { let mut d = id1; d.reverse(); hex(&d) }, vout: 0, value: 50,
                                 script_pubkey: hex(b"\x51\x52\x60"), height: 1, coinbase: true, tracked: false, creation_mtp: mtp1 };
        let r1 = replay(&recs, 1, 2).unwrap();
        let mut cf = CoinFact {
            at: 1, pos: 0, coin: hex(&leaf_a), spent_by: None, path: r1.log.path(0).iter().map(|x| hex(x)).collect(),
            log_leaves: r1.log.len(), log_value: r1.value, log_roots: r1.log.roots().iter().map(|x| x.map(|h| hex(&h))).collect(),
            block: Some((hex(&recs[1].hash), block_path(&r.block_leaves, 1).0.iter().map(|x| hex(x)).collect())),
            block_undo: None, preimage: Some(pre.clone()),
        };
        assert!(check_coin_fact(&cs, pin::NO_UNDO, &cf).unwrap().contains("UNSPENT at height 1"), "a bound unspent coin");
        cf.preimage = None;
        assert!(check_coin_fact(&cs, pin::NO_UNDO, &cf).is_err(), "unbound unspent");
        // at the tip coin 0 is spent: its log leaf is the flipped one; offered as an "unspent coin" it is refused
        let tipf = |coin: [u8; 32], preimage: Option<CoinPreimage>| CoinFact {
            at: 2, pos: 0, coin: hex(&coin), spent_by: None, path: r.log.path(0).iter().map(|x| hex(x)).collect(),
            log_leaves: r.log.len(), log_value: r.value, log_roots: vec![], block: None, block_undo: None, preimage };
        let flipped = libzync::coinlog::spent(&leaf_a, &libzync::coinlog::spender(2, 1, 0)); // spent at 2 by tx 1 input 0
        assert_ne!(flipped, leaf_a);
        assert!(check_coin_fact(&cs, pin::NO_UNDO, &tipf(flipped, None)).is_err(), "the flipped leaf, unbound");
        assert!(check_coin_fact(&cs, pin::NO_UNDO, &tipf(flipped, Some(pre.clone()))).is_err(), "the flipped leaf with the real preimage");
        assert!(coin_fact_position(&cs, pin::NO_UNDO, &tipf(flipped, None)).is_ok(), "(the position check alone would have passed it)");

        // Trie coin facts (cold review 11-06): the trie key aliases (txid, vout) with (txid ^ d, vout ^ d); the
        // creating transaction, in a proven block, binds the outpoint.
        use libzync::trie_fact::coin_key;
        let spk_a: &[u8] = b"\x51\x52\x60";
        let mut st = libzync::trie_store::TrieStore::new(true);
        st.apply(&[], &[(coin_key(spk_a, &id1, 0), None, 50)]).unwrap();
        st.height = 2;
        cs.profile |= PROFILE_TRIE;
        cs.trie_root = libzync::coinlog::h_of(&st.root());
        let disp = |t: &[u8; 32]| { let mut d = *t; d.reverse(); hex(&d) };
        let mut tf = make_trie_fact(&st, "coin", spk_a, Some(&disp(&id1)), Some(0)).unwrap();
        assert!(check_trie_fact(&cs, pin::NO_UNDO, &tf).unwrap_err().contains("origin"), "no origin");
        tf.origin = Some(txf(1, &h1, &[id1], &cb1, 0, &cb1));
        assert!(check_trie_fact(&cs, pin::NO_UNDO, &tf).unwrap().contains("UNSPENT, 50 sat"), "with its origin");
        // with its origin, the JSON a producer writes still reads under deny_unknown_fields
        let rt: TrieFact = serde_json::from_str(&serde_json::to_string(&tf).unwrap()).unwrap();
        assert!(check_trie_fact(&cs, pin::NO_UNDO, &rt).unwrap().contains("UNSPENT, 50 sat"), "round trip with origin");
        // the alias: same key, an outpoint that never existed; refused with or without the real coin's origin
        let mut alias = id1;
        alias[0] ^= 1;
        let mut al = make_trie_fact(&st, "coin", spk_a, Some(&disp(&alias)), Some(1)).unwrap();
        assert_eq!(coin_key(spk_a, &alias, 1), coin_key(spk_a, &id1, 0), "the key aliases");
        assert!(check_trie_fact(&cs, pin::NO_UNDO, &al).is_err(), "alias, no origin");
        al.origin = Some(txf(1, &h1, &[id1], &cb1, 0, &cb1));
        assert!(check_trie_fact(&cs, pin::NO_UNDO, &al).unwrap_err().contains("txid"), "alias with the real coin's origin");
        // an origin whose output does not pay this script or value
        let mut wrong = tf.clone();
        wrong.script_pubkey = hex(b"\x53");
        assert!(check_trie_fact(&cs, pin::NO_UNDO, &wrong).is_err());
        // ABSENT needs no origin
        let ab = make_trie_fact(&st, "coin", spk_a, Some(&disp(&id1)), Some(7)).unwrap();
        assert!(check_trie_fact(&cs, pin::NO_UNDO, &ab).unwrap().contains("ABSENT"));

        // every fact type reads back what it writes and refuses an unknown field, at its top level and nested
        fn strict<T: Serialize + serde::de::DeserializeOwned>(x: &T, what: &str) {
            let v = serde_json::to_value(x).unwrap();
            let back: T = serde_json::from_value(v.clone()).unwrap_or_else(|e| panic!("{what}: {e}"));
            assert_eq!(serde_json::to_value(&back).unwrap(), v, "{what}: round trip");
            let mut w = v.clone();
            w.as_object_mut().unwrap().insert("extra".into(), serde_json::json!(1));
            let e = serde_json::from_value::<T>(w).map(|_| ()).unwrap_err().to_string();
            assert!(e.contains("unknown field `extra`"), "{what}: {e}");
        }
        strict(&j, "CoinJourney");
        strict(&j.origin, "TxFact");
        strict(&j.fact, "CoinFact");
        cf.preimage = Some(pre.clone());
        strict(&cf, "CoinFact with a preimage");
        strict(&pre, "CoinPreimage");
        strict(&tf, "TrieFact with an origin");
        let nested = |path: &[&str], v: &serde_json::Value| -> serde_json::Value {
            let mut w = v.clone();
            let mut o = &mut w;
            for k in path { o = o.get_mut(*k).unwrap(); }
            o.as_object_mut().unwrap().insert("extra".into(), serde_json::json!(1));
            w
        };
        let jv = serde_json::to_value(&j).unwrap();
        for p in [&["origin"][..], &["fact"][..], &["spend"][..]] {
            assert!(serde_json::from_value::<CoinJourney>(nested(p, &jv)).is_err(), "CoinJourney.{p:?}");
        }
        assert!(serde_json::from_value::<CoinFact>(nested(&["preimage"], &serde_json::to_value(&cf).unwrap())).is_err(), "CoinFact.preimage");
        assert!(serde_json::from_value::<TrieFact>(nested(&["origin"], &serde_json::to_value(&tf).unwrap())).is_err(), "TrieFact.origin");
    }

    #[test]
    fn the_facts_wrapper_refuses_unknown_keys() {
        use serde_json::json;
        for ok in [json!({}), json!({"coins": [], "journeys": [], "tries": []}), json!({"tries": [], "expect": "1:00"})] {
            assert!(check_facts_wrapper(&ok).is_ok(), "{ok}");
        }
        // `trie` for `tries` would check ZERO facts; a non-object has no keys to read at all
        for (bad, why) in [(json!({"trie": []}), "unknown key \"trie\""), (json!({"tries": [], "coin": []}), "unknown key \"coin\""),
                           (json!([]), "not an object"), (json!(null), "not an object"), (json!("tries"), "not an object")] {
            let e = check_facts_wrapper(&bad).unwrap_err();
            assert!(e.contains(why), "{bad}: {e}");
        }
    }

    /// Since the Stage 4 freeze (01.12.2026) each network's one record is its published image, key embedded: a default
    /// caller checks against it with no id or key given; another id (a reader's own rebuild) carries no key until the
    /// caller gives one (engine/CUTOVER.md C3; Fable f2 #3).
    #[test]
    fn network_records_are_the_published_images() {
        for net in ["mainnet", "signet"] {
            assert_eq!(IMAGES.iter().filter(|i| i.network == net).count(), 1, "{net}: one record");
            let r = Image::by_network(net).unwrap();
            assert!(r.has_image() && r.engine_key.is_some() && r.is_published(), "{net}: the published image and its key");
            assert!(r.profile & PROFILE_NODE2 != 0, "{net}: an engine image computes node format 2");
            // a file that is not a proof is refused as one, under the published image
            let v = verify(&Inputs { receipt: b"HZE1\x01\0\0\0xx", image: r, anchor: None, now: 0 });
            assert_eq!(v.verdict, Verdict::Fail);
            let g = r.with_method_id(&"ab".repeat(32)).unwrap();
            assert!(g.has_image() && g.engine_key.is_none() && !g.is_published() && g.caps_verdict());
            let v = verify(&Inputs { receipt: b"HZE1\x01\0\0\0xx", image: g, anchor: None, now: 0 });
            assert!(v.checks[0].1.contains("has no engine verifying key"), "{:?}", v.checks);
        }
        // a RISC Zero receipt (bincode, its kind tag first) is not an engine proof file
        let v = verify(&Inputs { receipt: &[1, 0, 0, 0, 9, 9], image: IMAGES[0].with_method_id(&"ab".repeat(32)).unwrap(), anchor: None, now: 0 });
        assert!(v.checks[0].1.contains("v0.27.1"), "{:?}", v.checks);
    }

    #[test]
    fn checkpoint_heights_match_the_guest() {
        let g = include_str!("../../prover/methods/guest/src/checkpoint.rs");
        for img in IMAGES {
            let h = img.checkpoint_height.to_string();
            let h = format!("{}_{}", &h[..h.len() - 3], &h[h.len() - 3..]);
            assert!(g.contains(&format!("Some(({h}, [")), "{} checkpoint {h} not in the guest's checkpoint.rs", img.network);
        }
    }

    #[test]
    fn chain_identity() {
        // mainnet genesis: display order vs internal order
        let shown = "000000000019d6689c085ae165831e934ff763ae46a2a6c172b3f1b60a8ce26f";
        let mut tip = [0u8; 32];
        for i in 0..32 { tip[31 - i] = u8::from_str_radix(&shown[2 * i..2 * i + 2], 16).unwrap(); }
        assert!(identity_matches(0, shown, 0, &tip));
        let (h, x) = parse_expect(&format!("0:{}", shown.to_uppercase())).unwrap();
        assert!(identity_matches(h, &x, 0, &tip));
        assert!(!identity_matches(1, shown, 0, &tip), "wrong height");
        let mut rev: Vec<u8> = shown.bytes().collect();
        rev.reverse();
        assert!(!identity_matches(0, &String::from_utf8(rev).unwrap(), 0, &tip), "internal order is not display order");
        let other = format!("{}0", &shown[..63]);
        assert!(!identity_matches(0, &other, 0, &tip), "one digit differs");
        for bad in ["", "<html>", &shown[..63], &format!("0x{shown}")] {
            assert!(!identity_matches(0, bad, 0, &tip), "{bad:?}");
        }
        for bad in [format!("{shown}"), format!("x:{shown}"), format!("0: {shown}"), format!("0:{}", &shown[..63]), format!("0:{shown}0"),
                    format!("+0:{shown}"), format!("00:{shown}"), format!("+200:{shown}"), format!("0200:{shown}"),
                    format!(" 200:{shown}"), format!("4294967296:{shown}")] {
            assert!(parse_expect(&bad).is_none(), "{bad:?}");
        }
        assert_eq!(parse_expect(&format!("200:{shown}")).map(|p| p.0), Some(200));
        assert_eq!(parse_expect(&format!("4294967295:{shown}")).map(|p| p.0), Some(u32::MAX));
    }

    #[test]
    fn genesis_work_matches_core() {
        // GetBlockProof = 2^256 / (target + 1), with the target expanded from nBits, in 2^256 / x by long
        // division on bytes (no bignum crate), for each image's genesis.
        for img in IMAGES {
            let exp = img.genesis_bits >> 24;
            let mut target = [0u8; 33]; // big-endian, 264 bits
            let m = (img.genesis_bits & 0x007f_ffff).to_be_bytes();
            let pos = 33 - exp as usize;
            target[pos..pos + 3].copy_from_slice(&m[1..]);
            // target + 1
            for k in (0..33).rev() { target[k] = target[k].wrapping_add(1); if target[k] != 0 { break; } }
            // 2^256 / (target + 1), by binary long division over 257 bits.
            let mut rem = [0u8; 33];
            let mut q: u128 = 0;
            for bit in 0..=256 {
                // rem = rem * 2 + (bit == 0 ? 1 : 0)  (the dividend 2^256 is a 1 followed by 256 zeros)
                let mut carry = if bit == 0 { 1 } else { 0 };
                for k in (0..33).rev() { let v = (rem[k] as u16) << 1 | carry; rem[k] = v as u8; carry = v >> 8; }
                q <<= 1;
                if rem >= target {
                    let mut borrow = 0i16;
                    for k in (0..33).rev() { let v = rem[k] as i16 - target[k] as i16 - borrow; rem[k] = v as u8; borrow = (v < 0) as i16; }
                    q |= 1;
                }
            }
            assert_eq!(q, img.genesis_work, "{}", img.network);
        }
    }

    #[test]
    fn empty_smt_root_vector() {
        assert_eq!(hex(&empty_smt_root()), "507d86c51845c467583449a973898eff681f18e74aa6d62b206da023cbcaec32");
    }

    #[test]
    fn genesis_anchor_vectors() {
        // SWIFTSYNC_PROOFS.md §5 step 3. Independent of the image; computed by scripts/libzync/genesis_anchor_id.py.
        let a = |n| hex(&anchor_id(&genesis_anchor(Image::by_network(n).unwrap())));
        assert_eq!(a("mainnet"), "852c5c7e009317c2dd232dcf9b1a9e2babd58df324add461a6ff61824f390167");
        assert_eq!(a("signet"), "3b67ead0618b7786b001525b68c7b088405d6a577292838361cc07e5bb938827");
    }

    #[test]
    fn published_keys_are_the_records() {
        // each embedded core key is its record's (the pin = SHA-256 of the key file), and the image the key names is
        // the record's id (image_of(vk), as the engine recorded it at build); and reproduce/engine-release.tsv agrees
        use sha2::Digest as _;
        for i in IMAGES.iter().filter(|i| i.has_image()) {
            let k = i.engine_key.expect("a published record embeds its key");
            assert_eq!(hex(&sha2::Sha256::digest(k.bytes)), k.pin_hex, "{}: the key file is not its pin's", i.network);
            assert!(i.is_published() && !i.caps_verdict(), "{}", i.network);
        }
        let rec = include_str!("../../reproduce/engine-release.tsv");
        for l in rec.lines().filter(|l| !l.starts_with('#') && !l.trim().is_empty()) {
            let p: Vec<&str> = l.split_whitespace().collect();
            let (name, net, id, pin) = (p[0], p[1], p[2], p[3]);
            match name {
                "core" | "core-signet" => {
                    let i = Image::by_id(net, id).unwrap_or_else(|| panic!("{name}: no built-in record of {id}"));
                    assert_eq!(i.engine_key.unwrap().pin_hex, pin, "{name}");
                }
                _ => {
                    let z = ZappImage::by_name(name, net).unwrap_or_else(|| panic!("{name}: not in ZAPP_IMAGES"));
                    assert_eq!((z.id_hex, z.pin_hex), (id, pin), "{name}");
                }
            }
        }
        assert_eq!(rec.lines().filter(|l| !l.starts_with('#') && !l.trim().is_empty()).count(), 2 + ZAPP_IMAGES.len());
    }

    #[test]
    fn genesis_anchors_are_pinned() {
        // The pinned constants are what this layout computes (they must never be recomputed in a later layout).
        for img in IMAGES {
            assert_eq!(hex(&anchor_id(&genesis_anchor(img))), img.genesis_anchor_hex, "{}", img.network);
        }
    }

    #[test]
    fn minimum_work() {
        let mut w = [0u8; 32];
        w[..8].copy_from_slice(&0x93ec44d6u64.to_le_bytes());
        assert!(work_at_least(&w, "00000000000000000000000000000000000000000000000000000000093ec44d6"[1..].into()));
        assert!(!work_at_least(&w, "00000000000000000000000000000000000000000000000000000000093ec44d7"[1..].into()));
        w[20] = 1;   // a high byte outweighs every lower one
        assert!(work_at_least(&w, IMAGES[0].min_work_hex));
        assert!(!work_at_least(&[0u8; 32], IMAGES[1].min_work_hex));
    }

    #[test]
    fn genesis_anchor_does_not_depend_on_the_image() {
        // What makes a handed-over chain still genesis-anchored.
        let img = Image::by_network("mainnet").unwrap();
        let other = img.with_method_id(&"ab".repeat(32)).unwrap();
        assert_eq!(anchor_id(&genesis_anchor(img)), anchor_id(&genesis_anchor(other)));
    }

    /// Made-up blocks: hash b_i = SHA-256(i as u32 LE), coin state s_i = utxo_state(i, 1000·i, [None, Some(SHA-256(b_i))]
    /// for odd i, else []): the same in scripts/libzync/block_forest_ref.py.
    fn sample_hashes(n: u32) -> Vec<BlockEntry> {
        use sha2::{Digest as _, Sha256};
        (0..n).map(|i| {
            let b: [u8; 32] = Sha256::digest(i.to_le_bytes()).into();
            let roots: Vec<Option<[u8; 32]>> = if i % 2 == 1 { vec![None, Some(Sha256::digest(b).into())] } else { vec![] };
            (b, utxo_state(i as u64, 1000 * i as u64, &roots), None)
        }).collect()
    }

    fn state_over(hashes: &[BlockEntry]) -> ChainState {
        let mut cs = genesis_anchor(Image::by_network("mainnet").unwrap());
        cs.profile |= PROFILE_NODE2;   // a synthetic state, built in node format 2 (this thread's default)
        (cs.block_roots, cs.block_leaves) = block_forest(hashes);
        cs
    }

    #[test]
    fn block_forest_vectors() {
        // From scripts/libzync/block_forest_ref.py, which builds the forest from its definition and shares no code here.
        let hs = sample_hashes(11);
        assert_eq!(hex(&block_leaf(&hs[0].0, 0, &hs[0].1)), "228f6506359bf248e6ebbd79fe8ebf607a6ff3090c63c5905dcc1950dad1cc8a");
        assert_eq!(hex(&utxo_state(0, 0, &[])), "48b9b34b851a03302c02d0519a1b741babdbf7e4dbabf93c7a7f1ea7db057e7a");
        let (r, n) = block_forest(&hs);
        assert_eq!(n, 11);
        let want = [Some("c08e5924be0c590b0b0f283f897a72745fbcaca9f7a0ba0e42cc9fa214cbf460"),
                    Some("875737e7f3597222d0168ffd0fbcf2ba54f9c649f78a58655b2c0a20dfe3494f"), None,
                    Some("d93f2ed6c5919b2766eec5412eaafa771404765662b84a91f4b2d26daa5b1eba")];
        assert_eq!(r.iter().map(|x| x.map(|h| hex(&h))).collect::<Vec<_>>(), want.map(|x| x.map(String::from)).to_vec());
        let p = block_path(&hs, 5).unwrap();
        let want = ["5348a332bd8c07149cd91c22da7a3ced2cf7b1bf2a68c1fb82856067d779f344",
                    "2033a6d6ca4dca8c9bd58baae86d98c8be56eb792f2b830f45656343b1f52fb2",
                    "a913976775b5350f893699512397084fab510b5bd3c19b81e26d6ad97b16cae2"];
        assert_eq!(p.iter().map(|h| hex(h)).collect::<Vec<_>>(), want);
    }

    /// sample_hashes with the undo-data commitment from block `from` on: u_i = SHA-256("undo" ‖ i u32 LE), as in
    /// block_forest_ref.py's vectors (a handover at 4 from a pre-undo image).
    fn sample_undo(n: u32, from: u32) -> Vec<BlockEntry> {
        sample_hashes(n).into_iter().enumerate().map(|(i, (b, st, _))| {
            (b, st, (i as u32 >= from).then(|| sha256(&[&b"undo"[..], &(i as u32).to_le_bytes()].concat())))
        }).collect()
    }

    #[test]
    fn undo_leaf_vectors_and_the_guests_definition() {
        // scripts/libzync/block_forest_ref.py vectors (independent of this file and of libzync::undo)
        let hs = sample_undo(11, 4);
        assert_eq!(hex(&entry_leaf(&hs[5], 5)), "8e9ba420b9b22eef7b406be86b684d2b34f46293581dceee5691c1d008a8fda2");
        let (r, _) = block_forest(&hs);
        let want = [Some("1846ea2ea925cf1e9178dbc7ab5388e5f7f4733d558c173e133863f1ecc7ea1d"),
                    Some("6b5dbe508108845d3bc6e6d8bf73ba8bd1715cf4a68049be49e083abe956fece"), None,
                    Some("6ed7f7b36cd2ea5ad09540e611491f6f2b2ef2be5490320a25833a7597be7692")];
        assert_eq!(r.iter().map(|x| x.map(|h| hex(&h))).collect::<Vec<_>>(), want.map(|x| x.map(String::from)).to_vec());
        let want = ["9042c1089ca33f0b4f495b133a22e09de575b1c0e74c0f2db34d615c6198fa9e",
                    "5b17911c7fd26c020a76e277e8caff9ae6c34416185395fb399213a801545d5a",
                    "a913976775b5350f893699512397084fab510b5bd3c19b81e26d6ad97b16cae2"];
        assert_eq!(block_path(&hs, 5).unwrap().iter().map(|h| hex(h)).collect::<Vec<_>>(), want);
        // the guest's preimages (handover_pin.rs) == libzync::undo's (written from docs/libzync/UNDO.md)
        let (b, st, u) = (&hs[5].0, &hs[5].1, hs[5].2.unwrap());
        assert_eq!(block_leaf_undo(b, 5, st, &u), libzync::undo::block_leaf_undo(b, 5, st, &u));
        assert_eq!(block_leaf(b, 5, st), libzync::facts::block_leaf(b, 5, st));
        assert_eq!(pin::TAG_BLOCK_LEAF_UNDO, libzync::undo::TAG_BLOCK_LEAF_UNDO);
        let spk = [0x76u8, 0xa9, 0x14];
        let mut rec = pin::undo_record_head(170, true, 5_000_000_000, 3).to_vec();
        rec.extend_from_slice(&spk);
        assert_eq!(sha256(&rec), libzync::undo::undo_digest(170, true, 5_000_000_000, &spk));
        assert_eq!(&rec[..4], &(170u32 * 2 + 1).to_le_bytes());
        // a block with no inputs: SHA-256 of nothing
        assert_eq!(hex(&undo_hash([])), "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
        // block 170's one input: the genesis-era coinbase coin of block 9 (scripts/libzync/undo_ref.py on the block file)
        let spk9 = unhex("410411db93e1dcdb8a016b49840f8c53bc1eb68a382e97b1482ecad7b148a6909a5cb2e0eaddfb84ccf9744464f82e160bfa9b8b64f9d4c03f999b8643f656b412a3ac").unwrap();
        assert_eq!(hex(&undo_hash([(9, true, 5_000_000_000, &spk9[..])])), "a6a3cc09468488789373a52864855eabc005ec179b29694133a6f9acd60673cc");
    }

    #[test]
    fn the_leaf_format_is_selected_by_height_through_the_lineage() {
        // 8888d59c, the RISC Zero board's mainnet image before v0.26.0: no undo commitment
        let old = image_words(hex32("8888d59c4b8c699fd4cc3afaf8168ff2baa1f6511b1dcea1c23f041b2b2315f4").unwrap());
        assert_eq!(pin::PRE_UNDO_IMAGES[0], old);
        assert_eq!(undo_from_of(&old, &[]), pin::NO_UNDO, "8888d59c has no undo commitment");
        let new = [7u32; 8];
        assert_eq!(undo_from_of(&new, &[]), 1, "an image with an empty lineage: every block but genesis");
        let at2000 = [Handover { image: old, first_height: 2000, verifier: pin::SAME_ZKVM }];
        assert_eq!(undo_from_of(&new, &at2000), 2000, "continuing 8888d59c at 2000");
        assert!(!pin::leaf_has_undo(&new, &at2000, 1999) && pin::leaf_has_undo(&new, &at2000, 2000));
        assert!(!pin::leaf_has_undo(&new, &[], 0), "block 0 is the genesis anchor's 0x02 leaf");
        // a later image continuing `new` keeps the format each block was proved with
        let later = [Handover { image: old, first_height: 2000, verifier: pin::SAME_ZKVM },
                     Handover { image: new, first_height: 5000, verifier: pin::SAME_ZKVM }];
        assert_eq!(undo_from_of(&[8u32; 8], &later), 2000);
        // the CI rehearsal: a test image with the commitment, pinned by another at 11: every block has it
        assert_eq!(undo_from_of(&[8u32; 8], &[Handover { image: new, first_height: 11, verifier: pin::SAME_ZKVM }]), 1);
    }

    #[test]
    fn both_leaf_formats_across_a_handover_height() {
        // blocks 0..3 by a pre-undo image, 4..n-1 with the commitment
        for n in [5u32, 8, 11, 33] {
            let hs = sample_undo(n, 4);
            let cs = state_over(&hs);
            let uf = 4;
            for h in 0..n {
                let p = block_path(&hs, h).unwrap();
                let (b, st, u) = &hs[h as usize];
                assert!(block_in_chain(&cs, uf, h, b, st, u.as_ref(), &p), "n {n} height {h}");
                if let Some(u) = u {
                    assert!(!block_in_chain(&cs, uf, h, b, st, None, &p), "a 0x05 leaf opened without its undo hash");
                    assert!(!block_in_chain(&cs, pin::NO_UNDO, h, b, st, None, &p), "nor as a pre-undo chain's");
                    let mut w = *u;
                    w[31] ^= 1;
                    assert!(!block_in_chain(&cs, uf, h, b, st, Some(&w), &p), "a wrong undo hash");
                    assert!(!block_in_chain(&cs, uf, h, b, &[0xee; 32], Some(u), &p), "the right undo hash, a wrong state");
                    assert!(!block_in_chain(&cs, h + 1, h, b, st, Some(u), &p), "undo given below undo_from is refused");
                } else {
                    assert!(!block_in_chain(&cs, uf, h, b, st, Some(&[1; 32]), &p), "an undo hash on a 0x02 leaf");
                    assert!(!block_in_chain(&cs, 0, h, b, st, None, &p), "a height at undo_from with no undo hash");
                }
            }
        }
    }

    #[test]
    fn coin_and_tx_facts_open_undo_leaves() {
        use libzync::history::{block_path, replay, Rec};
        let h = |i: u64| -> [u8; 32] { sha256(&i.to_le_bytes()) };
        // the commitment from block 2 on
        let recs = vec![
            Rec { height: 0, hash: h(1000), value: 0, flips: vec![], appends: vec![], undo: None },
            Rec { height: 1, hash: h(1001), value: 30, flips: vec![], appends: vec![h(0), h(1), h(2)], undo: None },
            Rec { height: 2, hash: h(1002), value: 40, flips: vec![(1, 1, 0)], appends: vec![h(3), h(4)], undo: Some(h(2002)) },
            Rec { height: 3, hash: h(1003), value: 35, flips: vec![(0, 1, 2)], appends: vec![h(5)], undo: Some(h(2003)) },
            Rec { height: 4, hash: h(1004), value: 35, flips: vec![], appends: vec![], undo: Some(h(2004)) },
        ];
        let tip = replay(&recs, 4, 4).unwrap();
        let mut cs = genesis_anchor(&IMAGES[0]);
        cs.profile |= PROFILE_NODE2;   // a synthetic state, built in node format 2 (this thread's default)
        cs.profile |= PROFILE_COINLOG;
        cs.height = 4;
        cs.utxo_roots = tip.log.roots();
        cs.utxo_leaves = tip.log.len();
        cs.block_roots = block_path(&tip.block_leaves, 0).1;
        cs.block_leaves = 5;
        let fact = |at: u32, pos: u64, undo: Option<[u8; 32]>| -> CoinFact {
            let r = replay(&recs, at, 4).unwrap();
            CoinFact {
                at, pos, coin: hex(&r.coins[pos as usize]), spent_by: r.spenders.get(&pos).copied(),
                path: r.log.path(pos).iter().map(|x| hex(x)).collect(), log_leaves: r.log.len(), log_value: r.value,
                log_roots: r.log.roots().iter().map(|x| x.map(|h| hex(&h))).collect(),
                block: Some((hex(&recs[at as usize].hash), block_path(&r.block_leaves, at as u64).0.iter().map(|x| hex(x)).collect())),
                block_undo: undo.map(|u| hex(&u)), preimage: None,
            }
        };
        // block 3 (with the commitment): a spent coin at 3, opened with block 3's undo hash
        let ok = check_coin_fact(&cs, 2, &fact(3, 0, Some(h(2003)))).unwrap();
        assert!(ok.contains("SPENT at height 3") && ok.contains(&hex(&h(2003))), "{ok}");
        let e = check_coin_fact(&cs, 2, &fact(3, 0, None)).unwrap_err();
        assert!(e.contains("commits its undo hash"), "{e}");
        assert!(check_coin_fact(&cs, 2, &fact(3, 0, Some(h(2002)))).is_err(), "another block's undo hash");
        // block 1 (before the commitment): no undo hash
        let check = coin_fact_position;
        assert!(check(&cs, 2, &fact(1, 1, None)).unwrap().contains("UNSPENT at height 1"));
        assert!(check(&cs, 2, &fact(1, 1, Some(h(2002)))).unwrap_err().contains("without the undo-data commitment"));
        // the same leaves checked as a chain whose images have none at all: refused, the leaves at 2.. are 0x05
        assert!(check_coin_fact(&cs, pin::NO_UNDO, &fact(3, 0, None)).is_err());
    }

    #[test]
    fn lineage_vectors() {
        // scripts/libzync/block_forest_ref.py again.
        let a = Handover { image: [1, 2, 3, 4, 5, 6, 7, 8], first_height: 974_000, verifier: pin::SAME_ZKVM };
        let b = Handover { image: [9; 8], first_height: 980_000, verifier: pin::SAME_ZKVM };
        assert_eq!(lineage_of(&[]), [0; 32]);
        let one = lineage_of(&[Handover { image: a.image, first_height: a.first_height, verifier: pin::SAME_ZKVM }]);
        assert_eq!(hex(&one), "de40f074a41c9244272b66f8ce15759e646186968f348bc0cd930898c6948458");
        assert_eq!(hex(&lineage_of(&[a, b])), "fd23e4cf05d16147bcf677535f1c8bc64d8608369c55cc2fd07839dcd12a178c");
        // a cross-version hop commits the predecessor's RISC Zero (docs/HANDOVER.md §3); same-version digests unchanged
        let mut v = [0u8; 32];
        for (i, x) in v.iter_mut().enumerate() { *x = i as u8; }
        let a = Handover { image: [1, 2, 3, 4, 5, 6, 7, 8], first_height: 974_000, verifier: pin::SAME_ZKVM };
        let c = Handover { image: [9; 8], first_height: 980_000, verifier: v };
        assert_eq!(hex(&lineage_of(&[a, c])), "60ce3fbb97ee9d5e2db5457d264dadb2857ef87e38b672a5aadd6e7601f9ed2f");
    }

    #[test]
    fn every_block_checks_and_nothing_else_does() {
        for n in 1..70u32 {
            let hs = sample_hashes(n);
            let cs = state_over(&hs);
            for h in 0..n {
                let p = block_path(&hs, h).unwrap();
                let (b, st, _) = &hs[h as usize];
                assert!(block_in_chain(&cs, pin::NO_UNDO, h, b, st, None, &p), "n {n} height {h}");
                // A different block, a different coin state, or the right block at the wrong height.
                assert!(!block_in_chain(&cs, pin::NO_UNDO, h, &[0xee; 32], st, None, &p));
                assert!(!block_in_chain(&cs, pin::NO_UNDO, h, b, &[0xee; 32], None, &p));
                assert!(!block_in_chain(&cs, pin::NO_UNDO, (h + 1) % n, b, st, None, &p) || n == 1);
                // One flipped bit anywhere in the path.
                for i in 0..p.len() {
                    let mut q = p.clone();
                    q[i][0] ^= 1;
                    assert!(!block_in_chain(&cs, pin::NO_UNDO, h, b, st, None, &q));
                }
                // A short path (an interior node posing as a leaf) and a long one.
                if !p.is_empty() {
                    assert!(!block_in_chain(&cs, pin::NO_UNDO, h, b, st, None, &p[..p.len() - 1]));
                }
                let mut long = p.clone();
                long.push([0; 32]);
                assert!(!block_in_chain(&cs, pin::NO_UNDO, h, b, st, None, &long));
            }
            assert!(!block_in_chain(&cs, pin::NO_UNDO, n, &[0; 32], &[0; 32], None, &[]), "a height past the tip");
        }
    }
}

/// A proof bundle (`docs/libzync/PROOF_BUNDLE.md`): a receipt behind a short header naming what it proves. The header
/// is a convenience for people and indexes, NEVER trusted: [`check_bundle`] requires every field to equal what the
/// verified receipt says. Version 2 (E2): version 1 also carried the sha256 of a SwiftSync hints file.
#[derive(Clone, Debug, PartialEq)]
pub struct Bundle {
    pub network: u8,
    pub image: [u8; 32],
    pub stop_height: u32,
    pub tip_hash: [u8; 32],
    pub cum_work: [u8; 32],
    pub trie_root: [u8; 32],
    pub receipt: Vec<u8>,
}

pub const BUNDLE_MAGIC: &[u8; 4] = b"SSPF";
pub const BUNDLE_VERSION: u8 = 2;
const BUNDLE_HEADER: usize = 4 + 1 + 1 + 32 + 4 + 32 + 32 + 32 + 4;

pub fn network_code(name: &str) -> Option<u8> {
    match name {
        "mainnet" => Some(0),
        "signet" => Some(1),
        _ => None,
    }
}

impl Bundle {
    pub fn encode(&self) -> Vec<u8> {
        let mut out = Vec::with_capacity(BUNDLE_HEADER + self.receipt.len());
        out.extend_from_slice(BUNDLE_MAGIC);
        out.push(BUNDLE_VERSION);
        out.push(self.network);
        out.extend_from_slice(&self.image);
        out.extend_from_slice(&self.stop_height.to_le_bytes());
        out.extend_from_slice(&self.tip_hash);
        out.extend_from_slice(&self.cum_work);
        out.extend_from_slice(&self.trie_root);
        out.extend_from_slice(&(self.receipt.len() as u32).to_le_bytes());
        out.extend_from_slice(&self.receipt);
        out
    }

    pub fn decode(b: &[u8]) -> Result<Bundle, String> {
        if b.len() < BUNDLE_HEADER || &b[..4] != BUNDLE_MAGIC {
            return Err("not a proof bundle".into());
        }
        if b[4] != BUNDLE_VERSION {
            return Err(format!("unsupported bundle version {}", b[4]));
        }
        let a32 = |o: usize| -> [u8; 32] { b[o..o + 32].try_into().unwrap() };
        let u32le = |o: usize| u32::from_le_bytes(b[o..o + 4].try_into().unwrap());
        let len = u32le(BUNDLE_HEADER - 4) as usize;
        // checked: on wasm32 a length near u32::MAX would wrap (review 11-18)
        if BUNDLE_HEADER.checked_add(len) != Some(b.len()) {
            return Err(format!("bundle is {} bytes, header says {}", b.len(), BUNDLE_HEADER + len));
        }
        Ok(Bundle {
            network: b[5],
            image: a32(6),
            stop_height: u32le(38),
            tip_hash: a32(42),
            cum_work: a32(74),
            trie_root: a32(106),
            receipt: b[BUNDLE_HEADER..].to_vec(),
        })
    }

    /// Build a bundle from a receipt; fails unless the receipt verifies (TIP UNCHECKED: no tip is compared here, or DEMO
    /// for low work) for `img`.
    pub fn make(receipt: &[u8], img: &'static Image, anchor: Option<ChainState>, now: u64) -> Result<Bundle, String> {
        let rep = verify(&Inputs { receipt, image: img, anchor: anchor.clone(), now });
        // TipUnchecked, or Demo only for low work on a chain from genesis (a valid chain, e.g. a signet test range). Never an
        // anchored proof: the bundle's reader would have to trust the same anchor.
        let anchored = anchor.is_some();
        // (a DEMO that is only the caller-image cap is a valid chain: the bundle's reader judges its own image)
        if rep.verdict == Verdict::Fail || (rep.statement_demo() && (anchored || !rep.low_work)) {
            return Err(format!("the receipt's verdict is {:?}{}; refusing to bundle it", rep.verdict,
                               if anchored { " from a given anchor" } else { "" }));
        }
        let cs = rep.state.expect("verified");
        Ok(Bundle {
            network: network_code(img.network).expect("known network"),
            image: hex32(img.method_id_hex).expect("hex"),
            stop_height: cs.height,
            tip_hash: cs.tip_hash,
            cum_work: cs.cum_work,
            trie_root: cs.trie_root,
            receipt: receipt.to_vec(),
        })
    }
}

/// Verify a bundle: the receipt as [`verify`] does, then every header field against the result. The image and
/// network come from the VERIFIER (`img`), never from the bundle.
pub fn check_bundle(bundle: &Bundle, img: &'static Image, anchor: Option<ChainState>, now: u64) -> Report {
    let mut rep = verify(&Inputs { receipt: &bundle.receipt, image: img, anchor, now });
    rep.check(Some(bundle.network) == network_code(img.network), "bundle header: network is this verifier's");
    rep.check(hex32(img.method_id_hex) == Some(bundle.image), format!("bundle header: image {} is this verifier's", hex(&bundle.image)));
    if let Some(cs) = &rep.state {
        let same = cs.height == bundle.stop_height && cs.tip_hash == bundle.tip_hash && cs.cum_work == bundle.cum_work
            && cs.trie_root == bundle.trie_root;
        rep.check(same, "bundle header: height, tip, work and trie_root equal the verified journal's");
    }
    if rep.failed() {
        rep.set_verdict(Verdict::Fail);
    }
    rep
}

#[cfg(test)]
mod bundle_tests {
    use super::*;

    #[test]
    fn roundtrip() {
        let b = Bundle { network: 1, image: [7; 32], stop_height: 2600, tip_hash: [1; 32], cum_work: [2; 32],
                         trie_root: [3; 32], receipt: vec![9; 100] };
        let e = b.encode();
        assert_eq!(e.len(), BUNDLE_HEADER + 100);
        assert_eq!(Bundle::decode(&e).unwrap(), b);
        assert!(Bundle::decode(&e[..e.len() - 1]).is_err());
        let mut v = e.clone();
        v[4] = 1; // a version-1 bundle (with a hints-file hash) is refused
        assert!(Bundle::decode(&v).is_err());
    }
}

// At the end of the file on purpose: every line above keeps its number, and with it every panic location the wasm
// modules embed.
/// A verifying key file the CALLER pins (review R1-6 #1, 27.11.2026): its bytes, refused unless SHA-256(file) equals
/// `pin_hex` (64 hex digits, from the image's published record or the caller's own build's `vk.sha256`), never pinned
/// to itself. OpenVM's verifier trusts the key it is given and the image id does not bind the key (engine/VERIFIER.md),
/// so a key file that arrives with the proof, unpinned, proves nothing. `what` names the flags in the messages.
pub fn read_pinned_key(path: &str, pin_hex: Option<&str>, what: &str) -> Result<Vec<u8>, String> {
    use sha2::Digest as _;
    let pin_hex = pin_hex.ok_or_else(|| format!("{what} needs its pin ({what}-sha256 <64 hex digits>, the SHA-256 of the key \
        file from the image's record or your own build): the image id does not bind the key, so an unpinned key proves nothing"))?;
    let want = hex32(pin_hex.trim()).ok_or_else(|| format!("{what}-sha256: not 64 hex digits ({pin_hex:?})"))?;
    let bytes = std::fs::read(path).map_err(|e| format!("{what} {path}: {e}"))?;
    let got: [u8; 32] = sha2::Sha256::digest(&bytes).into();
    if got != want {
        return Err(format!("{what} {path}: its SHA-256 is {}, not the pin {}: not the pinned key", hex(&got), hex(&want)));
    }
    Ok(bytes)
}

// At the end of the file on purpose: every line above keeps its number (the wasm modules embed panic locations).
impl Image {
    /// The same image as an engine build with this verifying key: node format 2 (profile bit 7, what every engine guest
    /// computes) and the key, accepted only as exactly the bytes `pin` names (SHA-256 of the key file, from the image's
    /// record or the reader's own build): the image id does not bind the key (engine/VERIFIER.md; review R2-5 #1).
    pub fn with_pinned_engine_key(&'static self, bytes: Vec<u8>, pin: &[u8; 32]) -> Result<&'static Image, String> {
        use sha2::Digest as _;
        self.check_caller_pin(pin)?;
        let got: [u8; 32] = sha2::Sha256::digest(&bytes).into();
        if got != *pin {
            return Err(format!("the verifying key is not the image's pinned key (its SHA-256 is {}, the pin {})", hex(&got), hex(pin)));
        }
        Ok(self.with_engine_key_unchecked(bytes))
    }
}

/// The tip verdicts (28.11.2026): every claim form, every status, and the verdict each gives, with a control per
/// status that must not reach it.
#[cfg(test)]
mod tip_tests {
    use super::*;
    const H200: &str = "000000008f1a7008320c16b8402b7f11e82951f44ca2663caf6860ab2eeef320";
    fn tip() -> [u8; 32] {
        let mut t = hex32(H200).unwrap();
        t.reverse();
        t
    }
    fn st(c: &str) -> TipStatus {
        judge_tip(200, &tip(), Some(c)).0
    }
    fn other() -> String {
        format!("{}1", &H200[..63])
    }

    #[test]
    fn the_claim_grammar() {
        assert_eq!(TipClaim::parse(&format!("200:{H200}")), Some(TipClaim::Tip { height: 200, hash: H200.into() }));
        assert_eq!(TipClaim::parse(&format!("200:{}@212", H200.to_uppercase())), Some(TipClaim::InChain { height: 200, hash: H200.into(), tip: 212 }));
        assert_eq!(TipClaim::parse("@199"), Some(TipClaim::Ends { tip: 199 }));
        for bad in ["", "@", "@+1", "@01", &format!("200:{H200}@199"), &format!("200:{H200}@"), &format!("0200:{H200}"), "200:xyz", &format!("200:{H200}@2@3")] {
            assert_eq!(TipClaim::parse(bad), None, "{bad:?}");
        }
        for c in [format!("200:{H200}"), format!("200:{H200}@212"), "@7".to_string()] {
            assert_eq!(TipClaim::parse(&c).unwrap().to_string(), c);
        }
    }

    #[test]
    fn every_status() {
        // a bare h:hash names a block, not the caller's tip height: the proof's tip there is in the chain, unplaced
        assert_eq!(st(&format!("200:{H200}")), TipStatus::Unchecked, "bare h:hash at the proof's tip: never CURRENT");
        let (_, (ok, line)) = judge_tip(200, &tip(), Some(&format!("200:{H200}")));
        assert!(ok && line.starts_with("TIP UNCHECKED: block 200") && line.contains(&format!("200:{H200}@<your tip height>"))
                && line.contains("--bitcoin-cli / --mempool"), "{line}");
        assert_eq!(st(&format!("200:{H200}@200")), TipStatus::Current, "only a stated tip height gives CURRENT");
        assert_eq!(st(&format!("200:{H200}@212")), TipStatus::Behind(12));
        // controls: the same forms with another block at 200, or a chain that ends below it
        assert_eq!(st(&format!("200:{}", other())), TipStatus::NotOnYourChain);
        assert_eq!(st(&format!("200:{}@212", other())), TipStatus::NotOnYourChain);
        assert_eq!(st("@199"), TipStatus::NotOnYourChain);
        assert_eq!(st(&format!("199:{H200}")), TipStatus::Unchecked, "a bare block below the proof's tip cannot place it");
        assert_eq!(st(&format!("201:{}", other())), TipStatus::Unchecked, "a bare block above: it cannot place it either");
        assert_eq!(judge_tip(200, &tip(), None).0, TipStatus::Unchecked);
        assert_eq!(judge_tip(200, &tip(), Some("  ")).0, TipStatus::Unchecked);
        assert_eq!(st(&format!("199:{H200}@212")), TipStatus::Malformed, "a lookup about another height");
        assert_eq!(st("@200"), TipStatus::Malformed, "a chain that reaches 200 has a block 200");
        assert_eq!(st("200:abc"), TipStatus::Malformed);
        // the line's ok: false exactly for NOT ON YOUR CHAIN and a malformed claim
        for (c, ok) in [(format!("200:{H200}@212"), true), ("@1".into(), false), ("x".into(), false), (format!("201:{H200}"), true),
                        (format!("200:{H200}"), true), (format!("200:{}", other()), false)] {
            assert_eq!(judge_tip(200, &tip(), Some(&c)).1 .0, ok, "{c}");
        }
        assert!(judge_tip(200, &tip(), Some(&format!("200:{H200}@212"))).1 .1.starts_with("BEHIND 12:"));
    }

    #[test]
    fn verdicts_and_exit_codes() {
        use TipStatus::*;
        assert_eq!(Verdict::judge(false, false, &Current), Verdict::Current);
        assert_eq!(Verdict::judge(false, false, &Behind(3)), Verdict::Behind(3));
        assert_eq!(Verdict::judge(false, false, &Unchecked), Verdict::TipUnchecked);
        assert_eq!(Verdict::judge(false, false, &NotOnYourChain), Verdict::NotOnYourChain);
        assert_eq!(Verdict::judge(false, false, &Malformed), Verdict::Fail);
        for t in [Current, Behind(3), Unchecked, NotOnYourChain] {
            assert_eq!(Verdict::judge(true, false, &t), Verdict::Fail, "a failed check is FAIL whatever the tip");
        }
        assert_eq!(Verdict::judge(false, true, &Current), Verdict::Demo);
        assert_eq!(Verdict::judge(false, true, &Unchecked), Verdict::Demo);
        assert_eq!(Verdict::judge(false, true, &NotOnYourChain), Verdict::Fail, "DEMO with a tip not on your chain: FAIL, as before");
        let all = [Verdict::Current, Verdict::Fail, Verdict::Demo, Verdict::Behind(1), Verdict::TipUnchecked, Verdict::NotOnYourChain];
        assert_eq!(all.map(|v| v.exit_code()), [0, 1, 2, 3, 4, 5]);
        assert_eq!(all.map(|v| v.name()), ["CURRENT", "FAIL", "DEMO", "BEHIND 1", "TIP UNCHECKED", "NOT ON YOUR CHAIN"].map(String::from));
        assert_eq!(all.map(|v| v.json()), ["current", "fail", "demo", "behind", "tip-unchecked", "not-on-your-chain"]);
        assert_eq!(all.map(|v| v.is_valid()), [true, false, false, true, true, false]);
        // the caller-image cap (29.11.2026): CURRENT, BEHIND, TIP UNCHECKED -> DEMO; FAIL, DEMO, NOT ON YOUR CHAIN stay
        assert_eq!(all.map(|v| v.cap_caller_image(true)),
                   [Verdict::Demo, Verdict::Fail, Verdict::Demo, Verdict::Demo, Verdict::Demo, Verdict::NotOnYourChain]);
        assert_eq!(all.map(|v| v.cap_caller_image(false)), all, "no cap without a caller-named image");
        // PROVEN FROM GENESIS TO h (01.12.2026): exit 2 like DEMO, its own token, JSON name and height; never "valid";
        // a caller-named image's cap turns it into DEMO; or_genesis turns only a DEMO into it
        let g = Verdict::FromGenesis(812_345);
        assert_eq!((g.exit_code(), g.token(), g.json(), g.name(), g.proven_to(), g.is_valid(), g.behind()),
                   (2, "FROM_GENESIS", "from-genesis", "PROVEN FROM GENESIS TO 812345".to_string(), Some(812_345), false, None));
        assert_eq!((g.cap_caller_image(true), g.cap_caller_image(false)), (Verdict::Demo, g));
        assert_eq!(all.map(|v| v.or_genesis(Some(7))),
                   [Verdict::Current, Verdict::Fail, Verdict::FromGenesis(7), Verdict::Behind(1), Verdict::TipUnchecked, Verdict::NotOnYourChain]);
        assert_eq!(all.map(|v| v.or_genesis(None)), all, "no genesis height: nothing changes");
        // the order a reader uses: judge, cap, then or_genesis; a low-work chain whose tip is NOT on your chain is FAIL
        assert_eq!(Verdict::judge(false, true, &NotOnYourChain).or_genesis(Some(7)), Verdict::Fail);
        assert_eq!(Verdict::judge(true, true, &Current).or_genesis(Some(7)), Verdict::Fail, "a failed check stays FAIL");
        for t in [Current, Behind(3), Unchecked] {
            assert_eq!(Verdict::judge(false, true, &t).or_genesis(Some(7)), Verdict::FromGenesis(7), "{t:?}");
        }
        assert_eq!(Verdict::Demo.proven_to(), None);
        // a fact about block 180 of a chain proven to 200 says the chain's height, 200 (the fact's own is holds_at)
        let n = FactStanding::note_at(Verdict::FromGenesis(200), 200, 180);
        assert!(n.contains("holds at block 180 of a chain proven from genesis to block 200"), "{n}");
        assert!(FactStanding::note(Verdict::FromGenesis(200), 200).contains("holds at block 200 of a chain proven from genesis to block 200"));
        // the four DEMO cases of the core CLI: only from genesis, published, low work is PROVEN FROM GENESIS
        assert_eq!(genesis_shortfall(false, false, true, 200), Some(200), "from genesis, published, below the work/checkpoint");
        assert_eq!(genesis_shortfall(false, true, true, 200), None, "a caller-named image: DEMO");
        assert_eq!(genesis_shortfall(true, false, true, 200), None, "a supplied anchor, low work: DEMO");
        assert_eq!(genesis_shortfall(true, false, false, 200), None, "a supplied anchor: DEMO");
        assert_eq!(genesis_shortfall(false, false, false, 200), None, "enough work: the tip's verdict, not this");
        assert_eq!(Verdict::Demo.or_genesis(genesis_shortfall(true, false, true, 200)), Verdict::Demo);
    }

    /// Which images cap (29.11.2026): a caller-named id without --own-image; not the same id stated as the caller's own
    /// build. A published image (the network records since the Stage 4 freeze) is never capped: is_published()
    /// short-circuits caps_verdict.
    #[test]
    fn caller_named_images_cap() {
        let net = Image::by_network("mainnet").unwrap();
        let named = net.with_method_id(&"ab".repeat(32)).unwrap();
        assert!(!net.caps_verdict() && net.is_published(), "the network record is the published image");
        assert!(named.caps_verdict() && !named.is_published());
        let own = named.as_own_build();
        assert!(!own.caps_verdict() && own.own_build && std::ptr::eq(own, own.as_own_build()));
        // the flag survives the helpers applied after it (the key, the product profile)
        assert!(!own.with_product().with_engine_key_unchecked(vec![1, 2, 3]).caps_verdict());
        assert!(named.with_product().with_engine_key_unchecked(vec![1, 2, 3]).caps_verdict());
        let mut r = Report { checks: Vec::new(), state: None, verdict: Verdict::Fail, low_work: false, undo_from: pin::NO_UNDO,
                             caller_image: true, image_capped: false };
        r.set_verdict(Verdict::Behind(3));
        assert_eq!((r.verdict, r.image_capped, r.statement_demo()), (Verdict::Demo, true, false));
        r.set_verdict(Verdict::Demo);
        assert_eq!((r.verdict, r.image_capped, r.statement_demo()), (Verdict::Demo, false, true));
        r.set_verdict(Verdict::NotOnYourChain);
        assert_eq!((r.verdict, r.image_capped), (Verdict::NotOnYourChain, false));
        assert!(own_image_chunk(&[]).unwrap() == false && own_image_chunk(&[0]).unwrap() == false && own_image_chunk(&[1]).unwrap());
        assert!(own_image_chunk(&[2]).is_err() && own_image_chunk(&[1, 1]).is_err());
        assert!(CAPPED_REASON.contains(OWN_IMAGE_HOW), "one spelling of how to opt in");
    }

    #[test]
    fn facts_are_ok_only_under_current() {
        let all = [Verdict::Current, Verdict::Behind(12), Verdict::TipUnchecked, Verdict::NotOnYourChain, Verdict::Demo, Verdict::Fail];
        for v in all {
            let f = FactStanding::of(true, v, 200);
            assert_eq!(f.ok, v == Verdict::Current, "{v:?}");
            assert_eq!(f.holds_at, Some(200), "{v:?}: a fact that holds says where");
            assert_eq!(f.behind, match v { Verdict::Current => Some(0), Verdict::Behind(n) => Some(n), _ => None }, "{v:?}");
            assert_eq!(FactStanding::of(false, v, 200), FactStanding { ok: false, holds_at: None, behind: None }, "{v:?}");
        }
        let j = FactStanding::of(true, Verdict::Behind(12), 200).json("x");
        assert_eq!(j, serde_json::json!({"ok": false, "what": "x", "holds_at": 200, "behind": 12}));
        assert_eq!(FactStanding::of(true, Verdict::Current, 200).json("x")["ok"], true);
        assert_eq!(FactStanding::of(true, Verdict::TipUnchecked, 200).json("x")["behind"], serde_json::Value::Null);
        assert_eq!(FactStanding::of(true, Verdict::Current, 200).mark(), "ok");
        assert_eq!(FactStanding::of(true, Verdict::Behind(3), 200).mark(), "NOT CURRENT: holds at block 200, 3 behind");
        assert_eq!(FactStanding::of(true, Verdict::TipUnchecked, 200).mark(), "NOT CURRENT: holds at block 200");
        assert_eq!(FactStanding::of(false, Verdict::Current, 200).mark(), "FAIL");
        let facts = [(200, Ok("a".to_string())), (200, Err("b".to_string()))];
        let cur = FactStanding::json_all(&facts, Verdict::Current, 200);
        assert_eq!(cur[0], serde_json::json!({"ok": true, "what": "a", "holds_at": 200, "behind": 0}));
        assert_eq!(cur[1], serde_json::json!({"ok": false, "what": "b", "holds_at": null, "behind": null}));
        let beh = FactStanding::json_all(&facts, Verdict::Behind(5), 200);
        assert_eq!((beh[0]["ok"].clone(), beh[0]["holds_at"].clone(), beh[0]["behind"].clone()), (false.into(), 200.into(), 5.into()));
        assert!(beh[0]["what"].as_str().unwrap().starts_with("NOT CURRENT: holds as of block 200, 5 block(s)"));
        assert_eq!(beh[1]["ok"], false);
    }

    /// Fable f2 #1, #2: a fact about block `at` below the proof's tip H held at `at`: never `ok`, under CURRENT too;
    /// `holds_at` is `at`; `behind` is (H - at) + n.
    #[test]
    fn a_fact_below_the_tip_is_never_ok() {
        use Verdict::*;
        for (v, behind) in [(Current, Some(20)), (Behind(12), Some(32)), (TipUnchecked, None), (NotOnYourChain, None), (Demo, None), (Fail, None)] {
            let f = FactStanding::of_at(true, v, 200, 180);
            assert_eq!(f, FactStanding { ok: false, holds_at: Some(180), behind }, "{v:?}");
            assert_eq!(FactStanding::of_at(false, v, 200, 180), FactStanding { ok: false, holds_at: None, behind: None }, "{v:?}");
            assert!(FactStanding::note_at(v, 200, 180).starts_with("NOT CURRENT: holds "), "{v:?}");
            assert!(FactStanding::note_at(v, 200, 180).contains("block 180"), "{v:?}");
            assert_eq!(FactStanding::of_at(true, v, 200, 200), FactStanding::of(true, v, 200), "{v:?}: at the tip, as before");
        }
        assert_eq!(FactStanding::of_at(true, Current, 200, 180).mark(), "NOT CURRENT: holds at block 180, 20 behind");
        assert_eq!(FactStanding::of_at(true, Behind(u32::MAX), 200, 0).behind, Some(u32::MAX), "saturates");
        let facts = [(180, Ok("a".to_string())), (200, Ok("b".to_string()))];
        let cur = FactStanding::json_all(&facts, Current, 200);
        assert_eq!((cur[0]["ok"].clone(), cur[0]["holds_at"].clone(), cur[0]["behind"].clone()), (false.into(), 180.into(), 20.into()));
        assert!(cur[0]["what"].as_str().unwrap().starts_with("NOT CURRENT: holds as of block 180, 20 block(s) below the proof's tip 200"));
        assert_eq!(cur[1], serde_json::json!({"ok": true, "what": "b", "holds_at": 200, "behind": 0}));
    }

    #[test]
    fn lookups_merge() {
        let l = |s: &str, t: u32, h: Option<&str>| Lookup { source: s.into(), tip: t, at_height: h.map(String::from) };
        assert_eq!(merge_lookups(200, &[l("node", 212, Some(H200)), l("explorer", 213, Some(H200))]),
                   Ok(TipClaim::InChain { height: 200, hash: H200.into(), tip: 213 }));
        assert_eq!(merge_lookups(200, &[l("node", 150, None), l("explorer", 199, None)]), Ok(TipClaim::Ends { tip: 199 }));
        assert!(merge_lookups(200, &[l("node", 212, Some(H200)), l("explorer", 212, Some(&other()))]).unwrap_err().contains("disagree"));
        assert!(merge_lookups(200, &[l("node", 212, Some(H200)), l("explorer", 199, None)]).unwrap_err().contains("disagree"));
        assert!(merge_lookups(200, &[l("node", 212, None)]).is_err(), "a tip above 200 with no block 200");
        assert!(merge_lookups(200, &[]).is_err());
    }
}

impl Image {
    /// May a CALLER's key, pinned by `pin`, stand in for this image's? (Fable f2 #3.) Not when the image carries its own
    /// key (a published record, once the Stage 4 freeze embeds one) and `pin` is not that key's pin: the published id
    /// would otherwise lift the caller-image cap ([`Image::caps_verdict`] looks only at the id) for a key the reader
    /// cannot vouch for, and OpenVM's verifier trusts the key it is given. A caller key with the record's own pin is the
    /// record's key byte for byte, so it is taken. An image without a key (every one today) takes any pinned key.
    pub fn check_caller_pin(&self, pin: &[u8; 32]) -> Result<(), String> {
        match &self.engine_key {
            Some(k) if k.pin_hex != hex(pin) => Err(format!(
                "image {} has its own verifying key (pin {}): a key with another pin ({}) is refused; give that pin, or no key",
                self.method_id_hex, k.pin_hex, hex(pin))),
            _ => Ok(()),
        }
    }
}

/// Fable f2 #3: a record that carries a key (what a published image will be) takes only its own pin.
#[cfg(test)]
mod record_key_tests {
    use super::*;
    fn record() -> &'static Image {
        let m = Image::by_network("mainnet").unwrap().with_method_id(&"ab".repeat(32)).unwrap();
        m.with_engine_key_unchecked(b"the record's key".to_vec())
    }
    fn pin_of(b: &[u8]) -> [u8; 32] {
        use sha2::Digest as _;
        sha2::Sha256::digest(b).into()
    }

    #[test]
    fn a_record_with_a_key_refuses_another_pin() {
        let rec = record();
        // a forged key, pinned by the caller to itself: refused, whatever the bytes
        let forged = b"a forged key".to_vec();
        let e = rec.with_pinned_engine_key(forged.clone(), &pin_of(&forged)).err().expect("refused");
        assert!(e.contains("has its own verifying key") && e.contains(rec.engine_key.unwrap().pin_hex), "{e}");
        assert!(rec.check_caller_pin(&pin_of(&forged)).is_err());
        // the record's own key under its own pin: taken (the same bytes)
        let own = b"the record's key".to_vec();
        let i = rec.with_pinned_engine_key(own.clone(), &pin_of(&own)).unwrap();
        assert_eq!(i.engine_key.unwrap().pin_hex, rec.engine_key.unwrap().pin_hex);
        // an image without a key takes any pinned key (every image today), and still checks the pin
        let bare = Image::by_network("mainnet").unwrap().with_method_id(&"ab".repeat(32)).unwrap();
        assert!(bare.with_pinned_engine_key(forged.clone(), &pin_of(&forged)).is_ok());
        assert!(bare.with_pinned_engine_key(forged, &pin_of(b"other")).is_err());
        // another id on a record with a key does not inherit that key (it is the record's id's, not the new one's)
        let other = rec.with_method_id(&"cd".repeat(32)).unwrap();
        assert!(other.engine_key.is_none());
        assert!(other.with_pinned_engine_key(b"x".to_vec(), &pin_of(b"x")).is_ok());
    }
}
