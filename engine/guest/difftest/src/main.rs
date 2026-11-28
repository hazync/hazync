//! Differential test of the engine's direct signature path against UNMODIFIED libsecp256k1 v0.5.1 (review round 4,
//! plan item 8). Each case runs through two libraries linked into this binary:
//!   ENGINE   = libsecp v0.5.1 + secp-0201 + secp-0202 (the guest's libsecp), whose hooks call the SHIPPED
//!              batch_ecdsa_ovm.rs (+ msm_ovm.rs) and edits.py's hz_fe_sqrt, compiled natively (build.rs);
//!   PRISTINE = libsecp v0.5.1 as tagged, no patches.
//! No hints are installed, so every hook call takes the DIRECT path (u1·G + u2·Q, then accept_r): 1 / 2 decide, 0 falls
//! back to libsecp's own code. The verdicts (key parse, signature parse, verify, normalise + verify, tweak check) must
//! be equal. Controls: the same corpus through copies of batch_ecdsa_ovm.rs with one deliberate break in accept_r
//! must show mismatches. Usage: hazync-difftest [--scale K] [--seed S] [--no-controls]
#![allow(dead_code, static_mut_refs, clippy::all)]
extern crate alloc;
use core::ffi::c_void;
use core::sync::atomic::{AtomicI32, AtomicU64, AtomicUsize, Ordering::Relaxed};
use std::collections::BTreeMap;

mod shipped { include!(concat!(env!("OUT_DIR"), "/batch_shipped.rs")); }
mod ctl_ecdsa_no_r_plus_n { include!(concat!(env!("OUT_DIR"), "/ctl_ecdsa_no_r_plus_n.rs")); }
mod ctl_bip340_no_parity { include!(concat!(env!("OUT_DIR"), "/ctl_bip340_no_parity.rs")); }
mod ctl_bip341_no_parity { include!(concat!(env!("OUT_DIR"), "/ctl_bip341_no_parity.rs")); }
mod sqrt { include!(concat!(env!("OUT_DIR"), "/hz_fe_sqrt.rs")); }
mod ffi { include!(concat!(env!("OUT_DIR"), "/ffi.rs")); }

use rc_k256::elliptic_curve::{
    bigint::U256, ops::Reduce, point::{AffineCoordinates, DecompressPoint}, sec1::ToEncodedPoint, subtle::Choice, Field, group::Group,
};
use rc_k256::{AffinePoint as RA, FieldBytes, ProjectivePoint as RP, Scalar as RS};
use realsha2::Digest;

// ---------------- the hooks the ENGINE library calls ----------------
static MODE: AtomicUsize = AtomicUsize::new(0); // 0 shipped, 1.. controls
static LAST: AtomicI32 = AtomicI32::new(-1); // the last batch hook answer (-1: not called)
static SQRT_CALLS: AtomicU64 = AtomicU64::new(0);

#[no_mangle]
pub unsafe extern "C" fn hazync_batch_defer(kind: i32, u1: *const u32, u2: *const u32, qx: *const u32, qy: *const u32, r: *const u32) -> i32 {
    let v = match MODE.load(Relaxed) {
        0 => shipped::hazync_batch_defer(kind, u1, u2, qx, qy, r),
        1 => ctl_ecdsa_no_r_plus_n::hazync_batch_defer(kind, u1, u2, qx, qy, r),
        2 => ctl_bip340_no_parity::hazync_batch_defer(kind, u1, u2, qx, qy, r),
        _ => ctl_bip341_no_parity::hazync_batch_defer(kind, u1, u2, qx, qy, r),
    };
    LAST.store(v, Relaxed);
    v
}
#[no_mangle]
pub unsafe extern "C" fn hz_fe_sqrt(a_be: *const u8, out_be: *mut u8) -> i32 {
    SQRT_CALLS.fetch_add(1, Relaxed);
    sqrt::hz_fe_sqrt(a_be, out_be)
}
/// Stand-in for OpenVM's hinted Sqrt (no host implementation): y = a^((p+1)/4) on OpenVM's Fq, Some(y) iff y^2 == a.
/// libsecp then fixes y's parity itself (group_impl.h), so which root is returned does not matter.
pub fn host_sqrt(a: &k256::Secp256k1Coord) -> Option<k256::Secp256k1Coord> {
    use openvm_algebra_guest::IntMod;
    let e = unhex("3fffffffffffffffffffffffffffffffffffffffffffffffffffffffbfffff0c");
    let mut y = k256::Secp256k1Coord::ONE;
    for byte in e { for k in (0..8).rev() { y = &y * &y; if (byte >> k) & 1 == 1 { y = &y * a; } } }
    if &(&y * &y) == a { Some(y) } else { None }
}
/// Stand-in for OpenVM's SHA-256 extension (secp-0202): one FIPS 180-4 compression, state = 8 native u32 words.
#[no_mangle]
pub unsafe extern "C" fn zkvm_sha256_impl(state: *const u8, input: *const u8, output: *mut u8) {
    let mut s = [0u32; 8];
    for k in 0..8 { s[k] = u32::from_ne_bytes(core::slice::from_raw_parts(state.add(4 * k), 4).try_into().unwrap()); }
    let blk = realsha2::digest::generic_array::GenericArray::clone_from_slice(core::slice::from_raw_parts(input, 64));
    realsha2::compress256(&mut s, &[blk]);
    for k in 0..8 { core::ptr::copy_nonoverlapping(s[k].to_ne_bytes().as_ptr(), output.add(4 * k), 4); }
}

// ---------------- 256-bit big-endian helpers ----------------
type B32 = [u8; 32];
fn hx(b: &[u8]) -> String { b.iter().map(|x| format!("{x:02x}")).collect() }
fn unhex(s: &str) -> B32 { let mut o = [0u8; 32]; for k in 0..32 { o[k] = u8::from_str_radix(&s[2 * k..2 * k + 2], 16).unwrap(); } o }
fn n() -> B32 { unhex("fffffffffffffffffffffffffffffffebaaedce6af48a03bbfd25e8cd0364141") }
fn p() -> B32 { unhex("fffffffffffffffffffffffffffffffffffffffffffffffffffffffefffffc2f") }
fn add(a: &B32, b: &B32) -> (B32, bool) {
    let mut o = [0u8; 32]; let mut c = 0u16;
    for k in (0..32).rev() { let t = a[k] as u16 + b[k] as u16 + c; o[k] = t as u8; c = t >> 8; }
    (o, c != 0)
}
fn sub(a: &B32, b: &B32) -> B32 {
    let mut o = [0u8; 32]; let mut br = 0i16;
    for k in (0..32).rev() { let mut t = a[k] as i16 - b[k] as i16 - br; br = 0; if t < 0 { t += 256; br = 1; } o[k] = t as u8; }
    o
}
fn small(v: u64) -> B32 { let mut o = [0u8; 32]; o[24..].copy_from_slice(&v.to_be_bytes()); o }

// ---------------- RustCrypto helpers (corpus construction only) ----------------
fn sc(b: &B32) -> RS { <RS as Reduce<U256>>::reduce_bytes(&FieldBytes::from(*b)) }
fn sb(s: &RS) -> B32 { s.to_bytes().into() }
fn lift(x: &B32, odd: bool) -> Option<RA> { Option::from(RA::decompress(&FieldBytes::from(*x), Choice::from(odd as u8))) }
fn ax(a: &RA) -> B32 { a.x().into() }
fn aodd(a: &RA) -> bool { bool::from(a.y_is_odd()) }
fn ser33(a: &RA) -> Vec<u8> { a.to_encoded_point(true).as_bytes().to_vec() }
fn ser65(a: &RA) -> Vec<u8> { a.to_encoded_point(false).as_bytes().to_vec() }
fn g() -> RP { RP::GENERATOR }
fn aid(a: &RA) -> bool { bool::from(RP::from(*a).is_identity()) }
fn tagged(tag: &str, parts: &[&[u8]]) -> B32 {
    let t = realsha2::Sha256::digest(tag.as_bytes());
    let mut h = realsha2::Sha256::new(); h.update(t); h.update(t);
    for x in parts { h.update(x); }
    h.finalize().into()
}

struct Rng(u64);
impl Rng {
    fn next(&mut self) -> u64 { self.0 ^= self.0 << 13; self.0 ^= self.0 >> 7; self.0 ^= self.0 << 17; self.0.wrapping_mul(0x2545F4914F6CDD1D) }
    fn b32(&mut self) -> B32 { let mut o = [0u8; 32]; for k in 0..4 { o[8 * k..8 * k + 8].copy_from_slice(&self.next().to_le_bytes()); } o }
    fn scalar(&mut self) -> RS { loop { let s = sc(&self.b32()); if !bool::from(s.is_zero()) { return s; } } }
    fn below(&mut self, m: u64) -> u64 { self.next() % m }
    fn point(&mut self) -> RA { loop { if let Some(a) = lift(&self.b32(), self.next() & 1 == 1) { return a; } } }
}

// ---------------- the corpus ----------------
#[derive(Clone)]
enum Case {
    Ecdsa { sig: [u8; 64], msg: B32, pk: Vec<u8> },
    Schnorr { sig: [u8; 64], msg: B32, xpk: B32 },
    Tweak { q: B32, parity: i32, xpk: B32, t: B32 },
}
#[derive(Clone)]
struct Item { cat: &'static str, case: Case, want: Option<bool> } // want: the verdict the construction intends

fn fmt_case(c: &Case) -> String {
    match c {
        Case::Ecdsa { sig, msg, pk } => format!("ECDSA sig64={} msg32={} pubkey={}", hx(sig), hx(msg), hx(pk)),
        Case::Schnorr { sig, msg, xpk } => format!("BIP340 sig64={} msg32={} xonly={}", hx(sig), hx(msg), hx(xpk)),
        Case::Tweak { q, parity, xpk, t } => format!("BIP341 tweaked32={} parity={} internal32={} tweak32={}", hx(q), parity, hx(xpk), hx(t)),
    }
}

/// ECDSA with any key Q (dlog unknown): random u1, u2; R = u1·G + u2·Q; r = x(R) mod n; s = r/u2; e = u1·s.
fn ecdsa_from_u(q: &RA, u1: &RS, u2: &RS) -> Option<([u8; 64], B32)> {
    let rp = (g() * u1 + RP::from(*q) * u2).to_affine();
    if aid(&rp) { return None; }
    let r = sc(&ax(&rp));
    if bool::from(r.is_zero()) { return None; }
    let s = r * Option::<RS>::from(u2.invert())?;
    let e = *u1 * s;
    let mut sig = [0u8; 64]; sig[..32].copy_from_slice(&sb(&r)); sig[32..].copy_from_slice(&sb(&s));
    Some((sig, sb(&e)))
}
/// ECDSA with a CHOSEN R (any x, r = x(R) mod n): Q = r^-1 (s·R − e·G) for random s, e.
fn ecdsa_from_r(rpt: &RA, r: &RS, s: &RS, e: &RS) -> Option<(Vec<u8>, [u8; 64])> {
    let q = ((RP::from(*rpt) * s - g() * e) * Option::<RS>::from(r.invert())?).to_affine();
    if aid(&q) { return None; }
    let mut sig = [0u8; 64]; sig[..32].copy_from_slice(&sb(r)); sig[32..].copy_from_slice(&sb(s));
    Some((ser33(&q), sig))
}
/// BIP340 by hand: d (any non-zero), nonce k; `odd_r` keeps an odd-y R (an invalid signature).
fn bip340(d: &RS, k: &RS, msg: &B32, odd_r: bool) -> ([u8; 64], B32) {
    let pa = (g() * d).to_affine();
    let d = if aodd(&pa) { -*d } else { *d };
    let px = ax(&pa);
    let ra = (g() * k).to_affine();
    let k = if aodd(&ra) && !odd_r { -*k } else { *k };
    let rx = ax(&ra);
    let e = sc(&tagged("BIP0340/challenge", &[&rx, &px, msg]));
    let s = k + e * d;
    let mut sig = [0u8; 64]; sig[..32].copy_from_slice(&rx); sig[32..].copy_from_slice(&sb(&s));
    (sig, px)
}

fn small_large_x(rng: &mut Rng) -> Vec<RA> {
    // the smallest x >= 1 and the largest x < p on the curve, both parities
    let mut v = Vec::new();
    let mut k = 1u64; let mut found = 0;
    while found < 12 { if let Some(a) = lift(&small(k), false) { v.push(a); v.push(-a); found += 1; } k += 1; }
    let pm = p(); let mut k = 1u64; found = 0;
    while found < 12 { if let Some(a) = lift(&sub(&pm, &small(k)), false) { v.push(a); v.push(-a); found += 1; } k += 1; }
    let _ = rng;
    v
}

fn corpus(seed: u64, scale: usize, pr: &ffi::Lib, pctx: *const c_void) -> Vec<Item> {
    let mut rng = Rng(seed | 1);
    let mut v: Vec<Item> = Vec::new();
    let nn = n(); let pp = p();
    let ext = small_large_x(&mut rng);
    let push = |v: &mut Vec<Item>, cat: &'static str, case: Case, want: Option<bool>| v.push(Item { cat, case, want });

    // ======== ECDSA ========
    // real signatures from pristine libsecp (RFC6979 nonces), compressed and uncompressed keys
    for i in 0..10 * scale {
        let sk = rng.b32(); let msg = rng.b32();
        let mut pk = [0u8; 64]; let mut sig = [0u8; 64]; let mut c64 = [0u8; 64];
        unsafe {
            if (pr.ec_pubkey_create)(pctx, pk.as_mut_ptr(), sk.as_ptr()) != 1 { continue; }
            assert_eq!((pr.ecdsa_sign)(pctx, sig.as_mut_ptr(), msg.as_ptr(), sk.as_ptr(), core::ptr::null(), core::ptr::null()), 1);
            (pr.ecdsa_signature_serialize_compact)(pctx, c64.as_mut_ptr(), sig.as_ptr());
        }
        let mut out = [0u8; 65]; let mut len = if i % 4 == 0 { 65 } else { 33 };
        unsafe { (pr.ec_pubkey_serialize)(pctx, out.as_mut_ptr(), &mut len, pk.as_ptr(), if len == 65 { 2 } else { 258 }); }
        let pkb = out[..len].to_vec();
        push(&mut v, "ecdsa.valid.libsecp_signed", Case::Ecdsa { sig: c64, msg, pk: pkb.clone() }, Some(true));
        // random invalid: one bit flipped in r, s, msg, or the key's x; a random s; a random msg
        let mut f = c64; let bit = rng.below(512) as usize; f[bit / 8] ^= 1 << (bit % 8);
        push(&mut v, "ecdsa.invalid.sig_bitflip", Case::Ecdsa { sig: f, msg, pk: pkb.clone() }, None);
        let mut m2 = msg; let bit = rng.below(256) as usize; m2[bit / 8] ^= 1 << (bit % 8);
        push(&mut v, "ecdsa.invalid.msg_bitflip", Case::Ecdsa { sig: c64, msg: m2, pk: pkb.clone() }, Some(false));
        let mut k2 = pkb.clone(); let bit = 8 + rng.below(256) as usize; k2[bit / 8] ^= 1 << (bit % 8);
        push(&mut v, "ecdsa.invalid.key_bitflip", Case::Ecdsa { sig: c64, msg, pk: k2 }, None);
        // high s (consensus-valid after normalising): raw verify refuses, normalise + verify accepts
        let mut h = c64; let s = sc(&c64[32..].try_into().unwrap()); h[32..].copy_from_slice(&sb(&-s));
        push(&mut v, "ecdsa.valid.high_s", Case::Ecdsa { sig: h, msg, pk: pkb }, Some(true));
    }
    // random u1, u2 with random keys (no dlog), plus msg = e + n (e reduced by libsecp)
    for _ in 0..4 * scale {
        let q = rng.point(); let (u1, u2) = (rng.scalar(), rng.scalar());
        if let Some((sig, e)) = ecdsa_from_u(&q, &u1, &u2) {
            push(&mut v, "ecdsa.valid.random_u", Case::Ecdsa { sig, msg: e, pk: ser33(&q) }, Some(true));
            let (e2, c) = add(&e, &nn);
            if !c { push(&mut v, "ecdsa.valid.msg_ge_n", Case::Ecdsa { sig, msg: e2, pk: ser33(&q) }, Some(true)); }
            let mut bad = sig; bad[63] ^= 1;
            push(&mut v, "ecdsa.invalid.random_u_s_off", Case::Ecdsa { sig: bad, msg: e, pk: ser65(&q) }, Some(false));
        }
    }
    // x(R) >= n, r = x(R) - n (r + n < p): VALID; r = x(R) - n + 1: invalid; same with R's y negated (ECDSA ignores y)
    for i in 0..3 * scale {
        let off = { let mut b = [0u8; 32]; let w = rng.b32(); b[16..].copy_from_slice(&w[16..]); b }; // < 2^128 < p - n
        let x = add(&nn, &off).0;
        let Some(rpt) = lift(&x, i % 2 == 1) else { continue; };
        let r = sc(&sub(&x, &nn)); if bool::from(r.is_zero()) { continue; }
        let (s, e) = (rng.scalar(), rng.scalar());
        if let Some((q, sig)) = ecdsa_from_r(&rpt, &r, &s, &e) {
            push(&mut v, "ecdsa.valid.xR_ge_n_r_plus_n", Case::Ecdsa { sig, msg: sb(&e), pk: q.clone() }, Some(true));
            let mut bad = sig; bad[..32].copy_from_slice(&sb(&(r + RS::ONE)));
            push(&mut v, "ecdsa.invalid.xR_ge_n_r_plus_n_plus_1", Case::Ecdsa { sig: bad, msg: sb(&e), pk: q }, Some(false));
        }
    }
    // small x(R) (r < p - n, so libsecp also tries r + n, which is not R's x): VALID
    for _ in 0..scale {
        let x = { let mut b = [0u8; 32]; let w = rng.b32(); b[17..].copy_from_slice(&w[17..]); b };
        let Some(rpt) = lift(&x, rng.next() & 1 == 1) else { continue; };
        let r = sc(&x); if bool::from(r.is_zero()) { continue; }
        let (s, e) = (rng.scalar(), rng.scalar());
        if let Some((q, sig)) = ecdsa_from_r(&rpt, &r, &s, &e) {
            push(&mut v, "ecdsa.valid.small_xR", Case::Ecdsa { sig, msg: sb(&e), pk: q }, Some(true));
        }
    }
    // R at infinity: Q = −(e/r)·G, so (e/s)·G + (r/s)·Q = O for any s: invalid
    for _ in 0..scale {
        let (r, e, s) = (rng.scalar(), rng.scalar(), rng.scalar());
        let q = (g() * (-(e * r.invert().unwrap()))).to_affine();
        let mut sig = [0u8; 64]; sig[..32].copy_from_slice(&sb(&r)); sig[32..].copy_from_slice(&sb(&s));
        push(&mut v, "ecdsa.invalid.R_infinity", Case::Ecdsa { sig, msg: sb(&e), pk: ser33(&q) }, Some(false));
    }
    // u1·G == u2·Q (the sum is a doubling): Q = k·G, u1 = u2·k: VALID
    for _ in 0..scale {
        let (k, u2) = (rng.scalar(), rng.scalar()); let q = (g() * k).to_affine();
        if let Some((sig, e)) = ecdsa_from_u(&q, &(u2 * k), &u2) {
            push(&mut v, "ecdsa.valid.doubling", Case::Ecdsa { sig, msg: e, pk: ser33(&q) }, Some(true));
        }
    }
    // e = 0 mod n (msg = 0 and msg = n): u1 = 0, R = u2·Q: VALID
    for i in 0..scale {
        let q = rng.point(); let u2 = rng.scalar();
        if let Some((sig, e)) = ecdsa_from_u(&q, &RS::ZERO, &u2) {
            assert_eq!(e, [0u8; 32]);
            push(&mut v, "ecdsa.valid.e_zero", Case::Ecdsa { sig, msg: if i % 2 == 0 { e } else { nn }, pk: ser33(&q) }, Some(true));
        }
    }
    // keys at the smallest / largest x on the curve: valid (random u) and random invalid; compressed, uncompressed, hybrid
    for (j, q) in ext.iter().enumerate() {
        for k in 0..(scale / 8).max(4) {
            let (u1, u2) = (rng.scalar(), rng.scalar());
            if let Some((sig, e)) = ecdsa_from_u(q, &u1, &u2) {
                let mut pk = if k % 2 == 0 { ser33(q) } else { ser65(q) };
                if k % 4 == 3 { pk[0] = if aodd(q) { 7 } else { 6 }; }
                push(&mut v, "ecdsa.valid.key_small_large_x", Case::Ecdsa { sig, msg: e, pk: pk.clone() }, Some(true));
                let mut rs = [0u8; 64]; rs[..32].copy_from_slice(&rng.b32()); rs[32..].copy_from_slice(&rng.b32());
                push(&mut v, "ecdsa.invalid.key_small_large_x_random_sig", Case::Ecdsa { sig: rs, msg: e, pk }, None);
            }
        }
        let _ = j;
    }
    // r, s edge values on otherwise valid signatures
    {
        let mut half = [0u8; 32]; let mut c = 0u16; for k in 0..32 { let t = (c << 8) | nn[k] as u16; half[k] = (t / 2) as u8; c = t % 2; }
        let edges: Vec<(&str, B32)> = vec![("0", [0u8; 32]), ("1", small(1)), ("n-1", sub(&nn, &small(1))), ("n", nn), ("n+1", add(&nn, &small(1)).0),
            ("n/2", half), ("n/2+1", add(&half, &small(1)).0), ("p-1", sub(&pp, &small(1))), ("p", pp), ("2^256-1", [0xff; 32])];
        for _ in 0..(scale / 4).max(4) {
            let q = rng.point(); let (u1, u2) = (rng.scalar(), rng.scalar());
            let Some((sig, e)) = ecdsa_from_u(&q, &u1, &u2) else { continue; };
            for (_, x) in &edges {
                let mut a = sig; a[..32].copy_from_slice(x);
                push(&mut v, "ecdsa.edge.r", Case::Ecdsa { sig: a, msg: e, pk: ser33(&q) }, None);
                let mut b = sig; b[32..].copy_from_slice(x);
                push(&mut v, "ecdsa.edge.s", Case::Ecdsa { sig: b, msg: e, pk: ser33(&q) }, None);
            }
            for m in [[0u8; 32], nn, [0xff; 32], small(1)] {
                push(&mut v, "ecdsa.edge.msg", Case::Ecdsa { sig, msg: m, pk: ser33(&q) }, None);
            }
        }
    }
    // random bytes everywhere (keys: a random 0x02/0x03/0x04 prefix + random bytes, mostly unparsable)
    for _ in 0..scale {
        let mut sig = [0u8; 64]; sig[..32].copy_from_slice(&rng.b32()); sig[32..].copy_from_slice(&rng.b32());
        let x = rng.b32();
        let mut pk = vec![2 + (rng.below(2) as u8)]; pk.extend_from_slice(&x);
        push(&mut v, "ecdsa.random.bytes", Case::Ecdsa { sig, msg: rng.b32(), pk }, None);
        let mut pk = vec![4u8]; pk.extend_from_slice(&rng.b32()); pk.extend_from_slice(&rng.b32());
        push(&mut v, "ecdsa.random.bytes_uncompressed", Case::Ecdsa { sig, msg: rng.b32(), pk }, None);
    }

    // ======== BIP340 ========
    for _ in 0..6 * scale {
        let sk = rng.b32(); let msg = rng.b32(); let aux = rng.b32();
        let mut kp = [0u8; 96]; let mut xpk = [0u8; 64]; let mut x32 = [0u8; 32]; let mut sig = [0u8; 64]; let mut par = 0i32;
        unsafe {
            if (pr.keypair_create)(pctx, kp.as_mut_ptr(), sk.as_ptr()) != 1 { continue; }
            (pr.keypair_xonly_pub)(pctx, xpk.as_mut_ptr(), &mut par, kp.as_ptr());
            (pr.xonly_pubkey_serialize)(pctx, x32.as_mut_ptr(), xpk.as_ptr());
            assert_eq!((pr.schnorrsig_sign32)(pctx, sig.as_mut_ptr(), msg.as_ptr(), kp.as_ptr(), aux.as_ptr()), 1);
        }
        push(&mut v, "bip340.valid.libsecp_signed", Case::Schnorr { sig, msg, xpk: x32 }, Some(true));
        let mut f = sig; let bit = rng.below(512) as usize; f[bit / 8] ^= 1 << (bit % 8);
        push(&mut v, "bip340.invalid.sig_bitflip", Case::Schnorr { sig: f, msg, xpk: x32 }, Some(false));
        let mut m2 = msg; m2[rng.below(32) as usize] ^= 1 << rng.below(8);
        push(&mut v, "bip340.invalid.msg_bitflip", Case::Schnorr { sig, msg: m2, xpk: x32 }, Some(false));
        let mut k2 = x32; k2[rng.below(32) as usize] ^= 1 << rng.below(8);
        push(&mut v, "bip340.invalid.key_bitflip", Case::Schnorr { sig, msg, xpk: k2 }, None);
    }
    // by hand: even-y R (VALID), odd-y R kept (invalid: libsecp needs even y), R at infinity (s = e·d, any r, incl. r = 0)
    for i in 0..3 * scale {
        let (d, k, msg) = (rng.scalar(), rng.scalar(), rng.b32());
        let (sig, px) = bip340(&d, &k, &msg, false);
        push(&mut v, "bip340.valid.handmade", Case::Schnorr { sig, msg, xpk: px }, Some(true));
        // force an odd-y R: use k or -k so that k·G has odd y, keep it
        let ra = (g() * k).to_affine(); let k_odd = if aodd(&ra) { k } else { -k };
        let (sig, px) = bip340(&d, &k_odd, &msg, true);
        push(&mut v, "bip340.invalid.R_odd_y", Case::Schnorr { sig, msg, xpk: px }, Some(false));
        let pa = (g() * d).to_affine(); let dd = if aodd(&pa) { -d } else { d }; let px = ax(&pa);
        let r: B32 = if i % 4 == 0 { [0u8; 32] } else { rng.b32() };
        let e = sc(&tagged("BIP0340/challenge", &[&r, &px, &msg]));
        let mut sig = [0u8; 64]; sig[..32].copy_from_slice(&r); sig[32..].copy_from_slice(&sb(&(e * dd)));
        push(&mut v, if i % 4 == 0 { "bip340.invalid.R_infinity_r0" } else { "bip340.invalid.R_infinity" }, Case::Schnorr { sig, msg, xpk: px }, Some(false));
    }
    // r / s edge values on valid signatures
    {
        let edges: Vec<B32> = vec![[0u8; 32], small(1), sub(&nn, &small(1)), nn, add(&nn, &small(1)).0, sub(&pp, &small(1)), pp, add(&pp, &small(1)).0, [0xff; 32]];
        for _ in 0..(scale / 4).max(4) {
            let (d, k, msg) = (rng.scalar(), rng.scalar(), rng.b32());
            let (sig, px) = bip340(&d, &k, &msg, false);
            for x in &edges {
                let mut a = sig; a[..32].copy_from_slice(x);
                push(&mut v, "bip340.edge.r", Case::Schnorr { sig: a, msg, xpk: px }, None);
                let mut b = sig; b[32..].copy_from_slice(x);
                push(&mut v, "bip340.edge.s", Case::Schnorr { sig: b, msg, xpk: px }, None);
                push(&mut v, "bip340.edge.key", Case::Schnorr { sig, msg, xpk: *x }, None);
            }
        }
    }
    // keys at the smallest / largest x (no dlog: random and "r = x of a real point" signatures, all invalid)
    for q in ext.iter().filter(|q| !aodd(q)) {
        for _ in 0..(scale / 8).max(4) {
            let mut sig = [0u8; 64]; sig[..32].copy_from_slice(&ax(&rng.point())); sig[32..].copy_from_slice(&sb(&rng.scalar()));
            push(&mut v, "bip340.invalid.key_small_large_x", Case::Schnorr { sig, msg: rng.b32(), xpk: ax(q) }, None);
        }
    }
    for _ in 0..scale {
        let mut sig = [0u8; 64]; sig[..32].copy_from_slice(&rng.b32()); sig[32..].copy_from_slice(&rng.b32());
        push(&mut v, "bip340.random.bytes", Case::Schnorr { sig, msg: rng.b32(), xpk: rng.b32() }, None);
        let mut sig2 = sig; sig2[..32].copy_from_slice(&ax(&rng.point()));
        push(&mut v, "bip340.random.real_key", Case::Schnorr { sig: sig2, msg: rng.b32(), xpk: ax(&rng.point()) }, None);
    }

    // keys whose x^3 + 7 is NOT a square (decompression must fail in both, through hz_fe_sqrt on the engine)
    for _ in 0..scale {
        let x = loop { let x = rng.b32(); if x < pp && lift(&x, false).is_none() { break x; } };
        let mut pk = vec![2 + (rng.below(2) as u8)]; pk.extend_from_slice(&x);
        let mut sig = [0u8; 64]; sig[..32].copy_from_slice(&ax(&rng.point())); sig[32..].copy_from_slice(&sb(&rng.scalar()));
        push(&mut v, "ecdsa.invalid.key_x_nonsquare", Case::Ecdsa { sig, msg: rng.b32(), pk }, Some(false));
        push(&mut v, "bip340.invalid.key_x_nonsquare", Case::Schnorr { sig, msg: rng.b32(), xpk: x }, Some(false));
        let q = ax(&rng.point());
        push(&mut v, "bip341.invalid.internal_x_nonsquare", Case::Tweak { q, parity: 0, xpk: x, t: sb(&rng.scalar()) }, Some(false));
    }

    // ======== BIP341 tweak check ========
    let tw = |v: &mut Vec<Item>, rng: &mut Rng, cat_ok: &'static str, pa: &RA, t: &B32| {
        // pa: the internal key (even y); Q = P + t·G
        let qa = (RP::from(*pa) + g() * sc(t)).to_affine();
        if aid(&qa) { return; }
        let (qx, par) = (ax(&qa), aodd(&qa) as i32);
        v.push(Item { cat: cat_ok, case: Case::Tweak { q: qx, parity: par, xpk: ax(pa), t: *t }, want: Some(true) });
        v.push(Item { cat: "bip341.invalid.wrong_parity", case: Case::Tweak { q: qx, parity: 1 - par, xpk: ax(pa), t: *t }, want: Some(false) });
        let odd = [2, -1, 255][rng.below(3) as usize];
        v.push(Item { cat: "bip341.invalid.parity_not_0_1", case: Case::Tweak { q: qx, parity: odd, xpk: ax(pa), t: *t }, want: Some(false) });
        let mut q2 = qx; q2[rng.below(32) as usize] ^= 1 << rng.below(8);
        v.push(Item { cat: "bip341.invalid.tweaked_bitflip", case: Case::Tweak { q: q2, parity: par, xpk: ax(pa), t: *t }, want: Some(false) });
        let (qp, c) = add(&qx, &p());
        if !c { v.push(Item { cat: "bip341.invalid.tweaked_x_plus_p", case: Case::Tweak { q: qp, parity: par, xpk: ax(pa), t: *t }, want: Some(false) }); }
        // the same point via -Q's parity is the "both ways" case: wrong_parity above; the tweak + n (overflow)
        let (tn, c) = add(t, &n());
        if !c { v.push(Item { cat: "bip341.invalid.tweak_plus_n", case: Case::Tweak { q: qx, parity: par, xpk: ax(pa), t: tn }, want: Some(false) }); }
    };
    for i in 0..6 * scale {
        let d = rng.scalar(); let pa0 = (g() * d).to_affine(); let pa = if aodd(&pa0) { -pa0 } else { pa0 };
        let t = if i % 64 == 0 { [0u8; 32] } else if i % 64 == 1 { sub(&n(), &small(1)) } else if i % 64 == 2 { small(1) } else { sb(&rng.scalar()) };
        let cat = if i % 64 == 0 { "bip341.valid.tweak_zero" } else if i % 64 == 1 { "bip341.valid.tweak_n_minus_1" } else { "bip341.valid.random" };
        tw(&mut v, &mut rng, cat, &pa, &t);
        // Q = O: t = −d (for the even-y d)
        if i % 8 == 0 {
            let de = if aodd(&pa0) { -d } else { d };
            for q in [[0u8; 32], ax(&pa), ax(&g().to_affine())] {
                v.push(Item { cat: "bip341.invalid.Q_infinity", case: Case::Tweak { q, parity: (rng.next() & 1) as i32, xpk: ax(&pa), t: sb(&-de) }, want: Some(false) });
            }
        }
    }
    for q in ext.iter().filter(|q| !aodd(q)) {
        for _ in 0..(scale / 8).max(4) { let t = sb(&rng.scalar()); tw(&mut v, &mut rng, "bip341.valid.internal_small_large_x", q, &t); }
    }
    for _ in 0..scale {
        let (q, xpk, t) = (rng.b32(), rng.b32(), rng.b32());
        v.push(Item { cat: "bip341.random.bytes", case: Case::Tweak { q, parity: (rng.next() & 1) as i32, xpk, t }, want: None });
        let pa = rng.point(); let pa = if aodd(&pa) { -pa } else { pa };
        for t in [n(), add(&n(), &small(1)).0, [0xff; 32]] {
            v.push(Item { cat: "bip341.invalid.tweak_ge_n", case: Case::Tweak { q: ax(&pa), parity: 0, xpk: ax(&pa), t }, want: Some(false) });
        }
    }
    v
}

// ---------------- evaluation ----------------
/// One library's answers for a case: every API result in order (-9 = not called), and whether it accepted.
fn eval(l: &ffi::Lib, ctx: *const c_void, c: &Case) -> (Vec<i32>, bool) {
    unsafe {
        match c {
            Case::Ecdsa { sig, msg, pk } => {
                let mut pko = [0u8; 64]; let mut so = [0u8; 64]; let mut sn = [0u8; 64];
                let kp = (l.ec_pubkey_parse)(ctx, pko.as_mut_ptr(), pk.as_ptr(), pk.len());
                let sp = (l.ecdsa_signature_parse_compact)(ctx, so.as_mut_ptr(), sig.as_ptr());
                if kp != 1 { return (vec![kp, sp, -9, -9, -9], false); }
                let raw = (l.ecdsa_verify)(ctx, so.as_ptr(), msg.as_ptr(), pko.as_ptr());
                let norm = (l.ecdsa_signature_normalize)(ctx, sn.as_mut_ptr(), so.as_ptr());
                let nv = (l.ecdsa_verify)(ctx, sn.as_ptr(), msg.as_ptr(), pko.as_ptr());
                (vec![kp, sp, raw, norm, nv], sp == 1 && nv == 1)
            }
            Case::Schnorr { sig, msg, xpk } => {
                let mut xo = [0u8; 64];
                let kp = (l.xonly_pubkey_parse)(ctx, xo.as_mut_ptr(), xpk.as_ptr());
                if kp != 1 { return (vec![kp, -9], false); }
                let r = (l.schnorrsig_verify)(ctx, sig.as_ptr(), msg.as_ptr(), 32, xo.as_ptr());
                (vec![kp, r], r == 1)
            }
            Case::Tweak { q, parity, xpk, t } => {
                let mut xo = [0u8; 64];
                let kp = (l.xonly_pubkey_parse)(ctx, xo.as_mut_ptr(), xpk.as_ptr());
                if kp != 1 { return (vec![kp, -9], false); }
                let r = (l.xonly_pubkey_tweak_add_check)(ctx, q.as_ptr(), *parity, xo.as_ptr(), t.as_ptr());
                (vec![kp, r], r == 1)
            }
        }
    }
}

#[derive(Default, Clone)]
struct Stat { n: usize, pr_acc: usize, en_acc: usize, mism: usize, intent_err: usize, hook: [usize; 4] } // hook: none, 0, 1, 2

/// Worker: evaluate the items with index % shards == shard (under hook `mode`) and print STAT / MISMATCH lines.
fn worker(mode: usize, shard: usize, shards: usize, prefix: &str, items: &[Item], en: &ffi::Lib, ectx: *const c_void, pr: &ffi::Lib, pctx: *const c_void) {
    MODE.store(mode, Relaxed);
    let mut st: BTreeMap<&'static str, Stat> = BTreeMap::new();
    for (idx, it) in items.iter().enumerate() {
        if idx % shards != shard || !it.cat.starts_with(prefix) { continue; }
        LAST.store(-1, Relaxed);
        let (ea, eacc) = eval(en, ectx, &it.case);
        let hook = LAST.load(Relaxed);
        let (pa, pacc) = eval(pr, pctx, &it.case);
        let s = st.entry(it.cat).or_default();
        s.n += 1; s.pr_acc += pacc as usize; s.en_acc += eacc as usize;
        s.hook[(hook + 1) as usize] += 1;
        if let Some(w) = it.want { if w != pacc { s.intent_err += 1; println!("INTENT\tcase {idx} [{}] {} pristine {:?} (construction intended {})", it.cat, fmt_case(&it.case), pa, w); } }
        if ea != pa {
            s.mism += 1;
            println!("MISMATCH\tcase {idx} [{}] {}  engine {:?} pristine {:?} last hook answer {}", it.cat, fmt_case(&it.case), ea, pa, hook);
        }
    }
    for (k, s) in &st {
        println!("STAT\t{k}\t{}\t{}\t{}\t{}\t{}\t{}\t{}\t{}\t{}", s.n, s.pr_acc, s.en_acc, s.mism, s.intent_err, s.hook[0], s.hook[1], s.hook[2], s.hook[3]);
    }
    println!("SQRT\t{}", SQRT_CALLS.load(Relaxed));
}

/// Parent: run `jobs` workers of this binary for one mode, merge their lines.
fn fan_out(base: &[String], mode: usize, prefix: &str, jobs: usize) -> (BTreeMap<String, Stat>, Vec<String>, Vec<String>, u64) {
    let exe = std::env::current_exe().unwrap();
    let kids: Vec<_> = (0..jobs).map(|i| {
        std::process::Command::new(&exe).args(base).args(["--worker", &i.to_string(), &jobs.to_string(), &mode.to_string(), prefix])
            .stdout(std::process::Stdio::piped()).spawn().unwrap()
    }).collect();
    let (mut st, mut mism, mut intent, mut sq) = (BTreeMap::<String, Stat>::new(), Vec::new(), Vec::new(), 0u64);
    for k in kids {
        let o = k.wait_with_output().unwrap();
        assert!(o.status.success(), "a worker failed: {:?}", o.status);
        for l in String::from_utf8_lossy(&o.stdout).lines() {
            let f: Vec<&str> = l.split('\t').collect();
            match f[0] {
                "STAT" => {
                    let v: Vec<usize> = f[2..].iter().map(|x| x.parse().unwrap()).collect();
                    let s = st.entry(f[1].to_string()).or_default();
                    s.n += v[0]; s.pr_acc += v[1]; s.en_acc += v[2]; s.mism += v[3]; s.intent_err += v[4];
                    for h in 0..4 { s.hook[h] += v[5 + h]; }
                }
                "MISMATCH" => mism.push(f[1].to_string()),
                "INTENT" => intent.push(f[1].to_string()),
                "SQRT" => sq += f[1].parse::<u64>().unwrap(),
                _ => println!("{l}"),
            }
        }
    }
    mism.sort(); intent.sort();
    (st, mism, intent, sq)
}

fn main() {
    let mut scale = 600usize; let mut seed = 0x4841_5a59_4e43_0004u64; let mut controls = true;
    let mut jobs = std::thread::available_parallelism().map(|n| n.get()).unwrap_or(4);
    let mut wk: Option<(usize, usize, usize, String)> = None;
    let a: Vec<String> = std::env::args().collect();
    let mut base: Vec<String> = Vec::new();
    let mut i = 1;
    while i < a.len() {
        match a[i].as_str() {
            "--scale" => { scale = a[i + 1].parse().unwrap(); base.extend_from_slice(&a[i..i + 2]); i += 1; }
            "--seed" => { seed = u64::from_str_radix(a[i + 1].trim_start_matches("0x"), 16).unwrap(); base.extend_from_slice(&a[i..i + 2]); i += 1; }
            "--jobs" => { jobs = a[i + 1].parse().unwrap(); i += 1; }
            "--no-controls" => controls = false,
            "--worker" => { wk = Some((a[i + 1].parse().unwrap(), a[i + 2].parse().unwrap(), a[i + 3].parse().unwrap(), a[i + 4].clone())); i += 4; }
            x => panic!("unknown argument {x}"),
        }
        i += 1;
    }
    for f in [shipped::install, ctl_ecdsa_no_r_plus_n::install, ctl_bip340_no_parity::install, ctl_bip341_no_parity::install] {
        f(false, Vec::new()); // no hints: every hook call takes the direct path
    }
    let (en, pr) = (ffi::engine::lib(), ffi::pristine::lib());
    let ectx = unsafe { (en.context_create)(1) } as *const c_void;
    let pctx = unsafe { (pr.context_create)(1) } as *const c_void;
    if let Some((shard, shards, mode, prefix)) = wk {
        let items = corpus(seed, scale, &pr, pctx);
        worker(mode, shard, shards, &prefix, &items, &en, ectx, &pr, pctx);
        return;
    }
    println!("libsecp v0.5.1 objects from: {}", include_str!(concat!(env!("OUT_DIR"), "/secp_source.txt")).trim());
    let items = corpus(seed, scale, &pr, pctx);
    println!("corpus: {} cases (seed {seed:#x}, scale {scale}), {jobs} worker processes", items.len());

    let t1 = std::time::Instant::now();
    let (st, mism, intent, sq) = fan_out(&base, 0, "", jobs);
    println!("\nSHIPPED batch_ecdsa_ovm.rs vs pristine libsecp v0.5.1 ({:.1} s, {sq} hz_fe_sqrt calls):", t1.elapsed().as_secs_f64());
    println!("  {:<46} {:>7} {:>7} {:>7} {:>5} {:>6} | hook: {:>6} {:>5} {:>6} {:>6}", "category", "cases", "pr_acc", "en_acc", "mism", "intent", "none", "0=fb", "1=ok", "2=bad");
    for (k, s) in &st {
        println!("  {:<46} {:>7} {:>7} {:>7} {:>5} {:>6} | hook: {:>6} {:>5} {:>6} {:>6}", k, s.n, s.pr_acc, s.en_acc, s.mism, s.intent_err, s.hook[0], s.hook[1], s.hook[2], s.hook[3]);
    }
    let n: usize = st.values().map(|s| s.n).sum();
    let hooked: usize = st.values().map(|s| s.hook[2] + s.hook[3]).sum();
    let fb: usize = st.values().map(|s| s.hook[1]).sum();
    println!("  TOTAL {n} cases: {} mismatches, {hooked} decided by the direct path (hook 1/2), {fb} hook fallbacks (0), {} corpus-intent errors", mism.len(), intent.len());
    for m in mism.iter().take(50) { println!("  MISMATCH {m}"); }
    for m in intent.iter().take(20) { println!("  INTENT {m}"); }
    let mut ok = mism.is_empty() && intent.is_empty() && n == items.len();
    if controls {
        for (mode, name, target) in [(1, "ecdsa accept_r without the r + n case", "ecdsa."), (2, "bip340 accept_r without the even-y test", "bip340."), (3, "bip341 accept_r without the parity test", "bip341.")] {
            let t = std::time::Instant::now();
            let (cs, cm, _, _) = fan_out(&base, mode, target, jobs);
            let cn: usize = cs.values().map(|s| s.n).sum();
            let by: Vec<String> = cs.iter().filter(|(_, s)| s.mism > 0).map(|(k, s)| format!("{k}: {}", s.mism)).collect();
            println!("\nCONTROL {mode} ({name}) on the {cn} {target}* cases ({:.1} s): {} mismatches [{}]", t.elapsed().as_secs_f64(), cm.len(), by.join(", "));
            if let Some(m) = cm.first() { println!("  e.g. {m}"); }
            if cm.is_empty() { println!("  CONTROL FAILED: the broken accept_r was not caught"); ok = false; }
        }
    }
    println!("\nRESULT: {}", if ok { "PASS" } else { "FAIL" });
    std::process::exit(if ok { 0 } else { 1 });
}
