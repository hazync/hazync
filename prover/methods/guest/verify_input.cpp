// Verify one transaction input using Bitcoin Core's REAL VerifyScript + interpreter + sighash.
// General form: legacy, segwit v0 (BIP143), and taproot (BIP341) — the taproot sighash needs all
// spent outputs, supplied via PrecomputedTransactionData.
#include <primitives/transaction.h>
#include <script/interpreter.h>
#include <script/script.h>
#include <span.h>
#include <vector>
#include <cstring>
#include <cstdint>
#include <algorithm>
#include <secp256k1.h>
#include <crypto/sha256.h>
#include <consensus/tx_check.h>
#include <consensus/validation.h>
#include <consensus/amount.h>
#include <consensus/merkle.h>
#include <arith_uint256.h>
#include <hash.h>
#include <uint256.h>
#include <chain.h>              // real CBlockIndex (feeds the retarget)
#include <pow.h>                // real CalculateNextWorkRequired
#include <consensus/params.h>   // Consensus::Params (mainnet PoW parameters)
#include <consensus/consensus.h> // MAX_BLOCK_WEIGHT / MAX_BLOCK_SIGOPS_COST / WITNESS_SCALE_FACTOR
#include <kernel/chainparams.h> // real mainnet CChainParams::Main() (authoritative consensus constants)
#ifdef HAZYNC_SIGNET
#include <signet.h>             // CheckSignetBlockSolution (BIP325)
#include <primitives/block.h>
#endif
#include <memory>
#include <string>

static const Consensus::Params& net_params();

// Minimal byte reader satisfying the Stream interface Core's Unserialize needs (no streams.h).
struct MiniReader {
    const std::byte* p;
    const std::byte* e;
    // Fail closed (trap -> guest abort -> no proof) on any read/skip past the buffer end, so a truncated
    // or malformed blob can never OOB-read adjacent guest heap (the zkVM has no memory protection). Every
    // consensus value is recomputed + PoW-bound, so this is robustness, not a soundness fix — but it turns
    // a wild read into a clean rejection.
    void read(Span<std::byte> dst) {
        if (dst.size()) {
            if (dst.size() > static_cast<size_t>(e - p)) __builtin_trap();
            std::memcpy(dst.data(), p, dst.size()); p += dst.size();
        }
    }
    void ignore(size_t n) { if (n > static_cast<size_t>(e - p)) __builtin_trap(); p += n; }
    template <typename T> MiniReader& operator>>(T&& obj) { ::Unserialize(*this, obj); return *this; }
};

static void le(unsigned char* b, uint64_t v, int n) { for (int i = 0; i < n; i++) b[i] = (unsigned char)(v >> (8 * i)); }

// Domain-separation tags — MUST equal hazync-utreexo's TAG_LEAF/TAG_NODE (accumulator/src/lib.rs) and
// the guest Rust utreexo.rs. `scripts/check-utreexo.sh` gates all three.
//
// A leaf preimage is 58 + scriptPubKey bytes (tag included), so an untagged one would be 57 + len and a
// 7-byte scriptPubKey would give a 64-byte preimage — the length an untagged interior node hashes. Without a tag the leaf and interior domains genuinely overlap,
// and the only barrier is that a leaf preimage opens with a txid. A txid is the hash of a transaction
// an attacker can construct and grind, so that is a cost argument, not a separation. One tag byte
// makes it a property of the construction instead.
static const unsigned char TAG_LEAF = 0x00;

#ifdef HAZYNC_LEAF_ONEBUF
// libzync round 12: the leaf preimage assembled in one buffer and hashed with ONE CSHA256::Write,
// instead of nine small writes. Byte-identical preimage; false (caller uses the field-by-field path)
// only for a scriptPubKey too long for the stack buffer.
static bool hz_leaf(uint8_t* out, const unsigned char* txid, uint32_t vout, uint64_t value,
                    const unsigned char* spk, size_t spk_len, uint32_t height, uint32_t cb, uint32_t mtp) {
    unsigned char b[384];
    if (spk_len > sizeof(b) - 58) return false;
    b[0] = TAG_LEAF;
    std::memcpy(b + 1, txid, 32);
    le(b + 33, vout, 4);
    le(b + 37, value, 8);
    le(b + 45, spk_len, 4);
    std::memcpy(b + 49, spk, spk_len);
    unsigned char* t = b + 49 + spk_len;
    le(t, height, 4);
    t[4] = (unsigned char)cb;
    le(t + 5, mtp, 4);
    CSHA256().Write(b, 58 + spk_len).Finalize(out);
    return true;
}
#endif

// Canonical Hazync UTXO-leaf commitment for the coin spent by input `input_idx`:
//   SHA256( TAG_LEAF || txid || vout || value || len(scriptPubKey) || scriptPubKey || coin_height
//           || is_coinbase || coin_mtp ), byte-exact in docs/libzync/UTREEXO_FORMAT.md section 2.
// Height, coinbase flag, and creation median-time-past are committed so maturity + BIP68 (height AND
// time) checks can't lie about the coin's age.
// Returns false without writing `out_leaf` when the witness cannot address the input; see the guard.
static bool coin_leaf(const CTransaction& tx, const std::vector<CTxOut>& spent, unsigned input_idx,
                      uint32_t coin_height, uint32_t coin_is_coinbase, uint32_t coin_mtp, uint8_t* out_leaf) {
    // The one unguarded index in this file until audit #5 (L-1). Every sibling entry point validates
    // the prevouts vector before indexing it — verify_input (-60), check_input_locks (-43),
    // tx_full_sigops (poison cost), tx_input_prevout_txid (0) — and this did not, so a witness whose
    // prevouts are shorter than vin produced a wild read. In a zkVM there is no memory protection to
    // turn that into a fault; it silently reads whatever is adjacent.
    //
    // No exposure was ever demonstrated: check_tx's -24 rejects the same tx in the same loop, and a
    // leaf built from garbage fails the accumulator delete regardless — every path already ended in a
    // reject. Fixed anyway, because "unreachable" here rests on the ORDER of two checks in a different
    // function, and that is a property of today's call sites rather than of this code.
    if (input_idx >= spent.size() || input_idx >= tx.vin.size()) return false;
    const COutPoint& op = tx.vin[input_idx].prevout;
    const CTxOut& coin = spent[input_idx];
#ifdef HAZYNC_LEAF_ONEBUF
    if (hz_leaf(out_leaf, reinterpret_cast<const unsigned char*>(op.hash.begin()), op.n, (uint64_t)coin.nValue,
                reinterpret_cast<const unsigned char*>(coin.scriptPubKey.data()), coin.scriptPubKey.size(),
                coin_height, coin_is_coinbase, coin_mtp)) return true;
#endif
    CSHA256 h;
    unsigned char b8[8];
    h.Write(&TAG_LEAF, 1);
    h.Write(reinterpret_cast<const unsigned char*>(op.hash.begin()), 32);
    le(b8, op.n, 4); h.Write(b8, 4);
    le(b8, (uint64_t)coin.nValue, 8); h.Write(b8, 8);
    // N2: length-prefix the only variable-length field so the preimage stays injective even if a future
    // change adds another variable field. MUST stay byte-identical to tx_out_leaves + the host coin_leaf.
    le(b8, coin.scriptPubKey.size(), 4); h.Write(b8, 4);
    h.Write(reinterpret_cast<const unsigned char*>(coin.scriptPubKey.data()), coin.scriptPubKey.size());
    le(b8, coin_height, 4); h.Write(b8, 4);
    unsigned char cb = (unsigned char)coin_is_coinbase; h.Write(&cb, 1);
    le(b8, coin_mtp, 4); h.Write(b8, 4);
    h.Finalize(out_leaf);
    return true;
}

// Compute ONLY the coin leaf for an input (no VerifyScript) — cheap, used by the aggregation proof
// to bind each chunk's committed leaf to the right input without re-verifying the (expensive) script.
// Batch form of `coin_leaf_only`: deserialise the transaction and its prevouts ONCE, then emit a
// leaf for every input of that transaction the caller owns.
//
// WHY. `coin_leaf_only` deserialises the whole transaction and all its prevouts to compute the leaf
// for ONE input, so a 500-input transaction was deserialised 500 times. Measured on block 962,000 it
// was 1,794,484,972 cycles — 77% of the aggregate's input loop and 55% of the entire aggregate.
//
// This is hazync#135's shape for the third time. #136/#137 removed it from the chunk payload by
// adding `verify_inputs_batch`; the two-level `tx_bind` removed it from the binding digest; the
// aggregate's leaf recomputation still had it. This mirrors `verify_inputs_batch` exactly, minus
// VerifyScript — the aggregate takes script validity from the chunks and only needs the leaf.
//
// SEC-3 is preserved: prevouts must match inputs, and an out-of-range index is rejected per input.
// On any failure the leaf is ZEROED rather than left as whatever was in the caller's buffer — a
// deterministic function must not return uninitialised memory, and zero is a value no real coin
// hashes to, so it fails the accumulator delete rather than passing silently.
// The legacy sighash cache in interpreter.cpp (patches/libzync/0101, HAZYNC_LEGACY_SIGHASH) is keyed by the tx's vin /
// vout addresses, hz_lsh_key (cleared by the C heap's free() of either buffer, src/c_heap.rs: THE mechanism against a
// recycled address, review R4-5 F3) and this generation, which EVERY script entry point bumps (hz_new_script_tx; review
// 11-14: only the chunk path did). The generation alone is enough only while one generation runs ONE transaction.
extern "C" { unsigned hz_tx_generation = 0; }
static inline void hz_new_script_tx() { ++hz_tx_generation; }
#ifdef HAZYNC_TX_ONCE
#include <map>
// libzync EXPERIMENT: parse each transaction ONCE per guest run.
//
// The aggregate called ~6 of the functions below per transaction, and every one deserialised the
// bytes again and most rebuilt a CTransaction -- which hashes the txid AND the wtxid in its
// constructor. Measured on block 962,000: the CTransaction constructor alone was 36.8% of the
// aggregate. This keeps one CTransaction per distinct transaction and hands every caller the same
// object. The SAME Core types and functions consume it; only the number of parses changes.
//
// Keyed by (pointer, length), and a hit is CONFIRMED by comparing the stored bytes with the caller's,
// so a reused buffer holding different bytes re-parses instead of returning a stale transaction.
// Entries are never evicted: the guest validates one block and exits.
struct HzCachedTx {
    unsigned char head[32], tail[32];   // the hit guard: first / last 32 bytes (see hz_same_bytes)
    std::unique_ptr<const CTransaction> tx;
};
// The hit guard. The key is (pointer, length) of a Rust buffer (the witness), and Rust's guest heap is
// risc0's BUMP allocator: no Rust address is ever handed out twice in one run, so the key alone identifies
// a buffer. (The libzync C heap recycles, src/c_heap.rs, hazync#794, but no C-heap buffer is a key here;
// c_heap::startup_check checks Rust's never reuses.) So a full compare is redundant, and it cost 9%
// of the aggregate. What remains is a tripwire on the first and last 32 bytes, against a future
// allocator change -- not the soundness argument.
static void hz_remember(unsigned char* head, unsigned char* tail, const uint8_t* p, unsigned len) {
    const unsigned k = len < 32 ? len : 32;
    std::memcpy(head, p, k);
    std::memcpy(tail, p + len - k, k);
}
static bool hz_same_bytes(const unsigned char* head, const unsigned char* tail, const uint8_t* p, unsigned len) {
    const unsigned k = len < 32 ? len : 32;
    return std::memcmp(head, p, k) == 0 && std::memcmp(tail, p + len - k, k) == 0;
}
// libzync round 11: the caches live at file scope so hz_cache_reset can empty them. Under agg-lite the
// chunk calls hz_cache_reset before EVERY transaction, so an entry never outlives the transaction it was
// made for. (pointer, length) identifies a buffer only while no address is reused: the guest checks at
// start that the allocator of every buffer keyed here (Rust's) never reuses one (main.rs, c_heap.rs).
#ifdef HAZYNC_RAW_TXID
static void hz_dsha_parts(uint256& out, const unsigned char* a, size_t na, const unsigned char* b, size_t nb,
                          const unsigned char* c, size_t nc) {
    unsigned char t[32];
    CSHA256 h;
    h.Write(a, na);
    if (nb) h.Write(b, nb);
    if (nc) h.Write(c, nc);
    h.Finalize(t);
    CSHA256().Write(t, 32).Finalize(out.begin());
}
// txid and wtxid from the raw bytes. A witness serialisation is
//   version(4) | 0x00 0x01 | inputs..outputs (M) | witnesses | locktime(4)
// and the txid's (no-witness) serialisation is version | inputs..outputs | locktime, so M = its size - 8.
static void hz_seed_hashes(const CTransaction& tx, const uint8_t* raw, unsigned len) {
    uint256 txid, wtxid;
    if (!tx.HasWitness()) {
        hz_dsha_parts(txid, raw, len, nullptr, 0, nullptr, 0);
        tx.HzSetHashes(txid, txid);
        return;
    }
    const size_t nowit = ::GetSerializeSize(TX_NO_WITNESS(tx));
    if (len < 10 || raw[4] != 0x00 || raw[5] != 0x01 || nowit < 8 || 6 + (nowit - 8) + 4 > len) return;
    hz_dsha_parts(txid, raw, 4, raw + 6, nowit - 8, raw + len - 4, 4);
    hz_dsha_parts(wtxid, raw, len, nullptr, 0, nullptr, 0);
    tx.HzSetHashes(txid, wtxid);
}
#endif
static std::map<std::pair<const uint8_t*, unsigned>, HzCachedTx>& hz_tx_cache() {
    static std::map<std::pair<const uint8_t*, unsigned>, HzCachedTx> c;
    return c;
}
static const CTransaction& cached_tx(const uint8_t* tx_bytes, unsigned tx_len) {
    HzCachedTx& e = hz_tx_cache()[{tx_bytes, tx_len}];
    if (e.tx && hz_same_bytes(e.head, e.tail, tx_bytes, tx_len)) return *e.tx;
    MiniReader r{reinterpret_cast<const std::byte*>(tx_bytes),
                 reinterpret_cast<const std::byte*>(tx_bytes) + tx_len};
    CMutableTransaction mtx;
    r >> TX_WITH_WITNESS(mtx);
    hz_remember(e.head, e.tail, tx_bytes, tx_len);
    e.tx = std::make_unique<const CTransaction>(std::move(mtx));  // move: no deep copy of vin / vout / witness
#ifdef HAZYNC_RAW_TXID
    // Only when the parse consumed EVERY byte: Core's deserialiser rejects non-canonical compact sizes
    // and superfluous witness records, so a fully consumed buffer IS the canonical serialisation, and
    // hashing it equals re-serialising the parsed transaction. Any mistake changes the txid / wtxid,
    // which the merkle root and the BIP141 commitment then reject.
    if (r.p == r.e) hz_seed_hashes(*e.tx, tx_bytes, tx_len);
#endif
    return *e.tx;
}
#ifdef HAZYNC_AGG_LITE
// The spent-coin vector, parsed ONCE per transaction: verify_inputs_batch_once, check_tx and
// tx_full_sigops each parsed the same prevouts blob.
struct HzCachedSpent { unsigned char head[32], tail[32]; bool ok = false; std::vector<CTxOut> v; };
static std::map<std::pair<const uint8_t*, unsigned>, HzCachedSpent>& hz_spent_cache() {
    static std::map<std::pair<const uint8_t*, unsigned>, HzCachedSpent> c;
    return c;
}
static const std::vector<CTxOut>& cached_spent(const uint8_t* prevouts, unsigned len) {
    HzCachedSpent& e = hz_spent_cache()[{prevouts, len}];
    if (e.ok && hz_same_bytes(e.head, e.tail, prevouts, len)) return e.v;
    MiniReader pr{reinterpret_cast<const std::byte*>(prevouts),
                  reinterpret_cast<const std::byte*>(prevouts) + len};
    e.v.clear();
    pr >> e.v;
    hz_remember(e.head, e.tail, prevouts, len);
    e.ok = true;
    return e.v;
}
#endif
extern "C" void hz_cache_reset() {
    hz_tx_cache().clear();
#ifdef HAZYNC_AGG_LITE
    hz_spent_cache().clear();
#endif
    ++hz_tx_generation;
}
#endif

extern "C" int coin_leaves_batch(const uint8_t* tx_bytes, unsigned tx_len,
                                 const uint8_t* prevouts, unsigned prevouts_len,
                                 unsigned n,
                                 const uint32_t* input_idx,
                                 const uint32_t* coin_height,
                                 const uint32_t* coin_is_coinbase,
                                 const uint32_t* coin_mtp,
                                 uint8_t* out_leaves /* 32*n bytes */) {
    auto zero = [&](unsigned k) { for (int i = 0; i < 32; ++i) out_leaves[32 * k + i] = 0; };

    MiniReader r{reinterpret_cast<const std::byte*>(tx_bytes),
                 reinterpret_cast<const std::byte*>(tx_bytes) + tx_len};
#ifdef HAZYNC_TX_ONCE
    const CTransaction& tx = cached_tx(tx_bytes, tx_len);
#else
    CMutableTransaction mtx;
    r >> TX_WITH_WITNESS(mtx);
    CTransaction tx{mtx};
#endif

    MiniReader pr{reinterpret_cast<const std::byte*>(prevouts),
                  reinterpret_cast<const std::byte*>(prevouts) + prevouts_len};
    std::vector<CTxOut> spent;
    pr >> spent;
    if (spent.size() != tx.vin.size()) {           // SEC-3
        for (unsigned k = 0; k < n; k++) zero(k);
        return -60;
    }

    for (unsigned k = 0; k < n; k++) {
        const unsigned i = input_idx[k];
        if (i >= spent.size()) { zero(k); continue; }   // SEC-3, per input
        if (!coin_leaf(tx, spent, i, coin_height[k], coin_is_coinbase[k], coin_mtp[k],
                       out_leaves + 32 * k)) {
            zero(k);
        }
    }
    return 1;
}

extern "C" void coin_leaf_only(const uint8_t* tx_bytes, unsigned tx_len, unsigned input_idx,
                               const uint8_t* prevouts, unsigned prevouts_len,
                               uint32_t coin_height, uint32_t coin_is_coinbase, uint32_t coin_mtp,
                               uint8_t* out_leaf) {
    MiniReader r{reinterpret_cast<const std::byte*>(tx_bytes),
                 reinterpret_cast<const std::byte*>(tx_bytes) + tx_len};
    
#ifdef HAZYNC_TX_ONCE
    const CTransaction& tx = cached_tx(tx_bytes, tx_len);
#else
    CMutableTransaction mtx; r >> TX_WITH_WITNESS(mtx); CTransaction tx{mtx};
#endif

    MiniReader pr{reinterpret_cast<const std::byte*>(prevouts),
                  reinterpret_cast<const std::byte*>(prevouts) + prevouts_len};
    std::vector<CTxOut> spent; pr >> spent;
    // On an unaddressable input, ZERO the leaf rather than leaving the caller's buffer untouched.
    // Returning without writing would hand back whatever happened to be in that memory — a
    // non-deterministic result from a deterministic function, and the guest's whole contract is
    // determinism. Zero is a value no real coin hashes to, so it fails the accumulator delete.
    if (!coin_leaf(tx, spent, input_idx, coin_height, coin_is_coinbase, coin_mtp, out_leaf)) {
        for (int i = 0; i < 32; ++i) out_leaf[i] = 0;
    }
}

// Recompute the UTXO leaves a transaction CREATES — one per SPENDABLE output — so the guest can derive
// the block's output set from the real tx bytes instead of trusting a host-supplied list (soundness),
// and identify in-block-created coins. Provably-unspendable outputs (Core CScript::IsUnspendable():
// OP_RETURN, or script > MAX_SCRIPT_SIZE) never enter the UTXO set and are skipped. Each leaf uses the
// SAME commitment as a spent coin, so a created-output leaf equals the leaf later presented to spend it:
//   SHA256( 0x00 || txid || vout || value || len(scriptPubKey) || scriptPubKey || height || is_coinbase
//           || creation_mtp ), creation_mtp = the median-time-past of the creating block's PARENT
//   (docs/libzync/UTREEXO_FORMAT.md section 2 is the byte-exact statement).
// Writes n*32 leaf bytes into `out` and the tx's txid (32 bytes) into `out_txid`; returns n.
// tx_out_leaves_mv: the same, and for each leaf written also its output index (`out_vout`, u32) and amount
// (`out_value`, u64), when those are not null. The aggregate sorts a block's survivors by (txid, vout) and sums
// their amounts, and an unspendable output skipped here would otherwise shift every later index.
extern "C" uint32_t tx_out_leaves_mv(const uint8_t* tx_bytes, unsigned tx_len,
                                     uint32_t height, uint32_t is_coinbase, uint32_t creation_mtp,
                                     uint8_t* out, uint8_t* out_txid, uint32_t* out_vout, uint64_t* out_value);
extern "C" uint32_t tx_out_leaves(const uint8_t* tx_bytes, unsigned tx_len,
                                  uint32_t height, uint32_t is_coinbase, uint32_t creation_mtp,
                                  uint8_t* out, uint8_t* out_txid) {
    return tx_out_leaves_mv(tx_bytes, tx_len, height, is_coinbase, creation_mtp, out, out_txid, nullptr, nullptr);
}
extern "C" uint32_t tx_out_leaves_mv(const uint8_t* tx_bytes, unsigned tx_len,
                                     uint32_t height, uint32_t is_coinbase, uint32_t creation_mtp,
                                     uint8_t* out, uint8_t* out_txid, uint32_t* out_vout, uint64_t* out_value) {
    MiniReader r{reinterpret_cast<const std::byte*>(tx_bytes),
                 reinterpret_cast<const std::byte*>(tx_bytes) + tx_len};
    
#ifdef HAZYNC_TX_ONCE
    const CTransaction& tx = cached_tx(tx_bytes, tx_len);
#else
    CMutableTransaction mtx; r >> TX_WITH_WITNESS(mtx); CTransaction tx{mtx};
#endif

    const uint256 txid = tx.GetHash();
    std::memcpy(out_txid, txid.begin(), 32);
    uint32_t n = 0;
    unsigned char b8[8];
    for (uint32_t v = 0; v < tx.vout.size(); v++) {
        const CTxOut& o = tx.vout[v];
        if (o.scriptPubKey.IsUnspendable()) continue; // not part of the UTXO set (H3)
#ifdef HAZYNC_LEAF_ONEBUF
        if (hz_leaf(out + (size_t)n * 32, reinterpret_cast<const unsigned char*>(txid.begin()), v, (uint64_t)o.nValue,
                    reinterpret_cast<const unsigned char*>(o.scriptPubKey.data()), o.scriptPubKey.size(),
                    height, is_coinbase, creation_mtp)) {
            if (out_vout) out_vout[n] = v;
            if (out_value) out_value[n] = (uint64_t)o.nValue;
            n++; continue;
        }
#endif
        CSHA256 h;
        h.Write(&TAG_LEAF, 1);
        h.Write(reinterpret_cast<const unsigned char*>(txid.begin()), 32);
        le(b8, v, 4); h.Write(b8, 4);
        le(b8, (uint64_t)o.nValue, 8); h.Write(b8, 8);
        // N2: length-prefix scriptPubKey (see coin_leaf) — keep byte-identical to the spend-side leaf.
        le(b8, o.scriptPubKey.size(), 4); h.Write(b8, 4);
        h.Write(reinterpret_cast<const unsigned char*>(o.scriptPubKey.data()), o.scriptPubKey.size());
        le(b8, height, 4); h.Write(b8, 4);
        unsigned char cb = (unsigned char)is_coinbase; h.Write(&cb, 1);
        le(b8, creation_mtp, 4); h.Write(b8, 4);
        h.Finalize(out + (size_t)n * 32);
        if (out_vout) out_vout[n] = v;
        if (out_value) out_value[n] = (uint64_t)o.nValue;
        n++;
    }
    return n;
}

// The sum of every output's amount, spendable or not. coinlog: with the chunk's fee (inputs minus outputs) it gives the
// amount of every coin the transaction spends, so the aggregate can keep the log's total without per-input amounts.
// CheckTransaction bounds each output and the sum by MAX_MONEY; this runs before the block is refused for a transaction
// that failed it, so the sum saturates rather than overflow (undefined in C++).
extern "C" int64_t tx_total_out(const uint8_t* tx_bytes, unsigned tx_len) {
#ifdef HAZYNC_TX_ONCE
    const CTransaction& tx = cached_tx(tx_bytes, tx_len);
#else
    MiniReader r{reinterpret_cast<const std::byte*>(tx_bytes), reinterpret_cast<const std::byte*>(tx_bytes) + tx_len};
    CMutableTransaction mtx; r >> TX_WITH_WITNESS(mtx); CTransaction tx{mtx};
#endif
    int64_t s = 0;
    for (const CTxOut& o : tx.vout) {
        if (o.nValue < 0 || __builtin_add_overflow(s, o.nValue, &s)) return INT64_MAX;
    }
    return s;
}

// Batch form: txid and output leaves for a transaction, from the deserialise the chunk already did.
//
// Identical output to `tx_out_leaves` — it simply reuses an already-decoded transaction instead of
// decoding it again in the serial aggregate. The aggregate's `gather()` cost 143 M cycles on block
// 962,000 doing exactly this work over bytes the chunks were already holding.
//
// ⚠ THE LEAF COMMITS TO `creation_mtp` (the median-time-past of the block's parent), so a caller computing these in a
// chunk must use the SAME value the aggregate will. Unlike the lock check, getting that wrong is
// FAIL-CLOSED: a mismatched leaf will not match `root_next`, so the block is rejected rather than
// wrongly accepted. A systematic mismatch breaks every block loudly instead of accepting bad ones.
extern "C" uint32_t tx_out_leaves_from(const uint8_t* tx_bytes, unsigned tx_len,
                                       uint32_t height, uint32_t is_coinbase, uint32_t creation_mtp,
                                       uint8_t* out, uint8_t* out_txid) {
    return tx_out_leaves(tx_bytes, tx_len, height, is_coinbase, creation_mtp, out, out_txid);
}


// Recompute a tx's BIP141 wtxid and whether it carries witness data, from the REAL tx bytes — so the
// guest derives has_witness + the witness merkle leaves itself instead of trusting a host-supplied
// wtxid list (SEC-1). Uses Core's own GetWitnessHash()/HasWitness(). Non-witness tx: wtxid == txid.
extern "C" uint32_t tx_wtxid_info(const uint8_t* tx_bytes, unsigned tx_len, uint8_t* out_wtxid) {
    MiniReader r{reinterpret_cast<const std::byte*>(tx_bytes),
                 reinterpret_cast<const std::byte*>(tx_bytes) + tx_len};
    
#ifdef HAZYNC_TX_ONCE
    const CTransaction& tx = cached_tx(tx_bytes, tx_len);
#else
    CMutableTransaction mtx; r >> TX_WITH_WITNESS(mtx); CTransaction tx{mtx};
#endif

    const uint256 w = tx.GetWitnessHash();
    std::memcpy(out_wtxid, w.begin(), 32);
    return tx.HasWitness() ? 1u : 0u;
}

#ifdef HAZYNC_AGG_LITE
#ifndef HAZYNC_TX_ONCE
#error "the libzync guest parses through cached_tx"
#endif
// Core's own consensus/tx_verify.cpp, compiled in core_tx_rules.cpp.
int hz_tx_rules(const CTransaction& tx, const std::vector<CTxOut>& spent, unsigned start, unsigned k,
                const uint32_t* ch, const uint32_t* cb, const uint32_t* cmtp,
                int height, int64_t mtp, int64_t lock_cutoff, uint32_t script_flags, bool csv_active,
                int64_t* out_fee, int64_t* out_weight, int64_t* out_sigops);
int64_t hz_coinbase_sigops(const CTransaction& tx, uint32_t script_flags);
int64_t hz_weight(const CTransaction& tx);

extern "C" int hz_tx_rules_c(const uint8_t* tx_bytes, unsigned tx_len, const uint8_t* prevouts, unsigned prevouts_len,
                             unsigned start, unsigned k, const uint32_t* ch, const uint32_t* cb, const uint32_t* cmtp,
                             uint32_t height, uint32_t mtp, int64_t lock_cutoff, uint32_t script_flags,
                             uint32_t csv_active, int64_t* out_fee, int64_t* out_weight, int64_t* out_sigops) {
    return hz_tx_rules(cached_tx(tx_bytes, tx_len), cached_spent(prevouts, prevouts_len), start, k, ch, cb, cmtp,
                       static_cast<int>(height), mtp, lock_cutoff, script_flags, csv_active != 0,
                       out_fee, out_weight, out_sigops);
}
extern "C" int64_t hz_coinbase_sigops_c(const uint8_t* tx_bytes, unsigned tx_len, uint32_t script_flags) {
    return hz_coinbase_sigops(cached_tx(tx_bytes, tx_len), script_flags);
}
extern "C" int64_t hz_weight_c(const uint8_t* tx_bytes, unsigned tx_len) {
    return hz_weight(cached_tx(tx_bytes, tx_len));
}
#endif

// Absolute locktime finality — exact Core IsFinalTx (consensus/tx_verify.cpp).
extern "C" int is_final_tx(const uint8_t* tx_bytes, unsigned tx_len, int64_t height, int64_t block_time) {
    MiniReader r{reinterpret_cast<const std::byte*>(tx_bytes),
                 reinterpret_cast<const std::byte*>(tx_bytes) + tx_len};
#ifdef HAZYNC_TX_ONCE
    const CTransaction& mtx = cached_tx(tx_bytes, tx_len);
#else
    CMutableTransaction mtx;
    r >> TX_WITH_WITNESS(mtx);
#endif
    if (mtx.nLockTime == 0) return 1;
    const int64_t LOCKTIME_THRESHOLD = 500000000;
    int64_t thr = ((int64_t)mtx.nLockTime < LOCKTIME_THRESHOLD) ? height : block_time;
    if ((int64_t)mtx.nLockTime < thr) return 1;
    for (const auto& in : mtx.vin)
        if (in.nSequence != 0xffffffffu) return 0; // not final
    return 1;
}

// Coinbase maturity (100 blocks) + BIP68 relative locktime (height AND time based) for one input.
// The coin's height/coinbase/creation-MTP are leaf-committed (unforgeable); `spend_mtp` is the
// current block's median-time-past.
// Batch form of `check_input_locks`: deserialise the transaction ONCE, check every input the caller
// owns.
//
// WHY. The per-input form decodes the WHOLE transaction with witness data and then reads exactly two
// things from it — `vin.size()` and `vin[i].nSequence`. Every output, every witness stack and every
// script is decoded and discarded, once per input. Measured on block 962,000 it was 406,105,202
// cycles: 61% of the aggregate's input loop after the leaf batching, and 25% of the whole aggregate.
//
// The consensus logic below is copied unchanged from `check_input_locks` — same constants, same
// gating on spend_height/version/disable-bit, same return codes — so a divergence here would be a
// transcription error, not a design difference. The only change is where the deserialise happens.
// Pull `nSequence` for the requested inputs plus the transaction version, from ONE deserialise.
//
// The aggregate needs exactly these two things to do the BIP68 relative-locktime and coinbase
// maturity arithmetic. It used to obtain them by deserialising the whole transaction per input
// (`check_input_locks`), then per transaction (`check_input_locks_batch`). Handing the raw fields
// back from the chunk removes the deserialise from the serial phase entirely — and unlike handing
// back the lock RESULT, it introduces no dependency on the block's median-time-past, which chunk and
// aggregate derive separately and could disagree about.
extern "C" int tx_seqs_batch(const uint8_t* tx_bytes, unsigned tx_len, unsigned n,
                             const uint32_t* input_idx, uint32_t* out_seqs, int32_t* out_version) {
    MiniReader r{reinterpret_cast<const std::byte*>(tx_bytes),
                 reinterpret_cast<const std::byte*>(tx_bytes) + tx_len};
#ifdef HAZYNC_TX_ONCE
    const CTransaction& mtx = cached_tx(tx_bytes, tx_len);
#else
    CMutableTransaction mtx;
    r >> TX_WITH_WITNESS(mtx);
#endif
    *out_version = mtx.version;
    for (unsigned k = 0; k < n; k++) {
        const unsigned i = input_idx[k];
        // Out of range: report a sequence that disables BIP68 so the caller's arithmetic cannot
        // silently pass. The input is already rejected by verify_inputs_batch's own -60 guard.
        out_seqs[k] = (i < mtx.vin.size()) ? mtx.vin[i].nSequence : 0xFFFFFFFFu;
    }
    return 1;
}

extern "C" int check_input_locks_batch(const uint8_t* tx_bytes, unsigned tx_len,
                                       unsigned n,
                                       const uint32_t* input_idx,
                                       const uint32_t* coin_height,
                                       const uint32_t* coin_is_coinbase,
                                       const uint32_t* coin_mtp,
                                       uint32_t spend_height, uint32_t spend_mtp,
                                       int32_t* out_results) {
    MiniReader r{reinterpret_cast<const std::byte*>(tx_bytes),
                 reinterpret_cast<const std::byte*>(tx_bytes) + tx_len};
#ifdef HAZYNC_TX_ONCE
    const CTransaction& mtx = cached_tx(tx_bytes, tx_len);
#else
    CMutableTransaction mtx;
    r >> TX_WITH_WITNESS(mtx);
#endif

    const uint32_t DISABLE = 1u << 31, TYPE = 1u << 22, MASK = 0x0000ffff, GRANULARITY = 9;
    for (unsigned k = 0; k < n; k++) {
        const unsigned i = input_idx[k];
        if (i >= mtx.vin.size()) { out_results[k] = -43; continue; }
        if (coin_is_coinbase[k] && (uint64_t)spend_height < (uint64_t)coin_height[k] + 100) { out_results[k] = -40; continue; }
        uint32_t seq = mtx.vin[i].nSequence;
        int32_t res = 1;
        if (spend_height >= (uint32_t)net_params().CSVHeight && mtx.version >= 2 && !(seq & DISABLE)) {
            if (seq & TYPE) {
                uint64_t required = (uint64_t)coin_mtp[k] + (((uint64_t)(seq & MASK)) << GRANULARITY);
                if ((uint64_t)spend_mtp < required) res = -42;
            } else {
                uint64_t required = (uint64_t)coin_height[k] + (seq & MASK); // 64-bit: no wraparound (audit 6)
                if ((uint64_t)spend_height < required) res = -41;
            }
        }
        out_results[k] = res;
    }
    return 1;
}

extern "C" int check_input_locks(const uint8_t* tx_bytes, unsigned tx_len, unsigned input_idx,
                                 uint32_t coin_height, uint32_t coin_is_coinbase, uint32_t coin_mtp,
                                 uint32_t spend_height, uint32_t spend_mtp) {
    MiniReader r{reinterpret_cast<const std::byte*>(tx_bytes),
                 reinterpret_cast<const std::byte*>(tx_bytes) + tx_len};
#ifdef HAZYNC_TX_ONCE
    const CTransaction& mtx = cached_tx(tx_bytes, tx_len);
#else
    CMutableTransaction mtx;
    r >> TX_WITH_WITNESS(mtx);
#endif
    // Fail closed on an out-of-range input index (mirrors verify_input's -60 guard) — otherwise a
    // malicious witness triggers an OOB std::vector access below rather than a clean rejection.
    if (input_idx >= mtx.vin.size()) return -43;
    // Coinbase maturity: a coinbase output is unspendable for COINBASE_MATURITY (100) blocks.
    if (coin_is_coinbase && (uint64_t)spend_height < (uint64_t)coin_height + 100) return -40; // 64-bit (audit 6)
    // BIP68 relative locktime — only ENFORCED once CSV is active (Core sets LOCKTIME_VERIFY_SEQUENCE
    // from CSVHeight 419328; below that CalculateSequenceLocks imposes no constraint), and only for tx
    // version >= 2 with the disable bit clear. Gating on spend_height matches Core; without it the guest
    // rejects pre-CSV v2 txs with unmet relative locks that Core accepts.
    uint32_t seq = mtx.vin[input_idx].nSequence;
    const uint32_t DISABLE = 1u << 31, TYPE = 1u << 22, MASK = 0x0000ffff, GRANULARITY = 9;
    if (spend_height >= (uint32_t)net_params().CSVHeight && mtx.version >= 2 && !(seq & DISABLE)) {
        if (seq & TYPE) {
            // Time-based: coin's creation MTP + (value << 9) seconds must have elapsed by this block's MTP.
            uint64_t required = (uint64_t)coin_mtp + (((uint64_t)(seq & MASK)) << GRANULARITY);
            if ((uint64_t)spend_mtp < required) return -42;
        } else {
            uint64_t required = (uint64_t)coin_height + (seq & MASK); // 64-bit: no wraparound (audit 6)
            if ((uint64_t)spend_height < required) return -41;
        }
    }
    return 1;
}

// Per-tx consensus checks with real Core code: structural (CheckTransaction) + the no-inflation
// amount rules (all values in MoneyRange, and for non-coinbase Σinputs ≥ Σoutputs so fee ≥ 0).
// `prevouts` is the full spent-outputs vector for the tx (all inputs). Returns 1 valid, else a
// negative code; `out_fee` gets Σin−Σout (0 for coinbase, handled at block level).
#ifdef HAZYNC_AGG_LITE
extern std::string hz_last_reject;
#endif
extern "C" int check_tx(const uint8_t* tx_bytes, unsigned tx_len,
                        const uint8_t* prevouts, unsigned prevouts_len,
                        int64_t* out_fee) {
    MiniReader r{reinterpret_cast<const std::byte*>(tx_bytes),
                 reinterpret_cast<const std::byte*>(tx_bytes) + tx_len};
#ifdef HAZYNC_TX_ONCE
    const CTransaction& tx = cached_tx(tx_bytes, tx_len);
#else
    CMutableTransaction mtx;
    r >> TX_WITH_WITNESS(mtx);
    CTransaction tx{mtx};
#endif
    #ifdef HAZYNC_AGG_LITE
    const std::vector<CTxOut>& spent = cached_spent(prevouts, prevouts_len);
#else
    MiniReader pr{reinterpret_cast<const std::byte*>(prevouts),
                  reinterpret_cast<const std::byte*>(prevouts) + prevouts_len};
    std::vector<CTxOut> spent;
    pr >> spent;
#endif
    if (!tx.IsCoinBase() && spent.size() != tx.vin.size()) return -24; // SEC-3: prevouts must match inputs

    TxValidationState state;
    if (!CheckTransaction(tx, state)) { // structural consensus failure
#ifdef HAZYNC_AGG_LITE
        hz_last_reject = state.GetRejectReason(); // for the rig: the aggregate's coinbase check logs it
#endif
        return -20;
    }

    CAmount sum_out = 0;
    for (const auto& o : tx.vout) sum_out += o.nValue; // per-output ranges checked in CheckTransaction
    CAmount sum_in = 0;
    for (const auto& c : spent) {
        if (c.nValue < 0 || c.nValue > MAX_MONEY) return -21;
        sum_in += c.nValue;
        if (!MoneyRange(sum_in)) return -22;
    }
    if (!tx.IsCoinBase()) {
        if (sum_in < sum_out) return -23; // negative fee = inflation
        if (out_fee) *out_fee = sum_in - sum_out;
    } else if (out_fee) {
        *out_fee = 0; // coinbase: value bound is subsidy+fees, enforced at block level
    }
    return 1;
}

// Header proof-of-work: mirrors Core's CheckProofOfWorkImpl (pow.cpp) with mainnet powLimit
// (== SetCompact(0x1d00ffff)). Real arith_uint256 SetCompact + comparison. header = 80 bytes.
extern "C" int check_pow(const uint8_t* header) {
    unsigned char h1[32], h2[32];
    CSHA256().Write(header, 80).Finalize(h1);
    CSHA256().Write(h1, 32).Finalize(h2); // double-SHA256 block hash
    uint256 hash;
    std::memcpy(hash.begin(), h2, 32);
    uint32_t nBits = (uint32_t)header[72] | ((uint32_t)header[73] << 8) |
                     ((uint32_t)header[74] << 16) | ((uint32_t)header[75] << 24);
#ifdef HAZYNC_AGG_LITE
    return CheckProofOfWork(hash, nBits, net_params()) ? 1 : -31; // Core's own, from pow.cpp
#endif
    bool neg, over, n2, o2;
    arith_uint256 target, powLimit;
    target.SetCompact(nBits, &neg, &over);
#ifdef HAZYNC_SIGNET
    (void)n2; (void)o2;
    powLimit = UintToArith256(net_params().powLimit); // signet: Core's CheckProofOfWorkImpl bound exactly
#else
    powLimit.SetCompact(0x1d00ffff, &n2, &o2); // mainnet consensus powLimit
#endif
    if (neg || over || target == 0 || target > powLimit) return -30;
    if (UintToArith256(hash) > target) return -31;
    return 1;
}

// BIP141 witness commitment: the coinbase must commit to the witness merkle root. `wtxids` are the
// block's wtxids in order (coinbase wtxid = all-zero per BIP141). Returns 1 valid; if no commitment
// output is present, 1 only when the block has no witness data (has_witness==0), else negative.
extern "C" int check_witness_commitment(const uint8_t* cb, unsigned cb_len,
                                        const uint8_t* wtxids, uint32_t n, uint32_t has_witness) {
    MiniReader r{reinterpret_cast<const std::byte*>(cb), reinterpret_cast<const std::byte*>(cb) + cb_len};
    CMutableTransaction mtx;
    r >> TX_WITH_WITNESS(mtx);
    CTransaction tx{mtx};
    // Find the commitment output: LAST output with scriptPubKey >=38 bytes starting 6a24aa21a9ed.
    int found = -1;
    for (size_t i = 0; i < tx.vout.size(); i++) {
        const CScript& s = tx.vout[i].scriptPubKey;
        if (s.size() >= 38 && s[0] == 0x6a && s[1] == 0x24 &&
            s[2] == 0xaa && s[3] == 0x21 && s[4] == 0xa9 && s[5] == 0xed) found = (int)i;
    }
    if (found < 0) return has_witness ? -1 : 1; // segwit block with witness MUST carry a commitment
    // reserved value = the coinbase input's single 32-byte witness element. Guard the malformed empty-vin
    // case: a 0-input "coinbase" parses fine (CompactSize 0) but would read tx.vin[0] out of bounds — UB in a
    // zkVM with no memory protection. Such a block is rejected anyway (is_coinbase / CheckTransaction
    // bad-txns-vin-empty), but never compute a consensus flag from a wild read.
    if (tx.vin.empty()) return -2;
    const auto& stack = tx.vin[0].scriptWitness.stack;
    if (stack.size() != 1 || stack[0].size() != 32) return -2;
    // witness merkle root over the wtxids.
    std::vector<uint256> h(n);
    for (uint32_t i = 0; i < n; i++) std::memcpy(h[i].begin(), wtxids + 32 * i, 32);
    uint256 wroot = ComputeMerkleRoot(std::move(h), nullptr);
    // expected commitment = SHA256d( wroot || reserved ).
    unsigned char h1[32], h2[32];
    CSHA256 s1;
    s1.Write(reinterpret_cast<const unsigned char*>(wroot.begin()), 32);
    s1.Write(stack[0].data(), 32);
    s1.Finalize(h1);
    CSHA256().Write(h1, 32).Finalize(h2);
    const CScript& cs = tx.vout[found].scriptPubKey;
    return std::memcmp(&cs[6], h2, 32) == 0 ? 1 : -3;
}

// BIP34: from height 227931 the coinbase scriptSig must begin with a push of the block height.
// Compared against Core's own `CScript() << height` serialization (minimal push). 1 valid.
// Defined further down (it builds CChainParams once); declared here so the BIP34 gate can read the
// buried height out of Core rather than repeating it as a literal.
static const Consensus::Params& net_params();

extern "C" int check_bip34(const uint8_t* cb, unsigned cb_len, uint32_t height) {
    // Read from Core's own compiled Consensus::Params rather than typed here — see core_bip34_height.
    if (height < (uint32_t)net_params().BIP34Height) return 1;
    MiniReader r{reinterpret_cast<const std::byte*>(cb), reinterpret_cast<const std::byte*>(cb) + cb_len};
    CMutableTransaction mtx;
    r >> TX_WITH_WITNESS(mtx);
    CScript expect = CScript() << (int64_t)height;
    if (mtx.vin.empty()) return -50; // empty-vin "coinbase": rejected elsewhere; don't read vin[0] out of bounds
    const CScript& ss = mtx.vin[0].scriptSig;
    if (ss.size() < expect.size()) return -50;
    if (!std::equal(expect.begin(), expect.end(), ss.begin())) return -51;
    return 1;
}

// Merkle root over the block's txids (internal byte order), via real Core ComputeMerkleRoot.
extern "C" void merkle_root(const uint8_t* txids, uint32_t n, uint8_t* out_root, uint8_t* out_mutated) {
    std::vector<uint256> hashes(n);
    for (uint32_t i = 0; i < n; i++) {
        std::memcpy(hashes[i].begin(), txids + 32 * i, 32);
    }
    bool mutated = false;
    uint256 r = ComputeMerkleRoot(std::move(hashes), &mutated); // mutated = CVE-2012-2459 malleability
    std::memcpy(out_root, r.begin(), 32);
    *out_mutated = mutated ? 1 : 0;
}

// Sum of a coinbase tx's output values (for the subsidy bound).
extern "C" int64_t coinbase_value(const uint8_t* tx_bytes, unsigned tx_len) {
    MiniReader r{reinterpret_cast<const std::byte*>(tx_bytes),
                 reinterpret_cast<const std::byte*>(tx_bytes) + tx_len};
#ifdef HAZYNC_TX_ONCE
    const CTransaction& mtx = cached_tx(tx_bytes, tx_len);
#else
    CMutableTransaction mtx;
    r >> TX_WITH_WITNESS(mtx);
#endif
    // Detect the overflow instead of risking it (audit #5, N-2). Signed overflow is UB in C++, and
    // while Core's CheckTransaction independently rejects any tx whose output total leaves MoneyRange —
    // so no overflowed value has ever reached a decision — "unreachable" there is a property of another
    // function running first, not of this one.
    //
    // NOT __int128: the guest is a 32-BIT riscv target (rv32im) and GCC does not provide __int128
    // there. The first attempt at this fix used it and died with "expected primary-expression before
    // '__int128'" — inside the container, after the whole dependency tree had built, which is a slow
    // way to learn that host intuitions about integer widths do not survive the target change.
    //
    // __builtin_add_overflow is exact on any width, has no UB, and says what it means.
    int64_t s = 0;
    for (const auto& o : mtx.vout) {
        const int64_t v = static_cast<int64_t>(o.nValue);
        // Saturate on overflow, in the direction it overflowed: |s| <= INT64_MAX going in, so the sign
        // of the addend is the direction. A total outside int64 is nonsense the caller must reject, and
        // both saturations are how it reads it — validate_block requires coinbase_val >= 0 AND
        // coinbase_val <= subsidy + total_fee, so INT64_MIN fails the first and INT64_MAX the second.
        if (__builtin_add_overflow(s, v, &s)) {
            return v < 0 ? INT64_MIN : INT64_MAX;
        }
    }
    return s;
}

// Real Core CTransaction::IsCoinBase() on raw bytes: 1 iff exactly one input with a null prevout.
// (#4) Used so validate_block can assert the block's declared coinbase really is structurally a
// coinbase before trusting it for the subsidy/BIP34/witness-commitment checks.
extern "C" int is_coinbase_tx(const uint8_t* tx_bytes, unsigned tx_len) {
    MiniReader r{reinterpret_cast<const std::byte*>(tx_bytes),
                 reinterpret_cast<const std::byte*>(tx_bytes) + tx_len};
#ifdef HAZYNC_TX_ONCE
    const CTransaction& tx = cached_tx(tx_bytes, tx_len);
#else
    CMutableTransaction mtx;
    r >> TX_WITH_WITNESS(mtx);
    CTransaction tx{mtx};
#endif
    return tx.IsCoinBase() ? 1 : 0;
}

// Number of inputs (vin) of a transaction from its raw bytes — used to require exactly one
// accumulator-authenticated BlockInput per real input, so the host cannot pad the fee/sigop prevouts
// blob with phantom coins or omit an input.
extern "C" uint32_t tx_vin_count(const uint8_t* tx_bytes, unsigned tx_len) {
    MiniReader r{reinterpret_cast<const std::byte*>(tx_bytes),
                 reinterpret_cast<const std::byte*>(tx_bytes) + tx_len};
#ifdef HAZYNC_TX_ONCE
    const CTransaction& mtx = cached_tx(tx_bytes, tx_len);
#else
    CMutableTransaction mtx;
    r >> TX_WITH_WITNESS(mtx);
#endif
    return (uint32_t)mtx.vin.size();
}

// The txid an input spends (prevout.hash), in internal byte order — hazync#54.
//
// The guest needs this to run the BIP30 transition itself rather than being told which coinbases a
// block spends. `coin_is_coinbase` is already leaf-committed and so cannot be lied about; this
// supplies the other half, the identity of the coinbase being spent, read out of the SAME
// Core-deserialised transaction the script verification runs against. Taking it from the witness
// instead would let a prover name a coinbase the block never touched and decrement it to zero,
// manufacturing a free slot for a later duplicate — which is the whole attack the SMT exists to stop.
//
// Returns 0 and writes nothing if `input_idx` is out of range; the caller treats that as invalid.
extern "C" int tx_input_prevout_txid(const uint8_t* tx_bytes, unsigned tx_len,
                                     uint32_t input_idx, uint8_t* out_txid) {
    MiniReader r{reinterpret_cast<const std::byte*>(tx_bytes),
                 reinterpret_cast<const std::byte*>(tx_bytes) + tx_len};
#ifdef HAZYNC_TX_ONCE
    const CTransaction& mtx = cached_tx(tx_bytes, tx_len);
#else
    CMutableTransaction mtx;
    r >> TX_WITH_WITNESS(mtx);
#endif
    if (input_idx >= mtx.vin.size()) return 0;
    const uint256 h = mtx.vin[input_idx].prevout.hash;
    std::memcpy(out_txid, h.begin(), 32);
    return 1;
}

// Per-tx weight + legacy sigop cost (real Core: GetSerializeSize + CScript::GetSigOpCount).
// weight = base_size*(WITNESS_SCALE_FACTOR-1) + total_size; sigop cost = legacy count * WITNESS_SCALE_FACTOR.
extern "C" void tx_wu_sigops(const uint8_t* tx_bytes, unsigned tx_len, int64_t* out_weight, int64_t* out_sigops) {
    MiniReader r{reinterpret_cast<const std::byte*>(tx_bytes),
                 reinterpret_cast<const std::byte*>(tx_bytes) + tx_len};
#ifdef HAZYNC_TX_ONCE
    const CTransaction& tx = cached_tx(tx_bytes, tx_len);
#else
    CMutableTransaction mtx;
    r >> TX_WITH_WITNESS(mtx);
    CTransaction tx{mtx};
#endif
    int64_t base = (int64_t)::GetSerializeSize(TX_NO_WITNESS(tx));
    int64_t total = (int64_t)::GetSerializeSize(TX_WITH_WITNESS(tx));
    *out_weight = base * (WITNESS_SCALE_FACTOR - 1) + total;
    int64_t sigops = 0;
    for (const auto& in : tx.vin) sigops += in.scriptSig.GetSigOpCount(false);
    for (const auto& o : tx.vout) sigops += o.scriptPubKey.GetSigOpCount(false);
    *out_sigops = sigops * WITNESS_SCALE_FACTOR; // legacy sigop cost
}

// Full sigop cost for one tx (real Core GetTransactionSigOpCost logic): legacy*4, plus — when the
// deployment is active in `flags` — P2SH sigops and witness sigops, using the spent coins.
extern "C" int64_t tx_full_sigops(const uint8_t* tx_bytes, unsigned tx_len,
                                  const uint8_t* prevouts, unsigned prevouts_len, unsigned flags) {
    MiniReader r{reinterpret_cast<const std::byte*>(tx_bytes),
                 reinterpret_cast<const std::byte*>(tx_bytes) + tx_len};
#ifdef HAZYNC_TX_ONCE
    const CTransaction& tx = cached_tx(tx_bytes, tx_len);
#else
    CMutableTransaction mtx;
    r >> TX_WITH_WITNESS(mtx);
    CTransaction tx{mtx};
#endif
    int64_t legacy = 0;
    for (const auto& in : tx.vin) legacy += in.scriptSig.GetSigOpCount(false);
    for (const auto& o : tx.vout) legacy += o.scriptPubKey.GetSigOpCount(false);
    int64_t cost = legacy * WITNESS_SCALE_FACTOR;
    if (tx.IsCoinBase()) return cost;
    // A non-coinbase tx with no spent coins is malformed: fail CLOSED with the N3 poison cost below, rather
    // than return the legacy-only cost and rely on another function trapping on the same buffer (audit 6).
    if (prevouts_len == 0) return 1LL << 40;

    #ifdef HAZYNC_AGG_LITE
    const std::vector<CTxOut>& spent = cached_spent(prevouts, prevouts_len);
#else
    MiniReader pr{reinterpret_cast<const std::byte*>(prevouts),
                  reinterpret_cast<const std::byte*>(prevouts) + prevouts_len};
    std::vector<CTxOut> spent;
    pr >> spent;
#endif
    // N3: a non-coinbase tx with fewer spent coins than inputs is malformed. Fail CLOSED with a poison
    // sigop cost (>> MAX_BLOCK_SIGOPS_COST, but small enough that summing across a block can't overflow
    // i64) so sigops_ok becomes false — instead of silently returning the legacy-only cost and leaning on
    // verify_input's independent -60 rejection. (Coinbase and prevouts_len==0 returned above.)
    if (spent.size() < tx.vin.size()) return 1LL << 40;
    for (size_t i = 0; i < tx.vin.size(); i++) {
        const CScript& spk = spent[i].scriptPubKey;
        // Match Core's GetP2SHSigOpCount: the redeemScript sigops are added ONLY for P2SH prevouts.
        // Without the IsPayToScriptHash() guard, spk.GetSigOpCount(scriptSig) falls through to
        // GetSigOpCount(true) for a non-P2SH prevout — the scriptPubKey's own sigops, which Core never
        // folds into the block total — over-counting every legacy input and rejecting valid blocks.
        if ((flags & SCRIPT_VERIFY_P2SH) && spk.IsPayToScriptHash()) {
            cost += spk.GetSigOpCount(tx.vin[i].scriptSig) * WITNESS_SCALE_FACTOR; // P2SH redeemScript
        }
        cost += CountWitnessSigOps(tx.vin[i].scriptSig, spk, &tx.vin[i].scriptWitness, flags);
    }
    return cost;
}

// kernel/cs_main.h declares `extern RecursiveMutex cs_main;` (pulled in via chain.h). The guest is
// single-threaded and never locks it (coreshim/sync.h makes LOCK/AssertLockHeld no-ops), but Core's
// ODR wants exactly one definition — supply it here. It is never read or written.
RecursiveMutex cs_main;

// chain.cpp's CBlockIndex::ToString / CBlockFileInfo::ToString reference this ISO-8601 log formatter
// (from util/time.cpp, which we do not compile — it is diagnostic output, not consensus). The guest
// never calls ToString; provide a trivial definition so the link resolves. Non-consensus glue only.
std::string FormatISO8601Date(int64_t) { return std::string(); }

// The authoritative mainnet consensus parameters, sourced from Bitcoin Core's OWN chainparams.cpp
// (compiled into the guest). CChainParams::Main() builds the real CMainParams — powLimit,
// nPowTargetTimespan/Spacing, the buried soft-fork heights, the halving interval — and asserts the
// genesis hash. Constructed once (function-static) and reused; every consensus constant below comes
// from here rather than a hand-typed literal, so there is nothing to mis-transcribe.
//
// libzync HAZYNC_SIGNET: the same, for default signet -- CChainParams::SigNet with no options builds
// Core's CSigNetParams with its built-in challenge (and asserts that genesis hash too).
static const Consensus::Params& net_params() {
#if defined(HAZYNC_REGTEST)
    // BIP34 at 110, not 1, so the rig can stage a real repeat. bitcoind runs with -testactivationheight=bip34@110.
    static const std::unique_ptr<const CChainParams> params = [] {
        CChainParams::RegTestOptions o{};
        o.activation_heights[Consensus::DEPLOYMENT_HEIGHTINCB] = 110;
        return CChainParams::RegTest(o);
    }();
#elif defined(HAZYNC_SIGNET)
    static const std::unique_ptr<const CChainParams> params = CChainParams::SigNet(CChainParams::SigNetOptions{});
#else
    static const std::unique_ptr<const CChainParams> params = CChainParams::Main();
#endif
    return params->GetConsensus();
}

// libzync/src/net.rs pins (assert_core_constants): powLimit as compact bits and the genesis hash.
extern "C" uint32_t core_pow_limit_bits() { return UintToArith256(net_params().powLimit).GetCompact(); }
extern "C" void core_genesis_hash(uint8_t* out) { std::memcpy(out, net_params().hashGenesisBlock.begin(), 32); }
// The proof's profile word (ChainState.profile) reads "scripts skipped" from HERE, the translation unit
// whose verify_inputs_batch_once actually skips them, so the label cannot disagree with what was checked.
extern "C" uint32_t hz_no_scripts() {
#ifdef HAZYNC_NO_SCRIPTS
    return 1;
#else
    return 0;
#endif
}

#ifdef HAZYNC_SIGNET
// BIP325 through Core's own, unmodified CheckSignetBlockSolution (signet.cpp is compiled in).
//
// It reads, of the block: the header, vtx[0] in full (the commitment it strips the solution from) and
// GetHash() of every other transaction (the modified merkle root). The libzync aggregate never holds
// those transactions -- only their txids, which the block's merkle check has just bound to the header.
// So vtx[1..] are empty placeholders whose lazily computed txid is SEEDED with the bound value
// (HAZYNC_RAW_TXID's HzSetHashes): GetHash() returns exactly what the real transaction's would.
extern "C" int hz_check_signet(const uint8_t* header, const uint8_t* cb, uint32_t cb_len,
                               const uint8_t* txids, uint32_t n_txids) {
    // CheckSignetBlockSolution runs the challenge script on a synthetic spend, through the legacy sighash cache
    // (review 11-14, round 2): a new transaction, like every other entry point that runs scripts.
    hz_new_script_tx();
    CBlock block;
    {
        MiniReader r{reinterpret_cast<const std::byte*>(header), reinterpret_cast<const std::byte*>(header) + 80};
        r >> static_cast<CBlockHeader&>(block);
    }
    {
        MiniReader r{reinterpret_cast<const std::byte*>(cb), reinterpret_cast<const std::byte*>(cb) + cb_len};
        CMutableTransaction mcb;
        r >> TX_WITH_WITNESS(mcb);
        block.vtx.push_back(MakeTransactionRef(std::move(mcb)));
    }
    for (uint32_t i = 0; i < n_txids; i++) {
        uint256 t;
        std::memcpy(t.begin(), txids + 32 * i, 32);
        CTransactionRef p = MakeTransactionRef(CMutableTransaction{});
        p->HzSetHashes(t, t);
        block.vtx.push_back(std::move(p));
    }
    return CheckSignetBlockSolution(block, net_params()) ? 1 : 0;
}
#endif

// Difficulty retarget: the expected nBits for the block after `prev_bits`, given the epoch's first
// block time and the last block's time. This drives Bitcoin Core's REAL, unmodified
// CalculateNextWorkRequired (compiled from src/pow.cpp), fed the real mainnet Consensus::Params from
// Core's own chainparams.cpp — the retarget math AND its parameters are Core's own, not a transcription.
extern "C" uint32_t calc_next_bits(uint32_t prev_bits, int64_t first_time, int64_t last_time) {
    CBlockIndex pindexLast;
    pindexLast.nBits   = prev_bits;
    pindexLast.nTime   = (uint32_t)last_time;
    pindexLast.nHeight = 0;  // unused on the mainnet retarget path (only the BIP94/min-difficulty
                             // branches read it, and both are disabled for mainnet params)
    return CalculateNextWorkRequired(&pindexLast, first_time, net_params());
}

// Cumulative chainwork: cum += GetBlockProof(nBits) (real Core formula, chain.cpp), 256-bit.
// `cum` is an opaque 32-byte accumulator (uint256 internal order).
extern "C" void add_work(uint8_t* cum, uint32_t nBits) {
    uint256 u;
    std::memcpy(u.begin(), cum, 32);
    arith_uint256 c = UintToArith256(u);
    bool neg, over;
    arith_uint256 t;
    t.SetCompact(nBits, &neg, &over);
    arith_uint256 work = (neg || over || t == 0) ? arith_uint256(0) : ((~t / (t + 1)) + 1);
    c += work;
    uint256 r = ArithToUint256(c);
    std::memcpy(cum, r.begin(), 32);
}

// Block subsidy — Core's GetBlockSubsidy formula (the 6-line body lives in validation.cpp, which is
// un-carvable; this is that body verbatim). The one consensus constant, the halving interval, is read
// from Core's chainparams (net_params().nSubsidyHalvingInterval) rather than hard-typed.
#ifdef HAZYNC_AGG_LITE
// Core's own functions, lifted from validation.cpp by build.rs (core_block_rules.cpp).
int64_t hz_block_subsidy(int height);
uint32_t hz_block_flags(int height, const uint8_t* block_hash);
bool hz_header_rules(const uint8_t* header, int height, uint32_t prev_bits, int64_t prev_time, int64_t prev_mtp, int64_t period_first_time);
bool hz_block_rules(const uint8_t* header, const CMutableTransaction& coinbase, const uint8_t* wtxids, uint32_t n,
                    bool other_has_witness, int height, int64_t prev_mtp, int64_t weight);
const Consensus::Params& hz_net_params() { return net_params(); }
extern "C" uint32_t hz_block_flags_c(uint32_t height, const uint8_t* block_hash) { return hz_block_flags(static_cast<int>(height), block_hash); }
extern std::string hz_last_reject;
extern "C" unsigned hz_reject_reason(char* out, unsigned cap) {
    unsigned n = hz_last_reject.size() < cap ? hz_last_reject.size() : cap;
    std::memcpy(out, hz_last_reject.data(), n);
    return n;
}
extern "C" int hz_header_rules_c(const uint8_t* header, uint32_t height, uint32_t prev_bits, uint32_t prev_time,
                                 uint32_t prev_mtp, uint32_t period_first_time) {
    return hz_header_rules(header, static_cast<int>(height), prev_bits, prev_time, prev_mtp, period_first_time) ? 1 : 0;
}
extern "C" int hz_block_rules_c(const uint8_t* header, const uint8_t* cb, unsigned cb_len, const uint8_t* wtxids, uint32_t n,
                                uint32_t other_has_witness, uint32_t height, uint32_t prev_mtp, int64_t weight) {
    MiniReader r{reinterpret_cast<const std::byte*>(cb), reinterpret_cast<const std::byte*>(cb) + cb_len};
    CMutableTransaction mtx;
    r >> TX_WITH_WITNESS(mtx);
    return hz_block_rules(header, mtx, wtxids, n, other_has_witness != 0, static_cast<int>(height), prev_mtp, weight) ? 1 : 0;
}
// Core's own CBlockIndex::GetMedianTimePast, on a chain of real index entries. `times` runs oldest first.
extern "C" uint32_t hz_median_time_past(const uint32_t* times, uint32_t n) {
    if (n == 0) return 0;
    std::vector<CBlockIndex> v(n);
    for (uint32_t i = 0; i < n; i++) {
        v[i].nTime = times[i];
        v[i].pprev = i ? &v[i - 1] : nullptr;
    }
    return static_cast<uint32_t>(v[n - 1].GetMedianTimePast());
}
#endif
#ifdef HAZYNC_AGG_LITE
// The height a coinbase's scriptSig indicates: the Y for which `CScript() << Y` is its prefix, BIP34's own test
// (validation.cpp, bad-cb-height). 0 if it indicates none, 0xFFFFFFFF for a value no block height can be.
extern "C" uint32_t hz_indicated_height(const uint8_t* cb, unsigned cb_len) {
    MiniReader r{reinterpret_cast<const std::byte*>(cb), reinterpret_cast<const std::byte*>(cb) + cb_len};
    CMutableTransaction mtx;
    r >> TX_WITH_WITNESS(mtx);
    if (mtx.vin.empty() || mtx.vin[0].scriptSig.empty()) return 0;
    const CScript& ss = mtx.vin[0].scriptSig;
    int64_t v = 0;
    const unsigned op = ss[0];
    if (op >= 0x51 && op <= 0x60) v = op - 0x50;
    else if (op >= 1 && op <= 5 && ss.size() > op) { for (unsigned i = op; i >= 1; i--) v = (v << 8) | ss[i]; }
    else return 0;
    const CScript expect = CScript() << v;
    if (ss.size() < expect.size() || !std::equal(expect.begin(), expect.end(), ss.begin())) return 0;
    return v > 0x7fffffff ? 0xFFFFFFFFu : static_cast<uint32_t>(v);
}
#endif
extern "C" int64_t block_subsidy(uint32_t height) {
#ifdef HAZYNC_AGG_LITE
    return hz_block_subsidy(static_cast<int>(height));
#endif
    int halvings = height / net_params().nSubsidyHalvingInterval;
    if (halvings >= 64) return 0;
    int64_t subsidy = 50LL * 100000000LL; // 50 * COIN
    subsidy >>= halvings;
    return subsidy;
}

// Consensus constants sourced from Core's own compiled source, exposed to the Rust guest so it can pin
// every hard-coded literal to Core's value at runtime (a mismatch aborts the proof). Heights + retarget
// interval come from chainparams (net_params()); the weight/sigop limits from consensus/consensus.h;
// the SCRIPT_VERIFY_* bit positions from script/interpreter.h — so nothing consensus-relevant is a
// magic number we could have typed wrong.
extern "C" uint32_t core_bip66_height()            { return (uint32_t)net_params().BIP66Height; }
extern "C" uint32_t core_bip65_height()            { return (uint32_t)net_params().BIP65Height; }
extern "C" uint32_t core_csv_height()              { return (uint32_t)net_params().CSVHeight; }
extern "C" uint32_t core_segwit_height()           { return (uint32_t)net_params().SegwitHeight; }
// BIP34Height was the ONE buried height still hand-typed (audit #3 phase-2 sweep). Its four siblings
// were already read from Core; this one was a literal in two places, so the claim that nothing
// consensus-relevant is a hand-typed magic number did not hold for it.
extern "C" uint32_t core_bip34_height()            { return (uint32_t)net_params().BIP34Height; }
extern "C" uint32_t core_retarget_interval()       { return (uint32_t)net_params().DifficultyAdjustmentInterval(); }
extern "C" uint32_t core_subsidy_halving_interval(){ return (uint32_t)net_params().nSubsidyHalvingInterval; }
extern "C" int64_t  core_max_block_weight()        { return (int64_t)MAX_BLOCK_WEIGHT; }
extern "C" int64_t  core_max_block_sigops_cost()   { return (int64_t)MAX_BLOCK_SIGOPS_COST; }
extern "C" int64_t  core_witness_scale_factor()    { return (int64_t)WITNESS_SCALE_FACTOR; }
extern "C" uint32_t core_flag_p2sh()               { return (uint32_t)SCRIPT_VERIFY_P2SH; }
extern "C" uint32_t core_flag_dersig()             { return (uint32_t)SCRIPT_VERIFY_DERSIG; }
extern "C" uint32_t core_flag_nulldummy()          { return (uint32_t)SCRIPT_VERIFY_NULLDUMMY; }
extern "C" uint32_t core_flag_cltv()               { return (uint32_t)SCRIPT_VERIFY_CHECKLOCKTIMEVERIFY; }
extern "C" uint32_t core_flag_csv()                { return (uint32_t)SCRIPT_VERIFY_CHECKSEQUENCEVERIFY; }
extern "C" uint32_t core_flag_witness()            { return (uint32_t)SCRIPT_VERIFY_WITNESS; }
extern "C" uint32_t core_flag_taproot()            { return (uint32_t)SCRIPT_VERIFY_TAPROOT; }

// #135: verify SEVERAL of one transaction's inputs in a single call, so the transaction is
// deserialised once and PrecomputedTransactionData::Init runs once — which is what BIP143's
// precomputation is FOR. Calling verify_input per input repeated both for every input of the
// transaction: measured at 16.6M (deserialise) + 6.5M (Init) cycles on a 42-input chunk of block
// 741000, against 83.6M of actual VerifyScript.
//
// `out_results[k]` receives exactly what verify_input would have returned for `input_idx[k]`. The
// return value covers only the structural check that applies to the whole transaction.
extern "C" int verify_inputs_batch(const uint8_t* tx_bytes, unsigned tx_len,
                                   const uint8_t* prevouts, unsigned prevouts_len,
                                   unsigned flags, unsigned n,
                                   const uint32_t* input_idx,
                                   const uint32_t* coin_height,
                                   const uint32_t* coin_is_coinbase,
                                   const uint32_t* coin_mtp,
                                   int32_t* out_results,
                                   uint8_t* out_leaves /* 32*n bytes, may be null */) {
    MiniReader r{reinterpret_cast<const std::byte*>(tx_bytes),
                 reinterpret_cast<const std::byte*>(tx_bytes) + tx_len};
    CMutableTransaction mtx;
    r >> TX_WITH_WITNESS(mtx);
    CTransaction tx{mtx};
    hz_new_script_tx(); // a new transaction: the legacy sighash cache starts over

    MiniReader pr{reinterpret_cast<const std::byte*>(prevouts),
                  reinterpret_cast<const std::byte*>(prevouts) + prevouts_len};
    std::vector<CTxOut> spent;
    pr >> spent;
    if (spent.size() != tx.vin.size()) return -60; // SEC-3: prevouts must match inputs

    // Once per transaction, not once per input.
    PrecomputedTransactionData txdata;
    txdata.Init(tx, std::vector<CTxOut>(spent), true);

    for (unsigned k = 0; k < n; k++) {
        const unsigned i = input_idx[k];
        if (i >= spent.size()) { out_results[k] = -60; continue; } // SEC-3, per input as before
        if (out_leaves) coin_leaf(tx, spent, i, coin_height[k], coin_is_coinbase[k], coin_mtp[k],
                                  out_leaves + 32 * k);
        const CTxIn& in = tx.vin[i];
        TransactionSignatureChecker checker(&tx, i, spent[i].nValue, txdata, MissingDataBehavior::FAIL);
        ScriptError err = SCRIPT_ERR_OK;
        bool ok = VerifyScript(in.scriptSig, spent[i].scriptPubKey, &in.scriptWitness, flags,
                               checker, &err);
        out_results[k] = ok ? 1 : -(int)err - 1;
    }
    return 1;
}

#ifdef HAZYNC_TX_ONCE
// libzync EXPERIMENT: verify_inputs_batch + tx_seqs_batch + tx_wtxid_info from ONE deserialise and
// ONE CTransaction. The chunk used to call all three per transaction, so every transaction was
// deserialised three times and its txid and wtxid hashed twice. Outputs are filled BEFORE the -60
// early return so they are defined on every path, exactly as the three separate calls defined them.
extern "C" int verify_inputs_batch_once(const uint8_t* tx_bytes, unsigned tx_len,
                                        const uint8_t* prevouts, unsigned prevouts_len,
                                        unsigned flags, unsigned n,
                                        const uint32_t* input_idx,
                                        const uint32_t* coin_height,
                                        const uint32_t* coin_is_coinbase,
                                        const uint32_t* coin_mtp,
                                        int32_t* out_results,
                                        uint8_t* out_leaves,
                                        uint32_t* out_seqs, int32_t* out_version,
                                        uint8_t* out_wtxid, uint32_t* out_has_witness,
                                        const uint8_t* spent_scripts_hash) {
    hz_new_script_tx(); // a new transaction: the legacy sighash cache starts over
#ifdef HAZYNC_AGG_LITE
    // agg-lite: the chunk then calls tx_out_leaves / check_tx / tx_full_sigops / ... on the same
    // bytes, and each of those goes through cached_tx. Parse into the cache once, here.
    const CTransaction& tx = cached_tx(tx_bytes, tx_len);
#else
    MiniReader r{reinterpret_cast<const std::byte*>(tx_bytes),
                 reinterpret_cast<const std::byte*>(tx_bytes) + tx_len};
    CMutableTransaction mtx;
    r >> TX_WITH_WITNESS(mtx);
    CTransaction tx{mtx};
#endif

    // tx_wtxid_info's outputs.
    const uint256 w = tx.GetWitnessHash();
    std::memcpy(out_wtxid, w.begin(), 32);
    *out_has_witness = tx.HasWitness() ? 1u : 0u;
    // tx_seqs_batch's outputs.
    *out_version = tx.version;
    for (unsigned k = 0; k < n; k++) {
        const unsigned i = input_idx[k];
        out_seqs[k] = (i < tx.vin.size()) ? tx.vin[i].nSequence : 0xFFFFFFFFu;
    }

    #ifdef HAZYNC_AGG_LITE
    const std::vector<CTxOut>& spent = cached_spent(prevouts, prevouts_len);
#else
    MiniReader pr{reinterpret_cast<const std::byte*>(prevouts),
                  reinterpret_cast<const std::byte*>(prevouts) + prevouts_len};
    std::vector<CTxOut> spent;
    pr >> spent;
#endif
    if (spent.size() != tx.vin.size()) return -60;

#ifdef HAZYNC_NO_SCRIPTS
    // libzync "sweep 1" COST MEASUREMENT ONLY: everything but scripts and signatures (parse, wtxid,
    // coin leaves for the SwiftSync total). Every input is reported valid. Never a real build.
    for (unsigned k = 0; k < n; k++) {
        const unsigned i = input_idx[k];
        if (i >= spent.size()) { out_results[k] = -60; continue; }
        if (out_leaves) coin_leaf(tx, spent, i, coin_height[k], coin_is_coinbase[k], coin_mtp[k],
                                  out_leaves + 32 * k);
        out_results[k] = 1;
    }
    return 1;
#endif
    PrecomputedTransactionData txdata;
#ifdef HAZYNC_TXDATA_LAZY
    // Core's own validation calls Init with force=false: compute the BIP143 / BIP341 precomputed
    // hashes only if some input actually spends a witness program. force=true computed both for
    // every transaction, legacy ones included.
    txdata.Init(tx, std::vector<CTxOut>(spent), false);
#else
    txdata.Init(tx, std::vector<CTxOut>(spent), true);
#endif
    // hazync#816: a run of a SPLIT transaction holds only its own inputs' scriptPubKeys (the others are empty; every
    // amount is there), so the one value of the precomputation that reads other inputs' scripts, BIP341's
    // sha_scriptpubkeys, is the chained digest the run was given (libzync/src/spk_chain.rs), which the chunk binds:
    // the runs commit it, the aggregate requires them equal, and the run owning the last input recomputes it from the
    // chain. sha_amounts needs no override: every amount is present. Init(force=false) above also reads every input's
    // script to classify it (an empty one with a witness counts as v0: it only adds BIP143 hashes no check here reads;
    // no verdict changes); SignatureHashSchnorr reads m_spent_outputs[in_pos] only (always this run's). null: Core's.
    if (spent_scripts_hash) std::memcpy(txdata.m_spent_scripts_single_hash.begin(), spent_scripts_hash, 32);

    for (unsigned k = 0; k < n; k++) {
        const unsigned i = input_idx[k];
        if (i >= spent.size()) { out_results[k] = -60; continue; }
        if (out_leaves) coin_leaf(tx, spent, i, coin_height[k], coin_is_coinbase[k], coin_mtp[k],
                                  out_leaves + 32 * k);
        const CTxIn& in = tx.vin[i];
        TransactionSignatureChecker checker(&tx, i, spent[i].nValue, txdata, MissingDataBehavior::FAIL);
        ScriptError err = SCRIPT_ERR_OK;
        bool ok = VerifyScript(in.scriptSig, spent[i].scriptPubKey, &in.scriptWitness, flags,
                               checker, &err);
        out_results[k] = ok ? 1 : -(int)err - 1;
    }
    return 1;
}
#endif

extern "C" int verify_input(const uint8_t* tx_bytes, unsigned tx_len,
                            unsigned input_idx,
                            const uint8_t* prevouts, unsigned prevouts_len,
                            unsigned flags,
                            uint32_t coin_height, uint32_t coin_is_coinbase, uint32_t coin_mtp,
                            uint8_t* out_leaf /* 32 bytes */) {
    MiniReader r{reinterpret_cast<const std::byte*>(tx_bytes),
                 reinterpret_cast<const std::byte*>(tx_bytes) + tx_len};
    CMutableTransaction mtx;
    r >> TX_WITH_WITNESS(mtx);
    CTransaction tx{mtx};
    hz_new_script_tx(); // a new transaction: the legacy sighash cache starts over

    // Spent outputs (Core vector<CTxOut> serialization): value(8) + scriptPubKey per input.
    MiniReader pr{reinterpret_cast<const std::byte*>(prevouts),
                  reinterpret_cast<const std::byte*>(prevouts) + prevouts_len};
    std::vector<CTxOut> spent;
    pr >> spent;
    if (input_idx >= spent.size() || spent.size() != tx.vin.size()) return -60; // SEC-3: prevouts must match inputs

    // Canonical leaf of the coin being spent (binds VerifyScript's coin + its height/coinbase flag).
    if (out_leaf) coin_leaf(tx, spent, input_idx, coin_height, coin_is_coinbase, coin_mtp, out_leaf);

    // Precompute BIP143/BIP341 hashes with the spent outputs (needed for segwit + taproot).
    PrecomputedTransactionData txdata;
    txdata.Init(tx, std::vector<CTxOut>(spent), true);


    const CTxIn& in = tx.vin[input_idx];
    TransactionSignatureChecker checker(&tx, input_idx, spent[input_idx].nValue, txdata,
                                        MissingDataBehavior::FAIL);
    ScriptError err = SCRIPT_ERR_OK;
    bool ok = VerifyScript(in.scriptSig, spent[input_idx].scriptPubKey, &in.scriptWitness, flags,
                           checker, &err);
    return ok ? 1 : -(int)err - 1; // negative encodes the ScriptError code
}

// Mode 10 (self-test on Core's own vectors, tx_valid / tx_invalid): CheckTransaction, then VerifyScript on every input
// with `flags`, as Core's transaction_tests CheckTxScripts. Returns 1 (valid), -1000 (CheckTransaction refused), or the
// first failing input's code as verify_input's (-(ScriptError) - 1).
extern "C" int hz_test_tx(const uint8_t* tx_bytes, unsigned tx_len,
                          const uint8_t* prevouts, unsigned prevouts_len, unsigned flags) {
    MiniReader r{reinterpret_cast<const std::byte*>(tx_bytes),
                 reinterpret_cast<const std::byte*>(tx_bytes) + tx_len};
    CMutableTransaction mtx;
    r >> TX_WITH_WITNESS(mtx);
    CTransaction tx{mtx};
    hz_new_script_tx(); // a new transaction: the legacy sighash cache starts over
    MiniReader pr{reinterpret_cast<const std::byte*>(prevouts),
                  reinterpret_cast<const std::byte*>(prevouts) + prevouts_len};
    std::vector<CTxOut> spent;
    pr >> spent;
    TxValidationState st;
    if (!CheckTransaction(tx, st) || st.IsInvalid()) return -1000;
    if (spent.size() != tx.vin.size()) return -60;
    PrecomputedTransactionData txdata;
    txdata.Init(tx, std::vector<CTxOut>(spent), true);
    for (unsigned i = 0; i < tx.vin.size(); i++) {
        TransactionSignatureChecker checker(&tx, i, spent[i].nValue, txdata, MissingDataBehavior::FAIL);
        ScriptError err = SCRIPT_ERR_OK;
        if (!VerifyScript(tx.vin[i].scriptSig, spent[i].scriptPubKey, &tx.vin[i].scriptWitness, flags, checker, &err))
            return -(int)err - 1;
    }
    return 1;
}

#ifdef HAZYNC_C_HEAP_RECYCLE
// hazync#794: the legacy sighash cache (patches/libzync/0101) is keyed by a transaction's vin / vout addresses, and the
// libzync C heap recycles freed blocks. Run at start-up (c_heap::startup_check) through Core's own SignatureHash:
//   -1  filling the cache did not set hz_lsh_key to the transaction's vin buffer
//   -2  destroying the transaction did not clear it
//   -3  the second transaction did not land on the first one's vin address (the test would prove nothing)
//   -4  the second transaction, in the SAME generation, got a sighash other than a fresh computation's
//   -5  the two sighashes are equal (the transactions do not differ where the cache would go stale)
// Returns 1 when every check passes, or when the cache is not built (no HAZYNC_LEGACY_SIGHASH: nothing keyed by address).
extern "C" const void* hz_lsh_key[2];
extern "C" int hz_lsh_selftest() {
#ifdef HAZYNC_LEGACY_SIGHASH
    const auto mk = [](unsigned char tag) {
        CMutableTransaction m;
        m.version = 1;
        m.vin.resize(2);
        for (unsigned i = 0; i < 2; i++) {
            uint256 h;
            h.begin()[0] = (unsigned char)(tag + i);
            m.vin[i].prevout = COutPoint(Txid::FromUint256(h), i);
        }
        m.vout.resize(1);
        m.vout[0].nValue = tag;
        m.vout[0].scriptPubKey = CScript() << OP_TRUE;
        return m;
    };
    const CScript code = CScript() << OP_TRUE;
    const void* addr = nullptr;
    uint256 first;
    {
        const CTransaction a{mk(1)};
        hz_new_script_tx();
        first = SignatureHash(code, a, 0, SIGHASH_ALL, 0, SigVersion::BASE);
        addr = a.vin.data();
        if (hz_lsh_key[0] != addr) return -1;
    }
    if (hz_lsh_key[0] != nullptr) return -2;
    const CTransaction b{mk(7)};
    if ((const void*)b.vin.data() != addr) return -3;
    const uint256 got = SignatureHash(code, b, 0, SIGHASH_ALL, 0, SigVersion::BASE);   // no new generation
    hz_new_script_tx();
    const uint256 want = SignatureHash(code, b, 0, SIGHASH_ALL, 0, SigVersion::BASE);  // refilled from scratch
    if (got != want) return -4;
    if (got == first) return -5;
    hz_new_script_tx();
#endif
    return 1;
}
#endif
