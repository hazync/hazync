# `zapp-zeroconf-wasm`: the zero-confirmation zyncAPP in a browser

The zeroconf check of `zapp-zeroconf` (one library, `zapps/zeroconf`), compiled to WebAssembly: a page checks a proof
that a transaction is consensus-valid for the block after a proven tip, every coin it spends unspent there, on the
device; nothing is uploaded. A module of its own (docs/libzync/ZYNCAPPS.md §9), NOT part of the core verifier's
`hazync-verify.wasm`, which it does not change. Raw ABI, no wasm-bindgen, as the core's; glue: `zapp-zeroconf.js`
(`loadZeroconf`, `verifyZeroconf`; `zeroconfImageId` returns the published zeroconf image id, built in with its key).

The same inputs as the CLI `zapp-zeroconf` apart from its node and explorer lookups: the proof, the txid, the wtxid of
the bytes you hold (optional), your tip from your own header chain (`expectTip`: `<height>:<hash>@<tip height>` your
block at the proof's height and your tip's height, or `@<tip height>`; a bare `<height>:<hash>` names a block, not your
tip height, and without a tip source the verdict is `tip-unchecked`), an
anchor state (optional, then at most DEMO), mainnet or signet, the zeroconf image id, the core image id, the zeroconf
image's key file and its pin. Consensus-valid for the next block: not final, not relay policy (../README.md).

```sh
./build.sh                                   # byte-reproducible: the core's flags (../../../scripts/wasm-build.sh), Rust 1.99.0, stage /tmp/zapp-zeroconf-wasm-build
node test-zeroconf.mjs ../tests/data/engine  # 27 cases on the zAPP's real engine proof (as ../test.sh)
```

The test proof is a regtest proof (tip 110, real children), and a release module has no regtest image (the tests-only
`regtest-test` feature is refused in any WASM graph), so the test asks it as mainnet: the real STARK, the journal, the
statement and every policy check run in the module, and the only check that fails is the network (the core profile's
regtest bit); each refusal case must add its own failing check. The verdicts on that proof (`current`, `behind`,
`tip-unchecked`, `not-on-your-chain`, `demo`; the JSON names, with `behind` the block count, engine/VERIFIER.md
"Verdicts") are tested natively (../tests/engine.rs, ../test.sh: the library and the CLI).

**Memory and the clock (review R3-6 #5, 28.11.2026).** `verify_zeroconf` takes the input frame (made by `alloc(len)`,
written in full) and frees it before it returns, and the glue frees each result with `free_result` once it has read
it: a page that verifies many times no longer keeps a proof's worth of memory per call (the Node test makes 40 calls
and checks the memory does not grow by them). `now` is the CALLER's clock: the glue passes this device's
(`Date.now()`), and the module, with no clock of its own, cannot bound a `now` it is given, as the CLI does against its
own; a page should not let a user type it. The anchor input (a state the core chain was proved from, at most DEMO)
stays while the test proof is the earlier zeroconf image's, which could be anchored there; the production image pins
the genesis anchor in the guest (977439f0), so with its proof the input can only ever FAIL. It goes when the fixture
is re-made on that image.

| | |
|---|---|
| size | 633,877 bytes raw, 278,967 gzipped (three published keys built in, ~96 KB each: the two core images' through the core verifier, and the zeroconf image's; 340,384 / 135,082 before them) |
| sha256 (this commit, `./build.sh`) | `10341cac2de5a10b71f1d0466050ee1b5f11c6eafe735549b1ac2173ea3787f4` (verify/wasm-utxo-value, 30.12.2026: swiftsync-verify gains supply facts; built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, from a clean tree; CI rebuilds and compares). Before it `def2395f8def670b00460d162da622360f080ccc98ed0326d3e213f8ed0d2ec1` (fix/v1.0.2 d676d663, 19.12.2026: the swiftsync-verify crate 1.0.1 → 1.0.2 with every dependent Cargo.lock; built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, on hazync-coord (a fresh clone, clean tree); CI rebuilds and compares). Before it `3deeb5f1bd347a0a3926ffbc2e03cc7123df5615f4dcdec391cc7bbe483fa31f` (release/beta3-published-records 764caed2, 07.12.2026: the v1.0.0-beta.3 published records built in, core f59101e1 / core-signet 2834ce59 / zeroconf 154551da; built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, on hazync-coord (a fresh clone, clean tree); CI rebuilds and compares). Before it `623562a6aa14c38556a776f14540afd307fb19c4baf285edd4f406398553a3ac` (deps/serde-json-1.0.157 67c09e11, 07.12.2026: serde_json 1.0.157 for RUSTSEC-2026-0649/-0650 and the handover-verifier pin efd2e60b, hazync#850; built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, on hazync-coord (a fresh clone, clean tree); CI's zapps job rebuilds and compares). Before it `f9aa4726aa03aac5dc21011958687887b4a091189f52f2197e5bae4d67d77bcb` (freeze/genesis-verdict b603ab65, 01.12.2026: PROVEN FROM GENESIS TO h replaces DEMO for a chain from genesis on the published images; built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, on the laptop and on hazync-coord (a fresh clone of freeze/genesis-verdict 512320a6, clean tree, published image), equal, 01.12.2026). Before it `10b19620f7214f7c22d1b4d022bd022cb8efa9cb5a43be0644d39e73f12a4810` (pub/zeroconf on freeze/publish 2aae9aed, 01.12.2026: the published zeroconf and core images built in (reproduce/engine-release.tsv); on the laptop and on hazync-coord (a fresh clone of engine/openvm 6b460d6c, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1), equal, 01.12.2026). Before it `94607e1a6d57b0a396a860f15d7783fa49edcb84d8ee6f7c67cbfbc9033978bb` (engine/openvm fable/readers 9dd9b732, the Fable f2 reader fixes of 30.11.2026: the core key rule of f2 #3 (a published record's key takes only its own pin); built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, on the laptop only (one machine's build: the second machine's check is PENDING), 30.11.2026). Before it `fe246916044a04b310a2f2c19f85d6dbb23d725034066729a39c288bc16921f0` (engine/openvm 0d7f0291, caller-named images capped at DEMO unless --own-image / ownImage (engine/VERIFIER.md "Caller-named images"); built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, on the laptop (a clean worktree of 0d7f0291) and on hazync-coord (a fresh clone of 0d7f0291), equal, 29.11.2026). Before it `3f641737ddfc1cc4d8af2b43dc594ab086d9ceb141d2ce84d93476d6df7d779e` (engine/openvm a43232e8, the exact tip verdicts of 29.11.2026: a bare h:hash is never CURRENT; facts ok only under CURRENT, with holds_at / behind (engine/VERIFIER.md); built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, on the laptop (a clean worktree of a43232e8) and on hazync-coord (a fresh clone of a43232e8), equal, 29.11.2026). Before it `fd6b898690c9c25b4fe32e0e91532a31c94b8b151f7069145354dfd212906c0c` (engine/openvm 13206a7e, the verdicts of 28.11.2026: CURRENT / BEHIND n / TIP UNCHECKED / NOT ON YOUR CHAIN replace OK (engine/VERIFIER.md "Verdicts") and the zeroconf weight bound of review R4-3 L-1; built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, the laptop, a clean worktree of 13206a7e, 28.11.2026; equal on a second machine: hazync-coord, a fresh clone of 53c03bf8 (no wasm input changed after 13206a7e), the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, 29.11.2026). Before it `174bf4fcf0f9e4d351e0976cda87b9fa416d0532ffeb16c3c698ba4eff1ada22` (engine/openvm 34adaa2d, review round 3's reader fixes (every reader says when an image id is the caller's; a coinbase deposit needs 100 confirmations; the zeroconf module frees its frame) and corecheck's bounded caches (R3-5 L4); built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, the laptop, a clean worktree of 34adaa2d, 28.11.2026; the second-machine check is PENDING). Before it `144a764dbbe369580d4dac03c4ae2b0358ad714c1bbab2de0d9bbe22e02f8b23` (engine/openvm, 28.11.2026: the first build; OpenVM v2.1.0 patched (engine/scripts/wasm_ovm.sh) as every module; built in the published image, the laptop. The second-machine check (hazync-coord, a fresh clone) is PENDING) |
| reproduces | only with the same Rust and at the default stage path, as the core's (swiftsync-verify-wasm/README.md) |
| tests | `test-zeroconf.mjs` 30/30 (01.12.2026: + the published image with no id, key or pin; the real proof verified in the module in about 60 ms on the laptop under Node), run by `../test.sh` |

**Published and caller-named images** (decided 29.11.2026, engine/VERIFIER.md "Caller-named images"): since the Stage 4
freeze (01.12.2026, reproduce/engine-release.tsv) the published zeroconf image (its key built into the module) and the
network's published core image are the defaults when the frame names none, and are never capped. An image id the frame
names that is not a published one is the caller's and caps the verdict at "demo" (CURRENT, BEHIND, TIP UNCHECKED;
"fail" and "not-on-your-chain" stay; `image_capped` says so where the JSON has it) unless the frame ends with the
own-image chunk `[u32 1][1]` (after every optional chunk, given empty to reach it): you built the images you name
yourself. One chunk covers every image on the call. The glue's `ownImage: true` adds it.
