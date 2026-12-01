# engine4031: the engine's proof of mainnet headers 0..4,031

- `proof.hze`, `vk.bin`, `vk.sha256`, `image_id`: the freeze headers image's proof of headers 0..4,031 (77d89201..., the
  S1 container build of 08f9e2fe; the same stream as 26.11.2026, `hdrtool.py stream`), proved on CPU on hazync-coord
  01.12.2026, `hzengine verify` OK (journal 1,228 bytes sha256 d1db000b..., as before: the journal holds no image),
  written by `hzengine wasm-inputs`. Until 01.12.2026: keys-hdr's proof (163d229d..., engine/results/zapp_headers).
- `mmr_path_<h>_tip4031.txt`: block h's MMR path to the tip 4,031, one 64-hex hash per line, lowest first, as
  `zyncapp headers-mmr-path` prints it. 200 was made by that tool; 170 and 37 (27.11.2026, for wasm/test-headers.mjs)
  by `mmrpath.py` (zapp_headers::mmr::path in Python) from the box's `h0_4031.txt` (engine/results/zapp_headers/hdr.sh
  fetched it from the node), after it reproduced the 200 file byte for byte.
