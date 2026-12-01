# A1 preparation: the signet linear chain, executed in dev mode (30.11.2026)

Before renting a pod for run A1 (the signet tip followed for a day, `coordinator/tip_signet_a1.sh`), I executed the
chain the run proves on two real signet blocks from prep's bundles, on hazync-coord, with no proofs
(`HAZYNC_ENGINE_DEV=1`, the core-signet metering image 0485a347, the release CPU hzengine 2f7f2656, the signet host
db46b47b built at f959f814 by that commit's `prover/build-release.sh cpu` with `HOST_NETWORK=signet` (an option dropped when build-release.sh became the reproducible release build, 01.12.2026; a signet host is now `cd prover && HAZYNC_LIBZYNC=1 HAZYNC_NETWORK=signet cargo build --release --locked -p host`, never a release asset); CPUs 8-15, nice 10).
`run.sh` is the script, `evidence.txt` the lines it printed.

| block   | how                                                                 | result | host total | step kind (times.tsv) |
|---------|---------------------------------------------------------------------|--------|-----------:|-----------------------|
| 325,998 | anchored: `HAZYNC_LEAF_BUNDLE=leaf_325998.bin`, a base step on prep's S(325,997) | rc 0 | 71.8 s | base |
| 325,999 | chained: the same, plus `HAZYNC_LEAF_PREV=` 325,998's output         | rc 0   | 101.7 s    | recursive ("verifies prev") |
| 326,000 | refusal: 325,998's output offered as the chain before 326,000 (a gap) | panic, rc 101 | - | - |
| 325,999 | refusal: 325,998's output with one journal byte changed              | panic, rc 101 | - | - |

What the states say (compared on the box):

- 325,999's state has the same `anchor_id` as 325,998's: the chained block continued the anchored chain rather than
  starting a new one.
- Both states equal prep's own `state_325998.json` / `state_325999.json` in every field but `anchor_id` (where the
  chain starts) and `self_id` (the metering image here). The guest's undo hash equalled the host's for both blocks.

Of each block's time, 66.2 s and 94.5 s went to the signature hints pass (every chunk executed once in collect mode,
CPU); the aggregate's dry collect, the trie and the chunk executions took the rest. These are dev-mode CPU executions on
a shared box, not proving times: the run measures those on the GPU.

Not tested here: proofs and the pinned check. Dev mode proves nothing, and the metering image skips in-guest
verification of children (BENCH_NOVERIFY), so the recursive step's check of the previous proof, `hzengine pack` and
`verify-any` under pin 96442cac... run for the first time on the pod. The selftest (`tip_engine.py selftest`) covers the scripts around them
with a fake host and hzengine.
