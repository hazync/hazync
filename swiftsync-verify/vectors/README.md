# Test vectors for the libzync chain-proof verifier

Engine (OpenVM) proofs only since the cutover (27.11.2026, engine/CUTOVER.md). The RISC Zero receipts that were here
(the 8888d59c proof of mainnet 1..200 and its malformed copies, the round-4 design-B receipts, a FakeReceipt) went with
the RISC Zero front; v0.27.1's verifier and its vectors check them.

`mainnet_1_200_engine.hze` is the engine chain's real proof of mainnet blocks 1..200 (`../tests/data/engine200`), with
its image id (`.image_id`) and verifying key (`.vk`). That image is the published core mainnet image (reproduce/engine-release.tsv,
released in v1.0.0-beta.1 on 02.12.2026), so a verifier with the published records built in can check it with no image
or key given; the cases still give both, with the key's pin, so a second implementation needs no built-in records. A
correct verifier says PROVEN FROM GENESIS TO 200 (exit 2, as DEMO): valid from genesis, below Core's minimum chainwork
and the checkpoint.
`make_vectors.py <verifier>` writes every other file here from it: one-change copies (a proof bit, a journal bit, a byte
appended, the file cut, a proof length past the end, a key bit), a version-2 bundle written by the verifier's own
`bundle` command, that bundle with its stop height changed, and the bundle marked version 1. `signet2600.hints` is kept
only as the argument the CLI must refuse.

`manifest.json` lists 18 cases: verifier arguments (in `swiftsync-verify` syntax), the exit code a correct verifier must
give (2 PROVEN FROM GENESIS or DEMO, 1 FAIL: no case here reaches the minimum work, so none gives 0, 3, 4 or 5), and
what each one breaks. `cli_only` cases test the CLI's own argument handling (a
hints-file or `-` argument is refused, not ignored); the C and WASM harnesses skip them. It also lists reference values
a second implementation should reproduce: genesis `anchor_id`s per network, the empty coinbase-SMT root, and the coin
forest at mainnet height 200.

```sh
python3 run_vectors.py ../target/release/swiftsync-verify     # or any verifier taking the same arguments
```

`run_vectors.out` is the result for `swiftsync-verify` at this commit: 16/16.
