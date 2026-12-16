# The whole header chain, 0..975,278, on the engine (01.12.2026)

`proof.hze`: one engine proof of headers 0..975,278 by the freeze headers image (77d89201..., the S1 container build of
08f9e2fe, reproduce/engine-ids.expected), proved on one A40 (RunPod, `engine/scripts/pod/engine200.py --stream` on
`hdrtool.py stream` of the node's headers, byte-identical to the 26.11 stream): prove 731 s, about $0.14 with the pod's
start and harvest; `hzengine verify` OK on hazync-coord, journal 2,124 bytes sha256 20bb754b... (the same journal as the
26.11 and 27.11 proofs: it does not hold the image); written by `hzengine wasm-inputs` (323,287 bytes). `vk.bin` is that
image's key (pin 85606113..., vk.sha256), `image_id` its id.

Until 01.12.2026 this was the 27.11.2026 proof of image 25b32ac5... (keys-hdr29), below.

## 27.11.2026 (replaced)

`proof.hze`: one engine proof of headers 0..975,278 (image 25b32ac5..., keys-hdr29: exe a080482e..., vm 00e00077...,
the 2^29 VM), proved on one RTX A6000 (RunPod pod gbk6ztfwyododf, `engine/scripts/gpu_block.sh` with RUN=run_one.sh
HARVEST_PROOFS=1, bundle_hdr.tgz as on 26.11): prove 722.0 s, job 743 s, GPU busy 65%, peak 23,856 MiB; `hzengine
verify` OK, journal 2,124 bytes sha256 20bb754b... (the same as the 26.11 runs), packed with `hzengine pack` (323,287
bytes). `vk.bin` is that image's key (pin in vk.sha256), `image_id` its id.

Checked: `zapp-headers --image $(cat image_id) --vk vk.bin --vk-sha256 "$(cat vk.sha256)" --expect 975278:00000000000000000001d951592f7a06f0d24697e4f9c362ae173fced55583e3`
gave SWIFTSYNC_VERIFY_OK (HAZYNC_VERIFY_* since v1.0.1, 15.12.2026; since 28.11.2026 SWIFTSYNC_VERIFY_CURRENT; since 29.11.2026 that needs the tip height, `--expect 975278:<hash>@975278`, and the bare form above is TIP UNCHECKED; chainwork 0x15731592c05251d96d07f062f >= Core's minimum; MMR root bb22154a..., RISC Zero's
receipt's root); another tip hash FAIL (since 28.11.2026 NOT ON YOUR CHAIN, exit 5). The tip hash is hazync-coord's node's `getblockhash 975278`.
