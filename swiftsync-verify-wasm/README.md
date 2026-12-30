# `swiftsync-verify-wasm`: the libzync chain-proof verifier in a browser

The same checks as `swiftsync-verify` (one library), compiled to WebAssembly, with a one-page front end. Released as
`hazync-verify.wasm` with this directory's `swiftsync-verify.js` as `hazync-verify.js` (serve the two together). It
checks core chain proofs only: the header-chain zyncAPP's `verifyHeaders` is its own module since 15.11.2026
(`../zapps/headers/wasm`, `zapp-headers.js`; docs/libzync/ZYNCAPPS.md §9). It checks engine (OpenVM) proofs: by default against the network's published image, its key built in (since the Stage 4
freeze, 01.12.2026: reproduce/engine-release.tsv); for an image you rebuilt, a caller gives the image id, its verifying
key file and the key's pin (`verify({ ..., imageHex, vk, pin })`). The RISC Zero chain's proofs are checked with
v0.27.1's verifier. The proof and its facts are verified on the device; nothing is uploaded. No wasm-bindgen: a raw ABI and ~60 lines of
hand-written glue (`swiftsync-verify.js`), so the `.wasm` is a plain cargo output anyone can rebuild and compare.

```sh
./build.sh                                   # byte-reproducible: installs and uses Rust 1.99.0 itself (HAZYNC_WASM_TOOLCHAIN), stages the sources at a fixed path
node test-vectors.mjs                        # the vectors of ../swiftsync-verify/vectors through the WASM
node test-engine-frame.mjs target/wasm32-unknown-unknown/release/swiftsync_verify_wasm.wasm ../swiftsync-verify/tests/data/engine200
node test-facts-frame.mjs                    # verify_facts' frame on the engine chain's proof of 1..200
cp target/wasm32-unknown-unknown/release/swiftsync_verify_wasm.wasm . && python3 -m http.server   # then open index.html
```

`swiftsync-verify.js` is an ES module. Node 24 imports it as it is; Node 18 reads a `.js` file outside an ES package
as CommonJS and fails on its `export` (other older Node versions may too). Copy it to a `.mjs` name first and import
that, as `test-facts-frame.mjs` does (checked on Node 18 and Node 24, 30.11.2026).

| | |
|---|---|
| size | 626,394 bytes raw, 265,182 gzipped (engine only, with the two published core keys built in, 96 KB each; 429,328 / 169,109 before them; before the cutover 1,241,166 bytes raw, 360,495 gzipped) |
| sha256 (this commit, `./build.sh`) | `4de4c22a1b7b71a9f2db31ad87892c487b539fef38184f49c1db91f2706e1efb` (verify/wasm-utxo-value bc9bef4c, 30.12.2026: `verify_facts` also checks `supplies` (a block's coin totals opened in the proof's block forest) and answers each checked one; built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, on the laptop (clean tree); CI rebuilds and compares). Before it `f65f59cfb99ea49b539e76c829f50cbe8cb08d304857479d6cb0c508eaf21750` (verify/wasm-utxo-value ef96e202, 30.12.2026: the answer also reports `utxo_value`, the satoshis in the live coins at the proven height; built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, on the laptop (clean tree); CI rebuilds and compares). Before it `49ed3107f125c822aec502ca067d1e36e190e79d216cf95a143f593721a81e22` (fix/v1.0.2 d676d663, 19.12.2026: the swiftsync-verify crate 1.0.1 → 1.0.2 with every dependent Cargo.lock; built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, on hazync-coord (a fresh clone, clean tree); CI rebuilds and compares). Before it `290f389880818000cd8e0a9ea53dc2ece07e2dd635ce81a429b8a178e424fc21` (fix/v1.0.1-hazync-verify-tokens ff81d134, 15.12.2026: the verifier verdict tokens `SWIFTSYNC_VERIFY_*` → `HAZYNC_VERIFY_*` and the swiftsync-verify crate 0.1.0 → 1.0.1 (hazync-admin#9); the images built in are unchanged from the hash below; built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, on hazync-coord (a fresh clone, clean tree); CI rebuilds and compares). Before it `4e823392ed776396924b31d38967ae0254d27200ac804c394a02f35e3a8f7196` (release/beta3-published-records 764caed2, 07.12.2026: the v1.0.0-beta.3 published records built in, core f59101e1 / core-signet 2834ce59 / zeroconf 154551da; built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, on hazync-coord (a fresh clone, clean tree); CI rebuilds and compares). Before it `84e5a3e1ba9693d3b6f01fb233508e3d21b4aeebbaa94e5d574203249572955c` (deps/serde-json-1.0.157 67c09e11, 07.12.2026: serde_json 1.0.157 for RUSTSEC-2026-0649/-0650 and the handover-verifier pin efd2e60b, hazync#850; built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, on hazync-coord (a fresh clone, clean tree); equal to CI's builds at db88c7c1 and 67c09e11). Before it `cff95e41f412c28ab8288f14fd9d8667422deb029e555463a10dd307bf5ab169` (freeze/genesis-verdict 38345ba9, 01.12.2026: PROVEN FROM GENESIS TO h replaces DEMO for a chain from genesis on the published images; built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, on the laptop and on hazync-coord (a fresh clone of freeze/genesis-verdict 512320a6, clean tree, published image), equal, 01.12.2026). Before it `0d70bdc5d2e66bec898cd21825af6f9ba940f0fc538bef8b3e47374e7c6d58ea` (freeze/genesis-verdict b603ab65, 01.12.2026: PROVEN FROM GENESIS TO h replaces DEMO for a chain from genesis on the published images; built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, on the laptop only: the second machine's check is PENDING). Before it `7bb3154c71a569607b677c02933b9ccacdfceb18df1847cf56e1f4092c6fc83e` (freeze/publish, 01.12.2026: the published core images built in, reproduce/engine-release.tsv) |
| released asset | v1.0.0-beta.1 (02.12.2026, pre-release) ships this module: `cff95e41…`, the hash above. Every release up to v0.27.1 shipped the RISC Zero verifier (v0.27.0's `hazync-verify.wasm`: `0c8cf026…`). Each release's hash is in its signed `SHA256SUMS.txt`, and `./build.sh` on a checkout of its tag reproduces it |
| reproduces | on any x86_64 machine with docker, cargo >= 1.78 (it reads the v4 Cargo.lock), python3 and the network (no wasm32 Rust needed): `./build.sh` builds in the pinned container `reproduce/wasm.Dockerfile` (Rust 1.99.0, base image by digest, an Ubuntu archive snapshot) at the fixed stage path `/tmp/swiftsync-wasm-build`, so neither the host's toolchain nor its paths reach the bytes. The Rust version does: a new toolchain pin means a new hash |
| vectors | 14/14 (`test-vectors.out`; the 2 CLI-only cases of the manifest are skipped) |
| engine frame / facts frame | `test-engine-frame.mjs`: block 200 PROVEN FROM GENESIS (`from-genesis`, `proven_to` 200; DEMO before 01.12.2026), its four refusals, and the published image without a key in the frame (from-genesis, its key built in); `test-facts-frame.mjs`: 11/11 (28.11.2026: with the tip sources' grammar and the new verdict names) |
| browser | checked 27.11.2026 in headless Chromium: block 200's engine proof with its image id, key and pin gave DEMO (`from-genesis` since 01.12.2026), a wrong pin FAIL; 390 px wide at phone width; no console errors (engine/CUTOVER.md) |

**Caller-named images** (29.11.2026, engine/VERIFIER.md): an image id the frame names that is not a published one caps
the verdict at "demo" (`image_capped` true) unless the frame ends with the own-image chunk `[u32 1][1]` after the lineage
chunk (given empty): you built it yourself. The glue's `ownImage: true` adds both.

**What a browser cannot do:** step 7 of the proposal's §5 (the tip is on your own most-work chain) needs your
node, so the page prints the proven tip and chainwork for you to compare, as the CLI does without `--bitcoin-cli`.
WebAssembly has no clock, so the page passes the device's time for `time-too-new`.
