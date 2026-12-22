# Results: block differential on the real RV32 guest (OpenVM `hzengine`, CPU)

A1 says Core's code compiled for 32-bit RISC-V decides blocks as Core does. The block differential of
`engine/fuzz/block/` (RESULTS.md there: 79,449 cases, 105,250 blocks, 0 disagreements) tested the guest's sources built
NATIVELY for i686, with `faithful.sh` checking that build against the real engine on 1,337 rig executions and 114
stage-B executions. This campaign removes the native build from the path: every block the fuzzer generates is decided
by the guest's RV32 ELF executed by OpenVM's interpreter (`hzengine serve`, op `execute`, on CPU).

## Design

Nothing in the guest was changed and no image was built. `fuzz.py` gained `--engine` (default `native_engine.py`,
unchanged behaviour): with `--engine <hzengine>` and `--keys <core-regtest-meter>` the product regtest host
(`host_reg`) runs in engine dev mode (`HAZYNC_ENGINE_DEV=1`) on the real engine, exactly as CI's core-rules rig does
(`scripts/libzync/ci/rig.sh`). Generator, mutators, Core 28.0 referee (`submitblock`, proposal mode where submitblock
would repair the block), the per-block comparison (accept / reject; for blocks both accept, the guest's spent / created
coin list against Core's `gettxout` answers and `utxo_value` against `gettxoutsetinfo`'s `total_amount`) and the finding
kinds are the native campaign's, line for line. Like the native harness, the comparison does not include the reject
reason; `summarize.py` tallies Core's reason against the guest's `core-reject: <reason>` for information.

Why this and not the alternatives: the signet image (2834ce59) would need signet-signed blocks on a chain that
continues the real signet past its checkpoint (325,000), so the generator could not use its regtest base chain; a new
regtest or self-test build would add an image to vouch for. The regtest metering image already exists, is built by CI
from the same commit and sources as the release image, and is the one the rig's 97 cases run on.

### The image (not the release image)

From the `libzync-hosts` artifact of main 2ec927c1 (CI run artifact 17514700977), whose `ids.txt` lists both:

| image | id | features |
|---|---|---|
| release core (mainnet) | `f59101e1cd98679ece7a9a46b04de150fb7d5e891855b6fa9986869fb8b66ecb` | default |
| used here: core-regtest-meter | `fd52a30a4fdb4e35be65d55e37fb24d5243f46ca63e49a6ef1076ea3ff365dc2` | `regtest,bench-noverify` |

core-regtest-meter is NOT the release image. It is the same core guest source (`reproduce/engine-ids.sh`:
`core-regtest-meter:$C:core:regtest,bench-noverify`) with two features: `regtest` selects the network constants
(Core's regtest chainparams through `HAZYNC_REGTEST`, buried deployments at height 1 / segwit at 0, retarget 144, no
checkpoint, the regtest lineage file) and `bench-noverify` makes `env::verify` accept a child receipt without a proof
(dev mode: every guest executed and its claims checked, nothing proved). The release id is unchanged by this work
(no guest file touched; the same artifact still lists f59101e1).

Binaries (sha256): `hzengine` 89251783..., `host_reg` 7616bd7b..., `bitcoind` 28.0 5d71700b... (from
bitcoin-28.0-x86_64-linux-gnu.tar.gz, 7fe294b0..., the value adversarial.yml checks), `fuzz.py` 6421540a... (this branch, 94a61fd2).

## Where and how it ran

The build box (16 threads, 62 GB), `controls.sh` and `run.sh` here, every process under `nice -n 10` and
`taskset -c 0-7` (8 of the 16 cores). Bitcoin Core 28.0 per worker on regtest (ports 19100 + 10k), the box's own
nodes untouched. Each worker builds the 232-block base chain and the guest's anchor at its tip (a genesis run on the
real engine: about 12 minutes alone), then draws cases until its time is up. `stats.json` every 25 cases,
`cases.jsonl` one line per case, `findings.jsonl` and the case's files on any finding.

Throughput is set by the engine's CPU work, about 300 core-seconds per case: one case took 42 s with the engine's
default threads (8, on the 8 pinned cores) and 316 s with `RAYON_NUM_THREADS=1`, and six workers sharing the 8 cores
gave ~280 s per case each. So the worker count does not change the total; six workers were kept for seed diversity.
A first launch (08:28 UTC) was stopped after 12 cases for that calibration and its cases discarded (the relaunch
re-draws the same seeds from case 0).

## Comparator controls (real engine)

`controls.sh`, 15 cases each (seed 2, worker 9), on the same host / engine / image:

| control | cases | Core accepted / rejected blocks | findings |
|---|---:|---:|---|
| `FUZZ_CONTROL=verdict` (Core's first verdict inverted) | 15 | 9 / 12 | 7 CORE-ACCEPT-GUEST-REJECT, 6 CORE-REJECT-GUEST-ACCEPT (the other 2 cases carried a lie: counted `lie_refused`, as the harness does) |
| `FUZZ_CONTROL=coins` (one of Core's created coins dropped) | 15 | 9 / 12 | 9 COINS-DIFFER (every Core-accepted block) |

## Campaign: INTERIM (2.42 h of 46; still running)

`run.sh <hosts> <bitcoind> <Core src> campaign 6 101 46 0-7`: 6 workers, seeds 101-106, started 2026-12-22 09:08 UTC,
ends by itself about 2026-12-24 07:10 UTC. Numbers at 2026-12-22 11:34 UTC (`summarize.py campaign`); the controls
shared the 8 cores for all of this window.

| | |
|---|---:|
| cases | 181 |
| blocks decided by both Core and the RV32 guest | 231 |
| Core accepted / rejected | 115 / 116 |
| of these judged in proposal mode (submitblock would repair them) | 1 |
| cases splitting transactions across chunks (`HAZYNC_CHUNKS` 2-5) | 10 |
| cases carrying a lie about a spent coin (Core-valid, guest refused, as it must) | 2 |
| both reject, the host refused before the guest | 0 |
| **disagreements (any kind: verdict, coins, utxo_value, model)** | **0** |
| harness errors (generator raised before Core or the guest saw the case; not findings) | 0 |
| throughput (6 workers on 8 cores) | 75 cases / h, 95 blocks / h |

Core's verdicts, 27 kinds (bad-version counted once): accept 115, bad-txns-inputs-missingorspent 28, block-validation-failed 12,
bad-witness-merkle-match 11, bad-txns-inputs-duplicate 8, bad-txns-vout-empty 6, bad-txns-duplicate 4,
bad-txns-nonfinal 4, time-too-old 4, bad-txns-premature-spend-of-coinbase 4, high-hash 4, bad-txns-vout-negative 3,
bad-blk-length 3, bad-blk-weight 3, bad-txns-BIP30 3, bad-cb-height 2, bad-diffbits 2, bad-cb-multiple 2,
bad-blk-sigops 2, unexpected-witness 2, bad-cb-amount 2, prev-blk-not-found 1, bad-version 2, bad-cb-length 1,
bad-witness-nonce-size 1, bad-txnmrklroot 1, decode-failed 1.

Reasons (not compared, as in the native campaign): a case stacks up to three mutations and the guest's checks run in
another order than Core's (chunk executions before the aggregate's header checks), so a block both refuse often has
different first reasons; `summarize.py` prints the pairs. They are not evidence either way and are not counted.

## Not covered

As the native campaign (engine/fuzz/block/RESULTS.md "Not covered"): regtest activation heights (no height-gated rule
above them, no mainnet BIP30 exceptions), no `time-too-new`, no forged hints / chunk journals / trie witnesses, and dev
mode (child receipts accepted without a proof: this tests the guest's decisions, not the proofs). In addition: the
image is the regtest metering build, not f59101e1; the mainnet constants and checkpoint are not exercised here.

## Reproduce

    # hosts: the libzync-hosts artifact of a main commit (gh api repos/hazync/hazync/actions/artifacts/<id>/zip)
    engine/results/rv32_block_differential/controls.sh <hosts> <bitcoind 28.0> <Core 28.0 tree> <out> 15
    engine/results/rv32_block_differential/run.sh <hosts> <bitcoind 28.0> <Core 28.0 tree> <out> 6 101 46 0-7
    engine/results/rv32_block_differential/summarize.py <out>
    fuzz.py replay <out>/w<k>/cases/<name> --engine <hosts>/hzengine --host <hosts>/host_reg \
            --keys <hosts>/keys/core-regtest-meter --bitcoind ... --core-src ...   # one kept case
