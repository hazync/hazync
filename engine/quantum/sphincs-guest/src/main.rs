//! Hazync `quantum` measurement guest (OpenVM 2.1): proving cost of a hash-based signature verifier.
//!
//! Modes (read as the first stream word, then an `emit` word, as the engine's other guests do):
//!   10 SHA_BENCH      — read n (u32); do n chained SHA256 compressions; commit the final digest.
//!                       Diff the instruction counts of two n to get the marginal cost per compression,
//!                       free of fixed overhead. (M1: the SHA256 precompile baseline.)
//!   20 SLHDSA_VERIFY  — verify one SLH-DSA-SHA2-128s signature (M2, not yet implemented).
//!
//! Every mode reveals sha256(journal) as its 32 public-value bytes, like engine/selftest-guest.
#![cfg_attr(target_os = "zkvm", no_main)]
#![cfg_attr(target_os = "zkvm", no_std)]

extern crate alloc;

use alloc::vec::Vec;

mod p521;
mod secp256k1;
mod shrincs;
mod shrincs_sl;
mod slhdsa;

openvm::entry!(main);

pub const MODE_SHA_BENCH: u32 = 10;
pub const MODE_SLHDSA_VERIFY: u32 = 20;
pub const MODE_SHRINCS_VERIFY: u32 = 30;
pub const MODE_SHRINCS_SL_VERIFY: u32 = 40;
pub const MODE_SHRINCS_SL_BLOCK: u32 = 41;
pub const MODE_P521_VERIFY: u32 = 50;
pub const MODE_SECP_SCHNORR: u32 = 60;

static mut EMIT: bool = false;

/// The engine's execute/prove convention (host/src/stream.rs): StdIn carries two byte blobs —
/// chunk 0 = control (flags LE u32: bit0 emit, bit1 dry; then a u32 count and that many 32-byte
/// child commitments), chunk 1 = the stream (this guest's own input bytes). We have no children,
/// so we read the control only for the emit flag, then parse our stream: mode (LE u32) then args.
pub fn main() {
    let control = openvm::io::read_vec();
    let flags = u32::from_le_bytes(control[0..4].try_into().unwrap());
    unsafe { EMIT = (flags & 1) == 1 };

    let stream = openvm::io::read_vec();
    let mode = u32::from_le_bytes(stream[0..4].try_into().unwrap());
    let args = &stream[4..];
    match mode {
        MODE_SHA_BENCH => sha_bench(args),
        MODE_SLHDSA_VERIFY => slhdsa_verify(args),
        MODE_SHRINCS_VERIFY => shrincs_verify(args),
        MODE_SHRINCS_SL_VERIFY => shrincs_sl_verify(args),
        MODE_SHRINCS_SL_BLOCK => shrincs_sl_block(args),
        MODE_P521_VERIFY => p521_verify(args),
        MODE_SECP_SCHNORR => secp_schnorr(args),
        _ => panic!("unknown mode {mode}"),
    }
}

/// args = repeat (LE u32) ‖ pk (48) ‖ ctx_len (u8) ‖ ctx ‖ msg_len (LE u32) ‖ msg ‖ sig_len (LE u32) ‖ sig.
/// Verifies the stateful SHRINCS signature `repeat` times; commits a 1-byte journal of the last result.
/// repeat>1 is for the MARGINAL cost: diff the execute cost of two repeat values, free of fixed overhead.
fn shrincs_verify(args: &[u8]) {
    let repeat = u32::from_le_bytes(args[0..4].try_into().unwrap()).max(1);
    let args = &args[4..];
    let pk = &args[0..48];
    let mut p = 48;
    let ctx_len = args[p] as usize;
    p += 1;
    let ctx = &args[p..p + ctx_len];
    p += ctx_len;
    let msg_len = u32::from_le_bytes(args[p..p + 4].try_into().unwrap()) as usize;
    p += 4;
    let msg = &args[p..p + msg_len];
    p += msg_len;
    let sig_len = u32::from_le_bytes(args[p..p + 4].try_into().unwrap()) as usize;
    p += 4;
    let sig = &args[p..p + sig_len];

    let mut ok = false;
    for _ in 0..repeat {
        ok = shrincs::verify_stateful(pk, msg, ctx, sig);
        core::hint::black_box(ok);
    }
    commit_journal(&[ok as u8]);
}

/// Same arg layout as `shrincs_verify`, but the stateless (SLH-DSA) path. repeat for marginal cost.
fn shrincs_sl_verify(args: &[u8]) {
    let repeat = u32::from_le_bytes(args[0..4].try_into().unwrap()).max(1);
    let args = &args[4..];
    let pk = &args[0..48];
    let mut p = 48;
    let ctx_len = args[p] as usize;
    p += 1;
    let ctx = &args[p..p + ctx_len];
    p += ctx_len;
    let msg_len = u32::from_le_bytes(args[p..p + 4].try_into().unwrap()) as usize;
    p += 4;
    let msg = &args[p..p + msg_len];
    p += msg_len;
    let sig_len = u32::from_le_bytes(args[p..p + 4].try_into().unwrap()) as usize;
    p += 4;
    let sig = &args[p..p + sig_len];

    let mut ok = false;
    for _ in 0..repeat {
        ok = shrincs_sl::verify_stateless(pk, msg, ctx, sig);
        core::hint::black_box(ok);
    }
    commit_journal(&[ok as u8]);
}

/// args = repeat (LE u32) ‖ pubkey(66) ‖ msg_len (LE u32) ‖ msg ‖ sig(132). Verifies `repeat` times.
fn p521_verify(args: &[u8]) {
    let repeat = u32::from_le_bytes(args[0..4].try_into().unwrap()).max(1);
    let a = &args[4..];
    let pubkey = &a[0..66];
    let mut p = 66;
    let msg_len = u32::from_le_bytes(a[p..p + 4].try_into().unwrap()) as usize;
    p += 4;
    let msg = &a[p..p + msg_len];
    p += msg_len;
    let sig = &a[p..p + 132];
    let mut ok = false;
    for _ in 0..repeat {
        ok = p521::verify_schnorr(pubkey, sig, msg);
        core::hint::black_box(ok);
    }
    commit_journal(&[ok as u8]);
}

/// args = repeat (LE u32) ‖ px(32) ‖ msg_len (LE u32) ‖ msg ‖ sig(64). Verifies `repeat` times.
fn secp_schnorr(args: &[u8]) {
    let repeat = u32::from_le_bytes(args[0..4].try_into().unwrap()).max(1);
    let a = &args[4..];
    let px = &a[0..32];
    let mut p = 32;
    let msg_len = u32::from_le_bytes(a[p..p + 4].try_into().unwrap()) as usize;
    p += 4;
    let msg = &a[p..p + msg_len];
    p += msg_len;
    let sig = &a[p..p + 64];
    let mut ok = false;
    for _ in 0..repeat {
        ok = secp256k1::verify_bip340(px, sig, msg);
        core::hint::black_box(ok);
    }
    commit_journal(&[ok as u8]);
}

/// A real block's signature workload: count (LE u32) then that many records
/// [pk(48) ‖ msg(32) ‖ sig_len(LE u32) ‖ sig]. All verified with empty ctx (P2MR signs
/// the bare sighash). Commits the number that verified (LE u32) so the block check is in-VM.
fn shrincs_sl_block(args: &[u8]) {
    let n = u32::from_le_bytes(args[0..4].try_into().unwrap());
    let mut p = 4usize;
    let mut passed: u32 = 0;
    for _ in 0..n {
        let pk = &args[p..p + 48];
        p += 48;
        let msg = &args[p..p + 32];
        p += 32;
        let sig_len = u32::from_le_bytes(args[p..p + 4].try_into().unwrap()) as usize;
        p += 4;
        let sig = &args[p..p + sig_len];
        p += sig_len;
        if shrincs_sl::verify_stateless(pk, msg, &[], sig) {
            passed += 1;
        }
    }
    commit_journal(&passed.to_le_bytes());
}

/// args = the vector: pk (32) ‖ msg_len (LE u32) ‖ msg ‖ sig (7856).
/// Commits a 1-byte journal: 01 = signature accepted, 00 = rejected.
fn slhdsa_verify(args: &[u8]) {
    let pk = &args[0..slhdsa::PK_LEN];
    let mut p = slhdsa::PK_LEN;
    let msg_len = u32::from_le_bytes(args[p..p + 4].try_into().unwrap()) as usize;
    p += 4;
    let msg = &args[p..p + msg_len];
    p += msg_len;
    let sig = &args[p..p + slhdsa::SIG_LEN];

    let ok = slhdsa::verify(pk, msg, sig);
    commit_journal(&[ok as u8]);
}

/// n chained single-block SHA256 compressions: d <- sha256(d), n times, from a fixed seed.
/// A 32-byte input pads to one 64-byte block, so each iteration is exactly one compression.
/// args = n (LE u32).
fn sha_bench(args: &[u8]) {
    let n = u32::from_le_bytes(args[0..4].try_into().unwrap());
    let mut d = [0u8; 32];
    for i in 0..n {
        d = sha256(&d);
        core::hint::black_box(i);
    }
    let mut j = alloc::vec::Vec::with_capacity(36);
    j.extend_from_slice(&n.to_le_bytes());
    j.extend_from_slice(&d);
    commit_journal(&j);
}

pub fn sha256(b: &[u8]) -> [u8; 32] {
    let mut h = openvm_sha2::Sha256::new();
    h.update(b);
    h.finalize()
}

/// Reveal sha256(journal) as the proof's public values; optionally print the journal (emit pass).
pub fn commit_journal(journal: &[u8]) {
    openvm::io::reveal_bytes32(sha256(journal));
    if unsafe { EMIT } {
        const HEX: &[u8; 16] = b"0123456789abcdef";
        let mut s = alloc::string::String::with_capacity(5 + 2 * journal.len());
        s.push_str("HZJ:");
        for b in journal {
            s.push(HEX[(b >> 4) as usize] as char);
            s.push(HEX[(b & 15) as usize] as char);
        }
        s.push('\n');
        openvm::io::print(s);
    }
}
