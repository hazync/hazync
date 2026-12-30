//! `zapp-liveness serve --disk <dir>`: the coin log after the history's last height, kept on disk and extended as the
//! history grows (ROADMAP 7.7, #915), so an answer at the tip no longer rebuilds the whole log in memory.
//!
//! The store is built from `history.bin` alone, by this process alone (one writer, no locking): the same records
//! `history::replay` reads, applied the same way. Nothing in it is trusted: every proof built from it is checked
//! against the store's own roots before it is served, and the caller's verifier checks it against the core proof.
//!
//! Layout of `<dir>`:
//! - `L<l>.bin`: the coin log's level-l nodes, 32 bytes each (level 0 = the leaves, spent ones already flipped)
//! - `starts.bin`: per height, 8 bytes LE, the log's length before that height's appends (its first new position)
//! - `spent.bin`: per position, 12 bytes LE (height, tx, vin) of the spend, or all 0xFF while unspent
//! - `blocks.bin`: per height, 129 bytes: block hash, its block-forest leaf, the coin-state digest after it, then a flag
//!   byte (1: an undo hash follows) and the undo hash (zero without one), as `history::replay`'s block_leaves, states, undos
//! - `sup.bin`: per height, 24 bytes LE: the coin log's length and total value (satoshis) after that height, and where
//!   its roots start in `suproots.bin` (counted in roots): the preimage of the block's coin-state digest, for a supply fact
//! - `suproots.bin`: those roots, 32 bytes each: per height, the present ones (one per set bit of the length), highest level first
//! - `STATE`: `<height> <block hash hex> <log length>`, written (atomically) after every catch-up
//! - `DIRTY`: present while a catch-up is being written; a store found DIRTY is rebuilt from scratch

use libzync::coinlog::{spent, spender, H};
use libzync::coinlog_forest::{NodeStore, Nodes};
use libzync::history::Rec;
use libzync::liveness::{Coin, Proof, State};
use std::fs::{File, OpenOptions};
use std::io::{Read, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};

#[cfg(unix)]
fn read_at(f: &File, buf: &mut [u8], off: u64) -> std::io::Result<()> {
    std::os::unix::fs::FileExt::read_exact_at(f, buf, off)
}
#[cfg(unix)]
fn write_at(f: &File, buf: &[u8], off: u64) -> std::io::Result<()> {
    std::os::unix::fs::FileExt::write_all_at(f, buf, off)
}
#[cfg(windows)]
fn read_at(f: &File, mut buf: &mut [u8], mut off: u64) -> std::io::Result<()> {
    while !buf.is_empty() {
        let n = std::os::windows::fs::FileExt::seek_read(f, buf, off)?;
        if n == 0 { return Err(std::io::ErrorKind::UnexpectedEof.into()); }
        buf = &mut buf[n..];
        off += n as u64;
    }
    Ok(())
}
#[cfg(windows)]
fn write_at(f: &File, mut buf: &[u8], mut off: u64) -> std::io::Result<()> {
    while !buf.is_empty() {
        let n = std::os::windows::fs::FileExt::seek_write(f, buf, off)?;
        if n == 0 { return Err(std::io::ErrorKind::WriteZero.into()); }
        buf = &buf[n..];
        off += n as u64;
    }
    Ok(())
}

fn rw(p: &Path) -> std::io::Result<File> {
    OpenOptions::new().read(true).write(true).create(true).truncate(false).open(p)
}

/// The coin log's nodes, one file per level, every level stored.
pub struct FileNodes {
    dir: PathBuf,
    files: Vec<File>,
    counts: Vec<u64>,
}

impl FileNodes {
    fn open(dir: &Path) -> std::io::Result<FileNodes> {
        let mut d = FileNodes { dir: dir.to_path_buf(), files: Vec::new(), counts: Vec::new() };
        loop {
            let p = dir.join(format!("L{}.bin", d.files.len()));
            if !p.exists() { break; }
            let f = rw(&p)?;
            let n = f.metadata()?.len() / 32;
            d.files.push(f);
            d.counts.push(n);
        }
        Ok(d)
    }
    /// Cuts every level back to what `n` leaves make (undoes appends; flips are never past a clean state's length).
    fn truncate_to(&mut self, n: u64) -> std::io::Result<()> {
        for l in 0..self.files.len() {
            let c = n >> l;
            if c < self.counts[l] {
                self.files[l].set_len(c * 32)?;
                self.counts[l] = c;
            }
        }
        Ok(())
    }
    fn sync(&self) -> std::io::Result<()> {
        self.files.iter().try_for_each(|f| f.sync_data())
    }
}

impl Nodes for FileNodes {
    fn levels(&self) -> usize {
        self.files.len()
    }
    fn count(&self, l: usize) -> u64 {
        self.counts.get(l).copied().unwrap_or(0)
    }
    fn get(&self, l: usize, i: u64) -> H {
        assert!(i < self.counts[l], "liveness store: node {l}/{i} past the end");
        let mut b = [0u8; 32];
        read_at(&self.files[l], &mut b, 32 * i).unwrap_or_else(|e| panic!("liveness store L{l}: {e}"));
        b
    }
    fn put(&mut self, l: usize, i: u64, h: H) {
        assert!(i < self.counts[l], "liveness store: node {l}/{i} past the end");
        write_at(&self.files[l], &h, 32 * i).unwrap_or_else(|e| panic!("liveness store L{l}: {e}"));
    }
    fn append(&mut self, l: usize, h: H) {
        if l == self.files.len() {
            let f = rw(&self.dir.join(format!("L{l}.bin"))).unwrap_or_else(|e| panic!("liveness store L{l}: {e}"));
            f.set_len(0).unwrap_or_else(|e| panic!("liveness store L{l}: {e}"));
            self.files.push(f);
            self.counts.push(0);
        }
        let n = self.counts[l];
        write_at(&self.files[l], &h, 32 * n).unwrap_or_else(|e| panic!("liveness store L{l}: {e}"));
        self.counts[l] = n + 1;
    }
}

const UNSPENT: [u8; 12] = [0xFF; 12];
const BLOCK_REC: u64 = 129;
/// One height's entry in `sup.bin`.
const SUP_REC: u64 = 24;
/// How much of history.bin a catch-up reads at a time.
const CHUNK: u64 = 32 << 20;

/// One height's entry in `blocks.bin`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct BlockRec {
    pub hash: H,
    pub leaf: H,
    pub state: H,
    pub undo: Option<H>,
}

/// The store at a height.
pub struct DiskLog {
    dir: PathBuf,
    log: NodeStore<FileNodes>,
    starts: File,
    spent: File,
    blocks: File,
    sup: File,
    suproots: File,
    /// The last height applied, its block hash; None for an empty store.
    tip: Option<(u32, H)>,
    /// How far into history.bin the records applied so far reach.
    hist_off: u64,
}

fn hexs(b: &[u8]) -> String {
    b.iter().map(|x| format!("{x:02x}")).collect()
}

fn unhex32(s: &str) -> Option<H> {
    if s.len() != 64 { return None; }
    let mut h = [0u8; 32];
    for (i, c) in h.iter_mut().enumerate() {
        *c = u8::from_str_radix(s.get(2 * i..2 * i + 2)?, 16).ok()?;
    }
    Some(h)
}

impl DiskLog {
    /// Opens the store in `dir` (creating it), or rebuilds it empty if it was left mid-write or is unreadable.
    pub fn open(dir: &Path) -> std::io::Result<DiskLog> {
        std::fs::create_dir_all(dir)?;
        if let Ok(d) = Self::open_clean(dir) {
            return Ok(d);
        }
        // DIRTY, or a STATE that does not match the files: start again (the history rebuilds it)
        for e in std::fs::read_dir(dir)?.flatten() {
            let n = e.file_name().to_string_lossy().to_string();
            if n.ends_with(".bin") || n == "STATE" || n == "STATE.tmp" || n == "DIRTY" {
                std::fs::remove_file(e.path())?;
            }
        }
        Self::open_clean(dir).map_err(|e| std::io::Error::new(std::io::ErrorKind::InvalidData, format!("liveness store: {e}")))
    }

    fn open_clean(dir: &Path) -> Result<DiskLog, String> {
        if dir.join("DIRTY").exists() {
            return Err("dirty".into());
        }
        let e = |e: std::io::Error| e.to_string();
        let mut log = NodeStore::with_nodes(FileNodes::open(dir).map_err(e)?);
        let starts = rw(&dir.join("starts.bin")).map_err(e)?;
        let spent = rw(&dir.join("spent.bin")).map_err(e)?;
        let blocks = rw(&dir.join("blocks.bin")).map_err(e)?;
        let sup = rw(&dir.join("sup.bin")).map_err(e)?;
        let suproots = rw(&dir.join("suproots.bin")).map_err(e)?;
        let (tip, len) = match std::fs::read_to_string(dir.join("STATE")) {
            Err(_) => (None, 0),
            Ok(s) => {
                let f: Vec<&str> = s.split_whitespace().collect();
                let bad = || "STATE".to_string();
                if f.len() != 3 { return Err(bad()); }
                let h: u32 = f[0].parse().map_err(|_| bad())?;
                let hash = unhex32(f[1]).ok_or_else(bad)?;
                let len: u64 = f[2].parse().map_err(|_| bad())?;
                (Some((h, hash)), len)
            }
        };
        // a clean store holds exactly STATE's length; appends past it (none, when clean) are cut
        if log.len() < len { return Err("short log".into()); }
        log.nodes.truncate_to(len).map_err(e)?;
        let heights = tip.map(|(h, _)| h as u64 + 1).unwrap_or(0);
        if starts.metadata().map_err(e)?.len() < 8 * heights || spent.metadata().map_err(e)?.len() < 12 * len
            || blocks.metadata().map_err(e)?.len() < BLOCK_REC * heights
            || sup.metadata().map_err(e)?.len() < SUP_REC * heights {
            // a store from before sup.bin is short here too, and is rebuilt
            return Err("short index".into());
        }
        // the roots the last height's row reaches
        let nroots = if heights == 0 { 0 } else {
            let mut r = [0u8; SUP_REC as usize];
            read_at(&sup, &mut r, SUP_REC * (heights - 1)).map_err(e)?;
            let n = u64::from_le_bytes(r[..8].try_into().unwrap());
            if n != len { return Err("sup.bin's last length is not STATE's".into()); }
            u64::from_le_bytes(r[16..].try_into().unwrap()) + n.count_ones() as u64
        };
        if suproots.metadata().map_err(e)?.len() < 32 * nroots { return Err("short roots".into()); }
        sup.set_len(SUP_REC * heights).map_err(e)?;
        suproots.set_len(32 * nroots).map_err(e)?;
        starts.set_len(8 * heights).map_err(e)?;
        spent.set_len(12 * len).map_err(e)?;
        blocks.set_len(BLOCK_REC * heights).map_err(e)?;
        Ok(DiskLog { dir: dir.to_path_buf(), log, starts, spent, blocks, sup, suproots, tip, hist_off: 0 })
    }

    pub fn tip(&self) -> Option<u32> {
        self.tip.map(|(h, _)| h)
    }

    /// Heights 0..=upto of `blocks.bin` (upto at most the store's tip).
    pub fn blocks(&self, upto: u32) -> Result<Vec<BlockRec>, String> {
        let tip = self.tip().ok_or("the store is empty")?;
        if upto > tip { return Err(format!("the store reaches block {tip}, not {upto}")); }
        let mut b = vec![0u8; (BLOCK_REC * (upto as u64 + 1)) as usize];
        read_at(&self.blocks, &mut b, 0).map_err(|e| e.to_string())?;
        Ok(b.chunks_exact(BLOCK_REC as usize).map(|c| BlockRec {
            hash: c[..32].try_into().unwrap(), leaf: c[32..64].try_into().unwrap(), state: c[64..96].try_into().unwrap(),
            undo: (c[96] == 1).then(|| c[97..].try_into().unwrap()),
        }).collect())
    }

    /// The supply fact for block `height` against a core proof at `tip` (at most the store's tip): its coin totals
    /// after it and its path in the block forest of heights 0..=tip. The caller's verifier checks it against the proof.
    pub fn supply(&self, height: u32, tip: u32) -> Result<swiftsync_verify::SupplyFact, String> {
        if height > tip { return Err(format!("block {height} is above {tip}")); }
        let blocks = self.blocks(tip)?;
        let e = |e: std::io::Error| e.to_string();
        let mut r = [0u8; SUP_REC as usize];
        read_at(&self.sup, &mut r, SUP_REC * height as u64).map_err(e)?;
        let leaves = u64::from_le_bytes(r[..8].try_into().unwrap());
        let value = u64::from_le_bytes(r[8..16].try_into().unwrap());
        let at = u64::from_le_bytes(r[16..].try_into().unwrap());
        let mut roots = vec![0u8; 32 * leaves.count_ones() as usize];
        read_at(&self.suproots, &mut roots, 32 * at).map_err(e)?;
        let leaf_list: Vec<H> = blocks.iter().map(|b| b.leaf).collect();
        let (path, _) = libzync::history::block_path(&leaf_list, height as u64);
        let b = &blocks[height as usize];
        let mut d = b.hash; d.reverse();
        Ok(swiftsync_verify::SupplyFact {
            height, hash: hexs(&d), utxo_leaves: leaves, utxo_value: value,
            utxo_roots: roots.chunks_exact(32).map(hexs).collect(),
            undo: b.undo.as_ref().map(|u| hexs(u)),
            block_path: path.iter().map(|x| hexs(x)).collect(),
        })
    }

    /// Applies history records past the store's tip, from `history` (append-only). A record that does not continue the
    /// store's chain (a different block at the store's tip) means the history was replaced: the store is rebuilt.
    pub fn catch_up(&mut self, history: &Path) -> Result<(), String> {
        let mut f = File::open(history).map_err(|e| format!("{}: {e}", history.display()))?;
        let size = f.metadata().map_err(|e| e.to_string())?.len();
        if self.hist_off == 0 || size < self.hist_off {
            // first call (or a history that shrank): find where the store's tip record ends
            self.hist_off = self.offset_after_tip(&mut f, size, history)?;
        }
        // in bounded chunks: memory stays at one chunk's records however far behind the store is (a chunk always holds
        // at least one whole record: it grows to fit one bigger than itself)
        let mut chunk: u64 = CHUNK;
        while self.hist_off < size {
            f.seek(SeekFrom::Start(self.hist_off)).map_err(|e| e.to_string())?;
            let mut b = Vec::new();
            (&mut f).take(chunk.min(size - self.hist_off)).read_to_end(&mut b).map_err(|e| e.to_string())?;
            let first = self.tip().map(|h| h + 1).unwrap_or(0);
            let (recs, used) = decode_from(&b, first);
            if recs.is_empty() {
                if (b.len() as u64) < chunk { break; }   // a torn or foreign tail: wait for the writer
                chunk *= 2;
                continue;
            }
            self.apply(&recs)?;
            self.hist_off += used as u64;
            chunk = CHUNK;
        }
        Ok(())
    }

    /// The byte offset in history.bin just past the record at the store's tip (0 for an empty store), checking that
    /// record is the store's block. A mismatch rebuilds the store from nothing.
    fn offset_after_tip(&mut self, f: &mut File, size: u64, history: &Path) -> Result<u64, String> {
        let Some((th, thash)) = self.tip else { return Ok(0) };
        let (n, _good, _torn, starts) = libzync::history::scan_prefix(size, |off, buf| {
            let _ = f.seek(SeekFrom::Start(off));
            let mut got = 0;
            while got < buf.len() {
                match f.read(&mut buf[got..]) { Ok(0) | Err(_) => break, Ok(k) => got += k }
            }
            got
        });
        let ok = (th as u64) < n && {
            let mut h = [0u8; 52];
            f.seek(SeekFrom::Start(starts[th as usize])).ok();
            f.read_exact(&mut h).is_ok() && h[4..36] == thash
        };
        if !ok {
            eprintln!("zapp-liveness: the store's block {th} is not in {}; rebuilding the store", history.display());
            std::fs::write(self.dir.join("DIRTY"), b"").map_err(|e| e.to_string())?;
            *self = DiskLog::open(&self.dir).map_err(|e| e.to_string())?;
            return Ok(0);
        }
        let mut h = [0u8; 52];
        f.seek(SeekFrom::Start(starts[th as usize])).map_err(|e| e.to_string())?;
        f.read_exact(&mut h).map_err(|e| e.to_string())?;
        let (_, len) = libzync::history::header_len(&h);
        Ok(starts[th as usize] + len)
    }

    fn apply(&mut self, recs: &[Rec]) -> Result<(), String> {
        let e = |e: std::io::Error| e.to_string();
        let dirty = self.dir.join("DIRTY");
        File::create(&dirty).and_then(|f| f.sync_all()).map_err(e)?;
        for r in recs {
            for &(p, t, v) in &r.flips {
                if p >= self.log.len() {
                    return Err(format!("history: block {} spends position {p} past the end of the log", r.height));
                }
                let mut s = [0u8; 12];
                read_at(&self.spent, &mut s, 12 * p).map_err(e)?;
                if s != UNSPENT {
                    return Err(format!("history: block {} spends position {p} twice", r.height));
                }
                let orig = self.log.leaf(p);
                self.log.set(p, spent(&orig, &spender(r.height, t, v)));
                let mut s = [0u8; 12];
                s[..4].copy_from_slice(&r.height.to_le_bytes());
                s[4..8].copy_from_slice(&t.to_le_bytes());
                s[8..].copy_from_slice(&v.to_le_bytes());
                write_at(&self.spent, &s, 12 * p).map_err(e)?;
            }
            write_at(&self.starts, &self.log.len().to_le_bytes(), 8 * r.height as u64).map_err(e)?;
            for l in &r.appends {
                write_at(&self.spent, &UNSPENT, 12 * self.log.len()).map_err(e)?;
                self.log.push(*l);
            }
            // the block's leaf in the block forest, as replay computes it
            let roots = self.log.roots();
            let st = libzync::facts::utxo_state(self.log.len(), r.value, &roots);
            // the digest's preimage, for supply facts: length, value, where this height's roots start, then the roots
            let at = self.suproots.metadata().map_err(e)?.len() / 32;
            let mut s = [0u8; SUP_REC as usize];
            s[..8].copy_from_slice(&self.log.len().to_le_bytes());
            s[8..16].copy_from_slice(&r.value.to_le_bytes());
            s[16..].copy_from_slice(&at.to_le_bytes());
            write_at(&self.sup, &s, SUP_REC * r.height as u64).map_err(e)?;
            let present: Vec<u8> = roots.iter().rev().flatten().flat_map(|x| x.iter().copied()).collect();
            write_at(&self.suproots, &present, 32 * at).map_err(e)?;
            let leaf = libzync::undo::block_leaf_any(&r.hash, r.height, &st, r.undo.as_ref());
            let mut b = [0u8; BLOCK_REC as usize];
            b[..32].copy_from_slice(&r.hash);
            b[32..64].copy_from_slice(&leaf);
            b[64..96].copy_from_slice(&st);
            if let Some(u) = &r.undo { b[96] = 1; b[97..].copy_from_slice(u); }
            write_at(&self.blocks, &b, BLOCK_REC * r.height as u64).map_err(e)?;
            self.tip = Some((r.height, r.hash));
        }
        self.log.nodes.sync().map_err(e)?;
        self.starts.sync_data().map_err(e)?;
        self.spent.sync_data().map_err(e)?;
        self.blocks.sync_data().map_err(e)?;
        self.sup.sync_data().map_err(e)?;
        self.suproots.sync_data().map_err(e)?;
        let (h, hash) = self.tip.expect("applied a record");
        let tmp = self.dir.join("STATE.tmp");
        let mut sf = File::create(&tmp).map_err(e)?;
        writeln!(sf, "{h} {} {}", hexs(&hash), self.log.len()).map_err(e)?;
        sf.sync_all().map_err(e)?;
        std::fs::rename(&tmp, self.dir.join("STATE")).map_err(e)?;
        std::fs::remove_file(&dirty).map_err(e)?;
        File::open(&self.dir).and_then(|d| d.sync_all()).map_err(e)?;
        Ok(())
    }

    /// The liveness proof for `coin` at the store's tip: its position (looked up among its creating block's appends),
    /// its state and its path. Checked against the store's own roots before it is returned.
    pub fn prove_at_tip(&self, coin: &Coin) -> Result<Proof, String> {
        let (tip, _) = self.tip.ok_or("the liveness store is empty")?;
        if coin.height > tip {
            return Err("that coin is not in the coin log after that height (not yet created)".into());
        }
        let start = |h: u32| -> Result<u64, String> {
            if h > tip { return Ok(self.log.len()); }
            let mut b = [0u8; 8];
            read_at(&self.starts, &mut b, 8 * h as u64).map_err(|e| e.to_string())?;
            Ok(u64::from_le_bytes(b))
        };
        let (lo, hi) = (start(coin.height)?, start(coin.height + 1)?);
        // the latest equal leaf wins, as replay's rposition (two equal leaves cannot exist: a leaf hashes its height)
        for p in (lo..hi).rev() {
            let mut s = [0u8; 12];
            read_at(&self.spent, &mut s, 12 * p).map_err(|e| e.to_string())?;
            let state = if s == UNSPENT {
                State::Unspent
            } else {
                let u = |i: usize| u32::from_le_bytes(s[i..i + 4].try_into().unwrap());
                State::Spent { height: u(0), tx: u(4), vin: u(8) }
            };
            if self.log.leaf(p) != libzync::liveness::state_leaf(coin, state) {
                continue;
            }
            let proof = Proof { coin: coin.clone(), state, at: tip, pos: p, path: self.log.path(p), opening: None };
            self.self_check(&proof)?;
            return Ok(proof);
        }
        Err("that coin is not in the coin log after that height (not yet created, never a leaf: unspendable, or created and spent in one block)".into())
    }

    fn self_check(&self, p: &Proof) -> Result<(), String> {
        let roots = self.log.roots();
        let c = libzync::liveness::Chain {
            height: p.at, utxo_roots: &roots, utxo_leaves: self.log.len(), block_roots: &[], block_leaves: 0, undo_from: u32::MAX,
        };
        libzync::liveness::check(p, &c).map_err(|e| format!("liveness store: a proof failed its own check ({}); not served", e.text()))
    }
}

/// Records from `b` whose heights run on from `first`, and the bytes they take (a torn or foreign tail is left).
fn decode_from(b: &[u8], first: u32) -> (Vec<Rec>, usize) {
    let mut out = Vec::new();
    let mut off = 0usize;
    while off + libzync::history::HEADER_LEN <= b.len() {
        let h: [u8; 52] = b[off..off + 52].try_into().unwrap();
        let (height, len) = libzync::history::header_len(&h);
        let end = off + len as usize;
        if height != first + out.len() as u32 || end > b.len() {
            break;
        }
        out.push(decode_rec(&b[off..end]));
        off = end;
    }
    (out, off)
}

/// One whole record (its length already checked against its header): history.rs's layout, Rec::encode's inverse.
fn decode_rec(b: &[u8]) -> Rec {
    let u32le = |o: usize| u32::from_le_bytes(b[o..o + 4].try_into().unwrap());
    let u64le = |o: usize| u64::from_le_bytes(b[o..o + 8].try_into().unwrap());
    let h32 = |o: usize| -> H { b[o..o + 32].try_into().unwrap() };
    let (height, hash, value) = (u32le(0), h32(4), u64le(36));
    let nf = u32le(44) as usize;
    let na_raw = u32le(48);
    let (na, has_undo) = ((na_raw & !(1 << 31)) as usize, na_raw & (1 << 31) != 0);
    let mut o = 52;
    let flips = (0..nf).map(|_| { let f = (u64le(o), u32le(o + 8), u32le(o + 12)); o += 16; f }).collect();
    let appends = (0..na).map(|_| { let l = h32(o); o += 32; l }).collect();
    let undo = has_undo.then(|| h32(o));
    Rec { height, hash, value, flips, appends, undo }
}
