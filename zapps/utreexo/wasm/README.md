# `zapps/utreexo/wasm`: the Utreexo roots zAPP checker in a browser

The same checks as `zapp-utreexo verify` (one library, `zapp_utreexo::verify_utreexo`), compiled to WebAssembly with a
raw ABI and hand-written glue (`zapp-utreexo.js`), as `swiftsync-verify-wasm`. The engine proof is checked on the device.

```sh
./build.sh          # byte-reproducible: scripts/wasm-build.sh, in the pinned container reproduce/wasm.Dockerfile
node test.mjs ../tests/data/engine   # the engine proofs (base after block 100, tip step 100 -> 150) through the WASM: 35 cases
```

| | |
|---|---|
| size | 701,517 bytes raw, 313,077 gzipped (engine only, with the published keys built in: the utreexo and utreexo-tip images' and the two core images', 96 KB each; 306,361 / 120,135 before them; before the cutover 1,119,493 bytes raw, 312,014 gzipped) |
| sha256 (this commit, `./build.sh`) | `89e6946be801374018efde20dc6791c949fba647e4f29217520929d9052bc42b` (freeze/genesis-verdict b603ab65, 01.12.2026: PROVEN FROM GENESIS TO h replaces DEMO for a chain from genesis on the published images; built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, on the laptop and on hazync-coord (a fresh clone of freeze/genesis-verdict 512320a6, clean tree, published image), equal, 01.12.2026). Before it `cc37efd9897d42b5fbcbd49c64f0cfa395ecd070e527870509447665e0929b01` (pub/utreexo, 01.12.2026: the published images built in, reproduce/engine-release.tsv) |
| tests | 35/35 (`node test.mjs`); `../test.sh` checks the built file's sha256 against this table (scripts/zapp-checks.sh) |


The JSON's `roots` write an Empty root as "empty" (in the journal: 32 zero bytes); load it as `BitcoinNodeHash::Empty`,
never as the hash 00…00.

The page names the network (`network`, `'mainnet'` by default, or `'signet'`): a proof of another network is `fail`;
the JSON's `network` is the one checked. `image_source` says where the utreexo image id comes from:
`"builtin-unpinned"` (with `image_label`) is the built-in one, not yet a pinned reproducible build, under which the
verdict is at most `demo`; `"caller"` is an id the page named (`imageHex`), whose code this checker does not know.

A browser has no node: the page must pass block H's hash (and the core tip's when T > H) from a source the user
trusts (`expectAt`, `expectTip`), else the verdict is at best `demo`.

**Published images** (reproduce/engine-release.tsv, the Stage 4 freeze, 01.12.2026): the utreexo and utreexo-tip images
and the core images are built in, their keys with them. A frame that names no image (empty image id, key and pin) is
checked against the published image of the proof's kind; an empty core image id or base image id is the published one.
A published id takes only its own key. A published image is never capped.

**Caller-named images** (decided 29.11.2026, engine/VERIFIER.md "Caller-named images"): an image id the frame names
that is not a published one caps the verdict at "demo" (CURRENT, BEHIND, TIP UNCHECKED; "fail" and "not-on-your-chain"
stay; `image_capped` says so where the JSON has it) unless the frame ends with the own-image chunk `[u32 1][1]` (after
every optional chunk, given empty to reach it): you built the images you name yourself. One chunk covers every image
on the call. The glue's `ownImage: true` adds it.
