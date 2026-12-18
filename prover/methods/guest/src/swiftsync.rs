//! libzync EXPERIMENT — SwiftSync-style coin accounting in the aggregate, to MEASURE its cost.
//!
//! ⛔ Not sound on its own and not a design: it replaces the Utreexo inclusion checks and updates
//! with an ECMH running total, and SwiftSync's guarantee only exists once that total is checked
//! against the UTXO set at a handover height. This module does the per-block work only.
//!
//! Per block: every created coin is ADDED and every external coin spent is SUBTRACTED, one ECMH
//! operation each. In-block create-then-spend still cancels exactly as before. No inclusion proofs
//! are read or checked; the host strips them from the witness.
//!
//! ECMH point for a 32-byte coin leaf: try-and-increment, x = SHA-256(leaf || ctr). The host hints
//! the first ctr whose x is on the curve, its EVEN y, and for every smaller ctr a witness w with
//! w^2 == -(x^3 + 7). Because p = 3 mod 4, -1 is a non-residue, so that witness proves the skipped
//! x was NOT on the curve. x is fixed by the hash and y by its parity, so the map has exactly one
//! output per leaf, and the guest checks all of it.
//!
//! COLLECT mode adds nothing to the total, so a collect-mode aggregate must never commit a chain
//! state: `main.rs::aggregate` stops before its commit (review 2026-10-30).
//!
//! COLLECT mode (no hints yet): every leaf is logged as `ECMHREC <hex>`, in operation order.

use crate::batch_ecdsa::{neg_pt, Acc, Pt};
use alloc::vec::Vec;
use risc0_crypto::curves::secp256k1::Fq;
use risc0_crypto::BigInt;
use risc0_zkvm::guest::env;
use sha2::{Digest, Sha256};

static mut COLLECT: bool = false;
static mut HINTS: Vec<u8> = Vec::new();
static mut CUR: usize = 0;
static mut ACC: Acc = Acc::ID;
static mut ADDS: u32 = 0;
static mut SUBS: u32 = 0;

// EXPERIMENT (exp/salted-aggregate, never a product image): Ruben Somsen's deterministic-salt replacement for the ECMH,
// in its ZKP form (a grand product over a 256-bit prime field, the secp256k1 base field the guest already has).
// A coin entering the set multiplies NUM by (s - x), a coin leaving multiplies DEN by (s - x), x = the 32-byte leaf as
// a field element. Two sets are equal iff their products agree at a salt s fixed AFTER the data (Schwartz-Zippel:
// a false match has probability <= n / p ~ n / 2^256 per salt). The salt must be derived from everything that decides
// the result: the blocks (bound by their headers) and the coins spent (bound here by a running SHA-256 over every spent
// leaf, the transcript). Metering only: s is a fixed constant and the transcript digest is logged, not checked; a real
// design checks s == H(transcripts of every block) once, in the final join. No hints, no curve, no square roots.
#[cfg(feature = "exp-salted")]
const SALT_BE: [u8; 32] = *b"HAZYNC-EXP-SALTED-FIXED-SALT-v1!";
#[cfg(feature = "exp-salted")]
struct Salted { s: Fq, num: Fq, den: Fq, num2: Fq, den2: Fq, tr: Sha256 }
#[cfg(feature = "exp-salted")]
static mut SALTED: Option<Salted> = None;
#[cfg(feature = "exp-salted")]
fn salted() -> &'static mut Salted {
    unsafe {
        let p = &mut *core::ptr::addr_of_mut!(SALTED);
        if p.is_none() {
            let one = || Fq::from_u32(1);
            *p = Some(Salted { s: fe(&SALT_BE), num: one(), den: one(), num2: one(), den2: one(), tr: Sha256::new() });
        }
        p.as_mut().unwrap()
    }
}
/// A 32-byte record as a field element (a SHA-256 output is >= p with probability ~2^-224).
#[cfg(feature = "exp-salted")]
fn fe(b: &[u8; 32]) -> Fq { Fq::from_bigint(BigInt(be_to_limbs(b))).expect("salted: record >= p") }
/// (s - x)
#[cfg(feature = "exp-salted")]
fn term(st: &Salted, rec: &[u8; 32]) -> Fq { &st.s + &(-&fe(rec)) }

pub fn install(collect: bool, hints: Vec<u8>) {
    unsafe {
        COLLECT = collect;
        HINTS = hints;
        CUR = 0;
        ACC = Acc::ID;
        ADDS = 0;
        SUBS = 0;
        #[cfg(feature = "exp-salted")]
        { *core::ptr::addr_of_mut!(SALTED) = None; }
    }
}

fn be_to_limbs(b: &[u8]) -> [u32; 8] {
    let mut l = [0u32; 8];
    for k in 0..8 {
        l[k] = u32::from_be_bytes(b[28 - 4 * k..32 - 4 * k].try_into().unwrap());
    }
    l
}

fn x_for(leaf: &[u8; 32], ctr: u32) -> Fq {
    let mut m = [0u8; 36];
    m[..32].copy_from_slice(leaf);
    m[32..].copy_from_slice(&ctr.to_le_bytes());
    let h: [u8; 32] = Sha256::digest(m).into();
    // x >= p has probability ~2^-224; refusing it keeps the map single-valued.
    Fq::from_bigint(BigInt(be_to_limbs(&h))).expect("ECMH: hash >= p")
}

/// The leaf's ECMH point, every step checked. None in collect mode.
fn point(leaf: &[u8; 32]) -> Option<Pt> {
    unsafe {
        if COLLECT {
            let hex: alloc::string::String = leaf.iter().map(|b| alloc::format!("{b:02x}")).collect();
            env::log(&alloc::format!("ECMHREC {hex}"));
            return None;
        }
        let h = &*core::ptr::addr_of!(HINTS);
        let mut c = CUR;
        let ctr = u32::from_le_bytes(h[c..c + 4].try_into().expect("ECMH hints exhausted"));
        let y = Fq::from_bigint(BigInt(be_to_limbs(&h[c + 4..c + 36]))).expect("ECMH: y >= p");
        c += 36;
        let seven = Fq::from_u32(7);
        for k in 0..ctr {
            let x = x_for(leaf, k);
            let w = Fq::from_bigint(BigInt(be_to_limbs(&h[c..c + 32]))).expect("ECMH: w >= p");
            c += 32;
            let rhs = &(&(&x * &x) * &x) + &seven;
            assert!(&w * &w == -&rhs, "ECMH: bad non-residue witness");
        }
        CUR = c;
        let x = x_for(leaf, ctr);
        assert!(&y * &y == &(&(&x * &x) * &x) + &seven, "ECMH: hinted y is not on the curve");
        // ONE point per leaf: the root with even y. Both y and p - y satisfy the curve equation, so
        // without this a prover picks +P or -P per operation and can cancel a fake or repeated spend
        // (review 2026-10-30, found independently by two reviewers).
        assert!(y.as_bigint().0[0] & 1 == 0, "ECMH: hinted y must be the even root");
        let mut p: Pt = [0; 16];
        p[..8].copy_from_slice(&x.as_bigint().0);
        p[8..].copy_from_slice(&y.as_bigint().0);
        Some(p)
    }
}

/// A coin enters the set.
pub fn add(leaf: &[u8; 32]) {
    #[cfg(feature = "exp-salted")]
    { let st = salted(); st.num = &st.num * &term(st, leaf); unsafe { ADDS += 1 }; return; }
    #[allow(unreachable_code)]
    if let Some(p) = point(leaf) {
        unsafe { (*core::ptr::addr_of_mut!(ACC)).add(&p) };
    }
    unsafe { ADDS += 1 };
}

/// A coin leaves the set.
pub fn sub(leaf: &[u8; 32]) {
    #[cfg(feature = "exp-salted")]
    { let st = salted(); st.den = &st.den * &term(st, leaf); st.tr.update(leaf); unsafe { SUBS += 1 }; return; }
    #[allow(unreachable_code)]
    if let Some(p) = point(leaf) {
        unsafe { (*core::ptr::addr_of_mut!(ACC)).add(&neg_pt(&p)) };
    }
    unsafe { SUBS += 1 };
}

/// Design B (HANDOVER_DESIGN.md): this block's total starts from the previous chain state's, which the
/// aggregate verified recursively. Call once, after `install`. `set == 0` means the identity.
pub fn start(set: u32, p: &Pt) {
    // salted: the carried total is (NUM, DEN) in the 16 words; identity = (0, zeros) = (1, 1).
    #[cfg(feature = "exp-salted")]
    {
        assert!(set <= 1, "salted: live_set {set} is neither 0 nor 1");
        let st = salted();
        if set == 0 { assert!(*p == [0u32; 16], "salted: the identity carries nonzero words"); return; }
        let n = Fq::from_bigint(BigInt(p[..8].try_into().unwrap())).expect("salted: carried NUM >= p");
        let d = Fq::from_bigint(BigInt(p[8..].try_into().unwrap())).expect("salted: carried DEN >= p");
        assert!(d != Fq::from_u32(0) && n != Fq::from_u32(0), "salted: carried zero");
        st.num = n; st.den = d;
        return;
    }
    #[allow(unreachable_code)]
    {
    // The carried total is checked before it is used (review 11-14): from a recursive step it is a proven state's,
    // but a base step's anchor is the prover's. `set` is a flag, the identity carries zeros, and a point must be a
    // canonical curve point (coordinates below p, y^2 == x^3 + 7), as every point `add` and `sub` produce.
    assert!(set <= 1, "ECMH: live_set {set} is neither 0 nor 1");
    if set == 0 {
        assert!(*p == [0u32; 16], "ECMH: the identity carries a nonzero point");
        return;
    }
    let x = Fq::from_bigint(BigInt(p[..8].try_into().unwrap())).expect("ECMH: carried x >= p");
    let y = Fq::from_bigint(BigInt(p[8..].try_into().unwrap())).expect("ECMH: carried y >= p");
    assert!(&y * &y == &(&(&x * &x) * &x) + &Fq::from_u32(7), "ECMH: the carried total is not on the curve");
    unsafe { (*core::ptr::addr_of_mut!(ACC)).add(p) };
    }
}

/// The running total to commit: (0, zeros) for the identity, else (1, point).
pub fn total() -> (u32, Pt) {
    #[cfg(feature = "exp-salted")]
    {
        let st = salted();
        let mut p: Pt = [0; 16];
        p[..8].copy_from_slice(&st.num.as_bigint().0);
        p[8..].copy_from_slice(&st.den.as_bigint().0);
        return (1, p);
    }
    #[allow(unreachable_code)]
    match unsafe { (*core::ptr::addr_of!(ACC)).get() } {
        Some(p) => (1, *p),
        None => (0, [0; 16]),
    }
}

/// True in collect mode (no ECMH hints): the total is NOT maintained.
pub fn collecting() -> bool {
    unsafe { COLLECT }
}

// EXPERIMENT (exp/ruben-aggregate, never a product image): a SECOND ECMH over the coins' log positions, for the cost of
// Ruben Somsen's tree-less layout (a data ECMH + a positions ECMH per block). Same map, same hint stream (the host
// appends the position hints after the data ones), its own accumulator. Not committed: logged by report2.
#[cfg(feature = "exp-ruben")]
static mut ACC2: Acc = Acc::ID;
#[cfg(feature = "exp-ruben")]
pub fn add2(rec: &[u8; 32]) {
    #[cfg(feature = "exp-salted")]
    { let st = salted(); st.num2 = &st.num2 * &term(st, rec); return; }
    #[allow(unreachable_code)]
    if let Some(p) = point(rec) { unsafe { (*core::ptr::addr_of_mut!(ACC2)).add(&p) }; }
}
#[cfg(feature = "exp-ruben")]
pub fn sub2(rec: &[u8; 32]) {
    #[cfg(feature = "exp-salted")]
    { let st = salted(); st.den2 = &st.den2 * &term(st, rec); st.tr.update(rec); return; }
    #[allow(unreachable_code)]
    if let Some(p) = point(rec) { unsafe { (*core::ptr::addr_of_mut!(ACC2)).add(&neg_pt(&p)) }; }
}
#[cfg(feature = "exp-ruben")]
pub fn report2() {
    let x = unsafe { (*core::ptr::addr_of!(ACC2)).get().map(|p| p[7]).unwrap_or(0) };
    env::log(&alloc::format!("exp-ruben: positions ECMH acc_x_top_word={x:08x}"));
}

pub fn report() {
    #[cfg(feature = "exp-salted")]
    {
        let st = salted();
        let t: [u8; 32] = st.tr.clone().finalize().into();
        env::log(&alloc::format!("salted: adds={} subs={} transcript={:02x}{:02x}{:02x}{:02x} num_top={:08x} den_top={:08x}",
            unsafe { ADDS }, unsafe { SUBS }, t[0], t[1], t[2], t[3], st.num.as_bigint().0[7], st.den.as_bigint().0[7]));
        return;
    }
    #[allow(unreachable_code)]
    let (adds, subs, collect) = unsafe { (ADDS, SUBS, COLLECT) };
    let acc = unsafe { &*core::ptr::addr_of!(ACC) };
    let x = acc.get().map(|p| p[7]).unwrap_or(0);
    env::log(&alloc::format!(
        "swiftsync: adds={adds} subs={subs} collect={collect} acc_x_top_word={x:08x}"));
}
