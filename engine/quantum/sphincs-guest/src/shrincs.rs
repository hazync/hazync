//! SHRINCS **stateful** verifier (WOTS+C over a variable-depth FXMSS Merkle tree).
//!
//! Ported from the SHRINCS spec reference and validated bit-for-bit against the vendored
//! `shrincs_vectors.json` (30/30 stateful vectors: 25 accept, 5 reject) in a standalone check
//! before this port. The stateless path (SLH-DSA with SHRINCS parameters) is handled separately.
//!
//! Every tweakable hash is `sha256(pk_seed ‖ zeros(48) ‖ ADRS22 ‖ M)[:16]`; the constant first
//! 64-byte block (pk_seed ‖ zeros) is NOT cached here (naive), matching the M2 SLH-DSA measurement.
use crate::sha256;
use alloc::vec::Vec;

const W: u32 = 16;
const CHAINS: usize = 32;
const CHAINS_SIZE: usize = 512;
const CONST_SUM: u32 = 240;
const FXMSS_HEIGHT: u8 = 255;
const INDEX_BITS: u32 = 64;
pub const SF_MIN: usize = 548;
pub const SF_MAX: usize = 4619;

const TY_WOTS_C_HASH: u8 = 16;
const TY_WOTS_C_PK: u8 = 17;
const TY_FXMSS_TREE: u8 = 18;
const TY_WOTS_C_GRIND: u8 = 22;

/// 22-byte address: height(1) ‖ index(8 BE) ‖ type(1) ‖ word1(4 BE) ‖ word2(4 BE) ‖ word3(4 BE).
fn adrs(height: u8, index: u64, ty: u8, w1: u32, w2: u32, w3: u32) -> [u8; 22] {
    let mut a = [0u8; 22];
    a[0] = height;
    a[1..9].copy_from_slice(&index.to_be_bytes());
    a[9] = ty;
    a[10..14].copy_from_slice(&w1.to_be_bytes());
    a[14..18].copy_from_slice(&w2.to_be_bytes());
    a[18..22].copy_from_slice(&w3.to_be_bytes());
    a
}

/// Tweakable hash: `sha256(pk_seed ‖ zeros(48) ‖ ADRS ‖ M)[:16]`.
fn th(pk_seed: &[u8], a: &[u8], m: &[u8]) -> [u8; 16] {
    let mut buf = Vec::with_capacity(64 + a.len() + m.len());
    buf.extend_from_slice(pk_seed);
    buf.extend_from_slice(&[0u8; 48]);
    buf.extend_from_slice(a);
    buf.extend_from_slice(m);
    let d = sha256(&buf);
    let mut o = [0u8; 16];
    o.copy_from_slice(&d[0..16]);
    o
}

/// F: one 16-byte chain step, tweaked by WotsCHash(chain i, step j).
fn f_hash(pk_seed: &[u8], height: u8, index: u64, chain_i: u32, hash_j: u32, m: &[u8]) -> [u8; 16] {
    th(pk_seed, &adrs(height, index, TY_WOTS_C_HASH, 0, chain_i, hash_j), m)
}

/// H_grind: `sha256(pk_seed ‖ zeros48 ‖ ADRS[:10] ‖ digest(32) ‖ zeros8 ‖ counter(2 BE))[:16]`.
fn h_grind(pk_seed: &[u8], height: u8, index: u64, digest: &[u8], counter: u16) -> [u8; 16] {
    let a = adrs(height, index, TY_WOTS_C_GRIND, 0, 0, 0);
    let mut buf = Vec::with_capacity(16 + 48 + 10 + 32 + 8 + 2);
    buf.extend_from_slice(pk_seed);
    buf.extend_from_slice(&[0u8; 48]);
    buf.extend_from_slice(&a[0..10]);
    buf.extend_from_slice(digest);
    buf.extend_from_slice(&[0u8; 8]);
    buf.extend_from_slice(&counter.to_be_bytes());
    let d = sha256(&buf);
    let mut o = [0u8; 16];
    o.copy_from_slice(&d[0..16]);
    o
}

/// H_msg_sf: `sha256(R ‖ pk_seed ‖ sha256(R ‖ pk_seed ‖ sf_root ‖ leaf ‖ M) ‖ leaf)`,
/// `leaf = leaf_height(1) ‖ leaf_index(8 BE)`.
fn h_msg_sf(r: &[u8], pk_seed: &[u8], sf_root: &[u8], lh: u8, li: u64, m: &[u8]) -> [u8; 32] {
    let mut leaf = [0u8; 9];
    leaf[0] = lh;
    leaf[1..9].copy_from_slice(&li.to_be_bytes());
    let mut b1 = Vec::with_capacity(16 + 16 + 16 + 9 + m.len());
    b1.extend_from_slice(r);
    b1.extend_from_slice(pk_seed);
    b1.extend_from_slice(sf_root);
    b1.extend_from_slice(&leaf);
    b1.extend_from_slice(m);
    let inner = sha256(&b1);
    let mut b2 = Vec::with_capacity(16 + 16 + 32 + 9);
    b2.extend_from_slice(r);
    b2.extend_from_slice(pk_seed);
    b2.extend_from_slice(&inner);
    b2.extend_from_slice(&leaf);
    sha256(&b2)
}

/// Map the digest+counter to 32 nibble chain indexes; `Some` iff they sum to the constant 240.
fn wots_c_map_digest(pk_seed: &[u8], digest: &[u8], h: u8, i: u64, counter: u16) -> Option<[u8; 32]> {
    let hashed = h_grind(pk_seed, h, i, digest, counter);
    let mut idx = [0u8; 32];
    let mut s: u32 = 0;
    for k in 0..16 {
        let hi = hashed[k] >> 4;
        let lo = hashed[k] & 0xf;
        idx[2 * k] = hi;
        idx[2 * k + 1] = lo;
        s += hi as u32 + lo as u32;
    }
    if s == CONST_SUM {
        Some(idx)
    } else {
        None
    }
}

/// Recover the 16-byte WOTS+C public key from its signature, or `None` if the counter is invalid.
fn wots_c_pubkey_from_sig(ws: &[u8], digest: &[u8], pk_seed: &[u8], lh: u8, li: u64) -> Option<[u8; 16]> {
    let counter = u16::from_be_bytes([ws[0], ws[1]]);
    let idx = wots_c_map_digest(pk_seed, digest, lh, li, counter)?;
    let mut pk = [0u8; CHAINS_SIZE];
    for i in 0..CHAINS {
        let mut node = [0u8; 16];
        node.copy_from_slice(&ws[2 + i * 16..2 + (i + 1) * 16]);
        let mut j = idx[i] as u32;
        while j < W - 1 {
            node = f_hash(pk_seed, lh, li, i as u32, j, &node);
            j += 1;
        }
        pk[i * 16..(i + 1) * 16].copy_from_slice(&node);
    }
    Some(th(pk_seed, &adrs(lh, li, TY_WOTS_C_PK, 0, 0, 0), &pk))
}

/// Recover the FXMSS root from a WOTS+C signature plus a `leaf_depth`-long authentication path.
fn fxmss_pubkey_from_sig(li: u64, lh: u8, sig: &[u8], digest: &[u8], pk_seed: &[u8]) -> Option<[u8; 16]> {
    let ws = &sig[0..2 + CHAINS_SIZE];
    let auth = &sig[2 + CHAINS_SIZE..];
    let leaf_depth = (FXMSS_HEIGHT - lh) as usize;
    if auth.len() != leaf_depth * 16 {
        return None;
    }
    let mut node = wots_c_pubkey_from_sig(ws, digest, pk_seed, lh, li)?;
    for level in 0..leaf_depth {
        // BIP: "x >> n is zero for n >= w". Leaf depth can exceed 64 (unbalanced trees), and a
        // native u64 shift by >= 64 panics in debug / masks the amount in release (UB in C++).
        let ancestor = if level < 64 { li >> level } else { 0 };
        let ph = ((lh as u16 + level as u16 + 1) & 0xff) as u8;
        let sib = &auth[level * 16..(level + 1) * 16];
        let mut m = [0u8; 32];
        if ancestor & 1 == 0 {
            m[0..16].copy_from_slice(&node);
            m[16..32].copy_from_slice(sib);
        } else {
            m[0..16].copy_from_slice(sib);
            m[16..32].copy_from_slice(&node);
        }
        node = th(pk_seed, &adrs(ph, ancestor >> 1, TY_FXMSS_TREE, 0, 0, 0), &m);
    }
    Some(node)
}

/// Verify a **stateful** SHRINCS signature. `pk` is the 48-byte key (pk_seed ‖ sl_root ‖ sf_root).
/// Returns false for a stateless signature (indicator == 255); route those to the stateless verifier.
pub fn verify_stateful(pk: &[u8], message: &[u8], ctx: &[u8], signature: &[u8]) -> bool {
    // BIP: a context over 255 bytes is invalid. Without this, `ctx.len() as u8` below wraps.
    if ctx.len() > 255 || pk.len() != 48 || signature.is_empty() {
        return false;
    }
    let pk_seed = &pk[0..16];
    let sl_root = &pk[16..32];
    let sf_root = &pk[32..48];

    let indicator = signature[0];
    if indicator == FXMSS_HEIGHT {
        return false; // stateless path handled elsewhere
    }
    if signature.len() < SF_MIN || signature.len() > SF_MAX {
        return false;
    }
    let r = &signature[1..17];
    let lh = indicator;
    let leaf_depth = (FXMSS_HEIGHT - lh) as u32;
    let lis = (core::cmp::min(leaf_depth, INDEX_BITS) as usize + 7) / 8;
    if 17 + lis > signature.len() {
        return false;
    }
    let mut li: u64 = 0;
    for b in &signature[17..17 + lis] {
        li = (li << 8) | (*b as u64);
    }
    if leaf_depth < INDEX_BITS && li >= (1u64 << leaf_depth) {
        return false;
    }
    let fxmss_sig = &signature[17 + lis..];
    if fxmss_sig.len() != 2 + CHAINS_SIZE + (leaf_depth as usize) * 16 {
        return false;
    }
    let mut bound = Vec::with_capacity(2 + ctx.len() + 16 + message.len());
    bound.push(0u8);
    bound.push(ctx.len() as u8);
    bound.extend_from_slice(ctx);
    bound.extend_from_slice(sl_root);
    bound.extend_from_slice(message);
    let digest = h_msg_sf(r, pk_seed, sf_root, lh, li, &bound);
    match fxmss_pubkey_from_sig(li, lh, fxmss_sig, &digest, pk_seed) {
        Some(root) => &root[..] == sf_root,
        None => false,
    }
}
