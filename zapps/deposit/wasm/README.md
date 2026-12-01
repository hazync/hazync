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
| size | 691,881 bytes raw, 301,343 gzipped (engine only, the core verifier's two published keys and the published headers key built in; 397,061 / 157,410 before them; before the cutover 1,198,688 bytes raw, 343,603 gzipped) |
| sha256 (this commit, `./build.sh`) | `f976fe2972d7ac9ea9dd8eefd46a2a8361cc9c6d4a4044e850f6f5911f3cc828` (pub/headers, 01.12.2026: the published core and header-chain images built in) |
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
