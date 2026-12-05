# Whole-chain coin check, stage B: prep's leaf bundles executed by the engine guest (03.12.2026)

Each mainnet block that the live engine prep on hazync-proof wrote a leaf bundle for (HAZYNC_PREP_LEAF_AT, every
height at or below its current tip, 567,000 at the time) was executed by the core guest as a base step on prep's
S(h-1) from the bundle, in engine dev mode (`HAZYNC_ENGINE_DEV=1`: every guest executed and its claims checked, nothing
proved). The guest's output `state_<h>.json` was then compared with prep's own `state_<h>.json` in every field but
`anchor_id` (a leaf is a base step, so its chain starts at its own anchor) and `self_id` (the metering image here; prep
stamps zero). The same method as engine/results/tip_signet_a1_dev (the anchored step) and scripts/libzync/ci/chain.sh
step 2 (mainnet leaves 198..200).

## Setup

- Laptop (WSL2, 16 threads, 8 GB RAM + 16 GB swap), nice 10, one block at a time. Peak memory in use system-wide,
  sampled every 5 s: 3.6 GB; swap untouched (129 MB, as before the run).
- Binaries: the `libzync-hosts` artifact of the adversarial push run 47116331319 on main bdfa3163 (no local build):
  `host_m` sha256 502dfe52..., `hzengine` (release CPU) sha256 83be7c44..., image `core-meter` 4a8b6fd5 (`host_m
  method-id` printed METHOD_ID 4a8b6fd5..., the artifact's ids.txt line; BENCH_NOVERIFY present).
- Inputs: `leaf_<h>.bin` from /srv/bulk/hazync-engine-prep/leaves and `state_<h>.json` from
  /var/lib/hazync-engine-prep/out on hazync-proof, read one file at a time under `nice -n 19 ionice -c3`. All 24 files'
  sha256 equal the box's (`inputs.sha256`, checked after the copy).
- Run: `run.sh <hosts> <in> <work> <h>...` (this directory). Per block: `HAZYNC_LEAF_BUNDLE=leaf_<h>.bin host_m
  libzync-prove-range h h <out> leaf <out>`, then the field comparison over the union of both files' keys.

## Results

All 12 blocks: the guest accepted (rc 0; every chunk, the trie update and the aggregate EXECUTED; undo hash guest ==
host), and the guest's state equals prep's in all 21 compared fields.

| block   | txs   | inputs | chunks | guest outcome | fields compared | result | wall   |
|--------:|------:|-------:|-------:|---------------|----------------:|--------|-------:|
| 170     | 2     | 1      | 1      | accepted      | 21 | MATCH | 40.9 s  |
| 1,000   | 1     | 0      | 0      | accepted      | 21 | MATCH | 39.8 s  |
| 100,000 | 4     | 3      | 1      | accepted      | 21 | MATCH | 41.1 s  |
| 200,000 | 388   | 1,231  | 1      | accepted      | 21 | MATCH | 60.9 s  |
| 270,000 | 616   | 1,213  | 1      | accepted      | 21 | MATCH | 61.3 s  |
| 280,000 | 240   | 660    | 1      | accepted      | 21 | MATCH | 52.0 s  |
| 290,000 | 355   | 1,528  | 1      | accepted      | 21 | MATCH | 65.3 s  |
| 300,000 | 237   | 628    | 1      | accepted      | 21 | MATCH | 53.0 s  |
| 400,000 | 1,660 | 4,806  | 3      | accepted      | 21 | MATCH | 133.2 s |
| 481,824 | 1,866 | 5,192  | 4      | accepted      | 21 | MATCH | 142.2 s |
| 500,000 | 2,701 | 4,370  | 4      | accepted      | 21 | MATCH | 145.4 s |
| 550,000 | 2,748 | 5,053  | 4      | accepted      | 21 | MATCH | 148.6 s |

txs includes the coinbase; inputs are the non-coinbase inputs (the bundle's prevouts; the host's `undo: ... inputs n`
line agrees on every block). Wall = the whole host process (key load, signature-hint collect pass, the executions);
the host's own per-step times are in `evidence.txt` (times.tsv). These are dev-mode CPU executions, not proving times.

Fields compared: kind, version, tip_hash, utxo_roots, utxo_leaves, utxo_value, cum_work, height, prev_nbits, prev_time,
epoch_start, recent_times, live_set, live_hash, trie_root, smt_root, max_time, profile, block_roots, block_leaves,
lineage. Not compared: anchor_id, self_id (both differ on every block, as expected).

Comparator control (same code as run.sh): the guest's S(270,000) against prep's S(200,000) differs in 16 fields; against
prep's S(270,000) with utxo_value + 1 it differs in exactly `utxo_value`. So a MATCH is not a comparator that cannot fail.

## Files

- `run.sh` the script; `run.out` its summary lines (the first three blocks were a first invocation of the same script,
  its lines copied from the terminal; the other nine are run2's file as written).
- `evidence.txt` per block: tx/input counts, the host's DEV MODE / undo / EXECUTED / done lines, times.tsv.
- `logs/b<h>.log` the host's full output (the scratch path replaced by `$S`); `logs/guest_state_<h>.json` and
  `logs/prep_state_<h>.json` the two compared states.
- `inputs.sha256` the inputs' sha256 as the box printed them.

## Not covered

Proofs (dev mode proves nothing; the metering image skips in-guest verification of children), the recursive/chained
step, and heights above 567,000 (prep had not reached 600,000+ when this ran; those bundle heights are in
HAZYNC_PREP_LEAF_AT and can be run the same way once written).
