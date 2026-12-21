# Ask for a zApp

Hazync proves the Bitcoin chain block by block, from genesis, with Bitcoin Core's own consensus code. A zApp is a
small program that builds on that proof to answer one question about the chain. Anyone can check its answer in
seconds, in a browser or on a server, without downloading the chain or trusting whoever gave them the answer.

If you have a question you would like answered that way, I can build the zApp for you. This page says what a zApp
can answer, what to send me, and how it goes from there.

## What a zApp can prove

Anything that follows from the chain's history. These already exist, in [`zapps/`](../zapps/), and each can be tried
on [hazync.org/zapps](https://hazync.org/zapps/):

- **A coin is unspent, or was spent,** and in which block (`liveness`).
- **What a script holds:** its unspent coins and their total, or its whole history (coin check).
- **A payment arrived:** a transaction paid a given amount to a given output, under a given depth of blocks
  (`deposit`).
- **A balance statement:** someone proves what their scripts held at a height, for an auditor or a counterparty
  (`statement`).
- **The header chain** from genesis to the tip (`headers`).
- **Where a new node can start safely:** an assumevalid block (`assume`), a Utreexo summary of the unspent coins
  (`utreexo`), or a SwiftSync hints file (`hints`).
- **An unconfirmed transaction is valid** against the current coins (`zeroconf`).

The facts the core proof commits, which a zApp can build on, are listed in
[`docs/libzync/ZYNCAPPS.md`](libzync/ZYNCAPPS.md) §2.

## What a zApp cannot do

- **Prove anything that isn't on the chain:** who owns a key off-chain, prices, identities, another chain's state.
- **Change the core proof.** The core is fixed. A zApp is always a separate module, with its own image and its own
  proof. If your question needs a fact the core doesn't commit, it waits for the next handover, the window in which
  the core can add facts ([ZYNCAPPS.md](libzync/ZYNCAPPS.md) §3). I'll tell you plainly if that's the case.
- **Answer about blocks the core proof hasn't reached.** The public board is proving the chain from genesis now
  ([hazync.org](https://hazync.org) shows how far). Until it reaches the tip, live answers cover the blocks proven
  so far.
- **Be free to run.** Some answers are a lookup in the core proof. Others need a new proof of their own, which takes
  computing time. I measure that cost on a prototype before you commit to anything.

## What to send me

1. **The question,** in one sentence: "prove this address held at least 1 BTC at block 900,000", "prove this deposit
   is buried under at least 6 blocks".
2. **Who checks the answer, and where:** a browser, a phone app, a server.
3. **How often you need answers,** and how fast: once, daily, on every block, within a minute of asking.
4. **What must stay private,** if anything: addresses, amounts or parties that shouldn't appear in the answer.
5. **Your timeline.**

Open a [zApp request](https://github.com/hazync/hazync/issues/new?template=zapp_request.md). The issue is public: if
any of it is commercial or confidential, email me at defenwycke@hazync.org instead.

## How it goes

1. **I reply** with whether it fits, what it would take, and anything I need to ask.
2. **I measure** the cost per answer on a prototype, so the numbers we talk about are measured, not guessed.
3. **We agree** the scope, the timeline and the price. There is no price list yet: each zApp is quoted on its own.
   Payment is in bitcoin.
4. **I build it** as its own module, with tests against Bitcoin Core's view of the chain and a review of its checks,
   the same way every zApp here is built.

Running the prover for you, keeping the zApp current across Hazync releases, and support can be part of the
agreement if you want them.

## Questions

Ask in [Discussions](https://github.com/hazync/hazync/discussions), or email defenwycke@hazync.org.
