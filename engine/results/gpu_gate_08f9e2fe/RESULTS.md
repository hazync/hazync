# The Linux GPU gate on the freeze binaries (01.12.2026)

The release rule: the exact release binaries prove real blocks on a real Linux GPU, Blackwell included, before a release
(engine/RELEASE_PLAN.md, "GPU gate"). Here: the release CUDA hzengine (reproduce/hzengine.expected 5c055f58...) and the
freeze images of 08f9e2fe (reproduce/engine-ids.expected) on one RTX PRO 6000 Blackwell **Workstation** Edition, the
card of the references below. The Ampere side ran today too on an A40 with the same binary: engine200 1..200
(engine/results/engine200_b65280b6), the header chain 0..975,278 (zapps/headers/tests/data/engine975278) and zeroconf's
regtest chain 1..110 (zapps/zeroconf/tests/data/engine).

## Blocks: core b65280b6, pin 550a26cf

`engine/bench/era/run_card.py run` on a three-block bundle (blocks/list.tsv; `make_inputs.sh build` on hazync-coord with
the freeze core keys and the product host e16e8289; bundle sha256 776d369c...). Every proof verified on the pod and again
on hazync-coord under the pinned key (blocks/results.tsv). Pod about 4.5 minutes at $2.79/hr, about $0.21.

| block | wall | leaves + aggregate | peak GPU memory | the era benchmark on this card (image bc8ee16a) |
|---|---|---|---|---|
| 170 | 8.1 s | 3.7 + 3.0 s | 14.9 GiB | the light early blocks: 7.1 s (median) |
| 364,292 (the heaviest benchmarked) | 152.9 s | 137.6 + 12.3 s | 64.1 GiB | 156 / 162 s |
| 976,379 (the reference block) | 54.8 s | 35.1 + 17.4 s | 72.2 GiB | 51 / 54 s |

## The header chain 0..975,278: headers 77d89201, pin 85606113

`engine/scripts/pod/engine200.py --stream` on `hdrtool.py stream` of the node's headers (the same stream as 26.11). prove
**266.8 s** (the reference on this card: 266.2-268.0 s); `hzengine verify` OK on hazync-coord, journal 2,124 bytes
sha256 20bb754b... (the journal of every earlier proof of this chain). Pod about 5.7 minutes, about $0.27.

## Not covered here

Windows: the user tests the Windows build on a laptop GPU with the published beta (decided 01.12.2026).
