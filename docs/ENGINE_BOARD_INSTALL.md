# Installing the engine board (1.0.1)

How the engine board (OpenVM, engine/BOARD_ENGINE.md) goes onto a box: one installer, one config file per network,
run again for every change. Written for the 1.0.1 opening on hazync-proof, and rehearsed on signet on hazync-coord on
05/06.12.2026 (engine/results/board_signet_rehearsal). The design of reorg handling is docs/libzync/REORG.md; this page
says only what an install must get right for it.

## What the board is made of

| part | unit (mainnet names; `NAME=signet` makes `hazync-engine-signet-*`) | what it does |
|---|---|---|
| coordinator | `hazync-engine-coordinator` | the board: claims, verification (`host verify-any` under the pinned key), folds, spine, the reorg ledger rewind (REORG.md §7, §17) |
| board pass | `hazync-engine-boardprep` + `hazync-engine-boardfetch` | a leaf bundle for every block 1..X-1, paced by proving (`HAZYNC_PREP_LEAF_WINDOW`) |
| tip run | the existing prep (`hazync-engine-prep` on mainnet, installed by `install.sh`; `signet-prep` on hazync-coord) | follows the node's tip; bundles and states from X on (REORG.md §19, D1). The installer only adds its ack drop-in |
| checks | `hazync-engine-check-reorg` (5 min), `-check-proofs` (nightly), `-check-spine` (10 min, mainnet only) | REORG.md §17-§18 backstop; stored proofs still verify; the spine ends on Bitcoin's chain |
| pruner | `hazync-engine-prune-leaves` (10 min) | deletes proven bundles below the frontier: without it the board pass stops at `LEAF_WINDOW` bundles for good |
| node tip | `hazync-node-tip` (mainnet: the existing one) | the node's height in a file the coordinator (user `hazync`) can read |
| offsite | `hazync-engine-offsite-{proofs,spine}{,-b2}` (mainnet only) | R2 + B2 copies under `proofs-f59101e1/`, `spine-f59101e1/`, 6 blocks deep (REORG.md §9) |

Not installed by it: nginx / `api.hazync.org` (a separate, public step), the sponsor bot, Coin check, workers. On
hazync-proof the last two board parts were added by hand on 19.12.2026, from units in
[`coordinator/deploy/engine/`](../coordinator/deploy/engine/) and drop-ins in
[`coordinator/deploy/dropins/`](../coordinator/deploy/dropins/):

| part | unit | what it does |
|---|---|---|
| sponsorship | `hazync-engine-sponsor-bot` (+ `.timer`, every 5 min after a run ends); the coordinator's `btcpay`, `sponsor-bot`, `sponsor-open` drop-ins | proves paid sponsorships on rented GPUs (engine pods, `HAZYNC_SPONSOR_ENGINE=1`), caps $50/run, $10/hr, 4 pods; its own unit, because the old one `Requires=` the retired coordinator |
| Coin check | `hazync-engine-zync-serve` (127.0.0.1:8601), `hazync-engine-zapp-follow` (+ `.timer`, 10 min); the coordinator's `zync-serve` drop-in | the fact service behind `/api/zync/*`, kept at the spine: the follower (`deploy/libzync/hazync-lz-zapp-follow.sh`, installed as `/usr/local/sbin/hazync-engine-zapp-follow`) preps history and trie to the spine's height in `/srv/bulk/hazync-engine-zapp` and publishes them with the spine to `/var/lib/hazync-engine-board/zapp`; zync-serve checks that proof under the published image and key pin at start |

## The installer

```bash
coordinator/deploy/engine/install-board.sh <board.conf> [--host <host>] [--host-lz <host_lz>] [--verify <hazync-verify>] \
    [--keys <dir|keys tar.gz>] [--ref <git ref>] [--dry-run] [--start]
coordinator/deploy/engine/install-board.sh <board.conf> --remove     # units and drop-ins only; never data
```

- **Configs**: `coordinator/deploy/engine/board-mainnet.conf` (hazync-proof, every value equal to the reviewed unit
  files) and `board-signet.conf` (hazync-coord). `scripts/check-versions.sh` 9c holds each config's `IMAGE` and
  `VK_PIN` to `reproduce/engine-release.tsv`.
- **Units**: the reviewed files in `coordinator/deploy/engine/` are copied under the board's names, each with one
  drop-in `50-board.conf` that resets the environment and sets everything the config decides (paths, port, user,
  `EnvironmentFile`, `ExecStart`). Change the config, not the drop-in, and run the installer again.
- **Idempotent**: every file is written only when its content differs; a second run prints `nothing changed` and
  restarts nothing. Existing directories and data are never moved or deleted.
- **Refuses**: a key whose SHA-256 is not `VK_PIN`; a host whose `method-id` under that key is not `IMAGE` (another
  network's host); a host whose `libzync-genesis-tip` is not `GENESIS_TIP`; `BOARD_HI` other than `TIP_FROM - 1`; a
  code checkout with local changes (deploy-coordinator.sh's rule: the checkout is the deployment).
- **Code**: `$OPT` is a git checkout at `--ref`; `$OPT/bin/host` (the coordinator's host: the network's), `$OPT/keys`
  (the image's key dir), `$ETC/board.env` (the key path and pin).
- **The tip run's ack**: `zzz-board-ack.conf` on `TIP_PREP_UNIT` with `HAZYNC_REORG_ACK=1` and the coordinator's tip
  ack dir. It sorts after every other drop-in (mainnet's `zz-reorg-auto.conf` sets `ACK=0`), so it wins.
- **`--start`**, in the order the protocol needs (REORG.md §17: "the coordinator deployed first"): node tip, the
  coordinator (waits for `/api/meta`), the timers, the board pass, then the tip prep is restarted if its RUNNING
  environment lacks the ack dir (read from `/proc/<pid>/environ`, so an earlier run without `--start` is caught). A
  prep restart replays from its newest save point (up to `SAVE_EVERY` blocks: about 15 minutes on signet at 333,000;
  on mainnet ESTIMATE up to ~30 min at ~0.6 blk/s).

### Order and the first five minutes

The coordinator caches the highest bundle of each run for `TIP_CACHE_TTL` (300 s). Started before the board pass has
written anything, its first claims within that window jump to the tip run (seen on signet: the first backfill worker
was handed tip block 333,900). Harmless (a tip block is a real block), but start the board pass first, or let the
first five minutes pass, when the order of the first blocks matters (the 1.0.1 "first blocks 1..N" step).

## Mainnet on hazync-proof (the 1.0.1 opening)

Before:

1. `systemctl list-unit-files 'hazync-engine-*'` and `systemctl cat hazync-engine-prep` (its drop-ins: `tip-run.conf`
   must give `HAZYNC_PREP_LEAF_FROM=978500`, equal to the config's `TIP_FROM`).
2. Memory (below). Disk: `df -h / /srv/bulk`; the board pass's floor is 300 GB free on vda (`BOARD_MIN_FREE_GB`).
3. The released artefacts: the CPU host `hazync-host-x86_64-linux-gnu` (the coordinator verifies on CPU), the
   verifier `hazync-verify-x86_64-linux-gnu`, `hazync-keys-core.tar.gz`, all from the signed release, checked first.
4. Reorg records the tip run left with `ACK=0` (`/var/lib/hazync-engine-prep/out/reorg/records/*.json`): the coordinator
   refuses each once at start (`[reorg] REFUSED record prep-tip/<E>.json ... prep is not waiting on it`), applies none
   and raises no alert. Expected; they describe rewinds from before the board existed. (On signet: three such records,
   epochs 1-3.)

Then:

```bash
cd /root && git clone https://github.com/hazync/hazync.git hazync-board-install && cd hazync-board-install && git checkout v1.0.1
coordinator/deploy/engine/install-board.sh coordinator/deploy/engine/board-mainnet.conf --ref v1.0.1 \
  --host <dist>/hazync-host-x86_64-linux-gnu --verify <dist>/hazync-verify-x86_64-linux-gnu \
  --keys <dist>/hazync-keys-core.tar.gz --dry-run        # read every drop-in it would write
coordinator/deploy/engine/install-board.sh coordinator/deploy/engine/board-mainnet.conf --ref v1.0.1 \
  --host <dist>/hazync-host-x86_64-linux-gnu --verify <dist>/hazync-verify-x86_64-linux-gnu \
  --keys <dist>/hazync-keys-core.tar.gz
# the RISC Zero coordinator stops taking work first (ROADMAP 6.4); then:
coordinator/deploy/engine/install-board.sh coordinator/deploy/engine/board-mainnet.conf --start
coordinator/deploy/engine/install-board.sh coordinator/deploy/engine/board-mainnet.conf   # must print "nothing changed"
```

After: `curl -s 127.0.0.1:8920/api/meta` (`method_id` f59101e1..., `tip_run.from` 978500, `board_servable_high` a
number), each check once by hand (`systemctl start hazync-engine-check-reorg hazync-engine-check-proofs
hazync-engine-check-spine`; before the first genesis proof check-spine reports "no genesis proof started yet" and passes; once it has seen one it
records that in `check-spine.seen` beside the database, and from then on a missing genesis proof is an alert), `hazync-check-unit-drift`, one block 1..N through
the public path, then api.hazync.org (nginx) to :8920 (a public change: its own step).

### Memory on hazync-proof

62 GB, no swap (`free -g`, 05.12.2026: 18 GB used, 44 GB available; the main prep's working set is the large part, up
to ~50 GB with its 12 GB trie cache at its peaks). What the board adds, MEASURED on hazync-coord unless marked:

| part | memory |
|---|---|
| coordinator (python, idle board) | ~0.1 GB RSS; each verification runs a `host verify-any` (CPU STARK check, short-lived; not measured separately here) |
| board pass at low heights | ~0.1-0.5 GB at 1..500 on signet; capped `MemoryHigh=10G` / `MemoryMax=14G` in the unit; grows with height (PREP_MEMORY.md: passes 14 GB around 640-650k, ESTIMATE) |
| checks, pruner | short-lived python; check-proofs runs one `verify-any` per worker (`CHECK_PROOFS_WORKERS=4`) at night |

With the main prep at ~50 GB the board fits only because the board pass is capped and is the first thing the OOM
killer takes (`OOMScoreAdjust=800`, the main prep has 500). **Do not run a CPU worker on hazync-proof**: one signet tip
block on the CPU peaked at ~8.4 GB (signet_tip_test) and the box has no swap. Raise the board pass's caps only after
looking at the main prep's peak at its next save point.

## Reorgs: what the install must get right

- The tip run and the board pass each wait for THIS coordinator's ack (`HAZYNC_REORG_ACK=1`, their own ack dirs:
  `reorg-acks` and `reorg-acks-tip` under `$STATE`; one dir for both is refused).
- The coordinator must be running for a rewind to finish: no ack within 600 s and the prep exits 4 (the unit fails and
  alerts; recovery: REORG.md §17, "The cost of exit 4").
- `hazync-engine-check-reorg` reads the coordinator's `reorg_backstop_at`; it pages "STALE" if the coordinator has no
  `HAZYNC_LZ_STATE_DIR` (the installer always sets it).

The board-side rewind was rehearsed on signet with real blocks, real engine proofs and the real coordinator and prep:
engine/results/board_signet_rehearsal/RESULTS.md.

## Removing a board

`install-board.sh <conf> --remove` disables and removes that board's units and drop-ins (and the tip prep's ack
drop-in: restart that prep yourself afterwards). Databases, proofs, spine, stores and the checkout stay where they are.
