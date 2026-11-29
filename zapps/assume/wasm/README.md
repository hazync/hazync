# `zapp-assume-wasm`: the assumevalid and assumeutxo zyncAPPs in a browser

The checks of `zapp-assume` (one library, `zapps/assume`), compiled to WebAssembly: a page checks the block it would
give a node as `-assumevalid`, and a Core `dumptxoutset` snapshot, against a verified core proof, on the device;
nothing is uploaded. A module of its own (docs/libzync/ZYNCAPPS.md §9), NOT part of the core verifier's
`hazync-verify.wasm` (until 15.11.2026 `verifyAssume` was the core's). Raw ABI, no wasm-bindgen, as the core's; glue:
`zapp-assume.js` (`loadAssume`, `verifyAssume`).

```sh
./build.sh             # byte-reproducible: the core's flags (../../../scripts/wasm-build.sh), Rust 1.99.0, stage /tmp/zapp-assume-wasm-build
node test-assume.mjs   # 11 cases on the real mainnet 1..200 proof and Core v31.1.0's dumptxoutset files (../vectors)
```

| | |
|---|---|
| size | 356,100 bytes raw, 141,235 gzipped (engine only; before the cutover 1,166,312 bytes raw, 331,988 gzipped) |
| sha256 (this commit, `./build.sh`) | `52c7c873a0fe63849a438ab7849c8efcdf325e38b66ba98444bafb624245ce32` (engine/openvm 0d7f0291, caller-named images capped at DEMO unless --own-image / ownImage (engine/VERIFIER.md "Caller-named images"); built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, on the laptop (a clean worktree of 0d7f0291) and on hazync-coord (a fresh clone of 0d7f0291), equal, 29.11.2026). Before it `b5bf0472d056c45f24673d403cce8da5e004e91d58b8bbd5f1b2ec5db75b28c3` (engine/openvm a43232e8, the exact tip verdicts of 29.11.2026: a bare h:hash is never CURRENT; facts ok only under CURRENT, with holds_at / behind (engine/VERIFIER.md); built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, on the laptop (a clean worktree of a43232e8) and on hazync-coord (a fresh clone of a43232e8), equal, 29.11.2026). Before it `d8c157f0152e54ecc046cdbb2e8bdd8d8aeb28ce8b03c0b0022e397aedd5839e` (engine/openvm 13206a7e, the verdicts of 28.11.2026: CURRENT / BEHIND n / TIP UNCHECKED / NOT ON YOUR CHAIN replace OK (engine/VERIFIER.md "Verdicts"); built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, the laptop, a clean worktree of 13206a7e, 28.11.2026; equal on a second machine: hazync-coord, a fresh clone of 53c03bf8 (no wasm input changed after 13206a7e), the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, 29.11.2026). Before it `b5c04bbe4e455472b95a3a74144209a8c67d0e10dff27b449b38b4dd85a62da2` (engine/openvm 34adaa2d, review round 3's reader fixes (every reader says when an image id is the caller's; a coinbase deposit needs 100 confirmations; the zeroconf module frees its frame) and corecheck's bounded caches (R3-5 L4); built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, the laptop, a clean worktree of 34adaa2d, 28.11.2026; the second-machine check is PENDING). Before it `ee33676495fa081094f7f19231cfb6388a8740d81402af81d8612e47f6a612f7` (engine/openvm, cutover C5: engine proofs only, the assume module with no RISC Zero code; OpenVM v2.1.0 patched (engine/scripts/wasm_ovm.sh, tree digest 38eccd09) in every build; built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, the laptop at e053e1f8 (27.11.2026) and hazync-coord, a fresh clone of a297fe2e (28.11.2026), equal: round 2's verifier changes (engine/reviews/round2/fixes.md). Before it `aed37a5848be3929556ba6c5b1d10f57891f2e0ebf35ae8ae5aae035af9efe71` (the same build at the cutover: hazync-coord, a fresh clone of ba9ec0b8, and the laptop twice, equal, 27.11.2026)). Before it `b6c7e208f3aeced3acad7d8d161722d82cdbe009cf05ac48d60c117e839f950f` (engine/openvm: the core verifier it links, with its engine changes (swiftsync-verify's `engine` feature, off in this build: the image record's optional key, the shared statement checks); built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, hazync-coord (a fresh clone of 866cba06) and the laptop (twice), equal, 27.11.2026). Before it `582dc8fafd608752582029c87fd615529598875e28e744303847f96b3c686075` (feat/zapp-assume on main after #762 strict facts; built in the published image, laptop). Before it `5be95c43f6ca5d0add836b85792112bd80fd6078ef754165c733b50beaa289c8` (merged with main's #758: the core verifier it links decodes receipts strictly, and zapp-corecheck's `image_used` decodes through it; built in the published image `ghcr.io/hazync/hazync-wasm-build@sha256:d46e4164…`, laptop and hazync-coord (a fresh clone of github main plus this branch's commits as a git bundle), 18.11.2026). Before it `09704efb8ba5baef0e63a1acbb669effaa398f5149a98b11f1ba7124c2c3bc63` (Rust 1.99.0 in the pinned container reproduce/wasm.Dockerfile, the published image `ghcr.io/hazync/hazync-wasm-build@sha256:d46e4164…` (tag 27a0579f77c95178), fixed stage path; laptop and hazync-coord (a fresh clone of 30991669), 18.11.2026; with the header-run height fix of 18.11.2026 (`HeaderChain::tip_height` without an intermediate overflow, a run no chain has an error); before it `f5a4e5c7…`) |
| reproduces | only with the same Rust and at the default stage path, as the core's (swiftsync-verify-wasm/README.md) |
| tests | `test-assume.mjs` 11/11, run by `../test.sh` in CI's zapps job |

**Not for a mainnet snapshot.** The page passes the whole file in one frame: it is held twice (the page's copy and the
module's), each chunk's length is a u32 (4 GiB at most), and a 32-bit WebAssembly memory is 4 GiB in all, while
mainnet's snapshot is several GB. Use it for low heights and demonstrations; check a mainnet snapshot with the CLI or
the C ABI, which stream it (docs/libzync/ASSUME_ZAPPS.md §1).

The frame has no lineage chunk (the core's optional last one): an image the built-in table does not list, with its own
handovers, is checked with the core verifier.

**Caller-named images** (decided 29.11.2026, engine/VERIFIER.md "Caller-named images"): no engine image is published
yet, so every image id the frame names is the caller's and caps the verdict at "demo" (CURRENT, BEHIND, TIP UNCHECKED;
"fail" and "not-on-your-chain" stay; `image_capped` says so where the JSON has it) unless the frame ends with the
own-image chunk `[u32 1][1]` (after every optional chunk, given empty to reach it): you built the images you name
yourself. One chunk covers every image on the call. The glue's `ownImage: true` adds it.
