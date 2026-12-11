//! Chunking a block for proving: the per-input cost model, packing inputs into chunks, and the chunk's input stream
//! (write_chunk_inputs) shared by libzync-prove-range, libzync-hints and engine-export.

use bitcoin::{Transaction, TxOut};
use bitcoin::consensus::deserialize;
use crate::{BlockWitness, HZ_BLOCK_MTP, header_hash};
use crate::lz::lz_bundle;

// ---- Chunk packing: balance predicted work, not input counts (#132) ----
//
// An input's cost is dominated by EC verification — ~95% of proving, per docs/ACCELERATION.md — and how
// many signature checks an input performs depends on its script type, not on it being one input. A
// keypath taproot spend is one verify; a 15-of-15 bare multisig is fifteen. Splitting a block into equal
// INPUT COUNTS therefore leaves chunks with very unequal work, and since chunks prove in parallel a
// block's wall-clock is its slowest chunk. The straggler caps the fan-out however many GPUs are added.
//
// Chunks stay CONTIGUOUS and in input order; only their widths vary. That is not a simplification, it
// is required: the guest's `aggregate()` concatenates each chunk's `binds` in receipt order and
// `validate_block` indexes the result by the block's own input index. Reordering inputs across chunks
// would need each chunk to commit its indices and the aggregate to scatter rather than concatenate —
// a guest change, hence a new METHOD_ID, hence every existing proof invalidated. Widths are free.

// Per-input cost in guest cycles. FITTED to measurement, not assumed: `chunk-profile` was run over
// block 741000 in execute mode and these two coefficients reproduce every one of the 16 chunks' real
// cycle counts to within ~1%.
//
// REFITTED TWICE for #135, and the pattern is the point: every time a byte-scaling cost is removed the
// coefficient drops and the model must be re-measured, or the packer optimises against work that is no
// longer there.
//
//   182  serde `env::read` payload, transaction shipped per input
//    36  read_slice payload (the ~147 cycles/byte serde cost removed)
//     6  payload grouped per transaction (deserialise and Init now run once, not once per input)
//
// Each stale value did visible harm: at 182 the measured straggler was 1.64x, WORSE than not packing by
// cost at all, because byte-heavy chunks were rated far more expensive than they had become. The EC
// coefficient has not moved across any of it.
//
// What remains in the byte term is mostly `input_bind`, which still hashes the whole transaction once
// per input. That is ~2.5 cycles/byte of the 6 and is the next thing to disappear if it is ever hoisted.
//
// The byte term is the part that is easy to get wrong, and costing purely by EC verifies does get it
// wrong. Every ChunkInput carries the WHOLE spending transaction and the WHOLE prevouts blob, so a
// many-input transaction ships and re-hashes its entire body once per input. On block 741000's fattest
// chunks that marshalling is ~63% of the cycles — chunk 11 and chunk 1 have identical input counts and
// identical EC counts, and chunk 1 costs 2.5x more purely because its transactions are bigger. An
// EC-only model rates them equal and packs them as if they were.
//
// Only the RATIO matters: the packer compares costs and never predicts a wall-clock.
// hazync#190 ARMED. The packer branch shipped this EQUAL to COST_PER_SCHNORR_OP on purpose, so that
// giving the packer a curve dimension was a provable no-op: same costs, same partition, same chunks.
// Arming it is the one-line edit that branch's own comment describes.
//
// MEASURED 2026-08-29, block 962,000, 16/16 paired chunks on one L40S at po2 22: with bigint2 on,
// per-chunk speedup runs 2.046x to 4.813x and correlates with TAPROOT SHARE at -0.875 -- a 24.2%
// taproot chunk gets 2.0x where an all-ECDSA chunk gets 4.8x. The packer, balancing PRE-acceleration
// cost, predicts all 16 chunks within 1.00x, and bigint2 then takes the real straggler from 1.054 to
// 2.118. A block's wall-clock is its SLOWEST chunk, so that doubling is worth ~7 cards.
//
// Only the RATIO matters -- the packer compares costs and never predicts a wall-clock.

/// Runtime override for a packing constant.
///
/// ⛔ These constants are CALIBRATED PER BUILD MODE, and since v0.21.0 the defaults are **CORE's**
/// — the canonical channel (hazync#225). They are the PER-CURVE fit of 2026-09-01, measured on
/// block 962,000 with the field backend over 32 chunk executions, and they took the straggler
/// 1.311 -> 1.210 (8.89 -> 8.28 cards). Core's cost fits this shape at 6.6% mean error.
///
/// ⚠ They are WRONG for the other two channels, and not mildly: the same refit moves Ghost's
/// straggler 1.407 -> 1.884, about a card, because Ghost's cost is NOT close to linear in
/// `(ecdsa, schnorr, bytes, inputs)` — 15.2% mean error. A Ghost or stock build must override.
///
/// The previous defaults were #139's: EC 141,612 with Schnorr 13.8x higher, because #139
/// accelerates ECDSA only. **Core has no #139** — its field backend accelerates both curves, and
/// the per-curve fit measured the residual difference between them at just 1.11x.
///
/// Why a wrong predictor is dangerous rather than merely suboptimal: the packer balances its own
/// predictor perfectly, so the error never surfaces as a bad straggler number — it surfaces as a
/// bad BLOCK. Under the old defaults real chunk cycles spanned 33.6 M to 352 M across chunks the
/// model priced identically at 125.4 M: a straggler of 1.563x, WORSE than not packing at all.
///
/// Host-side only. Nothing here reaches the guest, so none of it moves METHOD_ID.
pub(crate) fn cost_const(var: &str, default: u64) -> u64 {
    std::env::var(var).ok().and_then(|s| s.parse().ok()).unwrap_or(default)
}

pub(crate) const COST_PER_EC_OP: u64 = 417_798;
/// Schnorr (BIP340) verification cost, tracked SEPARATELY from ECDSA.
///
/// The split is load-bearing: a block's wall-clock is its SLOWEST chunk, so a packer blind to the
/// curve mix over-loads taproot-heavy chunks. Simulated on block 962,000 — only 2.7% Schnorr, the
/// mildest case available — a blind packer turns #139's 6.95x into 2.95x.
///
/// CORE (canonical; this default): the per-curve fit measured Schnorr at **1.11x** ECDSA, 462,435
/// against 417,798. Not parity — Schnorr still pays lift_x through xonly_pubkey_load and the
/// tagged challenge hash on top of the shared double-scalar-mul — but nothing like the 13.8x of a
/// one-curve accelerator, because Core's field backend speeds up both.
///
/// ⚠ GHOST history, kept because it remains a live trap there. Under #139 this sat at 1,950,000
/// (13.8x). Once G3 (patches/0006) put Schnorr through the SAME bigint2 accelerator, setting it
/// EQUAL to COST_PER_EC_OP was the obvious inference — and MEASURED WORSE: straggler 1.361 ->
/// 1.539, a whole card. 93 of the block's 145 Schnorr inputs sit in one chunk, so repricing them
/// down made the packer over-load it. 1,950,000 was not RIGHT either, merely the pre-#139 stock
/// ECDSA cost that happened to pack well. Ghost still has no honest fit — docs/history/BUILDS.md §3.
pub(crate) const COST_PER_SCHNORR_OP: u64 = 462_435;

/// What a verify costs when its public key was ALREADY decompressed earlier in the same chunk.
///
/// The decompression memo is per-chunk, so key reuse is worth real time — and it is not modelled
/// anywhere, which is a third axis the packer is blind to after curve and bytes. MEASURED: chunks 8
/// and 12 of block 962,000 have the same input count, the same EC verify count and the same byte
/// size, and came in at 45 s against 162 s. That is 3.6x from key reuse alone.
///
/// Derived from the post-G1 profile of the chunk work: hazync_ecmult_verify 561 M, hazync_lift_x
/// 254 M, scalar inverse 147 M ⇒ the decompression a memo hit avoids is 26.4% of per-verify EC work,
/// so a repeat costs ~0.736 of a fresh key. On block 962,000, 6,913 verifying inputs use only 2,160
/// distinct keys, so 68.8% of inputs take this discount.
///
/// ⛔ NOT refit for Core, deliberately. 104,222 came from a post-G1 (#139) profile as 0.736 of a
/// fresh key, and Core's liftx hint (patches/0013) removes most of the decompression that discount
/// exists to price — so the true Core ratio is very likely nearer parity. It is left alone because
/// the straggler 1.210 that justifies this channel was MEASURED with this value; changing it would
/// invalidate that measurement. Refitting it is open work, not a shipping blocker.
// hazync#226. 104,222 was 0.736 x the OLD COST_PER_EC_OP (141,612). That sibling was refit to
// 417,798 and this one was left as an ABSOLUTE, so the ratio silently became 0.249 — a number
// nobody chose. 350,000 is the measured optimum on block 962,000 (straggler 1.0806 against 1.7686
// at 104,222), and it keeps the ratio in the 0.74-0.84 band the fit actually supports.
//
// ⚠ This constant is INERT unless HAZYNC_PACK_KEYS=1: repeat_savings() is behind that gate and it
// is off by default. Refit anyway, because at 104,222 the gate is a LANDMINE — enabling it measures
// 1.7686 on block 962,000 and 1.9016 on 965,978, both far worse than not pricing repeats at all.
pub(crate) const COST_PER_EC_OP_REPEAT: u64 = 350_000;
// An input that verifies no signature still costs something to read, deserialise and hash.
// CORE per-curve fit (2026-09-01): 41,387 fixed cycles per input, 2 cycles per witness byte.
// ⚠ The byte term moves 6 -> 2 and the base 34,000 -> 41,387. With the EC term corrected upward
// (141,612 -> 417,798 — it was 3.2x too low) the fit shifts weight off bytes and onto inputs.
pub(crate) const COST_INPUT_BASE: u64 = 41_387;
pub(crate) const COST_PER_INPUT_BYTE: u64 = 2;

/// Signature verifications an input performs, split by CURVE rather than merely counted.
///
/// The split is the whole point: `total()` is what the packer used before #139 and what the profile
/// display still wants, but the two fields are priced separately because #139 accelerates only one of
/// them. Taproot -- both key path and script path -- is BIP340 Schnorr; everything else is ECDSA.
#[derive(Clone, Copy, Default, PartialEq, Eq, Debug)]
pub(crate) struct SigOps { pub(crate) ecdsa: u64, pub(crate) schnorr: u64 }

impl SigOps {
    fn ecdsa(n: u64) -> Self { Self { ecdsa: n, schnorr: 0 } }
    fn schnorr(n: u64) -> Self { Self { ecdsa: 0, schnorr: n } }
    fn total(&self) -> u64 { self.ecdsa + self.schnorr }
    fn cost(&self) -> u64 {
        self.cost_with(cost_const("HAZYNC_COST_EC_OP", COST_PER_EC_OP),
                       cost_const("HAZYNC_COST_SCHNORR_OP", COST_PER_SCHNORR_OP))
    }
    /// Split out so a test can price the curves apart without editing a constant. A no-op test alone
    /// would pass for a refit that does nothing at all; this is what lets one prove it bites.
    fn cost_with(&self, ec: u64, schnorr: u64) -> u64 { ec * self.ecdsa + schnorr * self.schnorr }
}

/// Signature verifications this input performs, by script type. A prediction, not a guarantee — it is
/// used only to balance chunks, so being wrong costs some balance and never correctness.
pub(crate) fn predicted_sig_ops(raw_tx: &[u8], input_idx: u32, prevouts_blob: &[u8]) -> SigOps {
    predicted_sig_ops_parsed(&Parsed::of(raw_tx, prevouts_blob), input_idx)
}

/// A transaction and its spent outputs, deserialised ONCE for all its inputs (hazync#816: the cost model parsed both per
/// INPUT, quadratic in a transaction's prevouts: 4,773 s before the first chunk of a 162 MB one). None where it does not
/// parse; every feature below treats that exactly as its per-input form did.
pub(crate) struct Parsed {
    raw_len: usize,
    pv_len: usize,
    tx: Option<Transaction>,
    prevouts: Option<Vec<TxOut>>,
}

impl Parsed {
    pub(crate) fn of(raw_tx: &[u8], prevouts_blob: &[u8]) -> Parsed {
        Parsed { raw_len: raw_tx.len(), pv_len: prevouts_blob.len(), tx: deserialize::<Transaction>(raw_tx).ok(),
                 prevouts: deserialize::<Vec<TxOut>>(prevouts_blob).ok() }
    }
}

/// Per input of `w` in order, its transaction parsed once (inputs come grouped by transaction).
fn for_each_parsed<T>(w: &BlockWitness, mut f: impl FnMut(&crate::BlockInput, &Parsed) -> T) -> Vec<T> {
    let mut cur: Option<(u32, Parsed)> = None;
    w.inputs.iter().map(|inp| {
        if cur.as_ref().map(|c| c.0) != Some(inp.tx_idx) {
            cur = Some((inp.tx_idx, Parsed::of(&w.txs[inp.tx_idx as usize].0, &w.tx_prevouts[inp.tx_idx as usize].0)));
        }
        f(inp, &cur.as_ref().unwrap().1)
    }).collect()
}

pub(crate) fn predicted_sig_ops_parsed(p: &Parsed, input_idx: u32) -> SigOps {
    use bitcoin::blockdata::opcodes::all::{OP_CHECKSIG, OP_CHECKSIGADD, OP_CHECKSIGVERIFY};
    use bitcoin::blockdata::script::{Instruction, Script};

    // Anything unparseable is charged one verify: it should not happen, and a wrong guess here must not
    // be able to panic a prover run over what is only a scheduling hint.
    let Some(tx) = p.tx.as_ref() else { return SigOps::ecdsa(1) };
    let Some(prevouts) = p.prevouts.as_ref() else { return SigOps::ecdsa(1) };
    let i = input_idx as usize;
    let (Some(txin), Some(prevout)) = (tx.input.get(i), prevouts.get(i)) else { return SigOps::ecdsa(1) };
    let spk = &prevout.script_pubkey;
    let wit = &txin.witness;

    // Tapscript's OP_CHECKSIGADD is not counted by count_sigops (it post-dates the legacy rules), so
    // taproot leaves need their own pass.
    let tapscript_ops = |leaf: &[u8]| -> u64 {
        Script::from_bytes(leaf)
            .instructions()
            .filter(|ins| {
                matches!(ins, Ok(Instruction::Op(op))
                    if *op == OP_CHECKSIG || *op == OP_CHECKSIGVERIFY || *op == OP_CHECKSIGADD)
            })
            .count() as u64
    };

    // Anyone-can-spend witness programs verify NOTHING: a v0 program that is not 20 or 32 bytes, or any
    // version above v1. The common case today is P2A, `OP_1 <0x4e73>` — Core v28's ephemeral anchor.
    // It is not a rounding error: **13.7% of block 962,000's 8,006 inputs are anchor spends**, each
    // measured at ~34K cycles against ~1,953K for a P2WPKH. Charging them one verify apiece put 2.13 G
    // cycles of a 16.2 G block on inputs that do essentially no work, and the packer then built chunks
    // around a cost that was not there — chunk 5 was predicted at 979,867,512 and measured 232,024,236.
    if let Some(ver) = spk.witness_version() {
        use bitcoin::blockdata::script::witness_version::WitnessVersion;
        let program_len = spk.len().saturating_sub(2);
        let spendable_by_signature = match ver {
            WitnessVersion::V0 => program_len == 20 || program_len == 32,
            WitnessVersion::V1 => program_len == 32,
            _ => false,
        };
        if !spendable_by_signature { return SigOps::default() }
    }

    if spk.is_p2tr() {
        // A trailing 0x50-prefixed annex is not part of the spend path.
        let mut n = wit.len();
        if n >= 2 && wit.last().is_some_and(|e| e.first() == Some(&0x50)) { n -= 1; }
        // BOTH taproot paths are BIP340 Schnorr -- key path obviously, and tapscript signatures
        // too. #139 does not touch either, which is exactly why they must be priced apart.
        return SigOps::schnorr(match n {
            0 | 1 => 1, // key path (or malformed): one Schnorr verify
            _ => wit.iter().nth(n - 2).map_or(1, |leaf| tapscript_ops(leaf).max(1)),
        });
    }
    if spk.is_p2wpkh() { return SigOps::ecdsa(1); }
    if spk.is_p2wsh() {
        return SigOps::ecdsa(wit.last().map_or(1, |ws| Script::from_bytes(ws).count_sigops().max(1) as u64));
    }
    if spk.is_p2sh() {
        // The redeem script is the last push of the scriptSig; a wrapped segwit spend then defers to the
        // witness exactly as the unwrapped form does.
        let redeem: Vec<u8> = txin
            .script_sig
            .instructions()
            .last()
            .and_then(|r| r.ok())
            .and_then(|ins| ins.push_bytes().map(|b| b.as_bytes().to_vec()))
            .unwrap_or_default();
        let rs = Script::from_bytes(&redeem);
        if rs.is_p2wpkh() { return SigOps::ecdsa(1); }
        if rs.is_p2wsh() {
            return SigOps::ecdsa(wit.last().map_or(1, |ws| Script::from_bytes(ws).count_sigops().max(1) as u64));
        }
        return SigOps::ecdsa(rs.count_sigops().max(1) as u64);
    }
    // Bare output: P2PK, P2PKH, bare multisig, or something unrecognised. All ECDSA.
    SigOps::ecdsa(spk.count_sigops().max(1) as u64)
}

/// Predicted cost of every input of the block, in the order the block spends them.
/// The public key each input will make the guest decompress, as an identity for reuse detection.
///
/// Only identity matters, not validity: a value that is not really a key simply fails to match
/// anything and costs nothing. So this does no curve arithmetic — it takes the first plausible
/// compressed key in the witness or scriptSig, or the x-only key from a P2TR prevout.
pub(crate) fn input_keys(w: &BlockWitness) -> Vec<Option<[u8; 33]>> {
    let mut out = Vec::with_capacity(w.inputs.len());
    for inp in &w.inputs {
        let raw = &w.txs[inp.tx_idx as usize].0;
        let mut found: Option<[u8; 33]> = None;
        if let Ok(tx) = bitcoin::consensus::deserialize::<bitcoin::Transaction>(raw) {
            if let Some(txin) = tx.input.get(inp.input_idx as usize) {
                for item in txin.witness.iter() {
                    if item.len() == 33 && (item[0] == 2 || item[0] == 3) {
                        let mut k = [0u8; 33]; k.copy_from_slice(item); found = Some(k); break;
                    }
                }
                if found.is_none() {
                    for ins in txin.script_sig.instructions().flatten() {
                        if let bitcoin::script::Instruction::PushBytes(pb) = ins {
                            let b = pb.as_bytes();
                            if b.len() == 33 && (b[0] == 2 || b[0] == 3) {
                                let mut k = [0u8; 33]; k.copy_from_slice(b); found = Some(k); break;
                            }
                        }
                    }
                }
            }
        }
        out.push(found);
    }
    out
}

/// How much input `i` gets cheaper when its key has already been decompressed in this chunk.
pub(crate) fn repeat_savings(w: &BlockWitness) -> Vec<u64> {
    for_each_parsed(w, |inp, p| {
        // hazync#226: overridable like its four siblings, so the constant can be A/B'd without a
        // rebuild per arm. Default unchanged.
        predicted_sig_ops_parsed(p, inp.input_idx).total()
            * (cost_const("HAZYNC_COST_EC_OP", COST_PER_EC_OP)
                .saturating_sub(cost_const("HAZYNC_COST_EC_OP_REPEAT", COST_PER_EC_OP_REPEAT)))
    })
}

pub(crate) fn input_costs(w: &BlockWitness) -> Vec<u64> {
    match std::env::var("HAZYNC_COST_MODEL").as_deref() {
        Ok("fit") => return fitted_costs(w),
        Ok("v1") => return input_costs_v1(w),
        _ => {}
    }
    // Each transaction parsed once (for_each_parsed): the same values as cost_features / legacy_sighash_bytes per input.
    for_each_parsed(w, |inp, p| {
        let f = cost_features_parsed(p, inp.input_idx);
        cost_const("HAZYNC_COST_INPUT_BASE", COST_INPUT_BASE)
            + f.ops.cost()
            + cost_const("HAZYNC_COST_INPUT_BYTE", COST_PER_INPUT_BYTE) * f.share_bytes
            + cost_const("HAZYNC_COST_LEGACY_POS", COST_PER_LEGACY_POS) * f.legacy_pos
            + cost_const("HAZYNC_COST_SCRIPT_BYTE", COST_PER_SCRIPT_BYTE) * f.script_extra
            + cost_const("HAZYNC_COST_LEGACY_BYTE", COST_PER_LEGACY_BYTE) * legacy_sighash_bytes_parsed(p, inp.input_idx)
    })
}

/// The model before 27.11.2026 (`HAZYNC_COST_MODEL=v1`), kept for A/B runs: every input charged the WHOLE
/// transaction's bytes, no legacy-position term, no executed-script term.
pub(crate) fn input_costs_v1(w: &BlockWitness) -> Vec<u64> {
    w.inputs
        .iter()
        .map(|inp| {
            let tx = &w.txs[inp.tx_idx as usize].0;
            let prevouts = &w.tx_prevouts[inp.tx_idx as usize].0;
            let ops = predicted_sig_ops(tx, inp.input_idx, prevouts);
            let bytes = (tx.len() + prevouts.len()) as u64;
            cost_const("HAZYNC_COST_INPUT_BASE", COST_INPUT_BASE)
                + ops.cost()
                + cost_const("HAZYNC_COST_INPUT_BYTE", COST_PER_INPUT_BYTE) * bytes
                + cost_const("HAZYNC_COST_LEGACY_BYTE", COST_PER_LEGACY_BYTE) * legacy_sighash_bytes(tx, inp.input_idx)
        })
        .collect()
}

/// The parts of an input's predicted cost that depend on its transaction (engine/results/cost_model_scripts).
#[derive(Clone, Copy, Default, Debug, PartialEq, Eq)]
pub(crate) struct CostFeatures {
    pub(crate) ops: SigOps,
    /// This input's share of its transaction's bytes (tx + prevouts, divided by the input count): the guest parses
    /// and hashes a transaction ONCE per chunk (tx-once), so charging every input the whole transaction priced a
    /// one-transaction block's inputs ~50x too high (mem_k1140: 24,374 inputs, each charged 12.4 MB).
    pub(crate) share_bytes: u64,
    /// For an input that signs with a LEGACY sighash (no witness, a scriptSig): the bytes that sighash hashes after the
    /// guest's shared prefix, 41 x (inputs after this one, itself included) + the outputs, as the fitted model's LEGACY
    /// feature. Makes a big legacy transaction's early inputs dearer than its late ones (364,292: its 16 chunks fell
    /// from 12.5 G to 1.4 G while the old model priced them equal).
    pub(crate) legacy_pos: u64,
    /// Bytes beyond [`SCRIPT_ALLOWANCE`] of a script the interpreter executes that is not a template the signature
    /// terms already price (see [`executed_script`]).
    pub(crate) script_extra: u64,
}

/// Script bytes every input may execute at no extra charge: standard spends carry scripts far shorter (Core's push
/// limit is 520; a P2WSH HTLC is ~100-150 bytes), so ordinary predictions do not move; the attacks run 9,818 to
/// 3,985,001 bytes.
pub(crate) const SCRIPT_ALLOWANCE: u64 = 520;

#[cfg_attr(not(test), allow(dead_code))] // the per-input form: the tests and the cost report compare against it
pub(crate) fn cost_features(raw_tx: &[u8], input_idx: u32, prevouts_blob: &[u8]) -> CostFeatures {
    cost_features_parsed(&Parsed::of(raw_tx, prevouts_blob), input_idx)
}

pub(crate) fn cost_features_parsed(p: &Parsed, input_idx: u32) -> CostFeatures {
    let ops = predicted_sig_ops_parsed(p, input_idx);
    let mut f = CostFeatures { ops, ..Default::default() };
    let Some(tx) = p.tx.as_ref() else { return f };
    let n = tx.input.len().max(1);
    f.share_bytes = ((p.raw_len + p.pv_len) / n) as u64;
    let k = input_idx as usize;
    if let Some(txin) = tx.input.get(k) {
        if txin.witness.is_empty() && !txin.script_sig.is_empty() && !tx.is_coinbase() {
            let outs: usize = tx.output.iter().map(|o| o.script_pubkey.len() + 9).sum();
            f.legacy_pos = (41 * (tx.input.len() - k) + outs) as u64;
        }
    }
    f.script_extra = executed_script_parsed(p, input_idx)
        .map_or(0, |s| (s.len() as u64).saturating_sub(SCRIPT_ALLOWANCE));
    f
}

/// The script this input makes the interpreter EXECUTE, when it is not a template the signature terms price: a
/// tapscript leaf (P2TR script path); a P2WSH / P2SH-P2WSH witness script or a P2SH redeem script that is not
/// `OP_m <keys> OP_n CHECKMULTISIG`; a bare output script that is not P2PKH, P2PK, multisig or OP_RETURN. None for
/// P2WPKH, P2SH-P2WPKH, a taproot key path, anyone-can-spend witness programs and every template above. A scheduling
/// hint only: an unparseable input is None.
#[cfg_attr(not(test), allow(dead_code))] // the per-input form: the tests and the cost report compare against it
pub(crate) fn executed_script(raw_tx: &[u8], input_idx: u32, prevouts_blob: &[u8]) -> Option<Vec<u8>> {
    executed_script_parsed(&Parsed::of(raw_tx, prevouts_blob), input_idx)
}

pub(crate) fn executed_script_parsed(p: &Parsed, input_idx: u32) -> Option<Vec<u8>> {
    use bitcoin::blockdata::script::Script;
    let (tx, prevouts) = (p.tx.as_ref()?, p.prevouts.as_ref()?);
    let i = input_idx as usize;
    let (txin, prevout) = (tx.input.get(i)?, prevouts.get(i)?);
    let spk = &prevout.script_pubkey;
    let wit = &txin.witness;
    let unless_multisig = |s: &[u8]| (multisig_extra(s).is_none()).then(|| s.to_vec());
    if spk.is_p2tr() {
        let mut n = wit.len();
        if n >= 2 && wit.last().is_some_and(|e| e.first() == Some(&0x50)) { n -= 1; }
        return if n >= 2 { wit.iter().nth(n - 2).map(|l| l.to_vec()) } else { None };
    }
    if spk.witness_version().is_some() {
        return if spk.is_p2wsh() { wit.last().and_then(unless_multisig) } else { None };
    }
    if spk.is_p2sh() {
        let redeem: Vec<u8> = txin.script_sig.instructions().last()
            .and_then(|r| r.ok()).and_then(|ins| ins.push_bytes().map(|b| b.as_bytes().to_vec())).unwrap_or_default();
        let rs = Script::from_bytes(&redeem);
        if rs.is_p2wpkh() { return None }
        if rs.is_p2wsh() { return wit.last().and_then(unless_multisig) }
        return unless_multisig(&redeem);
    }
    if spk.is_p2pkh() || spk.is_p2pk() || spk.is_op_return() { return None }
    unless_multisig(spk.as_bytes())
}

/// libzync: once signatures are batched, the dominant per-input cost the packer could not see is
/// LEGACY sighash -- a non-witness input's signature hash serialises and hashes the WHOLE transaction,
/// so a 400-input legacy transaction hashes ~400x its own size. Measured on block 962,000 (GHOST +
/// batch + tx-once, 16 chunks): ~4.1 cycles per byte so hashed, and one such 59 KB transaction made
/// a chunk 3x the median. Default 0 keeps every existing build's packing unchanged.
pub(crate) const COST_PER_LEGACY_BYTE: u64 = 0;
/// Engine scheduling (27.11.2026, engine/results/cost_model_scripts): the legacy-position and executed-script terms of
/// [`CostFeatures`], in input_costs' units (on ordinary mainnet blocks one unit is ~4.2 engine cost: least squares over
/// their 29 measured chunks). Fitted on MEASURED engine execution costs of every chunk of 185,956, 227,931, 364,292,
/// 388,381, 419,328, 481,824, 91,880 and the attack blocks tap_small, tap_full, mem_k1140:
/// - LEGACY_POS: ~155 engine cost per legacy-position byte on the ordinary blocks = 37 units (36.8; 30.9 jointly with
///   the attacks); it is what makes 364,292's early chunks dear.
/// - SCRIPT_BYTE: 49,147 engine cost per executed-script byte past the allowance on the attacks (52,165 directly from
///   tap_small and tap_full: 26.08 G / 500,001 and 207.86 G / 3,985,001 bytes of OP_3DUP / OP_2DROP leaf) = 11,600
///   units at the ordinary blocks' 4.22.
pub(crate) const COST_PER_LEGACY_POS: u64 = 37;
pub(crate) const COST_PER_SCRIPT_BYTE: u64 = 11_600;

/// The transaction size this input's legacy sighash hashes, or 0 for a witness spend.
pub(crate) fn legacy_sighash_bytes(raw_tx: &[u8], input_idx: u32) -> u64 {
    // Scheduling hint only: an unparseable transaction is simply not charged.
    let Ok(tx) = deserialize::<Transaction>(raw_tx) else { return 0 };
    match tx.input.get(input_idx as usize) {
        Some(i) if i.witness.is_empty() && !tx.is_coinbase() => raw_tx.len() as u64,
        _ => 0,
    }
}

/// `legacy_sighash_bytes` on a transaction parsed once.
pub(crate) fn legacy_sighash_bytes_parsed(p: &Parsed, input_idx: u32) -> u64 {
    let Some(tx) = p.tx.as_ref() else { return 0 };
    match tx.input.get(input_idx as usize) {
        Some(i) if i.witness.is_empty() && !tx.is_coinbase() => p.raw_len as u64,
        _ => 0,
    }
}

/// libzync round 8: a cost model FITTED to per-transaction guest cycles (`HAZYNC_TX_CYCLES=1` logs
/// them; `HAZYNC_DUMP_INPUT_FEATURES` writes these features), selected by `HAZYNC_COST_MODEL=fit`.
///
/// The hand-set model above prices every input with the whole transaction's bytes and knows nothing
/// of multisig or witness size; after tx-once a transaction is parsed and hashed ONCE per chunk, so
/// that over-charges big many-input transactions and under-charges the inputs that really are slow.
/// Features per input, in FIT_NAMES order:
/// - one: fixed per input;  ecdsa / schnorr: predicted verifies;
/// - wit / ss: this input's witness bytes and scriptSig bytes;
/// - legacy: bytes a round-8 legacy sighash hashes for this input, 41*(n-k) + outputs (0 for witness);
/// - msx: CHECKMULTISIG keys beyond the threshold (each mismatch falls back to a full libsecp verify);
/// - txb / tx1: the transaction's bytes and a fixed per-transaction cost, split evenly across its inputs;
/// - tapscript: a taproot SCRIPT-path spend, whose tweak check (Q = P + t*G) libsecp runs unbatched;
/// - outs: the transaction's outputs, split evenly across its inputs (agg-lite chunks hash a leaf per output).
pub(crate) const FIT_NAMES: [&str; 11] = ["ONE", "ECDSA", "SCHNORR", "WIT", "SS", "LEGACY", "MSX", "TXB", "TX1", "TAPSCRIPT", "OUTS"];
/// GHOST + round 8 fit on block 962,000 (cycles per unit; see BLOCK_962000.md round 8): 6,303
/// transactions, median error 0.8%. ECDSA / SCHNORR include the end-of-chunk batch check (9,350 per
/// verify). Each is overridable as HAZYNC_FIT_<NAME>.
///
/// ⚠ Pair with HAZYNC_PACK_KEYS=1, HAZYNC_COST_EC_OP=14537, HAZYNC_COST_EC_OP_REPEAT=0 and add 14,537
/// to ECDSA / SCHNORR: a key costs ~14.5k cycles in EVERY chunk it appears in (lift + MSM point), which
/// a one-chunk fit cannot see because there each key is paid for once. Fitted from the 16-chunk
/// residuals; without it the early, key-diverse chunks ran 25-30% over prediction.
pub(crate) const FIT_DEFAULT: [f64; 11] = [3147.0, 9350.0, 48266.0, 136.0, 128.0, 2.0, 58402.0, 34.0, 6486.0, 185656.0, 0.0];

pub(crate) fn input_features(w: &BlockWitness) -> Vec<[f64; 11]> {
    w.inputs.iter().map(|inp| {
        let raw = &w.txs[inp.tx_idx as usize].0;
        let pv = &w.tx_prevouts[inp.tx_idx as usize].0;
        let ops = predicted_sig_ops(raw, inp.input_idx, pv);
        let mut f = [0f64; 11];
        f[0] = 1.0;
        f[1] = ops.ecdsa as f64;
        f[2] = ops.schnorr as f64;
        let Ok(tx) = deserialize::<Transaction>(raw) else { return f };
        let k = inp.input_idx as usize;
        let n = tx.input.len().max(1) as f64;
        f[7] = (raw.len() + pv.len()) as f64 / n;
        f[8] = 1.0 / n;
        f[10] = tx.output.len() as f64 / n;
        let Some(txin) = tx.input.get(k) else { return f };
        f[3] = txin.witness.iter().map(|e| e.len() + 1).sum::<usize>() as f64;
        f[4] = txin.script_sig.len() as f64;
        if txin.witness.is_empty() && ops.total() > 0 {
            let outs: usize = tx.output.iter().map(|o| o.script_pubkey.len() + 9).sum();
            f[5] = (41 * (tx.input.len() - k) + outs) as f64;
        }
        // The multisig script: P2WSH's witness script, P2SH's redeem script, or a bare output.
        let prevs = deserialize::<Vec<TxOut>>(pv).unwrap_or_default();
        if prevs.get(k).is_some_and(|o| o.script_pubkey.is_p2tr()) {
            let mut n = txin.witness.len();
            if n >= 2 && txin.witness.last().is_some_and(|e| e.first() == Some(&0x50)) { n -= 1; }
            if n >= 2 { f[9] = 1.0; }
        }
        let script: Vec<u8> = if let Some(ws) = txin.witness.last().filter(|_| txin.witness.len() > 1) {
            ws.to_vec()
        } else if let Some(Ok(ins)) = txin.script_sig.instructions().last() {
            ins.push_bytes().map(|b| b.as_bytes().to_vec()).unwrap_or_default()
        } else {
            prevs.get(k).map(|o| o.script_pubkey.to_bytes()).unwrap_or_default()
        };
        f[6] = multisig_extra(&script).or_else(|| {
            prevs.get(k).and_then(|o| multisig_extra(o.script_pubkey.as_bytes()))
        }).unwrap_or(0) as f64;
        f
    }).collect()
}

/// `n - m` for an `OP_m <keys> OP_n OP_CHECKMULTISIG[VERIFY]` script, else None.
pub(crate) fn multisig_extra(s: &[u8]) -> Option<u64> {
    let (&first, rest) = s.split_first()?;
    let (&last, rest) = rest.split_last()?;
    let (&nop, _) = rest.split_last()?;
    if last != 0xae && last != 0xaf { return None }
    let small = |op: u8| (0x51..=0x60).contains(&op).then(|| (op - 0x50) as u64);
    let (m, n) = (small(first)?, small(nop)?);
    Some(n.saturating_sub(m))
}

pub(crate) fn fitted_costs(w: &BlockWitness) -> Vec<u64> {
    let coef: Vec<f64> = FIT_NAMES.iter().zip(FIT_DEFAULT).map(|(n, d)| {
        std::env::var(format!("HAZYNC_FIT_{n}")).ok().and_then(|s| s.parse().ok()).unwrap_or(d)
    }).collect();
    input_features(w).iter()
        .map(|f| f.iter().zip(&coef).map(|(x, c)| x * c).sum::<f64>().max(1.0) as u64)
        .collect()
}

/// Runs needed to cover `costs` when no run may exceed `cap`. `cap` is always >= max(costs), so every
/// input fits somewhere and this terminates.
/// Cost of input `i` given the keys already decompressed in the CURRENT run.
///
/// The decompression memo is per-chunk, so the SAME input is cheaper when its key has been seen
/// earlier in the same chunk than when it opens one. That makes cost position-dependent, which is
/// why this is a closure over run state rather than a precomputed vector — and why the packer could
/// not see it before.
pub(crate) struct KeyWalk<'a> {
    costs: &'a [u64],
    savings: &'a [u64],
    keys: &'a [Option<[u8; 33]>],
    seen: std::collections::HashSet<[u8; 33]>,
}

impl<'a> KeyWalk<'a> {
    fn new(costs: &'a [u64], savings: &'a [u64], keys: &'a [Option<[u8; 33]>]) -> Self {
        Self { costs, savings, keys, seen: std::collections::HashSet::new() }
    }
    fn reset(&mut self) { self.seen.clear(); }
    /// Cost of `i` in the current run, and record its key as now-seen.
    fn take(&mut self, i: usize) -> u64 {
        let mut c = self.costs[i];
        if let Some(k) = self.keys.get(i).copied().flatten() {
            if !self.seen.insert(k) {
                c = c.saturating_sub(self.savings[i]);
            }
        }
        c
    }
    /// Cost of `i` if it were to OPEN a new run — no keys seen yet, so never discounted.
    fn take_fresh(&mut self, i: usize) -> u64 {
        self.reset();
        if let Some(k) = self.keys.get(i).copied().flatten() { self.seen.insert(k); }
        self.costs[i]
    }
}

pub(crate) fn runs_at_cap_keyed(costs: &[u64], savings: &[u64], keys: &[Option<[u8; 33]>], cap: u64) -> usize {
    let mut w = KeyWalk::new(costs, savings, keys);
    let (mut runs, mut acc) = (1usize, 0u64);
    for i in 0..costs.len() {
        let c = w.take(i);
        if acc + c > cap { runs += 1; acc = w.take_fresh(i) } else { acc += c }
    }
    runs
}

pub(crate) fn split_at_cap_keyed(costs: &[u64], savings: &[u64], keys: &[Option<[u8; 33]>], cap: u64) -> Vec<(usize, usize)> {
    let mut w = KeyWalk::new(costs, savings, keys);
    let (mut out, mut lo, mut acc) = (Vec::new(), 0usize, 0u64);
    for i in 0..costs.len() {
        let c = w.take(i);
        if acc + c > cap && i > lo {
            out.push((lo, i));
            lo = i;
            acc = w.take_fresh(i);
        } else {
            acc += c;
        }
    }
    out.push((lo, costs.len()));
    out
}

pub(crate) fn runs_at_cap(costs: &[u64], cap: u64) -> usize {
    let (mut runs, mut acc) = (1usize, 0u64);
    for &c in costs {
        if acc + c > cap { runs += 1; acc = c } else { acc += c }
    }
    runs
}

/// Split `costs` into contiguous runs, each within `cap`.
pub(crate) fn split_at_cap(costs: &[u64], cap: u64) -> Vec<(usize, usize)> {
    let (mut out, mut lo, mut acc) = (Vec::new(), 0usize, 0u64);
    for (i, &c) in costs.iter().enumerate() {
        if acc + c > cap && i > lo {
            out.push((lo, i));
            lo = i;
            acc = c;
        } else {
            acc += c;
        }
    }
    out.push((lo, costs.len()));
    out
}

/// Partition a block's inputs into at most `nchunks` contiguous runs, minimising the cost of the
/// heaviest run. Binary-searches the answer and checks feasibility greedily — exact, not a heuristic.
///
/// Guarantees, relied on by `prove_chunk`/`agg_chunks` and asserted in the tests: the runs are ordered,
/// non-empty, non-overlapping, and cover `0..n` exactly.
pub(crate) fn pack_chunks(costs: &[u64], nchunks: usize, keys: Option<(&[u64], &[Option<[u8; 33]>])>) -> Vec<(usize, usize)> {
    let n = costs.len();
    if n == 0 { return Vec::new() }
    let k = nchunks.max(1).min(n);
    if k == 1 { return vec![(0, n)] }

    let (mut lo, mut hi) = (costs.iter().copied().max().unwrap_or(1), costs.iter().sum::<u64>());
    let keyed = keys.map(|(sv, ks)| (sv, ks));
    while lo < hi {
        let mid = lo + (hi - lo) / 2;
        let r = match keyed {
            Some((sv, ks)) => runs_at_cap_keyed(costs, sv, ks, mid),
            None => runs_at_cap(costs, mid),
        };
        if r <= k { hi = mid } else { lo = mid + 1 }
    }
    let mut runs = match keyed {
        Some((sv, ks)) => split_at_cap_keyed(costs, sv, ks, lo),
        None => split_at_cap(costs, lo),
    };

    // The optimal cap may need fewer than k runs. Idle provers help nobody, so keep splitting the widest
    // run until there are k of them — this can only lower the maximum, never raise it.
    while runs.len() < k {
        let Some(w) = (0..runs.len()).max_by_key(|&i| runs[i].1 - runs[i].0) else { break };
        let (a, b) = runs[w];
        if b - a < 2 { break } // nothing left wide enough to divide
        let mid = a + (b - a) / 2;
        runs[w] = (a, mid);
        runs.insert(w + 1, (mid, b));
    }
    runs
}

/// The block's chunk partition. Every command that touches chunks derives it from the witness through
/// this one function, so a fan-out across machines cannot disagree about which inputs a chunk holds.
///
/// `HAZYNC_CHUNK_PACK=count` restores the old equal-input-count split, for A/B measurement.
pub(crate) fn chunk_bounds(w: &BlockWitness, nchunks: usize) -> Vec<(usize, usize)> {
    let b = chunk_bounds_raw(w, nchunks);
    let b = if std::env::var("HAZYNC_CHUNK_PACK").as_deref() == Ok("count") { b } else { split_over_cap(w, b) };
    // A tracked transaction sits whole in one run (the guest's `tracked_tx`): move a boundary out of one.
    let mut out: Vec<(usize, usize)> = Vec::with_capacity(b.len());
    let mut from = 0;
    for (_, end) in b {
        let mut e = end.max(from);
        while e > 0 && e < w.inputs.len() && w.inputs[e].tx_idx == w.inputs[e - 1].tx_idx
            && w.inputs.iter().filter(|i| i.tx_idx == w.inputs[e].tx_idx).all(|i| i.coin_is_coinbase & 2 != 0) { e += 1; }
        if e > from { out.push((from, e)); from = e; }
    }
    out
}

/// hazync#832: the engine executes a chunk in OpenVM's metered-cost mode, which stops a run past ~1.61e12 trace cells
/// (engine/host/src/stream.rs COST_CAP_DEFAULT; hzengine then fails it loudly). Planned chunks stay under HALF of it by the
/// cost model: a chunk predicted above PLAN_COST_CAP is cut at its cost midpoint (split_chunk) until it is not, or cannot
/// be cut. The model misses heavy scripts by orders of magnitude (ENGINE.md, roadmap 5.1), so this is the first line
/// only; the second is the re-split on the engine's failure (lz::resplit_on_oom, lz::is_cost_cap), as for out-of-memory
/// (#794). Ordinary chunks are ~1e9 units (~4e9 engine cost), so no ordinary block's partition changes (tested).
pub(crate) const PLAN_COST_CAP: u64 = 805_306_368_000;
/// Engine cost per cost-model unit on ordinary mainnet blocks (input_costs' doc: ~4.2, least squares over 29 chunks).
pub(crate) const ENGINE_COST_PER_UNIT: u64 = 4;

fn split_over_cap(w: &BlockWitness, b: Vec<(usize, usize)>) -> Vec<(usize, usize)> {
    // a constant, never an environment setting: every command must compute chunk_bounds identically
    split_over_cap_at(w, b, PLAN_COST_CAP)
}

/// `split_over_cap` with the cap (engine cost) given.
pub(crate) fn split_over_cap_at(w: &BlockWitness, b: Vec<(usize, usize)>, cap_engine_cost: u64) -> Vec<(usize, usize)> {
    let cap = cap_engine_cost / ENGINE_COST_PER_UNIT;
    let costs = input_costs(w);
    let over = |lo: usize, hi: usize| costs[lo..hi].iter().fold(0u64, |a, c| a.saturating_add(*c)) > cap;
    if !b.iter().any(|&(lo, hi)| over(lo, hi)) { return b }
    let planned = b.len();
    let mut out = Vec::with_capacity(planned);
    let mut todo: Vec<(usize, usize)> = b.into_iter().rev().collect();
    while let Some((lo, hi)) = todo.pop() {
        // split_chunk only for a chunk over the cap (the rest are kept as planned)
        match over(lo, hi).then(|| split_chunk(&w.inputs, &costs, lo, hi)) {
            Some(Ok(mid)) if lo < mid && mid < hi => { todo.push((mid, hi)); todo.push((lo, mid)); }
            _ => out.push((lo, hi)),
        }
    }
    if out.len() != planned {
        eprintln!("  libzync: chunks predicted above the engine's cost cap split by the plan ({planned} -> {} chunks; #832)", out.len());
    }
    out
}

/// Where to cut chunk `lo..hi` in two when it ran out of guest memory (#794; lz::resplit_on_oom). The cut is the
/// chunk's cost midpoint (`pack_chunks` into 2 runs over `costs[lo..hi]`), moved out of a tracked transaction as
/// `chunk_bounds` does (the guest's `tracked_tx` needs it whole in one chunk): to that transaction's end, else its start.
/// Err(why) when no cut is possible. A function of the block's inputs and their costs only, so the same block always
/// re-splits the same way. Chunk widths are host-side: the image is unchanged.
pub(crate) fn split_chunk(inputs: &[crate::BlockInput], costs: &[u64], lo: usize, hi: usize) -> Result<usize, &'static str> {
    let txs: Vec<(u32, bool)> = inputs.iter().map(|i| (i.tx_idx, i.coin_is_coinbase & 2 != 0)).collect();
    split_cut(costs, &txs, lo, hi)
}

/// `split_chunk` on plain data: per input its cost and (tx_idx, coin tracked). A transaction is tracked when every one
/// of its inputs is (as `chunk_bounds` and the guest's `tracked_tx`).
pub(crate) fn split_cut(costs: &[u64], txs: &[(u32, bool)], lo: usize, hi: usize) -> Result<usize, &'static str> {
    if costs.len() != txs.len() || hi > txs.len() || lo >= hi { return Err("the chunk does not match the block's inputs") }
    if hi == lo + 1 { return Err("a single input") }
    let mid = lo + pack_chunks(&costs[lo..hi], 2, None).first().map_or((hi - lo) / 2, |r| r.1);
    if mid <= lo || mid >= hi { return Err("the cost split is degenerate") }
    let t = txs[mid].0;
    let tracked = txs.iter().filter(|x| x.0 == t).all(|x| x.1);
    if txs[mid - 1].0 != t || !tracked { return Ok(mid) }
    (mid..hi).find(|&e| txs[e].0 != t).or_else(|| (lo + 1..mid).rev().find(|&e| txs[e - 1].0 != t))
        .ok_or("one tracked transaction")
}

pub(crate) fn chunk_bounds_raw(w: &BlockWitness, nchunks: usize) -> Vec<(usize, usize)> {
    let n = w.inputs.len();
    if std::env::var("HAZYNC_CHUNK_PACK").as_deref() == Ok("count") {
        if n == 0 { return Vec::new() }
        let k = nchunks.max(1).min(n);
        let sz = n.div_ceil(k);
        return (0..k).map(|c| (c * sz, ((c + 1) * sz).min(n))).filter(|(a, b)| a < b).collect();
    }
    // HAZYNC_PACK_KEYS=1 prices the per-chunk decompression memo. Off by default so the partition
    // is unchanged unless asked for, which keeps it A/B-able against the arms already measured.
    if std::env::var("HAZYNC_PACK_KEYS").as_deref() == Ok("1") {
        let (sv, ks) = (repeat_savings(w), input_keys(w));
        return pack_chunks(&input_costs(w), nchunks, Some((&sv, &ks)));
    }
    pack_chunks(&input_costs(w), nchunks, None)
}

/// Write a chunk's inputs onto the guest's stdin (mode 4's payload), grouped by transaction.
///
/// #135. Two things are going on:
///
/// **Grouped by transaction.** A chunk used to carry a full copy of the spending transaction and its
/// prevouts for EVERY input, so a 501-input consolidation was shipped 501 times — block 741000 sent
/// 6,995,621 bytes of a distinct 123,883, a factor of 56.5. The guest then deserialised and ran
/// `PrecomputedTransactionData::Init` once per input, which is exactly the quadratic sighash work
/// BIP143 precomputation exists to avoid. Now each transaction goes once, followed by the indices of
/// the inputs this chunk owns.
///
/// **Raw bytes.** The blobs go through `write_slice` rather than serde `Vec<u8>`; serde walked risc0's
/// word stream a byte at a time at ~147 cycles/byte. Blobs are padded to a word so the u32 reads that
/// follow stay aligned, and the guest truncates back to the declared length.
///
/// Ordering is load-bearing. `w.inputs` is built transaction by transaction, inputs in index order, so
/// a contiguous chunk groups into consecutive transaction runs with no reordering. The aggregation
/// concatenates chunk binds and indexes them by the block's own input index — emit them in any other
/// order and it compares the wrong input, silently.
/// hazync#205 — collect `(x, y)` for every public key the guest is about to decompress, so
/// `secp256k1_ge_set_xo_var` can VERIFY `y^2 == x^3 + 7` instead of computing a modular square root.
///
/// Measured motivation: that sqrt is 1,415,786,221 cycles on block 962,000 — 9.83% of the block and
/// ~45% of all post-#139 work — and `patches/0005` does not touch it, because it lives outside
/// `secp256k1_ecmult`. libsecp's own `bench_internal` prices `field_sqrt` at 264x a `field_mul`.
///
/// ⚠ COMPLETENESS IS AN OPTIMISATION, NOT A CORRECTNESS CONDITION. A key we fail to find here simply
/// pays the sqrt it pays today; a key we get WRONG fails the guest's check and also falls back. So
/// this may be as approximate as it likes, and must never be trusted.
///
/// Returns pairs sorted ascending by `x` (BTreeMap ordering), which is the order the guest's binary
/// search expects. Only the EVEN root is stored: `ge_set_xo_var` flips the sign itself to match the
/// requested parity, so one entry per `x` serves both.
pub(crate) fn liftx_hints(w: &BlockWitness, lo: usize, hi: usize) -> Vec<([u8; 32], [u8; 32])> {
    use bitcoin::secp256k1::PublicKey;
    use std::collections::BTreeMap;

    let mut out: BTreeMap<[u8; 32], [u8; 32]> = BTreeMap::new();
    let mut add_x = |x: &[u8]| {
        if x.len() != 32 {
            return;
        }
        // Ask for the even root; the guest negates when the caller wanted the odd one.
        let mut comp = [0u8; 33];
        comp[0] = 2;
        comp[1..].copy_from_slice(x);
        if let Ok(pk) = PublicKey::from_slice(&comp) {
            let u = pk.serialize_uncompressed(); // 0x04 || X || Y
            let (mut xa, mut ya) = ([0u8; 32], [0u8; 32]);
            xa.copy_from_slice(&u[1..33]);
            ya.copy_from_slice(&u[33..65]);
            out.insert(xa, ya);
        }
    };
    // A 33-byte compressed key contributes its x; a 32-byte value is taken as an x-only key.
    let mut add_push = |b: &[u8]| match b.len() {
        33 if b[0] == 2 || b[0] == 3 => add_x(&b[1..]),
        32 => add_x(b),
        _ => {}
    };

    // Only the inputs this chunk VERIFIES (hazync#816): a split transaction's other inputs are another chunk's, and a
    // chunk no longer holds their scripts. Walking every input of every transaction it touched made each chunk of a
    // one-transaction block parse that transaction's whole prevouts (162 MB on the worst-case block) for keys it never
    // lifts. For a transaction the chunk holds whole, the same keys as before.
    // The transaction and its parsed prevouts, once per transaction (tx_prevouts compares the whole blob per call).
    let mut cur: Option<(u32, Option<bitcoin::Transaction>, Option<std::rc::Rc<TxPrevouts>>)> = None;
    for inp in &w.inputs[lo..hi] {
        if cur.as_ref().map(|c| c.0) != Some(inp.tx_idx) {
            cur = Some((inp.tx_idx, bitcoin::consensus::deserialize::<bitcoin::Transaction>(&w.txs[inp.tx_idx as usize].0).ok(),
                        tx_prevouts(&w.tx_prevouts[inp.tx_idx as usize].0)));
        }
        let Some((_, Some(tx), tp)) = cur.as_ref() else { continue };
        let i = inp.input_idx as usize;
        // The spent output's script: a taproot output key (OP_1 <32>, lifted on every key-path spend), and P2PK /
        // bare multisig keys.
        let full = &w.tx_prevouts[inp.tx_idx as usize].0;
        if let Some(&(_, _, so, sl)) = tp.as_ref().and_then(|t| t.entries.get(i)) {
            let spk = &full[so..so + sl];
            if spk.len() == 34 && spk[0] == 0x51 && spk[1] == 0x20 { add_push(&spk[2..34]); }
            else {
                for ins in bitcoin::Script::from_bytes(spk).instructions().flatten() {
                    if let bitcoin::script::Instruction::PushBytes(pb) = ins { add_push(pb.as_bytes()); }
                }
            }
        }
        if let Some(txin) = tx.input.get(i) {
            // Witness items: the key itself for P2WPKH, and the redeem/tapscript for the rest --
            // walk those as scripts too, which is where multisig keys live.
            for item in txin.witness.iter() {
                add_push(item);
                // A taproot control block (33 + 32m bytes): its internal key, lifted by the tweak check.
                if item.len() >= 33 && (item.len() - 33) % 32 == 0 && item[0] & 0xfe == 0xc0 { add_push(&item[1..33]); }
                if item.len() > 33 {
                    for ins in bitcoin::Script::from_bytes(item).instructions().flatten() {
                        if let bitcoin::script::Instruction::PushBytes(pb) = ins {
                            add_push(pb.as_bytes());
                        }
                    }
                }
            }
            for ins in txin.script_sig.instructions().flatten() {
                if let bitcoin::script::Instruction::PushBytes(pb) = ins {
                    add_push(pb.as_bytes());
                    if pb.as_bytes().len() > 33 {
                        for i2 in bitcoin::Script::from_bytes(pb.as_bytes()).instructions().flatten() {
                            if let bitcoin::script::Instruction::PushBytes(p2) = i2 {
                                add_push(p2.as_bytes());
                            }
                        }
                    }
                }
            }
        }
    }
    out.into_iter().collect()
}

/// txlog Phase A (txproofs/README.md §7): HAZYNC_SPECULATIVE=1 proves chunks for the block's height and MTP with zero
/// block hash and time, as a prover would before the block exists. Only a txlog image's aggregate accepts them.
pub(crate) fn speculative() -> bool {
    std::env::var("HAZYNC_SPECULATIVE").as_deref() == Ok("1")
}

/// The block hash a chunk is told: the real one, or zero for a speculative chunk.
pub(crate) fn chunk_block_hash(header: &[u8]) -> [u8; 32] {
    if speculative() { [0; 32] } else { header_hash(header) }
}

pub(crate) fn write_chunk_inputs(b: &mut impl crate::sink::Sink, w: &BlockWitness, lo: usize, hi: usize) {
    fn padded(v: &[u8]) -> Vec<u8> {
        let mut p = v.to_vec();
        p.resize(v.len().div_ceil(4) * 4, 0);
        p
    }
    // Consecutive runs sharing a tx_idx. Debug-asserted rather than assumed: if the witness builder
    // ever emits inputs out of order this must fail loudly here, not produce a chunk that binds the
    // wrong inputs.
    let mut groups: Vec<(u32, usize, usize)> = Vec::new();
    for i in lo..hi {
        let t = w.inputs[i].tx_idx;
        match groups.last_mut() {
            Some((gt, _, end)) if *gt == t => *end = i + 1,
            _ => groups.push((t, i, i + 1)),
        }
    }
    debug_assert!(
        w.inputs[lo..hi].windows(2).all(|p| (p[0].tx_idx, p[0].input_idx) < (p[1].tx_idx, p[1].input_idx)),
        "chunk inputs are not in (tx_idx, input_idx) order — grouping would reorder binds"
    );

    b.write(&(groups.len() as u32));

    // libzync guest: ONE hint block (libzync/src/wire.rs) -- pubkey-Y hints, batch-signature hints from
    // the block's bundle ($HAZYNC_LZ_HINTS, or collect mode without one), and the block's MTP and time.
    let liftx: Vec<u8> = liftx_hints(w, lo, hi).iter().flat_map(|(x, y)| x.iter().chain(y.iter()).copied()).collect();
    let bundle = lz_bundle(w.height, &header_hash(&w.header));
    let sig = bundle.as_ref().and_then(|b| b.chunk_sig(lo as u32, hi as u32));
    // Negative control (test-only): HAZYNC_LITE_BAD_MTP feeds chunks a wrong MTP; the aggregate must reject.
    let bump = std::env::var("HAZYNC_LITE_BAD_MTP").is_ok() as u32;
    let words = libzync::wire::ChunkHints {
        mtp: HZ_BLOCK_MTP.lock().unwrap().expect("libzync: build_full has not set the block MTP") + bump,
        block_time: if speculative() { 0 } else { u32::from_le_bytes(w.header[68..72].try_into().unwrap()) },
        liftx: &liftx,
        sig_collect: sig.is_none(),
        sig: sig.unwrap_or(&[]),
    }.encode();
    b.write(&(words.len() as u32));
    b.write_slice(&words);
    match sig {
        Some(s) => eprintln!("  libzync: inputs {lo}..{hi}: {} pubkey hints, {} signature hints",
                             liftx.len() / 64, s.len() / libzync::wire::SIG_HINT_BYTES),
        None => eprintln!("  libzync: inputs {lo}..{hi}: {} pubkey hints, signatures COLLECT (no bundle entry)", liftx.len() / 64),
    }

    for (tx_idx, gs, ge) in groups {
        let tx = &w.txs[tx_idx as usize].0;
        let full = &w.tx_prevouts[tx_idx as usize].0;
        // hazync#816: a transaction this chunk holds only part of gets its own inputs' prevouts and every other input's
        // amount (split_run_prevouts), plus the spent-scripts state and digest the guest chains.
        let (lo_in, hi_in) = (w.inputs[gs].input_idx as usize, w.inputs[ge - 1].input_idx as usize + 1);
        let split = split_run_prevouts(full, lo_in, hi_in);
        let prevouts: &[u8] = split.as_ref().map_or(&full[..], |s| &s.prevouts[..]);
        b.write(&(tx.len() as u32));
        b.write(&(prevouts.len() as u32));
        b.write(&((ge - gs) as u32));
        b.write(&(if split.is_some() { SPLIT_AUX_WORDS } else { 0u32 }));
        b.write_slice(&padded(tx));
        b.write_slice(&padded(prevouts));
        // Negative-test hook (test-only, inert unless set): send a coinbase coin's flag as 4, which the leaf
        // reads as "coinbase" and the old maturity test (== 1) did not (review 2).
        let cb2 = std::env::var("HAZYNC_TEST_CBFLAG2").is_ok();
        for inp in &w.inputs[gs..ge] {
            b.write(&inp.input_idx);
            b.write(&inp.coin_height);
            b.write(&(if cb2 && inp.coin_is_coinbase == 1 { 4 } else { inp.coin_is_coinbase }));
            b.write(&inp.coin_mtp);
        }
        if let Some(s) = split {
            b.write_slice(&s.state_in);
            let d: Vec<u32> = s.digest.chunks_exact(4).map(|c| u32::from_le_bytes(c.try_into().unwrap())).collect();
            b.write_slice(&d);
        }
    }
}

/// The words after a split run's inputs (the guest's SPLIT_AUX_WORDS): the spent-scripts state, then the digest.
const SPLIT_AUX_WORDS: u32 = crate::spk_chain::STATE_WORDS as u32 + 8;

/// A run of a transaction split across chunks (hazync#816): what its chunk receives.
pub(crate) struct SplitRun {
    /// Core's serialization of the transaction's spent outputs with every input outside the run's script emptied
    /// (amounts kept): `CompactSize(n) || (amount || CompactSize(len) || spk)*n`.
    pub prevouts: Vec<u8>,
    /// The spent-scripts stream (libzync::spk_chain) over inputs 0..lo, where this run starts.
    pub state_in: [u32; crate::spk_chain::STATE_WORDS],
    /// SHA-256 of the whole stream: BIP341's sha_scriptpubkeys.
    pub digest: [u8; 32],
}

/// The entries of a serialized Vec<TxOut>: (offset of the amount, offset of the script's CompactSize, script start,
/// script length). None if it does not parse (CompactSizes as Core reads them).
fn txout_entries(b: &[u8]) -> Option<Vec<(usize, usize, usize, usize)>> {
    fn cs(b: &[u8], o: &mut usize) -> Option<usize> {
        let f = *b.get(*o)?;
        *o += 1;
        let (n, min) = match f { 0xfd => (2, 0xfd), 0xfe => (4, 0x1_0000), 0xff => (8, 0x1_0000_0000), x => return Some(x as usize) };
        let mut v = 0u64;
        for i in 0..n { v |= (*b.get(*o + i)? as u64) << (8 * i); }
        *o += n;
        (v >= min && v <= 0x0200_0000).then_some(v as usize)
    }
    let mut o = 0;
    let n = cs(b, &mut o)?;
    let mut v = Vec::with_capacity(n.min(b.len() / 9 + 1));
    for _ in 0..n {
        let a = o;
        o = o.checked_add(8)?;
        let c = o;
        let l = cs(b, &mut o)?;
        v.push((a, c, o, l));
        o = o.checked_add(l)?;
        if o > b.len() { return None; }
    }
    (o == b.len()).then_some(v)
}

/// What the chunk holding inputs `lo..hi` of a transaction gets, or None when it holds them all (or the blob does not
/// parse: then the guest gets it whole and refuses it as before). Linear in the blob.
///
/// Negative-test hook (test-only, inert unless set): HAZYNC_TEST_SPLIT_BAD=omit|script|amount|state|digest breaks one
/// thing in every split run (an entry dropped; another input's script kept; another input's amount + 1; the state of a
/// run that does not own input 0; the digest). Each must cost the block its proof.
pub(crate) fn split_run_prevouts(full: &[u8], lo: usize, hi: usize) -> Option<SplitRun> {
    let t = tx_prevouts(full)?;
    let e = &t.entries;
    if lo == 0 && hi >= e.len() { return None; }
    let bad = std::env::var("HAZYNC_TEST_SPLIT_BAD").unwrap_or_default();
    let mut out = Vec::with_capacity(9 + 9 * e.len() + full.len().min(e.get(lo..hi).map_or(0, |r| r.iter().map(|x| x.3 + 9).sum())));
    let mut c9 = [0u8; 9];
    let k = crate::spk_chain::compact_size(e.len() as u64 - (bad == "omit") as u64, &mut c9);
    out.extend_from_slice(&c9[..k]);
    let other = if lo > 0 { 0 } else { hi.min(e.len() - 1) };   // an input outside the run, for the hook
    for (i, &(a, c, so, sl)) in e.iter().enumerate() {
        if bad == "omit" && i == other { continue; }
        let mut amount: [u8; 8] = full[a..a + 8].try_into().unwrap();
        if bad == "amount" && i == other { amount = (u64::from_le_bytes(amount).wrapping_add(1)).to_le_bytes(); }
        out.extend_from_slice(&amount);
        if (lo..hi).contains(&i) || (bad == "script" && i == other) { out.extend_from_slice(&full[c..so + sl]); } else { out.push(0); }
    }
    let (mut state_in, mut digest) = (t.states[lo], t.digest);
    if bad == "digest" { digest[0] ^= 1; }
    if bad == "state" && lo > 0 { state_in[0] ^= 1; }
    // the two hooks only the AGGREGATE can catch (no chunk can): a MIDDLE run's start state (the run owning the last input
    // starts from the true state, so the chain breaks between runs), and the digest of the run owning input 0 when that
    // run spends no taproot output (so no signature hash of its own reads it; the run owning the last input checks the
    // true digest): the runs' prevouts slots then differ
    if bad == "state_mid" && lo > 0 && hi < e.len() { state_in[0] ^= 1; }
    if bad == "digest_one" && lo == 0
        && !e[lo..hi].iter().any(|&(_, _, so, sl)| sl == 34 && full[so] == 0x51 && full[so + 1] == 0x20) { digest[0] ^= 1; }
    Some(SplitRun { prevouts: out, state_in, digest })
}

/// One transaction's spent outputs, parsed and hashed ONCE for all its runs: the entries, the spent-scripts state before
/// each input (and after the last), and the digest. A split transaction is written once per chunk it straddles; without
/// this every run re-parsed and re-hashed the whole blob (on the #816 worst-case block, runs x 162 MB of SHA-256). Kept
/// for the last transaction asked about (its runs are written in turn), per thread.
struct TxPrevouts {
    entries: Vec<(usize, usize, usize, usize)>,
    states: Vec<[u32; crate::spk_chain::STATE_WORDS]>,
    digest: [u8; 32],
}

/// The cached transaction is keyed by the blob's whole CONTENT (hazync#842): a copy, compared byte for byte. The key was
/// the blob's address, length and first and last 64 bytes, and a later blob at a reused address with the same length
/// and ends but other bytes in between got the earlier one's states and digest (the guest then refused the chunk: a
/// valid block failed to prove). The compare is one memcmp of the blob per call, far cheaper than the SHA-256 pass the
/// cache saves; callers ask once per transaction, not once per input (liftx_hints), so it is never one per input.
fn tx_prevouts(full: &[u8]) -> Option<std::rc::Rc<TxPrevouts>> {
    thread_local! {
        static LAST: std::cell::RefCell<Option<(Vec<u8>, std::rc::Rc<TxPrevouts>)>> = const { std::cell::RefCell::new(None) };
    }
    if let Some(t) = LAST.with(|l| l.borrow().as_ref().filter(|(b, _)| b[..] == *full).map(|(_, t)| t.clone())) { return Some(t) }
    let entries = txout_entries(full)?;
    let mut chain = crate::spk_chain::SpkChain::new();
    let mut states = Vec::with_capacity(entries.len() + 1);
    for &(_, c, so, sl) in &entries {
        states.push(chain.to_words());
        chain.absorb(&full[c..so + sl]);
    }
    states.push(chain.to_words());
    let t = std::rc::Rc::new(TxPrevouts { digest: chain.finalize(), entries, states });
    LAST.with(|l| *l.borrow_mut() = Some((full.to_vec(), t.clone())));
    Some(t)
}

pub(crate) fn nchunks_env() -> usize {
    std::env::var("HAZYNC_CHUNKS").ok().and_then(|s| s.parse().ok()).unwrap_or(2).max(1)
}

/// The chunk count for THIS block. HAZYNC_CHUNK_TARGET=<predicted cost per chunk, input_costs' units> sizes it:
/// ceil(block's predicted cost / target), between 1 and HAZYNC_CHUNKS. Every proof carries a fixed cost (on the
/// engine ~5 s), so a small block split 16 ways is mostly overhead (engine/results/gpu_a6000_multiblock: 140,000 in
/// 90 s as 16 chunks, 23 s as one). Unset: HAZYNC_CHUNKS, as before. The hints run and the prover must agree (same env).
pub(crate) fn nchunks_for(w: &BlockWitness) -> usize {
    let max = nchunks_env();
    match std::env::var("HAZYNC_CHUNK_TARGET").ok().and_then(|s| s.parse::<u64>().ok()).filter(|&t| t > 0) {
        Some(t) => {
            let total: u64 = input_costs(w).iter().sum();
            (total.div_ceil(t) as usize).clamp(1, max)
        }
        None => max,
    }
}

#[cfg(test)]
mod chunk_packing_tests {
    use super::{pack_chunks, runs_at_cap, SigOps, predicted_sig_ops,
                split_at_cap, split_at_cap_keyed,
                COST_INPUT_BASE, COST_PER_EC_OP, COST_PER_EC_OP_REPEAT};

    // ---- #139: the packer must be able to see the curve, not just the count ----

    /// Taproot is BIP340 Schnorr on BOTH paths; everything else is ECDSA. #139 accelerates only the
    /// latter, so misfiling one is a 13.8x pricing error the packer cannot detect at runtime.
    #[test]
    fn taproot_classifies_as_schnorr_and_the_rest_as_ecdsa() {
        let p2tr_key = SigOps::schnorr(1);
        let p2wpkh   = SigOps::ecdsa(1);
        assert_eq!(p2tr_key.schnorr, 1, "taproot key path must be Schnorr");
        assert_eq!(p2tr_key.ecdsa,   0, "taproot must not be priced as ECDSA");
        assert_eq!(p2wpkh.ecdsa,     1, "P2WPKH must be ECDSA");
        assert_eq!(p2wpkh.schnorr,   0, "P2WPKH must not be priced as Schnorr");
        // total() stays curve-blind, which is what the profile display reports.
        assert_eq!(p2tr_key.total(), p2wpkh.total());
    }

    /// Cost is EXACTLY the two-term linear combination -- no rounding, no cross-terms, no hidden
    /// dependence on the order of the split.
    ///
    /// This replaces `cost_is_curve_blind_while_the_coefficients_are_equal`, which asserted the two
    /// constants were equal and so proved the curve dimension was a no-op. That premise was always
    /// temporary and its own message said so: divergence "is #139 landing, and this test's premise
    /// with it". #139 has landed (ECDSA 141,612, Schnorr 1,950,000), so the equality is gone while
    /// the linearity it was really protecting is not. `pricing_the_curves_apart_actually_changes_the_cost`
    /// covers the other half: that the divergence actually moves the packer.
    #[test]
    fn cost_is_the_linear_combination_of_the_two_curve_coefficients() {
        for (e, s) in [(0, 0), (1, 0), (0, 1), (3, 2), (7, 11)] {
            let split = SigOps { ecdsa: e, schnorr: s };
            assert_eq!(
                split.cost(),
                super::COST_PER_EC_OP * e + super::COST_PER_SCHNORR_OP * s,
                "cost is not the linear combination of the per-curve coefficients"
            );
        }
        // An all-ECDSA and an all-Schnorr input of the same total must NOT cost the same now.
        assert_ne!(
            SigOps { ecdsa: 4, schnorr: 0 }.cost(), SigOps { ecdsa: 0, schnorr: 4 }.cost(),
            "the curve dimension has stopped biting -- the coefficients have re-converged"
        );
    }

    /// ⚠ The no-op test above would ALSO pass for a refit that does nothing whatsoever. This one shows
    /// the machinery actually bites the moment #139 makes the coefficients diverge -- an ECDSA-heavy
    /// input and a Schnorr-heavy one must then cost different amounts, which is the entire point.
    #[test]
    fn pricing_the_curves_apart_actually_changes_the_cost() {
        let ecdsa_heavy   = SigOps::ecdsa(4);
        let schnorr_heavy = SigOps::schnorr(4);
        let (equal, post_139) = (1_950_000u64, 141_612u64);
        assert_eq!(
            ecdsa_heavy.cost_with(equal, equal), schnorr_heavy.cost_with(equal, equal),
            "with equal coefficients the two must be indistinguishable"
        );
        let a = ecdsa_heavy.cost_with(post_139, equal);
        let b = schnorr_heavy.cost_with(post_139, equal);
        assert!(b > a * 10, "after #139 Schnorr must dominate: {b} vs {a}");
    }

    /// The classifier runs on real bytes, not just constructed SigOps: an unparseable input must fall
    /// back to one ECDSA verify rather than panicking a prover run over a scheduling hint.
    #[test]
    fn unparseable_input_is_charged_one_ecdsa_verify_and_never_panics() {
        let ops = predicted_sig_ops(b"not a transaction", 0, b"not prevouts");
        assert_eq!(ops, SigOps::ecdsa(1));
    }


    /// The invariants `prove_chunk` and `agg_chunks` rely on. If any of these break, chunks stop lining
    /// up with the block's inputs and the guest's `all_binds[idx]` lookup silently compares the wrong
    /// input — so these are correctness properties, not tidiness.
    fn assert_partitions(costs: &[u64], runs: &[(usize, usize)]) {
        assert!(!runs.is_empty() || costs.is_empty(), "no runs for a non-empty block");
        let mut expect = 0usize;
        for &(lo, hi) in runs {
            assert_eq!(lo, expect, "runs must be contiguous and in order: {runs:?}");
            assert!(lo < hi, "runs must be non-empty: {runs:?}");
            expect = hi;
        }
        assert_eq!(expect, costs.len(), "runs must cover every input exactly once: {runs:?}");
    }

    fn max_run(costs: &[u64], runs: &[(usize, usize)]) -> u64 {
        runs.iter().map(|&(lo, hi)| costs[lo..hi].iter().sum::<u64>()).max().unwrap_or(0)
    }

    #[test]
    fn partitions_hold_for_any_shape() {
        let shapes: Vec<Vec<u64>> = vec![
            vec![],
            vec![1_950_000],
            vec![1_950_000; 16],
            vec![1_950_000, 1_950_000, 29_250_000, 1_950_000, 1_950_000],          // one fat multisig input
            vec![29_250_000, 1_950_000, 1_950_000, 1_950_000, 1_950_000],          // fat input first
            vec![1_950_000, 1_950_000, 1_950_000, 1_950_000, 29_250_000],          // fat input last
            (0..100).map(|i| if i % 17 == 0 { 39_000_000 } else { 1_950_000 }).collect(),
        ];
        for costs in &shapes {
            for k in [1usize, 2, 3, 8, 16, 64] {
                assert_partitions(costs, &pack_chunks(costs, k, None));
            }
        }
    }

    #[test]
    fn never_returns_more_runs_than_asked_for() {
        let costs: Vec<u64> = (0..50).map(|i| 1_950_000 + i * 13_000).collect();
        for k in [1usize, 2, 7, 50, 500] {
            let runs = pack_chunks(&costs, k, None);
            assert!(runs.len() <= k.max(1), "asked for {k}, got {}", runs.len());
            assert!(runs.len() <= costs.len(), "more runs than inputs");
        }
    }

    #[test]
    fn uses_every_chunk_when_there_is_work_to_fill_it() {
        // An optimal cap can be reached with fewer runs than requested. Leaving provers idle is a real
        // cost, so the packer keeps dividing.
        let costs = vec![1_950_000u64; 32];
        assert_eq!(pack_chunks(&costs, 8, None).len(), 8);
        assert_eq!(pack_chunks(&costs, 32, None).len(), 32);
    }

    #[test]
    fn beats_equal_input_counts_on_a_skewed_block() {
        // Two 15-of-15 multisig inputs among singles, all landing in the same count-packed chunk.
        let mut costs = vec![1_950_000u64; 64];
        costs[4] = 1_950_000 * 15;
        costs[5] = 1_950_000 * 15;
        let k = 8;

        let by_count: Vec<(usize, usize)> =
            (0..k).map(|c| (c * 8, (c + 1) * 8)).collect();
        let by_cost = pack_chunks(&costs, k, None);
        assert_partitions(&costs, &by_cost);

        assert!(max_run(&costs, &by_cost) < max_run(&costs, &by_count),
            "cost packing did not lower the straggler: {} vs {}",
            max_run(&costs, &by_cost), max_run(&costs, &by_count));
    }

    #[test]
    fn minimises_the_heaviest_run() {
        // The binary search should land on a cap no smaller than achievable: one fewer must need more
        // runs than we are allowed.
        let costs: Vec<u64> = (0..40).map(|i| 100 + (i * 37) % 900).collect();
        let k = 6;
        let runs = pack_chunks(&costs, k, None);
        let cap = max_run(&costs, &runs);
        assert!(runs.len() <= k);
        assert!(cap >= *costs.iter().max().unwrap(), "a run cannot be lighter than its heaviest input");
        assert!(runs_at_cap(&costs, cap - 1) > k,
            "cap {cap} was not minimal — {} runs fit under {}", runs_at_cap(&costs, cap - 1), cap - 1);
    }

    /// Locks in the byte term. Block 741000's chunk 1 and chunk 11 hold the same number of inputs
    /// performing the same number of EC verifies, and chunk 1 still costs more because its
    /// transactions are 20x bigger. An EC-only model rates the two equal and packs them as though
    /// they were.
    ///
    /// The margin shrank when the guest stopped reading its payload through serde (#135): bytes were
    /// 63% of a fat chunk at 182 cycles each, and are ~25% at 36. The term is smaller, not gone —
    /// dropping it costs roughly 1.3x on the straggler here, and more on blocks with fatter
    /// transactions. Measured: chunk 1 109,113,751 cycles against chunk 11 83,264,971.
    #[test]
    fn marshalling_bytes_are_costed_not_just_signatures() {
        let real = |ec: u64, bytes: u64| super::COST_PER_EC_OP * ec + super::COST_PER_INPUT_BYTE * bytes;
        let (lean, fat) = (real(42, 37_933), real(42, 765_282));

        // RE-MEASURED 2026-09-05 under the #139 arm (patch 0005 applied, `hazync_ecmult_verify`
        // present), block 741000, 16 chunks, execute mode. Chunks 1 and 11 are the controlled pair:
        // identical 42 inputs and 42 EC verifies, differing only in bytes (765,282 vs 37,933).
        //
        //   chunk  1 (fat)   10,039,314 cycles
        //   chunk 11 (lean)   7,763,901 cycles      ratio 1.293x
        //
        // The premise HOLDS -- bytes are costed, and an EC-only model would rate these two equal.
        // The old anchors (86,495,630 / 82,090,232) were measured pre-#139, when an ECDSA verify cost
        // 1,950,000 rather than 141,612; they describe a build that no longer exists.
        //
        // ⚠ This deliberately does NOT assert 2% agreement the way the old anchors did. Under #139 the
        // model does not have that accuracy: it predicts 1.574x for this pair against 1.293x measured,
        // because COST_PER_INPUT_BYTE (6) is ~2x the measured 3.13 cycles/byte. A least-squares refit
        // over all 16 chunks gives 106,177*ec + 2.62*bytes + 90,395*inputs at 5.2% mean error, against
        // 13.1% for the current constants. Refitting is a real calibration change and is NOT made here
        // -- block 741000 carries 2 Schnorr verifies out of 723, so it cannot inform the curve split at
        // all, and that split is the dimension the packer most needs to be right about.
        const MEASURED_FAT: f64 = 10_039_314.0;
        const MEASURED_LEAN: f64 = 7_763_901.0;
        assert!(fat > lean, "an EC-only model cannot tell these apart: {fat} vs {lean}");
        // The model must track the measured ordering AND stay within a factor of the measured ratio.
        // This catches the byte term collapsing to zero (ratio -> 1.0) or exploding, which is what the
        // 2% anchors were really protecting, without asserting a precision the constants do not have.
        let model_ratio = fat as f64 / lean as f64;
        let measured_ratio = MEASURED_FAT / MEASURED_LEAN;
        assert!(
            model_ratio > 1.05,
            "the byte term has stopped discriminating: model ratio {model_ratio:.3}x"
        );
        assert!(
            model_ratio / measured_ratio < 1.5 && measured_ratio / model_ratio < 1.5,
            "model ratio {model_ratio:.3}x is far from the measured {measured_ratio:.3}x -- \
             a coefficient changed without re-measuring"
        );

        // And the packer must act on it. Assert the PROPERTY, not a fixed partition: which split wins
        // depends on the coefficients, and an earlier version of this test hard-coded the answer that
        // was optimal at 182 cycles/byte and broke when the byte term was refitted.
        let costs = vec![lean, lean, fat, fat];
        let runs = pack_chunks(&costs, 2, None);
        assert_partitions(&costs, &runs);
        let best = (1..costs.len())
            .map(|split| {
                let l: u64 = costs[..split].iter().sum();
                let r: u64 = costs[split..].iter().sum();
                l.max(r)
            })
            .min()
            .unwrap();
        assert_eq!(max_run(&costs, &runs), best, "not the optimal 2-way split: {runs:?}");
    }

    #[test]
    fn single_input_and_single_chunk_degenerate_cleanly() {
        assert_eq!(pack_chunks(&[1_950_000], 8, None), vec![(0, 1)]);
        assert_eq!(pack_chunks(&[1_950_000; 5], 1, None), vec![(0, 5)]);
        assert!(pack_chunks(&[], 8, None).is_empty());
    }
    /// The key-reuse model must actually MOVE the partition, or it is a no-op wearing a constant.
    /// Two runs of identical shape where one reuses a key and the other does not: the reusing run
    /// should be allowed MORE inputs under the same cap.
    #[test]
    fn key_reuse_lets_a_run_hold_more_inputs() {
        let n = 40;
        let costs = vec![COST_INPUT_BASE + COST_PER_EC_OP; n];
        let savings = vec![COST_PER_EC_OP - COST_PER_EC_OP_REPEAT; n];
        let same = vec![Some([7u8; 33]); n];          // every input reuses one key
        let distinct: Vec<Option<[u8; 33]>> =
            (0..n).map(|i| { let mut k = [0u8; 33]; k[0] = 2; k[1] = i as u8; Some(k) }).collect();

        let cap = (COST_INPUT_BASE + COST_PER_EC_OP) * 10;
        let r_same = split_at_cap_keyed(&costs, &savings, &same, cap);
        let r_diff = split_at_cap_keyed(&costs, &savings, &distinct, cap);
        // Assert the SIZE of the first run, not the number of runs. Run count is a ceiling and rounds
        // the effect away: at n=40 a run of 10 and a run of 12 both give 4 runs, so this read as "no
        // improvement" for any saving under 3.3x. The first run's width is what the discount actually
        // moves, and it moves by the whole discount rather than by whatever survives the rounding.
        let (w_same, w_diff) = (r_same[0].1 - r_same[0].0, r_diff[0].1 - r_diff[0].0);
        assert!(
            w_same > w_diff,
            "reused keys must pack denser: same={w_same} inputs in the first run, distinct={w_diff}"
        );
        // and the unkeyed walk must agree with the all-distinct case, since nothing is ever reused
        assert_eq!(split_at_cap(&costs, cap).len(), r_diff.len());
    }

}

#[cfg(test)]
mod cost_report {
    //! Measurement harness for the cost model (engine/results/cost_model_scripts): for each block JSON in
    //! HAZYNC_COST_REPORT ("<label>=<path>,..."), the chunk bounds and the predicted cost of each chunk under the current
    //! model and env (set HAZYNC_CHUNK_TARGET / HAZYNC_CHUNKS as the engine does). Ignored: it reads local files.
    //!   HAZYNC_CHUNK_TARGET=900000000 HAZYNC_CHUNKS=16 HAZYNC_COST_REPORT=a=block.json \
    //!     cargo test --release -p host cost_report -- --ignored --nocapture
    #[test]
    #[ignore]
    fn report() {
        let list = std::env::var("HAZYNC_COST_REPORT").expect("HAZYNC_COST_REPORT=<label>=<block.json>,...");
        for item in list.split(',') {
            let (label, path) = item.split_once('=').expect("<label>=<path>");
            let j: serde_json::Value = serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap();
            let (_, w) = crate::build_full_from(j);
            let costs = super::input_costs(&w);
            let bounds = super::chunk_bounds(&w, super::nchunks_for(&w));
            let total: u64 = costs.iter().sum();
            println!("COSTREPORT {label} inputs {} chunks {} predicted {total}", w.inputs.len(), bounds.len());
            if let Ok(d) = std::env::var("HAZYNC_COST_DUMP_DIR") {
                // per input: v1 cost, base+signature cost, whole tx bytes, share bytes, legacy position, script extra
                let v1 = super::input_costs_v1(&w);
                let mut out = String::new();
                for (k, inp) in w.inputs.iter().enumerate() {
                    let (tx, pv) = (&w.txs[inp.tx_idx as usize].0, &w.tx_prevouts[inp.tx_idx as usize].0);
                    let f = super::cost_features(tx, inp.input_idx, pv);
                    out += &format!("{} {} {} {} {} {}\n", v1[k], super::COST_INPUT_BASE + f.ops.cost(), tx.len() + pv.len(),
                                    f.share_bytes, f.legacy_pos, f.script_extra);
                }
                std::fs::write(format!("{d}/{label}.inputs"), out).unwrap();
            }
            for (i, (lo, hi)) in bounds.iter().enumerate() {
                println!("COSTREPORT {label} chunk {i:02} [{lo}..{hi}) predicted {}", costs[*lo..*hi].iter().sum::<u64>());
            }
        }
    }
}

#[cfg(test)]
mod cost_features_tests {
    //! The executed-script and legacy-position terms (engine/results/cost_model_scripts, 27.11.2026).
    use super::{cost_features, executed_script, SCRIPT_ALLOWANCE};
    use bitcoin::consensus::serialize;
    use bitcoin::hashes::Hash;
    use bitcoin::{absolute::LockTime, transaction::Version, Amount, OutPoint, ScriptBuf, Sequence, Transaction, TxIn, TxOut,
                  Txid, Witness};

    /// A transaction spending `spks.len()` coins (one per script / scriptSig / witness), with one output.
    fn tx(spends: &[(ScriptBuf, ScriptBuf, Vec<Vec<u8>>)]) -> (Vec<u8>, Vec<u8>) {
        let input = spends.iter().enumerate().map(|(i, (_, ss, w))| TxIn {
            previous_output: OutPoint { txid: Txid::from_byte_array([7; 32]), vout: i as u32 },
            script_sig: ss.clone(), sequence: Sequence::MAX, witness: Witness::from_slice(w),
        }).collect();
        let t = Transaction { version: Version::TWO, lock_time: LockTime::ZERO, input,
                              output: vec![TxOut { value: Amount::from_sat(1), script_pubkey: ScriptBuf::from_bytes(vec![0x51]) }] };
        let prev: Vec<TxOut> = spends.iter().map(|(spk, _, _)| TxOut { value: Amount::from_sat(2), script_pubkey: spk.clone() }).collect();
        (serialize(&t), serialize(&prev))
    }
    fn p2wsh_of(ws: &[u8]) -> ScriptBuf {
        let h = bitcoin::hashes::sha256::Hash::hash(ws).to_byte_array();
        let mut v = vec![0x00, 0x20]; v.extend_from_slice(&h); ScriptBuf::from_bytes(v)
    }
    fn p2tr() -> ScriptBuf { let mut v = vec![0x51, 0x20]; v.extend_from_slice(&[9; 32]); ScriptBuf::from_bytes(v) }
    fn p2wpkh() -> ScriptBuf { let mut v = vec![0x00, 0x14]; v.extend_from_slice(&[3; 20]); ScriptBuf::from_bytes(v) }
    fn p2pkh() -> ScriptBuf {
        let mut v = vec![0x76, 0xa9, 0x14]; v.extend_from_slice(&[4; 20]); v.extend_from_slice(&[0x88, 0xac]); ScriptBuf::from_bytes(v)
    }
    const E: ScriptBuf = ScriptBuf::new();

    #[test]
    fn a_tapscript_leaf_is_charged_past_the_allowance() {
        for (len, want) in [(400usize, 0u64), (520, 0), (600, 80), (500_001, 500_001 - SCRIPT_ALLOWANCE)] {
            let leaf = vec![0x6f; len]; // OP_3DUP, as the attack leaf
            let (raw, pv) = tx(&[(p2tr(), E, vec![vec![1; 520], leaf, vec![0xc0; 33]])]);
            assert_eq!(cost_features(&raw, 0, &pv).script_extra, want, "leaf of {len} bytes");
        }
        // with an annex the leaf is still the item before the control block
        let (raw, pv) = tx(&[(p2tr(), E, vec![vec![1; 64], vec![0x6f; 1000], vec![0xc0; 33], vec![0x50, 1]])]);
        assert_eq!(cost_features(&raw, 0, &pv).script_extra, 1000 - SCRIPT_ALLOWANCE);
        // the key path executes no script
        let (raw, pv) = tx(&[(p2tr(), E, vec![vec![1; 64]])]);
        assert_eq!(executed_script(&raw, 0, &pv), None);
    }

    #[test]
    fn a_p2wsh_script_is_charged_unless_it_is_multisig() {
        let ws = vec![0x75; 1000]; // OP_DROP x 1000
        let (raw, pv) = tx(&[(p2wsh_of(&ws), E, vec![vec![], ws.clone()])]);
        assert_eq!(cost_features(&raw, 0, &pv).script_extra, 1000 - SCRIPT_ALLOWANCE);
        // 2-of-3 multisig: priced by the signature terms, not here
        let mut ms = vec![0x52]; for _ in 0..3 { ms.push(33); ms.extend_from_slice(&[2; 33]); } ms.extend_from_slice(&[0x53, 0xae]);
        let (raw, pv) = tx(&[(p2wsh_of(&ms), E, vec![vec![], vec![1; 72], vec![1; 72], ms.clone()])]);
        assert_eq!(executed_script(&raw, 0, &pv), None);
        // a short P2WSH script (an HTLC is ~100-150 bytes) costs nothing extra
        let (raw, pv) = tx(&[(p2wsh_of(&[0x51; 140]), E, vec![vec![0x51; 140]])]);
        assert_eq!(cost_features(&raw, 0, &pv).script_extra, 0);
    }

    #[test]
    fn standard_spends_are_unchanged() {
        let (raw, pv) = tx(&[(p2wpkh(), E, vec![vec![1; 72], vec![2; 33]])]);
        let f = cost_features(&raw, 0, &pv);
        assert_eq!((executed_script(&raw, 0, &pv), f.script_extra, f.legacy_pos), (None, 0, 0));
        let ss = ScriptBuf::from_bytes([vec![72], vec![1; 72], vec![33], vec![2; 33]].concat());
        let (raw, pv) = tx(&[(p2pkh(), ss, vec![])]);
        assert_eq!((executed_script(&raw, 0, &pv), cost_features(&raw, 0, &pv).script_extra), (None, 0));
    }

    #[test]
    fn a_bare_non_template_script_is_charged() {
        // mem_k1140's shape: a bare output script of 9,818 bytes (pushes of 520-byte items and OP_CHECKSIGs)
        let mut spk = Vec::new();
        for _ in 0..18 { spk.extend_from_slice(&[0x4d, 0x08, 0x02]); spk.extend_from_slice(&[1; 520]); }
        while spk.len() < 9_818 { spk.push(0xac); }
        let (raw, pv) = tx(&[(ScriptBuf::from_bytes(spk), E, vec![])]);
        assert_eq!(cost_features(&raw, 0, &pv).script_extra, 9_818 - SCRIPT_ALLOWANCE);
    }

    #[test]
    fn legacy_position_falls_with_the_input_index_and_share_splits_the_transaction() {
        let ss = ScriptBuf::from_bytes([vec![72], vec![1; 72], vec![33], vec![2; 33]].concat());
        let (raw, pv) = tx(&[(p2pkh(), ss.clone(), vec![]), (p2pkh(), ss.clone(), vec![]), (p2pkh(), ss, vec![])]);
        let f: Vec<_> = (0..3).map(|i| cost_features(&raw, i, &pv)).collect();
        // 41 per input from this one on, plus the one output (1-byte script + 9)
        assert_eq!(f.iter().map(|x| x.legacy_pos).collect::<Vec<_>>(), vec![41 * 3 + 10, 41 * 2 + 10, 41 + 10]);
        assert!(f.iter().all(|x| x.share_bytes == ((raw.len() + pv.len()) / 3) as u64));
        // a witness spend signs with BIP143 / BIP341: no legacy position
        let (raw, pv) = tx(&[(p2wpkh(), E, vec![vec![1; 72], vec![2; 33]])]);
        assert_eq!(cost_features(&raw, 0, &pv).legacy_pos, 0);
    }
}

#[cfg(test)]
mod cost_cap_plan_tests {
    //! hazync#832: planned chunks stay under the engine's metered-cost cap by the cost model.
    fn load(f: &str) -> crate::BlockWitness {
        let _g = crate::sink::pinned_streams::BUILD_FULL_LOCK.lock().unwrap_or_else(|e| e.into_inner());
        let p = format!("{}/../{f}", env!("CARGO_MANIFEST_DIR"));
        let t = std::fs::read_to_string(&p).unwrap_or_else(|e| panic!("{p}: {e}"));
        crate::build_full_from(serde_json::from_str(&t).unwrap()).1
    }

    /// No ordinary block's partition changes: every real block's chunks are far under the planning cap.
    #[test]
    fn ordinary_blocks_keep_their_partition() {
        for f in ["block_962000.json", "block_741000.json", "block_130000.json", "block_965500.json"] {
            let w = load(f);
            for n in [1, 4, 16] {
                let b = super::chunk_bounds_raw(&w, n);
                assert_eq!(super::split_over_cap_at(&w, b.clone(), super::PLAN_COST_CAP), b, "{f}, {n} chunks");
            }
        }
    }

    /// A cap the block's chunks pass: every chunk is cut until it is under the cap or is one input; the pieces tile the
    /// block in order.
    #[test]
    fn a_chunk_over_the_cap_is_cut_until_it_fits() {
        let w = load("block_962000.json");
        let costs = super::input_costs(&w);
        let b = super::chunk_bounds_raw(&w, 1);
        let total: u64 = costs.iter().sum::<u64>() * super::ENGINE_COST_PER_UNIT;
        let cap = total / 7;
        let out = super::split_over_cap_at(&w, b.clone(), cap);
        assert!(out.len() >= 7, "{} chunks for a cap of a seventh of the block", out.len());
        assert_eq!(out.first().unwrap().0, 0);
        assert_eq!(out.last().unwrap().1, w.inputs.len());
        assert!(out.windows(2).all(|p| p[0].1 == p[1].0), "the pieces tile the block in order");
        for &(lo, hi) in &out {
            let c: u64 = costs[lo..hi].iter().sum::<u64>() * super::ENGINE_COST_PER_UNIT;
            assert!(c <= cap || hi - lo == 1, "{lo}..{hi}: {c} over the cap {cap}");
        }
    }
}

#[cfg(test)]
mod split_prevouts_tests {
    //! hazync#816: what a chunk holding part of a transaction receives (split_run_prevouts), and the cost model parsing
    //! each transaction once.
    use super::{split_run_prevouts, txout_entries};
    use crate::spk_chain::{compact_size, SpkChain};
    use sha2::{Digest, Sha256};

    /// Core's serialization of spent outputs with these (amount, script) entries.
    fn blob(e: &[(u64, Vec<u8>)]) -> Vec<u8> {
        let mut c = [0u8; 9];
        let mut b = Vec::new();
        let n = compact_size(e.len() as u64, &mut c); b.extend_from_slice(&c[..n]);
        for (v, s) in e {
            b.extend_from_slice(&v.to_le_bytes());
            let n = compact_size(s.len() as u64, &mut c); b.extend_from_slice(&c[..n]);
            b.extend_from_slice(s);
        }
        b
    }

    fn entries() -> Vec<(u64, Vec<u8>)> {
        [22usize, 34, 6_644, 0, 25, 300, 34, 23].iter().enumerate()
            .map(|(i, &n)| (1000 + i as u64, (0..n).map(|j| (i * 13 + j) as u8).collect())).collect()
    }

    #[test]
    fn a_whole_transaction_is_sent_as_it_is() {
        let e = entries();
        assert!(split_run_prevouts(&blob(&e), 0, e.len()).is_none());
    }

    #[test]
    fn a_split_run_gets_its_own_scripts_every_amount_and_the_chained_stream() {
        let e = entries();
        let full = blob(&e);
        // the BIP341 digest, directly: SHA-256 of every script with its CompactSize
        let mut stream = Vec::new();
        let mut c = [0u8; 9];
        for (_, s) in &e { let n = compact_size(s.len() as u64, &mut c); stream.extend_from_slice(&c[..n]); stream.extend_from_slice(s); }
        let want: [u8; 32] = Sha256::digest(&stream).into();
        for (lo, hi) in [(0, 3), (3, 5), (5, 8), (2, 3), (0, 1), (7, 8)] {
            let r = split_run_prevouts(&full, lo, hi).expect("a split run");
            assert_eq!(r.digest, want, "run {lo}..{hi}");
            let want_sparse: Vec<(u64, Vec<u8>)> = e.iter().enumerate()
                .map(|(i, (v, s))| (*v, if (lo..hi).contains(&i) { s.clone() } else { Vec::new() })).collect();
            assert_eq!(r.prevouts, blob(&want_sparse), "run {lo}..{hi}: sparse prevouts");
            assert_eq!(txout_entries(&r.prevouts).unwrap().len(), e.len());
            // the state the run starts at is the stream over inputs 0..lo
            let mut s = SpkChain::new();
            for (_, x) in &e[..lo] { s.absorb_script(x); }
            assert_eq!(r.state_in, s.to_words(), "run {lo}..{hi}: state in");
        }
        // the runs 0..3, 3..5, 5..8 chained as the guest chains them end at the digest
        let mut s = SpkChain::from_words(&split_run_prevouts(&full, 0, 3).unwrap().state_in).unwrap();
        for (lo, hi) in [(0, 3), (3, 5), (5, 8)] {
            let r = split_run_prevouts(&full, lo, hi).unwrap();
            assert_eq!(s.to_words(), r.state_in);
            for (_, x) in &e[lo..hi] { s.absorb_script(x); }
        }
        assert_eq!(s.finalize(), want);
        // the sparse blob is far smaller than the whole when the scripts are large
        assert!(split_run_prevouts(&full, 3, 5).unwrap().prevouts.len() < full.len() / 10);
    }

    /// hazync#842: a blob at the address an earlier one had, with the same length and first and last 64 bytes but
    /// other bytes in between (a later block's witness reusing the allocation), gets its OWN states and digest, not the
    /// earlier blob's cached ones.
    #[test]
    fn a_blob_reusing_an_address_with_the_same_ends_is_not_served_stale() {
        let e = entries();
        let mut e2 = e.clone();
        e2[2].1[3000] ^= 0xff;                        // a byte in the middle of the 6,644-byte script: ends unchanged
        let want = split_run_prevouts(&blob(&e2), 3, 5).unwrap();
        let mut buf = blob(&e);
        let first = split_run_prevouts(&buf, 3, 5).unwrap();
        assert_ne!(first.state_in, want.state_in);
        let at = buf.as_ptr();
        buf.copy_from_slice(&blob(&e2));              // the same allocation, length and ends; another middle
        assert_eq!(buf.as_ptr(), at);
        let got = split_run_prevouts(&buf, 3, 5).unwrap();
        assert_eq!(got.state_in, want.state_in, "the start state is the new blob's");
        assert_eq!(got.digest, want.digest, "the digest is the new blob's");
        assert_eq!(got.prevouts, want.prevouts);
    }

    #[test]
    fn a_blob_that_does_not_parse_is_sent_whole() {
        let mut b = blob(&entries());
        b.push(0);
        assert!(split_run_prevouts(&b, 1, 2).is_none());
        assert!(split_run_prevouts(&b[..b.len() - 5], 1, 2).is_none());
    }

    /// The cost model parses each transaction once; every input's cost must be what the per-input form gives.
    #[test]
    fn input_costs_parsed_once_equal_the_per_input_form() {
        let _g = crate::sink::pinned_streams::BUILD_FULL_LOCK.lock().unwrap_or_else(|e| e.into_inner());
        for f in ["block_962000.json", "block_741000.json", "block_130000.json"] {
            let p = format!("{}/../{f}", env!("CARGO_MANIFEST_DIR"));
            let t = std::fs::read_to_string(&p).unwrap_or_else(|e| panic!("{p}: {e}"));
            let (_, w) = crate::build_full_from(serde_json::from_str(&t).unwrap());
            let per_input: Vec<u64> = w.inputs.iter().map(|inp| {
                let (tx, pv) = (&w.txs[inp.tx_idx as usize].0, &w.tx_prevouts[inp.tx_idx as usize].0);
                let f = super::cost_features(tx, inp.input_idx, pv);
                super::cost_const("HAZYNC_COST_INPUT_BASE", super::COST_INPUT_BASE)
                    + f.ops.cost()
                    + super::cost_const("HAZYNC_COST_INPUT_BYTE", super::COST_PER_INPUT_BYTE) * f.share_bytes
                    + super::cost_const("HAZYNC_COST_LEGACY_POS", super::COST_PER_LEGACY_POS) * f.legacy_pos
                    + super::cost_const("HAZYNC_COST_SCRIPT_BYTE", super::COST_PER_SCRIPT_BYTE) * f.script_extra
                    + super::cost_const("HAZYNC_COST_LEGACY_BYTE", super::COST_PER_LEGACY_BYTE)
                        * super::legacy_sighash_bytes(tx, inp.input_idx)
            }).collect();
            assert_eq!(super::input_costs(&w), per_input, "{f}");
            let rs: Vec<u64> = w.inputs.iter().map(|inp| super::predicted_sig_ops(&w.txs[inp.tx_idx as usize].0, inp.input_idx,
                &w.tx_prevouts[inp.tx_idx as usize].0).total() * (super::cost_const("HAZYNC_COST_EC_OP", super::COST_PER_EC_OP)
                .saturating_sub(super::cost_const("HAZYNC_COST_EC_OP_REPEAT", super::COST_PER_EC_OP_REPEAT)))).collect();
            assert_eq!(super::repeat_savings(&w), rs, "{f}");
        }
    }
}
