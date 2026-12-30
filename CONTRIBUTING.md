# Join the Hazync Proof Party

> **The board proves on the engine.** Since 15.12.2026 the board proves Bitcoin's history from genesis on
> the Hazync engine (OpenVM, [`engine/ENGINE.md`](engine/ENGINE.md)), core image
> `f59101e1` ([`reproduce/engine-release.tsv`](reproduce/engine-release.tsv)). It opens at genesis and grows as blocks
> are proved. What it proves and how: [`docs/libzync/LIBZYNC.md`](docs/libzync/LIBZYNC.md).
>
> What changes for a contributor from the RISC Zero board below: the worker and launcher are the same; proving is now
> `hazync-engine` (the OpenVM prover, CPU or CUDA 12.9), driven by the product host with the image's key files
> ([`engine/BOARD_ENGINE.md`](engine/BOARD_ENGINE.md)); a block is proved on all the GPUs of one machine; proofs are
> HZE1 files, checked with this release's verifier.
>
> Three ways to prove for it: this guide (the release's `hazync` CLI and launcher on Linux), the RunPod template
> ([`docs/RUNPOD.md`](docs/RUNPOD.md), no shell needed), or the Windows app ([Windows](#windows), which proves and folds
> on the board since v1.0.2). Or sponsor blocks from $1 a block on the [block map](https://hazync.org/block-map/): the
> board proves them and your name goes on them. Progress on 21.12.2026: about 30,700 blocks proved and about 9,000 anchored
> into the proof from genesis; the live numbers are on https://hazync.org/.

> **The RISC Zero board, 12.11–26.11.2026, is history.** The earlier board ran libzync on RISC Zero (3.1.0)
> from 12 November 2026 under image `46666b6f` (release [v0.26.0](https://github.com/hazync/hazync/releases/tag/v0.26.0),
> whose block leaves commit each block's undo data, [`docs/libzync/UNDO.md`](docs/libzync/UNDO.md); v0.26.1, v0.27.0 and
> v0.27.1 carry the same image) until its proving stopped on 26.11.2026; `8888d59c` (v0.24.0, v0.25.0) ran it before.
> Those proofs stay checkable with their release's verifier — **v0.27.1 is the last RISC Zero release**, and the one to
> take to check a RISC Zero board proof. The first design (before 1.0: the original CORE guest `37987b85`) was proved to
> v0.22.1, which still verifies its proofs; those documents are in [`docs/history/`](docs/history/README.md). Release v0.23.0 is
> **withdrawn**: do not use it (see [`CHANGELOG.md`](CHANGELOG.md)).

You prove one block of Bitcoin's history on your own machine, sign it, and submit it. Your name goes on the board at https://hazync.org/, and the proof is public for anyone to download and check. This guide takes you from nothing to your first proof.

## What you need

- A Linux machine (x86-64), Ubuntu 22.04+ (glibc 2.34+) for the prebuilt binaries. A cloud GPU box works well.
  **Windows works too**, natively or through WSL2 — see [Windows](#windows) below. macOS cannot prove.
- An NVIDIA GPU and a driver recent enough for it. **No CUDA toolkit or runtime install is needed** on Linux — the prebuilt prover links only `libcuda.so.1`, which ships with the driver, so a stock cloud GPU image works as it comes (CUDA 13 included). No GPU still works (the CPU binary proves the early blocks, just slower).
- **No build.** Grab the prebuilt binary below.

✅ **Blackwell cards (RTX PRO 6000, RTX 50-series, sm_120).** The engine's CUDA prover (`hazync-engine-*-cuda`,
`hzengine`) carries native kernels for sm_61/70/75/80/86/89/90/120 — Pascal to Blackwell — on **both Linux and
Windows** ([`reproduce/hzengine-release.sh`](reproduce/hzengine-release.sh)'s `CUDA_ARCH_PIN`;
[`.github/workflows/engine-windows.yml`](.github/workflows/engine-windows.yml)), so the first prove starts straight
away on any of them. (The old RISC Zero Windows host could not build sm_120 under MSVC and compiled the kernels on a
Blackwell card's first prove — a long, silent wait; the engine's Windows build carries them, so that wait is gone.)

### Windows

The installer, or two routes by hand that prove on an NVIDIA card.

> **Windows runs the engine natively.** `hzengine.exe` (CUDA, sm_61 to sm_120) proves on Windows, from Pascal
> (GTX 1080 Ti, [`engine/results/pascal_1080ti`](engine/results/pascal_1080ti)) to Blackwell (RTX PRO 6000), and every
> Windows proof is re-checkable on Linux. The release ships the installer and the engine zips
> (`hazync-setup-x86_64-windows.exe`, `hazync-engine-x86_64-windows-cuda.zip`, `-cpu.zip`). Measured Windows speeds are
> in the [release notes](https://github.com/hazync/hazync/releases/latest); [`tools/win-gui/README.md`](tools/win-gui/README.md)
> says what has been measured on Windows and what has not — read its table before relying on it.

**Most people: the installer.** Download `hazync-setup-x86_64-windows.exe` from the
[latest release](https://github.com/hazync/hazync/releases/latest) (its sha256 is in the PGP-signed `SHA256SUMS.txt`)
and run it: it installs for your user with no admin prompt, and holds the app, the worker, the GPU prover and a CPU
prover for machines without an NVIDIA card. Windows SmartScreen may warn on first run (More info, then Run anyway).
Open Hazync and press Start. Pascal cards (GTX 10-series) through Blackwell all prove. With several NVIDIA cards, the
app runs one worker per card, each pinned to its card. [`tools/win-gui/README.md`](tools/win-gui/README.md) says what
the app does on the engine and what has been measured on Windows. The rest of this section is for running the pieces
by hand.

**Native: the engine on Windows.** The release carries `hazync-engine-x86_64-windows-cuda.zip` (`hzengine.exe` with
its CUDA runtime, zipped together) and `-cpu.zip` for a machine with no NVIDIA card, driven by the product host
(`hazync-host-x86_64-windows-cpu.zip`, `host.exe`, which runs `hzengine.exe` beside it). Block 170 of mainnet was
proved on an RTX PRO 6000 under Windows' WDDM driver model on this release's build and the proof re-checked on Linux
(the v1.0.1 release notes). The way to drive it without a terminal is the Windows GUI in [`tools/win-gui/`](tools/win-gui/README.md):
it needs Python 3.8+ with `tkinter` (bundled with the python.org installer) and `cryptography`, fetches the worker
from the latest release by itself, and starts from `Hazync.bat`. Its README says what has been measured on Windows
and what has not; read its table before relying on it.

**WSL2: the ordinary Linux binary.** ⭐ You do not need a Linux machine — you need a Linux *userspace*, and Windows
ships one. The prebuilt Linux prover links only `libcuda.so.1`, and NVIDIA's WSL2 support provides exactly that file
inside WSL from the **Windows** driver.

1. `wsl --install -d Ubuntu-22.04` in an admin PowerShell, then reboot.
2. Install the **NVIDIA driver on Windows** — the normal one from nvidia.com. ⛔ Do **not** install
   a driver *inside* WSL; that breaks the passthrough rather than enabling it.
3. In the Ubuntu shell, check the one thing that matters:

   ```bash
   ls -l /usr/lib/wsl/lib/libcuda.so.1 && nvidia-smi
   ```

   If both answer, follow the rest of this guide unchanged. If `libcuda.so.1` is missing, the
   passthrough is not set up and the CPU binary is your path until it is.

⚠ **WSL2 is not tested by us.** This is the documented mechanism — `libcuda.so.1` is the prover's only CUDA
dependency on Linux, and WSL2 supplies it — but nobody has yet reported a Hazync block proved this way. Step 3 is
the check that tells you *before* you download the prover. If you get a block proved on WSL2, say so in an issue
and this paragraph can come out.

### macOS

⛔ **macOS cannot prove.** The engine's prover ships for Linux and Windows only, as a CUDA build and a CPU build;
NVIDIA is the only GPU path on any operating system, and there is no macOS binary.

⭐ A Mac **can** verify, which needs no GPU: the browser verifier (`hazync-verify.wasm`) runs anywhere.

## Minimum spec, by what you want to do

| You want to | You need |
|-------------|----------|
| Verify a proof someone else made | Any Linux x86-64 box, no GPU, a couple of GB of RAM — download the verifier, done. A Mac or a browser works too |
| Prove blocks for the board | An NVIDIA GPU + its driver (or the CPU binary, slower) |
| Run your own party | See [`docs/RUN_YOUR_OWN_COORDINATOR.md`](docs/RUN_YOUR_OWN_COORDINATOR.md) and [`docs/COORDINATOR.md`](docs/COORDINATOR.md) |

**Proving memory.** The engine sizes its own proving *segment* to your hardware — a cap of about
`round(GPU GiB / provers) − 4` (at most 24), lower on cards under 40 GiB (a GTX 1080 Ti's 11 GiB gives 4), and on a
CPU box the largest of 8 / 4 / 2 GiB whose predicted peak fits your free memory
([`engine/ENGINE.md`](engine/ENGINE.md)). Override it with `HZ_SEG_MEM_GB`. Unlike the RISC Zero board there is no
retry ladder — the engine makes one attempt at the chosen size — so on a RAM-tight box set `HZ_SEG_MEM_GB` low rather
than let it swap (**swapping is not a failure**, so it will crawl rather than fall back).

## Step 1: get the prover (no build needed)

Download the prebuilt binaries from the **latest release** — they carry the published engine image, so the
coordinator accepts your proofs. You need three things: the product **host** (the driver, CPU-only), the **engine**
prover it runs (CPU or CUDA), and the image's **keys**.

⛔ **Take the latest release, and restart anything started on an older one.** The board accepts only proofs under the
published core image `f59101e1` ([`reproduce/engine-release.tsv`](reproduce/engine-release.tsv)); the RISC Zero board's
images (`46666b6f`, `8888d59c`, …) are refused. `run-workers.sh` checks the image id **only when it starts**, so a
worker loop started on an older release keeps producing proofs the board refuses until you restart it.

```
# the engine prover: the GPU (CUDA) build, or the CPU build if you have no NVIDIA card. Keep ONE of these two lines.
ENGINE=hazync-engine-x86_64-linux-gnu-cuda    # GPU, CUDA 12.9
# ENGINE=hazync-engine-x86_64-linux-gnu       # no GPU: the CPU build

HOSTBIN=hazync-host-x86_64-linux-gnu          # the product host: the driver, CPU-only, for either prover

# the checksum list first — everything below is verified against it before it runs
curl -LO https://github.com/hazync/hazync/releases/latest/download/SHA256SUMS.txt
# the host, the engine prover, the image keys, the contributor CLI and the fleet launcher
curl -LO "https://github.com/hazync/hazync/releases/latest/download/$HOSTBIN"
curl -LO "https://github.com/hazync/hazync/releases/latest/download/$ENGINE"
curl -fLO https://github.com/hazync/hazync/releases/latest/download/hazync-keys-core.tar.gz
curl -fLO https://github.com/hazync/hazync/releases/latest/download/hazync-worker
curl -fLO https://github.com/hazync/hazync/releases/latest/download/hazync-run-workers.sh
ln -sf hazync-run-workers.sh run-workers.sh   # shorter to type; the real file keeps the asset name,
                                              # which is what SHA256SUMS.txt lists

# ⛔ CHECK WHAT ARRIVED BEFORE RUNNING IT. Five OK lines, or stop.
grep -E " ($HOSTBIN|$ENGINE|hazync-keys-core.tar.gz|hazync-worker|hazync-run-workers.sh)\$" SHA256SUMS.txt \
  | sha256sum -c -

chmod +x "$HOSTBIN" "$ENGINE" hazync-worker hazync-run-workers.sh
ln -sf hazync-worker hazync      # a shorter name to type; the real file keeps the asset name
mkdir -p keys && tar -xzf hazync-keys-core.tar.gz -C keys   # the image's proving + verifying keys
sudo apt install -y python3-cryptography   # Debian/Ubuntu — other systems below
```

⚠ **`cryptography` is the only thing here that wants root**, and only on Debian and Ubuntu. The
worker needs it for one job — signing your claims — and says so if it is missing. Elsewhere, or
without sudo, use `pip install --user cryptography`; on **Debian 12 and Ubuntu 24.04 and newer** pip
refuses to touch the system Python (PEP 668), so it is
`python3 -m venv ~/.hazync-venv && ~/.hazync-venv/bin/pip install cryptography`, then run the worker
with `~/.hazync-venv/bin/python3`.

(`run-workers.sh` is optional — it keeps several workers going for you. Keep it **next to** the
CLI; it finds `hazync-worker` or `hazync` beside itself. `MODE=fold` runs folders instead of
provers, `MODE=mixed` runs both plus one spine worker, and `MODE=spine` runs only the spine, which
only ever needs one.)

**No GPU?** Use the CPU engine build instead (`hazync-engine-x86_64-linux-gnu`, the commented `ENGINE=` line above) —
it proves too, just slower. `ENGINE` and `HOSTBIN` live only in the shell you set them in: in a new shell, set them
again before the commands below that use them.

What a CPU prove costs: the engine's CPU build proves the early blocks in minutes and bigger blocks take longer; the
measured runs are in [`engine/results/`](engine/results/) (for example `cpu_chain_genesis`). On a CPU the first
segment can run for several minutes before it finishes, with little output — that is not a hang.

**Keep the asset filenames.** `SHA256SUMS.txt` lists them, so downloading with `-LO` lets the check
above match them. Renaming on download (`-o host`) makes it report *"no file was verified"* — which
looks like a signature problem and is not. Symlink or rename afterwards if you want shorter names.

⚠ The check greps the three lines it wants and pipes them to `sha256sum -c -`, rather than using
`--ignore-missing`: that form exits 1 on a tampered file, on an **absent** file, and when nothing was
downloaded. `--ignore-missing` cannot catch the absent case by definition.

`SHA256SUMS.txt.asc` signs that list with my release key, for anyone wanting the stronger
check: see [`SECURITY.md`](SECURITY.md#verifying-releases). Take the CLI from the **release**, not from a raw source
URL: it holds your ed25519 signing key and decides what gets submitted under your name.

Stronger still: once the engine environment is set (Step 2), run `./$HOSTBIN method-id` and confirm it prints
`f59101e1cd98679ece7a9a46b04de150fb7d5e891855b6fa9986869fb8b66ecb`, the published core image id in
[`reproduce/engine-release.tsv`](reproduce/engine-release.tsv).

> **Building from source instead?** You *must* carry the **published engine image**, or the coordinator rejects every
> proof you submit — a guest built outside the reproducible container has a different id. The engine prover is rebuilt
> with [`reproduce/hzengine-release.sh`](reproduce/hzengine-release.sh) (its pinned container and toolchains), and the
> image ids are reproduced with [`reproduce/engine-ids.sh`](reproduce/engine-ids.sh); see
> [`docs/EXTERNAL_REVIEW.md`](docs/EXTERNAL_REVIEW.md). The prebuilt binaries sidestep all of this.

## Step 2: set your name and point at the party

```
# Point the host at the engine prover and the image's keys — the worker needs these to prove on the engine.
export HAZYNC_HOST="$PWD/$HOSTBIN"
export HAZYNC_ENGINE="$PWD/$ENGINE"
export HAZYNC_ENGINE_KEYS="$PWD/keys"
export HAZYNC_ENGINE_VK_PIN=69ed5f10c30eb46991ef7179c808e0bb2f8c4146ea6b8420dde5c4240dd2a3ea   # the published core key pin

# COORD_URL is OPTIONAL — the CLI defaults to the public party. Set it only to point somewhere else.
export COORD_URL=https://api.hazync.org
./hazync id yourname
```

Your name can be anything. It is tied to a signing key the tool makes for you and keeps in `~/.hazync`, so nobody else can claim your blocks. Back that folder up if you care about keeping the same identity.

**Back it up now, not later.** Losing the box loses the key, and the blocks it proved stay under a name
you can no longer sign for. This has already happened once on the first board: 29,669 blocks sit under
an identity whose key died with a deleted machine, and nothing can recover them.

**Proved on an earlier board?** At the switch to the RISC Zero board (12.11.2026) the first board's handles and keys
were carried over (13 contributors), but not their block counts, because those count the first design's proofs. Your key is still
yours: keep using the same `~/.hazync`.

### Moved to a new box, or rebuilt one?

Copy your old `~/.hazync` folder (`key.hex` and `handle`) onto the new machine. The same identity can
prove from several boxes at once, and your blocks stay with that key — but read
[Several workers on one key](#several-workers-on-one-key) first.

`hazync rotate`, which moved one key's blocks onto another, is switched off on the public coordinator
(#311): anyone holding a copy of your `key.hex` could have used it to move your blocks to a key of their own.

**Before you prove, run a pre-flight:**

```
./hazync selftest
```

It confirms your prover is present, its image id matches the coordinator (the common trap — a different build has every proof rejected), and it can verify a real board proof end to end. Then it **proves block 1 for real**, which is the step that takes time (minutes on a GPU, longer on CPU). It prints `… proving block 1 as a real pre-flight` and then nothing until the prove ends. Better to catch a setup problem now than after a long prove.

⚠ selftest gives that prove a time budget. A very slow CPU box may run out of time and report `✗ PROVING FAILED` from
a setup that works; `./hazync prove 1` (below) has no such limit and tells the two apart.

## Step 3: prove

**Try it first, without submitting.** `hazync prove <block>` proves on your machine and stops: it writes the proof
to `~/.hazync/receipts/<block>.bin` (an HZE1 file; the folder keeps its old name) and sends nothing to the board. Block 1 is the one to try, because its proof starts
at genesis, so the standalone verifier (download it as in [Just want to check a proof](#just-want-to-check-a-proof-not-make-one))
checks it on its own:

```
./hazync prove 1                                   # proof: ~/.hazync/receipts/1.bin; nothing submitted
./hazync-verify-x86_64-linux-gnu --network mainnet --product --mempool ~/.hazync/receipts/1.bin
                                                   # → HAZYNC_VERIFY_FROM_GENESIS (exit 2), tip = mempool.space's block 1
./$HOSTBIN verify-any ~/.hazync/receipts/1.bin 1   # → RANGE-OK … anchored=1
```

(`hazync submit <block>` would sign and send such a proof; you do not need it for this check.) When you are ready
to put your name on the board:

```
./hazync run              # takes the coordinator's suggestion
./hazync run 5            # or name any block you like
./hazync run 30000-30049  # or a span — BOTH ENDS INCLUSIVE: this is 50 blocks
```

> ⛔ **Range bounds are inclusive at both ends, so the next range starts at `hi + 1`.**
> `30000-30050` is **51** blocks, not 50, and the range after it begins at `30051`.
>
> Getting it wrong is silent and expensive. On 2026-09-11 a contributor to the first board submitted 50-block chunks
> as `30000-30050`, `30050-30100`, … — each starting on the block its predecessor ended on. Every proof was valid,
> but a genesis-anchored chain needs each range to begin exactly one block after the last, so none of them could
> join it, and the frontier froze for thirteen hours. The coordinator now refuses those bounds at submit, and
> `hazync run` prints the span and the block count before it starts proving.

**A bare `run` claims its block; a named height or span claims nothing.** `./hazync run` with no
argument takes the earliest open block through `/api/claim` and heartbeats while it proves. The claim is
released on its own: after `CLAIM_GRACE` (600 s by default) if it never sent a heartbeat, after
`CLAIM_TTL` (3,600 s) without one, and at `CLAIM_MAX` (86,400 s) regardless. `./hazync run 5` or a span
takes no claim at all. The coordinator accepts a valid proof at any height from anyone, and a lapsed claim cancels
nothing.

`run` fetches the block's leaf bundle (the state before the block, prepared by the board), proves it on your machine, signs the proof, and submits it. The coordinator re-verifies your proof, and when the tool prints a `✓`, your name is on the board at https://hazync.org/. Prove as many as you like — just run it again.

**Which blocks can be proved?** Any block the board has prepared. There is no bridge: a prep pass on the board's
server writes one leaf bundle per block, paced a little ahead of the provers, and the coordinator serves it; from
block 978,500 on, a second prep run that follows the chain's tip writes them. A block not yet prepared has nothing to
serve, and `run` tells you so before it starts.

**Leaving it running, or running several at once?** One `run` proves one block and exits, so use the
supplied loop — it keeps N workers going and refuses to start if your image id doesn't match the coordinator's, or
if the GPU cannot prove block 1 (a 600 s smoke test; `SKIP_GPU_SMOKE=1` skips it):

```
HAZYNC_HOST="$PWD/$HOSTBIN" ./run-workers.sh 4      # 4 workers, logs in ~/hazync-workers
./run-workers.sh 4 --drain     # stop: each worker finishes the block it is on, then exits
```

Give `HAZYNC_HOST` and `HAZYNC_ENGINE` full paths (`$PWD/...`), as Step 2 does. (A record: v0.24.0's
`run-workers.sh` did not find a relative host path and reported `FATAL: this box has a GPU but cannot prove on it`;
later releases make the paths absolute themselves.)

**Stopping.** `--drain` stops the loops, so no worker takes another block, waits for the blocks already being proved to
be submitted, then stops everything. `--stop` stops at once and abandons those blocks (see below): after it, prove any
block your workers were on with `./hazync run <block>` (`claims` in https://api.hazync.org/api/state lists open claims
by name), or wait an hour for the claims to lapse.

That pre-flight matters: a worker on the wrong image id proves happily and has **every** submission
rejected, burning GPU hours for nothing.

### Several workers on one key

- **At most 16 open claims per key.** The coordinator gives one key at most `CLAIM_OPEN_MAX` live claims (4 by
  default; 16 on the public board since 20.12.2026); past that, a claim is refused until one is proven or lapses. So
  **more claiming workers on one key than the cap starve themselves**: on the RISC Zero board's first run, nine workers on one key proved about
  100 blocks an hour until the cap was raised for the run
  ([`RESULT_board_run_2026-11-12.txt`](experimental/libzync-bench/RESULT_board_run_2026-11-12.txt)): count every worker
  on every box that shares your `~/.hazync`, not only one box's. If you want more, use a separate identity per
  group of sixteen (`HAZYNC_HOME` points the CLI at another one).
- **Don't restart workers mid-run without stopping them cleanly.** A worker killed mid-prove leaves its claim open
  on your key. A claim on a key that is still active looks alive for up to `CLAIM_TTL` (60 min), so it both uses one
  of your slots and, if it was the frontier block, **stalls the board's frontier until it lapses**. On that run the frontier stopped at each orphaned
  block. Stop with `./run-workers.sh N --drain`, which lets the current proves finish. If you did orphan a
  block, prove it directly (`./hazync run <block>`): that is what cleared them on that run.
- **One GPU job at a time per box.** Workers on one box share a GPU lock (`HAZYNC_GPU_LOCK`, default
  `/tmp/hazync-gpu.lock`), so extra workers on one card queue rather than collide. Turning it off is not faster:
  on a 96 GB RTX PRO 6000 with six workers it measured worse (7 blocks in 5 minutes against 15 on each locked
  card). Early blocks are mostly fixed per-block proving work, so more workers do not help; more cards do. A box with several cards can pin
  workers to cards with `CUDA_VISIBLE_DEVICES` and give each card its own lock path (the GPU lock's notes in
  `coordinator/hazync`), within the claim limit above.

### Get a push when a worker needs you

A worker that stops (no usable GPU, a prover binary left behind by a release), keeps failing, or has its claims
refused (a clock that is wrong, for example) says so in its log, which nobody reads while it runs unattended.
Point it at [ntfy](https://ntfy.sh) and it pushes to your phone instead:

```
./hazync notify new          # makes a private topic, saves it, sends a test push, prints the topic
./hazync notify test         # send another test
./hazync notify off          # stop
./hazync notify <topic or https://your-ntfy-server/topic>    # a topic or server of your own
```

Install the ntfy app and subscribe to the topic it prints. **The topic is the only secret:** anyone who knows
it can read your alerts and send you fake ones, so keep the generated one rather than choosing a guessable
name. Each problem is pushed at most once an hour (`HAZYNC_NTFY_REPEAT`). `run-workers.sh` also pushes after
5 failures in a row (`NOTIFY_FAIL_STREAK`), again when the worker recovers, and when it refuses to start; a
board with nothing free to claim is not a failure. A push that cannot be sent never stops the work.

**Running workers for days?** [`docs/OPERATIONS.md`](docs/OPERATIONS.md) is the operator's manual (§0 is the board,
§3 the board workers), and every worker setting is listed in
[`docs/COORDINATOR_REFERENCE.md`](docs/COORDINATOR_REFERENCE.md).

## Step 4: two other ways to help, both cheaper than proving

Proving is the expensive job. These two turn what has already been proved into something a stranger
can check in one download.

```
./hazync fold          # join two adjacent proven ranges into one wider proof
./hazync fold 20       # do twenty of them
```

The board holds a proof per block. Folding joins adjacent ones — `[100..199] + [200..299]` becomes
`[100..299]` — and the result can be folded again with *its* neighbour. It is a tree, so any adjacent
pair may be folded in any order and any number of people may do it at once. The coordinator suggests pairs whose
fold does not exist yet, and if someone beats you to one your submission is simply discarded. A fold is a libzync
join: its guest checks that the two proofs meet, and it re-proves no block.

```
./hazync spine 5       # absorb the next 5 chunks into the genesis-anchored head
```

The **spine** is the one artifact that says *"every block from genesis to N is valid"*. It advances by
joining the next adjacent chunk onto it, so it is complete after every step. This is the only job that has to
happen in order, so one worker across the whole fleet makes progress on it (the Windows app calls it Anchor);
duplicate effort is harmless but wasted.

Absorbing wide chunks is far better than absorbing single blocks: it is **one join either way**. So
folding first and then absorbing is how the spine catches up quickly. `hazync spine` absorbs the widest verified
chunk that starts where the spine ends, and falls back to a narrower one if a wide chunk will not absorb. More cards
on `fold` therefore make the spine faster; a second card on `spine` does not.

Whoever advances the spine cannot corrupt it. Every absorption is re-verified against the published image and
pinned to genesis, and because every per-block proof is retained, anyone can rebuild the spine without
re-proving anything.

## Just want to check a proof, not make one?

You never have to trust the party. The spine — every block from genesis to N in one proof — is public at
`https://api.hazync.org/api/spine/proof`, and so is every proven block at `https://api.hazync.org/api/proof/<block>`.
Check the spine with the standalone verifier, no GPU and no build:

```
curl -LO https://github.com/hazync/hazync/releases/latest/download/hazync-verify-x86_64-linux-gnu
chmod +x hazync-verify-x86_64-linux-gnu
curl -fLOJ https://api.hazync.org/api/spine/proof     # -J: lands as hazync-spine-1-<N>.hzk (an HZE1 file)
./hazync-verify-x86_64-linux-gnu --network mainnet --product hazync-spine-1-*.hzk
```

(Check the verifier binary itself first with the SHA256 + PGP steps in [`SECURITY.md`](SECURITY.md#verifying-releases).
The board's proofs are engine HZE1 files, so take the latest release's verifier — it carries the published image id
and key pin, so it checks a board proof with nothing else to supply. To check an older **RISC Zero** board proof
instead, take v0.27.1's verifier, the last RISC Zero release.)

The verifier's answers (engine [VERIFIER.md](engine/VERIFIER.md) "Verdicts"): **`HAZYNC_VERIFY_FROM_GENESIS` (exit 2,
"PROVEN FROM GENESIS TO h"): every check passed, but the chain proved so far is below Bitcoin's minimum chain work —
every early board proof answers this, and it is not a failure.** `HAZYNC_VERIFY_CURRENT` (exit 0): a proof from
genesis with the minimum chain work. `HAZYNC_VERIFY_FAIL` (exit 1): refused. Add `--mempool` or
`--expect <height>:<hash>@<your tip height>` to compare the proven tip with the real chain — then the answer is
`HAZYNC_VERIFY_CURRENT` (0), `BEHIND` (3), `TIP UNCHECKED` (4) or `NOT ON YOUR CHAIN` (5) by what that source says.
[`swiftsync-verify/README.md`](swiftsync-verify/README.md) has every option. The same verifier runs in a browser
(`hazync-verify.wasm`) and on hazync.org.

The `.hzk` is a **binary proof** (an HZE1 file, a few hundred KB — 275,183 bytes for mainnet 1..200,
[`docs/libzync/PROOF_BUNDLE.md`](docs/libzync/PROOF_BUNDLE.md)), not text. A single block's proof from
`/api/proof/<block>` is not anchored at genesis on its own (it starts from the state before its block), so the
standalone verifier checks it only for block 1. For any other block, the prover host (Step 1) checks it with
`verify-any`, given that block's **leaf bundle** (the state before the block), which the board serves at
`/api/witness/<block>`. `verify-any` looks for it as `leaf_<block>.bin` in `$HAZYNC_BRIDGE_OUT`:

```
N=4400                                             # the block to check: one near the frontier (see below)
curl -fLOJ https://api.hazync.org/api/proof/$N     # lands as hazync-$N.hzk
mkdir -p leaves && curl -fo leaves/leaf_$N.bin https://api.hazync.org/api/witness/$N
HAZYNC_BRIDGE_OUT="$PWD/leaves" ./$HOSTBIN verify-any hazync-$N.hzk $N    # → RANGE-OK
```

⚠ **The board keeps leaf bundles only near the frontier** (and block 1's): once a block is proved below the frontier
its bundle is pruned, and `/api/witness/<block>` answers `404 {"error": "witness not available"}` (blocks 100 and
3,000 on 18.11.2026). For those blocks, check the spine above, or a fold that contains them: both start at genesis or
are joined into what does, so they are the check by hand.

## If something breaks

- The verifier (`hazync-verify-x86_64-linux-gnu`, and `hazync-verify-aarch64`) of releases up to v0.27.0 needs glibc
  2.39: on Ubuntu 22.04 the v0.24.0-v0.26.0 one prints ``weak version `GLIBC_2.39' not found`` and then runs normally
  (the result is the `SWIFTSYNC_VERIFY_*` line), while the v0.26.1 and v0.27.0 one, and every aarch64 one, stops with
  ``version `GLIBC_2.39' not found``. Run it on Ubuntu 24.04+ or in a container (`docker run --rm -v "$PWD:/w" -w /w
  ubuntu:24.04 ./hazync-verify-x86_64-linux-gnu …`), or use the host's own `libzync-verify`. Later releases build it
  for glibc 2.34 like the hosts ([`docs/BUILD_AND_RELEASE.md`](docs/BUILD_AND_RELEASE.md), "The glibc floor").
- `./host: cannot execute` or a `GLIBC` error — the prebuilt Linux binaries need glibc 2.34+ (Ubuntu 22.04+). On an older distro, run in a container or build from source (see [`prover/README.md`](prover/README.md)).
- The Linux CUDA prover needs **only the NVIDIA driver** (`libcuda.so.1`), not a CUDA toolkit or runtime — the engine
  links its CUDA runtime statically:

  ```
  $ ldd hazync-engine-x86_64-linux-gnu-cuda | grep -i cuda
  	libcuda.so.1 => /lib/x86_64-linux-gnu/libcuda.so.1
  ```

  CUDA 12.9 is a BUILD requirement, not a runtime one (see [`reproduce/hzengine-release.sh`](reproduce/hzengine-release.sh)).
  If you are downloading the prebuilt binary it does not apply to you. If proving cannot find the GPU, check the driver
  with `nvidia-smi`.
- `this coordinator accepts only signed claims: update your worker` — your worker is older than v0.21.5 and does
  not sign its claims. Download the current `hazync-worker` from the latest release; your identity in
  `~/.hazync` is unchanged.
- The coordinator rejects your proof with an image id (`METHOD_ID`) mismatch — your engine image is not the latest
  release's. The board's id is in https://api.hazync.org/api/meta and `./$HOSTBIN method-id` (with the engine
  environment set) prints yours: the board accepts only the published core image `f59101e1`, so a RISC Zero host, an
  older engine build, or one built outside the reproducible container is refused. Use the latest release, and restart
  any `run-workers.sh` loop started on an older one.
- Claims refused because the key already holds its limit (16 on the public board) — see
  [Several workers on one key](#several-workers-on-one-key).
- Anything else: open an issue with the **Board or prover problem** template.

## Running your own party

The coordinator (`coordinator/`) is optional and reusable. If you want to run your own proving effort, for signet, a
private run or a test, [`docs/RUN_YOUR_OWN_COORDINATOR.md`](docs/RUN_YOUR_OWN_COORDINATOR.md) and
[`docs/COORDINATOR.md`](docs/COORDINATOR.md) walk through standing one up; `coordinator/deploy/RUNBOOK.md` is the
operator's runbook for the public board's own box, [`docs/ENGINE_BOARD_INSTALL.md`](docs/ENGINE_BOARD_INSTALL.md) is
how the engine board was installed, and `coordinator/deploy/libzync/SWITCH.md` records how it moved to libzync
on RISC Zero before that. Contributors point their `COORD_URL` at your coordinator, and their proofs land in your ledger, not
ours. Each coordinator is its own island: separate ledger, separate frontier, separate stored proofs. The proofs
themselves are universal, so anyone can verify a proof from any party.

## Reviewing the code

If you would rather try to break it than prove blocks, that is the most valuable thing you can do. [`SECURITY.md`](SECURITY.md) is the map of where the soft spots are, and [`docs/SOUNDNESS.md`](docs/SOUNDNESS.md) and [`docs/EXTERNAL_REVIEW.md`](docs/EXTERNAL_REVIEW.md) say what a proof rests on and how to review it.

Changes to the code go through a pull request; the template asks for evidence and for the change's effect on the
image id (any change the guest compiles moves it).

Everyone taking part is covered by [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md); conduct and security reports go through the private form it names.
