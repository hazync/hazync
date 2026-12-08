# native: the engine guest's C/C++ consensus path, natively

`history/fuzz-native/` tested the RISC Zero guest's C++ exports natively. The engine guest compiles the same C++
(`prover/methods/guest/*.cpp`, Core v28.0) with its own patches and hooks; this is that harness ported to the engine.

## Build

    HZ_BASE=<dir from engine/guest/base.sh> engine/fuzz/native/build.sh plain   # -O2, libengine_native.so for differential.py
    HZ_BASE=<...>                           engine/fuzz/native/build.sh asan    # -O1 -g, ASan + UBSan (aborting)

`build.sh` compiles exactly what `engine/guest/build.rs` compiles: the Core TUs, the HAZYNC_* levers and the Core
functions it lifts into `core_extract.inc` are READ from build.rs (`guestcfg.py`), not listed again. libsecp v0.5.1 has
the engine's patches and defines (batch hooks, sqrt hook, SHA-256 on OpenVM's layout). The Rust the C calls
(`hooks/`): the shipped `batch_ecdsa_ovm.rs` + `msm_ovm.rs` (no hints are installed natively, so every signature takes
the direct path) and `edits.py`'s `hz_fe_sqrt`; OpenVM's SHA-256 extension is RustCrypto's compression function on the
same native-word state (core-0201's `zkvm_sha256_impl`).

Host differences, and nothing else: no rv32 flags; `serialize.h` overlaid with Core's pristine one (patches/0001's
`Serialize(int)` overload exists because `int` and `int32_t` differ on rv32 newlib, and is a redefinition on x86-64);
`cshims.c` not linked (it replaces libc's strcmp/getenv/_sbrk for the bare guest: it has its own test,
`prover/methods/guest/test-cshims.sh`); `stubs.cpp` for three symbols on paths the guest never runs (SSE4 SHA-256,
key recovery, ElligatorSwift), each aborting if reached.

## Passes

| | oracle | what |
|---|---|---|
| `differential.py` | Python references written from the protocol rules | numeric exports (subsidy, retarget incl. SetCompact/GetCompact on any nBits, chain work, merkle root + CVE-2012-2459 flag through the engine's D64 SHA path, MTP, check_pow on re-targeted real headers, the header rules bad-diffbits / time-too-old / bad-version), and transactions (random, then mutated) through 12 parsing exports: counts, sums and their saturation, coinbase shape, txid / wtxid (the RAW_TXID fast path) / has-witness, weight, legacy sigops, finality, prevout txids, BIP34, the indicated height; bytes the reference parser refuses must kill the child (MiniReader's trap or Core's throw) and bytes it accepts must not |
| `memsafety.cpp` (asan) | ASan + UBSan | 22 buffer-taking exports on real transactions (truncated at every prefix, bit-flipped, bytes inserted/deleted, sizes rewritten huge or non-canonical, the segwit marker/flag rewritten) and garbage, with garbage spent-coin blobs; each case in a forked child |
| `realvector.cpp` | the chain | every input of the repo's real mainnet block fixtures through `verify_input` with the flags the engine's `hz_block_flags_c` gives the block, and every header through `check_pow`; a byte-flip control that must be refused |
| `../negative_corpus.py` | the guest's own refusal | the RISC Zero era's seven in-zkVM negatives plus a bad signature, on the engine (execution, no proving) |

Positive controls: `differential.py --control <name>` puts one bug in a reference (no-clamp, subsidy-off-by-one,
no-mutation, mtp-mean, bip34-any, superfluous-witness-ok) and the run must fail; `realvector`'s byte flips; the
negative corpus's own unmodified block (must be valid).

memsafety's classes: `trapped` (MiniReader's bounds check), `threw` (Core refusing bytes with an exception) and
`asserted` (a C assert; Core only builds with assertions on) are all fail-closed: in the guest each aborts, so no proof.
Only a sanitizer report or another death is a finding.

Rounds that cover their inputs: `memsafety_rounds.sh <memsafety> <txs.hex> <out>` runs the seed list in SHARDS rounds
(round s takes seed transactions s, s+k, ...; the garbage section first in every round), each under its own timeout,
and passes only if every round printed `COVERED: shard s of k` and exited 0. A round cut by its timeout prints
`INTERRUPTED ...` with how far it got (exit 3) and fails. Defaults (ITERS=2000 as the long campaign, 96 shards, 20,000
garbage cases a round, 3 h timeout) are sized from a measured rate in the script's header (~47 cases/s a round on
hazync-coord). One `memsafety 2000 <seed>` over all 10,484 seeds is ~21.6 M cases, ~128 core-hours: the long campaign of 02-04.12.2026 cut each such round at
3 h, so its rounds never left the head of the list nor reached the garbage (engine/results/fuzz_long_3f300611, gap 1).

Results: RESULTS.md.
