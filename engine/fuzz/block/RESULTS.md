# Results: block-level differential, first campaign (03.12.2026)

Laptop (WSL2, 8 GB RAM, 16 threads), nice 10-15, alongside other work. Reference binaries: the `libzync-hosts`
artifact of main bdfa3163 (`host_m` sha256 502dfe52..., `host_reg` d90b0832..., `hzengine` 83be7c44..., metering images
`core-meter` 4a8b6fd5 and `core-regtest-meter` f95b61db). Bitcoin Core 28.0 from bitcoin-28.0-x86_64-linux-gnu.tar.gz,
sha256 7fe294b0...a82fbc (the value .github/workflows/adversarial.yml checks). Native guests built from this branch by
`build.sh` on an engine base (`engine/guest/base.sh`).

## Faithfulness (faithful.sh, TEE mode: every execution on hzengine AND natively)

Final native build (this branch's sources; guest-regtest sha256 f835ba64..., guest-mainnet cf0ef458...):

| workload | executions | equal (outcome, exit code, journal bytes, panic site, guest log) |
|---|---:|---:|
| coin_match_stageB: mainnet 170, 1,000, 100,000, 200,000, 270,000, 280,000, 290,000, 300,000, 400,000, 481,824, 500,000, 550,000 | 114 | 114 |
| core-rules rig, 97 cases vs Bitcoin Core 28.0 (incl. its 232-block genesis base) | 1,337 | 1,337 |

The rig itself (verdicts from the real engine, as CI reads them): 97 / 97 AGREE. Stage B: every block rc 0.

Earlier builds, kept because they shaped the build:
- a bump allocator that never reclaims (first build): block 400,000's two signature-heavy executions (1,704 deferred
  signatures) ran the 32-bit process out of address space natively (OpenVM's host fallback allocates a BigUint per
  field operation); 11 / 13 equal. Fixed by the quarantined recycling in platform/src/lib.rs; 13 / 13 since.
- before `__assert_fail` was routed through the guest's abort() (the build the campaign below ran, sha256 a003d3b0...):
  rig 1,336 / 1,337. The one difference: case `cb_missing` (a block with no coinbase) trips Core's
  `assert(i < m_coins.size() ...)` in `HzCoinsView::AccessCoin` (core_tx_rules.cpp:63) in both; the engine guest ends
  through newlib -> abort() -> `panicked at src/main.rs:454` ("C abort()"), the native one raised SIGABRT from glibc.
  Same refusal, different panic site. (Note: on the guest this refusal is a C assert, fail-closed, not a named reason.)

## Comparator controls

| control | cases | findings |
|---|---:|---|
| none (seed 2) | 30 | 0 |
| `FUZZ_CONTROL=verdict` (Core's first verdict inverted) | 30 | 13 CORE-ACCEPT-GUEST-REJECT, 14 CORE-REJECT-GUEST-ACCEPT, 1 HOST-REFUSED |
| `FUZZ_CONTROL=coins` (one of Core's created coins dropped) | 30 | 16 COINS-DIFFER (of 17 Core-accepted blocks; the 17th not investigated) |

## Campaign (fuzz.py, 3 workers x 3 hours, seed 11)

| | |
|---|---:|
| cases | 24,458 |
| blocks decided by both | 32,476 |
| Core accepted / rejected | 16,807 / 15,669 |
| of these judged in proposal mode (see below) | 216 |
| cases carrying a lie about a spent coin (Core-valid block, guest refused, as it must) | 545 |
| both reject, the host refused before the guest | 90 |
| **disagreements (any kind)** | **0** |
| harness errors (generator edge cases, fixed after the run) | 2 |

Core's verdicts covered 30 kinds: bad-txns-inputs-missingorspent 4,085, bad-witness-merkle-match 1,734,
bad-txns-inputs-duplicate 1,115, bad-txns-nonfinal 940, block-validation-failed (scripts) 725, bad-blk-sigops 597,
bad-txnmrklroot 491, bad-txns-duplicate 464, bad-txns-BIP30 447, bad-txns-premature-spend-of-coinbase 431,
bad-witness-nonce-size 390, bad-cb-length 376, bad-cb-amount 366, bad-txns-vout-empty 361, bad-cb-height 342,
bad-version 341, bad-blk-weight 324, bad-txns-in-belowout 278, bad-txns-txouttotal-toolarge 250, time-too-old 217,
high-hash 216, bad-blk-length 212, decode-failed 192, bad-cb-multiple 175, bad-txns-vout-negative 172,
bad-txns-vout-toolarge 140, unexpected-witness 128, prev-blk-not-found 116, bad-diffbits 44. Each of the 26 mutators
was drawn 1,388-1,662 times; 1,417 cases cut chunks by input count (2-5 chunks, transactions of 20-300 inputs).
Every block both accepted had its coin list (spent keys; created keys with value and spent flag) equal to Core's
UTXO answers, and `utxo_value` equal to Core's `total_amount`.

After the run, the final native build (assert routing, the two generator fixes): 400 cases, 505 blocks (seed 12), 0
disagreements, 0 harness errors.

### A referee artifact found and handled (not a guest finding)

A first 18-minute run (seed 10, 921 cases) reported 5 CORE-ACCEPT-GUEST-REJECT, all from the mutation "commitment
with an empty coinbase witness": `submitblock` REPAIRS such a block before validating it (rpc/mining.cpp,
UpdateUncommittedBlockStructures adds the 32-byte zero nonce), so Core judged other bytes than the guest got. On the
bytes themselves Core says `bad-witness-nonce-size`, which is what the guest said (`fuzz.py replay` of w2_000162:
`bad-witness-nonce-size (proposal)`, guest refused with `core-reject: bad-witness-nonce-size`). Such blocks are now
judged by `getblocktemplate` proposal mode on their own bytes (PoW checked first, as proposal skips it).

## Not covered

- The mainnet BIP30 exceptions (91,842 / 91,880) and anything height-gated above regtest's activation heights:
  regtest activates BIP65/66/CSV at 1 and segwit at 0 (BIP34 at 110 as the rig).
- `time-too-new` (no clock in the guest; left out on purpose, CONSENSUS_RULES.md).
- Proofs: dev mode on the metering image skips in-guest verification of child proofs; this tests the guest's decisions.
- Lies are about the coin data the host hands the guest; forged hints, chunk journals and trie witnesses are not
  generated (the host builds them honestly).
- Taproot script paths, multisig and annexes are not generated (the rig has fixed cases for them).
