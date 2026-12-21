# zyncAPPs: building on the core proof

Status (27.11.2026): eight zAPP modules (§9). Five guests of their own are in `prover/zyncapps`: `headers`, `hints`,
`utreexo`, `utreexo-tip` and `zeroconf`; `assume`, `liveness`, `statement` and `deposit` are checks on a core proof and
have no guest. Every guest is proved on the engine (OpenVM) and every verifier checks engine proofs only
(engine/ROADMAP.md 2.3, 2.5). `headers` (the header chain from genesis, ROADMAP K1): the whole chain 0..975,278 in one
engine proof, 266.2 s on one RTX PRO 6000 Blackwell Workstation Edition (99.5 min on RISC Zero; its MMR root equal to
RISC Zero's; engine/results/zapp_headers). Every image was published with v1.0.0-beta.1 (02.12.2026,
reproduce/engine-release.tsv) and is built into its checker with its key. Until 27.11.2026 the zAPPs ran on RISC Zero (released in v0.27.0, images in
`reproduce/LIBZYNC_IDS`); that chain's proofs are checked with v0.27.1's verifiers. hazync.org `/zapp/` (Coin check)
checks counting-trie balance and history facts (§2, §8) in the browser. The `coin` guest (version 2) was built and
tested on RISC Zero laptop images only (`3f503000`); it has no engine build. The core facts in §2 exist in
`ChainState` version 2 (SWIFTSYNC_PROOFS.md §3, HANDOVER.md §2); the shared check of §4 is
`libzync::facts::check_core_statement`.

To ask for a zApp to be built for you, see [`docs/ASK_FOR_A_ZAPP.md`](../ASK_FOR_A_ZAPP.md).

## 1. Core and zyncAPPs

- **The core** proves one statement: the chain ending at `tip_hash` is valid Bitcoin under Core's rules, from
  genesis to `height`. It is public, free and as small as possible. Its output is `ChainState`.
- **A zyncAPP** is a separate small guest. It verifies a core proof inside the zkVM and answers one question with
  it: "these coins exist at H and I control them", "this payment is in the chain", "the UTXO set holds X sat".
  It has its own image id and its own proof. A zyncAPP never changes the core.

## 2. What a zyncAPP can use (ChainState version 2)

| fact | fields | lets a zyncAPP show |
|---|---|---|
| which chain, how much work | `tip_hash`, `height`, `cum_work`, `recent_times`, `max_time` | the tip, its height and chainwork, time context |
| every spendable coin that outlived its block, and who spent it (coin log; not coins spent in their own block, not OP_RETURN outputs, COINLOG.md §6) | `utxo_roots`, `utxo_leaves` (COINLOG.md) | a coin is unspent now, or was spent by (height, tx, input); amount, scriptPubKey, height, coinbase flag, creation MTP; by one path |
| every coin ever created, and its state (coin log) | `utxo_roots`, `utxo_leaves` (COINLOG.md) | a coin exists, unspent or spent by a given input, at any height |
| every coin by script, with history and balances (counting trie, bit 5; which coins: below) | `trie_root` (`libzync::trie_fact`) | a coin is absent under a script; a script's unspent count and value; its complete history |
| the live coin set (bit 6) | `live_set`, `live_hash` | a downloaded UTXO set is exactly the chain's (instant IBD) |
| total amount of the live coins | `utxo_value` | the UTXO set's total, with no walk over the coins |
| every block in the chain, and the coin state after it | `block_roots`, `block_leaves` (HANDOVER.md §3) | a block at a height is in this chain; with a Merkle branch, any transaction; with the coin log, any coin's state at that height |
| what was checked | `profile` | network; scripts and signatures checked or skipped |
| where it started | `anchor_id` | genesis-anchored (or not) |
| which images proved it | `self_id`, `lineage` | the image that made the proof and the handovers behind it |

**What the counting trie holds** (review round 2, 11-05). Every output Core puts in its coin set, keyed by
(SHA-256(scriptPubKey), coin key), where the coin key is the txid with the output index XORed, little-endian, into its
first 4 bytes (`agg_lite.rs` `okey`, `trie_fact::coin_key`). ⚠ That key is NOT injective: (txid, vout) and
(txid ^ d, vout ^ d) share it, so a leaf alone does not say which outpoint it is. A verifier therefore accepts a coin
fact that finds a coin (UNSPENT or SPENT) only with its creating transaction attached (`origin`, a tx fact: the
transaction in a proven block, with this txid and an output at `vout` paying this script this value); an alias would
need a real transaction whose txid is another's with its first 4 bytes changed (cold review 11-06). An ABSENT answer
needs no origin (no key, no such coin), and history lists coins by key: an application names each outpoint with a tx
fact. The trie includes coins spent in their own block (with their spender) and zero-value outputs.
NOT in it, as not in Core's: provably unspendable outputs (OP_RETURN, scripts over 10,000 bytes) and the genesis
coinbase. BIP30: the coinbases of 91,722 and 91,812 are overwritten by those of 91,880 and 91,842 (same txids) and are
filed once, at the later block, so those two scripts' histories show one payment where the chain paid two. Likewise a coin created again
over its own SPENT record (a coinbase repeated byte for byte once the first was spent; Core allows it, and it is possible
on mainnet from 1,983,702, where Core checks BIP30 again) replaces that record: the history keeps the later coin only. An ABSENT
coin fact is about the (script, outpoint) pair: asked with another script, an existing outpoint is absent too, so a
wallet must not read ABSENT as "this outpoint never existed". Trie facts carry their claimed answer (`expect`).

With the **coin log** (profile bit 4), coin facts hold at every block: a zyncAPP about coins answers at the tip, or at
any earlier height through the block forest. (Design B, whose coin forest was the UTXO set only in a proof closed at a
hints file's height H, was retired in E2.)

## 3. When a zyncAPP can ship

- **Any time,** if it uses only facts the core already commits (§2). No core change, no handover, no new core id.
- **At the next handover,** if it needs a fact the core does not commit. The fact is appended to `ChainState` and
  `version` goes up by one (HANDOVER.md §2). The handover is the core's release window: zyncAPPs that need new facts
  are queued for it. A soundness fix or a soft fork can force an earlier handover.
- Appending never breaks an existing zyncAPP: the journal's word encoding (risc0's serde format, which the guests
  keep; `engine/journal`) reads fields in order and ignores trailing words, so a
  zyncAPP built for version n decodes the prefix it knows from any later journal.

## 4. Template

A zyncAPP takes the **core image id as an input**, not compiled in. A compiled-in id would stop working at the core's
first handover, when the newest core id changes.

```
inputs:  core_id, core_journal, <the question's own inputs>
1. env::verify(core_id, core_journal)                  a core proof of core_id exists and verifies (OpenVM deferral)
2. J = decode the ChainState prefix this zyncAPP knows (version >= the version it needs)
3. check_core_statement(J, core_id):                   the same function in every zyncAPP
     J.kind == KIND_CHAIN, J.version >= needed, J.self_id == core_id
     J.profile: the network the zyncAPP is for; scripts checked (bit 1 clear) unless it states otherwise
     coin log (profile bit 4)                            every libzync image since E2
4. answer the question from J and its own inputs only
5. commit: core_id, J.lineage, J.anchor_id, J.trie_root, J.height, J.tip_hash, J.max_time, J.cum_work, the answer
```

`check_core_statement` exists because the core image id is not enough on its own: the `is_base` bug (LIBZYNC.md §7)
was a check the image id could not catch. Every zyncAPP repeats the same checks, from one shared source file.

### What the zyncAPP's verifier checks

The zyncAPP's proof verifies against the zyncAPP's own id, under that image's pinned key (engine/VERIFIER.md). From its journal, the verifier then checks what the
zyncAPP could not know inside the zkVM, exactly as SWIFTSYNC_PROOFS.md §5 does for a core proof:

- `core_id` is a published core image, and `lineage` is that image's (§6 of HANDOVER.md). Which core images to trust
  is the verifier's decision, the same one it makes for a core proof.
- `anchor_id` is the network's PINNED genesis anchor (SWIFTSYNC_PROOFS.md §5 step 3).
- `cum_work` is at least Core's `nMinimumChainWork` for the network (§5 step 3a); below it the answer is about a
  valid chain, but not shown to be the network's.
- `max_time <= now + 7200` (time-too-new).
- **Chain identity and freshness:** where `tip_hash` stands in the network's chain, from the verifier's node, a block
  explorer (mempool.space) or a known tip (SWIFTSYNC_PROOFS.md §5 step 7). The verdict says it (28.11.2026,
  engine/VERIFIER.md "Verdicts"): CURRENT (the source's current tip), BEHIND n (in its chain, n blocks below its tip: the
  answer is as of that block), NOT ON YOUR CHAIN, or, without a source, TIP UNCHECKED (an answer about a valid chain, not
  necessarily the network's).

## 5. Publishing a zyncAPP

- **Source is public.** A user must be able to rebuild the zyncAPP and get the same image id, as `reproduce/` does for
  the core. A zyncAPP whose source is hidden cannot be trusted, whatever its proof says.
- **Its id and key pin are published** next to the core ids, with the core versions it reads.
- **Nothing commercial in the guest.** Payment, accounts and rate limits live outside the proofs.

## 6. Examples

| zyncAPP | inputs | uses | answer |
|---|---|---|---|
| Balance statement (STATEMENT_ZAPP.md, `zapps/statement`; no guest) | each script's balance fact; a purpose and nonce; a BIP-322 signature by each script | `trie_root` | "these scripts held X sat at the tip H, and each signed this statement". A private form (a guest, prototype measured) commits only the total |
| coin history | a coin's log path, the spender record, block-forest paths | `utxo_roots`, `block_roots` | "coin C was created at h1 and spent by tx T at h2"; chained hop by hop, a coin's path back to its coinbase or forward to today |
| proof of payment | block header, the coin-state digest after that block (a block leaf commits it), the block-forest path, a Merkle branch to the transaction | `block_roots` | "transaction T is in this chain at height h" |
| supply | none | `utxo_value`, closed at H | "the UTXO set at H holds X sat" (compare with the issuance schedule) |
| snapshot check | a Core `dumptxoutset` | `live_set`, `live_hash` (profile bit 6), `utxo_value` | "this snapshot is the live coin set at the tip" (instant IBD, ROADMAP E2b). A verifier check, not a guest: `zapp-assume assumeutxo` (`zapps/assume`), [`ASSUME_ZAPPS.md`](ASSUME_ZAPPS.md) (branch `feat/zapp-assume`, 15.11.2026) |
| assumevalid | a block hash, the headers from it to the tip | `tip_hash`, `profile` bit 1 clear | "scripts of this block and all its ancestors passed Core's rules": `zapp-assume assumevalid`, [`ASSUME_ZAPPS.md`](ASSUME_ZAPPS.md) |

## 7. Open

- `check_core_statement` as a crate shared by the verifier and every zyncAPP.
- Freshness: settled by the coin log (sound at every block). Under design B coins are "at H".
- Paths for old heights: the host keeps (or replays) the log at that height; a disk-backed store is needed on mainnet.
- Signature checks inside a zyncAPP should reuse the core's libsecp and script code, not a new implementation.

## 8. Coin facts and journeys (built, 11-03)

The shared checks are `libzync/src/facts.rs` (no_std, for zyncAPP guests and native verifiers). The host writes
`history.bin` (libzync/src/history.rs) on every run from genesis: per height the block hash, the live value, the
spends as (position, tx, vin) and the appended leaves. From it `zync-path` (swiftsync-verify crate) produces, and
`swiftsync-verify --coin / --journey` checks against a verified tip proof:

| file | proves |
|---|---|
| `CoinFact` (`zync-path coin <history> <tip> <at> <pos>`) | coin C at log position p was spent by (height, tx, vin), or is unspent, in the coin state after height `at`; below the tip, `at`'s block leaf is opened in the tip's block forest. ⚠ An UNSPENT answer needs `preimage`, the coin's fields (yours or the server's), so C is shown to be a coin's leaf: the position check alone also passes a spent coin's flipped leaf (round 11). A journey binds the coin without it |
| `CoinJourney` (`zync-path journey <history> <tip> <pos> --bitcoin-cli "<cmd>"`) | the transaction that created C is at its position in a proven block (header + Merkle branch + block leaf), C's leaf is that output's (value, scriptPubKey, height, coinbase, tracked, creation MTP), C's state at the tip, and, if spent, the spending transaction is the one the log names and its input spends C |
| liveness proof (`zapp-liveness prove <history> <tip> <at> <txid>:<vout> --blocks <dir>`, `zapp-liveness --liveness`; `zapps/liveness`) | one OUTPOINT's state after height `at` (unspent, or spent by height, tx, vin), the coin named by all its fields, in one strict encoding; the caller states the question. LIVENESS_ZAPP.md |

Walking a journey backwards (a creating transaction's inputs) and forwards (the spender's outputs) is a chain of
these files. Limits:

- **A transaction in a block is bound to the tree's depth by the coinbase** (`tx_in_block` takes the coinbase and its
  branch, which must have the same length): otherwise a mined 64-byte transaction could be read as an inner node and a
  fake transaction shown one level deeper (Lerner; review 11-03). 64-byte transactions and coinbases are refused, so
  coins created or spent by one have a coin fact but no journey.
- **A coin fact is about a LEAF.** "Leaf X is unspent at position p" says nothing about which coin X is until X is
  recomputed from the coin's fields (`coin_leaf`): a journey does that from the creating transaction; a bare coin fact
  (or the `coin` zyncAPP's statement) must be paired with the coin's fields by whoever relies on it.
- **Coins created and spent in the same block** never enter the log: that hop is shown by the block alone.
- `history.bin` and `zync-path` replay everything in memory; a mainnet path service needs the disk-backed store
  (ROADMAP C1).
- **CURRENT says the facts HOLD, not that they answer YOUR question** (review 11-12, verifiers #2). Every field that says
  what is being asked comes with the fact, from whoever served it. A fact server can answer a different question
  truthfully, and the verifier returns CURRENT. A caller (C ABI `swiftsync_verify_facts`, the WASM `verify_facts`, the
  CLI's `--coin` / `--trie`) must check, for every fact it acts on:
  - `at` is the proof's height (`out->height`). A `CoinFact` at a lower height can be a true "unspent" from before the
    coin was spent. Since 30.11.2026 (Fable f2 #1, #2) the readers mark this themselves: a coin fact, journey or
    liveness question about block `at` below the tip is `ok: false` under every verdict, CURRENT included, with
    `holds_at: at` and `behind: (H - at) + n` (WASM), its CLI line `[NOT CURRENT: holds at block <at>, ...]`, and the
    C ABIs refuse it (FAIL). A page that gates on `ok` needs no check of its own; one that reads the fact's fields does.
  - The script, `txid`, `vout` or log position are the ones it asked about, not the server's.
  - A `TrieFact`'s own `expect` (`absent`, `unspent:<sat>`, `spent:…`, `<count>:<sat>`) is the answer it reads. A
    server can send whichever form is true for a script it chose; CURRENT means only that that form holds.
  - The tip `expect` ("<height>:<hash>@<tip height>", "@<tip height>", or a bare "<height>:<hash>", which names a
    block but not the tip height and so gives at most TIP UNCHECKED: the grammar of engine/VERIFIER.md "Verdicts")
    comes from a source the caller trusts, never from the fact server. A fact's `ok` is true only under CURRENT: under
    BEHIND (and every other verdict) a fact that holds is `ok: false` with `holds_at` (the height it held at: the
    proof's, or the lower block it is about) and `behind` (engine/VERIFIER.md "Facts under a verdict"): a fact about the
    tip (unspent, a balance) is as of the proof's tip, not now.

  Coin check on hazync.org does all of these (`assets/zapp.js`: a fact about another script, kind or height is
  refused before the verifier runs).

## 9. Where each zAPP lives: one module per zAPP (15.11.2026)

A zAPP is a separate side check, not the core engine, so I keep each one in its own module. The core verifier
(`swiftsync-verify`, `swiftsync-verify-ffi`, `swiftsync-verify-wasm`; released as `hazync-verify-*` and
`hazync-verify.wasm`) checks core chain proofs only, and adding a zAPP never changes it: its `.wasm` stays
byte-identical (`./build.sh`, sha256 in `swiftsync-verify-wasm/README.md`). Every zAPP has the same layout:

| path | what |
|---|---|
| `zapps/<name>/` | the check library (`zapp_<name>`), on `swiftsync-verify` as a library (proof verification, chain state, facts) |
| `zapps/<name>/cli/` | its CLI `zapp-<name>`, a crate of its own: only it links `zapps/common`, so the library, C ABI and WASM module carry no CLI code |
| `zapps/<name>/wasm/` | its own WASM module (`build.sh`: the core's flags, `scripts/wasm-build.sh`), JS glue `zapp-<name>.js`, README with its sha256 |
| `zapps/<name>/ffi/` | its C ABI, only where the zAPP has one; beside the core's `libswiftsync_verify.a`, link the zAPP's `.so` (two Rust static archives in one binary clash) |
| `zapps/<name>/test.sh` | all its tests, run from its own directory by CI's `zapps` job (`scripts/check-test-surfaces.sh` §1, §6); it checks the built `.wasm` against the README's sha and links its C ABI beside the core's (`scripts/zapp-checks.sh`) |
| `zapps/common/` | not a zAPP: what every zAPP CLI shares, so each takes the same chain-identity flags as the core verifier (`--expect`, `--mempool` / `--mempool-url`, `--bitcoin-cli`), and the same meaning: the lookups' answer about the proof's tip in the core library's tip-source grammar (`tip_claim`), judged as a caller's own `expect` (`swiftsync_verify::judge_tip`). CLIs only |
| `zapps/corecheck/` | not a zAPP: the core proof check a zAPP resting on a core proof makes first (the image and key named, the proof verified by the core verifier, its tip judged against the caller's `expect`: CURRENT, BEHIND n, TIP UNCHECKED or NOT ON YOUR CHAIN); no CLI code, so a zAPP's library, C ABI and WASM module may use it |

Every zAPP reader gives the core verifier's verdicts (28.11.2026, engine/VERIFIER.md "Verdicts"): CURRENT 0, FAIL 1,
PROVEN FROM GENESIS TO h 2 (since 01.12.2026), DEMO 2, BEHIND n 3, TIP UNCHECKED 4, NOT ON YOUR CHAIN 5, as exit code,
C ABI code and WASM `verdict` (`current`, `fail`, `from-genesis` with `proven_to`: h, `demo`, `behind` with `behind`:
n, `tip-unchecked`, `not-on-your-chain`); there is no OK. Each
reader's BEHIND reason says what staleness means for its statement.

| zAPP | module | CLI | WASM glue | C ABI |
|---|---|---|---|---|
| Header chain (ROADMAP K1, N3; `coordinator/deploy/headers`) | `zapps/headers` | `zapp-headers` | `zapp-headers.js` (`verifyHeaders`; `headersImageId` "" until one is published) | none |
| SwiftSync hints (HINTS_ZAPP.md) | `zapps/hints` | `zapp-hints` | `zapp-hints.js` (`verifyHints`) | `zapps/hints/ffi` (`swiftsync_verify_hints`, `zapp_hints.h`) |
| assumevalid / assumeutxo (ASSUME_ZAPPS.md) | `zapps/assume` | `zapp-assume` (`assumevalid`, `assumeutxo`) | `zapp-assume.js` (`verifyAssume`) | `zapps/assume/ffi` (`swiftsync_verify_assume`, `zapp_assume.h`) |
| Coin liveness (LIVENESS_ZAPP.md) | `zapps/liveness` | `zapp-liveness` (also `prove`, `serve`) | `zapp-liveness.js` (`verifyLiveness`) | `zapps/liveness/ffi` (`zapp_liveness_verify`, `zapp_liveness.h`) |
| Balance statement (STATEMENT_ZAPP.md) | `zapps/statement` | `zapp-statement` (also `draft`, `message`, `sign`, `add-sig`, `test-key`) | `zapp-statement.js` (`verifyStatement`) | none |
| Deposit proof (DEPOSIT_ZAPP.md) | `zapps/deposit` (on `zapps/headers`) | `zapp-deposit` (also `build`, `mmr-path`) | `zapp-deposit.js` (`verifyDeposit`) | none |
| Utreexo roots (UTREEXO_ZAPP.md) | `zapps/utreexo` | `zapp-utreexo` (`verify`, `id`; base and tip proofs) | `zapp-utreexo.js` (`verify`, `imageId`, `tipImageId`) | none |
| Zero-confirmation transaction (`zapps/zeroconf/README.md`) | `zapps/zeroconf` | `zapp-zeroconf` | none | none |
