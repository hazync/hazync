//! The host's chain history (`history.bin` in a proving run's directory): enough to rebuild the coin log at ANY proved
//! height and the block forest at the tip, so a path service can answer every zyncAPP fact (facts.rs). Not
//! guest-compiled.
//!
//! One record per height, contiguous from 0, appended after that height's receipt is written:
//!
//! ```text
//! height u32 ‖ block hash 32 (internal order) ‖ live value u64 ‖ n_flips u32 ‖ n_appends u32
//!   ‖ (position u64 ‖ tx u32 ‖ vin u32) × n_flips ‖ leaf 32 × n_appends       all integers little-endian
//! ```
//!
//! Since the undo-data commitment (#729, docs/libzync/UNDO.md): bit 31 of `n_appends` set means the record ends with the
//! block's undo hash (32 bytes), and the block's leaf is the 0x05 one that commits it. A writer sets it exactly for the
//! blocks whose leaf has the commitment (the image that proved them, `leaf_has_undo`); a file written before has none.
//!
//! A flip is a spend of the coin at `position` by input `vin` of the transaction at block position `tx`: the new leaf
//! is `spent(original leaf, spender(height, tx, vin))` (COINLOG.md §2).
//! ```text
//! ```
//!
//! Height 0 is the genesis block with no flips and no appends (its outputs are unspendable). Replaying records 0..=h
//! gives the coin log after h; the block leaf of h is `block_leaf(hash, h, utxo_state(n, value, roots))` (HANDOVER.md §3),
//! or with an undo hash `undo::block_leaf_undo(hash, h, utxo_state(..), undo)`.
//! Mainnet's history is ~100 GB (every leaf ever, plus each flip): C1's disk-backed store will page it.

use crate::coinlog::H;
use crate::coinlog_forest::Store;
use crate::facts::utxo_state;
use crate::undo::block_leaf_any;
use alloc::vec::Vec;

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Rec {
    pub height: u32,
    pub hash: H,
    pub value: u64,
    pub flips: Vec<(u64, u32, u32)>,
    pub appends: Vec<H>,
    /// The block's undo hash, for a block whose leaf commits one (docs/libzync/UNDO.md); None for the 0x02 leaf.
    pub undo: Option<H>,
}

/// Bit 31 of `n_appends`: an undo hash follows the record.
const UNDO_FLAG: u32 = 1 << 31;

impl Rec {
    pub fn encode(&self) -> Vec<u8> {
        let mut b = Vec::with_capacity(52 + 16 * self.flips.len() + 32 * self.appends.len());
        b.extend_from_slice(&self.height.to_le_bytes());
        b.extend_from_slice(&self.hash);
        b.extend_from_slice(&self.value.to_le_bytes());
        b.extend_from_slice(&(self.flips.len() as u32).to_le_bytes());
        assert!(self.appends.len() < UNDO_FLAG as usize, "history: too many appends for one record");
        b.extend_from_slice(&(self.appends.len() as u32 | if self.undo.is_some() { UNDO_FLAG } else { 0 }).to_le_bytes());
        for (p, t, v) in &self.flips {
            b.extend_from_slice(&p.to_le_bytes());
            b.extend_from_slice(&t.to_le_bytes());
            b.extend_from_slice(&v.to_le_bytes());
        }
        for l in &self.appends {
            b.extend_from_slice(l);
        }
        if let Some(u) = &self.undo {
            b.extend_from_slice(u);
        }
        b
    }
}

fn take<'a>(b: &mut &'a [u8], n: usize) -> Result<&'a [u8], &'static str> {
    if b.len() < n {
        return Err("history: truncated record");
    }
    let (h, t) = b.split_at(n);
    *b = t;
    Ok(h)
}

/// The longest prefix of whole, contiguous records, and its length in bytes: a torn last append (a crash mid-write) is
/// cut off here and the file truncated to it, instead of disabling history for good (review 11-03).
/// The third value is true when the bytes after the prefix are a TORN record (they run out mid-record): only that is
/// safe to cut. Anything else (a wrong height) is corruption, and the caller must not delete what follows it.
pub fn decode_prefix(b: &[u8]) -> (Vec<Rec>, usize, bool) {
    let mut out = Vec::new();
    let mut good = 0;
    while good < b.len() {
        match decode_all_one(&b[good..], out.len() as u32) {
            Ok((r, n)) => { out.push(r); good += n; }
            Err(torn) => return (out, good, torn),
        }
    }
    (out, good, true)
}

/// A record's fixed header: height, hash, value, n_flips, n_appends (with the undo flag).
pub const HEADER_LEN: usize = 52;

/// The height in a record's header and the record's whole length in bytes, read from the header alone. A record's body
/// is fixed-size fields only, so this length is exactly what `decode_one_inner` consumes: scanning headers finds the
/// same prefix as decoding every record, without holding the records (the host's `hist_append` scans a ~40 GB
/// `history.bin` this way on every restart; reading and decoding it whole took ~60 GB and hung a 62 GB box, 02.12.2026).
pub fn header_len(h: &[u8; HEADER_LEN]) -> (u32, u64) {
    let height = u32::from_le_bytes(h[0..4].try_into().unwrap());
    let nf = u32::from_le_bytes(h[44..48].try_into().unwrap()) as u64;
    let na = u32::from_le_bytes(h[48..52].try_into().unwrap());
    let (na, has_undo) = ((na & !UNDO_FLAG) as u64, na & UNDO_FLAG != 0);
    (height, HEADER_LEN as u64 + 16 * nf + 32 * na + if has_undo { 32 } else { 0 })
}

/// `decode_prefix`'s answer from headers only: (records in the longest whole contiguous prefix, its length in bytes,
/// whether what follows is a TORN record), plus each record's start offset. `read_at(off, buf)` fills `buf` from offset
/// `off` and returns how many bytes it read (fewer only at the end of the file); `size` is the file's length.
pub fn scan_prefix(size: u64, mut read_at: impl FnMut(u64, &mut [u8]) -> usize) -> (u64, u64, bool, Vec<u64>) {
    let (mut n, mut good, mut starts) = (0u64, 0u64, Vec::new());
    while good < size {
        let mut h = [0u8; HEADER_LEN];
        let got = read_at(good, &mut h);
        if got < HEADER_LEN {
            // a short tail: torn, unless the height it starts with is already the wrong one (as decode_all_one)
            let wrong = got >= 4 && u32::from_le_bytes(h[0..4].try_into().unwrap()) != n as u32;
            return (n, good, !wrong, starts);
        }
        let (height, len) = header_len(&h);
        if height != n as u32 {
            return (n, good, false, starts);
        }
        if good + len > size {
            return (n, good, true, starts);
        }
        starts.push(good);
        n += 1;
        good += len;
    }
    (n, good, true, starts)
}

/// Err(true): the bytes ran out mid-record; Err(false): a record that is not the next height.
fn decode_all_one(b: &[u8], want: u32) -> Result<(Rec, usize), bool> {
    let r = decode_one_inner(b);
    match r {
        Some((rec, n)) if rec.height == want => Ok((rec, n)),
        Some(_) => Err(false),
        None if b.len() >= 4 && u32::from_le_bytes(b[..4].try_into().unwrap()) != want => Err(false),
        None => Err(true),
    }
}

fn decode_one_inner(b: &[u8]) -> Option<(Rec, usize)> {
    let mut c = b;
    let height = u32::from_le_bytes(take(&mut c, 4).ok()?.try_into().unwrap());
    let hash: H = take(&mut c, 32).ok()?.try_into().unwrap();
    let value = u64::from_le_bytes(take(&mut c, 8).ok()?.try_into().unwrap());
    let nf = u32::from_le_bytes(take(&mut c, 4).ok()?.try_into().unwrap()) as usize;
    let na = u32::from_le_bytes(take(&mut c, 4).ok()?.try_into().unwrap());
    let (na, has_undo) = ((na & !UNDO_FLAG) as usize, na & UNDO_FLAG != 0);
    let mut flips = Vec::with_capacity(nf.min(1 << 20));
    for _ in 0..nf {
        let p = u64::from_le_bytes(take(&mut c, 8).ok()?.try_into().unwrap());
        let t = u32::from_le_bytes(take(&mut c, 4).ok()?.try_into().unwrap());
        let v = u32::from_le_bytes(take(&mut c, 4).ok()?.try_into().unwrap());
        flips.push((p, t, v));
    }
    let mut appends = Vec::with_capacity(na.min(1 << 20));
    for _ in 0..na {
        appends.push(take(&mut c, 32).ok()?.try_into().unwrap());
    }
    let undo = if has_undo { Some(take(&mut c, 32).ok()?.try_into().unwrap()) } else { None };
    Some((Rec { height, hash, value, flips, appends, undo }, b.len() - c.len()))
}

/// Every record, checked contiguous from height 0.
pub fn decode_all(mut b: &[u8]) -> Result<Vec<Rec>, &'static str> {
    let mut out: Vec<Rec> = Vec::new();
    while !b.is_empty() {
        let height = u32::from_le_bytes(take(&mut b, 4)?.try_into().unwrap());
        let hash: H = take(&mut b, 32)?.try_into().unwrap();
        let value = u64::from_le_bytes(take(&mut b, 8)?.try_into().unwrap());
        let nf = u32::from_le_bytes(take(&mut b, 4)?.try_into().unwrap()) as usize;
        let na = u32::from_le_bytes(take(&mut b, 4)?.try_into().unwrap());
        let (na, has_undo) = ((na & !UNDO_FLAG) as usize, na & UNDO_FLAG != 0);
        let mut flips = Vec::with_capacity(nf.min(1 << 20));
        for _ in 0..nf {
            let p = u64::from_le_bytes(take(&mut b, 8)?.try_into().unwrap());
            let t = u32::from_le_bytes(take(&mut b, 4)?.try_into().unwrap());
            let v = u32::from_le_bytes(take(&mut b, 4)?.try_into().unwrap());
            flips.push((p, t, v));
        }
        let mut appends = Vec::with_capacity(na.min(1 << 20));
        for _ in 0..na {
            appends.push(take(&mut b, 32)?.try_into().unwrap());
        }
        let undo = if has_undo { Some(take(&mut b, 32)?.try_into().unwrap()) } else { None };
        if height as usize != out.len() {
            return Err("history: heights are not contiguous from 0");
        }
        out.push(Rec { height, hash, value, flips, appends, undo });
    }
    Ok(out)
}

/// The chain rebuilt from records 0..=tip: the coin log after `at` (≤ tip), its live value, every coin's original
/// (unspent) leaf, who had spent each spent coin by `at`, and every block leaf 0..=tip (the block forest's leaves,
/// position = height).
pub struct Replay {
    pub log: Store,
    pub value: u64,
    pub coins: Vec<H>,
    pub spenders: alloc::collections::BTreeMap<u64, (u32, u32, u32)>,
    pub block_leaves: Vec<H>,
    /// The coin-state digest after each height 0..=tip (what each block leaf commits).
    pub states: Vec<H>,
    /// Each height's undo hash, for a block whose leaf commits one (0..=tip).
    pub undos: Vec<Option<H>>,
}

pub fn replay(recs: &[Rec], at: u32, tip: u32) -> Result<Replay, &'static str> {
    if at > tip || tip as usize >= recs.len() {
        return Err("history: height not proved yet");
    }
    let mut s = Store::default();
    let mut coins: Vec<H> = Vec::new();
    let mut by: alloc::collections::BTreeMap<u64, (u32, u32, u32)> = alloc::collections::BTreeMap::new();
    let mut keep: Option<(Store, u64, alloc::collections::BTreeMap<u64, (u32, u32, u32)>)> = None;
    let mut leaves = Vec::with_capacity(tip as usize + 1);
    let mut states = Vec::with_capacity(tip as usize + 1);
    let mut undos = Vec::with_capacity(tip as usize + 1);
    for r in &recs[..=tip as usize] {
        for (p, t, v) in &r.flips {
            if *p >= s.len() || by.contains_key(p) {
                return Err("history: a flip past the end of the log, or of a spent coin");
            }
            s.set(*p, crate::coinlog::spent(&coins[*p as usize], &crate::coinlog::spender(r.height, *t, *v)));
            by.insert(*p, (r.height, *t, *v));
        }
        for l in &r.appends {
            s.push(*l);
            coins.push(*l);
        }
        let roots = s.roots();
        let st = utxo_state(s.len(), r.value, &roots);
        leaves.push(block_leaf_any(&r.hash, r.height, &st, r.undo.as_ref()));
        states.push(st);
        undos.push(r.undo);
        if r.height == at {
            keep = Some((s.clone(), r.value, by.clone()));
        }
    }
    let (log, value, spenders) = keep.expect("at <= tip");
    coins.truncate(log.len() as usize);
    Ok(Replay { log, value, coins, spenders, block_leaves: leaves, states, undos })
}

/// A Merkle path in the block forest of `leaves` (bottom-up), with the forest's roots.
pub fn block_path(leaves: &[H], pos: u64) -> (Vec<H>, Vec<Option<H>>) {
    let n = leaves.len() as u64;
    let mut levels: Vec<Vec<H>> = alloc::vec![leaves.to_vec()];
    while levels.last().unwrap().len() > 1 {
        let next = levels.last().unwrap().chunks_exact(2).map(|c| crate::facts::block_parent(0, &c[0], &c[1])).collect();
        levels.push(next);
    }
    let mut roots: Vec<Option<H>> = (0..64).map(|_| None).collect();
    let (mut start, mut lvl) = (0u64, None);
    for l in (0..64u32).rev() {
        if (n >> l) & 1 == 1 {
            roots[l as usize] = Some(levels[l as usize][(start >> l) as usize]);
            if lvl.is_none() && pos < start + (1u64 << l) {
                lvl = Some(l);
            }
            start += 1u64 << l;
        }
    }
    while roots.last() == Some(&None) {
        roots.pop();
    }
    let path = (0..lvl.unwrap_or(0) as usize).map(|j| levels[j][((pos >> j) ^ 1) as usize]).collect();
    (path, roots)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::facts::{block_in_chain, coin_spent_by, coin_unspent};
    use sha2::{Digest, Sha256};

    fn h(i: u64) -> H {
        Sha256::digest(i.to_le_bytes()).into()
    }

    #[test]
    fn replay_answers_facts() {
        // 0: genesis; 1: appends 3; 2: spends pos 1 (tx 1, vin 0), appends 2; 3: spends pos 0, appends 1
        let mut recs = alloc::vec![Rec { height: 0, hash: h(1000), value: 0, flips: alloc::vec![], appends: alloc::vec![], undo: None }];
        recs.push(Rec { height: 1, hash: h(1001), value: 30, flips: alloc::vec![], appends: alloc::vec![h(0), h(1), h(2)], undo: None });
        recs.push(Rec { height: 2, hash: h(1002), value: 40, flips: alloc::vec![(1, 1, 0)], appends: alloc::vec![h(3), h(4)], undo: Some(h(2002)) });
        recs.push(Rec { height: 3, hash: h(1003), value: 35, flips: alloc::vec![(0, 1, 2)], appends: alloc::vec![h(5)], undo: Some(h(2003)) });
        let bytes: Vec<u8> = recs.iter().flat_map(|r| r.encode()).collect();
        let back = decode_all(&bytes).unwrap();
        assert_eq!(back, recs);
        assert!(decode_all(&bytes[..bytes.len() - 1]).is_err());
        assert!(decode_all(&bytes[recs[0].encode().len()..]).is_err(), "must start at 0");
        let (p, n, torn) = decode_prefix(&bytes[..bytes.len() - 3]);
        assert_eq!((p.len(), n, torn), (3, bytes.len() - recs[3].encode().len(), true), "a torn last record is cut off");
        let mut bad = bytes.clone();
        bad[recs[0].encode().len()] ^= 1; // record 1's height
        let (p, _, torn) = decode_prefix(&bad);
        assert_eq!((p.len(), torn), (1, false), "a corrupt record in the middle is not a torn tail");

        // scan_prefix (headers only) gives decode_prefix's answer on every case, and each record's start
        let scan = |b: &[u8]| scan_prefix(b.len() as u64, |off, buf| {
            let o = off as usize;
            let k = buf.len().min(b.len().saturating_sub(o));
            buf[..k].copy_from_slice(&b[o..o + k]);
            k
        });
        let mut cases: Vec<Vec<u8>> = alloc::vec![bytes.clone(), bad.clone(), Vec::new()];
        for cut in [1usize, 3, 4, 30, 51, 52, 53, recs[3].encode().len() - 1] {
            cases.push(bytes[..bytes.len() - cut].to_vec());
        }
        let mut wrong_tail = bytes[..bytes.len() - recs[3].encode().len()].to_vec();
        wrong_tail.extend_from_slice(&9u32.to_le_bytes()); // a short tail whose height is not the next one
        cases.push(wrong_tail);
        for (i, c) in cases.iter().enumerate() {
            let (p, good, torn) = decode_prefix(c);
            let (n, sgood, storn, starts) = scan(c);
            assert_eq!((n as usize, sgood as usize, storn), (p.len(), good, torn), "case {i}");
            let mut off = 0u64;
            for (k, r) in p.iter().enumerate() {
                assert_eq!(starts[k], off, "case {i}: start of record {k}");
                off += r.encode().len() as u64;
            }
        }

        let tip = replay(&back, 3, 3).unwrap();
        let (roots, n) = (tip.log.roots(), tip.log.len());
        assert!(coin_spent_by(&roots, n, 1, &h(1), 2, 1, 0, &tip.log.path(1)));
        assert!(coin_spent_by(&roots, n, 0, &h(0), 3, 1, 2, &tip.log.path(0)));
        assert!(coin_unspent(&roots, n, 5, &h(5), &tip.log.path(5)));
        assert_eq!(tip.spenders.get(&1), Some(&(2, 1, 0)));
        assert_eq!(tip.coins[0], h(0));
        let mut dbl = back.clone();
        dbl[3].flips.push((1, 2, 0));
        assert!(replay(&dbl, 3, 3).is_err(), "a second spend of the same coin");

        // coin 0 was unspent at height 2: block 2's leaf in the tip's forest, then coin 0 against block 2's roots
        let at2 = replay(&back, 2, 3).unwrap();
        let (r2, n2) = (at2.log.roots(), at2.log.len());
        assert!(coin_unspent(&r2, n2, 0, &h(0), &at2.log.path(0)));
        let st2 = utxo_state(n2, at2.value, &r2);
        let (bp, broots) = block_path(&tip.block_leaves, 2);
        // blocks 2 and 3 carry undo hashes (bit 31 of n_appends): their leaves are the 0x05 ones
        use crate::undo::block_in_chain_any;
        assert!(block_in_chain_any(&broots, 4, &h(1002), 2, &st2, Some(&h(2002)), &bp));
        assert!(!block_in_chain_any(&broots, 4, &h(1002), 2, &st2, None, &bp), "a 0x05 leaf opened as 0x02");
        assert!(!block_in_chain_any(&broots, 4, &h(1002), 2, &st2, Some(&h(2003)), &bp), "another block's undo hash");
        assert!(!block_in_chain_any(&broots, 4, &h(1002), 2, &utxo_state(n, tip.value, &roots), Some(&h(2002)), &bp));
        // block 1 has none: the 0x02 leaf
        let at1 = replay(&back, 1, 3).unwrap();
        let st1 = utxo_state(at1.log.len(), at1.value, &at1.log.roots());
        let (bp1, _) = block_path(&tip.block_leaves, 1);
        assert!(block_in_chain(&broots, 4, &h(1001), 1, &st1, &bp1));
        // a record written before the flag existed (n_appends without bit 31) decodes as before
        assert_eq!(recs[1].encode().len(), 52 + 3 * 32);
        assert_eq!(recs[2].encode().len(), 52 + 16 + 2 * 32 + 32);
    }
}
