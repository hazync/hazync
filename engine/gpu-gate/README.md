# The engine release's real-GPU gate fixtures (made 01.12.2026 from the frozen images; b170 remade 08.12.2026 for beta.3)

scripts/release_gpu_gate.py proves these on rented cards with the release's exact hzengine CUDA build and key
tarballs, and verifies every proof with the release's verifiers (engine/RELEASE_TOOLING.md). The Windows run
(scripts/release-gpu-gate-windows.ps1) proves the b170 entry. Every file here goes to each pod; SHA256SUMS pins every
input and anchor, and the gate checks them before renting anything (the pod checks them again).

**From v1.0.1 (16.12.2026 Linux, 19.12.2026 Windows).** The fixtures and the core image `f59101e1` are unchanged. The
staged core verifier is `1cfbaaef…`, which gives the same verdicts for the same proofs under their renamed tokens
(`HAZYNC_VERIFY_DEMO`, `_FAIL`, `_CURRENT`; a host-side rename only). The v1.0.1 gate passed with it: the Linux CUDA run
on 16.12.2026 (prover `b4380bab…`), and the Windows CUDA run on 19.12.2026, which proved b170 in 19 s on an RTX PRO 6000
Blackwell Server Edition with `hzengine.exe` `90131a06…` (zip `aea783f7…`) and verified it on Linux. The "Checked:" lines
below are the 08.12.2026 beta.3 record and keep that verifier's `SWIFTSYNC_VERIFY_*` tokens: that is what it printed.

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

Remade 08.12.2026 for v1.0.0-beta.3. The beta.1 export (b79dd796..., anchor aced708a..., made 01.12.2026 under core
b65280b6) failed beta.3's gate on an RTX PRO 6000: `hzengine prove-block` stopped at `parallel leaves: chunk_00: VM
error: execution error: program exit code 1`. #829 passes each chunk only its own inputs' spent outputs, so beta.3's core
f59101e1 refuses a chunk input written for the old one (beta.3's CPU hzengine refuses the beta.1 export the same way:
`VM error: execution error: program exit code 1`). The export and its anchor must be remade under every new core
(engine/RELEASE_PLAN.md).

On hazync-coord, with beta.3's staged release files (the release dry run's dist/): the product host
hazync-host-x86_64-linux-gnu (sha256 49fbe7df...), the core keys hazync-keys-core.tar.gz (core f59101e1, pin 69ed5f10,
sha256 812b5c70...) and the CPU hzengine hazync-engine-x86_64-linux-gnu (sha256 a0e14c3e...), from
prover/testdata/libzync/mainnet/block_170.json, with HAZYNC_COINLOG_TXCOUNTS=experimental/libzync-bench/cost/txcounts.txt:

```
export HAZYNC_BLOCK=block_170.json HAZYNC_COINLOG_TXCOUNTS=<getchaintxstats pairs> HAZYNC_ENGINE=<hzengine> HAZYNC_ENGINE_KEYS=<core keys>
hazync-host libzync-hints 170.lzb
HAZYNC_LZ_HINTS=170.lzb hazync-host engine-export export
```

`export_170.tgz` (4,527 bytes, sha256 9b177370...) is that directory without the engine's scratch dir `engine/`, packed
reproducibly (`tar --sort=name --owner=0 --group=0 --numeric-owner --mtime=@0 --mode=0644`, `gzip -n -9`). The
modelled coin log's untouched subtrees are random, so each export (and its anchor) is new bytes.

`state_169.json` (2,057 bytes, sha256 c20f2c0e..., anchor_id 39d86e83...) is the state the export's aggregate starts
from: a single-block export models the coin log around the block (lz.rs `cl_synth_around`: a demonstration anchor, so the
verdict is DEMO), and that state is not written out by the host, nor is it `libzync-anchor-json`'s (which is the state
before the modelling: its anchor id differs and the reader refuses it). It is the length-prefixed ChainState journal
(kind 0xC4A10012) inside `agg.in`, decoded with the core verifier's own `swiftsync_verify::decode_journal::<ChainState>`
and written as JSON (a 25-line scratch program: scan agg.in's words for a length word followed by the kind word, decode,
`serde_json::to_string`; one state found, height 169). The same program run on the beta.1 export's agg.in gives the
beta.1 file byte for byte (aced708a...), so the method is unchanged; the beta.3 state differs in utxo_roots,
utxo_leaves and trie_root.

Checked: `hzengine prove-block` on CPU (544.7 s wall: chunk_00 126.5 s, trie 113.5 s, aggregate 264.8 s) then
`hzengine pack` (image f59101e1, pin 69ed5f10; 275,323 bytes), and beta.3's staged core verifier
hazync-verify-x86_64-linux-gnu (sha256 a8faf3ee...) as the gate runs it (`--image --vk --vk-sha256 --own-image --anchor
state_169.json --expect 170:<hash>@170`): exit 2, SWIFTSYNC_VERIFY_DEMO, no failed check, the tip compared (CURRENT
line). The same proof with one byte flipped: exit 1, SWIFTSYNC_VERIFY_FAIL.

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
