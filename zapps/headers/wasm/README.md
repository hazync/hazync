# `zapp-headers-wasm`: the header-chain zyncAPP in a browser

The header-chain check of `zapp-headers` (one library, `zapps/headers`), compiled to WebAssembly: a page checks a
proof of the mainnet header chain from genesis, and that a block (by its MMR path) and a transaction in it (by its
merkle branch) are on that chain, on the device; nothing is uploaded. A module of its own (docs/libzync/ZYNCAPPS.md
§9), NOT part of the core verifier's `hazync-verify.wasm` (until 15.11.2026 `verifyHeaders` was the core's). Raw ABI,
no wasm-bindgen, as the core's; glue: `zapp-headers.js` (`loadHeaders`, `verifyHeaders`; `headersImageId` returns the published headers image's id).

The verdict (engine/VERIFIER.md "Verdicts", 28.11.2026; there is no "ok" any more): `current` (Core's minimum work, and
the tip is your source's current tip: `expect` `<height>:<hash>@<tip height>` with your tip's height equal to it),
`behind` (`behind` blocks below your tip: an inclusion holds, that many blocks deeper), `tip-unchecked` (no `expect`,
or a bare `<height>:<hash>`, which names a block but not your tip height, 29.11.2026), `not-on-your-chain`, `demo` (below the minimum work), `fail`. `included` is true only under `current` and
`behind`; `included_demo` under the others but `fail`.

```sh
./build.sh               # byte-reproducible: the core's flags (../../../scripts/wasm-build.sh), Rust 1.99.0, stage /tmp/zapp-headers-wasm-build
node test-headers.mjs    # the engine proof of headers 0..4,031 (../tests/data/engine4031), MMR paths to its tip, block 170's transactions (40 cases), its tip sources (2 more), and the verdicts on the whole chain 0..975,278 (6 more)
```

| | |
|---|---|
| size | 630,454 bytes raw, 277,258 gzipped (engine only, the published headers key and the core verifier's two published keys built in; 337,002 / 134,323 before them; before the cutover 1,141,119 bytes raw, 322,260 gzipped) |
| sha256 (this commit, `./build.sh`) | `00a6ea5dcddc09bccfa42085327f339937ff98e9813b61a88b3c396e39145af9` (verify/wasm-utxo-value, 30.12.2026: swiftsync-verify gains supply facts; built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, from a clean tree; CI rebuilds and compares). Before it `24188b111ee6cc1bc72b6aaefcfe6e01a46db9173904ed653d325b4d2762c5bd` (fix/v1.0.1-hazync-verify-tokens ff81d134, 15.12.2026: the verifier verdict tokens `SWIFTSYNC_VERIFY_*` → `HAZYNC_VERIFY_*` and the swiftsync-verify crate 0.1.0 → 1.0.1 (hazync-admin#9); the images built in are unchanged from the hash below; built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, on hazync-coord (a fresh clone, clean tree); CI rebuilds and compares). Before it `9b29c917f78b4bf4455eea2f70c3dc8bc27ba4d5b1e57d4f5960eb62efab8c81` (release/beta3-published-records 764caed2, 07.12.2026: the v1.0.0-beta.3 published records built in, core f59101e1 / core-signet 2834ce59 / zeroconf 154551da; built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, on hazync-coord (a fresh clone, clean tree); CI rebuilds and compares). Before it `91e4db34ad15bb254d84c160548d27852adab0a362efb312b0834102414778a5` (deps/serde-json-1.0.157 67c09e11, 07.12.2026: serde_json 1.0.157 for RUSTSEC-2026-0649/-0650 and the handover-verifier pin efd2e60b, hazync#850; built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, on hazync-coord (a fresh clone, clean tree); CI's zapps job rebuilds and compares). Before it `1fbcc899c86b227acb4eea6a581ac9e4e62f7fbcd7d379a4592a6201ac64acaf` (freeze/genesis-verdict b603ab65, 01.12.2026: PROVEN FROM GENESIS TO h replaces DEMO for a chain from genesis on the published images; built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, on the laptop and on hazync-coord (a fresh clone of freeze/genesis-verdict 512320a6, clean tree, published image), equal, 01.12.2026). Before it `ed41fb004223c1d70b8f84d6e970d581ff6236b16e77b182a36eb957d5f102ae` (pub/headers, 01.12.2026: the published headers image built in (its key, 96 KB) and the core verifier's published records) |
| reproduces | only with the same Rust and at the default stage path, as the core's (swiftsync-verify-wasm/README.md) |
| tests | `test-headers.mjs` (WASM_HEADERS_OK), run by `../test.sh` in CI's zapps job |

**The published image** (since the Stage 4 freeze, 01.12.2026; reproduce/engine-release.tsv): a frame with an empty id,
key and pin (the glue: no `imageHex`, `vk` or `pin`), or the published id with an empty key and pin, is checked against
the published headers image, its key built into the module, and is never capped.

**Caller-named images** (decided 29.11.2026, engine/VERIFIER.md "Caller-named images"): an image id the frame names that
is not the published one is the caller's and caps the verdict at "demo" (CURRENT, BEHIND, TIP UNCHECKED;
"fail" and "not-on-your-chain" stay; `image_capped` says so where the JSON has it) unless the frame ends with the
own-image chunk `[u32 1][1]` (after every optional chunk, given empty to reach it): you built the images you name
yourself. One chunk covers every image on the call. The glue's `ownImage: true` adds it.
