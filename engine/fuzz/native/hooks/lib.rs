//! The Rust symbols the engine guest's C/C++ links against, for the native harnesses: hazync_batch_defer (the shipped
//! batch module; no hints are ever installed here, so every signature check takes its DIRECT path, u1·G + u2·Q then
//! accept_r, as engine/guest/difftest), hz_fe_sqrt (edits.py's text), zkvm_sha256_impl (OpenVM's SHA-256 extension:
//! RustCrypto's FIPS 180-4 compression on the same native-word state).
#![allow(dead_code, static_mut_refs, clippy::all)]
extern crate alloc;
mod batch { include!(concat!(env!("OUT_DIR"), "/batch.rs")); }
mod sqrt { include!(concat!(env!("OUT_DIR"), "/hz_fe_sqrt.rs")); }
pub use batch::hazync_batch_defer;

/// OpenVM's hinted Sqrt off the zkVM: a^((p+1)/4) on OpenVM's Fq, Some iff its square is a.
pub fn host_sqrt(a: &k256::Secp256k1Coord) -> Option<k256::Secp256k1Coord> {
    use openvm_algebra_guest::IntMod;
    const E: [u8; 32] = [0x3f, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff,
                         0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xff, 0xbf, 0xff, 0xff, 0x0c];
    let mut y = k256::Secp256k1Coord::ONE;
    for byte in E { for k in (0..8).rev() { y = &y * &y; if (byte >> k) & 1 == 1 { y = &y * a; } } }
    if &(&y * &y) == a { Some(y) } else { None }
}
#[no_mangle]
pub unsafe extern "C" fn zkvm_sha256_impl(state: *const u8, input: *const u8, output: *mut u8) {
    let mut s = [0u32; 8];
    for k in 0..8 { s[k] = u32::from_ne_bytes(core::slice::from_raw_parts(state.add(4 * k), 4).try_into().unwrap()); }
    let blk = realsha2::digest::generic_array::GenericArray::clone_from_slice(core::slice::from_raw_parts(input, 64));
    realsha2::compress256(&mut s, &[blk]);
    for k in 0..8 { core::ptr::copy_nonoverlapping(s[k].to_ne_bytes().as_ptr(), output.add(4 * k), 4); }
}
