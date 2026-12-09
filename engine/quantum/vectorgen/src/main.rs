//! Generate a SLH-DSA-SHA2-128s test vector with the independent `fips205` crate, for validating
//! our own OpenVM verifier (engine/quantum/sphincs-guest). Writes `vector.bin`:
//!   pk (32) || msg_len (u32 LE) || msg || sig (7856)
//! and prints the lengths. Host-native build only.
use std::io::Write;

use fips205::slh_dsa_sha2_128s as slh;
use fips205::traits::{SerDes, Signer, Verifier};

fn main() {
    let msg = b"hazync quantum M2: SLH-DSA-SHA2-128s verifier measurement vector";

    let (pk, sk) = slh::try_keygen().expect("keygen");
    // ctx = empty; hedged = false => deterministic signature (reproducible vector).
    let sig = sk.try_sign(msg, b"", false).expect("sign");

    // sanity: the reference verifier must accept its own signature
    assert!(pk.verify(msg, &sig, b""), "reference verify failed");

    let pk_bytes = pk.into_bytes();
    eprintln!("pk  = {} bytes", pk_bytes.len());
    eprintln!("sig = {} bytes", sig.len());
    eprintln!("msg = {} bytes", msg.len());

    let out = std::env::args().nth(1).unwrap_or_else(|| "vector.bin".to_string());
    let mut f = std::fs::File::create(&out).expect("create vector.bin");
    f.write_all(&pk_bytes).unwrap();
    f.write_all(&(msg.len() as u32).to_le_bytes()).unwrap();
    f.write_all(msg).unwrap();
    f.write_all(&sig).unwrap();
    eprintln!("wrote {out}: {} bytes total", pk_bytes.len() + 4 + msg.len() + sig.len());
}
