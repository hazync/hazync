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
| sha256 (this commit, `./build.sh`) | `8347ca3b7e1c55a79e703e77ce17d46010f145268bf0da00cb45fc2272350348` (release/beta3-published-records 764caed2, 07.12.2026: the v1.0.0-beta.3 published records built in, core f59101e1 / core-signet 2834ce59 / zeroconf 154551da; built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, on hazync-coord (a fresh clone, clean tree); CI rebuilds and compares). Before it `4afd7d764fa2b44ee0a99a1591646e15e5020a41afafa96ca57e8476eaa980d7` (deps/serde-json-1.0.157 67c09e11, 07.12.2026: serde_json 1.0.157 for RUSTSEC-2026-0649/-0650 and the handover-verifier pin efd2e60b, hazync#850; built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, on hazync-coord (a fresh clone, clean tree); CI's zapps job rebuilds and compares). Before it `0a99fd294e46a94d7bc69264eeb54a9a9e3a26e830918e1233bd3b9e82094689` (fix/818-image-leak, 05.12.2026: the core image cached, not leaked per verification, #818; before it 21b8bbaf, fix/beta2-review c17f2aba, 02.12.2026, beta.1 review: the published utreexo / utreexo-tip id takes only its own key in the library; built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, on hazync-coord (a fresh clone, clean tree); CI's zapps job rebuilds and compares). Before it `89e6946be801374018efde20dc6791c949fba647e4f29217520929d9052bc42b` (freeze/genesis-verdict, 01.12.2026, v1.0.0-beta.1) |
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
