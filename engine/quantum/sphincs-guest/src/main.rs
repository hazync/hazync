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

openvm::entry!(main);

pub const MODE_SHA_BENCH: u32 = 10;
pub const MODE_SLHDSA_VERIFY: u32 = 20;

static mut EMIT: bool = false;

pub fn main() {
    let mode: u32 = openvm::io::read();
    // 1 = an execute pass that prints the journal for the host; proving runs pass 0 (same journal).
    let emit: u32 = openvm::io::read();
    unsafe { EMIT = emit == 1 };
    match mode {
        MODE_SHA_BENCH => sha_bench(),
        MODE_SLHDSA_VERIFY => panic!("slh-dsa verify: M2, not yet implemented"),
        _ => panic!("unknown mode {mode}"),
    }
}

/// n chained single-block SHA256 compressions: d <- sha256(d), n times, from a fixed seed.
/// A 32-byte input pads to one 64-byte block, so each iteration is exactly one compression.
fn sha_bench() {
    let n: u32 = openvm::io::read();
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
