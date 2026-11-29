# What still needs outside eyes

> This page describes **Hazync v2** (the libzync engine), the images published since release v0.24.0 (the current ones in §1 below). The guide
> written for Hazync v1 (the CORE guest, its accumulator, field backend and ghostd adoption) is kept in
> [`history/EXTERNAL_REVIEW.md`](history/EXTERNAL_REVIEW.md).
>
> **27.11.2026, branch `engine/openvm`:** the prover moves to OpenVM v2.1.0 (engine/ENGINE.md). The check below is the
> engine one; §1's ids are the released RISC Zero images until the engine's are published at the Stage 4 freeze. New
> places worth outside eyes on the engine: the compat layer (`engine/platform`), the guest edits (`engine/guest`), the
> key pin (engine/VERIFIER.md), and the handover across OpenVM versions (engine/HANDOVER.md): engine/ROADMAP.md 4.2.

Everything in Hazync v2 has been reviewed. None of it has been reviewed by someone who could be wrong in a
different direction than we are. No test we write closes that gap, so this page says where an hour of an outsider's
time is worth most.

## What we already have, stated precisely

**Cold review rounds, not an audit.** Fresh reviewers were given the code, not the author's conclusions: rounds 1-8
on the earlier design, then seven more (E2 r1-r7) on the current one. Every round, its findings and its fix are in
[`libzync/LIBZYNC.md`](libzync/LIBZYNC.md) §5. They found real soundness bugs, among them a flag that switched coin
accounting off, a base-step value that skipped verifying the previous proof (a forgery), witness bytes unbound
across chunks and a signed BIP68 compare. **No commissioned professional audit has happened**
([`../SECURITY.md`](../SECURITY.md)).

**Tests that can fail**, each naming the image it ran on ([`libzync/LIBZYNC.md`](libzync/LIBZYNC.md) §5): a rig of
crafted blocks run through the guest and real Bitcoin Core 28.0 on regtest (96/96 agree on the frozen core); Core's
`script_tests`, `tx_valid` and `tx_invalid` with every flag variant (22,666 / 22,666 agree, on build c10e12); forged
signature hints (0 Core-invalid cases pass, c10e11); joins of 200 leaves byte-identical to the linear chain; independent
Python references for the coin log and the block forest.

The rule-by-rule comparison with Core is [`libzync/CONSENSUS_RULES.md`](libzync/CONSENSUS_RULES.md): 59 SAME,
3 STRICTER, 0 WEAKER, 0 NOT ENFORCED. The security claim is [`SOUNDNESS.md`](SOUNDNESS.md).

## Before reading anything, check something

A few minutes on any Linux x86-64 box: no GPU, no chain data. Build the verifier and run its test vectors, which
include the engine chain's proof of mainnet blocks 1..200 from genesis:

```sh
cargo build --release --manifest-path swiftsync-verify/Cargo.toml
python3 swiftsync-verify/vectors/run_vectors.py swiftsync-verify/target/release/swiftsync-verify   # 16/16
V=swiftsync-verify/vectors/mainnet_1_200_engine
swiftsync-verify/target/release/swiftsync-verify --network mainnet --image $(cat $V.image_id) --vk $V.vk --mempool $V.hze
```

No engine image is published yet, so the command names the image id and its key file; the verifier pins the key by
its SHA-256 and prints it. It should answer **DEMO** (exit 2): valid from genesis, below Core's minimum chainwork and
the checkpoint. `--mempool` makes one request to mempool.space to compare the tip hash with block 200; or pass
`--expect 200:<hash>@<your tip height>` from your own node (`getblockhash 200`, `getblockcount`; a bare `200:<hash>`
names the block but not your tip height, so the tip stays TIP UNCHECKED).

## The list, in the order worth spending on

### 1. Reproduce the image id: highest value, lowest cost

Every claim is about the program the image id names. Nobody outside this project has re-derived it.

```sh
docker build -t hazync-libzync-repro -f reproduce/libzync.Dockerfile .
docker run --rm hazync-libzync-repro      # prints the ids and ELF hashes
```

Compare with [`../reproduce/LIBZYNC_IDS`](../reproduce/LIBZYNC_IDS) (mainnet `46666b6f…`; signet
`01a80f17…`; headers zyncAPP `de54b94f…` since v0.27.0, `2db34e12…` up to v0.26.1) and with the ids built into the verifier (`IMAGES` in `swiftsync-verify/src/lib.rs`; a
unit test checks the two agree). The id depends on absolute build paths, so a laptop build differs by design: only
the container's output counts. Also worth a look: what the container pins (base image digest, `provision-vps.sh`,
`scripts/libzync-base.sh`, the patches) and what it does not.

### 2. The batch signature check

Not Core's code, on the path of every signature. libsecp parses and range-checks every key and signature; for a
hinted signature, the group equation R = u1·G + u2·Q is deferred to one Fiat-Shamir-weighted multi-scalar
multiplication per chunk.

- `prover/methods/guest/src/batch_ecdsa.rs`, `prover/methods/guest/src/bigint2_ecmult.rs`
- the libsecp hook it plugs into: `patches/libzync/0102-secp-libzync-batch-hooks.patch`
- the glue: `prover/methods/guest/verify_input.cpp`

The claim to test: a lying host can only make a valid signature fail, never make an invalid one pass. Open, and
named as such: the x = r + n case is infeasible for real r and effectively untested
([`libzync/ROADMAP.md`](libzync/ROADMAP.md) I1).

### 3. The coin log

Hazync's replacement for Core's coin database: an append-only forest of perfect Merkle trees in birth order, where a
spend flips the coin's leaf in place. A bug here reaches backwards: every proof built on a broken commitment is
worthless, and the repair is re-proving from genesis.

- `libzync/src/coinlog.rs`, `libzync/src/coinlog_forest.rs` (compiled into the guest by path)
- spec: [`libzync/COINLOG.md`](libzync/COINLOG.md); leaf bytes: [`libzync/UTREEXO_FORMAT.md`](libzync/UTREEXO_FORMAT.md) §2
- independent reference: `scripts/libzync/coinlog_ref.py`

The claim to test: a missing or already-spent coin cannot be spent, at every block.

### 4. The counting trie

Keyed by (SHA-256(scriptPubKey), outpoint), with history and per-script counts and values. It answers absence,
history and balance, which zyncAPPs rely on. It is updated in its own receipt (guest mode 17) and verified inside the
aggregate; its old root must come from the previous `ChainState`, never from the witness.

- `libzync/src/ttree.rs`, `libzync/src/trie_fact.rs`, `libzync/src/trie_model.rs`, `libzync/src/trie_store.rs` (host store)
- `trie_update()` in `prover/methods/guest/src/main.rs`
- contents, including the BIP30 edge cases: [`libzync/ZYNCAPPS.md`](libzync/ZYNCAPPS.md) §2

### 5. The block rules applied from the chunks' facts

The aggregate never re-parses a transaction: it checks the chunk-committed facts against the merkle-committed bytes
and enforces fees, weight, sigops, BIP30/34/68 and that every input is covered exactly once. This is Hazync Rust
transcribing `ConnectBlock` and `CheckBlock` rule by rule, and the BIP68 bug the reviews found was here.

- `prover/methods/guest/src/agg_lite.rs`, `aggregate()` in `prover/methods/guest/src/main.rs`, `libzync/src/facts.rs`
- the Core functions it lifts: `prover/methods/guest/core_block_rules.cpp`, `core_tx_rules.cpp`
- the row-by-row map: [`libzync/CONSENSUS_RULES.md`](libzync/CONSENSUS_RULES.md)

### 6. Handover and joins

A join (guest mode 18) verifies two adjacent proofs of the same image and requires the right one to start where the
left one ends; the board builds its whole chain this way. A handover lets a new image continue a chain from a pinned
predecessor. The published images pin no handovers (`prover/methods/guest/src/lineage/`), but the code is in them.

- `join()` and `aggregate()` in `prover/methods/guest/src/main.rs`; `prover/methods/guest/src/handover_pin.rs`
- spec: [`libzync/HANDOVER.md`](libzync/HANDOVER.md); block forest reference: `scripts/libzync/block_forest_ref.py`

The claim to test: an untrusted starting state, a gap, a swap, a repeat or another image's proof can only fail a
join, never produce a proof of a chain that was not proved.

### 7. The prep pass that builds leaf bundles

Every block on the board is proved from a leaf bundle (`leaf_<h>.bin`, magic `LZLEAF02`) holding the state before the
block and every witness its proof needs. Prep builds them natively, outside the zkVM.

- `prover/host/src/prep.rs`, `prover/host/src/lz.rs`; on the board box, `coordinator/deploy/libzync/libzync-prep-run.sh`
- how the coordinator uses a bundle's `prev` to check a range's claimed start: `prover/host/src/lz_coord.rs`

Prep is meant to be outside the trust base: a wrong state should cost liveness only. That is the claim to test, in
particular that a range proved from a wrong `prev` can never join onto the genesis-anchored chain.

### 8. The verifier, its WebAssembly and C builds, and the test vectors

A bug here accepts a proof nobody should.

- `swiftsync-verify/src/lib.rs` (`ChainState`, `verify`, `genesis_anchor`), `main.rs`, `zync_path.rs`; the
  header-chain zyncAPP is its own module, `zapps/headers`, and so is every other zyncAPP
  ([`libzync/ZYNCAPPS.md`](libzync/ZYNCAPPS.md) §9)
- the browser build `swiftsync-verify-wasm/` (shipped as `hazync-verify.wasm`) and the C library
  `swiftsync-verify-ffi/`
- `swiftsync-verify/vectors/` (`manifest.json`: 16 cases, plus reference values a second implementation should
  reproduce)

Check each step of [`libzync/SWIFTSYNC_PROOFS.md`](libzync/SWIFTSYNC_PROOFS.md) §5 against the code, and that the three
builds give the same answers. The browser verifier's bytes are reproducible: `swiftsync-verify-wasm/build.sh` builds
in a pinned, published container at a fixed path ([`../swiftsync-verify-wasm/README.md`](../swiftsync-verify-wasm/README.md)).

### 9. The coordinator under a hostile-coordinator model

The coordinator is not in the trust base for validity: it verifies receipts and hands out work. But a worker
trusts the coordinator it is pointed at for what it downloads, and anyone can run one
([`RUN_YOUR_OWN_COORDINATOR.md`](RUN_YOUR_OWN_COORDINATOR.md)). Worth a look: `coordinator/server.py` (what it accepts
and how it chains ranges by link digest) and the worker `coordinator/hazync`, whose `get()` still reads a whole
response with an unbounded `.read()`; anything that treats the coordinator's answer as well-formed needs the same look.

### 10. Node adoption

No node adopts a Hazync v2 proof yet: adoption today is through the verifiers ([`libzync/LIBZYNC.md`](libzync/LIBZYNC.md)
§7). The integration surface a node would use is the C library, `swiftsync-verify-ffi/` (`include/swiftsync_verify.h`),
which returns the proven height, tip, work and coin count so the caller can compare the tip with its own chain. Review
it as an API: can a caller misread an answer, or skip the chain-identity check without noticing? The ghostd adoption
reviewed under v1 adopts v1 proofs; see the v1 guide.

## Not on this list, deliberately

**Core's consensus code itself.** It is compiled from a pinned tag with three reviewed patches; auditing it here
would be auditing Bitcoin Core. The pinning is what needs checking (item 1), and the patches (items 1 and 2).

## How to report what you find

- **A way to make an invalid block prove valid, or any other security issue:** report it **privately** through
  GitHub's private vulnerability reporting, <https://github.com/hazync/hazync/security/advisories/new>, as
  [`../SECURITY.md`](../SECURITY.md) describes. Please do not open a public issue for it.
- **Anything else** (a wrong doc, a test that cannot fail, a build that does not reproduce): a GitHub issue on
  <https://github.com/hazync/hazync>.

The binaries you review should be the released ones. Each release's `SHA256SUMS.txt` is PGP-signed by the
maintainer key, fingerprint:

```
777F E81F 8CC0 77FD 3D08  055E 852C 2B31 90F5 B928
```

Fetch the key from a second source, `https://github.com/defenwycke.gpg`, as [`../SECURITY.md`](../SECURITY.md)
explains: a fingerprint published in the repository you are auditing is not independent evidence.
