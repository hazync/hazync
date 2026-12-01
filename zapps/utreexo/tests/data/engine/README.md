# utreexo zAPP: engine proofs (01.12.2026)

Proved on CPU on hazync-coord by the freeze images (the S1 container build of 08f9e2fe, reproduce/engine-ids.expected).
Both have the freeze core's proof of mainnet block 200 (image b65280b6..., proved from genesis:
engine/results/engine200_b65280b6) as a child, verified in the guest. The streams are `zyncapp utreexo-prove` and
`zyncapp utreexo-tip-prove` of that chain; `hzengine wasm-inputs` wrote each file (HZE1: the proof in OpenVM's plain
encoding, then the journal) and its key file.

| file | image (sha256(exe ‖ vm)) | key pin (sha256 of the .vk) |
|---|---|---|
| base100.hze: the base, roots after block 100, core tip 200 (534 s; journal sha256 7ddffeeb...) | utreexo c43609d5... | 5cb55df3... |
| step150.hze: a tip step 100 -> 150 on that base (410 s; journal sha256 27e502ef...) | utreexo-tip 15b04231... | 255e13c9... |

The core image: b65280b6.... ids.txt lists all of them in full (its labels keys-z-utreexo, keys-z-utreexo-tip and
keys-ch are the names scripts look up). Until 01.12.2026 these were the 27.11.2026 proofs of keys-z-utreexo 340f6675... and
keys-z-utreexo-tip 6ecf6f43... over keys-ch's core proof c7fe0eb8... (engine/results/zapp_utreexo).
