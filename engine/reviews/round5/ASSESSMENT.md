# Round 5 (final round): assessment (29.11.2026)

Reads only 566a9cbe..78f2c33e plus the release and signing path. Four reports (r5_1 .. r5_4). r5_2 (readers and
verdicts) and r5_4 (release and signing) are here as given; r5_1 (guest and image changes) and r5_3 (host and prover)
discuss review round 4's withheld fix in detail and follow it once its dependency's disclosure is done (README.md).
Later work on these findings (29.11.2026): the decided R5-2 #1 / #4 (a43232e8), R5-2 #3 (7e4f6a93), R5-4 #2, #3, #4,
#11, #12 (release-harden, 39485537), #10 and the r41-forge refusal (a7dd3613), the recipe record shipped (ac276746);
engine/RELEASE_PLAN.md has each one's state.

## R5-1 (guest / image changes): no finding that lets a false statement be proved or fails an honest block

| # | finding | checked by me | decision |
|---|---|---|---|
| 1 | difftest RESULTS at f6db3200, before the assert_reduced edits | yes (RESULTS.md names f6db3200) | re-run at 78f2c33e (running on the laptop) |
| 2 | engine-ids.expected names 2e859503, not an ancestor | yes: NOT_ANCESTOR; guest-input paths identical to 78f2c33e but this file | FIXED b3ba4d0f (provenance note) |
| 3 | selftest-guest recursion.rs takes the folded commitment from the host | yes (engine/selftest-guest/src/recursion.rs verify_child); M1's self-test image only, not pinned, not a reader's | mark test-only in its doc comment (with the next batch) |
| 4 | CHILD_DAG_COMMIT rests on keygen | the keygen is reproduced byte for byte (reproduce_engine) | optional: engine-ids.sh compares it with a fresh keygen; for the freeze list |
| 5 | r41-forge bypasses the host's constant check | hzengine-release.sh builds with no feature but cuda; the guest still folds the constant | noted; optional release-script assertion |
| 6 | hdrtool.py stream-after uses asserts | guest re-checks (headers main.rs:111): a wasted run only | noted |

R5-1 #1 done: difftest re-run at b3ba4d0f: PASS (0 mismatches of 104,804; the three controls caught, same counts),
recorded in engine/guest/difftest/RESULTS.md (4cdb9905).

## R5-2 (readers and verdicts): no path to CURRENT after a failed / skipped check or an unpinned key

| # | finding | checked by me | decision |
|---|---|---|---|
| 1 | bare `--expect h:hash` means "your current tip" (unverifiable); liveness CLI / WASM, C ABI comment said "the network's block at the proof's height"; usage showed no @t | yes: VERIFIER.md had the grammar right, the four places did not; hints / utreexo docs already state the T = H promotion | docs + usage FIXED f1edc236; VERIFIER.md: a bare-form CURRENT rests on the caller's word. **For the user:** should the bare form give CURRENT at all (or only a lookup / h:hash@t), at least for zeroconf? |
| 2 | zeroconf --json printed under NOT_ON_YOUR_CHAIN | yes: its JSON carries the verdict field; utreexo withholds because Floresta takes it as roots with no verdict | noted, no change |
| 3 | statement WASM's max-age uses the page's tip_height, not the claim's | not yet read by me | for the freeze batch (a WASM change moves its pin) |
| 4 | facts keep ok: true under BEHIND | design | **for the user** (with #1) |
| 5-7 | follower json_exit 4; @t refused beside a lookup (fail-closed); C ABI 5 fills out | noted | doc only |

## R5-3 (host / prover): nothing lets a false proof verify or loses data

| # | finding | decision |
|---|---|---|
| 1 | Medium: the metered-execute cache on CUDA keeps the proving key on the card for a serve's life | FIXED 4cdb9905: cache only in CPU builds; the CUDA path is round 4's line again |
| 2 | ELF gate misses reallocf / cfree / malloc_usable_size | FIXED 4cdb9905 (none defined in a 25.11 engine guest, checked by nm) |
| 3 | assemble.sh exits silently if the last crate is skipped | FIXED 4cdb9905 (if/then) |
| 4 | unused-patches.txt not checked against the lock | freeze list |
| 5 | cache key not tied to the exe passed | moot on CUDA; CPU: one Engine, one dir per process: noted |
| 6 | follower grep \| head under pipefail | FIXED 4cdb9905 (grep -m1) |

## R5-4 (release and signing): nothing Critical; release.sh refuses at preflight

| # | finding | decision |
|---|---|---|
| 1 | CI gate requires libzync-rig, now a matrix: every release refused | FIXED fd0e8e48: name[n] = every shard; libzync-vectors[8] required too; tested + control |
| 2 | no CI rebuild of hzengine compared to a recorded hash; HZENGINE_DIR trusts its sidecars | freeze list |
| 3 | key pins not reproduced in CI; tsv not tied to engine-ids.expected | part FIXED 4cdb9905 (package-release ties each key tarball's id to engine-ids.expected); pin field + CI EXPORT_KEYS: freeze list |
| 4 | five of seven key files unchecked | part FIXED 4cdb9905 (guest.vmexe vs engine-ids.expected); a keygen re-check of agg.vk: freeze list |
| 5 | xver provenance bypass by key location | FIXED bbe5d0eb (+3 cases; the old script fails them) |
| 6 | re-sign check fails open | FIXED fd0e8e48 (deleting the manifest needs maintainer rights: noted) |
| 7 | kept aarch64 verifier untested | FIXED fd0e8e48 |
| 8 | installer refuses rc tags | FIXED fd0e8e48 |
| 9 | cargo test \| tee without pipefail | FIXED fd0e8e48 |
| 10 | gpu_code_archs not run on release CUDA builds | freeze list (needs a CUDA build to test the call) |
| 11 | Windows hzengine and the CLIs not pinned | freeze list |
| 12 | write token persisted in .git/config | part FIXED 4cdb9905 (persist-credentials: false); per-job permissions + --verify-only comparison: freeze list |
| 13 | engine-ids.sh uses the working tree's recipe | FIXED 4cdb9905; 8-image rebuild at 4cdb9905 queued on hazync-coord to confirm the ids |
| 14 | cargo volumes trusted as sources | FIXED 4cdb9905 (package-release builds on fresh volumes) |
