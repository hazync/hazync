# Run your own coordinator

> This page describes running a coordinator for the **engine** (OpenVM), as the public board at api.hazync.org has
> run since 15.12.2026, from genesis, under the published core image `f59101e1`. The coordinator for libzync on
> RISC Zero (12.11.2026 to 26.11.2026, image `46666b6f`) is kept as a record at the end of this page. The guide for a
> coordinator of the first design (before 1.0: archive bridge, witness bundles, `reproduce/METHOD_ID`) is kept in
> [`history/RUN_YOUR_OWN_COORDINATOR.md`](history/RUN_YOUR_OWN_COORDINATOR.md).

> **Two different things were called "coordinator" in this project.** This page is about the **board
> coordinator**: the long-lived service that hands out blocks, verifies submissions and keeps the board. It never
> proves and needs no GPU. The RISC Zero chain's **segment coordinator** ([`OPERATIONS.md`](OPERATIONS.md)) split one
> block's proof across machines; it went with C8 (the engine proves a block on the GPUs of one machine).

A coordinator hands out proving work and keeps the board. It is **not a trust anchor**, and cannot forge a proof
(below): losing one loses the work queue and the scoreboard, never the validity of anything proved. Anyone can
stand one up and point provers at it.

The public board's units are in [`../coordinator/deploy/engine/`](../coordinator/deploy/engine/), and
[`ENGINE_BOARD_INSTALL.md`](ENGINE_BOARD_INSTALL.md) is how they go onto a box: one installer,
`coordinator/deploy/engine/install-board.sh`, and one config per network (`board-mainnet.conf`, `board-signet.conf`).
They are written for one box (paths, the `hazync` user, ports); for your own board, copy a config and change it rather
than the units, and run the installer with `--dry-run` first to read everything it would write. The installer was
rehearsed on signet on hazync-coord (engine/results/board_signet_rehearsal).

## What it is made of

There is no "bridge". The pieces, by their public-board unit names (`NAME=signet` in a config makes
`hazync-engine-signet-*`):

| piece | unit | what it does |
|---|---|---|
| coordinator | `hazync-engine-coordinator` | `coordinator/server.py` with `HAZYNC_LIBZYNC=1`: claims, verification (`host verify-any` under the pinned key), joins, the genesis-anchored spine, the board, the reorg ledger rewind |
| board pass | `hazync-engine-boardprep` + `hazync-engine-boardfetch` | `fetch_block_rpc.py` pulls blocks from your `bitcoind`; `libzync-prep-run.sh` runs `host libzync-prep`, the state before every block (coin log, counting trie, BIP30 tree) and one **leaf bundle** per block, `leaf_<h>.bin`, for blocks 1..X-1, paced by proving (`HAZYNC_PREP_LEAF_WINDOW`) |
| tip run | the existing prep (`hazync-engine-prep` on mainnet) | follows the node's tip; bundles and states from X on (REORG.md §19, D1). The installer only adds its ack drop-in |
| leaf pruner | `hazync-engine-prune-leaves` (+ `.timer`) | deletes leaf bundles of blocks proved below the frontier, so the paced pass can go on |
| checks | `hazync-engine-check-{reorg,proofs,spine}` | the reorg backstop (REORG.md §17-§18); stored proofs still verify; the spine ends on Bitcoin's chain |
| node tip | `hazync-node-tip` | the node's height in a file the coordinator can read |
| offsite | `hazync-engine-offsite-{proofs,spine}{,-b2}` | R2 and B2 copies of the proofs and the spine, 6 blocks deep (REORG.md §9) |

Optional, and added by hand on the public board (ENGINE_BOARD_INSTALL.md): the sponsor bot
(`hazync-engine-sponsor-bot`), Coin check (`hazync-engine-zync-serve-tip` and its follower, the coordinator's
`zync-serve` drop-in; [`libzync/ZAPP_FOLLOWER.md`](libzync/ZAPP_FOLLOWER.md) §15) and the liveness and deposit
producers behind `/api/zapp/*`. Not installed by the installer: nginx in front of it.

## The honest cost, first

The software is small. **The prep data is not**, and prep is slow.

- **A full `bitcoind`.** `prover/fetch_block_rpc.py` says it needs `txindex=1`, `prune=0` and Core 25 or newer
  (`getblock` verbosity 3, which returns each input's prevout).
- **Disk.** MEASURED on hazync-proof: the engine prep's trie was 629 GB at block 805,000
  ([`libzync/ZAPP_FOLLOWER.md`](libzync/ZAPP_FOLLOWER.md) §15). The board pass stops at 300 GB free on its disk
  (`BOARD_MIN_FREE_GB`, exit 3), the tip run at 200 GB.
- **Memory.** hazync-proof has 62 GB and no swap; the tip run's working set reaches ~50 GB with its 12 GB trie cache at
  its peaks, and the board pass is capped at 14 GB (ENGINE_BOARD_INSTALL.md, "Memory on hazync-proof"). Its save-point
  peak grows with height (ESTIMATE: past 14 GB around 640,000-650,000, [`libzync/PREP_MEMORY.md`](libzync/PREP_MEMORY.md)).
- **Time.** Prep is single-threaded. MEASURED: the engine prep did its first 180,000 blocks in 3,187 s and slows as
  the chain grows (engine/results/prep_format2).

Prep is paced by proving: `HAZYNC_PREP_LEAF_WINDOW` caps the leaf bundles waiting to be proved, and the pass pauses
until the pruner removes proven ones. So a new coordinator does not need the whole chain prepared before it can serve
work, only the next window.

## The host, the key and the pin

The coordinator verifies on the CPU with the release's **CPU host**, `hazync-host-x86_64-linux-gnu`, given the core
image's verifying key from `hazync-keys-core.tar.gz` and its pin (`HAZYNC_ENGINE_VK`, `HAZYNC_ENGINE_VK_PIN`; on the
public board in `/etc/hazync-engine/board.env`, which the unit reads). With them, the host's `method-id` is the engine
image, and it refuses a key file whose SHA-256 is not the pin. Check it before anything else:

```sh
HAZYNC_ENGINE_VK=keys/vk.bin HAZYNC_ENGINE_VK_PIN=69ed5f10c30eb46991ef7179c808e0bb2f8c4146ea6b8420dde5c4240dd2a3ea \
  ./hazync-host-x86_64-linux-gnu method-id      # must print f59101e1cd98679ece7a9a46b04de150fb7d5e891855b6fa9986869fb8b66ecb
```

The id and pin are the `core mainnet` line of [`../reproduce/engine-release.tsv`](../reproduce/engine-release.tsv). A
coordinator on another image is a different board: no public prover's proofs will be accepted by it. The installer
refuses a key whose SHA-256 is not the config's `VK_PIN`, a host whose `method-id` is not its `IMAGE`, and a host
whose `libzync-genesis-tip` is not its `GENESIS_TIP`.

## The coordinator's settings

`hazync-engine-coordinator.service` ([`../coordinator/deploy/engine/`](../coordinator/deploy/engine/)) on the public
board, paths shortened:

```ini
User=hazync
Environment=HAZYNC_LIBZYNC=1
Environment=COORD_PORT=8920
Environment=COORD_BIND=127.0.0.1
Environment=COORD_DB=/var/lib/hazync-engine-board/coordinator.db
Environment=COORD_PROOFS=/var/lib/hazync-engine-board/proofs
Environment=COORD_SPINE=/var/lib/hazync-engine-board/spine
Environment=HAZYNC_BRIDGE_OUT=/srv/bulk/hazync-engine-board/leaves
Environment=HAZYNC_HOST=/opt/hazync-engine/bin/host
Environment=GENESIS_TIP=852c5c7e009317c2dd232dcf9b1a9e2babd58df324add461a6ff61824f390167
Environment=VERIFY_MODE=real
Environment=SEED_RANGES=0
Environment=HAZYNC_LZ_STATE_DIR=/var/lib/hazync-engine-boardprep/out
Environment=HAZYNC_LZ_TIP_FROM=978500
Environment=TIP_CLAIM_FIRST=1
EnvironmentFile=/etc/hazync-engine/board.env     # HAZYNC_ENGINE_VK, HAZYNC_ENGINE_VK_PIN
ExecStart=/usr/bin/python3 /opt/hazync-engine/coordinator/server.py
```

(plus the reorg ack directories and the tip run's state, bundle and block directories, `HAZYNC_LZ_TIP_*`; the unit file
has every line). What each one is for:

- **`HAZYNC_LIBZYNC=1`** makes it a libzync coordinator: it serves `leaf_<h>.bin` from `HAZYNC_BRIDGE_OUT` (the name is
  kept from the first design; it is the board pass's leaf directory) and tells the host the claimed start height when it verifies.
- **`HAZYNC_HOST`** is the path to the host binary, not a node address. Empty means `VERIFY_MODE=mock`: every
  proof accepted unverified.
- **`GENESIS_TIP`** is the genesis link digest, printed by `host libzync-genesis-tip`; for mainnet it is the pinned
  genesis anchor. The default in `server.py` is the first design's genesis hash, so a libzync coordinator must set it.
- **`HAZYNC_LZ_STATE_DIR`** is the board pass's `out/`: once a leaf bundle is pruned, the host finds the state before a
  range from `state_<h>.json` there, so stored proofs stay re-verifiable (`prover/host/src/lz_coord.rs`). Without it no
  reorg record is followed either.
- **`HAZYNC_LZ_TIP_FROM`** is X, the first block the tip run serves; it must equal the tip prep's
  `HAZYNC_PREP_LEAF_FROM` and the board pass's `LZ_HI` + 1. `0` (unset) is one run.
- **`SEED_RANGES=0`**: by default (60) an empty database is seeded with 60 ranges of `RANGE_SIZE`
  blocks from height 0; the libzync unit turns that off.

Other settings, with their defaults in `server.py`: `RANGE_SIZE` (1000), `CLAIM_TTL` (3600 s without a heartbeat
before a claim is reoffered), `CLAIM_GRACE` (600 s for a claim that never beat), `CLAIM_OPEN_MAX` (4 open claims per
key; the public board sets 16), `TRUSTED_PROXIES` (`127.0.0.1,::1`). Every variable, with its default, is in
[`COORDINATOR_REFERENCE.md`](COORDINATOR_REFERENCE.md), generated from the source.

**It refuses to bind a public interface in an insecure mode**: `VERIFY_MODE` other than `real`, no ed25519 library
(`python3-cryptography`), or `COORD_ALLOW_MOCK` / `COORD_ALLOW_UNSIGNED` set. Bind `127.0.0.1` behind a reverse
proxy, or fix the config; `COORD_ALLOW_PUBLIC_INSECURE=1` overrides, not for a real board. The public board keeps its
public bind in its own drop-in (`dropins/hazync-engine-coordinator-zzz-public.conf`), sorted after the installer's.

Check it is up and on the right image:

```sh
curl -s 127.0.0.1:8920/api/meta     # "libzync": true, method_id f59101e1…, tip_run.from 978500
```

## Pointing workers at it

Workers find the coordinator through `COORD_URL` (default `https://api.hazync.org`), with the engine settings of
[`../CONTRIBUTING.md`](../CONTRIBUTING.md) Step 2:

```sh
export COORD_URL=https://coord.example     # or http://127.0.0.1:8920 on the same box
export HAZYNC_HOST=$PWD/hazync-host-x86_64-linux-gnu HAZYNC_ENGINE=$PWD/hazync-engine-x86_64-linux-gnu-cuda
export HAZYNC_ENGINE_KEYS=$PWD/keys HAZYNC_ENGINE_VK_PIN=69ed5f10c30eb46991ef7179c808e0bb2f8c4146ea6b8420dde5c4240dd2a3ea
./hazync selftest                          # prover present, its image id matches your /api/meta, can verify a real proof
./hazync-run-workers.sh 4
```

`hazync-run-workers.sh` (`coordinator/run-workers.sh`) refuses to start when the host's image id differs from the
coordinator's `/api/meta`, checks the engine settings and key files, and smoke-tests the GPU on your `/api/witness/1`.
`MODE=fold` or `MODE=mixed` adds workers that join proofs; the spine advances by joins (`fold-range`), one worker at a
time. A worker needs no node and no chain data: only the leaf bundles you serve. Setting up a worker in full is
[`../CONTRIBUTING.md`](../CONTRIBUTING.md).

## Why it cannot forge a proof

- **A proof verifies against the image id, whoever coordinated it.** Users check the board's proofs with the
  verifier (`hazync-verify-*`, built from `swiftsync-verify`), against the published id, its key pin and the pinned
  genesis anchor ([`SOUNDNESS.md`](SOUNDNESS.md)). A coordinator has no key or input that changes that answer.
- **The coordinator only verifies.** It runs `host verify-any <proof> <lo>`; it never proves. A range starting at
  block 1 is checked against genesis; a later one against the state in its leaf bundle, but ranges only chain, and
  only join, when each starts exactly where the previous ends, and the spine is anchored at genesis. A wrong prepared
  state can only make a join fail, never forge (`prover/host/src/lz_coord.rs`, [`libzync/LIBZYNC.md`](libzync/LIBZYNC.md)
  §3).
- **Prep is untrusted too.** A wrong bundle costs proving time, not validity.

What a coordinator *can* do badly is waste work: hand out blocks it cannot serve, or prune a bundle too early. It
also controls what its workers download, which is why the worker's handling of coordinator responses is on the
review list ([`EXTERNAL_REVIEW.md`](EXTERNAL_REVIEW.md) item 9).

## Not covered here

- **Peering between coordinators.** `server.py` still has the first design's `PEER_COORDINATORS` (skip heights a peer has proved
  or is proving, adopt verified proofs from peers), described in that design's guide. It has not been documented or checked
  for a libzync board here.
- **Reorgs at the tip**: [`libzync/REORG.md`](libzync/REORG.md) and the reorg part of
  [`ENGINE_BOARD_INSTALL.md`](ENGINE_BOARD_INSTALL.md).
- **Payments, sponsorships and the sponsor bot**: [`COORDINATOR.md`](COORDINATOR.md).

## Related

- [`COORDINATOR.md`](COORDINATOR.md), and the generated [`COORDINATOR_REFERENCE.md`](COORDINATOR_REFERENCE.md)
- [`ENGINE_BOARD_INSTALL.md`](ENGINE_BOARD_INSTALL.md), [`../coordinator/deploy/RUNBOOK.md`](../coordinator/deploy/RUNBOOK.md)
  § "The live board: the engine"
- [`../engine/BOARD_ENGINE.md`](../engine/BOARD_ENGINE.md): every path of the board on the engine
- [`libzync/LIBZYNC.md`](libzync/LIBZYNC.md) §3 (joins and prep), [`libzync/PROOF_BUNDLE.md`](libzync/PROOF_BUNDLE.md)

---

## Record: the RISC Zero board's coordinator (12.11.2026 to 26.11.2026)

> **Record.** How the RISC Zero board's coordinator was run, as written then. That board's proving stopped on
> 26.11.2026 and it was retired on 21.12.2026; its units (in
> [`../coordinator/deploy/libzync/`](../coordinator/deploy/libzync/)) no longer run anywhere. Its proofs check with
> v0.27.1's verifier. How the public board was switched to it is
> [`../coordinator/deploy/libzync/SWITCH.md`](../coordinator/deploy/libzync/SWITCH.md).

### What it is made of

There is no "bridge" in libzync. Four pieces run on the coordinator box:

| piece | unit | what it does |
|---|---|---|
| block source | `libzync-board-fetch.service` | `fetch_block_rpc.py` pulls blocks from your `bitcoind` as `block_<h>.json`, a window ahead of prep |
| prep pass | `libzync-board-prep.service` | `libzync-prep-run.sh` runs `host libzync-prep`: the state before every block (coin log, counting trie, BIP30 tree), and one **leaf bundle** per block, `leaf_<h>.bin` |
| leaf pruner | `hazync-lz-prune-leaves.service` (+ `.timer`) | deletes leaf bundles of blocks proved below the frontier, so paced prep can go on |
| coordinator | `hazync-lz-coordinator.service` | `coordinator/server.py` with `HAZYNC_LIBZYNC=1`: claims, verification, joins, the genesis-anchored spine, the board |

Optional: `hazync-lz-zync-serve.service` (the zyncAPP fact service behind `/api/zync/*`, wired in by
`hazync-lz-coordinator.zync-serve.conf`), the offsite copies `hazync-lz-offsite-*`, and the checks
`hazync-lz-check-{proofs,spine}` and `libzync-xcheck`.

### The honest cost, first

The software is small. **The prep data is not**, and prep is slow.

- **A full `bitcoind`.** `prover/fetch_block_rpc.py` says it needs `txindex=1`, `prune=0` and Core 25 or newer
  (`getblock` verbosity 3, which returns each input's prevout).
- **Disk for the coin log and trie.** ESTIMATED, not measured for the whole chain
  ([`libzync/ROADMAP.md`](libzync/ROADMAP.md) H-B): a server with ~2.5-3 TB NVMe, 32 GB+ RAM, 8+ cores.
- **Time.** Prep is single-threaded. MEASURED on the board's box on 2026-11-08: about 0.9 blocks/s to ~367,000, then
  0.18-0.28 blocks/s once the trie (59 GB) outgrew RAM (62 GB), bound by the volume's write rate. Same source.

Prep is paced by proving: `HAZYNC_PREP_LEAF_WINDOW` caps the leaf bundles waiting to be proved, and the pass pauses
until the pruner removes proven ones. So a new coordinator does not need the whole chain prepared before it can serve
work, only the next window.

### The host binary

Every piece that runs a host needs the **libzync host**, `hazync-host-x86_64-linux-gnu` of v0.26.0 to v0.27.1 (v0.27.1 is the last RISC Zero
release; v1.0.0-beta.1's host is the engine's driver), or a build from `reproduce/libzync.Dockerfile` at those tags. Check it before anything else:

```sh
host method-id     # must print 46666b6f7e3d1c1c3fa599a9bcf12209e0730d6a2fb747b8bf30fac667e43c1c (v0.26.0 to v0.27.1)
```

A laptop build of the same source prints another id ([`libzync/LIBZYNC.md`](libzync/LIBZYNC.md) §8), and a
coordinator on another id is a different board: no public prover's proofs will be accepted by it. Prep stamps every
bundle with the image that prepared it, so prep and the coordinator must run the same image; v0.23.0's host
(`863c9ce3…`) is withdrawn.

The public board installs it twice: as `/opt/hazync-lz/bin/host` (the coordinator verifies with it) and as
`$LZ_ROOT/bin/host_lz` (what `libzync-prep-run.sh` runs).

### Prep and the block source

Both units read `LZ_ROOT` (the board uses `/srv/bulk/libzync-board`) and expect, under `$LZ_ROOT/bin/`, copies of
`prover/fetch_block_rpc.py`, `coordinator/deploy/libzync/libzync-prep-run.sh` and `host_lz`.

```ini
# libzync-board-fetch.service
Environment=LZ_ROOT=/srv/bulk/libzync-board LZ_HI=974936 LZ_WINDOW=1500 LZ_JOBS=2
Environment=HAZYNC_RPC_COOKIE=/var/lib/bitcoind/.cookie

# libzync-board-prep.service
Environment=LZ_ROOT=/srv/bulk/libzync-board LZ_HI=974936
Environment=HAZYNC_PREP_SAVE_EVERY=1000 HAZYNC_PREP_REPORT_EVERY=10000 HAZYNC_PREP_MIN_FREE_GB=250
Environment=HAZYNC_PREP_LEAF_WINDOW=20000
```

- `LZ_HI` is the last height of the run. `fetch_block_rpc.py` also reads `HAZYNC_RPC_HOST`, `HAZYNC_RPC_PORT`,
  `HAZYNC_RPC_AUTH` or `HAZYNC_RPC_CLI` if your node is not local.
- `libzync-prep-run.sh` creates `blocks/ cl/ trie/ out/ leaves/` under `LZ_ROOT`, sets `HAZYNC_COINLOG_DIR`,
  `HAZYNC_TRIE_DIR`, `HAZYNC_PREP_CONSUME=1` (block files are deleted once used) and `HAZYNC_PREP_LEAF_BUNDLES`, and
  resumes by itself from the newest complete save point in `out/` (from genesis if there is none).
- The fetcher picks its start height once, at startup, from prep's save points (`--after-saves`). If you restart
  prep from scratch, restart the fetcher too, or prep waits for `block_1.json` for ever (SWITCH.md step 0).

### The coordinator

`hazync-lz-coordinator.service`, as the board ran it before the switch (the switch moved it to port 8899 and added
the public board's drop-ins; SWITCH.md step 3):

```ini
User=hazync
WorkingDirectory=/opt/hazync-lz/coordinator
Environment=HAZYNC_LIBZYNC=1
Environment=COORD_PORT=8900
Environment=COORD_BIND=127.0.0.1
Environment=COORD_DB=/var/lib/hazync-lz/coordinator.db
Environment=COORD_STATE=/var/lib/hazync-lz/coord_state
Environment=COORD_PROOFS=/var/lib/hazync-lz/proofs
Environment=COORD_SPINE=/var/lib/hazync-lz/spine
Environment=WITNESS_DIR=/var/lib/hazync-lz/witnesses
Environment=HAZYNC_BRIDGE_OUT=/srv/bulk/libzync-board/leaves
Environment=HAZYNC_HOST=/opt/hazync-lz/bin/host
Environment=GENESIS_TIP=852c5c7e009317c2dd232dcf9b1a9e2babd58df324add461a6ff61824f390167
Environment=VERIFY_MODE=real
Environment=SEED_RANGES=0
ExecStart=/usr/bin/python3 /opt/hazync-lz/coordinator/server.py
```

plus the drop-in `hazync-lz-coordinator.state-dir.conf`:

```ini
Environment=HAZYNC_LZ_STATE_DIR=/var/lib/libzync-board/out
```

What each one is for:

- **`HAZYNC_LIBZYNC=1`** makes it a libzync coordinator: it serves `leaf_<h>.bin` from `HAZYNC_BRIDGE_OUT` (the name is
  kept from the first design; it is prep's leaf directory) and tells the host the claimed start height when it verifies.
- **`HAZYNC_HOST`** is the path to the libzync host binary, not a node address. Empty means `VERIFY_MODE=mock`: every
  proof accepted unverified.
- **`GENESIS_TIP`** is the genesis link digest, printed by `host libzync-genesis-tip`; for mainnet it is the pinned
  genesis anchor. The default in `server.py` is the first design's genesis hash, so a libzync coordinator must set it.
- **`HAZYNC_LZ_STATE_DIR`** is prep's `out/`: once a leaf bundle is pruned, the host finds the state before a range
  from prep's `state_<h>.json` there, so stored proofs stay re-verifiable (`prover/host/src/lz_coord.rs`).
- **`SEED_RANGES=0`**: by default (60) an empty database is seeded with 60 ranges of `RANGE_SIZE`
  blocks from height 0; the libzync unit turns that off.
- `/var/lib/hazync-lz` must exist and be writable by the service user, or SQLite cannot create the database.

Other settings the public board relies on, with their defaults in `server.py`: `RANGE_SIZE` (1000), `CLAIM_TTL`
(3600 s without a heartbeat before a claim is reoffered), `CLAIM_GRACE` (600 s for a claim that never beat),
`CLAIM_OPEN_MAX` (4 open claims per key: one key running more workers than that starves itself), `TRUSTED_PROXIES`
(`127.0.0.1,::1`). Every variable, with its default, is in [`COORDINATOR_REFERENCE.md`](COORDINATOR_REFERENCE.md),
generated from the source.

**It refuses to bind a public interface in an insecure mode**: `VERIFY_MODE` other than `real`, no ed25519 library
(`python3-cryptography`), or `COORD_ALLOW_MOCK` / `COORD_ALLOW_UNSIGNED` set. Bind `127.0.0.1` behind a reverse
proxy, or fix the config; `COORD_ALLOW_PUBLIC_INSECURE=1` overrides, not for a real board.

Check it is up and on the right image:

```sh
curl -s 127.0.0.1:8900/api/meta     # "libzync": true and method_id 46666b6f…
```

#### The leaf pruner

```ini
# hazync-lz-prune-leaves.service
Environment=LEAVES=/srv/bulk/libzync-board/leaves COORD=http://127.0.0.1:8900 MARGIN=1000
ExecStart=/usr/local/sbin/hazync-lz-prune-leaves --apply
```

`/usr/local/sbin/hazync-lz-prune-leaves` is `coordinator/deploy/libzync/hazync-lz-prune-leaves.sh`. It deletes
`leaf_<n>.bin` once block n is at least `MARGIN` blocks below the coordinator's frontier, and keeps the heights in
`KEEP` (default `1`) for good: block 1's bundle is what the worker's `selftest` and the sponsor bot's GPU smoke prove.
Without the pruner, prep stops at `HAZYNC_PREP_LEAF_WINDOW` bundles and the board runs dry.
