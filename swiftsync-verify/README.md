# `swiftsync-verify`: check a libzync chain proof, and facts about the chain it proves

A standalone verifier for Hazync's chain proofs: engine (OpenVM v2.1.0) proofs, in the `HZE1` file
(engine/VERIFIER.md). Releases ship it as `hazync-verify-x86_64-linux-gnu` and `hazync-verify-aarch64` (and, built
from `../swiftsync-verify-wasm`, as `hazync-verify.wasm`). No prover, no Bitcoin Core build, no GPU, no chain data.
It checks that the proof shows the chain from genesis, with its coin log, counting trie and live-coin hash, and
checks facts given with it against the proven state: coins (`--coin`, `--journey`) and counting-trie facts
(`--trie`: a coin unspent / spent by / absent under its script, a script's balance or complete history). A trie fact
carries its claimed answer in `expect` (`absent`, `unspent:<sat>`, `spent:<sat>:<height>:<tx>:<input>`; for balance and
history `never` or `<count>:<sat>`), which `zync-path trie` writes and the check must reproduce: a false claim fails.
Without `expect` the fact is a question, answered in the output line (the C ABI refuses those). The name is historical:
the SwiftSync hints file (design B) is retired and no proof takes one.

The RISC Zero chain's proofs are checked with v0.27.1's verifier, the last RISC Zero release.

```sh
cargo build --release --manifest-path swiftsync-verify/Cargo.toml
V=swiftsync-verify/vectors/mainnet_1_200_engine
swiftsync-verify/target/release/swiftsync-verify --network mainnet $V.hze
swiftsync-verify/target/release/swiftsync-verify --network mainnet --mempool --trie fact.json proof.hze
swiftsync-verify/target/release/swiftsync-verify --network mainnet --image <hex> --vk key.bin --vk-sha256 <the key file's pin> proof.hze
```

The first line is the engine chain's proof of mainnet 1..200: `SWIFTSYNC_VERIFY_FROM_GENESIS`, exit 2 (PROVEN FROM
GENESIS TO 200: a valid chain from genesis, not yet at Core's minimum chainwork and the pinned checkpoint).

| verdict | exit | meaning |
|---|---|---|
| `SWIFTSYNC_VERIFY_CURRENT` | 0 | a genesis-anchored proof with enough work, and its tip is your source's current tip: the chain printed, and every fact given, hold |
| `SWIFTSYNC_VERIFY_FAIL` | 1 | anything else, including unreadable input, a source that failed and two sources that disagree |
| `SWIFTSYNC_VERIFY_FROM_GENESIS` | 2 | PROVEN FROM GENESIS TO h (01.12.2026): every check passed on a chain from genesis to block h under a published image (or `--own-image`), not yet at the minimum work and the checkpoint; not yet compared with your chain |
| `SWIFTSYNC_VERIFY_DEMO` | 2 | every check passed, but from a state given with `--anchor`, or under an image you named, below the minimum work or the checkpoint |
| `SWIFTSYNC_VERIFY_BEHIND` | 3 | as CURRENT, but your source's chain is n blocks further on (the line says n): a stale proof, true to its own tip; a fact about the tip (an unspent coin, a balance) is as of that block |
| `SWIFTSYNC_VERIFY_TIP_UNCHECKED` | 4 | as CURRENT, but no source placed the tip (none given, or `--expect` above it): the line says how to check it |
| `SWIFTSYNC_VERIFY_NOT_ON_YOUR_CHAIN` | 5 | valid blocks, but the tip is not in your source's chain (a fork, privately mined blocks, a source still syncing) |

These replace `SWIFTSYNC_VERIFY_OK` (28.11.2026; engine/VERIFIER.md "Verdicts" has the table every reader shares and
the tip-source grammar). `--expect <h>:<hash>@<tip height>` is your block at the proof's height and your tip's height
(CURRENT when they are equal, BEHIND n when your tip is n blocks on); a bare `--expect <h>:<hash>` names a block of your
chain but NOT your tip height, so it gives TIP UNCHECKED at best, never CURRENT (29.11.2026); `--bitcoin-cli` and
`--mempool` ask for both themselves. A fact's line is `[ok]` only under CURRENT; under any other verdict a fact that
holds is `[NOT CURRENT: holds at block H]` (engine/VERIFIER.md "Facts under a verdict").

**The image and its key.** The network's published images (reproduce/engine-release.tsv, released in v1.0.0-beta.1
on 02.12.2026: core mainnet `b65280b6`, core signet `4d7e85ba`) are built in, each with its verifying key and the key's
pin, so with no `--image` a proof is checked against the published image of `--network`. For an image you rebuilt,
give `--image <hex>` (SHA-256(exe || vm)) and `--vk <key file> --vk-sha256 <the key file's pin>`. OpenVM's verifier
trusts the key it is given, so the key is pinned by YOU: `--vk-sha256` is the key file's SHA-256 from your own build
(`vk.sha256`), a key that does not hash to it is refused, and every check runs under exactly those bytes. The image
id alone adds no security: it does not bind the key, so a key that came with the proof, unpinned, proves nothing
(review R1-6 #1, 27.11.2026). An `--image` with no key of its own is refused ("--image needs --vk").

**An image you name caps the verdict at DEMO** (decided 29.11.2026, review R3-4 M1; engine/VERIFIER.md "Caller-named
images"): an `--image` that is not one of the verifier's published records is one
this checker does not know the code of, so a valid chain under it is at most DEMO (CURRENT, BEHIND and TIP UNCHECKED
become DEMO; FAIL and NOT ON YOUR CHAIN stay), and the report says so. `--own-image` states that you built it yourself:
the verdicts are then those of a published image ("an image you built yourself (--own-image): verdicts as for a
published one"). The C ABI takes the bit `SWIFTSYNC_IMG_OWN` (0x80) in `network`, the WASM frame an own-image chunk.

**What it checks:**
1. the file is an engine proof that verifies against image M under the pinned key (the STARK, the image id from the
   key, the public values = SHA-256 of the journal), and its journal is that image's `ChainState` (kind, version,
   `self_id`);
2. the profile the image commits (scripts checked, network, coin log, trie, live-coin hash, node format 2);
3. `anchor_id` is the network's genesis state (or the `--anchor` state, giving at most DEMO), and the lineage;
4. the block forest has one leaf per block; `time-too-new` on this machine's clock;
5. chain identity and freshness, with `--expect <h>:<hash>[@<tip height>]`, `--mempool` or `--bitcoin-cli "<command>"`:
   where the proven tip stands in your source's chain (CURRENT, BEHIND n, NOT ON YOUR CHAIN). Without one the tip and
   work are printed and the verdict is TIP UNCHECKED.

**Trie facts.** `zync-path trie coin|balance|history <state_<h>.trie> <scriptPubKey hex> [<txid> <vout>]` writes one
from a prover run's trie snapshot; `zync-serve` serves them at `/trie/coin/<spk>/<txid>/<vout>`, `/trie/balance/<spk>`
and `/trie/history/<spk>`. Each is checked against the verified state's trie root (`libzync::trie_fact`).

**The path service with the engine proof (ROADMAP 3.4, 28.11.2026).** `zync-serve <history.bin> <addr:port>
[state_<tip>.trie] --proof <proof.hze> --image <hex> --vk <key file> --vk-sha256 <hex>` serves the engine chain's facts
(node format 2) beside the proof they are checked against: at start it verifies the proof under the pinned key and
refuses to serve unless the history (and the trie snapshot) IS the proven chain at its tip (height, tip hash, the coin
log's leaves, value and roots, the trie root). Then `/proof` is the HZE1 file, `/key` the key file (a client pins it from
the image's record, never from the service) and `/tip` names the image, the key's pin and the proof's SHA-256.
`bash swiftsync-verify/test_serve.sh <dir with swiftsync-verify and zync-serve>` runs it on tests/data/engine200 (13
checks: a served coin fact checked by swiftsync-verify against the served proof; a wrong pin, a proof of another image, a
flipped proof, a history whose tip block is not the proof's and a changed trie each refused; a control: without
`--proof` the bad history starts).

**The header-chain zyncAPP** is its own module (`../zapps/headers`: the CLI `zapp-headers`, the WASM module and
`zapp-headers.js`; docs/libzync/ZYNCAPPS.md §9), on this crate as a library. This verifier checks core chain proofs only.

**Proof bundles.** `swiftsync-verify [flags] bundle <proof.hze> <out.sspf>` writes one file holding the proof and a
header naming network, image, height, tip, work and trie root (`docs/libzync/PROOF_BUNDLE.md`, version 2). A bundle is
accepted wherever a proof is; its header is checked against the verified result and never trusted.

**Test vectors** for this or any other verifier: `vectors/` (16 cases on the engine chain's proof of mainnet 1..200;
`python3 vectors/run_vectors.py <verifier>`).

**Tests:** `cargo test --release` (genesis work, the empty-SMT root and genesis `anchor_id`, coin and trie facts, the
engine proof of block 200), and `bash swiftsync-verify/test.sh` from the repo root (19 end-to-end cases; output in
`test.out`).
