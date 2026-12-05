//! The BATCHED apply (host only, `std`): one block's update list in ONE walk of the trie, each touched node written once.
//!
//! `TrieStore::apply` walks root to leaf once per key, copy-on-write: a block of K keys rewrites (and rehashes) the shared
//! upper nodes K times, and every copy but the last is garbage the moment it is written. On a disk arena each of those
//! copies is a 64-byte record in a slot of its own (held until the next flush), so most of a block's writes are records
//! no root ever names. `apply_batched` sorts the block's keys and walks the trie once, splitting the sorted keys at each
//! inner node as `prefetch` and the witness do: a node on k keys' paths is read once and written once.
//!
//! It is the same update, not an approximation: the trie's shape is a function of its key set (one leaf below a node IS
//! that node; a new key meeting a leaf pushes it down until they part), and a leaf's content is a function of the
//! updates on its key, so the root is bit-identical to `apply`'s. Marks and inserts of one block never share a key
//! (`apply` refuses a repeated key first), so "marks, then inserts" orders nothing a single walk could see; an
//! address's count and value move by monotone steps, so the same sums fail exactly when a step of `apply` would.
//! The ERROR path is `apply` itself: when the batched walk refuses anything, its new nodes are dropped and `apply`
//! runs, so a refused block returns exactly the error `apply` returns and leaves the store as it was.
//!
//! This file is a child module of `trie_store` (so it sees the store's private nodes) declared at the END of that file
//! and only with `std`: the WASM verifier and the guests, which compile `trie_store.rs` without `std`, see no change.

use super::*;

/// One update on a key, split (address S, coin O).
#[derive(Clone, Copy)]
enum Op {
    /// spend the unspent coin (spender record)
    Mark(W),
    /// create the coin (spent already?, value)
    Ins(Option<W>, u64),
}

type KOp = (W, W, Op);

impl TrieStore {
    /// `apply` in one walk (see the module doc): the same root, the same store afterwards, the same errors.
    pub fn apply_batched(&mut self, marks: &Marks, inserts: &Inserts) -> Result<W, TErr> {
        // the checks `apply` makes before it touches the trie, unchanged
        let wide = |sp: &W| sp[5..] != [0; 3];
        if marks.iter().any(|m| wide(&m.1)) || inserts.iter().any(|i| i.1.as_ref().is_some_and(wide)) { return Err(TErr::Witness); }
        if crate::trie_model::repeated_key(marks.iter().map(|m| &m.0).chain(inserts.iter().map(|i| &i.0))) { return Err(TErr::Duplicate); }
        let mut ops: Vec<KOp> = marks.iter().map(|(k, sp)| { let (s, o) = split(k); (s, o, Op::Mark(*sp)) })
            .chain(inserts.iter().map(|(k, sp, v)| { let (s, o) = split(k); (s, o, Op::Ins(*sp, *v)) }))
            .collect();
        ops.sort_unstable_by(|a, b| (&a.0, &a.1).cmp(&(&b.0, &b.1)));
        self.replaced = false;
        let r = self.t_batch(self.root, &ops, 0);
        if r.is_err() {
            // drop this walk's nodes (finish frees them, the root stays) and let `apply` refuse it, with its own error
            let _ = self.finish(r, self.height + 1);
            #[cfg(test)]
            tests::note_fallback(); // the property tests check this never happens on a block `apply` accepts
            return self.apply(marks, inserts);
        }
        let out = self.finish(r, self.height + 1);
        if out.is_ok() { self.applied.push(self.replaced); }
        out
    }

    /// The address trie under `n` (depth `d`) with `ops` (sorted, all on `n`'s path) applied; `n` itself when none.
    fn t_batch(&mut self, n: R, ops: &[KOp], d: u32) -> Result<R, TErr> {
        if ops.is_empty() { return Ok(n); }
        if d > 256 { return Err(TErr::Witness); }
        let one_addr = ops[0].0 == ops[ops.len() - 1].0; // sorted: first == last iff all share S
        let node = if n == EMPTY { None } else { Some(self.get(n)) };
        match node {
            Some(Node::TopInner { l, r, .. }) => {
                if d >= 256 { return Err(TErr::Witness); }
                let m = ops.partition_point(|x| !bit(&x.0, d));
                let nl = self.t_batch(l, &ops[..m], d + 1)?;
                let nr = self.t_batch(r, &ops[m..], d + 1)?;
                self.drop_node(n);
                Ok(self.tinner(nl, nr))
            }
            Some(Node::Addr { s: a, count, value, sub }) if one_addr && ops[0].0 == a => {
                let mut marked = Vec::new();
                let sub = self.s_batch(sub, ops, 0, &mut marked)?;
                let (count, value) = Self::sums(count, value, &marked, ops)?;
                self.drop_node(n);
                Ok(self.put(Node::Addr { s: a, count, value, sub }))
            }
            None if one_addr => {
                // a new address leaf: every op must be an insert (a mark finds nothing: s_batch refuses it)
                let mut marked = Vec::new();
                let sub = self.s_batch(EMPTY, ops, 0, &mut marked)?;
                let (count, value) = Self::sums(0, 0, &marked, ops)?;
                Ok(self.put(Node::Addr { s: ops[0].0, count, value, sub }))
            }
            Some(Node::Addr { s: a, .. }) => {
                // other addresses meet this leaf: it moves down, unchanged, on its own side, until they part
                if d >= 256 { return Err(TErr::Witness); }
                let m = ops.partition_point(|x| !bit(&x.0, d));
                let (ln, rn) = if bit(&a, d) { (EMPTY, n) } else { (n, EMPTY) };
                let nl = self.t_batch(ln, &ops[..m], d + 1)?;
                let nr = self.t_batch(rn, &ops[m..], d + 1)?;
                Ok(self.tinner(nl, nr))
            }
            None => {
                if d >= 256 { return Err(TErr::Witness); }
                let m = ops.partition_point(|x| !bit(&x.0, d));
                let nl = self.t_batch(EMPTY, &ops[..m], d + 1)?;
                let nr = self.t_batch(EMPTY, &ops[m..], d + 1)?;
                Ok(self.tinner(nl, nr))
            }
            Some(n2) => panic!("trie: the address trie holds {n2:?}"),
        }
    }

    /// An address's count and value after its marks (the marked coins' values) and its inserts: the same checked steps
    /// as `apply` (each mark subtracts, each unspent insert adds), so it fails exactly when one of those would.
    fn sums(count: u64, value: u64, marked: &[u64], ops: &[KOp]) -> Result<(u64, u64), TErr> {
        let (mut c, mut v) = (count, value);
        for x in marked { c = c.checked_sub(1).ok_or(TErr::Count)?; v = v.checked_sub(*x).ok_or(TErr::Count)?; }
        for op in ops {
            if let Op::Ins(None, x) = op.2 { c = c.checked_add(1).ok_or(TErr::Count)?; v = v.checked_add(x).ok_or(TErr::Count)?; }
        }
        Ok((c, v))
    }

    /// The coin trie under `n` (depth `d`) with `ops` (one address, sorted by O) applied; the marked coins' values are
    /// pushed to `marked`.
    fn s_batch(&mut self, n: R, ops: &[KOp], d: u32, marked: &mut Vec<u64>) -> Result<R, TErr> {
        if ops.is_empty() { return Ok(n); }
        if d > 256 { return Err(TErr::Witness); }
        let node = if n == EMPTY { None } else { Some(self.get(n)) };
        match node {
            Some(Node::SubInner { l, r, .. }) => {
                if d >= 256 { return Err(TErr::Witness); }
                let m = ops.partition_point(|x| !bit(&x.1, d));
                let nl = self.s_batch(l, &ops[..m], d + 1, marked)?;
                let nr = self.s_batch(r, &ops[m..], d + 1, marked)?;
                self.drop_node(n);
                Ok(self.sinner(nl, nr))
            }
            Some(Node::Coin { o: x, sp: old, value }) if ops.len() == 1 && ops[0].1 == x => match ops[0].2 {
                Op::Mark(sp) => {
                    if old.is_some() { return Err(TErr::Missing); }
                    marked.push(value);
                    self.drop_node(n);
                    Ok(self.put(Node::Coin { o: x, sp: Some(sp), value }))
                }
                Op::Ins(sp, v) => {
                    // BIP30: a coin created again over its own spent record replaces it; over an unspent one it is a duplicate
                    if old.is_none() { return Err(TErr::Duplicate); }
                    self.replaced = true;
                    self.drop_node(n);
                    Ok(self.put(Node::Coin { o: x, sp, value: v }))
                }
            },
            None if ops.len() == 1 => match ops[0].2 {
                Op::Mark(_) => Err(TErr::Missing),
                Op::Ins(sp, v) => Ok(self.put(Node::Coin { o: ops[0].1, sp, value: v })),
            },
            Some(Node::Coin { o: x, .. }) => {
                // other coins meet this leaf: it moves down, unchanged unless an op is on it, until they part
                if d >= 256 { return Err(TErr::Duplicate); }
                let m = ops.partition_point(|y| !bit(&y.1, d));
                let (ln, rn) = if bit(&x, d) { (EMPTY, n) } else { (n, EMPTY) };
                let nl = self.s_batch(ln, &ops[..m], d + 1, marked)?;
                let nr = self.s_batch(rn, &ops[m..], d + 1, marked)?;
                Ok(self.sinner(nl, nr))
            }
            None => {
                if d >= 256 { return Err(TErr::Witness); }
                let m = ops.partition_point(|y| !bit(&y.1, d));
                let nl = self.s_batch(EMPTY, &ops[..m], d + 1, marked)?;
                let nr = self.s_batch(EMPTY, &ops[m..], d + 1, marked)?;
                Ok(self.sinner(nl, nr))
            }
            Some(n2) => panic!("trie: a coin trie holds {n2:?}"),
        }
    }
}

/// The order a flush leaves the free list in (`put` pops from the END): the 4 KiB pages holding the most free slots
/// first, a page's slots in ascending address order, ties broken by the lower page first. Every slot is still reused
/// before the file grows (only the order changes), but a block's new records land in as few pages as the free list
/// allows: the pages it dirties, which the disk then writes back, are the cost. HAZYNC_TRIE_FREE_ORDER=ascending keeps
/// the old order (every slot in ascending address order). Layout only: no root or lookup depends on it.
pub(super) fn order_free(all: &mut Vec<R>) {
    all.sort_unstable_by(|a, b| b.cmp(a));
    if std::env::var("HAZYNC_TRIE_FREE_ORDER").as_deref() == Ok("ascending") { return; }
    let page = |r: R| (r - 1) / (4096 / RECORD as u64);
    // runs of one page (descending addresses), each with its count of free slots
    let mut runs: Vec<(usize, u64, usize, usize)> = Vec::new();
    let mut i = 0;
    while i < all.len() {
        let p = page(all[i]);
        let j = i + all[i..].partition_point(|&r| page(r) == p);
        runs.push((j - i, p, i, j));
        i = j;
    }
    // popped last = first in this order: fewest slots, then the higher page; the densest, lowest page ends the list
    runs.sort_unstable_by(|a, b| a.0.cmp(&b.0).then(b.1.cmp(&a.1)));
    let mut out = Vec::with_capacity(all.len());
    for &(_, _, s, e) in &runs { out.extend_from_slice(&all[s..e]); }
    *all = out;
}

#[cfg(test)]
mod tests {
    use super::*;
    use alloc::collections::BTreeMap;

    std::thread_local! { static FB: core::cell::Cell<u64> = const { core::cell::Cell::new(0) }; }
    pub(crate) fn note_fallback() { FB.with(|c| c.set(c.get() + 1)); }
    fn fallbacks() -> u64 { FB.with(|c| c.get()) }

    struct Rng(u64);
    impl Rng {
        fn n(&mut self) -> u64 { self.0 ^= self.0 << 13; self.0 ^= self.0 >> 7; self.0 ^= self.0 << 17; self.0 }
        fn below(&mut self, k: u64) -> u64 { self.n() % k.max(1) }
        fn w(&mut self) -> W { core::array::from_fn(|_| self.n() as u32) }
    }
    fn flip(w: &W, d: u32) -> W { let mut x = *w; x[(d / 32) as usize] ^= 1 << (31 - d % 32); x }
    fn key(s: &W, o: &W) -> Key {
        let mut k = [0u8; 64];
        for i in 0..8 { k[4 * i..4 * i + 4].copy_from_slice(&s[i].to_be_bytes()); k[32 + 4 * i..36 + 4 * i].copy_from_slice(&o[i].to_be_bytes()); }
        k
    }
    fn s_bytes(s: &W) -> [u8; 32] { key(s, &ZERO)[..32].try_into().unwrap() }

    /// A word near one already used: a bit flipped deep in it (a long shared prefix), the bits after it random or not.
    fn near(r: &mut Rng, pool: &[W]) -> W {
        if pool.is_empty() || r.below(4) == 0 { return r.w(); }
        let base = pool[r.below(pool.len() as u64) as usize];
        let d = match r.below(4) { 0 => r.below(256) as u32, 1 => 255 - r.below(8) as u32, _ => 200 + r.below(56) as u32 };
        let mut x = flip(&base, d);
        if r.below(2) == 0 { let t = r.w(); for b in d + 1..256 { if bit(&t, b) != bit(&x, b) { x = flip(&x, b); } } }
        x
    }

    /// Both stores, every check after every block: same result (root or error), same snapshot (preorder, so the same
    /// shape, leaves and counts), same node count, same witnesses and fact proofs.
    fn check_same(a: &TrieStore, b: &TrieStore, r: &mut Rng, coins: &BTreeMap<Key, bool>, addrs: &[W], tag: &str) {
        assert_eq!(a.root(), b.root(), "{tag}: root");
        assert_eq!(a.to_bytes(), b.to_bytes(), "{tag}: snapshot");
        assert_eq!(a.nodes(), b.nodes(), "{tag}: nodes");
        let ks: Vec<&Key> = coins.keys().collect();
        let mut q: Vec<Key> = (0..r.below(12)).filter(|_| !ks.is_empty()).map(|_| *ks[r.below(ks.len() as u64) as usize]).collect();
        q.push(key(&r.w(), &r.w())); // absent
        assert_eq!(a.prove_coins(&q), b.prove_coins(&q), "{tag}: prove_coins");
        for _ in 0..3 {
            let s = if addrs.is_empty() || r.below(4) == 0 { r.w() } else { addrs[r.below(addrs.len() as u64) as usize] };
            assert_eq!(a.prove_addr(&s_bytes(&s)), b.prove_addr(&s_bytes(&s)), "{tag}: prove_addr");
            assert_eq!(a.prove_history(&s_bytes(&s)), b.prove_history(&s_bytes(&s)), "{tag}: prove_history");
        }
    }

    type Blk = (Vec<(Key, W)>, Vec<(Key, Option<W>, u64)>);

    /// One random block against the coins present (key -> spent): marks of unspent coins, new coins (near existing
    /// keys: long shared prefixes, leaves pushed deep), BIP30 re-creations over spent coins (below block 250 only, so
    /// the blocks above can all be undone), empty and one-key blocks; `bad`: one refused update of a random kind.
    fn block(r: &mut Rng, blk: u32, coins: &BTreeMap<Key, bool>, addrs: &mut Vec<W>, os: &mut Vec<W>, bad: bool) -> Blk {
        let (mut marks, mut ins) = (Vec::new(), Vec::new());
        let unspent: Vec<Key> = coins.iter().filter(|c| !*c.1).map(|c| *c.0).collect();
        let spent: Vec<Key> = coins.iter().filter(|c| *c.1).map(|c| *c.0).collect();
        let mut used = alloc::collections::BTreeSet::new();
        let shape = r.below(10);
        let (nm, ni) = match shape { 0 => (0, 0), 1 => (r.below(2), 1), 2 => (1, 0), _ => (r.below(25), r.below(40)) };
        let (nm, ni) = if shape == 1 && nm == 1 { (1, 0) } else { (nm, ni) };
        for _ in 0..nm {
            if unspent.is_empty() { break; }
            let k = unspent[r.below(unspent.len() as u64) as usize];
            if used.insert(k) { marks.push((k, [blk, r.n() as u32, 3, 0, 0, 0, 0, 0])); }
        }
        for _ in 0..ni {
            let k = if !spent.is_empty() && blk < 250 && r.below(10) == 0 {
                spent[r.below(spent.len() as u64) as usize] // BIP30: created again over its spent record
            } else {
                let s = if !addrs.is_empty() && r.below(3) != 0 { addrs[r.below(addrs.len() as u64) as usize] } else { near(r, addrs) };
                let o = near(r, os);
                addrs.push(s);
                os.push(o);
                key(&s, &o)
            };
            if coins.get(&k) == Some(&false) || !used.insert(k) { continue; }
            let sp = (r.below(5) == 0).then_some([blk, 7, 2, 1, 0, 0, 0, 0]);
            ins.push((k, sp, r.n() >> r.below(64)));
        }
        if bad {
            match r.below(7) {
                0 => marks.push((key(&r.w(), &r.w()), ZERO)), // a mark of a missing coin
                1 => if let Some(k) = spent.first() { if used.insert(*k) { marks.push((*k, [5, 0, 0, 0, 0, 0, 0, 0])); } }, // of a spent one
                2 => if let Some(k) = unspent.iter().find(|k| !used.contains(*k)) { ins.push((*k, None, 1)); }, // a duplicate
                3 => if let Some(m) = marks.first().copied() { ins.push((m.0, None, 1)); } else if let Some(i) = ins.first().copied() { ins.push(i); }, // repeated
                4 => ins.push((key(&r.w(), &r.w()), Some([1, 1, 1, 1, 1, 1, 0, 0]), 1)), // a wide spender record
                5 => { let s = r.w(); ins.push((key(&s, &r.w()), None, u64::MAX)); ins.push((key(&s, &r.w()), None, 2)); } // value overflow
                _ => if let Some(k) = unspent.iter().find(|k| !used.contains(*k)) {
                    // a mark of a present coin and an insert at the same address that would overflow its value
                    marks.push((*k, [9, 0, 0, 0, 0, 0, 0, 0]));
                    let s: W = core::array::from_fn(|i| u32::from_be_bytes(k[4 * i..4 * i + 4].try_into().unwrap()));
                    ins.push((key(&s, &r.w()), None, u64::MAX));
                },
            }
        }
        (marks, ins)
    }

    fn update_coins(coins: &mut BTreeMap<Key, bool>, b: &Blk) {
        for (k, _) in &b.0 { coins.insert(*k, true); }
        for (k, sp, _) in &b.1 { coins.insert(*k, sp.is_some()); }
    }

    /// The property: `apply_batched` against `apply` over many random blocks, both counts modes; after every block the
    /// same result, snapshot, node count and proofs; refused blocks refused with the same error and nothing changed;
    /// the batched store never falls back on a block `apply` accepts; then both are undone block by block (the
    /// one-leaf collapse and removal rules) to empty, identical at every step.
    #[test]
    fn batched_apply_is_apply() {
        for (seed, counts) in [(0x2545f4914f6cdd1du64, true), (0x9e3779b97f4a7c15, false), (0xdeadbeefcafef00d, true), (7, false)] {
            let mut r = Rng(seed);
            let (mut seq, mut bat) = (TrieStore::new(counts), TrieStore::new(counts));
            let mut coins: BTreeMap<Key, bool> = BTreeMap::new();
            let (mut addrs, mut os) = (Vec::new(), Vec::new());
            let mut hist: Vec<(W, Blk, bool)> = Vec::new();
            let (mut refused, mut replaced) = (0, 0);
            for blk in 0..400u32 {
                let bad = r.below(8) == 0;
                let b = block(&mut r, blk, &coins, &mut addrs, &mut os, bad);
                let old = seq.root();
                assert_eq!(seq.witness(&b.0, &b.1), bat.witness(&b.0, &b.1), "block {blk}: witness");
                let f0 = fallbacks();
                let (x, y) = (seq.apply(&b.0, &b.1), bat.apply_batched(&b.0, &b.1));
                assert_eq!(x, y, "block {blk}: result (bad {bad})");
                match x {
                    Ok(_) => {
                        assert_eq!(fallbacks(), f0, "block {blk}: the batched walk refused a block apply accepts");
                        assert_eq!(seq.last_apply_replaced(), bat.last_apply_replaced(), "block {blk}: replaced flag");
                        if seq.last_apply_replaced() == Some(true) { replaced += 1; }
                        update_coins(&mut coins, &b);
                        hist.push((old, b, seq.last_apply_replaced() == Some(true)));
                    }
                    Err(_) => { refused += 1; assert_eq!(seq.root(), old, "block {blk}: refused yet changed"); }
                }
                check_same(&seq, &bat, &mut r, &coins, &addrs, &alloc::format!("seed {seed:x} block {blk}"));
            }
            std::println!("seed {seed:x}: {} coins, {} blocks applied, {refused} refused, {replaced} BIP30 re-creations", coins.len(), hist.len());
            assert!(refused > 20 && replaced > 5 && coins.len() > 1000, "the generator must reach every case");
            // undo (removals and the one-leaf collapse) back to the newest BIP30 block, which both must refuse
            let mut undone = 0;
            while let Some((old, b, rep)) = hist.pop() {
                let (x, y) = (seq.undo(&b.0, &b.1), bat.undo(&b.0, &b.1));
                assert_eq!(x, y);
                if rep { assert_eq!(x, Err(TErr::Missing)); break; }
                assert_eq!(x, Ok(old));
                undone += 1;
                check_same(&seq, &bat, &mut r, &coins, &addrs, "undo");
            }
            std::println!("  undone {undone} blocks");
            assert!(undone > 100);
        }
    }

    /// Hand-made edges: an empty block, one key into an empty trie, two keys that differ only in the last bit (S and
    /// O: leaves at depth 256), a mark and an insert under one leaf that must move down, a BIP30 re-creation beside a
    /// new coin, the batched apply on a trie `apply` built and the other way round.
    #[test]
    fn batched_apply_edges() {
        for counts in [true, false] {
            let (mut a, mut b) = (TrieStore::new(counts), TrieStore::new(counts));
            let same = |a: &TrieStore, b: &TrieStore| { assert_eq!(a.to_bytes(), b.to_bytes()); assert_eq!(a.nodes(), b.nodes()); };
            assert_eq!(a.apply(&[], &[]), b.apply_batched(&[], &[]));
            same(&a, &b);
            let s = [0x8000_0000, 0, 0, 0, 0, 0, 0, 0];
            let o = [1, 2, 3, 4, 5, 6, 7, 8];
            let k1 = key(&s, &o);
            assert_eq!(a.apply(&[], &[(k1, None, 5)]), b.apply_batched(&[], &[(k1, None, 5)]));
            same(&a, &b);
            // S and O each differing only in the last bit
            let k2 = key(&flip(&s, 255), &o);
            let k3 = key(&s, &flip(&o, 255));
            let ins = [(k2, None, 7), (k3, Some([1, 0, 0, 0, 0, 0, 0, 0]), 9)];
            assert_eq!(a.apply(&[(k1, [2, 0, 0, 0, 0, 0, 0, 0])], &ins), b.apply_batched(&[(k1, [2, 0, 0, 0, 0, 0, 0, 0])], &ins));
            same(&a, &b);
            // BIP30 over k1 (spent now) and k3 (spent at creation), beside a new coin
            let ins = [(k1, None, 11), (k3, Some([3, 0, 0, 0, 0, 0, 0, 0]), 1), (key(&s, &flip(&o, 0)), None, 1)];
            assert_eq!(a.apply(&[], &ins), b.apply_batched(&[], &ins));
            assert_eq!(b.last_apply_replaced(), Some(true));
            same(&a, &b);
            // refused: a mark of a coin that is not there, duplicate of an unspent coin
            assert_eq!(a.apply(&[(key(&o, &s), ZERO)], &[]), b.apply_batched(&[(key(&o, &s), ZERO)], &[]));
            assert_eq!(a.apply(&[], &[(k2, None, 1)]), b.apply_batched(&[], &[(k2, None, 1)]));
            same(&a, &b);
            // crossing over: each store takes the other's method for a block
            let ins = [(key(&flip(&s, 1), &o), None, 1)];
            assert_eq!(a.apply_batched(&[(k2, ZERO)], &ins), b.apply(&[(k2, ZERO)], &ins));
            same(&a, &b);
        }
        // a store whose address count/value under-state its coins (no apply makes one; a corrupt arena could): the mark
        // must be refused with Count by both, as `apply` refuses it
        for (count, value) in [(0u64, 100u64), (1, 4)] {
            let mk = || {
                let mut t = TrieStore::new(true);
                let s = [7, 0, 0, 0, 0, 0, 0, 0];
                let sub = t.put(Node::Coin { o: [1; 8], sp: None, value: 5 });
                t.root = t.put(Node::Addr { s, count, value, sub });
                t.fresh.clear();
                (t, key(&s, &[1; 8]))
            };
            let ((mut a, k), (mut b, _)) = (mk(), mk());
            assert_eq!(a.apply(&[(k, ZERO)], &[]), Err(TErr::Count));
            let f0 = fallbacks();
            assert_eq!(b.apply_batched(&[(k, ZERO)], &[]), Err(TErr::Count));
            assert_eq!(fallbacks(), f0 + 1, "the batched walk itself must refuse it");
            assert_eq!(a.to_bytes(), b.to_bytes());
        }
    }

    /// The disk arena: the batched apply on a disk store, flushed every few blocks and reopened once, against `apply` on
    /// a memory store: the same snapshots throughout.
    #[test]
    fn batched_apply_on_disk_matches_memory() {
        let _serial = super::super::DISK_TESTS.lock().unwrap_or_else(|e| e.into_inner());
        let dir = std::env::temp_dir().join(alloc::format!("hztrie-batch-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        let mut r = Rng(0x1234_5678_9abc_def1);
        let mut mem = TrieStore::new(true);
        let mut disk = TrieStore::open_dir_cached(&dir, true, 1).unwrap();
        let mut coins = BTreeMap::new();
        let (mut addrs, mut os) = (Vec::new(), Vec::new());
        for blk in 0..200u32 {
            let b = block(&mut r, blk, &coins, &mut addrs, &mut os, false);
            assert_eq!(mem.apply(&b.0, &b.1), disk.apply_batched(&b.0, &b.1), "block {blk}");
            update_coins(&mut coins, &b);
            (mem.height, disk.height) = (blk as u64 + 1, blk as u64 + 1);
            if blk % 9 == 0 { disk.flush().unwrap(); }
            if blk == 120 { disk.flush().unwrap(); drop(disk); disk = TrieStore::open_dir_cached(&dir, true, 1).unwrap(); }
            assert_eq!(mem.to_bytes(), disk.to_bytes(), "block {blk}: snapshot");
            assert_eq!(mem.nodes(), disk.nodes(), "block {blk}: nodes");
        }
        drop(disk);
        let _ = std::fs::remove_dir_all(&dir);
    }

    /// order_free: a permutation of the free list; popped from the end, the densest page comes first, its slots in
    /// ascending order, then the next densest (ties: the lower page); HAZYNC_TRIE_FREE_ORDER=ascending is not tested here
    /// (an env var would leak into the parallel tests).
    #[test]
    fn order_free_pops_dense_pages_first() {
        let mut r = Rng(99);
        // page p (64 slots: r = 64p+1 ..= 64p+64) holds p % 7 free slots
        let mut all: Vec<R> = Vec::new();
        for p in 0..50u64 { for k in 0..p % 7 { all.push(64 * p + 1 + 9 * k + r.below(9)); } }
        let mut sorted = all.clone();
        sorted.sort_unstable();
        sorted.dedup();
        assert_eq!(sorted.len(), all.len());
        let mut v = all.clone();
        order_free(&mut v);
        let mut back = v.clone();
        back.sort_unstable();
        assert_eq!(back, sorted, "a permutation");
        let popped: Vec<R> = v.iter().rev().copied().collect();
        let pg = |x: R| (x - 1) / 64;
        let mut seen = alloc::collections::BTreeSet::new();
        let mut last: Option<(usize, u64)> = None;
        let mut i = 0;
        while i < popped.len() {
            let p = pg(popped[i]);
            assert!(seen.insert(p), "page {p} comes back once, whole");
            let j = i + popped[i..].iter().take_while(|&&x| pg(x) == p).count();
            assert!(popped[i..j].windows(2).all(|w| w[0] < w[1]), "ascending in a page");
            let n = j - i;
            if let Some((ln, lp)) = last { assert!(n < ln || (n == ln && p > lp), "densest first, then the lower page"); }
            last = Some((n, p));
            i = j;
        }
        assert_eq!(pg(popped[0]), 6, "the first page with 6 free slots");
    }

    // ---- the synthetic measurement (not a test: `cargo test --release --lib trie_bench -- --ignored --nocapture`)

    /// A counting arena with DiskArena's slot policy: freed slots are held until a flush, then reused in the order the
    /// flush leaves them (`put` pops from the end). Records every slot written.
    #[derive(Clone, Default)]
    struct Cnt { nodes: Vec<Node>, free: Vec<R>, pending: Vec<R>, log: std::sync::Arc<std::sync::Mutex<Vec<R>>>, dense: bool }
    impl Arena for Cnt {
        fn get(&self, r: R) -> Node { self.nodes[(r - 1) as usize] }
        fn put(&mut self, n: Node) -> R {
            let r = if let Some(r) = self.free.pop() { self.nodes[(r - 1) as usize] = n; r } else { self.nodes.push(n); self.nodes.len() as R };
            self.log.lock().unwrap().push(r);
            r
        }
        fn free(&mut self, r: R) { self.pending.push(r); }
        fn live(&self) -> u64 { (self.nodes.len() - self.free.len() - self.pending.len()) as u64 }
        fn durable(&mut self, _: R, _: bool, _: u64, _: &[u8; 32]) -> Result<(), alloc::string::String> {
            let mut all = core::mem::take(&mut self.free);
            all.append(&mut self.pending);
            // as DiskArena::durable: the page-dense order (order_free), or the old ascending address order
            if self.dense { order_free(&mut all) } else { all.sort_unstable_by(|a, b| b.cmp(a)) }
            self.free = all;
            Ok(())
        }
    }

    fn pages(rs: &[R]) -> usize { let mut p: Vec<u64> = rs.iter().map(|r| ((r - 1) * RECORD as u64) >> 12).collect(); p.sort_unstable(); p.dedup(); p.len() }

    /// Synthetic: a trie warmed by `apply` (the live history's method) with spends and a flush every 10 blocks, so its
    /// free list is scattered as on a long-running disk store; then the same measured blocks on copies of that arena:
    /// `apply` and `apply_batched`, each with the old ascending free order and with `order_free`'s page-dense order.
    /// Per block: records written (puts), distinct 4 KiB pages they fall in,
    /// slots freed, apply wall time; per flush interval: distinct pages. HZ_BENCH_COINS / _BLOCKS / _MARKS / _INS.
    #[test]
    #[ignore]
    fn trie_bench() {
        let env = |k: &str, d: u64| std::env::var(k).ok().and_then(|v| v.parse().ok()).unwrap_or(d);
        let (coins_n, blocks, nm, ni, every) = (env("HZ_BENCH_COINS", 1_000_000), env("HZ_BENCH_BLOCKS", 40), env("HZ_BENCH_MARKS", 2500), env("HZ_BENCH_INS", 3000), env("HZ_BENCH_FLUSH", 10));
        let mut r = Rng(0x5eed_5eed_5eed_5eed);
        let mut unspent: Vec<Key> = Vec::new();
        let mut addrs: Vec<W> = Vec::new();
        let gen = |r: &mut Rng, unspent: &mut Vec<Key>, addrs: &mut Vec<W>, blk: u32, nm: u64, ni: u64| -> Blk {
            let mut marks = Vec::new();
            for _ in 0..nm.min(unspent.len() as u64) {
                let k = unspent.swap_remove(r.below(unspent.len() as u64) as usize);
                marks.push((k, [blk, r.n() as u32, 0, 0, 0, 0, 0, 0]));
            }
            let mut ins = Vec::new();
            for _ in 0..ni {
                // a third of outputs pay an address seen before
                let s = if !addrs.is_empty() && r.below(3) == 0 { addrs[r.below(addrs.len() as u64) as usize] } else { let s = r.w(); addrs.push(s); s };
                let k = key(&s, &r.w());
                unspent.push(k);
                ins.push((k, None, r.n() >> 20));
            }
            (marks, ins)
        };
        let log = std::sync::Arc::new(std::sync::Mutex::new(Vec::new()));
        let mut warm = TrieStore::with_arena(true, Box::new(Cnt { log: log.clone(), ..Default::default() }));
        let t = std::time::Instant::now();
        let mut blk = 0u32;
        while (unspent.len() as u64) < coins_n {
            let b = gen(&mut r, &mut unspent, &mut addrs, blk, ni * 2 / 5, ni * 2);
            warm.apply(&b.0, &b.1).unwrap();
            blk += 1;
            if blk.is_multiple_of(every as u32) { warm.flush().unwrap(); }
            log.lock().unwrap().clear();
        }
        warm.flush().unwrap();
        let root = warm.root;
        // the warm arena, taken out of the store (a Cnt: the only arena type this test puts there)
        let arena: Cnt = *unsafe { Box::from_raw(Box::into_raw(core::mem::replace::<Box<dyn Arena + Send>>(&mut warm.a, Box::new(MemArena::default()))) as *mut Cnt) };
        let live = arena.nodes.len() - arena.free.len();
        let pages_free = pages(&arena.free);
        std::println!("SYNTHETIC trie bench (in-memory counting arena with DiskArena's slot policy; NOT the live box)");
        std::println!("warm: {} unspent coins, {} addresses, {blk} blocks, {live} live nodes, {} free slots in {pages_free} pages \
                       ({:.1} per page holding one), {:.1}s",
                      unspent.len(), addrs.len(), arena.free.len(), arena.free.len() as f64 / pages_free as f64, t.elapsed().as_secs_f64());
        let measured: Vec<Blk> = (0..blocks).map(|i| gen(&mut r, &mut unspent, &mut addrs, blk + i as u32, nm, ni)).collect();
        let mut roots = Vec::new();
        let arms = [("apply, ascending free", false, false), ("apply, dense free", false, true),
                    ("batched, ascending free", true, false), ("batched, dense free", true, true)];
        for (name, batched, dense) in arms {
            let log = std::sync::Arc::new(std::sync::Mutex::new(Vec::new()));
            let mut a = Cnt { log: log.clone(), dense, ..arena.clone() };
            if dense { order_free(&mut a.free); }
            let mut st = TrieStore::with_arena(true, Box::new(a));
            st.root = root;
            let (mut puts, mut pg, mut freed, mut secs, mut ivl_pages, mut ivl) = (0usize, 0usize, 0u64, 0f64, Vec::new(), Vec::new());
            let len0 = arena.nodes.len();
            let mut rs = Vec::new();
            for (i, b) in measured.iter().enumerate() {
                let live0 = st.nodes();
                let t = std::time::Instant::now();
                let root = if batched { st.apply_batched(&b.0, &b.1) } else { st.apply(&b.0, &b.1) }.unwrap();
                secs += t.elapsed().as_secs_f64();
                rs.push(root);
                let w = core::mem::take(&mut *log.lock().unwrap());
                puts += w.len();
                pg += pages(&w);
                freed += (w.len() as u64 + live0) - st.nodes();
                ivl.extend_from_slice(&w);
                if (i as u64 + 1).is_multiple_of(every) { ivl_pages.push(pages(&ivl)); ivl.clear(); st.flush().unwrap(); }
            }
            let n = measured.len() as f64;
            let a: &Cnt = unsafe { &*(&*st.a as *const dyn Arena as *const Cnt) };
            std::println!("{name:>24}: {:.0} records/block ({:.1} MB), {:.0} distinct 4 KiB pages/block ({:.1} MB), {:.0} slots freed/block, \
                           {:.0} pages per {every}-block flush interval, {:.1} ms/block apply, arena grew {} records",
                          puts as f64 / n, puts as f64 * 64.0 / n / 1e6, pg as f64 / n, pg as f64 * 4096.0 / n / 1e6, freed as f64 / n,
                          ivl_pages.iter().sum::<usize>() as f64 / ivl_pages.len().max(1) as f64, secs * 1e3 / n, a.nodes.len() - len0);
            roots.push(rs);
        }
        assert!(roots.iter().all(|r| *r == roots[0]), "the arms' roots differ");
        std::println!("roots identical for all {} measured blocks; {} marks + {} inserts per block", blocks, nm, ni);
    }

}
