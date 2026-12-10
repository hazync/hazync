# utreexo zAPP: engine proofs (07.12.2026)

Proved on CPU on hazync-coord (cores 6, 7, 12, 13 next to other work) by the published utreexo and utreexo-tip images
(unchanged since the freeze, reproduce/engine-release.tsv; their keys the release tarballs'). Both have the beta.3 core's
proof of mainnet block 200 (image f59101e1..., proved from genesis on one A40: engine/results/engine200_f59101e1) as a
child, verified in the guest. The streams are `zyncapp utreexo-prove` and `zyncapp utreexo-tip-prove` of that chain
(the zyncapp of cec9d5a5); `hzengine wasm-inputs` wrote each file (HZE1: the proof in OpenVM's plain encoding, then the
journal) and its key file, byte for byte the .vk files here before.

| file | image (sha256(exe ‖ vm)) | key pin (sha256 of the .vk) |
|---|---|---|
| base100.hze: the base, roots after block 100, core tip 200 (1,470 s; journal sha256 76c8e1b3...) | utreexo c43609d5... | 5cb55df3... |
| step150.hze: a tip step 100 -> 150 on that base (1,074 s; journal sha256 dbf0f570...) | utreexo-tip 15b04231... | 255e13c9... |

The core image: f59101e1.... ids.txt lists all of them in full (its labels keys-z-utreexo, keys-z-utreexo-tip and
keys-ch are the names scripts look up). The fuzz corpus's base100.hze copies are this file, and base100_flipped.hze is
it with byte 4096 flipped, as before.

Until 07.12.2026 these were the same images' proofs over the freeze core b65280b6's engine200 proof (01.12.2026: 534 s,
journal sha256 7ddffeeb...; 410 s, 27e502ef...); before that, the 27.11.2026 proofs of keys-z-utreexo 340f6675... and
keys-z-utreexo-tip 6ecf6f43... over keys-ch's core proof c7fe0eb8... (engine/results/zapp_utreexo).
