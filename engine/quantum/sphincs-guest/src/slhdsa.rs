//! SLH-DSA-SHA2-128s (FIPS 205) signature VERIFICATION, no_std, for OpenVM.
//!
//! Verify only (consensus never signs). All hashing goes through `crate::sha256`, which is OpenVM's
//! SHA256 precompile. Naive construction first (full input hashed per call — the constant first
//! block PK.seed‖toByte(0,48) is NOT yet precomputed); correctness before the optimisation.
//! Validated against a vector from the independent `fips205` crate (engine/quantum/vectorgen).
//!
//! Parameters (FIPS 205, SLH-DSA-SHA2-128s):
//!   n=16, h=63, d=7, h'=9, a=12, k=14, lg_w=4, w=16, len1=32, len2=3, len=35, m(digest)=30.

use alloc::vec::Vec;

pub const N: usize = 16;
pub const W: u32 = 16;
pub const LEN1: usize = 32;
pub const LEN2: usize = 3;
pub const LEN: usize = 35; // LEN1 + LEN2
pub const D: usize = 7;
pub const HP: usize = 9; // h/d
pub const A: usize = 12; // FORS tree height
pub const K: usize = 14; // FORS trees
pub const M_DIGEST: usize = 30;

// ADRS types
const WOTS_HASH: u32 = 0;
const WOTS_PK: u32 = 1;
const TREE: u32 = 2;
const FORS_TREE: u32 = 3;
const FORS_ROOTS: u32 = 4;

// Sizes
const FORS_SIG: usize = K * (A + 1) * N; // 14*13*16 = 2912
const XMSS_SIG: usize = (LEN + HP) * N; // (35+9)*16 = 704
const HT_SIG: usize = D * XMSS_SIG; // 7*704 = 4928
pub const SIG_LEN: usize = N + FORS_SIG + HT_SIG; // 16+2912+4928 = 7856
pub const PK_LEN: usize = 2 * N; // 32

/// 32-byte address; big-endian words. Compressed to 22 bytes for the SHA-2 tweakable hash.
#[derive(Clone)]
struct Adrs([u8; 32]);

impl Adrs {
    fn new() -> Self {
        Adrs([0u8; 32])
    }
    fn set_layer(&mut self, x: u32) {
        self.0[0..4].copy_from_slice(&x.to_be_bytes());
    }
    fn set_tree(&mut self, x: u64) {
        self.0[4..8].fill(0);
        self.0[8..16].copy_from_slice(&x.to_be_bytes());
    }
    /// Set type and clear the three type-specific words (bytes 20..32), per FIPS 205.
    fn set_type_clear(&mut self, t: u32) {
        self.0[16..20].copy_from_slice(&t.to_be_bytes());
        self.0[20..32].fill(0);
    }
    fn set_keypair(&mut self, x: u32) {
        self.0[20..24].copy_from_slice(&x.to_be_bytes());
    }
    fn keypair(&self) -> u32 {
        u32::from_be_bytes(self.0[20..24].try_into().unwrap())
    }
    fn set_chain(&mut self, x: u32) {
        self.0[24..28].copy_from_slice(&x.to_be_bytes());
    }
    fn set_hash(&mut self, x: u32) {
        self.0[28..32].copy_from_slice(&x.to_be_bytes());
    }
    fn set_tree_height(&mut self, x: u32) {
        self.0[24..28].copy_from_slice(&x.to_be_bytes());
    }
    fn set_tree_index(&mut self, x: u32) {
        self.0[28..32].copy_from_slice(&x.to_be_bytes());
    }
    /// ADRSc = ADRS[3] ‖ ADRS[8..16] ‖ ADRS[19] ‖ ADRS[20..32]  (22 bytes, SHA-2).
    fn compressed(&self) -> [u8; 22] {
        let mut c = [0u8; 22];
        c[0] = self.0[3];
        c[1..9].copy_from_slice(&self.0[8..16]);
        c[9] = self.0[19];
        c[10..22].copy_from_slice(&self.0[20..32]);
        c
    }
}

/// Tweakable hash T_l: Trunc_16( SHA256( PK.seed ‖ toByte(0,48) ‖ ADRSc ‖ M ) ). F, H, T_len all use it.
fn t_hash(pkseed: &[u8], adrsc: &[u8; 22], m: &[u8]) -> [u8; N] {
    let mut buf = Vec::with_capacity(N + 48 + 22 + m.len());
    buf.extend_from_slice(pkseed); // 16
    buf.extend_from_slice(&[0u8; 48]); // toByte(0, 64-n) = 48 zeros
    buf.extend_from_slice(adrsc); // 22
    buf.extend_from_slice(m);
    let d = crate::sha256(&buf);
    let mut o = [0u8; N];
    o.copy_from_slice(&d[..N]);
    o
}

fn f(pkseed: &[u8], adrs: &Adrs, m: &[u8; N]) -> [u8; N] {
    t_hash(pkseed, &adrs.compressed(), m)
}
fn h(pkseed: &[u8], adrs: &Adrs, m: &[u8; 2 * N]) -> [u8; N] {
    t_hash(pkseed, &adrs.compressed(), m)
}

/// H_msg = MGF1-SHA256( R ‖ PK.seed ‖ SHA256(R ‖ PK.seed ‖ PK.root ‖ M), m=30 ).  (SHA-2, cat 1)
fn h_msg(r: &[u8], pkseed: &[u8], pkroot: &[u8], msg: &[u8]) -> [u8; M_DIGEST] {
    let mut inner = Vec::with_capacity(3 * N + msg.len());
    inner.extend_from_slice(r);
    inner.extend_from_slice(pkseed);
    inner.extend_from_slice(pkroot);
    inner.extend_from_slice(msg);
    let hi = crate::sha256(&inner); // 32

    // MGF1 seed = R ‖ PK.seed ‖ hi  (64 bytes); m=30 <= 32 so one counter block suffices.
    let mut seed = Vec::with_capacity(2 * N + 32 + 4);
    seed.extend_from_slice(r);
    seed.extend_from_slice(pkseed);
    seed.extend_from_slice(&hi);
    seed.extend_from_slice(&0u32.to_be_bytes()); // counter 0
    let d = crate::sha256(&seed);
    let mut o = [0u8; M_DIGEST];
    o.copy_from_slice(&d[..M_DIGEST]);
    o
}

/// base_w with w=16 (4-bit digits), MSB nibble first.
fn base_w(x: &[u8], out: &mut [u8]) {
    let mut inb = 0usize;
    let mut total = 0u8;
    let mut bits = 0u32;
    for o in out.iter_mut() {
        if bits == 0 {
            total = x[inb];
            inb += 1;
            bits = 8;
        }
        bits -= 4;
        *o = (total >> bits) & 0x0f;
    }
}

/// 35 WOTS message digits (32 from M, 3 checksum).
fn wots_digits(m: &[u8; N]) -> [u8; LEN] {
    let mut digits = [0u8; LEN];
    base_w(m, &mut digits[..LEN1]);
    let mut csum: u32 = 0;
    for &d in &digits[..LEN1] {
        csum += (W - 1) - d as u32;
    }
    csum <<= 4; // (8 - (len2*lg_w) % 8) % 8 = (8 - 12%8) % 8 = 4
    let csum_bytes = (csum as u16).to_be_bytes(); // ceil(len2*lg_w/8) = 2 bytes
    base_w(&csum_bytes, &mut digits[LEN1..LEN]);
    digits
}

fn chain(mut t: [u8; N], start: u32, steps: u32, pkseed: &[u8], adrs: &mut Adrs) -> [u8; N] {
    for j in start..start + steps {
        adrs.set_hash(j);
        t = f(pkseed, adrs, &t);
    }
    t
}

/// WOTS+ public key from a signature, compressed to one n-byte leaf (WOTS_PK tweakable hash).
fn wots_pk_from_sig(sig: &[u8], m: &[u8; N], pkseed: &[u8], adrs: &mut Adrs) -> [u8; N] {
    let digits = wots_digits(m);
    let mut tmp = Vec::with_capacity(LEN * N);
    for i in 0..LEN {
        adrs.set_chain(i as u32);
        let mut si = [0u8; N];
        si.copy_from_slice(&sig[i * N..i * N + N]);
        let v = chain(si, digits[i] as u32, (W - 1) - digits[i] as u32, pkseed, adrs);
        tmp.extend_from_slice(&v);
    }
    let kp = adrs.keypair();
    let mut pkadrs = adrs.clone();
    pkadrs.set_type_clear(WOTS_PK);
    pkadrs.set_keypair(kp);
    t_hash(pkseed, &pkadrs.compressed(), &tmp)
}

/// XMSS public key (root) from a WOTS sig + auth path, for leaf `idx`.
fn xmss_pk_from_sig(idx: u32, sig: &[u8], m: &[u8; N], pkseed: &[u8], adrs: &mut Adrs) -> [u8; N] {
    adrs.set_type_clear(WOTS_HASH);
    adrs.set_keypair(idx);
    let wots_sig = &sig[0..LEN * N];
    let auth = &sig[LEN * N..XMSS_SIG];
    let mut node = wots_pk_from_sig(wots_sig, m, pkseed, adrs);

    adrs.set_type_clear(TREE);
    adrs.set_tree_index(idx);
    for kk in 0..HP {
        adrs.set_tree_height((kk + 1) as u32);
        adrs.set_tree_index(idx >> (kk + 1));
        let ak = &auth[kk * N..kk * N + N];
        let mut mm = [0u8; 2 * N];
        if (idx >> kk) & 1 == 0 {
            mm[..N].copy_from_slice(&node);
            mm[N..].copy_from_slice(ak);
        } else {
            mm[..N].copy_from_slice(ak);
            mm[N..].copy_from_slice(&node);
        }
        node = h(pkseed, adrs, &mm);
    }
    node
}

/// FORS public key from a signature.
fn fors_pk_from_sig(sig: &[u8], indices: &[u16; K], pkseed: &[u8], adrs: &mut Adrs) -> [u8; N] {
    let mut roots = Vec::with_capacity(K * N);
    let seg = (A + 1) * N; // per-tree segment: sk + a auth nodes
    for i in 0..K {
        let base = i * seg;
        let sk = &sig[base..base + N];
        let auth = &sig[base + N..base + seg];
        let idx_i = indices[i] as u32;
        let mut ti = (i as u32) * (1 << A) + idx_i;
        adrs.set_tree_height(0);
        adrs.set_tree_index(ti);
        let mut sk16 = [0u8; N];
        sk16.copy_from_slice(sk);
        let mut node = f(pkseed, adrs, &sk16);
        for j in 0..A {
            adrs.set_tree_height((j + 1) as u32);
            let parent = ti >> 1;
            adrs.set_tree_index(parent);
            let aj = &auth[j * N..j * N + N];
            let mut mm = [0u8; 2 * N];
            if ti & 1 == 0 {
                mm[..N].copy_from_slice(&node);
                mm[N..].copy_from_slice(aj);
            } else {
                mm[..N].copy_from_slice(aj);
                mm[N..].copy_from_slice(&node);
            }
            node = h(pkseed, adrs, &mm);
            ti = parent;
        }
        roots.extend_from_slice(&node);
    }
    let kp = adrs.keypair();
    let mut radrs = adrs.clone();
    radrs.set_type_clear(FORS_ROOTS);
    radrs.set_keypair(kp);
    t_hash(pkseed, &radrs.compressed(), &roots)
}

fn to_int(b: &[u8]) -> u64 {
    let mut v = 0u64;
    for &x in b {
        v = (v << 8) | x as u64;
    }
    v
}

/// Extract K values of A bits each from `md`, MSB first.
fn fors_indices(md: &[u8]) -> [u16; K] {
    let mut out = [0u16; K];
    let mut bitpos = 0usize;
    for o in out.iter_mut() {
        let mut v = 0u16;
        for _ in 0..A {
            let byte = md[bitpos / 8];
            let bit = (byte >> (7 - (bitpos % 8))) & 1;
            v = (v << 1) | bit as u16;
            bitpos += 1;
        }
        *o = v;
    }
    out
}

/// SLH-DSA verify. `pk` = 32 bytes (PK.seed ‖ PK.root), `sig` = 7856 bytes.
pub fn verify(pk: &[u8], msg: &[u8], sig: &[u8]) -> bool {
    if pk.len() != PK_LEN || sig.len() != SIG_LEN {
        return false;
    }
    let pkseed = &pk[0..N];
    let pkroot = &pk[N..2 * N];
    let r = &sig[0..N];
    let sig_fors = &sig[N..N + FORS_SIG];
    let sig_ht = &sig[N + FORS_SIG..N + FORS_SIG + HT_SIG];

    // FIPS 205 external slh_verify (Alg. 24): the message actually hashed is
    // M' = toByte(0,1) ‖ toByte(|ctx|,1) ‖ ctx ‖ M. Pure (non-prehash) variant, empty context ⇒ 0x00 0x00 ‖ M.
    let mut mprime = Vec::with_capacity(2 + msg.len());
    mprime.push(0u8); // domain separator: 0 = pure
    mprime.push(0u8); // |ctx| = 0
    mprime.extend_from_slice(msg);

    let digest = h_msg(r, pkseed, pkroot, &mprime);
    let md = &digest[0..(K * A).div_ceil(8)]; // 21 bytes
    let idx_tree = to_int(&digest[21..28]) & ((1u64 << 54) - 1); // h - h/d = 63 - 9 = 54 bits
    let idx_leaf = (to_int(&digest[28..30]) & ((1u64 << HP) - 1)) as u32;

    let indices = fors_indices(md);

    let mut adrs = Adrs::new();
    adrs.set_layer(0);
    adrs.set_tree(idx_tree);
    adrs.set_type_clear(FORS_TREE);
    adrs.set_keypair(idx_leaf);
    let pk_fors = fors_pk_from_sig(sig_fors, &indices, pkseed, &mut adrs);

    // Hypertree
    let mut a0 = Adrs::new();
    a0.set_layer(0);
    a0.set_tree(idx_tree);
    let mut node = xmss_pk_from_sig(idx_leaf, &sig_ht[0..XMSS_SIG], &pk_fors, pkseed, &mut a0);
    let mut it = idx_tree;
    for layer in 1..D {
        let leaf = (it & ((1 << HP) - 1)) as u32;
        it >>= HP;
        let off = layer * XMSS_SIG;
        let mut al = Adrs::new();
        al.set_layer(layer as u32);
        al.set_tree(it);
        node = xmss_pk_from_sig(leaf, &sig_ht[off..off + XMSS_SIG], &node, pkseed, &mut al);
    }
    node.as_slice() == pkroot
}
