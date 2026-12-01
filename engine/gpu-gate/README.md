# The engine release's real-GPU gate fixtures (made 01.12.2026 from the frozen images)

scripts/release_gpu_gate.py proves these on rented cards with the release's exact hzengine CUDA build and key
tarballs, and verifies every proof with the release's verifiers (engine/RELEASE_TOOLING.md). The Windows run
(scripts/release-gpu-gate-windows.ps1) proves the b170 entry. Every file here goes to each pod; SHA256SUMS pins every
input and anchor, and the gate checks them before renting anything (the pod checks them again).

`GATE`, one entry per line:

```
# <label> <kind> <keys> <input> <height> <block hash> <anchor|-> <want>
b170 block core export_170.tgz 170 00000000d114...a2ee state_169.json DEMO
hdr  headers headers headers_0_975278.stream 975278 00000000...583e3 - OK
```

- `kind`: `block` = a .tgz of the product host's `engine-export` directory for that block, proved by
  `hzengine prove-block`; `headers` = the headers zAPP's input stream (gzip allowed), proved by `hzengine prove`.
- `keys`: the record (reproduce/engine-release.tsv) it proves under; the pod gets the staged `hazync-keys-<keys>.tar.gz`.
- `anchor`: the state the block's proof starts from (the gate proves a base step), or `-` from genesis.
- `want`: the verdict the staged verifier must give (`DEMO`: exit 2 from an anchor; `OK`: exit 0, the whole header
  chain with its tip compared: CURRENT).

## b170: mainnet block 170 (the first payment, Satoshi to Hal)

On hazync-coord, with the product host e16e8289 (reproduce/host.expected), the freeze core keys (b65280b6, pin
550a26cf) and the release CPU hzengine (83be7c44), from prover/testdata/libzync/mainnet/block_170.json:

```
export HAZYNC_BLOCK=block_170.json HAZYNC_COINLOG_TXCOUNTS=<getchaintxstats pairs> HAZYNC_ENGINE=<hzengine> HAZYNC_ENGINE_KEYS=<core keys>
hazync-host libzync-hints 170.lzb
HAZYNC_LZ_HINTS=170.lzb hazync-host engine-export export
```

`export_170.tgz` (4,250 bytes, sha256 b79dd796...) is that directory without the engine's scratch dir `engine/`, packed
reproducibly (`tar --sort=name --owner=0 --group=0 --numeric-owner --mtime=@0 --mode=0644`, `gzip -n -9`).

`state_169.json` (sha256 aced708a..., anchor_id 356ecc92...) is the state the export's aggregate starts from: a
single-block export models the coin log around the block (lz.rs `cl_synth_around`: a demonstration anchor, so the
verdict is DEMO), and that state is not written out by the host, nor is it `libzync-anchor-json`'s (which is the state
before the modelling: its anchor id differs and the reader refuses it). It is the length-prefixed ChainState journal
(kind 0xC4A10012) inside `agg.in`, decoded with the core verifier's own `swiftsync_verify::decode_journal::<ChainState>`
and written as JSON (a 25-line scratch program: scan agg.in's words for a length word followed by the kind word, decode,
`serde_json::to_string`; one state found, height 169).

Checked: `hzengine prove-block` on CPU (532 s) then `hzengine pack` (image b65280b6, pin 550a26cf), and the core verifier
as the gate runs it (`--image --vk --vk-sha256 --own-image --anchor state_169.json --expect 170:<hash>@170`): exit 2,
SWIFTSYNC_VERIFY_DEMO, no failed check, the tip compared (CURRENT line).

## hdr: the whole header chain 0..975,278

`headers_0_975278.stream` (78,022,612 bytes, sha256 4bb7efca...) is too large for git: **make it with
`./make-header-stream.sh`** on the machine that runs the gate, from a mainnet node (`hdrtool.py fetch`, bitcoin-cli) or
from a headers file you already have (`./make-header-stream.sh h0_975278.txt`). It is `hdrtool.py stream` of the
headers, deterministic, and the script writes it only if it is the file SHA256SUMS pins (.gitignore keeps it out of
git). The same stream proved today on an A40 (731 s) and an RTX PRO 6000 Workstation Edition (266.8 s) under the freeze
headers image 77d89201 (journal sha256 20bb754b...), and zapp-headers gives that proof SWIFTSYNC_VERIFY_CURRENT (exit 0)
with `--expect 975278:<hash>@975278`. Without the file the gate stops before renting anything and names this script.

No large-block entry: a real one needs the block's export with its own anchor, as b170 has; the era benchmark's
exports (cost layout) were made for timing, not for this. The gate's blocks on the RTX PRO 6000 are measured in
engine/results/gpu_gate_08f9e2fe.
