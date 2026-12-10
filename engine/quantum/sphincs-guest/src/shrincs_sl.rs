//! SHRINCS **stateless** verifier: SLH-DSA (FORS + hypertree of XMSS over WOTS-TW) with SHRINCS
//! parameters (n=16, h=45, d=5, h'=9, a=13, k=10, w=16) and the SHRINCS `H_msg_sl` message hash
//! and 22-byte address format. Verify only.
//!
//! Ported from the SHRINCS spec reference and validated against all 12 stateless vectors in the
//! vendored `shrincs_vectors.json` via a standalone Python check before this port. Naive tweakable
//! hash (constant first block not cached), matching the M2/M4 measurements.
use crate::sha256;
use alloc::vec::Vec;

const W: u32 = 16;
const C1: usize = 32;
const C2: usize = 3;
const CC: usize = 35; // C1 + C2
const CHSUM_MAX: u32 = (C1 as u32) * (W - 1); // 480
const XH: usize = 9; // XMSS height
const LAYERS: usize = 5;
const A: usize = 13; // FORS tree height
const K: usize = 10; // FORS trees
const FORS_DIGEST: usize = 17;
const TREE_IDX_SZ: usize = 5;
const PREFIX: usize = 24;
const TREE_IDX_BITS: u32 = 36; // XH*(LAYERS-1)
const CHAINS_SIZE: usize = CC * 16; // 560
const XMSS_SIG: usize = CHAINS_SIZE + 16 * XH; // 704
const HT_SIG: usize = LAYERS * XMSS_SIG; // 3520
const FORS_SIG: usize = 16 * K * (A + 1); // 2240
pub const SPHX_SIG: usize = 16 + FORS_SIG + HT_SIG; // 5776

const SL_WOTS_TW_HASH: u8 = 0;
const SL_WOTS_TW_PK: u8 = 1;
const SL_XMSS_TREE: u8 = 2;
const SL_FORS_TREE: u8 = 3;
const SL_FORS_ROOTS: u8 = 4;

/// 22-byte address: height(1) ‖ index(8 BE) ‖ type(1) ‖ word1(4) ‖ word2(4) ‖ word3(4).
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

/// base_2b: `out_len` groups of `b` bits from `x`, MSB first.
fn base_2b(x: &[u8], b: u32, out: &mut [u32]) {
    let mut j = 0usize;
    let mut bits: u32 = 0;
    let mut total: u64 = 0;
    for o in out.iter_mut() {
        let need = if b > bits { (b - bits).div_ceil(8) } else { 0 };
        for _ in 0..need {
            total = (total << 8) + (if j < x.len() { x[j] as u64 } else { 0 });
            j += 1;
            bits += 8;
        }
        bits -= b;
        *o = (total >> bits) as u32;
        total &= if bits > 0 { (1u64 << bits) - 1 } else { 0 };
    }
}

fn h_msg_sl(r: &[u8], pk_seed: &[u8], sl_root: &[u8], m: &[u8]) -> [u8; 32] {
    let mut inner = Vec::with_capacity(16 + 16 + 16 + m.len());
    inner.extend_from_slice(r);
    inner.extend_from_slice(pk_seed);
    inner.extend_from_slice(sl_root);
    inner.extend_from_slice(m);
    let hi = sha256(&inner);
    let mut outer = Vec::with_capacity(16 + 16 + 32 + 4);
    outer.extend_from_slice(r);
    outer.extend_from_slice(pk_seed);
    outer.extend_from_slice(&hi);
    outer.extend_from_slice(&[0u8; 4]);
    sha256(&outer)
}

fn wots_tw_indexes(msg: &[u8]) -> [u32; CC] {
    let mut idx = [0u32; CC];
    base_2b(msg, 4, &mut idx[..C1]);
    let mut sum = 0u32;
    for &d in &idx[..C1] {
        sum += d;
    }
    let checksum = CHSUM_MAX - sum;
    for i in 0..C2 {
        idx[C1 + C2 - 1 - i] = (checksum >> (4 * i as u32)) % W;
    }
    idx
}

fn wots_tw_chain(mut node: [u8; 16], start: u32, stop: u32, pk_seed: &[u8], layer: u8, ta: u64, kp: u32, ci: u32) -> [u8; 16] {
    let mut j = start;
    while j < stop {
        node = th(pk_seed, &adrs(layer, ta, SL_WOTS_TW_HASH, kp, ci, j), &node);
        j += 1;
    }
    node
}

fn wots_tw_pk_from_sig(sig: &[u8], msg: &[u8], pk_seed: &[u8], layer: u8, ta: u64, kp: u32) -> [u8; 16] {
    let idx = wots_tw_indexes(msg);
    let mut tips = Vec::with_capacity(CHAINS_SIZE);
    for i in 0..CC {
        let mut node = [0u8; 16];
        node.copy_from_slice(&sig[i * 16..(i + 1) * 16]);
        let v = wots_tw_chain(node, idx[i], W - 1, pk_seed, layer, ta, kp, i as u32);
        tips.extend_from_slice(&v);
    }
    th(pk_seed, &adrs(layer, ta, SL_WOTS_TW_PK, kp, 0, 0), &tips)
}

fn xmss_pk_from_sig(kp: u32, sig: &[u8], msg: &[u8], pk_seed: &[u8], layer: u8, ta: u64) -> [u8; 16] {
    let mut node = wots_tw_pk_from_sig(&sig[0..CHAINS_SIZE], msg, pk_seed, layer, ta, kp);
    let auth = &sig[CHAINS_SIZE..XMSS_SIG];
    for k in 0..XH {
        let parent = adrs(layer, ta, SL_XMSS_TREE, 0, (k + 1) as u32, kp >> (k + 1));
        let sib = &auth[k * 16..(k + 1) * 16];
        let mut m = [0u8; 32];
        if (kp >> k) & 1 == 1 {
            m[..16].copy_from_slice(sib);
            m[16..].copy_from_slice(&node);
        } else {
            m[..16].copy_from_slice(&node);
            m[16..].copy_from_slice(sib);
        }
        node = th(pk_seed, &parent, &m);
    }
    node
}

fn hypertree_verify(mut msg: [u8; 16], sig: &[u8], pk_seed: &[u8], mut tree_index: u64, mut leaf_index: u32, sl_root: &[u8]) -> bool {
    for j in 0..LAYERS {
        let ls = &sig[j * XMSS_SIG..(j + 1) * XMSS_SIG];
        msg = xmss_pk_from_sig(leaf_index, ls, &msg, pk_seed, j as u8, tree_index);
        leaf_index = (tree_index % (1u64 << XH)) as u32;
        tree_index >>= XH;
    }
    &msg[..] == sl_root
}

fn fors_pk_from_sig(sig: &[u8], md: &[u8], pk_seed: &[u8], layer: u8, ta: u64, kp: u32) -> [u8; 16] {
    let mut idxset = [0u32; K];
    base_2b(md, A as u32, &mut idxset);
    let mut roots = Vec::with_capacity(K * 16);
    let seg = 16 * (A + 1);
    for i in 0..K {
        let off = i * seg;
        let mut node = [0u8; 16];
        node.copy_from_slice(&sig[off..off + 16]);
        let node_idx = (i as u32) * (1 << A) + idxset[i];
        node = th(pk_seed, &adrs(layer, ta, SL_FORS_TREE, kp, 0, node_idx), &node);
        for j in 0..A {
            let parent = adrs(layer, ta, SL_FORS_TREE, kp, (j + 1) as u32, node_idx >> (j + 1));
            let sib = &sig[off + 16 * (j + 1)..off + 16 * (j + 2)];
            let mut m = [0u8; 32];
            if (node_idx >> j) & 1 == 1 {
                m[..16].copy_from_slice(sib);
                m[16..].copy_from_slice(&node);
            } else {
                m[..16].copy_from_slice(&node);
                m[16..].copy_from_slice(sib);
            }
            node = th(pk_seed, &parent, &m);
        }
        roots.extend_from_slice(&node);
    }
    th(pk_seed, &adrs(layer, ta, SL_FORS_ROOTS, kp, 0, 0), &roots)
}

fn to_u64(b: &[u8]) -> u64 {
    let mut v = 0u64;
    for &x in b {
        v = (v << 8) | x as u64;
    }
    v
}

/// Verify a **stateless** SHRINCS signature. `pk` = 48 bytes (pk_seed ‖ sl_root ‖ sf_root).
pub fn verify_stateless(pk: &[u8], message: &[u8], ctx: &[u8], signature: &[u8]) -> bool {
    // BIP: a context over 255 bytes is invalid. Without this, `ctx.len() as u8` below wraps.
    if ctx.len() > 255 || pk.len() != 48 || signature.is_empty() {
        return false;
    }
    let pk_seed = &pk[0..16];
    let sl_root = &pk[16..32];
    let sf_root = &pk[32..48];
    if signature[0] != 255 {
        return false; // not a stateless signature
    }
    let sig = &signature[1..];
    if sig.len() != SPHX_SIG {
        return false;
    }
    // slh_dsa_verify over (sf_root ‖ message), checked against sl_root.
    let mut cm = Vec::with_capacity(2 + ctx.len() + 16 + message.len());
    cm.push(0u8);
    cm.push(ctx.len() as u8);
    cm.extend_from_slice(ctx);
    cm.extend_from_slice(sf_root);
    cm.extend_from_slice(message);

    let r = &sig[0..16];
    let fs = &sig[16..16 + FORS_SIG];
    let hs = &sig[16 + FORS_SIG..SPHX_SIG];
    let digest = h_msg_sl(r, pk_seed, sl_root, &cm);
    let fors_digest = &digest[..FORS_DIGEST];
    let tree_index = to_u64(&digest[FORS_DIGEST..FORS_DIGEST + TREE_IDX_SZ]) & ((1u64 << TREE_IDX_BITS) - 1);
    let leaf_index = (to_u64(&digest[FORS_DIGEST + TREE_IDX_SZ..PREFIX]) & ((1u64 << XH) - 1)) as u32;
    let fors_pk = fors_pk_from_sig(fs, fors_digest, pk_seed, 0, tree_index, leaf_index);
    hypertree_verify(fors_pk, hs, pk_seed, tree_index, leaf_index, sl_root)
}
