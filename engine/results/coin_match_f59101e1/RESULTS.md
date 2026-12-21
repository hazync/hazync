# Coin match on the released image (21.12.2026)

The coin match was the one piece of evidence `../evidence_f59101e1` did not repeat on the released image's code.
Its two stages ran in early December on beta binaries: stage B on 03.12 with main bdfa3163's hosts
(`../coin_match_stageB`), and stage A on 04.12 with `assume_state` at bdfa3163 (`../coin_match_stageA`). Here:

- **Stage B** is re-run on the hosts of the v1.0.2 release commit, whose release core image is `f59101e1`.
- **Stage A** is re-run with a new throwaway Core node and `assume_state` built at the v1.0.2 commit.

**Both stages: every result MATCH. Stage A 16 / 16, stage B 12 / 12.**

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

## Stage A: prep's states against Bitcoin Core's UTXO set (21.12.2026)

**Method.** As `../coin_match_stageA`, with its two drivers. The copies in `stageA/` differ only in the work folder,
and for the dump driver the RPC port (28372), plus a header line.

**Core's side.** A new throwaway Core v31.1.0 node, with its own pruned datadir (`-prune=4000`) under
`/root/coinmatch-f59/a/node`. It synced from hazync-coord's node over P2P (`-connect=127.0.0.1`) to H+1 for each
height in turn, went offline, and wrote `dumptxoutset <file> rollback=H`. It ran throttled, as in December: nice 19,
idle IO, `-par=2`. Rollback was only ever used on this throwaway node.

**Our side.** `assume_state` (`zapps/assume/examples`), built with `cargo build --release --locked` from a fresh clone
at 3c9c5e6d (tag v1.0.2). Its sha256 is `c902dd0b246881815255b810ea1e6c056cffcf7e16b4fde4335a438577866bee`. For each H
it computes the ECMH of Core's coins and compares it with prep's `live_hash` in `state_<H>.json`. It also computes
Core's `hash_serialized_3` from the same file, which is checked against Core's own `txoutset_hash` (the parse check).

**The inputs.** The 16 state files are the ones checked above (their sha256 equals both the 04.12 record and
hazync-proof's files today: `stageA/logs/states.sha256`). The headers and BIP30-tracked lists are 04.12's
`inputs_multi.py` outputs, reused: `scripts/libzync/assume_inputs.py` and `utreexo_ref.py` are unchanged between
bdfa3163 and 3c9c5e6d. Their sha256s are in `stageA/logs/inputs.sha256`.

**Results: 16 / 16 MATCH.**

| H | result | coins (= Core coins_written) | value (sat) | tracked live / listed | hash_serialized_3 = Core txoutset_hash | check s |
|--:|---|--:|--:|--:|---|--:|
| 50,000 | MATCH | 41,531 | 250,000,000,000,000 | 0 / 0 | `82bc9853…1793` yes | 0.39 |
| 91,880 | MATCH | 63,189 | 459,390,000,000,000 | 0 / 0 | `f1ae3896…46b9` yes | 0.46 |
| 100,000 | MATCH | 71,888 | 499,990,000,000,000 | 0 / 0 | `c10e49b7…9a06` yes | 0.49 |
| 150,000 | MATCH | 1,127,181 | 749,989,998,999,999 | 21 / 21 | `c9c0a392…436a` yes | 1.77 |
| 174,000 | MATCH | 1,468,699 | 869,989,032,815,376 | 101 / 101 | `8830464d…3d17` yes | 2.21 |
| 200,000 | MATCH | 2,318,056 | 999,988,998,361,183 | 62 / 62 | `8cb879bd…0410` yes | 3.09 |
| 227,931 | MATCH | 4,027,633 | 1,094,813,980,751,183 | 57 / 57 | `95d74202…5a5b` yes | 5.31 |
| 250,000 | MATCH | 6,802,755 | 1,149,986,480,131,183 | 44 / 44 | `dd8e8cfd…649c` yes | 8.83 |
| 300,000 | MATCH | 10,852,334 | 1,274,986,479,244,827 | 39 / 39 | `0e99cf24…1cf6` yes | 13.93 |
| 350,000 | MATCH | 18,094,255 | 1,399,986,477,136,098 | 36 / 36 | `65de933b…967b` yes | 23.47 |
| 363,725 | MATCH | 21,192,631 | 1,434,298,976,681,190 | 36 / 36 | `be688ca7…68f9` yes | 27.92 |
| 400,000 | MATCH | 34,820,275 | 1,524,986,113,306,633 | 36 / 36 | `713707b7…b1e8` yes | 44.30 |
| 450,000 | MATCH | 44,997,700 | 1,612,484,859,894,561 | 35 / 35 | `f95afef2…d364` yes | 57.64 |
| 481,824 | MATCH | 51,164,548 | 1,652,264,859,356,305 | 33 / 33 | `d61db414…0e77` yes | 67.88 |
| 500,000 | MATCH | 59,949,466 | 1,674,984,858,620,507 | 33 / 33 | `045337ea…e57c` yes | 78.24 |
| 550,000 | MATCH | 50,067,846 | 1,737,482,982,924,471 | 31 / 31 | `4f66b94d…d2ff` yes | 65.90 |

Every column of every row is identical to the 04.12 run's (`../coin_match_stageA/logs/check.tsv`): coins, value,
tracked coins, both hashes, and the sha256 of each Core dump file. Core wrote byte-identical snapshots, and the v1.0.2
checker reads them as the beta.2 one did.

**Time and disk.**

| | 21.12.2026 |
|---|---|
| wall, first sync to `ALL CHECKED` | 14:32:58 to 17:47:58 CET, 3 h 15 min |
| node sync, summed over the 16 heights | 10,996 s |
| the 16 dumps | 535 s |
| the 16 checks | 401.8 s |
| peak size of the work folder (node + dumps + inputs + checker build; sampled every 60 s, `stageA/logs/disk.log`) | 11.68 GB |
| peak disk use on `/` above the start | 10.59 GB |

The peak stays low because `check_driver.sh` deletes each dump as soon as it matches. Afterwards the throwaway node
(6.4 GB), the checker build and the copied inputs were deleted. `/root/coinmatch-f59/a` keeps only the drivers and
logs, and `stageA/logs/` here has the same logs.
