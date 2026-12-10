# zeroconf zAPP: an engine proof with real children (07.12.2026)

The zeroconf image v1.0.0-beta.3 publishes (154551da..., reproduce/engine-release.tsv; its own kind 0x5A5A0001) proved
that T (T.json, the fixture's: Core v31.1 accepts it at 110) is valid for block 111 on the regtest harness's tip 110
(2d5cc9c8...). Its children were verified in the guest:
- the core proof of block 110 by core-regtest (01ac439d..., `IMAGES=core-regtest KEEP_KEYS=1 reproduce/engine-ids.sh`
  at cec9d5a5 on hazync-coord; test-only, never a release image), the end of the harness's chain 1..110 proved FROM
  GENESIS on one RunPod A40, SECURE cloud, $0.59/hr (`engine/scripts/pod/engine200.py --card "NVIDIA A40"
  --budget-usd 0.7 --minutes 70 --blocks scripts/zapp-regtest/blocks/main --height 110 --live`, with the release CUDA
  hzengine 13b07d70... and the regtest host built at cec9d5a5 the CI way, `HAZYNC_LIBZYNC=1 HAZYNC_NETWORK=regtest
  cargo build --release --locked -p host`): **1,610 s** proving, 1,696 s from create to release, about $0.28; the
  outputs harvested twice before the release, both tarballs the same sha256 (e05ab4e9...), and the account checked
  empty of pods after;
- the speculative chunk for 111, exported again with that regtest host (HAZYNC_SPECULATIVE=1, HAZYNC_CHUNKS=1,
  `libzync-hints` then `engine-export`, engine/zapps/zeroconf/cases.sh's `chunk`): hazync#816 changed the chunk
  record, so engine/zapps/zeroconf/fixture/chunk_111.journal is re-written with it (same size, all_valid 1, height
  111); proved by the same core-regtest image on CPU on hazync-coord (596 s), its journal the export's byte for byte.

zeroconf proved on CPU on hazync-coord (851 s, cores 6, 7, 12, 13 next to other work) with the published keys (the
EXPORT_KEYS=1 build that made reproduce/engine-release.tsv's line); `hzengine verify` OK, journal 840 bytes sha256
6110e000...; `hzengine pack` wrote proof.hze (HZE1) and vk.bin, which is byte for byte keys/zeroconf.vk (pin in
vk.sha256); image_id is the zeroconf image's, core_image_id core-regtest's. `anchor_genesis.json` is the proved
chain's own anchor (the pod's anchor_effective.json: the regtest genesis state, byte-identical to the one before); the
WASM test, which asks this regtest proof as mainnet, gives it so the anchor check passes. `anchor_state_109.json` is
native prep's state at 109, the anchor of the 27.11 proof: the tests give it as an anchor that is NOT this proof's
(refused).

Until 07.12.2026 this was the freeze zeroconf image 60f49da3...'s proof over core-regtest 7f74b938...'s chain 1..110
(01.12.2026, an A40 pod: 1,675 s, about $0.29); before that, keys-z-zeroconf3's proof (1ee5f2d7...) over keys-rtch's
base step on the state at 109 (2d740159...), which the genesis-pinning guest (977439f0) refuses
(engine/zapps/zeroconf/fixture/README.md). `old_kind/` is unchanged: a proof of the image before 27.11.2026, refused
for its kind.
