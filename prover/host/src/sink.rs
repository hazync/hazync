//! Where a guest's input goes. The input writers (chunk, trie, aggregate, join) write to a `Sink`: `Stream`, the
//! engine's input file (engine/, whose guest reads the serde word stream RISC Zero's did: hazync-journal, byte-identical
//! to risc0-zkvm 3.1.0's, engine/journal/compat). Host-side only: no guest byte changes. RISC Zero's ExecutorEnvBuilder
//! was the other sink until CUTOVER C8 step 4; the byte identity of the two was checked then on five real blocks'
//! anchors, witnesses and chunk splits (C8 step 1, engine/C8_PLAN.md), and the engine has read these streams since.

pub(crate) trait Sink {
    fn write<T: serde::Serialize>(&mut self, x: &T);
    fn write_slice<T: bytemuck::Pod>(&mut self, x: &[T]);
}

/// The input stream as the guest reads it: serde words (little-endian) for `write`, raw bytes for `write_slice`.
/// Proofs a guest verifies are passed to the engine beside it, never in it.
#[derive(Default)]
pub(crate) struct Stream(pub Vec<u8>);

impl Sink for Stream {
    fn write<T: serde::Serialize>(&mut self, x: &T) {
        for w in hazync_journal::serde::to_vec(x).unwrap() { self.0.extend_from_slice(&w.to_le_bytes()); }
    }
    fn write_slice<T: bytemuck::Pod>(&mut self, x: &[T]) { self.0.extend_from_slice(bytemuck::cast_slice(x)); }
}

/// The streams of C8 step 1's identity test, pinned: five real blocks' anchors, witnesses and chunk splits (whole,
/// halves) as this host writes them, by SHA-256. At C8 step 1 (bd10e3cd) these bytes were checked equal to
/// risc0_zkvm::serde's; RISC Zero left this graph at C8 step 4, so the bytes are pinned instead (the anchor's self_id is
/// zero since step 4: build_full's states are proved by no image). A change here changes what every guest reads.
/// Re-pinned 05.12.2026 for hazync#816: every transaction carries one more word (0, or a split run's state and digest
/// after it), and a transaction the halves split carries only its own inputs' scripts; its pubkey hints are its own inputs' only.
#[cfg(test)]
pub(crate) mod pinned_streams {
    use super::*;

    /// build_full_from sets the block MTP that write_chunk_inputs reads (HZ_BLOCK_MTP, process-wide): a test that
    /// builds a witness while this one writes streams would change its bytes. Such tests hold this lock.
    pub(crate) static BUILD_FULL_LOCK: std::sync::Mutex<()> = std::sync::Mutex::new(());

    #[test]
    fn real_blocks_streams_are_pinned() {
        let _g = BUILD_FULL_LOCK.lock().unwrap_or_else(|e| e.into_inner());
        let want = [
            ("block_130000.json", "e7f11ea6f1b6db3c4191e0cfa62c69d74aad3a538ebccd009c4c9da7bafc84e7"),
            ("block_140000.json", "ddbb92c317a874f8e80434971de8e741636ef4563ccd94970a15a93560f771b6"),
            ("block_741000.json", "5e9e8f2bd4995d51c30ea924675e6a824b8d3df11ea962ceb8e7b585d85672ed"),
            ("block_962000.json", "2f35ccfd55c0abc2ac6b2231cd9907bd12fce2558d0ec9d39f4e163d3ff76307"),
            ("block_965500.json", "17dc4e5d068e8d889c40eec0483891302710c3acc7afc829d3beb93124bcee00"),
        ];
        for (f, pin) in want {
            let p = format!("{}/../{f}", env!("CARGO_MANIFEST_DIR"));
            let t = std::fs::read_to_string(&p).unwrap_or_else(|e| panic!("{p}: {e}"));
            let (anchor, w) = crate::build_full_from(serde_json::from_str(&t).unwrap());
            let mut a = Stream::default();
            a.write(&anchor);
            a.write(&w);
            let k = w.inputs.len();
            for (lo, hi) in [(0, k), (0, k / 2), (k / 2, k)] { crate::chunks::write_chunk_inputs(&mut a, &w, lo, hi); }
            assert_eq!(crate::state_journal_bytes(&anchor), { let mut s = Stream::default(); s.write(&anchor); s.0 });
            use sha2::Digest;
            assert_eq!(crate::hex(&sha2::Sha256::digest(&a.0)), pin, "{f}: the stream moved ({} bytes)", a.0.len());
        }
    }
}
