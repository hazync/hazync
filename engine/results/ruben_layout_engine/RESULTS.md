# Ruben's tree-less layout vs the coin log, on the engine (05.12.2026)

Committed 21.12.2026 from my local copy of the run. Execute-mode measurements only, no GPUs rented. Engine = OpenVM v2.1.0, CPU `hzengine` of release
v1.0.0-beta.2 (`hazync-engine-x86_64-linux-gnu`, sha256 83be7c44...; the engine host is unchanged between beta.2 and
main). Code: branch `exp/ruben-aggregate` (from origin/main 3e01899d; commits d3ec9858, 0eb739a2, 0b80ad2a; the branch was
deleted on 20.12.2026 and its code was never merged). Raw data: `raw/` beside this file (base.tsv, ruben.tsv, bench.out, v962.out, check.out,
loc_*.txt, ENGINE_IDS_and_hashes.txt). Runs on hazync-coord, `/root/ruben-exp/`.

Two numbers per run, both from `hzengine execute`:
- **instructions** = executed RISC-V instructions (the "cycles" asked for);
- **cost** = OpenVM's metered cost (trace cells by chip; what segmentation and, roughly, proving work follow).
They disagree a lot here: SHA-256 is cheap in instructions and dear in cost (the trie: 33 M instructions, 2.9 G cost),
the ECMH is the other way round. Both are reported; cost is the better proxy for proving time.

## The two images

Both built in the reproducible container from the same commit (`reproduce/engine-ids.sh`, IMAGES="core-meter
core-meter-ruben", metering images, bench-noverify), so the only difference is the guest feature `exp-ruben`:

| image | id | what |
|---|---|---|
| core-meter | 368a2188... | the product core guest as on main (coin log + live-coin ECMH + counting trie) |
| core-meter-ruben | 41c89673... | the same, but the coin log's opening/flip and appends are REMOVED from the aggregate and replaced by a second ECMH over positions |

Ruben's variant (agg_lite.rs, `#[cfg(feature = "exp-ruben")]`): the data ECMH is the product's existing live-coin
ECMH (utxohash, profile bit 6: + every coin that outlives its block, - every earlier coin spent), unchanged. Added: a
positions ECMH, + each append's position (n, n+1, ...), - each spent coin's position as the prover names it. The host
(`HZ_EXP_RUBEN=1`) sends only `[k, (lo, hi) x k]` (no sibling hashes) and appends the position hints after the data
hints. Position record = "RUBENPOS" || u64 LE || zeros, the same try-and-increment map as the data ECMH. Every
script/transaction/header/BIP30/trie check is identical; chunks are byte-for-byte the same code (chunk instructions
differ by 59-209 out of 3-424 M per block: layout noise). Not a product: the positions ECMH is logged, not committed
(16 words), and positions are bound by nothing in-block (that is the design: a later whole-set check binds them).

Inputs: block files from the local node (`prover/tools/mkblock.py` + `pick.py fix-block`), the era route
(`libzync-hints`, then `engine-export`; cost-sized chunks, at most 16; modelled coin log around each block from
`/root/era-agent/txcounts.txt`, k = 1.64, seed fixed), product host built at the branch commit. Exactly COINLOG.md §7's
ten blocks. Every aggregate re-executed with `--log`: no `INVALID`/`REJECT` in any of the 20 (check.out); the data ECMH
ends on the same point in both variants for every block.

## 1. Core cost per block (chunks + trie + aggregate)

Instructions (execute-mode cycles), millions:

| block | chunks | trie | agg coin log | agg Ruben | block coin log | block Ruben | change |
|---|---|---|---|---|---|---|---|
| 170,060 | 3.1 | 0.8 | 2.0 | 2.1 | 5.9 | 6.0 | +1.10% |
| 650,000 | 424.0 | 75.9 | 64.0 | 60.5 | 563.9 | 560.4 | -0.62% |
| 692,261 | 360.4 | 75.9 | 65.5 | 70.7 | 501.8 | 506.9 | +1.02% |
| 700,000 | 329.1 | 73.0 | 58.4 | 62.8 | 460.5 | 464.9 | +0.95% |
| 750,000 | 336.3 | 80.6 | 65.7 | 73.6 | 482.6 | 490.5 | +1.65% |
| 800,000 | 345.9 | 64.9 | 66.1 | 78.8 | 476.8 | 489.6 | +2.67% |
| 850,000 | 342.9 | 77.0 | 68.6 | 74.5 | 488.5 | 494.4 | +1.22% |
| 900,000 | 230.8 | 33.3 | 35.1 | 35.9 | 299.2 | 300.0 | +0.29% |
| 962,000 | 369.8 | 33.1 | 45.6 | 44.6 | 448.4 | 447.4 | -0.22% |
| 970,000 | 356.5 | 25.2 | 37.4 | 35.8 | 419.1 | 417.5 | -0.38% |
| **10 blocks** | | | | | **4,146.8** | **4,177.8** | **+0.75% (Ruben dearer)** |

OpenVM metered cost, millions:

| block | chunks | trie | agg coin log | agg Ruben | block coin log | block Ruben | change |
|---|---|---|---|---|---|---|---|
| 170,060 | 136.1 | 67.2 | 117.1 | 114.5 | 320.5 | 317.8 | -0.84% |
| 650,000 | 18,538.5 | 7,258.7 | 4,275.4 | 3,132.3 | 30,072.6 | 28,929.5 | -3.80% |
| 692,261 | 15,998.1 | 7,223.1 | 4,093.4 | 3,683.5 | 27,314.7 | 26,904.7 | -1.50% |
| 700,000 | 15,545.3 | 7,003.7 | 3,650.7 | 3,252.6 | 26,199.7 | 25,801.5 | -1.52% |
| 750,000 | 15,176.8 | 7,692.8 | 4,009.8 | 3,840.8 | 26,879.4 | 26,710.3 | -0.63% |
| 800,000 | 15,351.5 | 5,969.5 | 3,858.3 | 4,124.6 | 25,179.3 | 25,445.7 | +1.06% |
| 850,000 | 15,121.2 | 7,314.6 | 4,286.9 | 3,895.1 | 26,722.7 | 26,331.0 | -1.47% |
| 900,000 | 10,939.9 | 3,100.9 | 2,240.5 | 1,886.2 | 16,281.4 | 15,927.0 | -2.18% |
| 962,000 | 16,400.9 | 2,876.8 | 2,870.9 | 2,441.5 | 22,148.5 | 21,719.1 | -1.94% |
| 970,000 | 15,620.0 | 2,129.8 | 2,358.3 | 1,978.5 | 20,108.1 | 19,728.3 | -1.89% |
| **10 blocks** | | | | | **221,226.7** | **217,814.8** | **-1.54% (Ruben cheaper)** |

(chunks and trie are the coin-log run's; Ruben's are equal to within 0.0001%.)

**How much of each block the coin log is.** Derived, not a separate run: coin log = agg(coin log) - agg(Ruben) +
the positions ECMH, where the positions ECMH = position records x the per-element figure of §2 (89,600 cost / 1,740.8
instructions per addition). That figure is a measurement, its use per block is a model.

| block | position records (appends + spends) | positions ECMH, cost | coin log, cost | % of block cost | coin log, instr | % of block instr |
|---|---|---|---|---|---|---|
| 170,060 | 127 | 11.4 M | 14.1 M | 4.4% | 0.2 M | 2.6% |
| 650,000 | 11,602 | 1,039.5 M | 2,182.6 M | 7.3% | 23.7 M | 4.2% |
| 692,261 | 13,139 | 1,177.3 M | 1,587.2 M | 5.8% | 17.8 M | 3.5% |
| 700,000 | 12,183 | 1,091.6 M | 1,489.8 M | 5.7% | 16.8 M | 3.7% |
| 750,000 | 14,029 | 1,257.0 M | 1,426.0 M | 5.3% | 16.5 M | 3.4% |
| 800,000 | 14,213 | 1,273.5 M | 1,007.2 M | 4.0% | 12.0 M | 2.5% |
| 850,000 | 13,529 | 1,212.2 M | 1,604.0 M | 6.0% | 17.6 M | 3.6% |
| 900,000 | 6,265 | 561.3 M | 915.7 M | 5.6% | 10.0 M | 3.4% |
| 962,000 | 4,324 | 387.4 M | 816.8 M | 3.7% | 8.5 M | 1.9% |
| 970,000 | 2,920 | 261.6 M | 641.4 M | 3.2% | 6.7 M | 1.6% |
| **10 blocks** | 92,331 | **8,273 M** | **11,685 M** | **5.3%** | **130 M** | **3.1%** |

What it says:
- **The two layouts cost about the same per block.** Ruben's is 1.5% cheaper in cost and 0.75% dearer in
  instructions over the ten blocks; per block -3.8% to +2.7%. The coin log (opening + flip of each spend, appends,
  reading the sibling witness) is ~5% of a block's cost (3-7%) and ~3% of its instructions; the positions ECMH that
  replaces it costs ~70% of that in cost and ~125% of it in instructions (one ECMH addition is ~1,741 instructions vs a
  handful of SHA compressions per tree level).
- Ruben is dearer exactly where a block creates many coins (800,000: 10,692 appends; 750,000): an append costs the coin
  log almost nothing (amortised tree growth) but costs the positions ECMH a full addition. He is cheaper where spends
  dominate (650,000: 8,725 spends, -3.8%).
- **The counting trie is a far bigger line than the coin log**: 11-29% of block cost on these blocks (trie proof
  2.1-7.7 G). "No tree in the core" in the strong sense (also no trie) would change the block by -12.5% to -29%
  (cost; 10 blocks -24.4%) and -6% to -15% (instructions; -12.3%). Upper bound on that saving: the aggregate still
  hashes the trie update list in this run.
- Against COINLOG.md §7 (RISC Zero, coin log v2 vs design B SwiftSync: +2.1%): on the engine the coin log vs Ruben's
  ECMH pair is -1.5% / +0.75% the other way round, the same order of magnitude. Not directly comparable (design B
  had a hints file, not a positions ECMH; another prover).

## 2. Per-height check cost for Ruben's design

**One ECMH addition in the guest** (mode 77 of the exp-ruben image: n records added to the ECMH with host hints,
nothing else; per element = (run(n) - run(0)) / n; bench.out):

| records | n | cost | instructions | per element: cost | per element: instr |
|---|---|---|---|---|---|
| (empty) | 0 | 3,303,137 | 82,808 | | |
| position records | 1,000 | 93,741,748 | 1,839,892 | 90,439 | 1,757 |
| position records | 100,000 | 8,963,351,436 | 174,163,043 | **89,600** | **1,740.8** |
| SHA-256(i) records (record hashed in-guest, 1 short SHA extra) | 100,000 | 11,265,963,928 | 211,265,779 | 112,627 | 2,111.8 |

So one ECMH addition of a 32-byte record (a coin leaf, or a position) = **89,600 cost / 1,741 instructions**; a short
SHA-256 in front of it adds ~23,000 cost / ~371 instructions. Average hint 68.3 bytes (ctr ~1.0).

**Checking the UTXO set at 500,000** (59,949,466 coins, engine/results/coin_match_stageA/logs/check.log). MODEL:
coins x the per-element figure; it assumes the coin record and the position are already 32-byte values in the input.

| what the check does per coin | total cost | total instructions |
|---|---|---|
| data ECMH only (UTXO set vs summed data ECMH) | 5.37 x 10^12 | 1.04 x 10^11 |
| data + positions ECMH (UTXO set AND hints file) | 1.074 x 10^13 | 2.09 x 10^11 |
| + hashing each coin to its leaf in-guest (modelled as 2 short SHA-256, from the SHA(i) row) | 1.35 x 10^13 | 2.53 x 10^11 |

**GPU time on one RTX PRO 6000 (MODEL).** Rate: the same proof's measured execution and wall time.
engine/results/proving_variance (04.12.2026, RTX PRO 6000 Blackwell Workstation Edition, pod h6xkntgg1kh9sv,
run ws-1-x10, release v1.0.0-beta.2, image b65280b6, block 962,000): the leaf proofs (4 chunks + trie, proved
concurrently on the one card) took **32.26 s mean over 10 proofs** (timings.tsv, leaves_s). The SAME export, executed
here under the same release keys (v962.out, every journal identical to the export's): 19,197,134,639 cost and
400,789,823 instructions. Rate = **595 M cost/s = 12.4 M instructions/s** on that card.

| check | by cost | by instructions |
|---|---|---|
| data ECMH only | 2.5 h | 2.3 h |
| data + positions ECMH | **5.0 h** | 4.7 h |
| + in-guest leaf hashing | 6.3 h | 5.7 h |

At the card's $2.79/hr: ~$14 for data + positions (model). Labelled a model because: the rate is from block proofs
(signatures, SHA) and the ECMH workload has another chip mix; the two proxies agree within 7%, which suggests the mix
does not move it much. Not included: aggregating ~10^4 segment/leaf proofs into one (the 962,000 aggregate was another
15.7 s on top of 32.3 s of leaves); the input (60 M coins plus ~68 B of hint per ECMH element, ~8 GB of hints for both
ECMHs) has to be streamed across many proofs; and the hints themselves (one modular square root per element on the
host, Python here took ~25 s per 100k).

## 3. Audit size (lines inside the core guest)

Method (experimental/ruben-aggregate/loc_audit.py, on the ENGINE guest as assembled by engine/guest/assemble.sh from
origin/main): a line counts if it is not blank, not comment-only, not in a `#[cfg(test)]` module. Shared libzync files:
only top-level items REACHABLE from the guest (roots: what the guest's sources name as `module::item` or `use
crate::module::{..}`, closed over identifiers inside reached items; host-only `cfg(not(target_os = "zkvm"))` items
skipped). Guest files: lines gated by the feature, plus the named un-gated blocks below.

| part | where (non-comment lines) | lines |
|---|---|---|
| **Coin log only** | coinlog_forest.rs: Spend, LogError, update, update_one, shape_ok, apply, decode_witness (149); coinlog.rs: IV_SPENT, parent, spent, spent_w (18); agg_lite.rs: LOG_WITNESS + set_log_witness (2) and the decode/sort/apply block (15); main.rs: the witness read (7) | **~191** |
| shared hashing (coin log AND trie) | coinlog.rs: IV_NODE (64-entry IV table), compress_w/compress_blk (OpenVM SHA glue from coinlog_ovm.py), parent_w, parent_blk, w_of, h_of, spender, H, W | 112 |
| **Counting trie** | ttree.rs reachable items (456); main.rs `feature = "trie"` (94: modes 17/19/20, trie_lists); agg_lite.rs `feature = "trie"` (162) | **712** |
| **Live-coin ECMH** (the data ECMH Ruben needs anyway) | swiftsync.rs (104); agg_lite.rs `feature = "utxohash"` (5) | **109** |
| **Ruben's additions** | swiftsync.rs ACC2/add2/sub2/report2 (15); agg_lite.rs positions block + exp_pos_rec (19) | **~34** |

(the mode-77 benchmark, 23 lines in main.rs, is not part of the layout and not counted.)

So: the coin log is ~191 lines of its own (+112 of hashing it shares with the trie); Ruben's core layout needs ~143
(the existing 109-line ECMH + ~34). Swapping one for the other saves ~50-60 lines in the core guest. Dropping the
trie too (the strong "no tree in the core") removes another 712 + 112 = 824. Not counted, on either side: the ECMH's
dependence on the secp256k1 field/point code (batch_ecdsa_ovm.rs / Acc, shared with signature batching), and
**Ruben's separate lookup proof** (the whole-set check at height h), which does not exist yet: a new guest, small by
itself (parse coins, hash, ECMH-sum, compare), but its own audit surface and its own image.

## Caveats

- Execute-mode only. Proving time per block was not measured; cost is the better proxy, instructions disagree with it
  in sign here (Ruben -1.5% cost, +0.75% instructions).
- The coin log is modelled around each block (as COINLOG.md §7 and the era benchmark): real spend ages via txcounts,
  not the real mainnet log. Its witness size, and so its cost, depends on that model.
- The "coin log share" column is derived (agg difference + modelled positions ECMH), not a third run without any coin
  accounting.
- Ruben's variant does not commit the positions ECMH (16 words) and keeps everything else of the product (utxo_value
  accounting, trie, block forest). Positions are prover-named and unbound per block, as in the design.
- §2 is a model on top of measured per-element and per-second figures; it ignores aggregation and I/O.
- hazync-coord was heavily loaded (load 40-75 from other jobs) during the runs: that affects wall times only, never
  instruction counts or cost (deterministic).
