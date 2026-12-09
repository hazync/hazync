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

openvm::entry!(main);

pub const MODE_SHA_BENCH: u32 = 10;
pub const MODE_SLHDSA_VERIFY: u32 = 20;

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
        MODE_SLHDSA_VERIFY => panic!("slh-dsa verify: M2, not yet implemented"),
        _ => panic!("unknown mode {mode}"),
    }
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
