//! OpenVM replacement for prover/methods/guest/src/batch_ecdsa.rs: SAME public items (HINT_BYTES, install, finish, Pt,
//! Acc, neg_pt), SAME hint layout (u32 valid, R.x BE, R.y BE), the product's transcript ("libzync/batch-sig/v2", count,
//! every tuple u1, u2, Q.x, Q.y, R.x, R.y as little-endian bytes, every kind), the product's acceptance tests (R a
//! NON-identity curve point, then accept_r) and batch equation Σ z·u2·Q − Σ z·R + (Σ z·u1)·G == O, keys merged.
//! Until review round 1 (27.11.2026) R.y was missing from the transcript and R could be the identity: R1-3 #1, #2.
//! Group arithmetic on OpenVM's secp256k1 extension instead of risc0 bigint2 circuits. A call with no valid hint is
//! checked DIRECTLY (u1·G + u2·Q) and returns 1 (valid) / 2 (invalid) — the libsecp hook (bench/ovm-secp/apply_hook.py)
//! maps 2 to libsecp's own "invalid".
use alloc::vec::Vec;
use k256::{Secp256k1Coord as Fq, Secp256k1Point as P, Secp256k1Scalar as Fr};
use openvm_algebra_guest::{DivUnsafe, IntMod, Reduce};
use openvm_ecc_guest::{weierstrass::WeierstrassPoint, CyclicGroup, Group};

#[path = "msm_ovm.rs"]
mod msm;
use risc0_zkvm::guest::env;
use sha2::{Digest, Sha256};

pub const HINT_BYTES: usize = 68;
/// x then y, 8 little-endian limbs each (libsecp's layout), as Hazync's Pt.
pub type Pt = [u32; 16];

struct Deferred { u1: Fr, u2: Fr, q: P, r: P, raw: [u8; 192], kind: u32 }
static mut COLLECT: bool = false;
static mut HINTS: Vec<u8> = Vec::new();
static mut NEXT: usize = 0;
static mut FALLBACK: u32 = 0;
static mut DEFERRED: Vec<Deferred> = Vec::new();

pub fn install(collect: bool, hints: Vec<u8>) {
    // A second install before finish() would drop pending checks that already told Core "valid" (Fable f1 L3).
    assert!(unsafe { (*core::ptr::addr_of!(DEFERRED)).is_empty() }, "batch ECDSA: install() with checks still pending");
    unsafe { DEFERRED = Vec::with_capacity(hints.len() / HINT_BYTES); COLLECT = collect; HINTS = hints; NEXT = 0; FALLBACK = 0; }
}
// The guest is little-endian (riscv32): 8 little-endian limbs ARE their 32 little-endian bytes.
const _: () = assert!(cfg!(target_endian = "little"));
fn le(l: &[u32; 8]) -> [u8; 32] { unsafe { core::mem::transmute::<[u32; 8], [u8; 32]>(*l) } }
fn be_to_le(b: &[u8]) -> [u8; 32] { let mut o = [0u8; 32]; for k in 0..32 { o[k] = b[31 - k]; } o }
fn limbs(b: &[u8]) -> [u32; 8] { let a: [u8; 32] = b.try_into().unwrap(); unsafe { core::mem::transmute::<[u8; 32], [u32; 8]>(a) } }
fn accept_r(kind: i32, xb: &[u8], yb: &[u8], r_s: &Fr, r_le: &[u8; 32]) -> bool {
    match kind {
        0 => Fr::reduce_le_bytes(xb) == *r_s,
        1 => xb == &r_le[..] && yb[0] & 1 == 0,
        3 | 4 => xb == &r_le[..] && (yb[0] & 1) as i32 == kind - 3,
        _ => false,
    }
}

#[no_mangle]
pub unsafe extern "C" fn hazync_batch_defer(kind: i32, u1: *const u32, u2: *const u32, qx: *const u32, qy: *const u32, r: *const u32) -> i32 {
    let rd = |p: *const u32| -> [u32; 8] { core::slice::from_raw_parts(p, 8).try_into().unwrap() };
    let (u1l, u2l, qxl, qyl, rl) = (rd(u1), rd(u2), rd(qx), rd(qy), rd(r));
    let (mut a, mut b) = (Fr::from_le_bytes_unchecked(&le(&u1l)), Fr::from_le_bytes_unchecked(&le(&u2l)));
    let rr_s = Fr::from_le_bytes_unchecked(&le(&rl));
    let mut kind = kind;
    // s != 0 here: libsecp refuses r = 0 or s = 0 before the hook (secp-0201); OpenVM's div of 0 by 0 is unconstrained
    // (review R3-1 #1, msm_ovm.rs INVARIANTS)
    if kind == 2 { let s = b.clone(); a = a.div_unsafe(&s); b = rr_s.clone().div_unsafe(&s); kind = 0; }
    if COLLECT {
        // The line is built in a buffer on the stack, not with format!: Rust's heap is the guest's bump allocator, which
        // never frees, and the per-byte Strings of the old line kept ~3 KB per verify, ~0.55-0.6 MB per heavy input of the
        // worst-case block (191 verifies each; hazync#833). The same bytes: BATCHREC<kind> <u1><u2><qx><qy><r>, each
        // field 64 lowercase hex digits, most significant first.
        const HEX: &[u8; 16] = b"0123456789abcdef";
        let mut line = [0u8; 10 + 5 * 64];
        line[..8].copy_from_slice(b"BATCHREC");
        let k = u8::try_from(kind).ok().filter(|k| *k < 10).expect("batch: a signature kind is one digit");
        line[8] = b'0' + k;
        line[9] = b' ';
        let mut at = 10;
        for f in [a.as_le_bytes(), b.as_le_bytes(), &le(&qxl)[..], &le(&qyl)[..], &le(&rl)[..]] {
            for x in f.iter().rev() {
                line[at] = HEX[(x >> 4) as usize];
                line[at + 1] = HEX[(x & 15) as usize];
                at += 2;
            }
        }
        debug_assert!(at == line.len());
        env::log(core::str::from_utf8(&line[..at]).expect("ascii"));
        return 0;
    }
    let i = NEXT; NEXT += 1;
    let h = &*core::ptr::addr_of!(HINTS);
    let (qxb, qyb) = (le(&qxl), le(&qyl));
    let (Some(qxf), Some(qyf)) = (Fq::from_le_bytes(&qxb), Fq::from_le_bytes(&qyb)) else { FALLBACK += 1; return 0; };
    let q = unsafe { P::from_xy_unchecked(qxf, qyf) };   // libsecp parsed and validated Q
    if (i + 1) * HINT_BYTES > h.len() || u32::from_le_bytes(h[i*HINT_BYTES..i*HINT_BYTES+4].try_into().unwrap()) != 1 {
        FALLBACK += 1;
        for v in [&a, &b] { v.assert_reduced(); }
        let rp = msm::msm(&[a.clone(), b.clone()], &[<P as CyclicGroup>::GENERATOR, q]);
        if rp == <P as Group>::IDENTITY { return 2; }
        // the curve chip's output limbs are compared raw (x to libsecp's r, y's parity): reduced first (review R4-4
        // I-2 / R4-6 F4: OpenVM does not force an IntMod's representation to be canonical during execution)
        rp.x().assert_reduced(); rp.y().assert_reduced();
        return if accept_r(kind, rp.x().as_le_bytes(), rp.y().as_le_bytes(), &rr_s, &le(&rl)) { 1 } else { 2 };
    }
    let rec = &h[i*HINT_BYTES+4..(i+1)*HINT_BYTES];
    let (Some(x), Some(y)) = (Fq::from_le_bytes(&be_to_le(&rec[..32])), Fq::from_le_bytes(&be_to_le(&rec[32..]))) else { FALLBACK += 1; return 0; };
    // a NON-identity curve point (review R1-3 #1: from_xy maps (0,0) to the identity, which the MSM drops: a forged
    // BIP340 signature with r = 0 would then pass); the product checks y^2 == x^3 + 7 by hand (batch_ecdsa.rs)
    let Some(rp) = P::from_xy_nonidentity(x.clone(), y.clone()) else { FALLBACK += 1; return 0; };
    if !accept_r(kind, x.as_le_bytes(), y.as_le_bytes(), &rr_s, &le(&rl)) { FALLBACK += 1; return 0; }
    // the product's transcript bytes: u1, u2, Q.x, Q.y, R.x, R.y (review R1-3 #2: without R.y the prover chose +/-R for
    // ECDSA after the weights were fixed)
    // a and b (for kind 2 the div_unsafe outputs e/s, r/s) enter the transcript as raw limbs: reduced first (review
    // R4-4 I-2 / R4-6 F4)
    a.assert_reduced(); b.assert_reduced();
    let mut raw = [0u8; 192];
    raw[..32].copy_from_slice(a.as_le_bytes()); raw[32..64].copy_from_slice(b.as_le_bytes());
    raw[64..96].copy_from_slice(&qxb); raw[96..128].copy_from_slice(&qyb); raw[128..160].copy_from_slice(x.as_le_bytes()); raw[160..].copy_from_slice(y.as_le_bytes());
    (*core::ptr::addr_of_mut!(DEFERRED)).push(Deferred { u1: a, u2: b, q, r: rp, raw, kind: kind as u32 });
    1
}

pub fn finish() -> bool {
    let (collect, d) = unsafe { (COLLECT, core::mem::take(&mut *core::ptr::addr_of_mut!(DEFERRED))) };
    // no hint outlives the batch it was installed for (review R4-6 F3): a hinted call after this one would be pushed
    // into a DEFERRED nothing checks; with HINTS empty every later call takes the direct check (or libsecp's)
    unsafe { HINTS = Vec::new(); NEXT = 0; }
    if collect { env::log("batch: collect mode, every verify ran in libsecp"); return true; }
    let n = d.len();
    let mut h = Sha256::new();
    h.update(b"libzync/batch-sig/v2"); h.update((n as u32).to_le_bytes());
    for x in &d { h.update(&x.raw[..]); } for x in &d { h.update(x.kind.to_le_bytes()); }
    let seed = h.finalize();
    // z_i from the transcript, in tuple order (unchanged); keys merged by their raw x||y as before, through a sorted
    // index instead of a BTreeMap (the sum is the same in any order; the map moved 160-byte entries on every insert).
    let mut pts: Vec<P> = Vec::with_capacity(n + n / 2 + 1);
    let mut scs: Vec<Fr> = Vec::with_capacity(n + n / 2 + 1);
    let mut zu2: Vec<Fr> = Vec::with_capacity(n);
    let mut g = Fr::ZERO;
    let mut zh = [0u8; 32];
    for (i, x) in d.iter().enumerate() {
        if i % 2 == 0 { let mut m = [0u8; 36]; m[..32].copy_from_slice(&seed); m[32..].copy_from_slice(&((i / 2) as u32).to_le_bytes()); zh = Sha256::digest(m); }
        let mut zb = [0u8; 32];
        zb[..16].copy_from_slice(if i % 2 == 0 { &zh[..16] } else { &zh[16..] });
        let z = Fr::from_le_bytes_unchecked(&zb);
        g = g + &z * &x.u1;
        zu2.push(&z * &x.u2);
        pts.push(-&x.r); scs.push(z);
    }
    fn key(d: &[Deferred], i: u32) -> &[u8] { &d[i as usize].raw[64..128] }
    let mut idx: Vec<u32> = (0..n as u32).collect();
    idx.sort_unstable_by(|&a, &b| key(&d, a).cmp(key(&d, b)));
    let mut k = 0;
    while k < n {
        let (first, mut s) = (idx[k], zu2[idx[k] as usize].clone());
        k += 1;
        while k < n && key(&d, idx[k]) == key(&d, first) { s = &s + &zu2[idx[k] as usize]; k += 1; }
        pts.push(d[first as usize].q.clone()); scs.push(s);
    }
    pts.push(<P as CyclicGroup>::GENERATOR); scs.push(g);
    for s in &scs { s.assert_reduced(); }
    let fb = unsafe { FALLBACK };
    let ok = n == 0 || msm::msm(&scs, &pts) == <P as Group>::IDENTITY;
    env::log(&alloc::format!("batch: deferred={n} fallback={fb} ok={ok}"));
    ok
}

// ---- the point accumulator the live-coin hash (swiftsync.rs) uses ----
fn to_p(p: &Pt) -> P {
    let mut x = [0u32; 8]; let mut y = [0u32; 8]; x.copy_from_slice(&p[..8]); y.copy_from_slice(&p[8..]);
    unsafe { P::from_xy_unchecked(Fq::from_le_bytes(&le(&x)).expect("Pt x"), Fq::from_le_bytes(&le(&y)).expect("Pt y")) }
}
fn from_p(p: &P) -> Pt {
    let mut o = [0u32; 16]; o[..8].copy_from_slice(&limbs(p.x().as_le_bytes())); o[8..].copy_from_slice(&limbs(p.y().as_le_bytes())); o
}
pub fn neg_pt(p: &Pt) -> Pt { from_p(&-to_p(p)) }
/// Running sum of points; `get` is None at the identity. The sum is kept as a curve point and added to in place (a
/// complete addition, so cancelling to the identity is exact); its limbs are written only when `get` reads them.
pub struct Acc { p: P, cache: core::cell::UnsafeCell<Pt> }
impl Acc {
    pub const ID: Acc = Acc { p: <P as WeierstrassPoint>::IDENTITY, cache: core::cell::UnsafeCell::new([0; 16]) };
    pub fn get(&self) -> Option<&Pt> {
        if self.p == <P as Group>::IDENTITY { return None; }
        // SAFETY: the guest is single-threaded and no reference from an earlier `get` outlives the borrow of self.
        unsafe { *self.cache.get() = from_p(&self.p); Some(&*self.cache.get()) }
    }
    pub fn add(&mut self, q: &Pt) {
        self.p.add_assign_impl::<true>(&to_p(q));
    }
}
