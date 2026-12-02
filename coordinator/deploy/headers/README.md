# Header chain at the tip (hazync.org/headers/)

## On the engine (ROADMAP 3.4, 28.11.2026)

`hazync-headers-follow` here is the ENGINE follower: the base and the run are engine proof files (HZE1,
engine/VERIFIER.md), read under the header-chain image's PINNED key. The sections from "The RISC Zero follower" on are
the record of the follower deployed on hazync-proof (image `de54b94f`, v0.27.0), which keeps running from `main` until
the release that switches it; its unit `hazync-headers-follow.service` here is that deployment's.

- **A run.** Headers B+1..tip from the node (walked back from the tip by prev hash, as before); `hdrtool.py
  stream-after <base.hze> <headers>` (engine/zapps/headers) writes the guest's input from the base's end state; `hzengine
  prove --dir $HDR_KEYS` proves it (CPU, or the CUDA build on a GPU box: the same commands); `hzengine pack` writes the
  HZE1 file. Published only after `zapp-headers --image $HDR_IMAGE --vk $HDR_VK --vk-sha256 $HDR_VK_PIN --expect
  <tip>:<the node's hash>@<the node's tip height> base.hze run.hze` says `SWIFTSYNC_VERIFY_CURRENT`, or
  `SWIFTSYNC_VERIFY_BEHIND n` when the node's tip moved on while the run was proved. The claim is read when the run is
  verified, not when it started: the node's tip height and its hash at the run's tip, which must still be the proved
  block (a reorg of that block during the run is refused, nothing published: Fable f2 #4). A bare `<tip>:<hash>` names a
  block, not the node's tip height, and is TIP UNCHECKED since 29.11.2026. A BEHIND run is published (decided
  29.11.2026, 895d932e): it is an exact proof of the node's chain to its tip, newer than the one it replaces, and a run
  takes longer than a block, so publishing only CURRENT would publish nothing for as long as blocks keep coming; a
  reader judges its freshness against its own tip source.
- **The image.** `HDR_KEYS` (its key dir), `HDR_IMAGE` (its id), `HDR_VK` + `HDR_VK_PIN` (its key file and that file's
  SHA-256), from the image's record (reproduce/engine-records at the Stage 4 freeze; none is built in). The follower
  refuses to start with a key file that is not the pin's or a key dir of another image.
- **Published folder.** `base_0_<B>.hze`, `run_<B+1>_<T>.hze`, `key.bin` (the pinned key file, for convenience: a reader
  pins it from the record, never from here) and `runs.json` (written last: `runs`, `tip`, `hash`, `format` HZE1,
  `image`, `key`, `key_sha256`).
- **A base.** The whole chain from genesis on one GPU: `zapps/headers/tests/data/engine975278` is the engine's proof of
  0..975,278 (266.2 s on one RTX PRO 6000 Blackwell Workstation Edition, engine/results/zapp_headers; RISC Zero: 5,969.5
  s on the same SKU). `hdrtool.py fetch` + `stream` make its input; install with `--set-base <proof.hze> <B> <hash>`.
- **Measured on a laptop CPU** (16 threads, 28.11.2026; key dir keys-hdr29, the 2^29 VM): a run of 22 headers
  (975,279..975,300) proved in 208.2 s, peak RSS 3.4 GiB (3,579,300 KB, `/usr/bin/time -v`); in the test below, with
  other jobs beside it, 22 headers in 237 s and 37 in 297 s. Longer runs are not measured on the engine.
- **Unit.** `coordinator/deploy/engine/hazync-engine-headers-follow.service` + `.timer`: its own directories
  (`/var/lib/hazync-engine-headers`, `/opt/hazync-engine-headers/bin`), the image in `/etc/hazync-engine/headers.env`,
  no publish target. NOT INSTALLED. Install: the script, `hdrtool.py`, `zapp-headers` and `hzengine` (the release's, CPU
  or CUDA) into the bin dir, the image's key dir, `headers.env`, then `--set-base` with the base proof and its hash.
  `headers.env` is `coordinator/deploy/engine/headers.env` (the published image, and `HZ_SEG_MEM_GB=4`: hzengine's CPU
  segment cap reads MemAvailable, not the unit's MemoryMax, so on a big box it would plan a peak above 24G).
- **Test.** `test/test_follow.sh <zapp-headers> <hzengine> <header-chain key dir>`: the real prover, against a fake
  bitcoin-cli over real mainnet headers 975,278..975,315 (`test/headers_975278_975315.txt`) with the engine base of
  0..975,278: 22 checks (base install, a wrong hash and a non-HZE1 base refused, publish, the published pair verified
  by a reader's own call, the key file and runs.json, unchanged tip, a moved tip, a reorg below the base, a run that
  does not verify, a key dir of another image and a key file that is not the pin's refused, the folder untouched).
  Passed on the laptop (28.11.2026). `test/test_follow.sh <zapp-headers> --fixtures`: the same checks with the prover
  stubbed by the two real runs in `test/data` (answered only for the exact input the follower wrote; 12 s).
  `CONTROL=1` (with the verify step removed) fails 4 checks, as it must.

## The RISC Zero follower (the record, image `de54b94f`)

`hazync-headers-follow` keeps the header-chain zyncAPP proof at Bitcoin's tip. The page reads two receipts:

- **the base**, genesis..B, proved once on a GPU (`experimental/libzync-bench/headers/run_headers_pod.sh`; the
  3.1.0 base, genesis..975,278, took 59.4 min, ~$2.50, on one RTX PRO 6000);
- **one run**, B+1..tip, chained to the base with `--after`, re-proved on the CPU every time the tip moves.

The page never reads more than two receipts, and a reorg above B needs nothing special: the next run follows the new
tip. When the run gets long (the script warns at 20,000 headers, `REBASE_WARN`), prove a new base and install it with
`--set-base`. Memory decides "long" well before that warning (next section).

## Memory: re-base before the run grows

A run of N headers re-proves **all N** every time the timer fires, so both its time and its memory grow with the
distance from the base. Measured on hazync-proof: at **250 headers** the run peaked at **9.8 GB** of RAM. The unit's
old `MemoryMax=6G` OOM-killed every run from 2026-11-11 19:10 until it was raised; the box now runs it with
`MemoryMax=24G`. ⚠ **The `hazync-headers-follow.service` in this directory still says `MemoryMax=6G`**: on a fresh
install raise it (a drop-in or an edit) to well above 6G, or the first long run is killed.

Do not let the run grow unbounded: prove a fresh base on a GPU (`run_headers_pod.sh`) and install it with
`--set-base` as the run grows. How far a run can grow before 24G is not enough has not been measured.

A run is published only after `zapp-headers --expect <tip>:<the node's hash>@<the node's tip height>` (the header-chain zAPP's CLI, zapps/headers) prints
`SWIFTSYNC_VERIFY_CURRENT` or `SWIFTSYNC_VERIFY_BEHIND` (before 28.11.2026: `SWIFTSYNC_VERIFY_OK`) over base + run. It proves only with the published ELF (`0401a2d7`, image `de54b94f`, the MMR image of v0.27.0).

## Block inclusion (the MMR)

Since the MMR image (feat/headers-mmr) the state also carries the peaks of a Merkle Mountain Range of every block
hash (`prover/zyncapps/methods/headers/src/mmr.rs`), so the published pair answers "is block X at height h on this
chain": `zyncapp headers-mmr-path <headers file from 0> <h> --tip <tip> > path.txt`, then
`zapp-headers --include <h>:<hash> --path path.txt <base> <run>`. For a transaction in that block, add
`--tx <txid>:<answer.json>`: `<txid>` is the transaction YOU ask about (as explorers print it) and `answer.json` is
the path service's `/tx` answer (`../headers-api/`: the block's 80-byte header, the raw transaction and its merkle
branch, the raw coinbase and its branch). The verifier checks that the header hashes to the included block, that the
raw transaction parses, is not 64 bytes, and hashes to `<txid>` (the answer's own `txid` is not read, so an answer
about another transaction is refused), that the coinbase is a coinbase whose branch reaches the header's merkle root
and pins the tree's depth, and that the transaction's branch, as deep, reaches the same root. The verdict line names
what was shown (`INCLUDED: block <h> <hash> ..., with transaction <txid> in it`); exit 0 only when the chain also has
Core's minimum work (exit 2, DEMO, below it). The follower needs no change: `--after` reads the base's peaks
from its journal. A base from an older image has no peaks: the first MMR base is re-proved from genesis.

## Where it runs

- **hazync-proof** proves, with its own bitcoind (`bitcoin-cli -conf=/etc/bitcoin/bitcoin.conf -datadir=/var/lib/bitcoind`, as root with the cookie),
  at the lowest CPU and I/O priority. Measured: 37 headers in 49 s on a laptop CPU.
- **The web box** serves `/var/www/hazync-headers/` at `/headers-live/` (nginx alias, outside the site root, so the
  site deploy's `rsync --delete` cannot touch it). The publish key is pinned there to
  `rrsync -wo /var/www/hazync-headers`.

## Install (hazync-proof)

```sh
install -d /opt/hazync-headers/bin /var/lib/hazync-headers
install -m755 hazync-headers-follow /opt/hazync-headers/bin/
# zyncapp + zapp-headers (zapps/headers) from this commit (release builds), and the container-built ELF:
install -m755 zyncapp zapp-headers /opt/hazync-headers/bin/
install -m644 zyncapp-headers.bin /opt/hazync-headers/bin/      # sha256 0401a2d7…
ssh-keygen -t ed25519 -N '' -C hazync-headers-publish -f /root/.ssh/hazync_headers_publish
#   web box, /root/.ssh/authorized_keys:
#   command="/usr/bin/rrsync -wo /var/www/hazync-headers",restrict ssh-ed25519 AAAA… hazync-headers-publish
HEADERS_DIR=/var/lib/hazync-headers HEADERS_BIN=/opt/hazync-headers/bin \
  /opt/hazync-headers/bin/hazync-headers-follow --set-base headers_0_tip.rcpt 975278 00000000000000000001d951592f7a06f0d24697e4f9c362ae173fced55583e3
cp hazync-headers-follow.service hazync-headers-follow.timer /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now hazync-headers-follow.timer
```

## Upgrading the image

**To the MMR image (v0.27.0): `2db34e12` → `de54b94f`.** Same steps as below, with v0.27.0's files: `hazync-headers-follow`
(its `WANT_ELF` is now `0401a2d7…`), `zyncapp` and `zapp-headers` built from the release commit, the container-built
`zyncapp-headers.bin` (sha256 `0401a2d7…`, `reproduce/LIBZYNC_IDS`), and the MMR base `headers_0_tip.rcpt`
(`experimental/libzync-bench/headers/`, sha256 `b44e4a74…`, genesis..975,278) with
`--set-base headers_0_tip.rcpt 975278 <hash of 975,278>`. A `2db34e12` base has no MMR peaks, so it is not carried over.
Done on hazync-proof on 20.11.2026: the first run proved and verified 975,279..976,707 (1,429 headers) in 809 s, with a
9.1 GB memory peak, and published it.

**risc0 3.1.0 (done 2026-11-12): `4d04d6bf` → `2db34e12`.**

The headers image moved from `4d04d6bf` to `2db34e12`. The installed base (proved by `4d04d6bf`) no longer
verifies, so every timer run fails until a base of the new image is installed. Re-run the four `install`
lines above with this release's files: `hazync-headers-follow` (its `WANT_ELF` is now `5bd8011d…`, so the old
script refuses the new ELF), `zyncapp`, `zapp-headers` and `zyncapp-headers.bin`. Then re-run the `--set-base` line with the 3.1.0 `headers_0_tip.rcpt` (`experimental/libzync-bench/headers/`,
sha256 `a2931d89…`).

As done on hazync-proof on 2026-11-12: `zyncapp` was built from the release commit with `RISC0_SKIP_BUILD=1` (the guest
build is skipped; the ELF is supplied separately), the ELF installed was the container-built `zyncapp-headers.bin`
(sha256 `5bd8011d…`, image `2db34e12`), and the base installed was the 3.1.0 `headers_0_tip.rcpt` (sha256
`a2931d89…`, genesis..975,278) with `--set-base headers_0_tip.rcpt 975278 <hash of 975,278>`. The base proof took
59.4 min on one RTX PRO 6000 (~$2.50) and is 224 KB.

## Test

`test/test_follow.sh <zyncapp> <zapp-headers> <elf> <base receipt> <headers files>` runs the script against a fake
bitcoin-cli serving real mainnet headers, with the real prover and verifier (two CPU proofs, ~1.5 min): base install
(a wrong hash refused), publish, unchanged tip, a moved tip replacing the run, and three refusals that leave the
published folder untouched (a reorg below the base, a run that does not verify, a wrong ELF). Control: with the
verify step removed, the "does not verify" case fails.
