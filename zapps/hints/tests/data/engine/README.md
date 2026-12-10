# hints zAPP: an engine proof (07.12.2026)

The published hints image's proof for H = 200 (image 4b871b42..., unchanged since the freeze, reproduce/engine-release.tsv),
proved on CPU on hazync-coord (878 s, cores 6, 7, 12, 13 next to other work; `hzengine verify` OK, journal 988 bytes
sha256 ab5ffeeb...). Its child is the beta.3 core's proof of mainnet block 200 (image f59101e1..., proved from genesis
on one A40: engine/results/engine200_f59101e1), verified in the guest. The stream is `zyncapp hints-prove <blocks> 200
state_200.json` of that chain (the zyncapp of cec9d5a5); `hzengine wasm-inputs` wrote proof.hze (HZE1: the proof in
OpenVM's plain encoding, then the journal) and vk.bin, which is byte for byte keys/hints.vk (pin in vk.sha256);
image_id = sha256(exe ‖ vm). mainnet-200.hints (sha256 a1d359dd...: the stream's expected hash, the same) and
mainnet-200.undo are unchanged: the chain's data, not the image's.

Until 07.12.2026 this was the same hints image's proof over the freeze core b65280b6's engine200 proof (01.12.2026, CPU,
347 s, journal sha256 f13b3faa...); before that, keys-z-hints's proof over keys-ch's core proof (c7fe0eb8...), from
27.11.2026 (engine/results/zapp_hints). Replaced so every fixture is on the published core.
