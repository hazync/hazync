# `zapp-deposit-wasm`: the deposit-proof zyncAPP in a browser

The deposit check of `zapp-deposit` (one library, `zapps/deposit`, on the header-chain zAPP `zapps/headers`),
compiled to WebAssembly: a page checks a deposit bundle against the caller's expectations (the txid, the output, the
depth), on the device; nothing is uploaded. A module of its own (docs/libzync/ZYNCAPPS.md §9), NOT part of the core
verifier's `hazync-verify.wasm` (until 15.11.2026 `verifyDeposit` was the core's). Raw ABI, no wasm-bindgen, as the
core's; glue: `zapp-deposit.js` (`loadDeposit`, `verifyDeposit`). Its `verdict` (engine/VERIFIER.md "Verdicts",
28.11.2026; no "ok" any more): "current", "behind" (with `behind`, the block count), "tip-unchecked",
"not-on-your-chain", "demo", "fail"; gate on `accepted` only (current or behind, or tip-unchecked with
`"require_identity": false`).

```sh
./build.sh                                                       # byte-reproducible: the core's flags (../../../scripts/wasm-build.sh), Rust 1.99.0, stage /tmp/zapp-deposit-wasm-build
node test-deposit.mjs ../target/release/zapp-deposit             # 32 cases on bundles `zapp-deposit build` makes from the engine proofs (the bundles bound to the 0..4,031 header proof: DEMO at best, below minimum work; a tip source on the chain leaves DEMO, one not on it is FAIL)
```

| | |
|---|---|
| size | 692,639 bytes raw, 301,659 gzipped (engine only, the core verifier's two published keys and the published headers key built in; 397,061 / 157,410 before them; before the cutover 1,198,688 bytes raw, 343,603 gzipped) |
| sha256 (this commit, `./build.sh`) | `29faaf0aa6959b450c16045f3e00fe2dccb22a83f01a544d2b8009002501d5f4` (verify/wasm-utxo-value, 30.12.2026: swiftsync-verify gains supply facts; built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, from a clean tree; CI rebuilds and compares). Before it `7b58b77444c749f43dabfd59942e252f5dc7ea5815ae2d6baa81f65805039b4a` (fix/v1.0.2 d676d663, 19.12.2026: the swiftsync-verify crate 1.0.1 → 1.0.2 with every dependent Cargo.lock; built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, on hazync-coord (a fresh clone, clean tree); CI rebuilds and compares). Before it `bcb3c2ff6eae6b730dd86f3d9f4f9b2276c8535faea4222b9b91f33741dbbbe2` (fix/v1.0.1-hazync-verify-tokens ff81d134, 15.12.2026: the verifier verdict tokens `SWIFTSYNC_VERIFY_*` → `HAZYNC_VERIFY_*` and the swiftsync-verify crate 0.1.0 → 1.0.1 (hazync-admin#9); the images built in are unchanged from the hash below; built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, on hazync-coord (a fresh clone, clean tree); CI rebuilds and compares). Before it `58732e61ffc8e3b512fd0518e4a8bdf6998df87ee2329361ca2ca3d1e9866124` (release/beta3-published-records 764caed2, 07.12.2026: the v1.0.0-beta.3 published records built in, core f59101e1 / core-signet 2834ce59 / zeroconf 154551da; built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, on hazync-coord (a fresh clone, clean tree); CI rebuilds and compares). Before it `b9b91e4717fb5fe9c3f504c23fc6e04be07a1902e342b70bc284a1bdaf78e9c0` (deps/serde-json-1.0.157 67c09e11, 07.12.2026: serde_json 1.0.157 for RUSTSEC-2026-0649/-0650 and the handover-verifier pin efd2e60b, hazync#850; built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, on hazync-coord (a fresh clone, clean tree); CI's zapps job rebuilds and compares). Before it `ea5056e257f7668f3a6ab8365907b86351e84832556c1c6702224ca344843827` (fix/beta2-review c17f2aba, 02.12.2026, beta.1 review: PROVEN FROM GENESIS TO h names the fully validated height, not the header tip; built in the published image, HAZYNC_WASM_REQUIRE_CLEAN=1 HAZYNC_WASM_REQUIRE_PUBLISHED=1, on hazync-coord (a fresh clone, clean tree); CI's zapps job rebuilds and compares). Before it `5a2e3a648ece544bc2f0c3d920da868bf8821aa5d67e7ab86879ed2fdd667344` (freeze/genesis-verdict, 01.12.2026, v1.0.0-beta.1) |
| reproduces | only with the same Rust and at the default stage path, as the core's (swiftsync-verify-wasm/README.md) |
| tests | `test-deposit.mjs` 24/24, run by `../test.sh` in CI's zapps job |

**The published images** (since the Stage 4 freeze, 01.12.2026; reproduce/engine-release.tsv): an image whose key and
pin chunks are empty, with its id empty or the published one (the glue: no id, key or pin), is the published core or
header-chain image, its key built into the module, never capped.

**Caller-named images** (decided 29.11.2026, engine/VERIFIER.md "Caller-named images"): an image id the frame names that
is not the published one is the caller's and caps the verdict at "demo" (CURRENT, BEHIND, TIP UNCHECKED;
"fail" and "not-on-your-chain" stay; `image_capped` says so where the JSON has it) unless the frame ends with the
own-image chunk `[u32 1][1]` (after every optional chunk, given empty to reach it): you built the images you name
yourself. One chunk covers every image on the call. The glue's `ownImage: true` adds it.
