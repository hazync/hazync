# Utreexo roots near the tip (for Floresta) — NOT DEPLOYED

**On the engine (ROADMAP 3.4, 28.11.2026).** `hazync-utreexo-follow` here proves and serves ENGINE proof files (HZE1,
engine/VERIFIER.md). A step: `zyncapp utreexo-tip-prove ... --stream` writes the guest's input from the previous
proof's journal and the core proof's journal (and saves the witness source's state at H as `<cache-out>.pending`), then
stops; `hzengine prove --dir $TIP_KEYS --self-id-at 0 --child <previous proof> --child <core proof>` proves it
(`HZ_CHILD_KEYS`: the previous proof's image's key dir, the base's or the tip's, then the core's; CPU, or the CUDA
build on a GPU box: the same commands); `hzengine pack` writes the HZE1 file; `zapp-utreexo verify` checks it under the
PINNED tip key with the node's hashes; then the follower itself compares the verified proof's statement (height, block,
leaves, roots, previous height: `scripts/libzync/utreexo_stmt.py`) with what zyncapp's own replay expected (its
`UTREEXO_TIP_STREAM ... expect` line) and only then moves the `.pending` cache into place. Before CUTOVER C8 zyncapp
made that check and rename itself; since C8 it writes the stream and stops (`zapps/utreexo/tip-source-tests.sh`,
41c15c90, does the same on executed journals). A statement that differs installs and publishes nothing and leaves the
cache uncommitted. The three images (tip, base, core) and the two key files with their pins come from their records
(`/etc/hazync-engine/utreexo.env`); none is built in, and a key file that is not its pin or a key dir of another image
is refused before anything runs. The core proof is the engine board's spine (`/var/lib/hazync-engine-board/spine/
spine.bin`, an HZE1 file). The sections below describe the follower's logic, unchanged from the RISC Zero follower
(base image `00b2d1e8`, whose record is v0.27.1's tree) except for the proof files and the images.

`hazync-utreexo-follow` keeps the utreexo zyncAPP's proof a few blocks below Bitcoin's tip (docs/libzync/UTREEXO_ZAPP.md
§10). It serves ONE proof, the newest: Floresta's accumulator (roots, leaf count) after block
H = min(node tip − MARGIN, the core proof's height, last + MAX_STEP). Each update is a step that verifies the previous
proof inside the guest and applies the new blocks with rustreexo's `Stump::modify`, so the newest proof alone proves
everything from the base (a walk from genesis: `zyncapp utreexo-prove --stream` + `hzengine prove` with the core proof
as its child, installed once with `--set-base`).

Nothing is published unless `zapp-utreexo verify`, given the node's own hashes at H and at the core tip, places both in
the node's chain (CURRENT, or BEHIND: the core tip trails the node's tip, the normal case here; engine/VERIFIER.md
"Verdicts", 28.11.2026) (or
DEMO with `ALLOW_DEMO=1`: every proof is DEMO while the core proof is below minimum
work). The verdict is the reader's exit code (0 CURRENT, 3 BEHIND, 2 DEMO only with `ALLOW_DEMO=1`), and the verdict
line of that code naming block H and its hash must be there too (a fixed-string match: before Fable f2 #6 an `-E`
pattern read the line's "(Floresta's)" as a group, so CURRENT and BEHIND were refused and only DEMO could publish).
Published folder: `latest.json` (written last: the height, roots, `proof`, `format` HZE1, `image`, `key`,
`key_sha256`, `base_image`, `base_key_sha256`, `core_image`), `latest.hze` (the stable name), `utreexo-<H>.hze` (the
last 3), `tip-key.bin` and `base-key.bin` (the pinned key files, for convenience: a reader pins them from the records).
Proposed URL: `https://hazync.org/utreexo-live/` (an nginx alias outside the site root, as `/headers-live/`).

Reorgs: below MARGIN nothing happens; a changed block at the published H makes the follower fall back to the newest kept
state (`state/`, the last `KEEP`) still on the node's chain, move what is above it to `orphaned/` and step forward; an RPC failure or a node below the proven height is an error, never a reorg; a core tip that is not the node's waits
for the next core proof; a reorg below the base stops (install a new base).

## The witness source

The step guest needs, per block, the spent coins' data and the batch proof of the block's deletions. They come from
`zyncapp utreexo-tip-prove --source forest` (`WITNESS_SOURCE=forest`, the default; UTREEXO_ZAPP.md §10.5.1): Hazync's
own full Utreexo forest (a compact port of rustreexo 0.7.0's MemForest), saved after every step as
`$UTREEXO_DIR/forest-<H>-<hash>.bin`, and the spent coins' data from the block files' prevouts (the node's undo data,
`getblock` verbosity 3 via `fetch_block_rpc.py`). The source holds no UTXO set. Every block is checked natively
(rustreexo `Stump::modify`) before anything is proved, and the guest checks it again: the source is never trusted.
A saved forest is refused at load if its checksum, any inner hash (all are recomputed), its counts or its roots are
wrong. `WITNESS_SOURCE=native` is the old test-scale replay (every live coin and the forest as `Rc` nodes in memory),
kept for comparison.

**Losing a forest** (review F1). A step starts from the newest kept forest AT OR BELOW its previous height whose block is
the node's, and replays forward from there over the block files (only those are fetched); `zyncapp` checks the result
is the previous proof's block, leaf count and roots. Forests above the new H (left by a kill during a fall-back or a
`--set-base`) move to `orphaned/` and take no retention slot. `DRY_RUN=1` adopts and prunes nothing. The forests of the `FOREST_KEEP` newest states are kept
(default `KEEP + 1`: one per kept state, so any fall-back finds one at or below it). A run killed between switching
`latest` and renaming its forest leaves it in `work/forest.next`: the next run adopts it when its header names `latest`.
`--set-base` and a fall-back move forests to `orphaned/`, never delete them; forests there go after
`ORPHANED_FOREST_MIN` (2 days). The follower passes the chosen forest with `--cache-required`: one `zyncapp` cannot use
(corrupt, the other source's format after a `WITNESS_SOURCE` switch, not at or below P) is exit 4, and the follower
moves it to `orphaned/unusable-*` and tries the next older one, instead of `zyncapp` silently replaying from genesis
(whose bodies a pruned follower does not have). Only with NO usable kept forest at or below the previous height does the source replay from
genesis, and above `GENESIS_REPLAY_MAX` (100,000) blocks that is refused unless `ALLOW_GENESIS_REPLAY=1` (at the tip
it fetches ~970,000 bodies with prevouts onto this disk).

**Memory** (review F3). `zyncapp` saves the source at H before proving (`<cache-out>.pending`, renamed by the follower after the
statement is checked) and drops it, so the forest is not held through the proof. After each step the follower writes
the forest's heap to `$UTREEXO_DIR/forest-heap`, logs a warning above `FOREST_HEAP_WARN_BYTES` (12 GiB, half of the
unit's `MemoryMax=24G`), and `hazync-check-utreexo-follow` alerts on it.

Sizes (UTREEXO_ZAPP.md §10.5.1): MEASURED on a synthetic forest of 8M live leaves: ~130 bytes of heap per live leaf after a load
(MemForest: ~3x), the saved file 66 bytes per live leaf. ESTIMATED at the tip's ~165M live coins: ~21 GB of memory and
an ~11 GB file per kept forest.

## Settings (environment)

⚠ `BLOCKS` must be the follower's own directory: it moves block files out of it (reorgs, stale files) and deletes them
(`PRUNE_BLOCKS`). Create it with `hazync-utreexo-follow --init`, which writes the marker `.hazync-utreexo-blocks`
naming `UTREEXO_DIR`; the follower refuses to run on a directory without it, and `--init` refuses a non-empty unmarked
directory.

⚠ `PUBLISH` must be a DEDICATED target: the upload runs `rsync --delete-after`, which deletes everything else there.

`UTREEXO_DIR`, `UTREEXO_BIN`, `ZYNCAPP`, `VERIFY` (zapp-utreexo), `HZENGINE`, `STMT` (utreexo_stmt.py), the images:
`TIP_KEYS` / `TIP_IMAGE` / `TIP_VK` / `TIP_VK_PIN`, `BASE_KEYS` / `BASE_ID` / `BASE_VK` / `BASE_VK_PIN`, `CORE_KEYS` /
`CORE_IMAGE` (all required, from the records), `CORE` (the core proof, HZE1, default the engine board's spine),
`BLOCKS` and `FETCH` (block files and how to fetch them), `BITCOIN_CLI`, `MARGIN` (6), `MAX_STEP` (2016), `KEEP` (12),
`WITNESS_SOURCE` (forest), `FOREST_KEEP` (`KEEP` + 1, at least 1), `GENESIS_REPLAY_MAX` (100000) /
`ALLOW_GENESIS_REPLAY` (0), `FOREST_HEAP_WARN_BYTES` (12 GiB), `ORPHANED_FOREST_MIN` (2880), `PRUNE_BLOCKS` (0; the unit
sets 1), `ALLOW_DEMO` (0),
`NETWORK` (mainnet), `PUBLISH` / `PUBLISH_KEY` (rsync target). `fetch_block_rpc.py` reads `HAZYNC_RPC_COOKIE`.

## Install (hazync-proof) — the procedure, NOT EXECUTED

Where: hazync-proof (bitcoind with txindex at 127.0.0.1:8332), once the ENGINE board runs there (its spine at
`/var/lib/hazync-engine-board/spine/spine.bin`, coordinator/deploy/engine) and the engine images are published.
State on the root disk (`/var/lib/hazync-utreexo`; not `/srv/bulk`, whose writes are capped at ~40 MB/s and a forest
file is rewritten every step). Disk: block files for one step (pruned after it), `FOREST_KEEP` forests (13 by default:
~143 GB at the tip, ESTIMATE; tiny at today's heights), orphaned forests for 2 days, `KEEP` proofs of ~275 KB (the
engine's step proofs in zapps/utreexo/tests/data/engine: 274,443 bytes).
Checked read-only on hazync-proof (20.11.2026): `bitcoind.service`, `hazync-alert@.service`,
`/usr/local/sbin/hazync-run-check`, `/usr/local/bin/bitcoin-cli`, the cookie `/var/lib/bitcoind/.cookie`, python3,
flock and rsync are there; the root disk had 1.7 T free.

⚠ **Order.** Install only from a commit that is ON `main`: the box's `hazync-check-unit-drift` compares every installed
`hazync-*` unit with a fresh clone of `origin/main`, so a unit from an unmerged branch is reported as drift.
Every setting lives in the repo's unit files: publishing (`PUBLISH`) and a larger `MemoryMax` are changes to
`hazync-utreexo-follow.service` here, merged, then installed — never a drop-in made on the box (it is drift too, and a
repo drop-in that is not installed is reported as missing).

On a build box, from the commit being deployed:

```sh
(cd prover && cargo build --release -p zyncapp-host)                                # zyncapp (stream writer only)
cargo build --release --manifest-path zapps/utreexo/cli/Cargo.toml --bin zapp-utreexo
# hzengine (the release's: CPU, or the CUDA build on a GPU box) and the key dirs of the three images (the release's
# hazync-keys-<image>.tar.gz, engine/RELEASE_TOOLING.md); the ids and pins from reproduce/engine-records
```

On hazync-proof, as root (copy the files above, `prover/fetch_block_rpc.py`, `scripts/libzync/utreexo_stmt.py`, the two
unit files here and a base proof, HZE1, of the base image at a height the core proof covers):

```sh
install -d /opt/hazync-utreexo/bin /var/lib/hazync-utreexo /etc/hazync-engine
install -m755 hazync-utreexo-follow zyncapp zapp-utreexo hzengine fetch_block_rpc.py utreexo_stmt.py /opt/hazync-utreexo/bin/
# utreexo.env: TIP_KEYS= TIP_IMAGE= TIP_VK= TIP_VK_PIN= BASE_KEYS= BASE_ID= BASE_VK= BASE_VK_PIN= CORE_KEYS= CORE_IMAGE=
install -m600 utreexo.env /etc/hazync-engine/utreexo.env
cp hazync-utreexo-follow.service hazync-utreexo-follow.timer /etc/systemd/system/ && systemctl daemon-reload
# the unit's environment, for the manual steps below
set -a; . /etc/hazync-engine/utreexo.env; set +a
E="UTREEXO_DIR=/var/lib/hazync-utreexo UTREEXO_BIN=/opt/hazync-utreexo/bin CORE=/var/lib/hazync-engine-board/spine/spine.bin
   HAZYNC_RPC_COOKIE=/var/lib/bitcoind/.cookie ALLOW_DEMO=1"
export PATH=/usr/local/bin:$PATH    # bitcoin-cli is in /usr/local/bin, not on a non-interactive ssh shell's PATH
env $E /opt/hazync-utreexo/bin/hazync-utreexo-follow --init
env $E /opt/hazync-utreexo/bin/hazync-utreexo-follow --set-base base.hze <H> <the node's hash at H>
env $E DRY_RUN=1 /opt/hazync-utreexo/bin/hazync-utreexo-follow     # logs the H it would prove; proves nothing
systemctl start hazync-utreexo-follow.service && journalctl -u hazync-utreexo-follow -n 30   # one real step, by hand
systemctl enable --now hazync-utreexo-follow.timer
# the check (stall and forest memory), through the box's hazync-run-check: enable it only AFTER the first manual step
# above has published (until then there is nothing to measure and it would page "nothing published")
install -m755 hazync-check-utreexo-follow.sh /usr/local/sbin/hazync-check-utreexo-follow
cp hazync-check-utreexo-follow.service hazync-check-utreexo-follow.timer /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now hazync-check-utreexo-follow.timer
```

The first steps replay and prove from the base to the spine's height in runs of `MAX_STEP` blocks; the forest
is then saved and later runs start from it. Nothing is uploaded until `PUBLISH` is set (in the unit, by a repo change:
`Environment=PUBLISH=root@<web box>:./`), after the web box has the target: a key pinned with
`command="/usr/bin/rrsync -wo /var/www/hazync-utreexo",restrict` and an nginx alias `/utreexo-live/` outside the site
root, as for `/headers-live/` (coordinator/deploy/headers/README.md). Before the core proof nears the tip, raise
`MemoryMax` in the unit (the forest's ESTIMATED ~21 GB at the tip while it is loaded and saved; the prover's own peak
after it is dropped) and `FOREST_HEAP_WARN_BYTES` in both units, and check the root disk for the forest files.

**The timer and the load** (review F7). At the tip a run loads the forest (~4 min, ESTIMATE) and saves it (~40 s) besides
proving. The timer fires every 10 minutes, but a oneshot that is still running is not started again (and the
follower's `flock` would turn a second run away), so a long run only delays the next one. A long-running source that
keeps the forest in memory would remove the load; it is not built.

Undo: `systemctl disable --now hazync-utreexo-follow.timer`, remove the two units, `/opt/hazync-utreexo` and
`/var/lib/hazync-utreexo`. Nothing else on the box is touched.

## Test

`test/run_ci.sh` (CI, job `utreexo-follower`; 12 min 55 s on a laptop with a CPU proof running beside it, 28.11.2026): `test_check.sh` (the check on every
path) and its two controls, then `test_follow_logic.sh` on header-only block files made from `test/headers_1_500.txt`
(mainnet 1..500, `mkblocks.py`), and twelve controls run beside it, each the follower with one guard taken out (the
old fall-back, the old retention, no adoption of `work/forest.next`, no forest below P, no genesis-replay limit,
`--set-base` deleting forests, no retry of an unusable forest, forests above H kept, an RPC failure read as another
branch, DRY_RUN adopting, and for the engine: no statement check before the cache commit, no tip key pin check): each
must fail first at the check written for its guard. Passed on the laptop (113 logic checks, 12 controls).

`test/test_follow_logic.sh <block dir with block_1..300.json>`: the script's own logic with a stub zAPP host, engine,
statement reader and checker (the stub proofs are HZE1 files whose journal is a stub statement; seconds per case):
RPC failures and a node below the proven height are errors, reorg fall-back and what moves aside, retention, the
republish under a newer core proof, the state symlinks, headers-only links, block pruning, the forest source asked for,
the `FOREST_KEEP` newest forests kept, a fall-back starting from the kept forest at its height; for the engine (3.4): a
step's children (the base proof under the base image's keys, then the tip image's own previous proof) and the core proof
under the core's, zyncapp's `--base-id`, the cache committed only after the statement check, a proof whose statement is
not the replay's refused (nothing installed or published, the cache left pending), a key file that is not its pin, a
key dir of another image, an image id not given and a core proof that is not HZE1 refused; the reader's CURRENT and
BEHIND lines and exit codes acted on without `ALLOW_DEMO`, DEMO refused without it, an exit 0 without its CURRENT line
refused, and a published copy whose re-check is TIP UNCHECKED not published (Fable f2 #6).

`test/test_follow.sh <zyncapp> <zapp-utreexo> <hzengine> <tip keys> <base keys> <core keys> <tip key file>` runs the
script against a fake bitcoin-cli over real mainnet block files 1..200 (prover/testdata/libzync/mainnet), with the real
zAPP host, prover and checker, the engine base proof `zapps/utreexo/tests/data/engine/base100.hze` and the engine core
proof of 1..200 (`swiftsync-verify/tests/data/engine200`): base install (a wrong hash and a non-HZE1 file refused), a
first step from the base, a reader's own call under the pinned key, an unchanged tip, a step from a step, a step that
does not verify, a reorg below the published height (fall back, step forward), a reorg below the base (stop). **Not run
with real proofs:** on the laptop (8 GB) the tip step's proof (100 -> 150, two children) was killed at a 6G and at a
7G memory cap (28.11.2026); it needs a larger box. With `--execute` in place of the tip key file the steps are the
REAL `hzengine execute` of the same streams with the same real children (the guest runs them and verifies its
children; the follower checks the executed journal's statement against zyncapp's replay and commits the cache), packed
as HZE1 with no proof, and a stub reader (named so) checks them; the base is the real proof under the real reader. Run on
the laptop, 28.11.2026 (a local build of the utreexo-tip guest, image 98708195..., in a copy of keys-hdr29's VM keys;
the base and core key dirs of the records' images 340f6675... and c7fe0eb8...): 18 of 18 checks passed in 3 min 28 s;
the step 100 -> 150 took 74 s (stream, execute, pack; its statement = zyncapp's expected leaves 150, roots, block 150), a reorg at
150 fell back to the base and stepped to 140.

The witness source itself: `zapps/utreexo/tip-step` (`forest_tests.rs`, CI's zapps job: the forest against MemForest,
lying nodes and stores, restarts) and `zapps/utreexo/tip-source-tests.sh` (executed on mainnet blocks 1..100,000: the
same witness bytes as the native replay, restarts, lies refused by the source and by the guest).
