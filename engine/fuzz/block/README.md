# block: the block-level differential against Bitcoin Core 28.0

Assumption A1 says the guest's own code (agg_lite.rs, the chunk logic in main.rs, the coin log and trie, the BIP30
tree, the batch signature check) decides blocks exactly as Core does. The whole-chain coin match covers valid blocks;
this covers INVALID and borderline ones: random regtest blocks are decided by Bitcoin Core 28.0 (`submitblock`) and by
the engine guest, and every block where they disagree on accept / reject, or on the coins it creates and spends, is
kept as a reproducible case. It replaces the design note `../BLOCK_DIFFERENTIAL.md` with a built tool.

## 1. The guest, natively (`build.sh`, `native_edits.py`, `platform/`)

The zkVM path takes ~40 s per block (dev mode); this runs the SAME guest at native speed (a regtest case in ~0.2 s).

- Sources: `engine/guest/assemble.sh` lays out the guest exactly as for an image (the product guest + the engine's
  `edits.py`), then `native_edits.py` makes four edits, each anchored and asserted: OpenVM's hinted `Sqrt` (no host
  implementation) becomes `native_sqrt` (a^((p+1)/4), checked by squaring, as `../native/hooks` and
  `engine/guest/difftest`); `risc0_zkvm` is the native platform; the profile drops fat LTO (8 GB laptop) and aborts on
  panic; `build.rs` links the host-compiled C/C++; `openvm_init.rs` is written from engine.rs's `BASE_CONFIG`.
- C/C++: the TUs, lever defines and lifted Core functions are READ from `engine/guest/build.rs`
  (`../native/guestcfg.py`), as `../native/build.sh` does, plus `HAZYNC_REGTEST` for the regtest build.
- `platform/` (linked as `risc0_zkvm`): the input stream from a file, `env::verify` accepting as the metering image's
  (bench-noverify, the image dev mode runs) and logging each child, the journal to a file, a bump allocator, OpenVM's
  SHA-256 extension as RustCrypto's compression, a panic hook (status 101, `panicked at <site>` in the log).
- Target `i686-unknown-linux-gnu`: the guest is rv32 (`c_heap.rs` asserts a 32-bit usize). This laptop has no
  gcc-multilib and no sudo, so `M32` points at `m32-gcc` / `m32-g++` wrappers over the Ubuntu 32-bit dev packages
  (`apt-get download libc6-dev-i386 lib32gcc-11-dev lib32stdc++-11-dev libc6-i386 lib32gcc-s1 lib32stdc++6`, extracted).
- Allocator note: natively OpenVM's modular arithmetic runs its host fallback, a BigUint per operation; a bump allocator
  that never reclaims ran a 32-bit process out of address space on mainnet block 400,000 (~1,700 deferred signatures).
  Small freed blocks are recycled only after 256 MiB of later frees (FIFO), so no address is handed out again soon
  after its block was freed, and on a regtest block nothing is recycled at all.

`native_engine.py` stands in for `hzengine serve` (op `execute`): the product host (`host_reg` / `host_m`, unchanged)
runs in engine DEV MODE against it, so blocks, hints, prep, the coin log and trie stores and every stream are the
product host's. `native_engine.py mkkeys` makes its keys dir: the metering image's `image.json` (so self ids, and so
journals, are byte for byte the engine's), `BENCH_NOVERIFY`, and the guest binary's path.

    HZ_BASE=<engine/guest/base.sh dir> M32=<dir with m32-gcc, m32-g++> CARGO_BUILD_JOBS=2 build.sh regtest   # and mainnet
    native_engine.py mkkeys <keys dir> build/guest-regtest <hosts>/keys/core-regtest-meter

## 2. Faithfulness (`faithful.sh`)

TEE mode of `native_engine.py`: every execution runs on the real `hzengine` (metering image) AND natively; the host
follows the real engine; per execution the outcome (ok / exit code), the journal bytes, the panic site and the guest's
log lines (minus engine-only ones) must be equal. Workloads: the 12 mainnet leaf bundles of coin_match_stageB and the
97-case core-rules rig (`scripts/libzync/ci/rig.sh`) against Bitcoin Core 28.0. Results: RESULTS.md.

## 3. The fuzzer (`fuzz.py`)

Per worker: its own bitcoind 28.0 (regtest, `-testactivationheight=bip34@110` as the rig), a 232-block base chain
(rig.py's BIP30 staging at 20/21/121/122/130/131/200/201, 1,200 small anyone-can-spend coins, and coins of every kind:
P2PKH, P2WPKH, P2TR key path, P2SH / P2WSH of OP_TRUE, CLTV and CSV scripts, sigop-heavy P2SH / P2WSH), and the
guest's own anchor state at the tip (a native genesis run). Each case is 1-3 blocks on that tip: random valid bodies
(chains inside the block, 40-400-input transactions, OP_RETURN outputs, fees 0..), then 0-3 mutations, most on the
last block: duplicate inputs, double spends in a block and across blocks, missing / spent / immature coins (age 98-101),
the block's own coinbase, spend-before-create, values (in < out by 1, MAX_MONEY, +1, negative, overflowing sums,
no outputs), coinbase value (+1, -1, ...), absolute locktimes at the height and MTP boundaries, BIP68 (height and time,
boundary -1/0/+1, disable flag, versions 1 / 2 / 0xffffffff / 0x80000000), CLTV / CSV scripts at their boundaries, broken
signatures and witnesses, a 64-byte transaction, many-input transactions with chunks cut by input count
(`HAZYNC_CHUNKS` 2-5, pack `count`, so a transaction spans chunks), BIP30 (the staged unspent / spent repeat and a child),
sigop cost and weight targeted at 80,000 / 4,000,000 +-small, CVE-2012-2459 duplicates, a bad merkle root, witness
commitment removed / corrupted / doubled / nonce size and value, coinbase shape (missing, multiple, length 1 / 101,
BIP34 height +-1, no outputs), header (versions, time at MTP -1/0/+1, nBits, high hash, prev), shuffles, duplicated
transactions, empty blocks; and in 8% of cases a LIE about one spent coin's data handed to the host (value, height,
coinbase flag, MTP, script), which Core never sees.

Per block: Core's verdict; after an accepted block, Core's own UTXO answers (`gettxout` for every coin it created and
spent, `gettxoutsetinfo`); the case's blocks are then invalidated so the tip returns to the base. The guest: the host's
`libzync-prove-range` over the case's blocks (rc and `state_<h>.json`), and from its aggregate collect run the coin
list it commits (`trie: R` spends, `trie: I` creations with value and spent flag).

Findings (`findings.jsonl`, each case kept under `cases/<name>/` with `case.json`, the block files the host read and its log):

| kind | meaning |
|---|---|
| CORE-REJECT-GUEST-ACCEPT | soundness: the guest accepts a block Core refuses |
| CORE-ACCEPT-GUEST-REJECT | completeness: the guest refuses a block Core accepts (honest prover) |
| HOST-REFUSED | Core accepts, the host refused before any guest run (not a guest verdict) |
| COINS-DIFFER | both accept, the guest's spent / created coin list (keys, values, spent flags) is not Core's |
| VALUE-DIFFERS | both accept, the guest's `utxo_value` is not Core's `total_amount` |
| MODEL | the harness's own expectation disagrees with Core's UTXO answers (a harness bug, not the guest) |

A lie that makes the guest refuse a Core-valid block is the expected outcome (counted as `lie_refused`); a lie can
never make it accept what Core refuses, or commit other coins. Not compared: `time-too-new` (the guest has no clock,
CONSENSUS_RULES.md "Rules left out on purpose"; block times here are in 2011); the mainnet BIP30 exceptions (regtest).

Late activations (`--act-heights dersig@H,cltv@H,csv@H,segwit@H`): regtest buries these at 0 / 1, so their
pre-activation rules (lax DER, NOP2 / NOP3, locktime against the block's own time, no witness data, NULLDUMMY off)
are otherwise never decided. bitcoind gets each as `-testactivationheight`; the native guest must be built with the same
`HZ_ACT_HEIGHTS` (build.sh; native_edits.py 5 rewrites the three places the regtest heights are compile-time constants,
in the assembled copy only, and fuzz.py checks `guest-regtest.act`). Below SEGWIT_H the generator mostly spends
non-witness coins and leaves out the commitment (sometimes keeps it, whole or output only), and `laxder` re-encodes a
legacy signature in non-strict DER. Not offered: bip34 (the product host reads REGTEST.bip34_height,
prover/host/src/tracked.rs, so it would need a host built from the same edit); P2SH and taproot (Core 28.0 enforces both
at every height, validation.cpp GetBlockScriptFlags, so there is no earlier rule to compare).

    HZ_ACT_HEIGHTS=dersig@234,cltv@234,csv@234,segwit@234 OUT=build-edge build.sh regtest
    fuzz.py run ... --keys <keys for build-edge/guest-regtest> --act-heights dersig@234,cltv@234,csv@234,segwit@234

Controls: `FUZZ_CONTROL=verdict` inverts Core's first verdict and `FUZZ_CONTROL=coins` drops one of Core's created
coins; each run must report findings (RESULTS.md).

    fuzz.py run --host <host_reg> --keys <native regtest keys> --bitcoind <bitcoind 28.0> --core-src <Core 28.0 tree> \
                --out <dir> --worker K --seed S --hours H
    fuzz.py replay <out>/cases/<name> --host ... --keys ... --bitcoind ... --core-src ...
