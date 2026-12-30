# Hazync

**Sync Bitcoin from a proof, not from trust.**

---

## The problem

To use Bitcoin without trusting anyone, your node downloads the entire chain and re-checks every
signature ever made — hundreds of gigabytes and hours of work, and it grows every day. Most people
don't. They use someone else's node and take its word for it.

That cost is the reason Bitcoin gets less decentralised over time.

## The idea

Check the work **once**, produce a proof that it was done correctly, and let everyone else verify
that proof in milliseconds.

This isn't new. What's hard is the honest version of it.

## Why this one is different

Every other attempt rewrites Bitcoin's consensus rules in a language a prover can handle. That
rewrite then has to match Bitcoin Core **exactly, in every edge case, forever** — including the bugs
Core can never fix because they're now consensus. Nobody can prove that about a rewrite.

Hazync doesn't rewrite them. **Hazync** (the libzync design) compiles **Bitcoin Core's actual C++** — the real
`interpreter.cpp`, the real `SignatureHash`, the real `libsecp256k1` — to RISC-V and runs it inside a
zero-knowledge VM: OpenVM v2.1.0 since release v1.0.0-beta.1 ([`engine/ENGINE.md`](engine/ENGINE.md)), RISC Zero
before it. Around that code it adds only what a proof needs: one batch check of each chunk's
signatures, an append-only **coin log** that makes a missing or double spend unprovable at every block, a
**counting trie** that answers questions by script (balance, history, "no such coin"), and **joins** that fold
independently proved blocks into one proof.

If Core accepts a block, so does this. Not because the behaviour was carefully matched, but because
it is the same code. [`docs/libzync/CONSENSUS_RULES.md`](docs/libzync/CONSENSUS_RULES.md) goes through
Core's rules one by one.

## The program

A proof names the exact program that produced it. The published images, built on OpenVM v2.1.0 (first released in
[v1.0.0-beta.1](https://github.com/hazync/hazync/releases/tag/v1.0.0-beta.1), a pre-release, 02.12.2026; the core
images moved in v1.0.0-beta.3), are

```
core         f59101e1cd98679ece7a9a46b04de150fb7d5e891855b6fa9986869fb8b66ecb   mainnet
core-signet  2834ce59d238a994e4d3e433dcac6a638f77ce5b6a3d4a7b9407c313f0f543d6   signet
headers      77d89201bec893277dba2b3d22c28288219956cf7913c36717534fbfa2b48cfe   (the header-chain zyncAPP, with the MMR)
```

The other zyncAPPs' images, and the SHA-256 of each image's verifying key (OpenVM's verifier trusts the key it is
given, so every reader pins it), are in [`reproduce/engine-release.tsv`](reproduce/engine-release.tsv). The build is
reproducible: [`reproduce/engine.Dockerfile`](reproduce/engine.Dockerfile) with
[`reproduce/engine-ids.sh`](reproduce/engine-ids.sh) gives the same ids bit for bit, and CI rebuilds them. A proof made
by any other program is a proof of something else — that is what stops "trust us" from creeping back in.

The chain proved on RISC Zero (published mainnet image `46666b6f`, release v0.26.0 to v0.27.1, the last on RISC
Zero) stopped on 26.11.2026. Its proofs stay checkable with v0.27.1's verifier; the engine's verifiers check engine
proofs only. The engine chain starts again from genesis.

## Where it actually stands

Honest, because overclaiming here would be the whole problem again. Every figure below was measured; the release
notes of [v1.0.0-beta.1](https://github.com/hazync/hazync/releases/tag/v1.0.0-beta.1), [v1.0.0-beta.2](https://github.com/hazync/hazync/releases/tag/v1.0.0-beta.2), [v1.0.0-beta.3](https://github.com/hazync/hazync/releases/tag/v1.0.0-beta.3) and
[v1.0.1](https://github.com/hazync/hazync/releases/tag/v1.0.1), and [`engine/results/`](engine/results/), are the sources.

**Works today**

- **v1.0.2, the current release** ([releases/latest](https://github.com/hazync/hazync/releases/latest); core image `f59101e1`, unchanged since
  v1.0.1, the engine's first full release, which moved releases/latest and the Windows app's updater on from v0.27.1, the last RISC Zero release). Provers for Linux and Windows, CPU and CUDA, every
  verifier and zyncAPP as a command-line tool and a browser module, the image keys; all signed.
- **Up to 15x faster than v0.27.1 on real blocks**, same card and block, both provers on the same pod: block 976,379 in
  53.4 s against 669.2 s on an RTX PRO 6000, 134.1 s against 1,559.0 s on an RTX A6000 (the release notes have the
  full table).
- **The whole header chain in one proof:** genesis to block 975,278 under the headers image `77d89201`, with a Merkle
  Mountain Range of every block hash, in 277 s on one RTX PRO 6000 (5,969.5 s on v0.27.1), a 323 KB proof file. A
  follower on my server proves the new headers every ten minutes and publishes the proof, which
  [hazync.org/headers/](https://hazync.org/headers/) checks in your browser: it compares the proof's tip with
  mempool.space, or with a block you paste from a source you trust, and shows whether any block, or a transaction in
  it, is on the proven chain ([`engine/results/headers_follow_live/`](engine/results/headers_follow_live/RESULTS.md)).
- **The public board** at [hazync.org](https://hazync.org/) has proved the chain upward from genesis on the engine, in
  public, since the cutover on 15.12.2026, and anyone with an NVIDIA card can join it
  ([`CONTRIBUTING.md`](CONTRIBUTING.md)). Its progress is live on the site.
- A real proof of mainnet from **genesis to block 200** by the published core image: 2,864 s on one A40, a 275 KB
  proof file ([`engine/results/engine200_f59101e1/`](engine/results/engine200_f59101e1/README.md)). It ships with the
  release as `hazync-sample-proof.hze`, so you can check a proof with only the download: `hazync-verify
  hazync-sample-proof.hze`. Until a proof passes the checkpoint (block
  970,000) a verifier reads it as **PROVEN FROM GENESIS TO h** ([`engine/VERIFIER.md`](engine/VERIFIER.md) "Verdicts").
- **zyncAPPs**, separate programs that answer one question from a core proof
  ([`docs/libzync/ZYNCAPPS.md`](docs/libzync/ZYNCAPPS.md)): a **coin check** that verifies the proof on your own device
  and refuses a server that alters one word of an answer; **assumevalid / assumeutxo** checkers for a Core node;
  **coin liveness** (an outpoint is unspent, e.g. a Lightning funding output); a **balance statement** signed with
  BIP-322; **deposit proofs** (a transaction buried N deep on a fully validated chain, which SPV cannot give); proven
  **SwiftSync hints** files; proven **Utreexo roots** for Floresta; and **zero-confirmation** checks (a transaction is
  consensus-valid for the next block and spends only unspent coins). Each ships with the published images built in
- Bitcoin Core's 22,666 script and transaction test vectors give the same verdict on the engine as on the RISC Zero
  build, every one ([`engine/results/core_vectors/`](engine/results/core_vectors/RESULTS.md))
- Proving on **Linux and on Windows**, on GPUs from a GTX 1080 Ti to an RTX PRO 6000 Blackwell. The beta's own Windows
  build proved block 976,379 in 103.0 s and the whole header chain in 407.1 s on an RTX PRO 6000 Blackwell Server
  Edition under Windows, every proof verified on Linux. The Windows app proves and folds for the board
- Blocks proved independently and **joined** into one proof, and a chain carried from one OpenVM version to the next
  without re-proving (tested from v2.0.2 to v2.1.0, [`engine/HANDOVER.md`](engine/HANDOVER.md))
- Reproducible builds: every Linux binary, browser module and image rebuilds byte for byte from source

**Not yet**

- **No independent audit.** Five review rounds of my own on the engine code found and fixed real bugs
  ([`engine/reviews/`](engine/reviews/)), and OpenVM's changes since its own audit have had no outside review. The parts that
  are not Core's code (the coin log, the trie, the batch signature check, the aggregate) are where review matters most
- **No proof of the whole chain's blocks on the engine yet** (the header chain is proved, above). The board is proving
  it from genesis; proofs made with the betas do not count toward it
- **Following the chain's tip with the core proof** comes once the board's proof from genesis reaches the tip. Reorg
  handling is designed for it ([`docs/libzync/REORG.md`](docs/libzync/REORG.md))

## How you can help

1. **Prove blocks.** Every block proved on the board at [hazync.org](https://hazync.org/) moves it towards a proof of
   the whole chain: [`CONTRIBUTING.md`](CONTRIBUTING.md). Download the [latest release](https://github.com/hazync/hazync/releases/latest)
   (every sha256 is in the PGP-signed `SHA256SUMS.txt`). On Windows, `hazync-setup-x86_64-windows.exe` installs it
   with no admin rights, Python or git; on RunPod there is a ready image ([`docs/RUNPOD.md`](docs/RUNPOD.md)). An NVIDIA card is
   best; without one the CPU prover still proves, slowly. Tell me in an issue how it went, above all on cards and
   systems I have not tested.
2. **Sponsor blocks.** Pay for the GPU time to prove particular blocks, and your name goes on them, from $1 a block:
   pick them on the [block map](https://hazync.org/block-map/).
3. **Try to break it.** The most valuable finding is a block Hazync calls valid and Bitcoin Core would not.
   [`SECURITY.md`](SECURITY.md) says how to report one.
4. **Review the parts that are not Core's code**: the coin log, the trie, the batch signature check, the aggregate.
   [`docs/EXTERNAL_REVIEW.md`](docs/EXTERNAL_REVIEW.md) is a guide for an outside reviewer.
5. **Use a zyncAPP and say what you need.** If you build a wallet, a bridge, a Lightning node or a light client, tell me
   which question you would want proved, on [Delving Bitcoin](https://delvingbitcoin.org/t/running-cores-real-consensus-code-inside-a-zkvm/2811)
   or in an issue.
6. **Help pay for GPU time.** Proving costs real money: [what it costs and how to help](https://hazync.org/donate/).

| | |
|---|---|
| **In plain words** | [`docs/EXPLAINER.md`](docs/EXPLAINER.md) |
| **What it proves and how** | [`docs/libzync/LIBZYNC.md`](docs/libzync/LIBZYNC.md), and the engine: [`engine/ENGINE.md`](engine/ENGINE.md) |
| **The proof statement, and what a verifier checks** | [`docs/libzync/SWIFTSYNC_PROOFS.md`](docs/libzync/SWIFTSYNC_PROOFS.md), the verdicts: [`engine/VERIFIER.md`](engine/VERIFIER.md) |
| **What is built and what is open** | [`engine/ROADMAP.md`](engine/ROADMAP.md) |
| **Prove blocks on your GPU** | [`CONTRIBUTING.md`](CONTRIBUTING.md) |
| **The current release** | [v1.0.2](https://github.com/hazync/hazync/releases/tag/v1.0.2) (fixes to the Windows app and around the prover; core image `f59101e1`, unchanged since [v1.0.1](https://github.com/hazync/hazync/releases/tag/v1.0.1), the first full release, which moved [releases/latest](https://github.com/hazync/hazync/releases/latest) on from v0.27.1, the last RISC Zero release). Every release: [`CHANGELOG.md`](CHANGELOG.md) |
| **Every document** | [`docs/README.md`](docs/README.md) |
| **Discussion** | [Delving Bitcoin](https://delvingbitcoin.org/t/running-cores-real-consensus-code-inside-a-zkvm/2811) |

**The first design** (before 1.0, v0.21–v0.22), which proved each signature with Core's code directly (image
`37987b85`), is superseded by libzync. Its last release is [v0.22.1](https://github.com/hazync/hazync/releases/tag/v0.22.1),
which still verifies its proofs; the first board reached frontier 144,769, and its ledger and proofs are kept as the
record. Its documents are in [`docs/history/`](docs/history/README.md) and its code in [`history/`](history/README.md). Release v0.23.0, the
first with libzync, is **withdrawn**: it was built on RISC Zero 3.0.5, whose soundness bugs 3.1.0 fixes
([`CHANGELOG.md`](CHANGELOG.md)). libzync on RISC Zero ran the public board from 12.11.2026 to 26.11.2026, under
`8888d59c` and then `46666b6f`; that board was retired on 21.12.2026, and its ledger and proofs are kept as its record
and stay checkable with v0.27.1's verifier.

## Licence

MIT (see [`LICENSE`](LICENSE)). The guest compiles in Bitcoin Core and libsecp256k1 (both MIT) with
the patches in `patches/`, none of which changes Core's consensus logic. `prover/` carries an
additional Apache-2.0 notice for the risc0-derived build scaffolding. Third-party components are
attributed in [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).
