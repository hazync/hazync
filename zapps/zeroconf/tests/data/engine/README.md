# zeroconf zAPP: an engine proof with real children (01.12.2026)

The freeze zeroconf image (60f49da3..., the S1 container build of 08f9e2fe; its own kind 0x5A5A0001) proved that T
(T.json, the fixture's: Core v31.1 accepts it at 110) is valid for block 111 on the regtest harness's tip 110
(2d5cc9c8...). Its children were verified in the guest:
- the core proof of block 110 by core-regtest (7f74b938..., `reproduce/engine-ids.sh` with IMAGES=core-regtest at the
  freeze source; test-only, never a release image), the end of the harness's chain 1..110 proved FROM GENESIS on one
  A40 (`engine/scripts/pod/engine200.py --blocks scripts/zapp-regtest/blocks/main --height 110`, the regtest host
  built in reproduce/host.Dockerfile's container: 1,675 s, about $0.29);
- the speculative chunk for 111 (the 27.11.2026 export; its journal is engine/zapps/zeroconf/fixture/chunk_111.journal
  byte for byte), proved by the same core-regtest image on CPU (217 s).

zeroconf proved on CPU on hazync-coord (289 s); `hzengine verify` OK, journal 840 bytes sha256 a25affe3...; `hzengine
pack` wrote proof.hze (HZE1) and vk.bin (pin in vk.sha256); image_id is the zeroconf image's, core_image_id
core-regtest's. `anchor_genesis.json` is the proved chain's own anchor (the pod's anchor_effective.json: the regtest
genesis state); the WASM test, which asks this regtest proof as mainnet, gives it so the anchor check passes.
`anchor_state_109.json` is native prep's state at 109, the anchor of the 27.11 proof: the tests now give it as an
anchor that is NOT this proof's (refused).

Until 01.12.2026 this was keys-z-zeroconf3's proof (1ee5f2d7...) over keys-rtch's base step on the state at 109
(2d740159...), which the genesis-pinning guest (977439f0) refuses (engine/zapps/zeroconf/fixture/README.md). `old_kind/`
is unchanged: a proof of the image before 27.11.2026, refused for its kind.
