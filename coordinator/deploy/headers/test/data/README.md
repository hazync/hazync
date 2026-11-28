# Fixtures of test_follow.sh --fixtures (28.11.2026)

Two real engine proofs of the header-chain image 25b32ac5... (keys-hdr29; `image.json` is that key dir's, the image of
`zapps/headers/tests/data/engine975278`), made by `test_follow.sh` with the real prover (`SAVE_RUNS=data`) on a laptop
CPU (16 threads, other jobs running beside it): each run starts from the end state of that directory's proof of
0..975,278 (`hdrtool.py stream-after`).

| file | headers | input SHA-256 (runs.tsv) | proved and verified in |
|---|---|---|---|
| run_975279_975300.hze | 975,279..975,300 (22) | e4cf81e7... | 237 s |
| run_975279_975315.hze | 975,279..975,315 (37) | 0d045c72... | 297 s |

The stub engine answers `pack` with the proof of exactly the input the follower wrote (by its SHA-256), so a follower
that wrote another input gets no proof. The headers are `../headers_975278_975315.txt` (mainnet, from a node).
When the header-chain image's id moves, re-make these with the new keys and the new base.
