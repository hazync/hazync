//! ⚠ GUEST-COMPILED CRATE — editing this file changes the image id (it is #[path]-included into the guest).
//! The spent-scripts stream of a transaction split across chunks (hazync#816), hashed in pieces.
//!
//! A chunk receives only its own inputs' scriptPubKeys. BIP341's `sha_scriptpubkeys` is ONE SHA-256 over every
//! input's serialized scriptPubKey, in input order:
//!
//! ```text
//! S = CompactSize(len(spk_0)) || spk_0 || CompactSize(len(spk_1)) || spk_1 || ...      sha_scriptpubkeys = SHA-256(S)
//! ```
//!
//! (Core's `GetSpentScriptsSHA256`.) So each run of a split transaction absorbs only its own inputs' part of S into a
//! SHA-256 state it is given and hands the state on: the run owning input 0 starts from the empty state, every later
//! run starts from the state the previous run ended with (the aggregate checks that, word for word), and the run owning
//! the last input finalizes it. The state is the compression state, the bytes absorbed so far and the bytes of the
//! last incomplete block, so the pieces hash exactly S, whatever the boundaries.
//!
//! [`SpkChain::to_words`] / [`SpkChain::from_words`]: 26 u32 words, `h[8] len_lo len_hi buf[16]` (the buffer's bytes
//! as little-endian words, the bytes past `len % 64` zero; `from_words` refuses anything else, so one state has one
//! encoding). Not a module of the libzync crate (the verifiers built from it stay byte-identical): the guest and the
//! host include it by #[path]. `sha2::compress256` only, no allocation.

/// Words in an encoded state.
pub const STATE_WORDS: usize = 26;

const H0: [u32; 8] = [0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19];

/// A SHA-256 over a byte stream absorbed in pieces, whose state can be handed from one chunk to the next.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct SpkChain {
    h: [u32; 8],
    /// Bytes absorbed so far.
    len: u64,
    /// The last incomplete block: `len % 64` bytes, the rest zero.
    buf: [u8; 64],
}

impl Default for SpkChain {
    fn default() -> Self { Self::new() }
}

impl SpkChain {
    /// The empty stream (where the run owning input 0 starts).
    pub const fn new() -> Self { SpkChain { h: H0, len: 0, buf: [0; 64] } }

    /// Absorb `data` (the next bytes of the stream).
    pub fn absorb(&mut self, mut data: &[u8]) {
        let mut n = (self.len % 64) as usize;
        self.len += data.len() as u64;
        if n > 0 {
            let k = core::cmp::min(64 - n, data.len());
            self.buf[n..n + k].copy_from_slice(&data[..k]);
            n += k;
            data = &data[k..];
            if n < 64 { return; }
            let blk = self.buf;
            sha2::compress256(&mut self.h, &[blk.into()]);
            self.buf = [0; 64];
        }
        while data.len() >= 64 {
            let blk: [u8; 64] = data[..64].try_into().unwrap();
            sha2::compress256(&mut self.h, &[blk.into()]);
            data = &data[64..];
        }
        self.buf[..data.len()].copy_from_slice(data);
    }

    /// Absorb one input's scriptPubKey as `S` carries it: CompactSize(len) || spk.
    pub fn absorb_script(&mut self, spk: &[u8]) {
        let mut cs = [0u8; 9];
        let n = compact_size(spk.len() as u64, &mut cs);
        self.absorb(&cs[..n]);
        self.absorb(spk);
    }

    /// SHA-256 of everything absorbed (the state itself is unchanged).
    pub fn finalize(&self) -> [u8; 32] {
        let n = (self.len % 64) as usize;
        let mut h = self.h;
        let mut blk = self.buf;
        blk[n] = 0x80;
        if n >= 56 {
            sha2::compress256(&mut h, &[blk.into()]);
            blk = [0; 64];
        }
        blk[56..].copy_from_slice(&(self.len.wrapping_mul(8)).to_be_bytes());
        sha2::compress256(&mut h, &[blk.into()]);
        let mut o = [0u8; 32];
        for (c, x) in o.chunks_exact_mut(4).zip(h) { c.copy_from_slice(&x.to_be_bytes()); }
        o
    }

    pub fn to_words(&self) -> [u32; STATE_WORDS] {
        let mut w = [0u32; STATE_WORDS];
        w[..8].copy_from_slice(&self.h);
        w[8] = self.len as u32;
        w[9] = (self.len >> 32) as u32;
        for (i, c) in self.buf.chunks_exact(4).enumerate() { w[10 + i] = u32::from_le_bytes([c[0], c[1], c[2], c[3]]); }
        w
    }

    /// The state `w` encodes, or None if `w` is not exactly one state's canonical encoding.
    pub fn from_words(w: &[u32]) -> Option<SpkChain> {
        if w.len() != STATE_WORDS { return None; }
        let mut h = [0u32; 8];
        h.copy_from_slice(&w[..8]);
        let len = w[8] as u64 | (w[9] as u64) << 32;
        let mut buf = [0u8; 64];
        for i in 0..16 { buf[4 * i..4 * i + 4].copy_from_slice(&w[10 + i].to_le_bytes()); }
        if buf[(len % 64) as usize..].iter().any(|b| *b != 0) { return None; }
        Some(SpkChain { h, len, buf })
    }
}

/// Core's WriteCompactSize into `out`; returns the length written.
pub fn compact_size(v: u64, out: &mut [u8; 9]) -> usize {
    match v {
        0..=0xfc => { out[0] = v as u8; 1 }
        0xfd..=0xffff => { out[0] = 0xfd; out[1..3].copy_from_slice(&(v as u16).to_le_bytes()); 3 }
        0x1_0000..=0xffff_ffff => { out[0] = 0xfe; out[1..5].copy_from_slice(&(v as u32).to_le_bytes()); 5 }
        _ => { out[0] = 0xff; out[1..9].copy_from_slice(&v.to_le_bytes()); 9 }
    }
}

// Tested in the host (prover/host includes this file by path; `cargo test -p host spk_chain`).
#[cfg(test)]
mod tests {
    use super::*;
    extern crate alloc;
    use alloc::vec::Vec;
    use sha2::{Digest, Sha256};

    fn scripts() -> Vec<Vec<u8>> {
        // lengths across every block-boundary case and the CompactSize widths (0, 1, 55, 63, 64, 65, 252, 253, 6,644)
        [0usize, 1, 22, 34, 55, 63, 64, 65, 252, 253, 6_644, 25, 0, 23]
            .iter().enumerate().map(|(i, &n)| (0..n).map(|j| (i * 31 + j * 7) as u8).collect()).collect()
    }

    fn whole(s: &[Vec<u8>]) -> [u8; 32] {
        let mut m = Vec::new();
        for x in s {
            let mut cs = [0u8; 9];
            let n = compact_size(x.len() as u64, &mut cs);
            m.extend_from_slice(&cs[..n]);
            m.extend_from_slice(x);
        }
        Sha256::digest(&m).into()
    }

    #[test]
    fn pieces_hash_the_whole_stream_at_every_split() {
        let s = scripts();
        let want = whole(&s);
        assert_eq!(SpkChain::new().finalize(), <[u8; 32]>::from(Sha256::digest(b"")));
        // every pair of cut points: three runs, each state handed on through its word encoding
        for a in 0..=s.len() {
            for b in a..=s.len() {
                let mut c = SpkChain::new();
                for x in &s[..a] { c.absorb_script(x); }
                let mut c = SpkChain::from_words(&c.to_words()).unwrap();
                for x in &s[a..b] { c.absorb_script(x); }
                let mut c = SpkChain::from_words(&c.to_words()).unwrap();
                for x in &s[b..] { c.absorb_script(x); }
                assert_eq!(c.finalize(), want, "cut at {a}, {b}");
            }
        }
    }

    #[test]
    fn a_state_has_one_encoding() {
        let mut c = SpkChain::new();
        c.absorb(&[1, 2, 3]);
        let w = c.to_words();
        assert_eq!(SpkChain::from_words(&w), Some(c.clone()));
        // a byte past len % 64 set: refused
        let mut bad = w;
        bad[10] |= 0xff00_0000;
        assert_eq!(SpkChain::from_words(&bad), None);
        // wrong length: refused
        assert_eq!(SpkChain::from_words(&w[..25]), None);
        // a different state is a different encoding
        let mut d = c.clone();
        d.absorb(&[4]);
        assert_ne!(d.to_words(), w);
    }

    #[test]
    fn a_wrong_or_missing_script_changes_the_digest() {
        let s = scripts();
        let want = whole(&s);
        let mut t = s.clone();
        t[10][100] ^= 1;
        assert_ne!(whole(&t), want);
        let mut c = SpkChain::new();
        for (i, x) in s.iter().enumerate() { if i != 3 { c.absorb_script(x); } }
        assert_ne!(c.finalize(), want);
    }
}
