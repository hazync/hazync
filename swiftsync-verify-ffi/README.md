# `swiftsync-verify-ffi`: the libzync chain-proof verifier as a C library

One call, `swiftsync_verify(...)` (`include/swiftsync_verify.h`), running the same checks as the CLI and the WASM
build. For C or C++ hosts, e.g. a SwiftSync node in Bitcoin Core (`history/experimental/libzync-bench/retired-docs/CORE_HOOK.md` sketched where).

```sh
cargo build --release --manifest-path swiftsync-verify-ffi/Cargo.toml
cd swiftsync-verify-ffi && cc -O2 -Iinclude test.c target/release/libswiftsync_verify.a -lpthread -ldl -lm -o test && ./test
```

The return code is the verdict (engine/VERIFIER.md "Verdicts", 28.11.2026; the CLI's exit codes):
`SWIFTSYNC_VERIFY_CURRENT` 0, `_FAIL` 1, `_DEMO` 2 (also PROVEN FROM GENESIS TO h since 01.12.2026: `msg` says which),
`_BEHIND` 3, `_TIP_UNCHECKED` 4, `_NOT_ON_YOUR_CHAIN` 5 (there is no
`_OK` any more). A valid chain is CURRENT, BEHIND or NOT ON YOUR CHAIN by what `expect`, your tip source, says
(`<height>:<hash>@<tip height>` your block at the proof's height and your tip's height, `@<tip height>` a chain that
ends below it), and TIP UNCHECKED without one. A bare `<height>:<hash>` names a block of your chain, not your tip
height (29.11.2026): the proof's tip there is TIP UNCHECKED, never CURRENT (another block there: NOT ON YOUR CHAIN).
Facts are current only under CURRENT (0); under any other code they held at `out->height` only.
An `image_hex` that is not a published image (reproduce/engine-release.tsv) caps the code at DEMO (CURRENT, BEHIND and
TIP UNCHECKED become DEMO; FAIL and NOT ON YOUR CHAIN stay; `msg` says why) unless `network` has `SWIFTSYNC_IMG_OWN`
(0x80): you built that image yourself (decided 29.11.2026; engine/VERIFIER.md "Caller-named images"). `test_engine.c`
checks the bit (accepted, an unknown network with it refused).

`test.c` runs 19 cases through the C ABI: the vectors' engine proof of mainnet 1..200 under its image id and pinned
key (code 2: PROVEN FROM GENESIS TO 200 since 01.12.2026), the same proof as signet, against another image id, with no image id (the published image), with a key whose SHA-256 is not the
pin, with no key, five one-change copies (proof bit, journal bit, byte appended, cut, a proof length past the end), the
bundles (one code 2, a header that lies, version 1), refusals, `swiftsync_verify` without a key (the published image's
key, built in: code 2 by the published id and by NULL; another id with no key of its own: `FAIL` with the reason) and
`swiftsync_image_id` (the published ids, the mainnet one the fixture's image). `test_engine.c` checks a coin fact
on the same proof, and the tip source (`expect`) on that low-work chain: a tip on the source's chain leaves code 2, one that is not
(another block at 200, a chain ending at 199) and a malformed one are FAIL (the other verdicts need a chain past the
minimum work: swiftsync-verify's `tests/engine.rs`, `tip_verdicts_on_the_real_proof`). Engine proofs only since the cutover (27.11.2026); RISC Zero receipts are checked with v0.27.1's
library. `test.out` is the result at this commit. The
result struct
returns the proven height, tip hash (internal order), chainwork (LE) and UTXO count, so the caller can do step 7
(the tip is on its own chain).
