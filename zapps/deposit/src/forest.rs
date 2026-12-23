//! `zapp-deposit build --store` (ROADMAP 7.7, #915): a bundle from a block forest already built (a disk store), not
//! a replay of the whole history in memory. Not in the WASM module (lib.rs's tail: the module's bytes stay pinned).

use super::*;

/// The block forest of the core proof's run, heights 0..=its tip: each block's hash, leaf, coin-state digest after it and
/// undo hash (as `history::replay` gives them, or read from a disk store).
pub struct BlockForest {
    pub hashes: Vec<[u8; 32]>,
    pub leaves: Vec<[u8; 32]>,
    pub states: Vec<[u8; 32]>,
    pub undos: Vec<Option<[u8; 32]>>,
}

/// [`make_bundle`] with the block forest given instead of a history: the same bundle (test_deposit.sh compares the
/// bytes), checked against the core proof's block roots in the same way.
#[allow(clippy::too_many_arguments)]
pub fn make_bundle_forest(network: &str, core: &[u8], header_receipts: &[Vec<u8>], forest: Option<&BlockForest>, raw_block: &[u8],
                          height: u32, txid: &[u8; 32], core_tip_mmr_path: &[[u8; 32]], block_mmr_path: Option<&[[u8; 32]]>)
                          -> Result<DepositBundle, String> {
    let cs = core_state(core)?;
    let (header, txs) = libzync::facts::parse_block(raw_block).ok_or("the block does not parse")?;
    let ids: Vec<[u8; 32]> = txs.iter().map(libzync::facts::txid).collect();
    let index = ids.iter().position(|i| i == txid).ok_or("the transaction is not in that block")?;
    let bhash = libzync::facts::header_hash(&header);
    let (forest, mmr_path) = if height <= cs.height {
        let r = forest.ok_or("a block at or below the core tip needs the core run's history.bin")?;
        let n = cs.height as usize + 1;
        if r.leaves.len() != n || r.hashes.len() != n || r.states.len() != n || r.undos.len() != n {
            return Err("the block forest does not end at this core proof's tip".into());
        }
        if r.hashes[height as usize] != bhash { return Err("the block is not the proven chain's at that height (history hash differs)".into()); }
        let (path, roots) = libzync::history::block_path(&r.leaves, height as u64);
        if roots != cs.block_roots { return Err("history.bin is not this core proof's run (its block forest differs)".into()); }
        (Some(ForestOpening { state: hex(&r.states[height as usize]), undo: r.undos[height as usize].map(|u| hex(&u)),
                              path: path.iter().map(|x| hex(x)).collect() }), None)
    } else {
        (None, Some(block_mmr_path.ok_or("a block above the core tip needs its MMR path")?.iter().map(|x| hex(x)).collect()))
    };
    Ok(DepositBundle {
        kind: BUNDLE_KIND.into(), version: BUNDLE_VERSION, network: network.into(), core_receipt: hex(core),
        header_receipts: header_receipts.iter().map(|x| hex(x)).collect(),
        core_tip_mmr_path: core_tip_mmr_path.iter().map(|x| hex(x)).collect(),
        block: DepositBlock {
            height, header: hex(&header), forest, mmr_path, tx: hex(&txs[index].stripped), index: index as u32,
            branch: libzync::facts::merkle_branch(&ids, index).iter().map(|x| hex(x)).collect(),
            coinbase: hex(&txs[0].stripped),
            coinbase_branch: libzync::facts::merkle_branch(&ids, 0).iter().map(|x| hex(x)).collect(),
        },
    })
}
