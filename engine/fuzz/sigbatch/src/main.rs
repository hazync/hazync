//! Randomized differential fuzz of the engine's batch signature check (README.md).
//!
//! pass `batch`: random batches of ECDSA / BIP340 / BIP341-tweak items (valid, invalid, edge) go through the ENGINE
//! libsecp (v0.5.1 + secp-0201/0202, its hooks answered by the shipped batch_ecdsa_ovm.rs) the way the guest runs a
//! chunk: a COLLECT pass logs BATCHREC records, a hint producer answers them (libzync::host's honest sig_hint, its
//! sig_hint_forged, and adversarial hints made here), then the HINTED pass verifies every item and finish() decides
//! the batch. Oracles: UNMODIFIED libsecp v0.5.1 and RustCrypto k256, per item. Properties:
//!   S1  finish() == true  =>  every item's engine verdict == the oracle's (no accepted forgery, no flipped verdict)
//!   S2  an oracle-valid item is never refused by the engine, whatever the hints
//!   S3  an item verified AFTER finish() (leftover hint records) gets the oracle's verdict
//!   C1  honest hints (the production producer, no batch-level tampering) => finish() == true and all verdicts equal
//!   P0  collect mode (no hints, libsecp computes) agrees with the oracle
//! pass `msm`: msm_ovm.rs's Σ sᵢ·Pᵢ against RustCrypto k256 on adversarial scalars and points, at the file's own
//! window choice and at every forced window size in the file's range.
//! Modes: shipped (the files as merged), old (../../guest/batch-test/old, before review round 1), ctl_no_accept_r and
//! ctl_from_xy (one-line breaks of the shipped file). The controls must produce findings.
#![allow(dead_code, static_mut_refs, clippy::all)]
extern crate alloc;
use core::ffi::c_void;
use core::sync::atomic::{AtomicUsize, Ordering::Relaxed};
use std::collections::BTreeMap;

mod b_shipped { include!(concat!(env!("OUT_DIR"), "/batch_shipped.rs")); }
mod b_old { include!(concat!(env!("OUT_DIR"), "/batch_old.rs")); }
mod b_ctl_no_accept_r { include!(concat!(env!("OUT_DIR"), "/batch_ctl_no_accept_r.rs")); }
mod b_ctl_from_xy { include!(concat!(env!("OUT_DIR"), "/batch_ctl_from_xy.rs")); }
mod msm_shipped { include!(concat!(env!("OUT_DIR"), "/msm_shipped_probe.rs")); }
mod msm_old { include!(concat!(env!("OUT_DIR"), "/msm_old_probe.rs")); }
mod sqrt { include!(concat!(env!("OUT_DIR"), "/hz_fe_sqrt.rs")); }
mod ffi { include!(concat!(env!("OUT_DIR"), "/ffi.rs")); }

use libzync::host::{sig_hint, sig_hint_forged, sig_records, SigRecord};
use libzync::wire::SIG_HINT_BYTES;
use openvm_algebra_guest::IntMod;
use openvm_ecc_guest::weierstrass::WeierstrassPoint;
use rc_k256::elliptic_curve::{
    bigint::U256, ops::Reduce, point::{AffineCoordinates, DecompressPoint}, sec1::{FromEncodedPoint, ToEncodedPoint}, subtle::Choice, scalar::IsHigh,
    group::Group, PrimeField,
};
use rc_k256::{AffinePoint as RA, FieldBytes, ProjectivePoint as RP, Scalar as RS};
use realsha2::Digest;
use risc0_zkvm::guest::env;

// ---------------- the hooks the ENGINE library calls ----------------
pub static FORCE_C: AtomicUsize = AtomicUsize::new(0);
static MODE: AtomicUsize = AtomicUsize::new(0);
const MODES: [&str; 4] = ["shipped", "old", "ctl_no_accept_r", "ctl_from_xy"];
static mut ANSWERS: Vec<i32> = Vec::new(); // every hook answer, in call order

#[no_mangle]
pub unsafe extern "C" fn hazync_batch_defer(kind: i32, u1: *const u32, u2: *const u32, qx: *const u32, qy: *const u32, r: *const u32) -> i32 {
    let v = match MODE.load(Relaxed) {
        0 => b_shipped::hazync_batch_defer(kind, u1, u2, qx, qy, r),
        1 => b_old::hazync_batch_defer(kind, u1, u2, qx, qy, r),
        2 => b_ctl_no_accept_r::hazync_batch_defer(kind, u1, u2, qx, qy, r),
        _ => b_ctl_from_xy::hazync_batch_defer(kind, u1, u2, qx, qy, r),
    };
    ANSWERS.push(v);
    v
}
fn install(collect: bool, h: Vec<u8>) {
    match MODE.load(Relaxed) { 0 => b_shipped::install(collect, h), 1 => b_old::install(collect, h), 2 => b_ctl_no_accept_r::install(collect, h), _ => b_ctl_from_xy::install(collect, h) }
}
fn finish() -> bool {
    match MODE.load(Relaxed) { 0 => b_shipped::finish(), 1 => b_old::finish(), 2 => b_ctl_no_accept_r::finish(), _ => b_ctl_from_xy::finish() }
}
#[no_mangle]
pub unsafe extern "C" fn hz_fe_sqrt(a_be: *const u8, out_be: *mut u8) -> i32 { sqrt::hz_fe_sqrt(a_be, out_be) }
/// Stand-in for OpenVM's hinted Sqrt (no host implementation): a^((p+1)/4) on OpenVM's Fq, Some iff its square is a
/// (as engine/guest/difftest).
pub fn host_sqrt(a: &k256::Secp256k1Coord) -> Option<k256::Secp256k1Coord> {
    let e = unhex("3fffffffffffffffffffffffffffffffffffffffffffffffffffffffbfffff0c");
    let mut y = k256::Secp256k1Coord::ONE;
    for byte in e { for k in (0..8).rev() { y = &y * &y; if (byte >> k) & 1 == 1 { y = &y * a; } } }
    if &(&y * &y) == a { Some(y) } else { None }
}
/// Stand-in for OpenVM's SHA-256 extension (secp-0202): one FIPS 180-4 compression on native-word state.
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
    fn new(seed: u64) -> Rng { let mut r = Rng(seed ^ 0x9e37_79b9_7f4a_7c15); r.next(); Rng(r.next() | 1) }
    fn next(&mut self) -> u64 { self.0 ^= self.0 << 13; self.0 ^= self.0 >> 7; self.0 ^= self.0 << 17; self.0.wrapping_mul(0x2545F4914F6CDD1D) }
    fn b32(&mut self) -> B32 { let mut o = [0u8; 32]; for k in 0..4 { o[8 * k..8 * k + 8].copy_from_slice(&self.next().to_le_bytes()); } o }
    fn scalar(&mut self) -> RS { loop { let s = sc(&self.b32()); if !bool::from(s.is_zero()) { return s; } } }
    fn below(&mut self, m: u64) -> u64 { self.next() % m }
    fn chance(&mut self, pct: u64) -> bool { self.below(100) < pct }
    fn point(&mut self) -> RA { loop { if let Some(a) = lift(&self.b32(), self.next() & 1 == 1) { return a; } } }
    fn pick<'a, T>(&mut self, v: &'a [T]) -> &'a T { &v[self.below(v.len() as u64) as usize] }
}
fn mix(a: u64, b: u64) -> u64 { let mut z = a ^ b.wrapping_mul(0x9e37_79b9_7f4a_7c15); z = (z ^ (z >> 30)).wrapping_mul(0xbf58476d1ce4e5b9); z = (z ^ (z >> 27)).wrapping_mul(0x94d049bb133111eb); z ^ (z >> 31) }

// ---------------- cases ----------------
#[derive(Clone)]
enum Case {
    Ecdsa { sig: [u8; 64], msg: B32, pk: Vec<u8> },
    Schnorr { sig: [u8; 64], msg: B32, xpk: B32 },
    Tweak { q: B32, parity: i32, xpk: B32, t: B32 },
}
#[derive(Clone)]
struct Item { cat: &'static str, case: Case }
fn fmt_case(c: &Case) -> String {
    match c {
        Case::Ecdsa { sig, msg, pk } => format!("ECDSA sig64={} msg32={} pubkey={}", hx(sig), hx(msg), hx(pk)),
        Case::Schnorr { sig, msg, xpk } => format!("BIP340 sig64={} msg32={} xonly={}", hx(sig), hx(msg), hx(xpk)),
        Case::Tweak { q, parity, xpk, t } => format!("BIP341 tweaked32={} parity={} internal32={} tweak32={}", hx(q), parity, hx(xpk), hx(t)),
    }
}

/// ECDSA with any key Q (dlog unknown): R = u1·G + u2·Q; r = x(R) mod n; s = r/u2; e = u1·s.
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
/// ECDSA with a CHOSEN R: Q = r^-1 (s·R − e·G).
fn ecdsa_from_r(rpt: &RA, r: &RS, s: &RS, e: &RS) -> Option<(Vec<u8>, [u8; 64])> {
    let q = ((RP::from(*rpt) * s - g() * e) * Option::<RS>::from(r.invert())?).to_affine();
    if aid(&q) { return None; }
    let mut sig = [0u8; 64]; sig[..32].copy_from_slice(&sb(r)); sig[32..].copy_from_slice(&sb(s));
    Some((ser33(&q), sig))
}
/// BIP340 by hand; `odd_r` keeps an odd-y R (invalid).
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
fn flip(b: &mut [u8], rng: &mut Rng) { let bit = rng.below(8 * b.len() as u64) as usize; b[bit / 8] ^= 1 << (bit % 8); }

/// Keys shared across one batch (the finish() merge of equal Q), plus the extreme-x points.
struct Pool { sks: Vec<B32>, ds: Vec<RS>, qs: Vec<RA>, ext: Vec<RA> }
fn ext_points() -> Vec<RA> {
    let mut v = Vec::new();
    let (mut k, mut found) = (1u64, 0);
    while found < 6 { if let Some(a) = lift(&small(k), false) { v.push(a); v.push(-a); found += 1; } k += 1; }
    let pm = p(); let (mut k, mut found) = (1u64, 0);
    while found < 6 { if let Some(a) = lift(&sub(&pm, &small(k)), false) { v.push(a); v.push(-a); found += 1; } k += 1; }
    v
}
impl Pool {
    fn new(rng: &mut Rng, ext: &[RA]) -> Pool {
        let k = 1 + rng.below(4) as usize;
        Pool { sks: (0..k).map(|_| rng.b32()).collect(), ds: (0..k).map(|_| rng.scalar()).collect(), qs: (0..k).map(|_| rng.point()).collect(), ext: ext.to_vec() }
    }
    fn sk(&self, rng: &mut Rng) -> B32 { if rng.chance(40) { *rng.pick(&self.sks) } else { rng.b32() } }
    fn d(&self, rng: &mut Rng) -> RS { if rng.chance(40) { *rng.pick(&self.ds) } else { rng.scalar() } }
    fn q(&self, rng: &mut Rng) -> RA { if rng.chance(10) { *rng.pick(&self.ext) } else if rng.chance(40) { *rng.pick(&self.qs) } else { rng.point() } }
}

fn edge_values() -> Vec<B32> {
    let nn = n(); let pp = p();
    let mut half = [0u8; 32]; let mut c = 0u16; for k in 0..32 { let t = (c << 8) | nn[k] as u16; half[k] = (t / 2) as u8; c = t % 2; }
    vec![[0u8; 32], small(1), sub(&nn, &small(1)), nn, add(&nn, &small(1)).0, half, add(&half, &small(1)).0, sub(&pp, &small(1)), pp,
         add(&pp, &small(1)).0, [0xff; 32]]
}

/// One random item. The category names say what the construction is; the oracles decide validity.
fn gen_item(rng: &mut Rng, pool: &Pool, pr: &ffi::Lib, pctx: *const c_void) -> Item {
    loop {
        let kind = rng.below(100);
        if kind < 45 { if let Some(i) = gen_ecdsa(rng, pool, pr, pctx) { return i; } }
        else if kind < 75 { if let Some(i) = gen_bip340(rng, pool, pr, pctx) { return i; } }
        else if let Some(i) = gen_tweak(rng, pool) { return i; }
    }
}
fn gen_ecdsa(rng: &mut Rng, pool: &Pool, pr: &ffi::Lib, pctx: *const c_void) -> Option<Item> {
    let nn = n();
    let it = |cat, sig, msg, pk| Some(Item { cat, case: Case::Ecdsa { sig, msg, pk } });
    match rng.below(15) {
        0 | 1 => { // libsecp-signed (RFC6979), compressed / uncompressed / hybrid key; then a mutation or high s
            let sk = pool.sk(rng); let msg = rng.b32();
            let mut pk = [0u8; 64]; let mut sig = [0u8; 64]; let mut c64 = [0u8; 64];
            unsafe {
                if (pr.ec_pubkey_create)(pctx, pk.as_mut_ptr(), sk.as_ptr()) != 1 { return None; }
                assert_eq!((pr.ecdsa_sign)(pctx, sig.as_mut_ptr(), msg.as_ptr(), sk.as_ptr(), core::ptr::null(), core::ptr::null()), 1);
                (pr.ecdsa_signature_serialize_compact)(pctx, c64.as_mut_ptr(), sig.as_ptr());
            }
            let form = rng.below(3);
            let mut out = [0u8; 65]; let mut len = if form == 0 { 33 } else { 65 };
            unsafe { (pr.ec_pubkey_serialize)(pctx, out.as_mut_ptr(), &mut len, pk.as_ptr(), if len == 65 { 2 } else { 258 }); }
            let mut pkb = out[..len].to_vec();
            if form == 2 { pkb[0] = 6 + (pkb[64] & 1); if rng.chance(20) { pkb[0] ^= 1; } } // hybrid (sometimes wrong parity)
            let mut msg2 = msg;
            match rng.below(6) {
                0 => it("ecdsa.signed.valid", c64, msg, pkb),
                1 => { let s = sc(&c64[32..].try_into().unwrap()); c64[32..].copy_from_slice(&sb(&-s)); it("ecdsa.signed.high_s", c64, msg, pkb) }
                2 => { flip(&mut c64, rng); it("ecdsa.signed.sig_bitflip", c64, msg, pkb) }
                3 => { flip(&mut msg2, rng); it("ecdsa.signed.msg_bitflip", c64, msg2, pkb) }
                4 => { let l = pkb.len(); flip(&mut pkb[1..l], rng); it("ecdsa.signed.key_bitflip", c64, msg, pkb) }
                _ => { let (e2, c) = add(&msg, &nn); if c { return None; } it("ecdsa.signed.msg_plus_n", c64, e2, pkb) }
            }
        }
        2 | 3 | 4 => { // random u1, u2 with a (pooled) key of unknown dlog
            let q = pool.q(rng); let (u1, u2) = (rng.scalar(), rng.scalar());
            let (mut sig, e) = ecdsa_from_u(&q, &u1, &u2)?;
            let pk = if rng.chance(50) { ser33(&q) } else { ser65(&q) };
            match rng.below(4) {
                0 | 1 => it("ecdsa.random_u.valid", sig, e, pk),
                2 => { sig[63] ^= 1 << rng.below(8); it("ecdsa.random_u.s_off", sig, e, pk) }
                _ => { let r = sc(&sig[..32].try_into().unwrap()); sig[..32].copy_from_slice(&sb(&(r + RS::ONE))); it("ecdsa.random_u.r_plus_1", sig, e, pk) }
            }
        }
        5 => { // x(R) >= n: r = x(R) - n valid; r + 1 invalid
            let off = { let mut b = [0u8; 32]; let w = rng.b32(); b[16..].copy_from_slice(&w[16..]); b };
            let x = add(&nn, &off).0;
            let rpt = lift(&x, rng.chance(50))?;
            let r = sc(&sub(&x, &nn)); if bool::from(r.is_zero()) { return None; }
            let (s, e) = (rng.scalar(), rng.scalar());
            let (q, mut sig) = ecdsa_from_r(&rpt, &r, &s, &e)?;
            if rng.chance(70) { it("ecdsa.xR_ge_n.valid", sig, sb(&e), q) }
            else { sig[..32].copy_from_slice(&sb(&(r + RS::ONE))); it("ecdsa.xR_ge_n.r_plus_1", sig, sb(&e), q) }
        }
        6 => { // small x(R) (libsecp also tries r + n)
            let x = { let mut b = [0u8; 32]; let w = rng.b32(); let k = 17 + rng.below(14) as usize; b[k..].copy_from_slice(&w[k..]); b };
            let rpt = lift(&x, rng.chance(50))?;
            let r = sc(&x); if bool::from(r.is_zero()) { return None; }
            let (s, e) = (rng.scalar(), rng.scalar());
            let (q, sig) = ecdsa_from_r(&rpt, &r, &s, &e)?;
            it("ecdsa.small_xR.valid", sig, sb(&e), q)
        }
        7 => { // R at infinity: Q = −(e/r)·G
            let (r, e, s) = (rng.scalar(), rng.scalar(), rng.scalar());
            let q = (g() * (-(e * r.invert().unwrap()))).to_affine();
            let mut sig = [0u8; 64]; sig[..32].copy_from_slice(&sb(&r)); sig[32..].copy_from_slice(&sb(&s));
            it("ecdsa.R_infinity", sig, sb(&e), ser33(&q))
        }
        8 => { // doubling: u1·G == u2·Q
            let (k, u2) = (rng.scalar(), rng.scalar()); let q = (g() * k).to_affine();
            let (sig, e) = ecdsa_from_u(&q, &(u2 * k), &u2)?;
            it("ecdsa.doubling.valid", sig, e, ser33(&q))
        }
        9 => { // e = 0 mod n
            let q = pool.q(rng); let u2 = rng.scalar();
            let (sig, _) = ecdsa_from_u(&q, &RS::ZERO, &u2)?;
            it("ecdsa.e_zero.valid", sig, if rng.chance(50) { [0u8; 32] } else { nn }, ser33(&q))
        }
        10 | 11 => { // r / s / msg edge values on a valid signature
            let q = pool.q(rng); let (u1, u2) = (rng.scalar(), rng.scalar());
            let (mut sig, mut e) = ecdsa_from_u(&q, &u1, &u2)?;
            let x = *rng.pick(&edge_values());
            match rng.below(3) { 0 => sig[..32].copy_from_slice(&x), 1 => sig[32..].copy_from_slice(&x), _ => e = x }
            it("ecdsa.edge", sig, e, ser33(&q))
        }
        12 => { // forged-shape: r = x of a real point, s random (invalid with overwhelming probability)
            let q = pool.q(rng); let rp = rng.point();
            let mut sig = [0u8; 64]; sig[..32].copy_from_slice(&sb(&sc(&ax(&rp)))); sig[32..].copy_from_slice(&sb(&rng.scalar()));
            it("ecdsa.r_real_point", sig, rng.b32(), ser33(&q))
        }
        _ => { // random bytes
            let mut sig = [0u8; 64]; sig[..32].copy_from_slice(&rng.b32()); sig[32..].copy_from_slice(&rng.b32());
            let mut pk = vec![2 + (rng.below(2) as u8)]; pk.extend_from_slice(&rng.b32());
            it("ecdsa.random_bytes", sig, rng.b32(), pk)
        }
    }
}
fn gen_bip340(rng: &mut Rng, pool: &Pool, pr: &ffi::Lib, pctx: *const c_void) -> Option<Item> {
    let it = |cat, sig, msg, xpk| Some(Item { cat, case: Case::Schnorr { sig, msg, xpk } });
    match rng.below(10) {
        0 | 1 | 2 => { // libsecp-signed, then a mutation
            let sk = pool.sk(rng); let msg = rng.b32(); let aux = rng.b32();
            let mut kp = [0u8; 96]; let mut xpk = [0u8; 64]; let mut x32 = [0u8; 32]; let mut sig = [0u8; 64]; let mut par = 0i32;
            unsafe {
                if (pr.keypair_create)(pctx, kp.as_mut_ptr(), sk.as_ptr()) != 1 { return None; }
                (pr.keypair_xonly_pub)(pctx, xpk.as_mut_ptr(), &mut par, kp.as_ptr());
                (pr.xonly_pubkey_serialize)(pctx, x32.as_mut_ptr(), xpk.as_ptr());
                assert_eq!((pr.schnorrsig_sign32)(pctx, sig.as_mut_ptr(), msg.as_ptr(), kp.as_ptr(), aux.as_ptr()), 1);
            }
            let mut m2 = msg;
            match rng.below(5) {
                0 | 1 => it("bip340.signed.valid", sig, msg, x32),
                2 => { flip(&mut sig, rng); it("bip340.signed.sig_bitflip", sig, msg, x32) }
                3 => { flip(&mut m2, rng); it("bip340.signed.msg_bitflip", sig, m2, x32) }
                _ => { flip(&mut x32, rng); it("bip340.signed.key_bitflip", sig, msg, x32) }
            }
        }
        3 | 4 => { // by hand: valid, or R with odd y kept
            let (d, k, msg) = (pool.d(rng), rng.scalar(), rng.b32());
            if rng.chance(60) { let (sig, px) = bip340(&d, &k, &msg, false); it("bip340.hand.valid", sig, msg, px) }
            else {
                let ra = (g() * k).to_affine(); let k_odd = if aodd(&ra) { k } else { -k };
                let (sig, px) = bip340(&d, &k_odd, &msg, true); it("bip340.hand.R_odd_y", sig, msg, px)
            }
        }
        5 | 6 => { // R at infinity: s = e·d; r = 0 (the review R1-3 #1 forgery shape) or any r
            let d = pool.d(rng); let msg = rng.b32();
            let pa = (g() * d).to_affine(); let dd = if aodd(&pa) { -d } else { d }; let px = ax(&pa);
            let r0 = rng.chance(60);
            let r: B32 = if r0 { [0u8; 32] } else if rng.chance(50) { ax(&rng.point()) } else { rng.b32() };
            let e = sc(&tagged("BIP0340/challenge", &[&r, &px, &msg]));
            let mut sig = [0u8; 64]; sig[..32].copy_from_slice(&r); sig[32..].copy_from_slice(&sb(&(e * dd)));
            it(if r0 { "bip340.R_infinity_r0" } else { "bip340.R_infinity" }, sig, msg, px)
        }
        7 => { // edge r / s / key on a valid signature
            let (d, k, msg) = (pool.d(rng), rng.scalar(), rng.b32());
            let (mut sig, mut px) = bip340(&d, &k, &msg, false);
            let x = *rng.pick(&edge_values());
            match rng.below(3) { 0 => sig[..32].copy_from_slice(&x), 1 => sig[32..].copy_from_slice(&x), _ => px = x }
            it("bip340.edge", sig, msg, px)
        }
        8 => { // key at an extreme x (no dlog): r = x of a real point, random s
            let q = *rng.pick(&pool.ext);
            let mut sig = [0u8; 64]; sig[..32].copy_from_slice(&ax(&rng.point())); sig[32..].copy_from_slice(&sb(&rng.scalar()));
            it("bip340.key_extreme_x", sig, rng.b32(), ax(&q))
        }
        _ => {
            let mut sig = [0u8; 64]; sig[..32].copy_from_slice(&rng.b32()); sig[32..].copy_from_slice(&rng.b32());
            if rng.chance(50) { sig[..32].copy_from_slice(&ax(&rng.point())); }
            it("bip340.random_bytes", sig, rng.b32(), if rng.chance(50) { ax(&rng.point()) } else { rng.b32() })
        }
    }
}
fn gen_tweak(rng: &mut Rng, pool: &Pool) -> Option<Item> {
    let it = |cat, q, parity, xpk, t| Some(Item { cat, case: Case::Tweak { q, parity, xpk, t } });
    let (pa, d) = if rng.chance(15) { let q = *rng.pick(&pool.ext); (if aodd(&q) { -q } else { q }, None) } else {
        let d = pool.d(rng); let pa0 = (g() * d).to_affine();
        (if aodd(&pa0) { -pa0 } else { pa0 }, Some(if aodd(&pa0) { -d } else { d }))
    };
    let t = match rng.below(20) { 0 => [0u8; 32], 1 => sub(&n(), &small(1)), 2 => small(1), _ => sb(&rng.scalar()) };
    let qa = (RP::from(pa) + g() * sc(&t)).to_affine();
    if aid(&qa) { return None; }
    let (qx, par) = (ax(&qa), aodd(&qa) as i32);
    match rng.below(10) {
        0 | 1 | 2 => it("bip341.valid", qx, par, ax(&pa), t),
        3 => it("bip341.wrong_parity", qx, 1 - par, ax(&pa), t),
        4 => it("bip341.parity_not_0_1", qx, *rng.pick(&[2, -1, 255, 3]), ax(&pa), t),
        5 => { let mut q2 = qx; flip(&mut q2, rng); it("bip341.tweaked_bitflip", q2, par, ax(&pa), t) }
        6 => { let (tn, c) = add(&t, &n()); if c { return None; } it("bip341.tweak_plus_n", qx, par, ax(&pa), tn) }
        7 => { // Q at infinity: t = −d; the tweaked x claimed 0 (the r = 0 forgery shape), P's x, or G's x
            let d = d?;
            let q = *rng.pick(&[[0u8; 32], ax(&pa), ax(&g().to_affine())]);
            it("bip341.Q_infinity", q, (rng.next() & 1) as i32, ax(&pa), sb(&-d))
        }
        8 => { let (qp, c) = add(&qx, &p()); if c { return None; } it("bip341.tweaked_x_plus_p", qp, par, ax(&pa), t) }
        _ => it("bip341.random_bytes", rng.b32(), (rng.next() & 1) as i32, if rng.chance(50) { ax(&pa) } else { rng.b32() }, rng.b32()),
    }
}

// ---------------- verdicts ----------------
/// A library's answers (every API result, -9 = not called) and its acceptance (Core normalises s before verifying).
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
/// The independent oracle: RustCrypto k256 (ECDSA after normalising s, as Core; BIP340 verify_raw; the tweak check by
/// group arithmetic).
fn k256_verdict(c: &Case) -> bool {
    use rc_k256::ecdsa::signature::hazmat::PrehashVerifier;
    match c {
        Case::Ecdsa { sig, msg, pk } => {
            let mut pk = pk.clone();
            if pk.len() == 65 && (pk[0] == 6 || pk[0] == 7) { if pk[0] & 1 != pk[64] & 1 { return false; } pk[0] = 4; }
            let Ok(vk) = rc_k256::ecdsa::VerifyingKey::from_sec1_bytes(&pk) else { return false };
            let (rb, sbb): (B32, B32) = (sig[..32].try_into().unwrap(), sig[32..].try_into().unwrap());
            let (Some(r), Some(s)) = (Option::<RS>::from(RS::from_repr(rb.into())), Option::<RS>::from(RS::from_repr(sbb.into()))) else { return false };
            let s = if bool::from(s.is_high()) { -s } else { s };
            let Ok(sg) = rc_k256::ecdsa::Signature::from_scalars(sb(&r), sb(&s)) else { return false };
            vk.verify_prehash(msg, &sg).is_ok()
        }
        Case::Schnorr { sig, msg, xpk } => {
            let Ok(vk) = rc_k256::schnorr::VerifyingKey::from_bytes(xpk) else { return false };
            let Ok(sg) = rc_k256::schnorr::Signature::try_from(&sig[..]) else { return false };
            vk.verify_raw(msg, &sg).is_ok()
        }
        Case::Tweak { q, parity, xpk, t } => {
            let Some(pa) = lift(xpk, false) else { return false };
            let Some(ts) = Option::<RS>::from(RS::from_repr((*t).into())) else { return false };
            if *parity != 0 && *parity != 1 { return false; }
            let qa = (RP::from(pa) + g() * ts).to_affine();
            !aid(&qa) && ax(&qa) == *q && aodd(&qa) as i32 == *parity
        }
    }
}

// ---------------- hints ----------------
const STRATS: [&str; 13] = ["honest", "forged_v0", "forged_v1", "forged_v2", "zero_point", "neg_R", "random_point", "random_bytes",
    "noncanonical", "bad_flag", "other_record", "R_plus_G", "honest_flag1"];
fn hint_bytes(valid: u32, x: &B32, y: &B32) -> [u8; SIG_HINT_BYTES] {
    let mut o = [0u8; SIG_HINT_BYTES]; o[..4].copy_from_slice(&valid.to_le_bytes()); o[4..36].copy_from_slice(x); o[36..].copy_from_slice(y); o
}
fn honest_point(r: &SigRecord) -> Option<RA> {
    let h = sig_hint(r);
    if h[4..].iter().all(|&b| b == 0) { return None; }
    let mut e = [4u8; 65]; e[1..].copy_from_slice(&h[4..]);
    Option::from(RA::from_encoded_point(&rc_k256::EncodedPoint::from_bytes(&e[..]).ok()?))
}
fn pt_hint(a: &RA) -> [u8; SIG_HINT_BYTES] {
    let e = a.to_encoded_point(false);
    hint_bytes(1, &e.x().unwrap().as_slice().try_into().unwrap(), &e.y().unwrap().as_slice().try_into().unwrap())
}
fn make_hint(strat: usize, recs: &[SigRecord], j: usize, rng: &mut Rng) -> [u8; SIG_HINT_BYTES] {
    let r = &recs[j];
    match STRATS[strat] {
        "honest" => sig_hint(r),
        "forged_v0" => sig_hint_forged(r, 0),
        "forged_v1" => sig_hint_forged(r, 1),
        "forged_v2" => sig_hint_forged(r, 2),
        "zero_point" => hint_bytes(1, &[0u8; 32], &[0u8; 32]),
        "neg_R" => match honest_point(r) { Some(a) => pt_hint(&-a), None => sig_hint(r) },
        "random_point" => pt_hint(&rng.point()),
        "random_bytes" => hint_bytes(1, &rng.b32(), &rng.b32()),
        "noncanonical" => { // x + p or y + p where it fits in 256 bits (the guest's from_le_bytes must refuse it)
            let mut h = match honest_point(r) { Some(a) => pt_hint(&a), None => sig_hint_forged(r, 0) };
            let at = if rng.chance(50) { 4 } else { 36 };
            let v: B32 = h[at..at + 32].try_into().unwrap();
            let (w, c) = add(&v, &p()); if !c { h[at..at + 32].copy_from_slice(&w); }
            h[..4].copy_from_slice(&1u32.to_le_bytes()); h
        }
        "bad_flag" => { let mut h = sig_hint_forged(r, 0); let f = *rng.pick(&[0u32, 2, 0xffff_ffff, 0x100, 3]); h[..4].copy_from_slice(&f.to_le_bytes()); h }
        "other_record" => { let k = rng.below(recs.len() as u64) as usize; if rng.chance(50) { sig_hint_forged(&recs[k], 0) } else { sig_hint(&recs[k]) } }
        "R_plus_G" => match honest_point(r) { Some(a) => { let b = (RP::from(a) + g()).to_affine(); if aid(&b) { sig_hint(r) } else { pt_hint(&b) } } None => sig_hint(r) },
        _ /* honest_flag1 */ => { let mut h = sig_hint(r); h[..4].copy_from_slice(&1u32.to_le_bytes()); h }
    }
}
fn pick_strat(rng: &mut Rng, cat: &str) -> usize {
    // the forgery shapes get the forger's hints more often
    if (cat.contains("infinity") || cat.contains("Q_infinity")) && rng.chance(35) { return 4; }
    if rng.chance(45) { return 0; }
    1 + rng.below(STRATS.len() as u64 - 1) as usize
}

// ---------------- the batch pass ----------------
#[derive(Default, Clone)]
struct CatStat { n: u64, oracle_acc: u64, eng_acc_ok: u64, s1: u64, s2: u64, p0: u64 }
#[derive(Default)]
struct Stats {
    batches: u64, items: u64, records: u64, ok: u64, honest_batches: u64, honest_ok: u64, oracle_disagree: u64,
    post: u64, findings: u64, invalid_accepted_items: u64, batches_refused_by_finish: u64, cat: BTreeMap<&'static str, CatStat>, strat: BTreeMap<&'static str, [u64; 4]>, tamper: BTreeMap<&'static str, u64>,
    sizes: [u64; 4],
}
struct Ctx { en: ffi::Lib, pr: ffi::Lib, ectx: *const c_void, pctx: *const c_void, ext: Vec<RA> }

fn finding(kind: &str, repro: &str, msg: String, st: &mut Stats) {
    st.findings += 1;
    println!("FINDING\t{kind}\t{repro}\t{msg}");
}

/// One batch: returns false if a finding was printed.
fn batch_once(cx: &Ctx, iseed: u64, st: &mut Stats, verbose: bool) {
    let mut rng = Rng::new(iseed);
    let repro = format!("--repro batch {} {iseed:#x}", MODES[MODE.load(Relaxed)]);
    let pool = Pool::new(&mut rng, &cx.ext);
    let size = match rng.below(100) { 0..=59 => 1 + rng.below(8), 60..=84 => 9 + rng.below(32), 85..=96 => 41 + rng.below(110), _ => 151 + rng.below(250) } as usize;
    st.sizes[match size { 0..=8 => 0, 9..=40 => 1, 41..=150 => 2, _ => 3 }] += 1;
    let items: Vec<Item> = (0..size).map(|_| gen_item(&mut rng, &pool, &cx.pr, cx.pctx)).collect();
    let post = gen_item(&mut rng, &pool, &cx.pr, cx.pctx);
    // oracles
    let pv: Vec<(Vec<i32>, bool)> = items.iter().map(|it| eval(&cx.pr, cx.pctx, &it.case)).collect();
    for (it, (_, pa)) in items.iter().zip(&pv) {
        if k256_verdict(&it.case) != *pa { st.oracle_disagree += 1; println!("ORACLE\t{repro}\t[{}] {} libsecp {pa}", it.cat, fmt_case(&it.case)); }
    }
    let ppost = eval(&cx.pr, cx.pctx, &post.case);
    // collect pass (no hints; every verify runs in libsecp; the hook logs BATCHREC lines)
    let _ = env::take();
    install(true, Vec::new());
    let mut log_items = String::new();
    let mut rec_cat: Vec<&'static str> = Vec::new(); // the category of the item each record belongs to
    for (i, it) in items.iter().enumerate() {
        let e = eval(&cx.en, cx.ectx, &it.case);
        if e != pv[i] { st.cat.entry(it.cat).or_default().p0 += 1; finding("P0_collect_mismatch", &repro, format!("item {i} [{}] {} engine {:?} libsecp {:?}", it.cat, fmt_case(&it.case), e.0, pv[i].0), st); }
        let l = env::take();
        for _ in 0..sig_records(&l).len() { rec_cat.push(it.cat); }
        log_items.push_str(&l);
    }
    let _ = eval(&cx.en, cx.ectx, &post.case);
    let log_post = env::take();
    assert!(finish(), "collect-mode finish");
    let _ = env::take();
    let recs = sig_records(&log_items);
    let recs_post = sig_records(&log_post);
    assert_eq!(rec_cat.len(), recs.len());
    // hints: a strategy per record; then maybe a batch-level tamper
    let mut strats = Vec::with_capacity(recs.len());
    let mut hints: Vec<u8> = Vec::new();
    // 15% of batches: the production producer's honest hints for every record (completeness, C1)
    let all_honest = rng.chance(15);
    for j in 0..recs.len() {
        let s = if all_honest { 0 } else { pick_strat(&mut rng, rec_cat[j]) };
        strats.push(s);
        hints.extend_from_slice(&make_hint(s, &recs, j, &mut rng));
    }
    // the post item's records: leftover hint records (a forger's, mostly) that only a call AFTER finish() could use
    for j in 0..recs_post.len() { hints.extend_from_slice(&if rng.chance(70) { sig_hint_forged(&recs_post[j], 0) } else { sig_hint(&recs_post[j]) }); }
    let tamper: &'static str = match rng.below(100) {
        _ if all_honest => "none",
        0..=84 => "none",
        85..=89 => { let k = 1 + rng.below(4) as usize; let keep = hints.len().saturating_sub(k * SIG_HINT_BYTES); hints.truncate(keep); "truncate" }
        90..=93 => { let k = 1 + rng.below(3); for _ in 0..k { if recs.is_empty() { break; } let j = rng.below(recs.len() as u64) as usize; hints.extend_from_slice(&sig_hint_forged(&recs[j], 0)); } "extra" }
        94..=96 => { if !recs.is_empty() { let j = rng.below(recs.len() as u64) as usize; let mut h = sig_hint_forged(&recs[j], 0).to_vec(); h.extend_from_slice(&hints); hints = h; } "shift" }
        _ => { hints.clear(); "no_hints" }
    };
    *st.tamper.entry(tamper).or_default() += 1;
    let honest = tamper == "none" && strats.iter().all(|&s| s == 0);
    if verbose {
        for (i, it) in items.iter().enumerate() { println!("item {i} [{}] {} oracle {}", it.cat, fmt_case(&it.case), pv[i].1); }
        println!("post [{}] {} oracle {}", post.cat, fmt_case(&post.case), ppost.1);
        for j in 0..recs.len() { println!("record {j} kind {} [{}] strategy {}", recs[j].kind, rec_cat[j], STRATS[strats[j]]); }
        println!("tamper {tamper}, {} hint bytes", hints.len());
    }
    // hinted pass
    unsafe { ANSWERS.clear(); }
    install(false, hints);
    let ev: Vec<(Vec<i32>, bool)> = items.iter().map(|it| eval(&cx.en, cx.ectx, &it.case)).collect();
    let answers: Vec<i32> = unsafe { core::mem::take(&mut ANSWERS) };
    let ok = finish();
    let epost = eval(&cx.en, cx.ectx, &post.case);
    let _ = env::take();
    if verbose { println!("answers {answers:?}\nfinish -> {ok}\npost engine {:?} libsecp {:?}", epost.0, ppost.0); }
    // stats + properties
    st.batches += 1; st.items += size as u64; st.records += recs.len() as u64; st.post += 1;
    if ok { st.ok += 1; }
    // invalid items the hinted path called valid (deferred): only finish() can refuse them
    let inv_acc = items.iter().enumerate().filter(|(i, _)| ev[*i].1 && !pv[*i].1).count() as u64;
    st.invalid_accepted_items += inv_acc;
    if inv_acc > 0 && !ok { st.batches_refused_by_finish += 1; }
    if honest { st.honest_batches += 1; if ok { st.honest_ok += 1; } }
    if answers.len() == recs.len() {
        for j in 0..recs.len() { st.strat.entry(STRATS[strats[j]]).or_default()[(answers[j].clamp(0, 2)) as usize] += 1; }
    } else {
        finding("record_count", &repro, format!("{} hook calls in the hinted pass, {} records in the collect pass", answers.len(), recs.len()), st);
    }
    for (i, it) in items.iter().enumerate() {
        let c = st.cat.entry(it.cat).or_default();
        c.n += 1; c.oracle_acc += pv[i].1 as u64;
        if ok && ev[i].1 { c.eng_acc_ok += 1; }
        if ok && ev[i] != pv[i] {
            c.s1 += 1;
            finding("S1_accepted_batch_with_wrong_verdict", &repro, format!("item {i} [{}] {} engine {:?} libsecp {:?}", it.cat, fmt_case(&it.case), ev[i].0, pv[i].0), st);
        }
        if pv[i].1 && !ev[i].1 {
            st.cat.entry(it.cat).or_default().s2 += 1;
            finding("S2_valid_refused", &repro, format!("item {i} [{}] {} engine {:?} libsecp {:?}", it.cat, fmt_case(&it.case), ev[i].0, pv[i].0), st);
        }
    }
    if epost != ppost {
        finding("S3_after_finish", &repro, format!("[{}] {} engine {:?} libsecp {:?}", post.cat, fmt_case(&post.case), epost.0, ppost.0), st);
    }
    if honest && (!ok || ev != pv) {
        finding("C1_honest_batch_refused", &repro, format!("{size} items, finish {ok}"), st);
    }
}

// ---------------- the MSM pass ----------------
type OP = k256::Secp256k1Point;
type OFr = k256::Secp256k1Scalar;
type OFq = k256::Secp256k1Coord;
fn to_op(a: &RA) -> OP {
    if aid(a) { return <OP as WeierstrassPoint>::IDENTITY; }
    let e = a.to_encoded_point(false);
    let (mut x, mut y): (B32, B32) = (e.x().unwrap().as_slice().try_into().unwrap(), e.y().unwrap().as_slice().try_into().unwrap());
    x.reverse(); y.reverse();
    unsafe { OP::from_xy_unchecked(OFq::from_le_bytes(&x).unwrap(), OFq::from_le_bytes(&y).unwrap()) }
}
fn to_ofr(s: &RS) -> OFr { let mut b = sb(s); b.reverse(); OFr::from_le_bytes(&b).unwrap() }
fn op_eq(got: &OP, want: &RA) -> bool {
    if aid(want) { return *got == <OP as WeierstrassPoint>::IDENTITY; }
    if *got == <OP as WeierstrassPoint>::IDENTITY { return false; }
    let e = want.to_encoded_point(false);
    let (mut x, mut y): (B32, B32) = (e.x().unwrap().as_slice().try_into().unwrap(), e.y().unwrap().as_slice().try_into().unwrap());
    x.reverse(); y.reverse();
    WeierstrassPoint::x(got).as_le_bytes() == &x[..] && WeierstrassPoint::y(got).as_le_bytes() == &y[..]
}
/// A scalar built window by window for window size c (digits at 0, half-1, half, half+1, 2^c-1, random), reduced mod n.
fn window_scalar(rng: &mut Rng, c: usize) -> RS {
    let mut v = [0u8; 32]; // little-endian
    let mut at = 0usize;
    let half = 1u64 << (c - 1);
    let top = 256 - rng.below(3) as usize * c.min(64); // sometimes stop short so the top window is partial
    while at < top {
        let d: u64 = match rng.below(6) { 0 => 0, 1 => half - 1, 2 => half, 3 => half + 1, 4 => (1u64 << c) - 1, _ => rng.next() & ((1u64 << c) - 1) };
        for b in 0..c { if at + b < 256 && (d >> b) & 1 == 1 { v[(at + b) / 8] |= 1 << ((at + b) % 8); } }
        at += c;
    }
    v.reverse();
    sc(&v)
}
#[derive(Default)]
struct MsmStat { runs: u64, points: u64, forced: u64, straus: u64, by_c: BTreeMap<usize, u64>, findings: u64 }
fn msm_once(iseed: u64, st: &mut MsmStat, verbose: bool) {
    let mut rng = Rng::new(iseed);
    let mode = MODE.load(Relaxed);
    let repro = format!("--repro msm {} {iseed:#x}", MODES[mode]);
    let top: usize = if mode == 1 { env!("HZ_MSM_TOP_OLD") } else { env!("HZ_MSM_TOP_SHIPPED") }.parse().unwrap();
    let n = match rng.below(100) { 0..=34 => 1 + rng.below(4), 35..=79 => 5 + rng.below(60), _ => 65 + rng.below(240) } as usize;
    let fc = if rng.chance(50) { 0 } else { 1 + rng.below(top as u64) as usize };
    let wc = if fc > 0 { fc } else { 1 + rng.below(16) as usize };
    let bases: Vec<RA> = (0..3).map(|_| rng.point()).collect();
    let mut pts: Vec<RA> = Vec::with_capacity(n);
    for i in 0..n {
        let b = *rng.pick(&bases);
        let pt = match rng.below(12) {
            0 => RA::IDENTITY,
            1 => g().to_affine(),
            2 => (-g()).to_affine(),
            3 => -b,
            4 => (RP::from(b) * RS::from(2u64 + rng.below(3))).to_affine(),
            5 | 6 if i > 0 => pts[rng.below(i as u64) as usize],
            7 if i > 0 => -pts[rng.below(i as u64) as usize],
            8 => b,
            _ => rng.point(),
        };
        pts.push(pt);
    }
    let scs: Vec<RS> = (0..n).map(|_| match rng.below(12) {
        0 => RS::ZERO, 1 => RS::ONE, 2 => -RS::ONE, 3 => -RS::from(2u64),
        4 => sc(&{ let mut b = [0u8; 32]; let k = rng.below(256) as usize; b[31 - k / 8] = 1 << (k % 8); b }),
        5 => sc(&{ let k = 1 + rng.below(255) as usize; let mut b = [0u8; 32]; for j in 0..k { b[31 - j / 8] |= 1 << (j % 8); } b }),
        6 => sc(&{ let mut b = [0u8; 32]; let w = rng.b32(); b[16..].copy_from_slice(&w[16..]); b }), // 128-bit (the batch weights)
        7 => RS::from(rng.below(1 << 16)),
        8 | 9 => window_scalar(&mut rng, wc),
        _ => rng.scalar(),
    }).collect();
    let want = pts.iter().zip(&scs).fold(RP::IDENTITY, |a, (p, s)| a + RP::from(*p) * s).to_affine();
    let ops: Vec<OP> = pts.iter().map(to_op).collect();
    let ofr: Vec<OFr> = scs.iter().map(to_ofr).collect();
    FORCE_C.store(fc, Relaxed);
    let got = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| if mode == 1 { msm_old::msm(&ofr, &ops) } else { msm_shipped::msm(&ofr, &ops) }));
    FORCE_C.store(0, Relaxed);
    st.runs += 1; st.points += n as u64; if fc > 0 { st.forced += 1; *st.by_c.entry(fc).or_default() += 1; }
    let live = pts.iter().filter(|p| !aid(p)).count();
    if live <= 4 { st.straus += 1; }
    if verbose { println!("n {n} (live {live}), forced c {fc}, window scalars at c {wc}"); }
    match got {
        Err(_) => { st.findings += 1; println!("FINDING\tMSM_panic\t{repro}\tn {n} forced c {fc}"); }
        Ok(gp) => if !op_eq(&gp, &want) { st.findings += 1; println!("FINDING\tMSM_wrong_sum\t{repro}\tn {n} (live {live}) forced c {fc}"); },
    }
}

// ---------------- driver ----------------
fn ctx() -> Ctx {
    let (en, pr) = (ffi::engine::lib(), ffi::pristine::lib());
    let ectx = unsafe { (en.context_create)(1) } as *const c_void;
    let pctx = unsafe { (pr.context_create)(1) } as *const c_void;
    Ctx { en, pr, ectx, pctx, ext: ext_points() }
}
fn worker(pass: &str, seed: u64, secs: f64, max_iters: u64, stop_first: bool) {
    let cx = ctx();
    let t = std::time::Instant::now();
    let (mut st, mut ms) = (Stats::default(), MsmStat::default());
    let mut it = 0u64;
    let mut first: Option<u64> = None;
    while t.elapsed().as_secs_f64() < secs && it < max_iters {
        let iseed = mix(seed, it);
        let before = st.findings + ms.findings;
        let r = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            if pass == "msm" { msm_once(iseed, &mut ms, false) } else { batch_once(&cx, iseed, &mut st, false) }
        }));
        if r.is_err() {
            println!("FINDING\tPANIC\t--repro {pass} {} {iseed:#x}\tthe iteration panicked (the worker stops: module statics are now unknown)", MODES[MODE.load(Relaxed)]);
            st.findings += 1; it += 1; first.get_or_insert(it);
            break;
        }
        it += 1;
        if st.findings + ms.findings > before { first.get_or_insert(it); if stop_first { break; } }
    }
    println!("ITERS\t{it}\t{:.1}\t{}", t.elapsed().as_secs_f64(), first.map(|f| f.to_string()).unwrap_or("-".into()));
    if pass == "msm" {
        println!("MSM\t{}\t{}\t{}\t{}\t{}", ms.runs, ms.points, ms.forced, ms.straus, ms.findings);
        for (c, k) in &ms.by_c { println!("MSMC\t{c}\t{k}"); }
        return;
    }
    println!("BATCH\t{}\t{}\t{}\t{}\t{}\t{}\t{}\t{}\t{}\t{}\t{}", st.batches, st.items, st.records, st.ok, st.honest_batches, st.honest_ok, st.oracle_disagree, st.post, st.findings, st.invalid_accepted_items, st.batches_refused_by_finish);
    for (k, c) in &st.cat { println!("CAT\t{k}\t{}\t{}\t{}\t{}\t{}\t{}", c.n, c.oracle_acc, c.eng_acc_ok, c.s1, c.s2, c.p0); }
    for (k, a) in &st.strat { println!("STRAT\t{k}\t{}\t{}\t{}", a[0], a[1], a[2]); }
    for (k, a) in &st.tamper { println!("TAMPER\t{k}\t{a}"); }
    println!("SIZES\t{}\t{}\t{}\t{}", st.sizes[0], st.sizes[1], st.sizes[2], st.sizes[3]);
}

fn main() {
    let a: Vec<String> = std::env::args().collect();
    let arg = |k: &str| a.iter().position(|x| x == k).map(|i| a[i + 1].clone());
    let mode_of = |s: &str| MODES.iter().position(|m| *m == s).unwrap_or_else(|| panic!("mode: one of {MODES:?}"));
    if let Some(i) = a.iter().position(|x| x == "--repro") {
        MODE.store(mode_of(&a[i + 2]), Relaxed);
        let s = u64::from_str_radix(a[i + 3].trim_start_matches("0x"), 16).unwrap();
        let cx = ctx();
        if a[i + 1] == "msm" { let mut ms = MsmStat::default(); msm_once(s, &mut ms, true); } else { let mut st = Stats::default(); batch_once(&cx, s, &mut st, true); }
        return;
    }
    let pass = arg("--pass").unwrap_or("batch".into());
    let mode = arg("--mode").unwrap_or("shipped".into());
    let seed = u64::from_str_radix(arg("--seed").unwrap_or("48415a594e430005".into()).trim_start_matches("0x"), 16).unwrap();
    let secs: f64 = arg("--secs").map(|s| s.parse().unwrap()).unwrap_or(60.0);
    let iters: u64 = arg("--iters").map(|s| s.parse().unwrap()).unwrap_or(u64::MAX);
    let stop_first = a.iter().any(|x| x == "--stop-on-first");
    MODE.store(mode_of(&mode), Relaxed);
    if let Some(i) = a.iter().position(|x| x == "--worker") {
        let w: u64 = a[i + 1].parse().unwrap();
        worker(&pass, mix(seed, 0xffff_0000 + w), secs, iters, stop_first);
        return;
    }
    // parent: fan out worker processes, merge their lines
    let jobs: usize = arg("--jobs").map(|s| s.parse().unwrap()).unwrap_or(8);
    let expect = a.iter().any(|x| x == "--expect-findings");
    let exe = std::env::current_exe().unwrap();
    let t = std::time::Instant::now();
    let base: Vec<String> = a[1..].iter().filter(|x| *x != "--expect-findings").cloned().collect();
    let kids: Vec<_> = (0..jobs).map(|w| std::process::Command::new(&exe).args(&base).args(["--worker", &w.to_string()])
        .stdout(std::process::Stdio::piped()).spawn().unwrap()).collect();
    let mut sums: BTreeMap<String, Vec<u64>> = BTreeMap::new();
    let (mut findings, mut oracle, mut iters_total, mut firsts, mut fkinds) = (Vec::new(), Vec::new(), 0u64, Vec::new(), BTreeMap::<String, u64>::new());
    for k in kids {
        let o = k.wait_with_output().unwrap();
        if !o.status.success() { findings.push(format!("a worker exited with {:?}", o.status)); }
        for l in String::from_utf8_lossy(&o.stdout).lines() {
            let f: Vec<&str> = l.split('\t').collect();
            match f[0] {
                "FINDING" => { *fkinds.entry(f[1].to_string()).or_default() += 1; findings.push(l.to_string()); }
                "ORACLE" => oracle.push(l.to_string()),
                "ITERS" => { iters_total += f[1].parse::<u64>().unwrap(); if f[3] != "-" { firsts.push(f[3].parse::<u64>().unwrap()); } }
                _ => {
                    let (key, nums) = if matches!(f[0], "CAT" | "STRAT" | "TAMPER" | "MSMC") { (format!("{}\t{}", f[0], f[1]), &f[2..]) } else { (f[0].to_string(), &f[1..]) };
                    let v: Vec<u64> = nums.iter().map(|x| x.parse().unwrap()).collect();
                    let s = sums.entry(key).or_insert_with(|| vec![0; v.len()]);
                    for (a, b) in s.iter_mut().zip(v) { *a += b; }
                }
            }
        }
    }
    let el = t.elapsed().as_secs_f64();
    println!("sigbatch fuzz: pass {pass}, mode {mode}, seed {seed:#x}, {jobs} workers, {el:.1} s wall, {iters_total} iterations");
    println!("libsecp v0.5.1 objects from: {}", include_str!(concat!(env!("OUT_DIR"), "/secp_source.txt")).trim());
    for (k, v) in &sums {
        let label = match k.split('\t').next().unwrap() {
            "BATCH" => "BATCH batches items records finish_ok honest_batches honest_ok oracle_disagree post_items findings invalid_items_passed_per_item batches_with_them_refused_by_finish",
            "CAT" => "CAT n oracle_acc engine_acc_in_ok_batch S1 S2 P0",
            "STRAT" => "STRAT hook_answer 0=fallback 1=deferred/valid 2=invalid",
            "TAMPER" => "TAMPER batches",
            "SIZES" => "SIZES 1-8 9-40 41-150 151-400",
            "MSM" => "MSM runs points forced_c straus(<=4 live) findings",
            "MSMC" => "MSMC forced c runs",
            _ => "",
        };
        println!("  {k:<44} {}   [{label}]", v.iter().map(|x| x.to_string()).collect::<Vec<_>>().join(" "));
    }
    println!("oracle disagreements (libsecp vs k256): {}", oracle.len());
    for l in oracle.iter().take(10) { println!("  {l}"); }
    println!("findings: {} {:?}", findings.len(), fkinds);
    for l in findings.iter().take(20) { println!("  {l}"); }
    if !firsts.is_empty() { firsts.sort(); println!("iterations to the first finding, per worker that found one: {firsts:?}"); }
    let pass_ok = if expect { !findings.is_empty() } else { findings.is_empty() && oracle.is_empty() };
    println!("RESULT: {}{}", if pass_ok { "PASS" } else { "FAIL" }, if expect { " (control: findings expected)" } else { "" });
    std::process::exit(if pass_ok { 0 } else { 1 });
}
