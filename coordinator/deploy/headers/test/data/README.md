# Fixtures of test_follow.sh --fixtures (01.12.2026)

Two real engine proofs of the freeze header-chain image 77d89201... (the S1 container build of 08f9e2fe; `image.json` is
its key dir's, the image of `zapps/headers/tests/data/engine975278`), made by `test_follow.sh` with the real prover
(`SAVE_RUNS`) on hazync-coord's CPU (8 cores, HEADERS_FOLLOW_TESTS_OK; the 28.11.2026 runs were of image 25b32ac5...): each run starts from the end state of that directory's proof of
0..975,278 (`hdrtool.py stream-after`).

| file | headers | input SHA-256 (runs.tsv) | proved and verified in |
|---|---|---|---|
| run_975279_975300.hze | 975,279..975,300 (22) | e4cf81e7... | 242 s |
| run_975279_975315.hze | 975,279..975,315 (37) | 0d045c72... | 157 s |

The stub engine answers `pack` with the proof of exactly the input the follower wrote (by its SHA-256), so a follower
that wrote another input gets no proof. The headers are `../headers_975278_975315.txt` (mainnet, from a node).
When the header-chain image's id moves, re-make these with the new keys and the new base.
