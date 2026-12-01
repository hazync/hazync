# hints zAPP: an engine proof (01.12.2026)

The freeze hints image's proof for H = 200 (image 4b871b42..., the S1 container build of 08f9e2fe,
reproduce/engine-ids.expected), proved on CPU on hazync-coord (347 s; `hzengine verify` OK, journal 988 bytes sha256
f13b3faa...). Its child is the freeze core's proof of mainnet block 200 (image b65280b6..., proved from genesis:
engine/results/engine200_b65280b6), verified in the guest. The stream is `zyncapp hints-prove <blocks> 200
state_200.json` of that chain; `hzengine wasm-inputs` wrote proof.hze (HZE1: the proof in OpenVM's plain encoding, then
the journal), vk.bin and vk.sha256; image_id = sha256(exe ‖ vm). mainnet-200.hints (sha256 a1d359dd...) and
mainnet-200.undo come from the zAPP host's native derivation for the same chain, byte for byte the files of the
27.11.2026 fixture (the chain's data, not the image's).

Until 01.12.2026 this was keys-z-hints's proof over keys-ch's core proof (c7fe0eb8...), from 27.11.2026
(engine/results/zapp_hints); replaced so every fixture is on the freeze core.
