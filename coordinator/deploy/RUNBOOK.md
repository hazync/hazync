# Hazync Proof Party — coordinator deploy runbook

> **Since 15.12.2026 the public board runs on the engine** (OpenVM v2.1.0, core image `f59101e1`, key pin
> `69ed5f10…`, [`../../reproduce/engine-release.tsv`](../../reproduce/engine-release.tsv)), restarted from genesis. The
> next section is how that board runs. **Everything after it is the record** of the boards before: libzync on RISC
> Zero (12.11.2026 to 26.11.2026, images `8888d59c` then `46666b6f`; retired on 21.12.2026, #881) and the first
> (CORE) board, before 1.0 (the archive bridge, `hazync-coordinator`, the `/var/lib/hazync` paths). Several of the first board's units still run,
> retargeted at the engine board (below), so those sections stay the reference for them. How the board was switched to
> libzync on RISC Zero is [`libzync/SWITCH.md`](libzync/SWITCH.md); how the engine board is installed is
> [`../../docs/ENGINE_BOARD_INSTALL.md`](../../docs/ENGINE_BOARD_INSTALL.md).

## The live board: the engine (since 15.12.2026)

One box, **hazync-proof** (server 1), runs the board. The units are `hazync-engine-*`: the reviewed files in
[`engine/`](engine/), installed under the board's names by [`engine/install-board.sh`](engine/install-board.sh) with
[`engine/board-mainnet.conf`](engine/board-mainnet.conf), each with one `50-board.conf` drop-in the installer writes;
the box's further drop-ins are in [`dropins/`](dropins/) as `hazync-engine-*.conf` (the public bind, proxies, rate
limits, signed claims, alert, hardening, umask, open files, BTCPay, the sponsor bot, the zAPP relay). The published key
path and pin are in `/etc/hazync-engine/board.env` (`HAZYNC_ENGINE_VK`, `HAZYNC_ENGINE_VK_PIN`); the coordinator does
not start without that file.

**What runs:**

| unit | job |
|---|---|
| `hazync-engine-coordinator` | the board: claims, verification (`host verify-any` under the pinned key), folds, the spine, the reorg ledger rewind. The installer's `50-board.conf` binds `127.0.0.1:8920`; `zzz-public.conf`, sorted last, binds `0.0.0.0:8920` for nginx on the web box (`api.hazync.org`; the firewall lets only that box in), so a re-run of the installer cannot take the board off the air |
| `hazync-engine-boardprep`, `hazync-engine-boardfetch` | the board pass: one leaf bundle per block for 1..978,499 (`LZ_HI`), at most `HAZYNC_PREP_LEAF_WINDOW` (5,000) waiting to be proved; capped `MemoryHigh=10G` / `MemoryMax=14G`, the first thing the OOM killer takes |
| `hazync-engine-prep`, `hazync-engine-fetch` | the tip run (REORG.md §19, D1): the engine prep from genesis, following the node's tip (`LZ_HI=follow`), writing a bundle for every block from X = 978,500 |
| `hazync-engine-prune-leaves.timer` | every 2 min: deletes proven bundles below the frontier (`MARGIN=1000`) and the tip run's once proven and 6 blocks deep |
| `hazync-engine-check-reorg.timer` | every 5 min: pages while the coordinator's reorg backstop is latched or stale (REORG.md §17-§18) |
| `hazync-engine-check-proofs.timer` | nightly (04:47 UTC): every stored proof still verifies |
| `hazync-engine-check-spine.timer` | every 10 min: the spine verifies and ends on Bitcoin's chain |
| `hazync-engine-offsite-{proofs,spine}{,-b2}.timer` | proofs and the spine to R2 (`hazync-proofs`) and B2 (`hazync-backup`) under `proofs-f59101e1/` and `spine-f59101e1/`, 6 blocks deep (REORG.md §9); the spine copies check it with `/usr/local/sbin/hazync-engine-verify-spine` |
| `hazync-engine-headers-follow.timer` | every 10 min: re-proves the header chain to the tip on the engine and publishes it (`/headers-live/`); `hazync-headers-api` serves the site's block check from it (`hazync-headers-api-zzz-engine.conf`, `HEADERS_DIR=/var/lib/hazync-engine-headers`) |
| `hazync-engine-zapp-follow-tip.timer` | 10 min after each run ends: Coin check's own prep on a disk trie up to the spine's height H, then pins H for zync-serve's tip mode and publishes the proof the facts are at, then restarts the liveness producer ([`../../docs/libzync/ZAPP_FOLLOWER.md`](../../docs/libzync/ZAPP_FOLLOWER.md) §15) |
| `hazync-engine-zync-serve-tip` | Coin check's facts, tip mode, `127.0.0.1:8602`, relayed at `/api/zync/*` (`ZYNC_RELAY_AT=1`) |
| `hazync-engine-check-zapps.timer` | every 15 min: pages when Coin check, coin liveness or deposit does not answer, or trails the unbroken proof by more than 2,000 blocks |
| `hazync-engine-zapp-liveness` | the coin-liveness producer, `127.0.0.1:8603`, relayed at `/api/zapp/live/*` |
| `hazync-engine-zapp-deposit` | the deposit bundle builder, `127.0.0.1:8604`, relayed at `/api/zapp/deposit/*` |
| `hazync-engine-zync-serve`, `hazync-engine-zapp-follow.timer` | the history-mode Coin check (`127.0.0.1:8601`), unused since the switch to tip mode on 21.12.2026 and kept running as the fallback (ZAPP_FOLLOWER.md §15) |
| `hazync-engine-sponsor-bot.timer` | 5 min after each run ends: proves paid sponsorships on rented engine pods (`HAZYNC_SPONSOR_ENGINE=1`), capped at $50 a run, $10 an hour, 4 pods. Sponsoring is open (`SPONSOR_OPEN=1`) |

The coordinator's settings that differ from `server.py`'s defaults, beyond paths: `CLAIM_OPEN_MAX=16` (one key may
hold 16 live claims, since 20.12.2026), `CLAIM_REQUIRE_SIG=1`, `RATE_MAX=120`, `RATE_MAX_GET=600`, `TRUSTED_PROXIES`
(the web box), `TIP_CLAIM_FIRST=1`, `VRANGES_CACHE_TTL=120` and `LimitNOFILE=65536`. Every variable is in
[`../../docs/COORDINATOR_REFERENCE.md`](../../docs/COORDINATOR_REFERENCE.md).

**Kept from the earlier boards, pointed at the engine board** by a `zzz-engine.conf` drop-in each (since 21.12.2026,
in [`dropins/`](dropins/); deleting one is its rollback): `hazync-coordinator-backup` (nightly at 03:17 UTC, to
`/srv/bulk/hazync/backups-engine`), `hazync-offsite-ledger-b2` (daily at 04:47 UTC), `hazync-offsite-watch` (every 10
min), `hazync-offsite-summary` (daily) and `litestream`, which copies the engine ledger alone to R2 (`hazync-ledger`,
path `coordinator-engine-server1`; [`litestream.yml.example`](litestream.yml.example)). **Kept as they are:**
`hazync-offsite-keys{,-b2}`, `hazync-check-breakers`, `hazync-node-tip` (the node's height in
`/var/lib/hazync/node_tip`), `hazync-check-disk` and `hazync-check-unit-drift`. **Retired on 21.12.2026:** the RISC Zero board's
`hazync-lz-*` and `libzync-*` units (removed); `hazync-check-continuity` and `hazync-retention-check`, which read only
the old ledger, are disabled.

**Where state lives:**

| what | where |
|---|---|
| ledger, proofs, spine, claim state | `/var/lib/hazync-engine-board/{coordinator.db,proofs,spine,coord_state}` (and `witnesses/`, `reorg-acks/`, `reorg-acks-tip/`), owned by `hazync` |
| Coin check's published proof, pinned heights and history | `/var/lib/hazync-engine-board/zapp-tip`; its own prep and disk trie in `/srv/bulk/hazync-engine-zapp-tip` |
| leaf bundles | `/srv/bulk/hazync-engine-board/leaves` (the board pass), `/srv/bulk/hazync-engine-prep/leaves` (the tip run, from X) |
| prep state | the board pass `/var/lib/hazync-engine-boardprep/out`, the tip run `/var/lib/hazync-engine-prep/out` (`cl/ trie/ out/` on vda, symlinked from `/srv/bulk`) |
| code and hosts | the checkout at `/opt/hazync-engine` (`--ref`), its `bin/host` (the coordinator's, from the release) and the image's key directory (the path `board.env` names) |
| header chain | `/var/lib/hazync-engine-headers` |
| local backups | `/srv/bulk/hazync/backups-engine` |
| the RISC Zero boards' records | ledgers in `/srv/bulk/hazync/retired/ledgers-20261221`; their last backups in `/srv/bulk/hazync/backups` and `backups-lz`; their R2 copies under `coordinator-server1` and `coordinator-lz-46666b6f-server1`; their proofs and spines under `proofs-<id>/`, `spine-<id>/` in R2 and B2 |

**Is it healthy?**

```bash
curl -s 127.0.0.1:8920/api/meta        # method_id f59101e1..., tip_run.from 978500, board_servable_high a number
curl -s 'https://api.hazync.org/api/state?slim=1' | head -c 400
systemctl list-timers 'hazync-engine-*' 'hazync-offsite-*' 'hazync-check-*'
systemctl --failed
hazync-check-unit-drift
```

The checks alert through `hazync-alert@` as in [Alerts](#alerts) below. A stalled frontier with healthy units is
usually a claim, not a fault: see [`docs/OPERATIONS.md`](../../docs/OPERATIONS.md) §0.3 and §3.3.

**Releasing and updating.** Cutting a release: [`docs/BUILD_AND_RELEASE.md`](../../docs/BUILD_AND_RELEASE.md). The
board's code and units change by running the installer again with the new ref
(`install-board.sh engine/board-mainnet.conf --ref <tag> ...`, ENGINE_BOARD_INSTALL.md): it writes only what differs,
refuses a key whose SHA-256 is not the pin, a host whose `method-id` is not the image, and a checkout with local
changes, and a second run must print `nothing changed`. `scripts/check-versions.sh` holds the engine units' and the
configs' image and pin to `reproduce/engine-release.tsv`. The units added by hand (the sponsor bot, Coin check, the
zAPP producers, the `zzz-*` drop-ins) are installed from the same directories; `hazync-check-unit-drift` reports any
installed unit or drop-in the repo does not declare. A release that changes the core image is a new chain or a
handover ([`../../docs/HANDOVER.md`](../../docs/HANDOVER.md)); none so far.

**Reorgs and the tip.** The tip run waits for this coordinator's ack of a rewind (`zzz-board-ack.conf`,
`HAZYNC_REORG_ACK=1`), and rewinds within 288 blocks automatically (`zz-reorg-auto.conf`, since 05.12.2026); a deeper
reorg stops the unit (exit 4) and pages. Tip blocks are offered first (`TIP_CLAIM_FIRST=1`) to workers that say they
can prove them. [`../../docs/libzync/REORG.md`](../../docs/libzync/REORG.md) § "On the engine board" has the detail; I
have not checked here whether the tip run has reached X yet (`tip_run` in `/api/meta` says).

---

## Record: libzync on RISC Zero (12.11.2026 to 26.11.2026)

> **Record.** This board's proving stopped on 26.11.2026 (engine/ROADMAP.md 5.4: the board pass, the paper prep and
> the sponsor bot were turned off); it stopped taking work at the engine cutover on 15.12.2026 and was retired on
> 21.12.2026 (#881): its `hazync-lz-*` / `libzync-*` units removed, its ledger and proofs kept (above, "Where state
> lives"). Its proofs stay checkable with v0.27.1, the last RISC Zero release. Everything in this section, down to the
> first board, is how it ran, in the present tense it was written in.

One box, **hazync-proof** (server 1), runs the board. There is no bridge in libzync: a prep pass on the same box writes one
leaf bundle per block, paced by proving. Following the tip with libzync is **not running yet** (SWITCH.md § 6); it is
built (REORG.md §19, ZAPP_FOLLOWER.md §14) and its deploy procedure is [below](#following-the-tip-d1-the-tip-run-and-coin-checks-tip-mode--deploy-on-hazync-proof).

**What runs** (unit files in [`libzync/`](libzync/) and, for the header chain, [`headers/`](headers/)):

| unit | job |
|---|---|
| `hazync-lz-coordinator` | the board, public on `0.0.0.0:8899` behind nginx (`api.hazync.org`). The repo unit still says `127.0.0.1:8900`; the port, bind and the public drop-ins (btcpay, proxies, ratelimit, sponsor bot, signed claims, alert, hardening, umask, open files) are drop-ins on the box |
| `hazync-lz-zync-serve` | the zyncAPP fact service behind `/api/zync/*`, local on `127.0.0.1:8601` |
| `libzync-board-fetch`, `libzync-board-prep` | the board pass: bitcoind blocks in, one `leaf_<n>.bin` (LZLEAF02) per block out, at most `HAZYNC_PREP_LEAF_WINDOW` (5,000) waiting to be proved |
| `hazync-lz-prune-leaves.timer` | deletes proven leaves below the frontier so the pass can continue; keeps `leaf_1.bin` (selftest and the pods' GPU smoke use it). Points at `COORD=http://127.0.0.1:8899` (the repo unit since 2026-11-12; the box also carries it as a `zz-libzync.conf` drop-in) |
| `hazync-lz-check-proofs.timer`, `hazync-lz-check-spine.timer` | the integrity checks, retargeted at libzync (they replace the CORE `hazync-check-proofs` / `hazync-check-spine`) |
| `hazync-lz-check-reorg.timer` | every 5 min: pages while the coordinator's reorg backstop is latched (a verified range off prep's chain) or has not run for 15 min (REORG.md §17-§18) |
| `libzync-xcheck.timer` | the board pass and the paper prep run (`libzync-prep`, kept until it reaches the tip) agree on the chain state |
| `hazync-lz-offsite-proofs{,-b2}.timer`, `hazync-lz-offsite-spine{,-b2}.timer` | receipts and the spine to R2 (`hazync-proofs`) and B2 (`hazync-backup`) under `proofs-46666b6f/` and `spine-46666b6f/` (the `8888d59c` board's copies stay under `proofs-8888d59c/`, `spine-8888d59c/` as its record). The spine copies fail while the spine is empty |
| `hazync-headers-follow.timer` | the header-chain zyncAPP at the tip ([`headers/README.md`](headers/README.md)) |
| `hazync-sponsor-bot` | on again since 2026-11-12, retargeted at the leaves (`HAZYNC_LIBZYNC=1`); caps $50/run, $10/hr, 4 pods, pods under $1/hr |

**Kept from the first board, retargeted** by a `zz-libzync.conf` drop-in each (on the box only; deleting them is the rollback):
`hazync-check-continuity`, `hazync-retention-check`, `hazync-coordinator-backup` (writes to
`/srv/bulk/hazync/backups-lz`, no remote), `hazync-offsite-ledger-b2`, `hazync-offsite-keys{,-b2}`,
`hazync-check-bundle-gap` (reinstalled; the old installed copy predated libzync support).
**Kept unchanged:** `hazync-check-board-progress`, `hazync-check-breakers`, `hazync-check-disk`,
`hazync-check-unit-drift`, `hazync-node-tip`, `hazync-offsite-watch`, `hazync-offsite-summary`, and `litestream`
— which replicates both ledgers since 2026-11-12 (the first board's to `coordinator-server1`, libzync's to `coordinator-lz-server1`).
`hazync-lz-zapp-follow.timer` keeps Coin check's facts and proof at the board's spine (every 10 min; ROADMAP O2).

**Retired** (stopped and disabled): `hazync-coordinator`, `hazync-bridge`, `hazync-bridge-backfill`,
`hazync-archive-checkpoint{,-backfill}`, `hazync-offsite-checkpoints{,-b2}`, `hazync-prune-bundles`, the CORE
`hazync-check-proofs` and `hazync-check-spine`, `hazync-offsite-proofs{,-b2}`, `hazync-offsite-spine{,-b2}`,
`hazync-snapshot-emit`, `hazync-quiet-cutover`.

**Where state lives:**

| what | where |
|---|---|
| ledger, receipts, spine, claim state | `/var/lib/hazync-lz/{coordinator.db,proofs,spine,coord_state}` (and `witnesses/`), owned by `hazync` |
| zyncAPP data for zync-serve | `/var/lib/hazync-lz/zapp` |
| leaf bundles | `/srv/bulk/libzync-board/leaves` |
| prep state | `/var/lib/libzync-board/{out,cl,trie}`; `/srv/bulk/libzync-board/{out,cl,trie}` are symlinks to them |
| hosts | `/opt/hazync-lz/bin/host` (coordinator, checks), `/srv/bulk/libzync-board/bin/host_lz` (the pass) and `/srv/bulk/libzync-zapp/bin/host` (the zyncAPP follower); all must print the board's image for `method-id` (`46666b6f…` after the v0.26.0 reset) |
| code | the checkout at `/opt/hazync-lz` |
| local backups | `/srv/bulk/hazync/backups-lz` |
| the first board's record, read-only | `/var/lib/hazync`, and `proofs-37987b85/`, `spine-37987b85/` in R2 and B2 |
| the `8888d59c` board's record, after the v0.26.0 reset | `/var/lib/hazync-lz.8888d59c`, `/root/lz-8888d59c.db`, and `proofs-8888d59c/`, `spine-8888d59c/` in R2 and B2 ([`libzync/RESET_v026.md`](libzync/RESET_v026.md)) |

**Is it healthy?**

```bash
curl -s 127.0.0.1:8899/api/meta        # "libzync": true, and the method_id of the era (below)
curl -s 'https://api.hazync.org/api/state?slim=1' | head -c 400
systemctl list-timers 'hazync-lz-*' 'libzync-*' 'hazync-check-*'
systemctl --failed
scripts/check-deployment.sh --local    # read the libzync section; its CORE section FAILs by design after the switch (open item)
```

`method_id` is the host's image (`46666b6f…` since v0.26.0). A board handing over to a new image (`LZ_HANDOVER_AT`, the
`pre` and `post` eras) is [`../../docs/HANDOVER.md`](../../docs/HANDOVER.md) §5; no release so far hands over.

The checks alert through `hazync-alert@` exactly as in [Alerts](#alerts) below. A stalled frontier with healthy units is
usually a claim, not a fault: see the proving-fleet notes in [`docs/OPERATIONS.md`](../../docs/OPERATIONS.md) §0.3.

**Releasing and updating.** Cutting a release: [`docs/BUILD_AND_RELEASE.md`](../../docs/BUILD_AND_RELEASE.md).
Updating the coordinator code is §1a with the libzync unit:
`UNIT=hazync-lz-coordinator /opt/hazync-lz/coordinator/deploy/deploy-coordinator.sh <tag>` (it checks
`127.0.0.1:${COORD_PORT:-8899}` afterwards). A new **host with the same image id** is installed as both hosts above. A
release that **changes the image id** also needs the board pass restarted, because every leaf is stamped with the
image that prepared it: follow [`libzync/SWITCH.md`](libzync/SWITCH.md) step 0, including reinstalling the `lz` units
(they carry the id in `--method-id` / `HAZYNC_METHOD_ID`; `scripts/check-versions.sh` fails a repo whose units name
another image than `reproduce/LIBZYNC_IDS`, and `check-deployment.sh --local` a box whose installed units do). A
release whose board **restarts from genesis** is [`libzync/RESET_v026.md`](libzync/RESET_v026.md) (v0.26.0). ⚠ A
restart from genesis that keeps the board's state directory must also delete `check-spine.seen` beside
`coordinator.db` (or `$SPINE_SEEN_FILE`): it records that this board once had a genesis proof, so until it goes
check-spine treats the empty new board as a LOST genesis proof and alerts every 10 minutes (hazync-admin#14).

### Following the tip: D1 (the tip run) and Coin check's tip mode — deploy on hazync-proof

Not deployed yet. What it is: [`../../docs/libzync/REORG.md`](../../docs/libzync/REORG.md) §19 and
[`../../docs/libzync/ZAPP_FOLLOWER.md`](../../docs/libzync/ZAPP_FOLLOWER.md) §14. The paper prep (`libzync-prep`) follows
the node's tip and serves every block from **X = 974,937**; the board pass keeps 1..974,936. Automatic reorg rewinds stay
**off**. Run as root on hazync-proof from a checkout of the merged commit (`R=/path/to/checkout`). Each step says how
to check it before the next; stop at the first check that does not hold.

**0. Before.** The board healthy, no alert, the paper prep still below X, the two runs agreeing:

```bash
curl -s 127.0.0.1:8899/api/meta | python3 -c 'import json,sys; m=json.load(sys.stdin); print(m["frontier"], m["reorg_alert"], m.get("tip_run"))'
journalctl -u libzync-prep -n 200 --no-pager | grep PREP_PROGRESS | tail -1      # h=... well below 974937
h=$(python3 -c 'import json; print(json.load(open("/var/lib/libzync-board/out/PREP_TIP.json"))["height"])')
cmp /var/lib/libzync-board/out/state_$h.json /var/lib/libzync-fast/out/state_$h.json && echo AGREE
df -h / /srv/bulk
```

If the paper prep is at or past 974,937, X must move above it, in all four places (REORG.md §19), before anything
else: its bundles below the new X are never cut.

The save point the restart will take (read-only, with the NEW runner from the checkout; it changes nothing). It must
name a save point near the paper prep's position; **"NO complete save point" means stop here** (a start would refuse,
exit 3; it used to clear the stores and restart from genesis). MEASURED 20.11.2026: `would continue from
state_449750.json (449751..follow); trie meta at 449750`.

```bash
LZ_ROOT=/srv/bulk/libzync-prep LZ_HI=follow LZ_RUN_DRYRUN=1 bash $R/coordinator/deploy/libzync/libzync-prep-run.sh
```

The paper prep's paths, memory and units as the repo expects them, and the board pass running the binary it has
installed (MEASURED 20.11.2026, read-only: all as shown):

```bash
realpath /srv/bulk/libzync-prep/out                                   # /var/lib/libzync-fast/out
ls -l /var/lib/libzync-fast/out/state_$(LZ_ROOT=/srv/bulk/libzync-prep LZ_HI=follow LZ_RUN_DRYRUN=1 \
  bash $R/coordinator/deploy/libzync/libzync-prep-run.sh | sed -n 's/.*state_\([0-9]*\)\.json.*/\1/p').json   # non-empty
systemctl show libzync-prep -p MemoryMax -p MemoryHigh                # infinity, infinity: memory.conf (and system.control) lift
                                                                      # the unit's 14G; a restart under 14G would OOM-loop at ~42 GB
PRE=$(git -C /opt/hazync-lz rev-parse HEAD)    # the commit the box's units came from: record it BEFORE step 2 moves it
for u in libzync-prep.service libzync-board-prep.service libzync-prep.service.d/run.conf libzync-prep.service.d/memory.conf \
         libzync-prep.service.d/cache.conf libzync-fetch.service.d/run.conf; do      # what steps 4 and 6 overwrite
  r=$(case $u in *.service) echo coordinator/deploy/libzync/$u;; libzync-prep.service.d/*) echo coordinator/deploy/dropins/libzync-prep-$(basename $u);;
      *) echo coordinator/deploy/dropins/libzync-fetch-run.conf;; esac)
  git -C $R show $PRE:$r | diff -q - /etc/systemd/system/$u >/dev/null && echo "same as $PRE: $u" || echo "DIFFERS (look before overwriting): $u"; done
# the units' own main processes, not a pattern (a pgrep -f pattern also matches the shell that runs it)
hostpid() { local m; m=$(systemctl show -p MainPID --value "$1"); for c in $(pgrep -P "$m") $m; do
  [ "$(cat /proc/$c/comm 2>/dev/null)" = host_lz ] && { echo "$c"; return; }; done; }
cmp /proc/$(hostpid libzync-board-prep)/exe /srv/bulk/libzync-board/bin/host_lz && echo "board pass runs its installed host"
```

The coordinator (user `hazync`) must read the tip run's files (MEASURED 20.11.2026: it does):

```bash
for d in /var/lib/libzync-fast/out /srv/bulk/libzync-prep/leaves /srv/bulk/libzync-prep/trie /srv/bulk/libzync-prep/blocks \
         /srv/bulk/libzync-board/blocks; do     # both block directories: without either the coordinator refuses to start (exit 3)
  sudo -u hazync test -r $d -a -x $d && echo "ok $d" || echo "CANNOT READ $d"; done
```

**1. Binaries** (built the release way; never a laptop build: memory `gotcha_host_rustc_moves_libzync_image_ids`):

- `host_lz` from this commit (`libzync-prep <lo> follow`, `HAZYNC_PREP_LEAF_FROM`): `host_lz method-id` must print
  `46666b6f…`. Install as `/srv/bulk/libzync-prep/bin/host_lz`. The board pass's host and the coordinator's host stay as
  they are. ⚠ `bin/host_lz` there today is ALREADY v0.27.0 (`4c79a0f1…`); the RUNNING paper prep is v0.26.1, a deleted
  inode (MEASURED 20.11.2026: `/proc/<pid>/exe` = `a051ccf5…` = `bin/host_lz.v0261`). The fallback is THAT binary (step
  4 copies it from the process).
- `zync-serve-tip`: `cd swiftsync-verify && cargo build --locked --profile zync-serve --features tip --bin zync-serve`,
  installed as `/opt/hazync-lz/bin/zync-serve-tip`; `zync-serve-tip --tip` without arguments prints the usage (a build
  without the feature or with `panic = "abort"` refuses `--tip`).

**2. The coordinator code** (inert without the tip-run drop-in), then the scripts:

```bash
UNIT=hazync-lz-coordinator /opt/hazync-lz/coordinator/deploy/deploy-coordinator.sh <tag>
curl -s 127.0.0.1:8899/api/meta | grep -o '"tip_run": null'        # the new code, one run
install -m 0755 $R/coordinator/deploy/libzync/libzync-prep-run.sh /srv/bulk/libzync-prep/bin/
install -m 0755 $R/coordinator/deploy/libzync/libzync-prep-run.sh /srv/bulk/libzync-board/bin/   # same behaviour for a height
install -m 0755 $R/prover/fetch_block_rpc.py /srv/bulk/libzync-prep/bin/        # `range 1 follow` (an old one dies on int("follow"))
grep -q '"follow"' /srv/bulk/libzync-prep/bin/fetch_block_rpc.py && echo FETCH_FOLLOW_OK
install -m 0755 $R/coordinator/deploy/libzync/hazync-lz-prune-leaves.sh /usr/local/sbin/hazync-lz-prune-leaves
install -m 0755 $R/coordinator/deploy/libzync/hazync-lz-zapp-follow-tip.sh /usr/local/sbin/hazync-lz-zapp-follow-tip
```

**3. The coordinator follows the tip run** (before the paper prep restarts, so a rewind there always has its ack):

```bash
install -d -o hazync -g hazync /var/lib/hazync-lz/reorg-acks-tip
install -m 0644 $R/coordinator/deploy/dropins/hazync-lz-coordinator-tip-run.conf /etc/systemd/system/hazync-lz-coordinator.service.d/tip-run.conf
systemctl daemon-reload && systemctl restart hazync-lz-coordinator
journalctl -u hazync-lz-coordinator -n 50 --no-pager | grep -E 'tip run +blocks from 974937|the tip run \(REORG'   # the first, never the second
curl -s 127.0.0.1:8899/api/meta | python3 -c 'import json,sys; m=json.load(sys.stdin); print(m["tip_run"], m["reorg_alert"])'
```

`tip_run.from` 974937, `fences` `{}` (no reorg stop marker), `claim_first` true, `reorg_alert` null. The unit failing
with exit 3 names the configuration it refuses (a missing or unreadable block directory among them). Rollback before
any tip block is verified: delete `tip-run.conf`, daemon-reload, restart; after: "Rolling back the tip run" below.
Tip blocks are claimed first only by workers that say they can prove them (`HAZYNC_TIP=1` on a `hazync run` box, or
the tip rig's `tip_board.py`) or have shown it (a tip block of theirs verified within an hour of its claim). The sponsor
bot never claims (it proves the heights a sponsorship names, `hazync-worker run <n>`), so it carries no flag and proves
tip blocks only when someone sponsors them. **Who runs `HAZYNC_TIP=1` is the author's decision** (below, "after the
paper prep passes X"); with nobody, `hazync-lz-check-reorg` pages "TIP BLOCKS NOT PROVED" a day after X.

**4. The paper prep's units, then its ONE restart** (install step 5's checks first, so the stall check watches the
restart) (REORG.md §19: up to 250 blocks replayed, ~13 min at 0.32
blocks/s, then a slower hour while the trie cache refills, ESTIMATE):

```bash
set -e
# a way back, BEFORE anything changes: the running binary (a deleted file the process keeps open), the units and drop-ins
# as installed, the save point a start will take and the trie's meta
B=/srv/bulk/libzync-prep/fallback-$(date -u +%Y%m%d); mkdir -p $B
P=$(hostpid libzync-prep); [ -n "$P" ] || { echo "no host_lz under libzync-prep's MainPID"; exit 1; }
cp /proc/$P/exe $B/host_lz.running && sha256sum $B/host_lz.running         # a051ccf5… (v0.26.1) on 20.11.2026
[ -s $B/host_lz.running ] || { echo "the running binary was not copied: stop here"; exit 1; }
cp -a /etc/systemd/system/libzync-prep.service /etc/systemd/system/libzync-prep.service.d $B/
cp -a /etc/systemd/system/libzync-fetch.service.d $B/libzync-fetch.service.d
A=$(LZ_ROOT=/srv/bulk/libzync-prep LZ_HI=follow LZ_RUN_DRYRUN=1 bash $R/coordinator/deploy/libzync/libzync-prep-run.sh | sed -n 's/.*state_\([0-9]*\)\.json.*/\1/p')
[ -n "$A" ] || { echo "no complete save point: stop here"; exit 1; }
cp -a /var/lib/libzync-fast/out/state_$A.* $B/ && cp -a /srv/bulk/libzync-prep/trie/meta $B/trie.meta
# the new units
install -m 0644 $R/coordinator/deploy/libzync/libzync-prep.service /etc/systemd/system/
install -m 0644 $R/coordinator/deploy/dropins/libzync-prep-run.conf /etc/systemd/system/libzync-prep.service.d/run.conf
install -m 0644 $R/coordinator/deploy/dropins/libzync-fetch-run.conf /etc/systemd/system/libzync-fetch.service.d/run.conf
systemctl daemon-reload
systemctl show libzync-prep -p MemoryMax -p MemoryHigh                    # infinity, infinity (memory.conf): else STOP, a 14G
                                                                          # cap would kill the ~42 GB prep at every start
systemctl show libzync-prep -p Environment --value | tr ' ' '\n' | grep -E '^(LZ_HI|HAZYNC_PREP_LEAF_FROM|HAZYNC_REORG_ACK)'
#   LZ_HI=follow  HAZYNC_PREP_LEAF_FROM=974937  HAZYNC_REORG_ACK_DIR=/var/lib/hazync-lz/reorg-acks-tip  (no HAZYNC_REORG_ACK=0)
systemctl stop libzync-prep libzync-fetch
LZ_ROOT=/srv/bulk/libzync-prep LZ_HI=follow LZ_RUN_DRYRUN=1 bash $R/coordinator/deploy/libzync/libzync-prep-run.sh
#   the save point after the stop (it may have saved one more): stop here on "NO complete"
# optional, the stores themselves (cl 21 GB + trie ~95 GB at 448,000, MEASURED; /srv/bulk has 3.3 TB free): ~115 GB at
# ~40 MB/s is 48 min or more, and the stall check (step 5) pages after an hour behind the node: that page is expected
cp -a /srv/bulk/libzync-prep/cl $B/cl && cp -a /srv/bulk/libzync-prep/trie $B/trie
systemctl start libzync-fetch libzync-prep
journalctl -u libzync-prep -f        # "libzync-prep: <A+1>..follow from state_<A>.json", "CONTINUING its chain"
```

Checks within minutes: `systemctl is-active libzync-fetch libzync-prep` (both), the fetcher writing files
(`ls -t /srv/bulk/libzync-prep/blocks | head -3` changes); `/srv/bulk/libzync-prep/out/PREP_TIP.json` exists and moves (`"undo_keep": 2016`);
`/srv/bulk/libzync-prep/trie/GEN` and `roots.log` exist; `/srv/bulk/libzync-prep/out/reorg/u_*.bin` appear; no
`PREP_MISMATCH` (its `HAZYNC_PREP_CHECK` still runs). Within the hour: `PREP_PROGRESS` back near 0.3 blocks/s.
`systemctl is-active libzync-prep` must stay active: an `inactive` with exit 0 means an old runner read `LZ_HI=follow`
(step 2 skipped); a restart loop (exit 101) an old host (step 1). A start that refuses the save point ("no forest
marker", the tracked-flags marker) is a host/run mismatch: put `$B/host_lz.running` back as `bin/host_lz`, and the
units and drop-ins from `$B` (daemon-reload), and look
(the save points carry both markers, MEASURED 20.11.2026, so this is not expected).

**5. The checks that follow the tip run** (they read only, and say "not checked" until the tip run's `PREP_TIP.json`
exists):

```bash
install -m 0644 $R/coordinator/deploy/libzync/hazync-lz-check-proofs.service $R/coordinator/deploy/libzync/hazync-lz-prune-leaves.service \
  $R/coordinator/deploy/libzync/hazync-lz-check-reorg.service /etc/systemd/system/
systemctl daemon-reload
systemctl start hazync-lz-check-reorg && journalctl -u hazync-lz-check-reorg -n 3 --no-pager     # "ok: …" (not "TIP RUN STALLED")
systemctl start hazync-lz-prune-leaves && journalctl -u hazync-lz-prune-leaves -n 5 --no-pager   # "tip run from 974937, node tip …: deleted 0"
```

**The engine board's zAPP units are installed by hand** (not by `engine/install-board.sh`), so each must be ENABLED, not
only started, or it stays off after a reboot. On 29.12.2026 the host shut the box down; the tip follower's timer had
been started on 21.12 but never enabled, so Coin check answered 502 and liveness and deposit stayed at 118,291 for a day,
with nothing paging. After any reboot, and when installing:

```bash
systemctl enable --now hazync-engine-zapp-follow.timer hazync-engine-zapp-follow-tip.timer hazync-engine-check-zapps.timer
systemctl enable hazync-engine-zync-serve hazync-engine-zync-serve-tip hazync-engine-zapp-liveness hazync-engine-zapp-deposit
systemctl list-unit-files 'hazync-engine-*' --state=disabled   # nothing zAPP-related here
```

**6. Coin check's tip mode, beside today's service** (ZAPP_FOLLOWER §14, Z3):

```bash
install -d -o hazync -g hazync /var/lib/hazync-lz/zapp-tip; install -d /srv/bulk/libzync-zapp-tip
install -m 0644 $R/coordinator/deploy/libzync/hazync-lz-zync-serve-tip.service $R/coordinator/deploy/libzync/hazync-lz-zapp-follow-tip.service \
  $R/coordinator/deploy/libzync/hazync-lz-zapp-follow-tip.timer $R/coordinator/deploy/libzync/libzync-board-prep.service /etc/systemd/system/
systemctl daemon-reload
systemctl restart libzync-board-prep          # HAZYNC_TRIE_RETAIN_MAX=8000 (inert without a PIN); replays <= 250 small blocks
systemctl enable --now hazync-lz-zapp-follow-tip.timer     # NOT the zync-serve-tip service: the follower starts it
journalctl -u hazync-lz-zapp-follow-tip -n 20 --no-pager
cat /var/lib/libzync-board/trie/PIN            # the spine's height: the board pass now holds roots from its next save point
```

Until the spine reaches a height the board pass holds (its first logged root is 8,751; then the first save point after
the pin) the follower logs "does not hold (yet)" or "released … pinned now"; that is expected. Watch the retained
slots: `du -sh /var/lib/libzync-board/trie/retain`.

**7. The switch** (once the follower serves: `cat /var/lib/hazync-lz/zapp-tip/at.json`):

```bash
python3 $R/coordinator/deploy/libzync/hazync-lz-zapp-compare.py      # "N of N facts equal at <H>", exit 0; else stop here
# hazync-lz-coordinator.service.d/zync-serve.conf:
#   ZYNC_SERVE_URL=http://127.0.0.1:8602  ZYNC_PROOF=/var/lib/hazync-lz/zapp-tip/proof.rcpt  ZYNC_RELAY_AT=1
systemctl daemon-reload && systemctl restart hazync-lz-coordinator
curl -s 127.0.0.1:8899/api/zync/tip                    # {"tip": H, "at": [...]}
systemctl disable --now hazync-lz-zapp-follow.timer hazync-lz-zync-serve
```

Then the web change (`hazync-web` branch `web/zapp-at`, Coin check asks at its proof's height) in any order. Rollback:
the old `zync-serve.conf`, `systemctl enable --now hazync-lz-zync-serve hazync-lz-zapp-follow.timer`.

**Rolling back the tip run** (the full set; deleting `tip-run.conf` alone is NOT a rollback once a tip block is
verified: the board would look for those blocks' states in the board pass, find none, and latch its reorg alert, and
`check-proofs` would fail them):

```bash
systemctl stop hazync-lz-coordinator
sudo -u hazync env $(systemctl show -p Environment --value hazync-lz-coordinator) \
  python3 /opt/hazync-lz/coordinator/server.py --reorg-to 974936 --yes      # tip rows aside as records (dry run first, without --yes)
rm /etc/systemd/system/hazync-lz-coordinator.service.d/tip-run.conf
# the paper prep: no coordinator acks its rewinds any more
#   libzync-prep.service: HAZYNC_REORG_ACK=0 back (instead of HAZYNC_REORG_ACK_DIR); run.conf: LZ_HI=974936, no
#   HAZYNC_PREP_LEAF_FROM / HAZYNC_PREP_LEAF_WINDOW; libzync-fetch run.conf: LZ_HI=974936
# the checks: hazync-lz-check-proofs without HAZYNC_LZ_TIP_FROM / HAZYNC_LZ_TIP_STATE_DIR / CHECK_PROOFS_COORD;
#   hazync-lz-prune-leaves without TIP_LEAVES; hazync-lz-check-reorg without the CHECK_TIP_RUN_* lines
systemctl daemon-reload && systemctl start hazync-lz-coordinator && systemctl restart libzync-prep libzync-fetch
```

Rolling back Coin check's tip mode alone: the old `zync-serve.conf` (without `ZYNC_RELAY_AT`), `systemctl enable --now
hazync-lz-zync-serve hazync-lz-zapp-follow.timer`, `systemctl disable --now hazync-lz-zapp-follow-tip.timer
hazync-lz-zync-serve-tip`, and remove `trie/PIN` from both prep tries (the cap releases it anyway).

**After the paper prep passes X = 974,937** (ESTIMATE ~19 days after the restart: it was at ~450,000 on 20.11.2026 at
~0.3 blocks/s; dated: check from about 9 December 2026). `hazync-lz-check-reorg` pages if this goes wrong ("TIP RUN NOT
ENGAGED", "TIP RUN MISCONFIGURED"); by hand:

```bash
ls /srv/bulk/libzync-prep/leaves/leaf_974937.bin                   # its first tip bundle (or block 974,937 already proven)
cat /var/lib/libzync-fast/out/RUN.json                             # leaf_from 974937, leaf_window 12000
curl -s 127.0.0.1:8899/api/meta | python3 -c 'import json,sys; print(json.load(sys.stdin)["tip_run"])'   # servable_high >= 974937
sudo -u hazync sqlite3 -readonly /var/lib/hazync-lz/coordinator.db \
  "SELECT COUNT(*) FROM ranges WHERE lo >= 974937 AND claimed_at > strftime('%s','now') - 3600"   # tip claims in the last hour
sudo -u hazync sqlite3 -readonly /var/lib/hazync-lz/coordinator.db \
  "SELECT COUNT(*), datetime(MAX(ts),'unixepoch') FROM vranges WHERE lo >= 974937"               # tip blocks proved, the newest
```

**Who proves tip blocks (the author's decision).** `TIP_CLAIM_FIRST` offers tip blocks first only to workers that set
`HAZYNC_TIP=1`, and nothing on the box does today. Candidates: a `hazync run` loop with `HAZYNC_TIP=1` on a capable box
(a tip block is ~200 s on 4 RTX PRO 6000s, MEASURED in Phase 5; one large card, ESTIMATE tens of minutes), the tip rig
(`tip_board.py` sends the flag with `HAZYNC_TIP=1`; it points at `api.hazync.org`, the libzync board since 12.11.2026,
and was built to prove the first board's blocks: that it proves libzync blocks is NOT verified), or sponsorships of tip
blocks for the sponsor bot. Without one, ~4,500 bundles wait from X and 144 more a day, and
`hazync-lz-check-reorg` pages "TIP BLOCKS NOT PROVED" after a day (`CHECK_TIP_PROOF_STALE_S`).

**8. Afterwards:** `scripts/check-unit-drift.sh` (the new `tip-run.conf` and units are in the repo) and
`scripts/check-deployment.sh --local`. `TIP_CLAIM_FIRST` is on (REORG.md §19, decision 3); who sets `HAZYNC_TIP=1` is
the decision above.

---

# The first (CORE) board, before 1.0

Stand up the coordinator **co-located with the archive-node bridge and a full `bitcoind`** on one box, and
wire it under **one domain** (`hazync.org`) through an nginx proxy — the box is invisible
backend infrastructure, like the existing `/api/pool/vmN/` proxies.

```
  hazync.org          the page (story + live board), served from the web root
  api.hazync.org/api/…    proxied to the bridge box (state / claim / submit / witness)
        one URL for people · one box for data
```

**Architecture (current — post-cutover 2026-07-23):** `bitcoind` (full node) → `hazync-bridge.service`
(drives one resident Utreexo forest forward and writes per-block bundles to `HAZYNC_BRIDGE_OUT`) →
coordinator (serves those bundles via `/api/witness/<n>` as a local read, and **verifies** submitted
receipts on CPU — no GPU). Proving + folding happen on contributors' GPU boxes. The older separate
cheap-CPU box with a pre-generated per-block-witness window is **retired** (see the note at the end).

---

## 0. Build the `host` binary (needs muscle, briefly)

Building `host` (RISC0 + Bitcoin Core) wants real RAM/CPU — a $10/mo box will choke. Build it once on a
capable box (or reuse a GPU box), then copy just the binary to the cheap coordinator.

```bash
git clone https://github.com/hazync/hazync /opt/hazync && cd /opt/hazync
./provision-vps.sh                 # CPU build (do NOT set GPU=1 — the coordinator only verifies)
# → /opt/hazync/prover/target/release/host
```

Verifying is light, so the cheap coordinator box runs the binary fine — only the *build* needs muscle.

## 1. Coordinator box

```bash
sudo useradd -r -m -d /opt/hazync -s /usr/sbin/nologin hazync   # or reuse an existing user
# Every data path in the shipped units is under /var/lib/hazync, and nothing here creates it. It must
# exist and be hazync-owned BEFORE the first start, or sqlite cannot create the DB and the service
# dies at startup with "unable to open database file".
sudo install -d -o hazync -g hazync /var/lib/hazync /var/lib/hazync/coord_state /var/lib/hazync/proofs \
     /var/lib/hazync/spine /var/lib/hazync/witnesses /var/lib/hazync/bridge_bundles
# place the repo at /opt/hazync (host binary at /opt/hazync/prover/target/release/host)
# The bridge unit authenticates to bitcoind with its own rpcauth datadir,
# /var/lib/hazync/bitcoin-client — set that up first; see coordinator/deploy/dropins/README.md.

# Run a full bitcoind on this box (no-prune). Then start the archive bridge: it drives the accumulator
# forward and writes per-block bundles the coordinator serves — there is NO witness window to pre-generate.
sudo cp coordinator/deploy/hazync-bridge.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now hazync-bridge     # emits bundles into HAZYNC_BRIDGE_OUT

# the checkout stays root-owned: the services write only under /var/lib/hazync
sudo cp coordinator/deploy/hazync-coordinator.service /etc/systemd/system/    # HAZYNC_BRIDGE_OUT must point at the bridge's bundle dir
sudo systemctl daemon-reload && sudo systemctl enable --now hazync-coordinator
curl -s localhost:8899/api/state | head -c 300      # smoke test
# Migrating an EXISTING coordinator onto this box? The ORDER is the durable part, and it outlived the
# script: take a WAL-consistent DB snapshot (sqlite `.backup`, safe while the old coordinator still
# serves), copy it and the receipts across, verify the new board renders identically, repoint the nginx
# proxy, and decommission the old box ONLY after that. `migrate-coordinator.sh` performed exactly this
# for the 2026-09-16 cutover and was retired on 2026-09-19 — it hard-coded that migration's two hosts and
# relayed through a workstation because the boxes had no mutual trust, which is not the general case.
```

`TIP_HEIGHT` is a **floor**, not the ceiling, and it is the *last* of three answers the coordinator
consults. `chain_tip()` takes the highest of: the node height published by the tip timer (below),
the highest bundle the bridge can serve, and this constant. Each is a lower bound on the truth and
none is reliably the truth alone.

**Do not hand-set this to "the real chain tip" and consider it done.** A constant is correct on the
day it is written and wrong every day after. Install the tip timer in §1b so the real height is
published automatically; leave `TIP_HEIGHT` at whatever the unit ships with, as the fallback for when
the publisher is absent or stale. Setting it too low understates % complete and, worse, rejects valid
submissions above it as out of range.

`RANGE_SIZE=1000`. The unit binds `127.0.0.1` (behind the proxy); if the web box is a different
machine, firewall `:8899` to the web box only — see §7, and note that a private-network IP is NOT
available on this topology.

## 1b. Publish the node height (required for a correct chain tip)

The coordinator runs as `hazync`, and bitcoind's datadir is typically mode 700 with a 600 cookie owned
by root, so it cannot ask the node how tall the chain is. A small root-side timer publishes the height
to a file instead, and the coordinator reads that.

Without this the board advertises a compiled-in constant. It happened: the public board showed a chain
height of 958,301 while the node was at 962,795, drifting further every day, and submissions for real
blocks above the constant were refused.

```bash
sudo install -m 0755 coordinator/deploy/hazync-node-tip.sh  /opt/hazync/coordinator/deploy/
sudo install -m 0644 coordinator/deploy/hazync-node-tip.service /etc/systemd/system/
sudo install -m 0644 coordinator/deploy/hazync-node-tip.timer   /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now hazync-node-tip.timer
sudo systemctl start hazync-node-tip.service        # publish once now
cat /var/lib/hazync/node_tip                        # should print the node's height
```

Check `HAZYNC_BITCOIN_DATADIR` and `TIP_FILE` in the unit match this box. The file must be readable by
the coordinator's user; the script chowns it to `hazync:hazync` by default (`TIP_FILE_OWNER`).

Knobs, all optional:

| Variable | Default | What it does |
|---|---|---|
| `TIP_FILE` | `/var/lib/hazync/node_tip` | where the height is published and read |
| `TIP_FILE_MAX_AGE` | `3600` | older than this and the file is ignored, falling back to the floor |
| `TIP_FILE_OWNER` | `hazync:hazync` | ownership the publisher sets |

The staleness window is the point of the design. A height left behind by a dead publisher looks
exactly like a live one, so anything older than `TIP_FILE_MAX_AGE` is treated as absent. A broken node
degrades to the old floor behaviour instead of pinning the board to a number that has quietly stopped
moving. The timer refreshes every 5 minutes, so an hour is roughly a dozen consecutive failures before
the board notices.

The publisher writes atomically and writes **nothing** on failure, so a node that is still starting
leaves the last good height in place rather than truncating it.

## 1a. Updating a running coordinator

**Deploy by moving the checkout to a tag. Do not copy files into it.**

```bash
DRY_RUN=1 ./coordinator/deploy/deploy-coordinator.sh v0.13.1   # what would change
./coordinator/deploy/deploy-coordinator.sh v0.13.1             # do it
```

The script fetches, refuses if tracked files were edited in place, backs up `coordinator/`, checks
out the tag, and **restarts only if `coordinator/server.py` actually changed** — then verifies the
unit is active and `/api/state` answers 200. Per-box differences belong in the systemd unit's
environment (`COORD_DB`, `COORD_PROOFS`, `HAZYNC_HOST`, `TIP_HEIGHT`, …), never in edited files.

**Why this is the method, and `scp server.py` is not.** Copy-and-restart works, and it is how the box
reached 144 commits behind its own `HEAD` with three "modified" tracked files that were really newer
copies pasted over an old tree (#48). `git describe` then described the checkout, and the checkout
described nothing — the box could not say what it was running.

The cost of that is not untidiness. Before the spine/fold deploy the live `server.py` had to be diffed
against every plausible commit to establish that overwriting it would not destroy a production fix. It
happened to match `93b9bff` exactly, so the deploy was provably additive — but that was luck. The next
time the answer could be "matches nothing", with no way to tell a stale copy from a deliberate one.

**A restart is not free.** It interrupts a live proving fleet mid-submission, so the script decides on
the served file rather than on "something changed". Checking out `v0.13.1` on 2026-08-01 changed no
served file and the right number of restarts was zero — the unit was never touched, and the board did
not notice.

If the script refuses because someone edited in place: commit the change upstream and deploy a tag
containing it. `--force` discards it (after the backup) and should be the rare case, not the habit.

---

## 2. Wire the API hostname (on the WEB box)

`coordinator/deploy/nginx-hazync.conf` is an engine board's proxy: Part A in nginx's `http { }` context, Part B as the
API hostname's own server block (api.hazync.org's live file is hazync-web's `deploy/nginx-api.hazync.org.conf`). Set
`server_name` and `proxy_pass` (the coordinator box's address, port 8920), then:

```bash
sudo certbot --nginx -d api.example.org
sudo nginx -t && sudo systemctl reload nginx
curl -s https://api.hazync.org/api/state | head -c 300   # now reachable via the domain
```

## 3. Go-live page (one page) — DONE

The page is not in this repository: `hazync.html` and `hazync-party.html` live in the website's own
repository and web root. As recorded when this step was done: `hazync.html` already carries the live Proof Party (`#party` section) in one scroll, wired to the proxied
API (`/hazync/api/...`), and `hazync-party.html` redirects to it. Until this proxy is live it shows a
clearly-labelled **sample-data preview**; the moment `/hazync/api/state` returns real progress it flips to
live data automatically. Nothing to do here except stand up steps 1–2.

## 4. Prove the loop as a downloader

On any box (the coordinator itself can prove the tiny early blocks on CPU — no GPU needed to seed):

```bash
export COORD_URL=https://hazync.org/
export HAZYNC_HOST=/path/to/host WITNESS_DIR=/tmp/w
./coordinator/hazync id yourname
./coordinator/hazync run 1          # claim → fetch witness → prove → sign → submit → verify
```

Watch the frontier tick up and your name land on the board. That's the public onboarding path proven
end to end.

## 5. Seed real proofs

Prove blocks 1..N to build a genuine genesis frontier. Tiny early blocks are CPU-provable (~60–110s
each) — no GPU capital needed to seed. Scale with a GPU box later.

## 6. Then post to Delving — DONE (historical)

Once the page feels right and the board shows real (even if small) frontier data. The post is linked
from the top of the root `README.md`.

---

## 7. Harden for a public launch

Before opening submissions to the public (a Delving/HN post), do these — they close the DoS and
data-durability gaps a public write endpoint exposes:

- **nginx rate/conn limits + micro-cache.** Use the updated `coordinator/deploy/nginx-hazync.conf`: it
  adds `limit_req`/`limit_conn` (an anonymous GET flood on `/api/state` is otherwise the cheapest
  board-takedown), a 1-second cache on `/api/state`, and `client_max_body_size 8m` (else folded
  multi-block receipts 413 at the proxy). Part A of that file goes in the `http { }` context — remember
  `sudo mkdir -p /var/cache/nginx/hazync && sudo chown www-data: /var/cache/nginx/hazync`.
- **Secure bind.** The unit binds `127.0.0.1` (behind the proxy). If the coordinator is a separate box,
  firewall `:8899` to the web box.

  ⛔ **This previously said "set `COORD_BIND` to its private-network IP (not `0.0.0.0`)". That is not
  possible on the live topology and the instruction was unfollowable** (hazync#218). The coordinator
  has `lo`, one PUBLIC `eth0` and `docker0`; the web box proxies to
  it **over the public internet**. (Measured on the ORIGINAL coordinator, `152.53.93.164`, retired
  2026-09-19; the topology argument is unchanged on server 1, `159.195.207.224`.) There is no private IP to bind, and `COORD_BIND=127.0.0.1` would
  take the board dark. `COORD_BIND=0.0.0.0` is correct here — the access control is the firewall,
  not the bind address.

  Measured on the coordinator 2026-09-08: `ufw` **active**, default deny incoming, `22` and `8333`
  open, and `:8899` reachable only from the web box. The `INPUT` chain also carries hand-added rules
  ahead of ufw's (`-P INPUT DROP`, the `--dport 8899` ACCEPTs, then a DROP), so **there are two
  sources of truth for one port** — read `iptables -S INPUT` as well as `ufw status`, or you will
  believe a rule that something else overrides.

  ✅ Removed 2026-09-08: a hand-added ACCEPT for `94.237.17.228`, an UpCloud prover in the same range
  as the retired `hazync-b200` — 0 packets in 90 s against the web box's 1,690, and gone from the
  account. Its `RATE_EXEMPT` entry went with it (hazync#218).

  ⛔ **Retire the exemption when you retire the box.** A stale firewall ACCEPT lets a stranger reach
  the port; a stale `RATE_EXEMPT` entry lets them reach it WITHOUT LIMITS, which is the flood this
  section exists to stop. Provider addresses go back to a pool when a box is deleted.
  ⚠ And do not judge an allow-rule by its packet counter alone — a dormant counter shows silence, not
  decommissioning. That rule was referenced in two places and described as "our own prover"; what
  settled it was the account inventory.
  The server now **refuses to bind a public interface** while verification/signatures are permissive
  (`VERIFY_MODE=mock`, `COORD_ALLOW_MOCK`, missing sig lib, `COORD_ALLOW_UNSIGNED`) unless you set
  `COORD_ALLOW_PUBLIC_INSECURE=1` — so a misconfigured redeploy fails loudly instead of crediting
  unverified receipts.
- **Trusted proxy.** The coordinator only honours `X-Forwarded-For` from `TRUSTED_PROXIES`
  (default `127.0.0.1,::1`); set it to the proxy's address if the proxy is remote, else the rate limit
  is bypassable.

## Tunables (claim lifecycle, folding, wide ranges)

The defaults are what the coordinator does when a variable is unset.

| Variable | Where | Default | Effect |
|---|---|---|---|
| `MAX_ATTEMPTS` | coordinator | `3` | Park a range as `failed` after this many **block-implicating** failures |
| `MAX_ENV_FAILURES` | coordinator | `12` | Looser cap for **capacity** failures (OOM, worker restarts) |
| `CLAIM_WIDTH` | coordinator | `1` | blocks per claim-next assignment; `1` = per-block |
| `CLAIM_TTL` | coordinator | `3600` | A claim stops being held after this long with no heartbeat |
| `CLAIM_GRACE` | coordinator | `600` | …or after this long if it never sent one (#296) |
| `CLAIM_MAX` | coordinator | `86400` | …and after this long regardless |
| `HAZYNC_FOLD_CONCURRENCY` | worker CLI | `1` | Folds run concurrently within a tree level |

Two counters, not one, because attempt counting alone cannot tell *"this block is unprovable"* from
*"this box was full"*. An OOM signature or a deliberate shutdown is evidence about the machine; a parse
error or image-id mismatch is evidence about the block. Without the split, a capacity incident parks
perfectly good blocks — which is backwards, since parking exists to stop burning GPU on blocks that
genuinely cannot be proved.

`HAZYNC_FOLD_CONCURRENCY` is bounded by **GPU VRAM** and overcommitting does not degrade gracefully — it
OOMs mid-fold. Measured on a 46 GB L40S: K=1 → 8,949 MiB peak; K=2 → 11,742 MiB and 1.5x faster; K=4 →
OOM. A single fold already drives the GPU to 100% utilisation, so the win is scheduling-gap sized, not
linear in K. There is no safe auto-detect across card sizes; raise it per box.

### Staged rollout

Deploy in this order, verifying each before the next. Each stage is independently reversible.

1. **`backup.sh`** — inert until `BACKUP_REMOTE` is set. Verify: the next nightly run still writes a
   snapshot. Rollback: restore the file.
2. **Worker CLI** — deploy to **one** worker first, leave the others on the old build. Verify: that
   worker proves and submits several blocks. Rollback: put back the previous worker CLI (the
   `hazync-worker` asset of the prior release). This used to name `/root/v10_hazync_cli`, a pre-#58 path.
3. **Coordinator** — take a fresh DB backup first. The schema migration is **additive**, and the
   previous coordinator runs unchanged against the migrated schema, so rollback is a file swap and a
   restart, *not* a backup restore. Verify: claims granted, submits verified, frontier advancing, and
   `/api/state` returning its `failed` and `blocked` fields (`blocked` replaced `frontier_blocker`,
   which was removed in `d8d71d2`).
4. **`CLAIM_WIDTH`** — as its own change, never on the same restart as step 3, or a regression is
   ambiguous between the two. Verify by watching a range **COMPLETE**: claim, prove, fold locally,
   submit, frontier advances by the full width.

   ⚠️ **Widening was tried at 1000 on 2026-07-28 and stalled the board.** A 1000-block range is a
   ~67-minute commitment; a hard failure anywhere in it discards the entire range, and with OOMs
   occurring regularly not one range completed. Throughput fell from 2,220 blocks/hr to 1 block in 40
   minutes while the GPUs stayed busy, because the frontier cannot advance until a range COMPLETES.
   Failure probability scales with duration — pick a width the board can reliably finish (start at
   100, not 1000), and treat "a worker is progressing through a range" as NOT the same evidence as
   "a range completed".

Before deploying to a live coordinator, dry-run the migration against a **copy of the real DB** (the
newest backup snapshot works). A migration that fails on production is the worst place to discover it.

## Alerts

Every hazync failure pushes to a phone via [ntfy](https://ntfy.sh). Added 2026-09-14, after the G1
retention check had failed every night since 2026-09-12 with nobody knowing.

| what | where it runs | fires when |
|---|---|---|
| `OnFailure=hazync-alert@%n.service` | coordinator: retention check, backup, node tip, coordinator, bridge | the unit enters `failed` |
| `ExecStopPost=+hazync-alert.sh --crash %n` | coordinator: `hazync-coordinator`, `hazync-bridge` | an unclean stop (`SERVICE_RESULT != success`), max 1 per unit per 15 min |
| `hazync-watchdog.timer` (every 5 min) | **web box** | `/api/meta` fails 2 probes in a row (direct and via nginx); re-sends hourly, one RECOVERED |

⚠ The crash hook is not optional: `Restart=always` with `RestartSec>=3` never reaches systemd's start
limit, so a crash-looping coordinator never enters `failed` and `OnFailure=` never fires. ⚠ The
watchdog is off-box on purpose: a dead coordinator runs no hook of its own.

Config: `/etc/hazync/alert.env` (`0600 root`) holds `NTFY_URL=https://ntfy.sh/<topic>` on BOTH boxes.
The topic is the only secret (anyone with it can read and post) and is not in git. Subscribe to it
in the ntfy app.

```bash
# coordinator (root)
install -m 0755 coordinator/deploy/hazync-alert.sh /usr/local/bin/
install -m 0644 coordinator/deploy/hazync-alert@.service /etc/systemd/system/
for u in hazync-coordinator hazync-bridge hazync-coordinator-backup hazync-retention-check hazync-node-tip; do
  install -D -m 0644 coordinator/deploy/dropins/$u-alert.conf /etc/systemd/system/$u.service.d/alert.conf
done
systemctl daemon-reload                      # no restart needed; ExecStopPost= applies to the next stop
# the board box (libzync on RISC Zero): the prep and fetch units stop with exit 4 at a reorg (docs/libzync/REORG.md §11) and must
# FAIL and alert, which needs both their unit files (RestartPreventExitStatus=) and these drop-ins (OnFailure=)
for u in libzync-prep libzync-fetch libzync-board-prep libzync-board-fetch; do
  install -m 0644 coordinator/deploy/libzync/$u.service /etc/systemd/system/
  install -D -m 0644 coordinator/deploy/dropins/$u-alert.conf /etc/systemd/system/$u.service.d/alert.conf
done
systemctl daemon-reload                      # takes effect at each unit's next start; scripts/check-unit-drift.sh
                                             # reports a running or enabled unit without its declared drop-in
# web box
sudo install -m 0755 coordinator/deploy/hazync-alert.sh coordinator/deploy/watchdog/hazync-watchdog.sh /usr/local/bin/
sudo install -m 0644 coordinator/deploy/watchdog/hazync-watchdog.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now hazync-watchdog.timer
```

**After a reorg** (docs/libzync/REORG.md §7, §17). Two things can need a person even when the rewind ran by itself:

- **An ack timeout** (prep `PREP_REWIND_NO_ACK`, exit 4): the coordinator was down or refused the record for more
  than 10 min. Once it serves again and its journal has no `[reorg] REFUSED`: `systemctl reset-failed
  libzync-board-prep libzync-board-fetch; systemctl start libzync-board-prep` (it reruns the rewind from
  `out/REWIND`), and `systemctl start libzync-board-fetch` if the fetcher has also exited (after its 3,600 s wait).
- **A sponsorship hold on the new branch**: a sponsorship that was `proven` above the fork goes back to `proving` and
  keeps its blocks for the sponsor bot alone; the frontier waits for the bot (alert after 6 h). Bot down: fix and
  `systemctl start hazync-sponsor-bot.service`; or release the hold by hand (REORG.md §7, the `UPDATE sponsorships`
  command).
- **`/api/meta.reorg_alert`** set (`hazync-lz-check-reorg` pages): a verified range in the window is not on prep's
  chain now, a reorg the board did not follow. It stays latched until a rewind below it is applied (REORG.md §11:
  `server.py --reorg-to F`).
- **Install the reorg pager** (once, on the board box, root):
  `install -m 644 coordinator/deploy/libzync/hazync-lz-check-reorg.{service,timer} /etc/systemd/system/ && systemctl
  daemon-reload && systemctl start hazync-lz-check-reorg.service && systemctl enable --now hazync-lz-check-reorg.timer`
  (it runs `/opt/hazync-lz/coordinator/deploy/libzync/hazync-lz-check-reorg.py`; `scripts/check-deployment.sh` checks the
  timer is enabled). ⚠ Install it only AFTER the coordinator with the reorg handling is running: it pages while there
  is no backstop heartbeat row yet (`meta.reorg_backstop_at`), which a coordinator from before never writes. Its "ok"
  line says how many ranges were compared, or that the last run compared nothing (prep's `out/REWIND` was there).
- **A latched alert a person has checked** (e.g. prep restarted from genesis under a fresh `LZ_ROOT`, REORG.md §11 step
  4: its states above its position are not there yet, so the board's rows read as off prep's chain until it catches
  up; rewind the board first with `--reorg-to F`): `sudo -u hazync env $(systemctl show -p Environment --value
  hazync-lz-coordinator) python3 /opt/hazync-lz/coordinator/server.py --reorg-ack` (then `--yes`). The backstop raises
  it again if the rows still mismatch.
- **Restoring proofs from the offsite copy after reorgs**: never by name alone. `hazync-offsite-proofs.py
  restore-plan --keys ... --bucket ... --method-id ... --depth 0` prints, per proof, the key to fetch (the newest
  `r<E>/` copy a `reorgs/<E>.json` marker points at, else the live name).

**Test the live path, not just the script** — a push that never reaches the phone is the failure:
`hazync-alert.sh "Hazync: test" "hello"` on each box, and on the coordinator a throwaway unit with
`ExecStart=/bin/false` + `OnFailure=hazync-alert@%n.service` proves the systemd wiring end to end.
`coordinator/deploy/test-alerting.sh` (CI) covers the scripts only.

## Integrity checks

Every proof and spine step is verified once, when it is submitted. These re-check what the board claims, and push to
the phone once when a check starts failing, at most hourly while it lasts, and once when it recovers
(`hazync-run-check.sh`). Exit codes: 0 holds, 1 integrity failure, 2 could not check. Both 1 and 2 push.

| Check | Where | When | Fails when |
|---|---|---|---|
| `check-spine.py` | coordinator | every 10 min | the genesis proof does not verify, is not from the canonical guest, disagrees with its head record, ends on a block hash or chainwork our archive node does not have at that height, or has not advanced for 2 h while block hi+1 is proven |
| `check-spine.py --url` | web box | every 10 min | the copy `api.hazync.org` serves does not verify, or its tip is not mempool.space's block at that height (blockstream.info as fallback). Explorers publish no chainwork |
| `check-continuity.py` | coordinator | every 10 min | a block from 1 to the spine's tip has no record of its own, a seam does not link (tip hash or boundary digest), block 1 does not start at genesis, or the last block does not end on the spine's tip |
| `check-proofs.py` | coordinator | nightly 04:17 UTC | a stored proof no longer hashes to the receipt that was accepted, no longer verifies, or verifies to a different range than its record |
| `check-unit-drift.sh` | coordinator | nightly 06:10 UTC | a live `*.conf` drop-in, or an `Environment=` key the units actually run with, appears in no repo file and is not listed in `unit-drift-allow.txt` |
| `hazync-check-disk.sh` | coordinator | hourly :49 UTC | free space on `/srv/bulk` or `/` falls below `HAZYNC_DISK_FLOOR_GB` (500 GB) — ~55 days of warning at the ~9 GB/day a tip-following bridge writes. ⚠ hazync-coord (one 2 TB disk, 916 GB node) runs 200 GB from a box-local `floor.conf` drop-in; see `unit-drift-allow.txt` |
| `hazync-check-board-progress.sh` | coordinator | every 20 min :03,:23,:43 UTC | `progress.proven` has not risen for `BOARD_IDLE_ALERT_SECS` (2 h) **while the board still has work**. ⛔ The gap this closes: 2026-10-06, the board sat idle for EIGHT HOURS with every other check green, because none of them asks whether work is LANDING. ⚠ Silent when nothing is claimable — an idle board with no work is finished, not broken |
| `hazync-check-breakers.sh` | coordinator | every 15 min :06,:21,:36,:51 UTC | a self-latching breaker file in `HAZYNC_BREAKER_PATHS` exists, meaning the service it guards is off and will stay off until a human deletes it. ⛔ Nothing else reports this: a unit skipped by `ConditionPathExists=` returns `Result=success`, so `OnFailure=` never fires. `hazync-sponsor-bot` latched on 2026-10-03 after four HTTP 503s and sat idle for two days having sent **zero** alerts |

Measured before switching them on (2026-09-15): the genesis proof verifies in 50 ms and its tip hash and chainwork
matched our node at block 41,539; the continuity walk took 0.24 s over 41,539 blocks with no gaps; one stored proof
verifies in 34-54 ms, so the nightly pass over 103,992 files is about 90 CPU-minutes.

```bash
# coordinator (root), from a checkout at the merged commit. Uses hazync-alert.sh and alert.env from "Alerts".
install -m 755 coordinator/check-spine.py            /usr/local/sbin/hazync-check-spine
install -m 755 coordinator/check-continuity.py       /usr/local/sbin/hazync-check-continuity
install -m 755 coordinator/check-proofs.py           /usr/local/sbin/hazync-check-proofs
install -m 755 coordinator/deploy/hazync-run-check.sh /usr/local/sbin/hazync-run-check
install -m 644 coordinator/deploy/hazync-check-{spine,continuity,proofs}.{service,timer} /etc/systemd/system/
systemctl daemon-reload
systemctl start hazync-check-spine.service hazync-check-continuity.service   # first runs: read them in the journal
systemctl enable --now hazync-check-spine.timer hazync-check-continuity.timer hazync-check-proofs.timer

# unit drift (hazync#380). Runs against `localhost` in the script's LOCAL mode, not over ssh: root has no
# authorized_key for root@localhost here, so an ssh round trip would fail every run and get muted.
# It keeps its OWN checkout at /var/lib/hazync-drift/repo and refreshes it each run -- /opt/hazync is
# behind main by design and /root/hazync-release moves with the release build, so comparing against
# either would report drift for config that is committed and fine.
install -m 755 coordinator/deploy/hazync-check-unit-drift.sh /usr/local/sbin/hazync-check-unit-drift
install -m 644 coordinator/deploy/hazync-check-unit-drift.{service,timer} /etc/systemd/system/
systemctl daemon-reload
systemctl start hazync-check-unit-drift.service        # first run: read it in the journal
systemctl enable --now hazync-check-unit-drift.timer

# free space (hazync#397). NOTHING watched disk before this: check-retention.py is the G1 receipt gate
# despite its name, and prune_bundles.py has never been deployed. It became load-bearing when the
# bridge was allowed to become tip-following (~9 GB/day).
install -m 755 coordinator/deploy/hazync-check-disk.sh /usr/local/sbin/hazync-check-disk
install -m 644 coordinator/deploy/hazync-check-disk.{service,timer} /etc/systemd/system/
systemctl daemon-reload
systemctl start hazync-check-disk.service          # first run: read it in the journal
systemctl enable --now hazync-check-disk.timer
# ⚠ hazync-coord ONLY (one 2 TB disk; 500 GB free is a quarter of it and paged 618 hours running):
#   mkdir -p /etc/systemd/system/hazync-check-disk.service.d
#   printf '[Service]\nEnvironment=HAZYNC_DISK_FLOOR_GB=200\n' > /etc/systemd/system/hazync-check-disk.service.d/floor.conf
#   systemctl daemon-reload && systemctl start hazync-check-disk.service

# is anybody proving? (hazync#650). ⛔ EVERY OTHER CHECK ASKS WHETHER A SERVICE IS UP, NOT WHETHER
# WORK IS LANDING. On 2026-10-06 the board sat idle for eight hours with all of the above green.
# ⚠ Deliberately silent when nothing is claimable: an idle board with no work is finished, not broken.
install -m 755 coordinator/deploy/hazync-check-board-progress.sh /usr/local/sbin/hazync-check-board-progress
install -m 644 coordinator/deploy/hazync-check-board-progress.{service,timer} /etc/systemd/system/
systemctl daemon-reload
systemctl start hazync-check-board-progress.service   # first run: read it in the journal
systemctl enable --now hazync-check-board-progress.timer

# ⛔⛔ AND REMEMBER THAT hazync-check-unit-drift CANNOT TELL YOU THIS STEP IS OUTSTANDING. It asks
# whether the box runs config missing from the repo -- the opposite direction. Repo config that has
# been merged but NOT YET INSTALLED is invisible to it: on 2026-10-06 it reported "no drift: 33
# unit(s) checked, all declared in this repo" on a box whose hazync-offsite-watch.service was still
# missing an Environment= line that main had been carrying since the merge.
#
# ⚠ DO NOT answer this by comparing every unit to the repo. Boxes legitimately differ -- the same
# sweep flags 13 units on the tip-bridge box, all of them deliberate -- and a check that cries wolf
# gets muted. Ask the narrow question instead: did the units THIS MERGE TOUCHED actually land?
#   OLD=<the sha the box was on before you moved it>
#   for f in $(git diff --name-only "$OLD"..HEAD -- coordinator/deploy/ | grep -E '\.(service|timer)$'); do
#       l=/etc/systemd/system/$(basename "$f"); [ -e "$l" ] || { echo "ABSENT: $(basename "$f")"; continue; }
#       cmp -s "$f" "$l" || echo "NOT DEPLOYED: $(basename "$f")"
#   done
# ⭐ Then ask systemd rather than the file -- `systemctl show <unit> -p Environment --value` -- because
# a daemon-reload you forgot makes the file right and the running config wrong.

# latched breakers (hazync#1002). ⛔ A SKIPPED UNIT IS NOT A FAILED UNIT, so none of the alerting
# above can see this. hazync-sponsor-bot latched its own breaker on 2026-10-03 after four HTTP 503s
# fetching SHA256SUMS.txt -- correct behaviour, it spent nothing -- and then sat idle for two days
# having sent ZERO alerts, because `ConditionPathExists=` makes the job report success. Both release
# assets were serving HTTP 200 again long before anyone noticed; the only thing still holding the bot
# down was the file. This check reports the file and deliberately never clears it: clearing the
# sponsor bot's breaker resumes real spending, which is a human's call.
# Since 11-16 a TRANSIENT failure before anything is rented (timeout, refused connection, 5xx) exits 75
# and does NOT latch; it is counted in /var/lib/hazync/sponsor-bot/transient.json and latches only after
# 6 runs in a row over >= 25 min (or 12 regardless). A clean run, the latch itself, or 15 min without a
# failure reset that file, so clearing .failed is still the only manual step.
install -m 755 coordinator/deploy/hazync-check-breakers.sh /usr/local/sbin/hazync-check-breakers
install -m 644 coordinator/deploy/hazync-check-breakers.{service,timer} /etc/systemd/system/
systemctl daemon-reload
systemctl start hazync-check-breakers.service      # first run: read it in the journal
systemctl enable --now hazync-check-breakers.timer

# bundle pruning (hazync#347). ⛔ INSTALL THE OFFSITE MIRROR FIRST: the caller refuses unless BOTH R2
# and B2 can be listed, by design -- prune_bundles deletes the files the board serves and the legacy
# block_<n>.json fallback directory is empty here, so a wrong deletion removes the ability to serve
# that height. Rehearsed on real data 2026-09-18: refused with no checkpoint, refused with no offsite
# confirmation, and when finally allowed deleted exactly the 53,641 eligible bundles, boundary exact,
# proofs untouched. Expect it to report 0 for a long while -- eligibility stops at the spine top minus
# margin, and that whole eligible set was only 0.41 GB.
install -m 755 coordinator/deploy/prune_bundles.py        /usr/local/sbin/prune-bundles
install -m 755 coordinator/deploy/hazync-prune-bundles.py /usr/local/sbin/hazync-prune-bundles
install -m 644 coordinator/deploy/hazync-prune-bundles.{service,timer} /etc/systemd/system/
systemctl daemon-reload
HAZYNC_PRUNE=/usr/local/sbin/prune-bundles /usr/local/sbin/hazync-prune-bundles   # DRY RUN first — read it
systemctl enable --now hazync-prune-bundles.timer

# web box (root). hazync-verify from a signed release: check SHA256SUMS.txt.asc and the file's sha256 first.
install -m 755 check-spine.py      /usr/local/sbin/hazync-check-spine
install -m 755 hazync-run-check.sh /usr/local/sbin/hazync-run-check
install -m 644 hazync-check-spine-remote.{service,timer} /etc/systemd/system/
systemctl daemon-reload && systemctl start hazync-check-spine-remote.service
systemctl enable --now hazync-check-spine-remote.timer
```

## Parked blocks (hazync#460)

A range that fails to verify **for reasons that implicate the block** is counted, and at
`MAX_ATTEMPTS` (3) it is **parked**: `status='failed'`. A parked range keeps its interval — the
overlap guard counts `failed` as live, so nothing can claim a wider range straight over the block
that is failing — and it is never offered to a worker again. `/api/state` lists parked ranges under
`failed`, with `attempts`, `last_error` and how long ago it last failed, and the journal says:

```
[board] range 29664 PARKED after 3 block-implicating failures (MAX_ATTEMPTS=3). ...
```

⛔ **An ENVIRONMENTAL failure never parks anything.** `is_env_failure()` classifies OOM, CUDA and
`received signal` as evidence about the box rather than the block, and those raise `env_failures`
instead. Block 29664 failed that way repeatedly on 2026-07-28 and then proved perfectly once worker
count dropped from 4 to 2; parking on capacity would take good blocks off the board during exactly
the incident when the board can least spare them. Past `MAX_ENV_FAILURES` (12) the coordinator says
so in the journal — an operator signal that the *fleet* needs looking at — and still does not park:

```
[board] range 29664: 12 ENVIRONMENTAL failures (MAX_ENV_FAILURES=12) -- this is the FLEET, not the
block; it is NOT parked.
```

### Un-parking

Parking would be a one-way door without this, so the route exists first:

```sh
hazync-unpark.py                                   # what is parked, and why
hazync-unpark.py --unpark 29664 --reason "the 4-worker OOM incident, not the block"
hazync-unpark.py --unpark-all --reason "fleet-wide cause fixed: <what>"
```

⚠ `--reason` is **required** and is written into `last_error`, because un-parking discards the
evidence that put the range there. If you cannot say what makes the block innocent, leave it parked
and go and look. Both counters reset, deliberately: leaving `attempts` at 3 would re-park the range
on its very next failure, which is an un-park that does not un-park.

⚠ Run it **on the coordinator box, against the live DB, with the service running**. WAL makes a short
write from a second process safe. Do not copy the DB, edit the copy and put it back — that silently
discards every range proved while you were editing.

## Backup & restore

The DB (`coordinator.db`, the signed ledger) **and** the `proofs/` directory (the re-verifiable STARK
receipts — the artifacts the "you don't have to trust us" claim depends on) must **both** be backed up,
offsite. A same-disk copy dies with the box.

> **On the engine board (21.12.2026).** The jobs below now copy the engine board's ledger
> (`/var/lib/hazync-engine-board/coordinator.db`) and its proofs and spine (`proofs-f59101e1/`, `spine-f59101e1/`),
> through the `zzz-engine.conf` drop-ins and the `hazync-engine-offsite-*` units listed in "The live board: the
> engine" above. The paths, buckets and measurements below are the first and RISC Zero boards' as written; the older
> boards' last copies stay where they were.

### Offsite copies in Cloudflare R2 (since 2026-09-15)

Until 2026-09-15 the receipts had **no** copy off the coordinator: the nightly `backup.sh` shipped the
ledger only (`BACKUP_REMOTE_DB_ONLY=1`) to the web box. These now run beside it:

| What | How | Where in R2 | How far behind |
|---|---|---|---|
| Proof receipts, singles and folds (`proof_*.bin`) | `hazync-offsite-proofs.timer`, hourly: `hazync-offsite-proofs.py copy`, then `check` | `hazync-proofs/proofs-<first 8 of METHOD_ID>/` | up to ~1 h |
| The spine (`spine.bin` + `spine.json`) | `hazync-offsite-spine.timer`, every 10 min: `hazync-offsite-proofs.py spine --verify /usr/local/bin/hazync-verify` | `hazync-proofs/spine-<first 8 of METHOD_ID>/spine_<lo>-<hi>.{bin,json}`, one pair per height, never overwritten | up to ~10 min |
| Sponsor signing identities (`/var/lib/hazync/sponsor-bot/identities/`), **encrypted** | `hazync-offsite-keys.timer`, hourly: `hazync-offsite-proofs.py keys --pubkey /etc/hazync/backup/sponsor-keys.pub.asc --recipient 777FE81F…` | `hazync-proofs/sponsor-keys/identities-<sha256 of the tar, 16 hex>.tar.gpg`, one per state, never overwritten | up to ~1 h |
| Ledger | Litestream (`litestream.service` + `dropins/litestream-*.conf`, config from `litestream.yml.example`) | `hazync-ledger/coordinator/` | ~1 s |

- **The spine is the one proof that cannot be rebuilt cheaply**: losing it means re-absorbing every block from
  genesis. Until 2026-09-15 it had no copy off the box. A copy is uploaded only when `spine.bin` matches the
  sha256 and size in `spine.json` (the coordinator replaces the two one after the other) and
  `hazync-verify` accepts it as genesis-anchored; otherwise the unit fails and pages the phone. The `.bin`
  goes up before the `.json`, so a `.json` in R2 marks a complete pair. `hazync-verify` is the signed
  release asset `hazync-verify-x86_64-linux-gnu`, checked against `SHA256SUMS.txt` before installing.

- **Receipts are append-only**, as in `backup.sh`: a file already in R2 is never overwritten or deleted,
  and names are namespaced by guest id because they repeat across re-baselines. `check` fails the unit,
  and so pages the phone, if any receipt older than 30 min is missing from R2 or differs in size.
- **Why a Python script and not rclone.** Ubuntu 24.04's rclone 1.60 reports `501 NotImplemented` for every
  upload to R2: the PUT succeeds, and the HEAD it sends afterwards is refused (fixed by `no_head = true`).
  Even then it never started a transfer against the flat 97,000-file directory. The script lists R2
  once and uploads the difference. It measured 35 receipts/s at a 64 Mbit/s cap.
- **Litestream 0.5 allows one replica per database.** The second copy of the ledger is a daily snapshot in
  B2 (below), not a second Litestream replica.
- **Keys:** `/etc/hazync/backup/r2.keys`, `root:root 0600`, one line `<key id> <secret> <endpoint>`. It is a
  Cloudflare *account* API token with Object Read & Write on `hazync-proofs` and `hazync-ledger` only.
  Listing all buckets or opening any other bucket returns `AccessDenied`.

**Restore the ledger from R2** (into a scratch path, never over the live file):

```bash
install -d -o hazync -g hazync -m 700 /var/lib/hazync/restore-test
runuser -u hazync -- litestream restore -config /etc/litestream.yml \
  -o /var/lib/hazync/restore-test/coordinator.db /var/lib/hazync/coordinator.db
sqlite3 /var/lib/hazync/restore-test/coordinator.db 'PRAGMA integrity_check'
```

Drilled on 2026-09-15: it took 4 s, integrity ok, and submission/vrange/contributor counts were identical to live, 5 s behind.

**Phone notifications** (ntfy, same topic as every other alert):

| When | Priority | From |
|---|---|---|
| The hourly mirror fails, or its check finds a receipt older than 30 min missing from R2 | high | `hazync-offsite-proofs.service` `OnFailure=` |
| Litestream crashes | high | `dropins/litestream-alert.conf` |
| Litestream is not running; the newest ledger change in R2 is over 15 min old; R2 cannot be listed | high, re-sent every 6 h, one low RECOVERED | `hazync-offsite-watch.timer` (every 10 min) |
| Litestream logs WARN/ERROR lines | default, at most one push an hour | `hazync-offsite-watch.timer` |
| The spine copy fails: `spine.bin` and `spine.json` still disagree after 5 reads, `hazync-verify` rejects it, or the upload fails | high | `hazync-offsite-spine.service` `OnFailure=` |
| The sponsor keys copy fails: the public key file is not the pinned fingerprint or cannot encrypt, encryption fails, the ciphertext is not to that key, or the upload fails | high | `hazync-offsite-keys.service` `OnFailure=` |
| The rescued-tree copy fails: the source directory is gone, the public key is not the pinned fingerprint, encryption fails, the ciphertext is not to that key or leaks plaintext names, or the upload half-lands | high | `hazync-offsite-rescued-b2.service` `OnFailure=` |
| Daily at 08:00 UK time: receipts in R2 vs disk (a receipt counts as missing once it is older than `OFFSITE_PROOF_GRACE_SECS`, 2 h, so it has missed a whole hourly run), the mirror's 24 h, ledger lag, a **restore drill**, and the newest **spine copy** downloaded, checked against its sha256, verified with `hazync-verify`, and compared with the live spine (a problem over `OFFSITE_SPINE_LAG_SECS`, 1 h, behind), and whether the current **sponsor identities** have a copy in R2 encrypted to the pinned key (a problem once unchanged for `OFFSITE_KEYS_GRACE_SECS`, 2 h, with no copy; or when the key expires within `OFFSITE_KEY_EXPIRY_WARN_DAYS`, 60) | low if all good, high if not | `hazync-offsite-summary.timer` |

The restore drill restores the ledger from R2 into `/var/lib/hazync/restore-drill`, checks integrity,
compares it with the live ledger, and deletes it. Priorities come from `ALERT_PRIORITY` / `ALERT_TAGS`
in `hazync-alert.sh`; without them every caller still rings at high.

**Check the receipt mirror by hand:** `/usr/local/sbin/hazync-offsite-proofs check --keys /etc/hazync/backup/r2.keys --bucket hazync-proofs`

**Copy the spine by hand:** `/usr/local/sbin/hazync-offsite-proofs spine --keys /etc/hazync/backup/r2.keys --bucket hazync-proofs --verify /usr/local/bin/hazync-verify`

**Restore the spine from R2**: take the newest pair under `spine-<first 8 of METHOD_ID>/` (highest `hi`),
check it, and only then put it in place with the coordinator stopped:

```bash
sha256sum spine_1-<hi>.bin        # must equal "sha256" in spine_1-<hi>.json
hazync-verify spine_1-<hi>.bin    # must say VERIFIED — genesis-anchored
install -o hazync -g hazync -m 644 spine_1-<hi>.bin  /var/lib/hazync/spine/spine.bin
install -o hazync -g hazync -m 644 spine_1-<hi>.json /var/lib/hazync/spine/spine.json
```

The spine workers then absorb forward from `hi`; the receipts they need are in R2 too.

**Sponsor keys: encrypted, and only the operator can decrypt them.** The coordinator holds only the operator's
PUBLIC key (`/etc/hazync/backup/sponsor-keys.pub.asc`, `gpg --armor --export 777FE81F…`), pinned by fingerprint
in `hazync-offsite-keys.service`. The secret key never goes on the box or into R2.

- **Restore** (on the machine that holds the operator's secret key), newest object under `sponsor-keys/`:
  ```bash
  gpg --decrypt identities-<hash>.tar.gpg > identities.tar
  tar -tvf identities.tar                       # identities/<sponsorship>/key.hex and handle
  # on the coordinator, with the sponsor bot stopped:
  tar -xf identities.tar -C /var/lib/hazync/sponsor-bot/ && chown -R hazync:hazync /var/lib/hazync/sponsor-bot/identities
  find /var/lib/hazync/sponsor-bot/identities -type d -exec chmod 700 {} + -o -type f -exec chmod 600 {} +
  ```
- **Before the key expires** (the daily summary warns 60 days ahead): `gpg --quick-set-expire 777FE81F… 2y` and
  `gpg --quick-set-expire 777FE81F… 2y '*'` on the operator's machine, then re-export the public key over
  `/etc/hazync/backup/sponsor-keys.pub.asc`.
- **Copy the keys by hand:** `/usr/local/sbin/hazync-offsite-proofs keys --keys /etc/hazync/backup/r2.keys --bucket hazync-proofs --pubkey /etc/hazync/backup/sponsor-keys.pub.asc --recipient 777FE81F8CC077FD3D08055E852C2B3190F5B928`

### Second copies in Backblaze B2 (since 2026-09-15)

Everything in R2 has a second copy at another provider, in the B2 bucket `hazync-backup` (region
`us-east-005`: private, default encryption on, Object Lock enabled with no default retention). A leaked or
revoked Cloudflare token, or a closed Cloudflare account, must not take every off-box copy with it. The same
script writes both; only the keys file and bucket differ.

| What | How | Where in B2 | How far behind |
|---|---|---|---|
| Proof receipts | `hazync-offsite-proofs-b2.timer`, hourly at :53 UTC: `copy`, then `check` | `hazync-backup/proofs-<first 8 of METHOD_ID>/` | up to ~1 h |
| The spine | `hazync-offsite-spine-b2.timer`, every 10 min (:08): `spine --verify /usr/local/bin/hazync-verify` | `hazync-backup/spine-<first 8 of METHOD_ID>/spine_<lo>-<hi>.{bin,json}` | up to ~10 min |
| Sponsor signing identities, **encrypted** | `hazync-offsite-keys-b2.timer`, hourly at :07 UTC: `keys` | `hazync-backup/sponsor-keys/identities-<hash>.tar.gpg` | up to ~1 h |
| Ledger | `hazync-offsite-ledger-b2.timer`, daily 04:47 UTC: `ledger` (SQLite online backup, `integrity_check`, gzip) | `hazync-backup/ledger/coordinator-<UTC stamp>.db.gz`, one per run, never overwritten | up to ~1 day |
| **The rescued coordinator tree**, encrypted | `hazync-offsite-rescued-b2.timer`, **weekly** Sun 04:17: `rescued` | `hazync-backup/rescued/rescued-<sha256 of the tar, 16 hex>.tar.gpg`, one per state, never overwritten | n/a — the source is frozen |

- **Every unit pages the phone on failure** through `OnFailure=`, exactly like its R2 twin.
- **The daily summary adds B2 lines**: receipts in B2 vs disk, the B2 mirror's 24 h, the spine copy verified,
  the sponsor keys copy, and a **restore drill of the newest ledger copy**: downloaded, unpacked,
  integrity-checked and compared with the live ledger; a problem once it is older than
  `OFFSITE_B2_LEDGER_LAG_SECS` (26 h). `OFFSITE_B2_KEYS=` (empty) turns the B2 lines off; a configured keys
  file that is missing is a problem, not a skip.
- **Nothing in B2 is ever deleted by these scripts.** The ledger adds one gzipped copy a day (37.5 MB on
  2026-09-15, from a 113 MB ledger), about 14 GB a year at that size.
- **Keys:** `/etc/hazync/backup/b2.keys`, `root:root 0600`, one line
  `<keyID> <applicationKey> https://s3.us-east-005.backblazeb2.com hazync-backup`. A B2 application key
  restricted to `hazync-backup`, Read and Write.

**Install** (coordinator, root, from a checkout at the merged commit):

```bash
cd coordinator/deploy
install -m 755 hazync-offsite-proofs.py /usr/local/sbin/hazync-offsite-proofs
install -m 755 hazync-offsite-watch.py /usr/local/sbin/hazync-offsite-watch
install -m 644 hazync-offsite-{proofs,spine,keys,ledger,rescued}-b2.{service,timer} /etc/systemd/system/
systemctl daemon-reload
systemctl start hazync-offsite-ledger-b2.service hazync-offsite-spine-b2.service hazync-offsite-keys-b2.service
systemctl enable --now hazync-offsite-{proofs,spine,keys,ledger,rescued}-b2.timer
```

⛔ **The `install` of `hazync-offsite-proofs.py` above is not optional when only the units change.** The
script at `/usr/local/sbin/hazync-offsite-proofs` is a COPY, not a symlink into `/opt/hazync`, so the two
drift silently and nothing checks them. Measured 2026-09-19: the installed copy was 605 lines while
`/opt/hazync/coordinator/deploy/hazync-offsite-proofs.py` was 501 — the INSTALLED one ahead, from a deploy
that updated `/usr/local/sbin` without refreshing the repo tree on the box. A unit shipped without its
script simply fails every run: `hazync-offsite-rescued-b2` calls the `rescued` mode, which a copy
predating it does not have. Compare both before enabling:
`sha256sum /usr/local/sbin/hazync-offsite-proofs /opt/hazync/coordinator/deploy/hazync-offsite-proofs.py`

The first receipt copy is large (24.4 GB / 106,691 receipts on 2026-09-15); run it by hand, then enable the
hourly timer, so the hourly unit's 45 min limit does not kill it:
`hazync-offsite-proofs copy --keys /etc/hazync/backup/b2.keys --bucket hazync-backup --threads 32 --bwlimit-mbit 100`.

**Restore the ledger from B2** (into a scratch path, never over the live file):

```bash
install -d -m 700 /var/lib/hazync/restore-test
python3 - <<'EOF'
import boto3, gzip, shutil
kid, secret, endpoint, bucket = open("/etc/hazync/backup/b2.keys").read().split()
s3 = boto3.client("s3", endpoint_url=endpoint, aws_access_key_id=kid, aws_secret_access_key=secret)
keys = sorted(o["Key"] for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix="ledger/")
              for o in page.get("Contents", []))
print("newest:", keys[-1])
with gzip.GzipFile(fileobj=s3.get_object(Bucket=bucket, Key=keys[-1])["Body"]) as g, \
        open("/var/lib/hazync/restore-test/coordinator.db", "wb") as f:
    shutil.copyfileobj(g, f)
EOF
sqlite3 /var/lib/hazync/restore-test/coordinator.db 'PRAGMA integrity_check'
```

The spine and the sponsor keys restore exactly as from R2 (above), from the same paths in `hazync-backup`.

> ⚠️ **`backup.sh` does nothing until it is scheduled.** Shipping the script is not a backup — pick one of
> the two schedulers below and confirm a snapshot actually lands (`ls $HZ_HOME/backups`). Until then the
> ledger + receipts live only on one disk.

**Option A — systemd timer (recommended):** install the units shipped alongside `backup.sh`, set an
offsite `BACKUP_REMOTE` in the service, and enable the timer:

⚠️ **Read the paths off the running unit — and NOT with `systemctl cat`.** They are env-driven and
differ per deployment, so this section deliberately does not tell you what they are.

`systemctl cat` prints the unit *file*, including lines a drop-in has superseded. On the production
coordinator it still shows `/root/...` values, and `/root/hazync` **does not exist on that box** — the
paths moved on 2026-08-02 (#58) because `/root` is `0700 root` and blocked `User=`, `ProtectHome=` and
`ProtectSystem=strict`. Only `systemctl show` reports what the service actually runs:

```bash
systemctl show hazync-coordinator -p Environment | tr ' ' '\n' | grep -E 'COORD_DB|COORD_PROOFS'
```

This paragraph previously asserted "production uses `/root/...`" and was wrong for three weeks — the
re-baseline section further down had been updated by #58 and this one had not. That is why it now names
a *command* instead of a path: a command cannot go stale.

If they differ, set the same values in the backup service (`systemctl edit`, see the comments in the
unit). `backup.sh` aborts loudly on a path that doesn't exist, isn't a SQLite file, or isn't the
coordinator schema — a wrong path used to yield a *green* snapshot containing an empty database.

```bash
sudo cp coordinator/deploy/hazync-coordinator-backup.{service,timer} /etc/systemd/system/
sudo systemctl edit hazync-coordinator-backup.service   # add: Environment=BACKUP_REMOTE=rclone:hazync-backup:hazync
sudo systemctl daemon-reload
sudo systemctl enable --now hazync-coordinator-backup.timer
systemctl start hazync-coordinator-backup.service       # run once now; then check $HZ_HOME/backups
systemctl list-timers hazync-coordinator-backup.timer   # confirm it is scheduled
```

**Option B — cron:**

```bash
# daily, offsite (rclone or rsync target); keeps 14 local snapshots
17 3 * * *  BACKUP_REMOTE=rclone:hazync-backup:hazync /opt/hazync/coordinator/deploy/backup.sh >> /var/log/hazync-backup.log 2>&1
```

### Knobs

| Variable | Default | What it does |
|---|---|---|
| `BACKUP_REMOTE` | unset | offsite target, `user@host:/path` or `rclone:remote:path`. Unset means the snapshot sits on the same disk as the data. |
| `BACKUP_REMOTE_DB_ONLY` | `0` | ship only the ledger offsite (~45 MB) and keep receipts local |
| `BACKUP_REMOTE_PROOFS` | `0` | mirror receipts offsite as well, append-only and namespaced by guest id |
| `BACKUP_KEEP` | `14` | local snapshots retained |
| `BACKUP_NET_TIMEOUT` | `600` | seconds of no I/O before a transfer is abandoned |
| `BACKUP_SSH_CONNECT_TIMEOUT` | `30` | ssh connect timeout for the offsite copy and its prune |

**Size `BACKUP_KEEP` against the receipt store, not out of habit.** Every snapshot is a *full* copy of
the receipts, so 14 of them is 14x the thing being protected, against a store that grows with the
party. On 2026-08-17 that was 78 GB of local backups for an 8.6 GB live store, and the live box was set
to `2` (not re-checked since). The script default is still `14`, and no drop-in in this repo sets
`BACKUP_KEEP`: a box that overrides it should commit the override as a drop-in, or declare the key in
`unit-drift-allow.txt`, or `scripts/check-unit-drift.sh` (run with `HAZYNC_UNITS` including
`hazync-coordinator-backup`) reports it as drift.

**Think before enabling `BACKUP_REMOTE_PROOFS`.** It was enabled when the store was 759 MB and the
target had 14 GB free. Two weeks later it filled that target's root filesystem to 100%, nginx could no
longer buffer proxied responses, and the public board went down. A backup took out the thing it was
protecting. The receipt store is a few hundred GB at full chain, so this needs a target sized for it,
not a web VM.

**Timeouts exist because a stall is worse than a failure.** rsync waits forever on a peer that has
stopped reading. When the offsite target filled, the sender hung for three and a half hours holding
9 GB of RAM, and because systemd will not start a unit that is already `activating`, the daily timer
became a no-op and *every* backup silently stopped. Nothing appeared in `systemctl is-failed`, because
nothing had failed. The unit now sets `TimeoutStartSec=60m` (a healthy run is about five minutes) and
every network call is bounded, so a stall becomes a visible failed unit that the next firing retries.

Local rotation runs **before** the offsite copy, so a remote that is full, slow or gone can no longer
prevent local retention from happening.

**Restore drill** (do this once so you know it works):

The paths below are the shipped units' (`BACKUP_DIR`, `COORD_DB`, `COORD_PROOFS` under
`/var/lib/hazync`); read yours with `systemctl show` as above. The checkout stays root-owned.

```bash
D=/var/lib/hazync/backups/<STAMP>        # or fetch the snapshot back from the offsite target
cd "$D" && sha256sum -c SHA256SUMS       # verify integrity
sudo systemctl stop hazync-coordinator
sudo install -o hazync -g hazync -m 0644 "$D/coordinator.db" /var/lib/hazync/coordinator.db
sudo tar -C /var/lib/hazync -xzf "$D/proofs.tar.gz"      # entries are proofs/..., so this is COORD_PROOFS
sudo chown -R hazync:hazync /var/lib/hazync/proofs
sudo systemctl start hazync-coordinator
curl -s localhost:8899/api/state | head -c 200   # frontier/proven should match pre-restore
```

## Re-baseline and releases

Moved to [`docs/BUILD_AND_RELEASE.md`](../../docs/BUILD_AND_RELEASE.md) on 2026-09-14: cutting a release, deploying
the browser verifier to both sites, and the whole re-baseline section that was here — reading an id only off
a binary you watched get built, the `latest` pointer, CUDA build disk space, `RZUP_TIMEOUT`, canonical build
paths, `rebaseline-id.sh`, ride-alongs, the list of things that must change with the id, the board cutover
on this box (back up, swap the host binary for coordinator and bridge, archive the board and the spine),
and purging the provers' bundle caches.

## Moderation

Handles are HTML-sanitised and reserved/impersonation names (`satoshi`, `admin`, `bitcoinghost`, …,
env `HANDLE_DENY`) are rejected at claim/submit. To **take down** an abusive entry already on the board,
add its pubkey (hex, one per line) to `MOD_BLOCK_FILE` (default `coordinator/mod_block.txt`) — it is
re-read live, so the entry disappears from the leaderboard/board within the cache TTL (~1.5s), no restart.
That list only hides a key: it does not stop it claiming.

**Claim hogs.** One key holds at most `CLAIM_OPEN_MAX` live claims (default 4; 16 on the engine board since
20.12.2026, `dropins/hazync-engine-coordinator-ratelimit.conf`); a further claim gets `429`
until one of its blocks is proven or its claim lapses (`CLAIM_GRACE` without a beat, `CLAIM_TTL` after its
last beat). Added 2026-09-14 after `ghost:dda215` held 26 to 61 never-beaten claims for blocks another
contributor then proved. A fleet running more than 4 GPUs under ONE key needs it raised (or a key per box).
Public requests reach the coordinator through the web box, which is in `RATE_EXEMPT`, so the per-IP rate
limit does not stop a single client there; the per-key cap does.

**A key does not take back a block it let lapse.** When a claim that never beat is released by the grace,
every other key is offered the block at once, but the key that let it lapse waits `CLAIM_RETAKE_WAIT` (default
3600 s) before it may claim that block again. Added 2026-09-14: the cap alone left `ghost:dda215` re-claiming
frontier block 67,532 every time its claim lapsed, and nobody else was offered it. If the frontier is stuck
behind a claimed block anyway, prove that block directly: `hazync run <n>` needs no claim and is accepted
whoever holds one.

**Signed claims (#310).** A worker that signs its claim (over `claim:<nonce>:<ts>`, like a beat) is the only one
whose claims count against its own cap and re-take wait; unsigned claims sent under the same key are counted
apart, so they cannot fill its slots or keep its blocks from it. A signature that does not verify is refused.
Workers up to v0.21.4 sign nothing, so unsigned claims stay accepted. Once contributors run a release that
signs, set `CLAIM_REQUIRE_SIG=1` and restart: unsigned claims then get `403`.

### Notes
- **Served window** = the claimable set = the blocks the archive bridge has emitted bundles for (up to
  `tip - HAZYNC_BRIDGE_FINALITY`, default 100). Blocks outside it 404 and the CLI says so; the window grows
  automatically as the bridge follows the chain — nothing to pre-generate. (The legacy
  `gen-witness-window.sh` per-block-witness path still works as a fallback when no bridge is configured,
  but is retired for the live party.)

## Tip bundles: pushing them to the coordinator (hazync-admin#2)

> The first board only: these are CORE bridge bundles. The RISC Zero board has no tip pipeline yet (SWITCH.md § 6).

Since 2026-09-20 the tip bridge runs on its **own box**, while `server.py` still serves
`bundle_<n>.json` from a directory it expects to be local. That is not only a serving matter:
`/api/vranges` derives the work on offer from `bundle_path(h) is None`, so **a bundle that never reaches
the coordinator makes its block silently unclaimable** — no error, the block is simply never offered.
Bundles are therefore pushed to the coordinator, not fetched from it, which also keeps the sponsor bot
working: it reads bundles from local disk.

### The channel is deliberately one-way

The tip box holds a key that the coordinator pins to a forced command:

```
from="<tip box ip>",command="/usr/bin/rrsync -wo -no-del -no-overwrite /srv/bulk/hazync/bridge_bundles",\
no-agent-forwarding,no-port-forwarding,no-pty,no-user-rc,no-X11-forwarding ssh-ed25519 AAAA...
```

It can **add a bundle and nothing else** — no reads, no deletes, no overwrites, no pty, no forwarding.
Verified on 2026-09-20: a read returns `reading from write-only server is not allowed`, an overwrite
leaves the original bytes, a plain `ssh` returns `SSH_ORIGINAL_COMMAND does not run rsync`.

⛔ **The asymmetry is the security property, and it has a consequence: the sending box cannot verify its
own work.** It cannot list what arrived, so it can never report a loss. That is why the check lives on
the coordinator. Do not "fix" the push by granting it read access.

### Receiving side (coordinator)

```bash
# a dedicated account -- NOT root (a misconfigured forced command would be a root shell) and NOT hazync
# (it is /usr/sbin/nologin, so a key cannot land there at all)
sudo useradd --system --create-home --home-dir /var/lib/bundlesync --shell /bin/sh --groups hazync bundlesync
sudo chgrp hazync /srv/bulk/hazync/bridge_bundles
sudo chmod 2775  /srv/bulk/hazync/bridge_bundles   # setgid: pushed files land group hazync and stay readable
sudo install -d -m 700 -o bundlesync -g bundlesync /var/lib/bundlesync/.ssh
# append the line above to /var/lib/bundlesync/.ssh/authorized_keys, mode 0600, owned by bundlesync

sudo install -m 755 coordinator/deploy/hazync-check-bundle-gap.sh /usr/local/sbin/hazync-check-bundle-gap
sudo install -m 644 coordinator/deploy/hazync-check-bundle-gap.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now hazync-check-bundle-gap.timer
```

### Sending side (tip box)

```bash
sudo ssh-keygen -t ed25519 -N "" -f /etc/hazync/bundlesync_ed25519   # private half NEVER leaves this box
sudo install -m 755 coordinator/deploy/hazync-bundle-push.sh /usr/local/sbin/hazync-bundle-push
sudo install -m 644 coordinator/deploy/hazync-bundle-push.{service,timer} /etc/systemd/system/
# the coordinator's address is per-deployment, so it goes in a drop-in, never in the repo:
printf '[Service]\nEnvironment=BUNDLE_SYNC_DEST=bundlesync@<coordinator ip>\n' \
  | sudo tee /etc/systemd/system/hazync-bundle-push.service.d/dest.conf
sudo systemctl daemon-reload && sudo systemctl enable --now hazync-bundle-push.timer
```

⚠ Add the coordinator's host key to the tip box's `/root/.ssh/known_hosts` **verified against the
provisioning email**, not by accepting whatever answers — `StrictHostKeyChecking=yes` is set deliberately.

⛔ `state.bin` lives in the same directory as the bundles and is ~14 GB. The push selects
`bundle_*.json` by name for exactly that reason; a "copy this directory" rule would ship it every run
and drop it into the coordinator's bundle store.
