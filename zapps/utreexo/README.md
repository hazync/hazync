# `zapps/utreexo`: proven Utreexo roots (assumeutreexo) for Floresta

The Utreexo roots zyncAPP's own module (design, soundness, measurements: `docs/libzync/UTREEXO_ZAPP.md`).

| part | where |
|---|---|
| the check library `zapp_utreexo` and the CLI `zapp-utreexo` | here (`src/`), using `swiftsync-verify` as a library |
| the WASM build | `wasm/` |
| engine (OpenVM) proofs: base 100 and a tip step 100 -> 150, on the engine chain's core proof of block 200 | `tests/data/engine/` (ids in `ids.txt`), `tests/engine.rs` |
| the guest | `prover/zyncapps/methods/utreexo` (with the other zAPP guests) |
| the derivation shared by guest and host | `libzync/src/utreexo_roots.rs` |
| the prover (`zyncapp utreexo-prove`) | `prover/zyncapps/host` |
| the reference (Floresta's own code) | `prover/zyncapps/utreexo-ref` |

```sh
cargo test --release --features tip         # the engine proofs: PROVEN FROM GENESIS (to 200, below minimum work), and refusals
bash test.sh                                # the CLI and WASM cases
V=tests/data/engine
cargo run --release --manifest-path cli/Cargo.toml -- verify $V/base100.hze \
  --expect 100:000000007bc154e0fa7ea32218a72fe2c1bb9f86cf8c9ebf9a715ed27fdb229a --floresta --allow-demo
```

The last line prints `ZAPP_UTREEXO_FROM_GENESIS` (exit 2) and the roots as Floresta's `AssumeUtreexoValue`: block 100's
roots on a core chain proved from genesis to block 200, below Core's minimum work and the checkpoint, so not yet
compared with your chain (`--allow-demo` prints the roots under that verdict too). The verdicts
(engine/VERIFIER.md "Verdicts", 28.11.2026; docs/libzync/UTREEXO_ZAPP.md §4): `ZAPP_UTREEXO_CURRENT` 0, `_BEHIND` 3 (the
core proof behind your tip; the roots for block H stand while block H stays in your chain), `_TIP_UNCHECKED` 4 (block H
or the core tip not compared: give `--expect`, `--expect-tip`, `--mempool` or `--bitcoin-cli`), `_NOT_ON_YOUR_CHAIN` 5,
`_FROM_GENESIS` 2 (PROVEN FROM GENESIS TO h: published images, from genesis, only short of the work or the
checkpoint), `_DEMO` 2 (an image you named, or an anchored start), `_FAIL` 1. The
published images (reproduce/engine-release.tsv, the Stage 4 freeze, 01.12.2026) are built in, keys and all: with no
`--image`, `--core-image` or `--base-image` the proof is checked against them (the fixture's proofs are of them). For
an image you rebuilt, give `--image`, `--vk` and `--vk-sha256` (and `--own-image` for the verdicts of a published one).
