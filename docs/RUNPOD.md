# Prove Bitcoin on RunPod

If you have a RunPod account, you can prove blocks for the Hazync board under your own name without building anything
or opening a shell. You make a key once, store it as a RunPod secret, pick a GPU and deploy my template. The pod runs
the signed release files, proves blocks, and signs each proof with your key.

**The board is open.** It moved to the engine on 15.12.2026 and restarted from genesis then: proofs made against the
old RISC Zero board do not carry over. Any pod running the current image proves for it.

## What it costs, and what you get

You pay RunPod for the GPU by the hour, at their price, for as long as the pod runs. I do not get any of it, and the
board does not pay you back. What you get is your name on every block you prove, on the public board and in the
explorer. Stop the pod when you are done: a running pod is billed whether or not it is proving.

## 1. Make a key, and back it up

The key is how the board knows the blocks are yours. It is an ed25519 key: 64 hex digits, the same `key.hex` the
worker uses everywhere else. Make it on your own computer, not on a pod. A pod's disk is wiped when the pod is
terminated, and a key made there goes with it.

With Docker:

```bash
docker run --rm ghcr.io/hazync/hazync-prover:v1.0.2 new-key
```

It prints a new key once and keeps no copy. Or, with the release's worker (`hazync-worker`, see
[CONTRIBUTING.md](../CONTRIBUTING.md)):

```bash
./hazync id yourname
cat ~/.hazync/key.hex
```

**Back the key up before you do anything else**, in a password manager or written down offline. If you lose it, the
blocks you proved stay under a name nobody can sign for again. That has happened once, and I could not undo it.
Anyone who has your key can submit work as you, so never paste it into a public field: a template's environment
variables are visible to everyone, so the key only ever goes into a secret.

## 2. Add two RunPod secrets

In the RunPod console, open **Settings > Secrets > Create Secret** and add:

| Secret name | Value |
|---|---|
| `hazync_key` | the 64 hex digits of your key |
| `hazync_handle` | the name the board shows for your blocks (up to 48 characters, no `< > & " '`) |

The names must match exactly. The template reads them as `{{ RUNPOD_SECRET_hazync_key }}` and
`{{ RUNPOD_SECRET_hazync_handle }}`, so they are filled in when your pod starts and never appear in the template.

If you would rather keep the key on a network volume: attach the volume at `/workspace` and put `key.hex` (and
`handle`, if you like) in `/workspace/.hazync/`. The pod uses that file when it is there. If you also set the
`hazync_key` secret, both must be the same key, or the pod refuses to start, so your credit never goes somewhere you
did not mean.

## 3. Deploy

Open the template "Prove Bitcoin for Hazync"
(<https://console.runpod.io/hub/template/y5fbmivb5q?ref=7i4o1y3x>, or search RunPod's templates for its name), pick any
NVIDIA GPU, and deploy. You can leave every setting as it is.
The ones you can change:

| Variable | Default | What it does |
|---|---|---|
| `HAZYNC_WORKERS` | one per GPU (max 4) | workers on the pod, 1 to 4. By default each card runs its own worker proving its own block, so every card stays busy. One key holds at most 4 open claims across all your pods, so this caps at 4. Set it to pick the number yourself. |
| `HAZYNC_ENGINE_GPUS` | unset | set this to prove **one** block at a time across this many cards (intra-block), instead of the default of a different block on each card. It is only faster on blocks large enough to fill the cards (late blocks); on small ones the extra cards wait. |
| `MODE` | `prove` | `prove` proves blocks; `fold` joins proved blocks into the larger proofs the chain proof absorbs, which the board needs about as much of as proving; `auto` (from v1.0.4) does both, each worker folding while the board offers a free pair and proving otherwise, so the pod's split follows the board. Leave `mixed` (prove, fold and anchor on one pod) to the board's own pod: only one anchoring worker may run. |
| `HAZYNC_FOLD_WORKERS` | `1` | with `MODE=mixed`, how many of the pod's workers fold; the rest prove (and with 3 or more workers, the last anchors) |
| `HAZYNC_SPINE_MIN_WIDTH` | `1` | only on the pod that anchors: wait until a folded piece this many blocks wide is ready before anchoring it, so the card goes to folding instead of many small anchoring steps (64 works well); `HAZYNC_SPINE_MAX_WAIT` caps the wait (1800 s) |
| `COORD_URL` | `https://api.hazync.org` | the board |
| `HAZYNC_DRAIN_WAIT` | `0` | seconds a stop waits for blocks in flight before handing them back (see below) |

## 4. Read the logs

Open the pod's **Logs** tab. A healthy start looks like this:

1. The release, and `credited to: <your handle>   public key: <64 hex digits>`. That is your public key, and it is
   fine to share. The private key is never printed.
2. The GPUs it found, and `engine: CUDA, N GPU(s)`.
3. The selftest. It checks that the image matches the board, verifies a real proof from the board, and proves block 1
   on your GPU. It ends with `ALL GOOD`.
4. `started 2 proving ...`, then each worker's lines, prefixed `[worker 1]`, `[worker 2]`. A `✓` means the board
   checked your proof and your name is on the block.

If it stops instead, the last lines say why, and nothing was claimed:

- **NO WORKER KEY**: the `hazync_key` secret is missing, or not named exactly that. Add it and deploy again.
- **not a worker key**: the secret is not 64 hex digits. The key itself is never shown in the log, only what is
  wrong with it.
- **the selftest failed**: usually a GPU or driver the engine cannot use. Try another GPU type.
- **every worker loop has stopped**: the board refused this setup (for example, an older image after a new release).
  Deploy the current template.

A pod that has stopped like this is still billed. Stop or terminate it.

## 5. Stop

Stop or terminate the pod from the console. When RunPod stops it, the workers stop taking blocks, and each worker
hands the block it had claimed back to the board, so nobody waits an hour for a claim that will never finish. With
the default `HAZYNC_DRAIN_WAIT=0` a proof that was half done is dropped and someone proves that block again. If your
pods get a longer stop grace from RunPod, set `HAZYNC_DRAIN_WAIT` to that many seconds and blocks close to done get
the chance to finish.

Terminating a pod deletes its disk. Your key is safe as long as it is in your secret and your backup, and your proofs
are already on the board.

## How the image is made

`ghcr.io/hazync/hazync-prover:<release>` contains nothing that is not in the release. Its build downloads the
release's Linux files, checks the signature on `SHA256SUMS.txt` against my release key
(`777FE81F 8CC077FD 3D08055E 852C2B31 90F5B928`, see [SECURITY.md](../SECURITY.md)), checks every file's SHA-256 and
the core key against its published pin, and fails if anything does not match. Nothing is compiled. The recipe is
[tools/runpod/](../tools/runpod/), and the image is published by
[.github/workflows/publish-pod-image.yml](../.github/workflows/publish-pod-image.yml) when a release is published.
To check the files yourself:

```bash
docker run --rm --entrypoint sha256sum ghcr.io/hazync/hazync-prover:v1.0.2 /opt/hazync/hazync-worker
```

and compare the result with that release's `SHA256SUMS.txt`.
