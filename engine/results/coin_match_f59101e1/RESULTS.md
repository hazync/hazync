# Coin match on the released image (21.12.2026)

The coin match was the one piece of evidence `../evidence_f59101e1` did not repeat on the released image's code.
Its two stages ran in early December on beta binaries: stage B on 03.12 with main bdfa3163's hosts
(`../coin_match_stageB`), and stage A on 04.12 with `assume_state` at bdfa3163 (`../coin_match_stageA`). Here:

- **Stage B** is re-run on the hosts of the v1.0.2 release commit, whose release core image is `f59101e1`.
- **Stage A** is not re-run, because Core's UTXO dumps are gone. What was checked instead, and what a re-run takes,
  is below.

## The inputs: unchanged since the December runs

Both stages read files that the engine preparation pass on hazync-proof wrote: `state_<h>.json` in
`/var/lib/hazync-engine-prep/out` and `leaf_<h>.bin` in `/srv/bulk/hazync-engine-prep/leaves`. The pass kept its
stores across the board's restart on 15.12.2026, and the leaves at these heights are dated 27.11 to 03.12. On
21.12.2026, every one of them still had the sha256 the December runs recorded. They were read with
`nice -n 19 ionice -c3`.

| files | recorded in | equal on 21.12.2026 |
|---|---|---|
| stage A: `state_<H>.json` at the 16 heights | `../coin_match_stageA/logs/states.sha256` | **16 / 16** |
| stage B: `leaf_<h>.bin` and `state_<h>.json` at the 12 heights | `../coin_match_stageB/inputs.sha256` | **24 / 24** |

So the preparation pass's coins at these heights are byte-for-byte the ones stage A found equal to Core's. What
changes between the December runs and this one is the code that checks them.

## Stage B: the engine guest re-executes 12 mainnet blocks (21.12.2026)

**Method.** As `../coin_match_stageB`, with its `run.sh`. Each block is executed by the core guest in engine dev
mode (`HAZYNC_ENGINE_DEV=1`, metering image: every guest executed and its claims checked, nothing proved). Each is a
base step on prep's S(h-1) from the bundle. The guest's `state_<h>.json` is compared with prep's in every field but
`anchor_id` and `self_id`.

**Where.** hazync-coord, as the transient unit `coinmatch-f59-stageB2`, at nice 10 and CPUWeight 20, one block at a
time.

**The script.** `run_coord.sh` here is `../coin_match_stageB/run.sh` with two changes, both shown in its header:
- hazync-coord has no `/usr/bin/time`, so `maxrss.py` reports the host's peak memory in the same format;
- the free-space check reads `/` instead of the laptop's `/mnt/c`.

A first start with the unchanged script failed on every block with rc 127 (`/usr/bin/time` not found) before the
guest ran. It is kept as `run.out.failed-no-time` on the box and is not a result.

**Binaries.** The `libzync-hosts` artifact of the adversarial push run 50634922885 on 3c9c5e6d (tag v1.0.2),
downloaded with `gh run download`. These are the same bytes on the laptop and on the box:

| file | sha256 / id |
|---|---|
| `host_m` | `c768e41dea338e08e3f089fca10b754a2879e7a5bd3328ade3f2faf4bf060a40` |
| `hzengine` | `89251783690fee898a91f1944190eef1297f3b3d538e89cf4a040445689a7b36` |
| core-meter image (`host_m method-id`, `ids.txt`) | `d338add088b0ad71ecd95aed3790bc542bb589387e456d99a7b188f46742f522`, the same as `../evidence_f59101e1` |
| release core image of the same artifact (`ids.txt`) | `f59101e1cd98679ece7a9a46b04de150fb7d5e891855b6fa9986869fb8b66ecb`, key pin `69ed5f10…` |

The core-meter image is the release core guest built with `bench-noverify`, so it runs the guest without the final
proof check. In `ids.txt` its `vm` hash (`00e00077…`) is the release core's.

**Results.**

| block | guest outcome | fields compared | result | wall here | wall 03.12 (laptop) | host maxrss (kB) |
|--:|---|--:|---|--:|--:|--:|
| 170 | accepted | 21 | MATCH | 26.5 s | 40.9 s | 12,032 |
| 1,000 | accepted | 21 | MATCH | 26.3 s | 39.8 s | 12,032 |
| 100,000 | accepted | 21 | MATCH | 28.9 s | 41.1 s | 12,032 |
| 200,000 | accepted | 21 | MATCH | 42.6 s | 60.9 s | 12,732 |
| 270,000 | accepted | 21 | MATCH | 43.8 s | 61.3 s | 16,064 |
| 280,000 | accepted | 21 | MATCH | 37.3 s | 52.0 s | 12,032 |
| 290,000 | accepted | 21 | MATCH | 47.8 s | 65.3 s | 24,452 |
| 300,000 | accepted | 21 | MATCH | 36.3 s | 53.0 s | 12,032 |
| 400,000 | accepted | 21 | MATCH | 101.9 s | 133.2 s | 47,156 |
| 481,824 | accepted | 21 | MATCH | 107.1 s | 142.2 s | 53,512 |
| 500,000 | accepted | 21 | MATCH | 109.9 s | 145.4 s | 54,332 |
| 550,000 | accepted | 21 | MATCH | 113.6 s | 148.6 s | 51,732 |

**12 / 12 blocks: the guest accepted (rc 0) and its state equals prep's in all 21 compared fields.** `anchor_id` and `self_id` differ on every block, as they must: a leaf is a base step, so its chain starts at its own anchor, and `self_id` here is the metering image's, where prep stamps zero. The same was true on 03.12.

`maxrss` is the host process's own peak, as in the old run, not the engine's. The two runs measure it with different
tools, so compare it only roughly. Raw output: `run.out`.

## Stage A: not re-run; what it would take

Stage A compared those 16 state files with Core v31.1's `dumptxoutset <file> rollback=H`, made by a throwaway pruned
node that synced from hazync-coord's node over P2P. The node and its 16 dumps were deleted after 04.12.
`/root/coinmatch` keeps only the scripts, the logs, the checker's header and tracked-coin inputs (355 MB) and copies
of the state files.

**What still holds.** The 16 state files are unchanged (above). The 04.12 result, 16 / 16 MATCH with each checker
`hash_serialized_3` equal to Core's `txoutset_hash`, is therefore a statement about the same coins the preparation
pass holds today.

**What changed.** The checker. Between bdfa3163 and 3c9c5e6d, `zapps/assume/src` and
`zapps/assume/examples/assume_state` are unchanged. Only the CLI (`zapps/assume/cli/src/main.rs`) and lockfile versions
differ. But its path dependency `swiftsync-verify` changed in 29 files, so the checker at v1.0.2 has not been run
against Core's coins.

**A re-run needs Core's dumps again.** The node was synced from nothing to each height in turn. The 04.12 run's
`dump.log` gives its size:

| | 04.12 run |
|---|---|
| node sync, genesis to 550,002, throttled (nice 19, idle IO, `-par=2`) | 11,983 s of sync, 3.6 h in all with the dumps |
| the 16 dumps | 12.8 GB together, the largest 2.62 GB (500,000) |
| the node's own disk (`-prune=4000`, chainstate at 550,000) | not recorded; about 4 GB of blocks plus the chainstate |

That is roughly 20 to 25 GB at peak if the dumps are kept until checked, inside hazync-coord's 322 GB free. It uses
only a new throwaway datadir. It never uses `rollback` on hazync-coord's own node or on hazync-proof's node. It was
not started, because a new node sync was outside what this run was asked to do.
