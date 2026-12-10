# engine200 under the beta.3 core image f59101e1 (07.12.2026)

The engine chain's proof of mainnet 1..200, proved again by the core image that v1.0.0-beta.3 publishes
(f59101e1cd98679ece7a9a46b04de150fb7d5e891855b6fa9986869fb8b66ecb, key pin 69ed5f10..., reproduce/engine-release.tsv):
hazync#816/#829 and hazync#833 moved the core guest, so the beta.1/beta.2 fixture (engine/results/engine200_b65280b6)
no longer verifies under the published record. It replaces swiftsync-verify/tests/data/engine200's proof (the swap is
in the same change).

## How it was made

`engine/scripts/pod/engine200.py` on hazync-coord, the freeze's way (engine/results/engine200_b65280b6):

```
engine200.py --card "NVIDIA A40" --budget-usd 1.2 --minutes 120 --runpod-key <key file> \
  --engine-bin hazync-engine-x86_64-linux-gnu-cuda --keys <core keys> --vk-pin 69ed5f10... \
  --host hazync-host --verifier hazync-engine-x86_64-linux-gnu --rundir <new dir> --live
```

- one RunPod A40, SECURE cloud, listed and charged at $0.59/hr (the catalogue's SECURE price for the card);
- the release CUDA hzengine 13b07d70... (reproduce/hzengine.expected; `VARIANTS=cuda reproduce/hzengine-release.sh`
  at cec9d5a5 on hazync-coord);
- the core keys of `IMAGES="core core-signet zeroconf" EXPORT_KEYS=1 reproduce/engine-ids.sh` at cec9d5a5 on
  hazync-coord (engine-ids.expected's line, pin included);
- the product host 49fbe7df... (reproduce/host.expected; `reproduce/host-release.sh` at cec9d5a5, smoke OK);
- prover/testdata/libzync/mainnet's blocks.

The product host's `libzync-prove-range 1 200 <blocks> genesis`: **rc 0, 2,864 s** (times.tsv: per block); harvested
(sha-checked against the pod's own sha256sum), the pod released, the account checked empty of pods. The pod ran
2,958 s from create to release: about **$0.49**. Then here: `hzengine wasm-inputs --dir <keys> --proof
chain/block_200.ovm` (the CPU hzengine f6954cc1..., the release build of main f253f0d1, before #850 moved it to
a0e14c3e with serde_json 1.0.157): native verify true, the flipped-byte control refused.

| file | sha256 |
|---|---|
| proof.hze | a7666fa1c4b3417eef24783a492cedfe21f59caa6e11d537e0c9da42f5194631 |
| vk.bin | 69ed5f10c30eb46991ef7179c808e0bb2f8c4146ea6b8420dde5c4240dd2a3ea (= vk.sha256, the core key pin) |
| image_id | f59101e1cd98679ece7a9a46b04de150fb7d5e891855b6fa9986869fb8b66ecb |

**history.bin is byte-identical** to the fixture's (133bcec0...): it is the chain's data, not the image's, so the
fixture's coin, trie and journey facts (coin_*.json, trie_*.json, journey_*.json) do not change.

## A second machine

The same command on hazync-coord's CPU (cores 6, 7, 12, 13, nice 10; the same host, the CPU hzengine f6954cc1
and the same keys, next to the long fuzz and the memsafety rounds), started before the pod: 700-860 s a block. When
this was written it had proved blocks 1..10 (7,583 s): every journal sha256 its chain.log prints for them (each
block's trie and aggregate proof and the block's own, in order: 31 lines) is the same as the pod's chain.log prints
for the same blocks. The run continues (about 45 h for all 200); its later blocks are a check to add, not a
condition of this fixture.
