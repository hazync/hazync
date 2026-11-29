# hazync-utreexo-follow on the engine: the full test with REAL step proofs (29.11.2026)

ROADMAP 3.4's last laptop gap. `test_follow.sh` with the real tip key file (not `--execute`): every step is a real
`hzengine prove` with two children (the previous proof, then the core proof of mainnet 1..200), `hzengine pack`, the
real `zapp-utreexo verify` under the pinned tip key, then the follower's statement check and the commit of the
`.pending` forest cache. On a laptop with 8 GB the first step was killed at a 6G and at a 7G cap (28.11.2026).

**Result: UTREEXO_FOLLOW_TESTS_OK, 22 of 22 checks, 1,830 s in all.**

## Setup

- Box: hazync-coord (62 GB RAM, 16 cores), run pinned to 4 cores (`taskset -c 12-15`, `nice 10`), beside the box's
  other jobs (1-minute load 9.99 at the start, up to 17.91 during the run, from those jobs).
- Source: a `git archive` of 17bcf83b.
- `zyncapp` (`prover`, `-p zyncapp-host`) and `zapp-utreexo` built there at 17bcf83b (`CARGO_BUILD_JOBS=4`).
- `hzengine`: the reproducible CPU release build (`reproduce/hzengine-release.sh`) of 1ff17489, sha256 3b4f43db...;
  engine/host, engine/verify-core and engine/journal are identical between 1ff17489 and 17bcf83b (`git diff` empty).
- Key dirs: the records' images, copies of the build box's key dirs: tip `keys-z-utreexo-tip` 6ecf6f43..., base
  `keys-z-utreexo` 340f6675..., core `keys-ch` c7fe0eb8... (ids.txt, `swiftsync-verify/tests/data/engine200/image_id`).
  Not a local build: the laptop's `--execute` run used a local build of the tip guest (98708195...) because it had no
  tip key dir; here the records' tip image itself is used, and `hzengine key` on its key dir gives the recorded pin
  788f9ef4... (= `zapps/utreexo/tests/data/engine/step150.vk`, the tip key file given to the test).
- One change to the test for the run, not committed: the work dir kept instead of removed at exit (for the logs). Each
  `hzengine` call ran through a wrapper recording its wall time and peak RSS (`getrusage`, the process's maxrss).

The image ids are pre-round-4 (the records as of 17bcf83b). They move when the round-4 rebuild's ids reach these
records; this run tests the follower's mechanism, not the ids to be published.

## The steps (real proofs, CPU, 4 cores)

| step | children | `hzengine prove` wall | peak RSS | CPU (user + sys) | follower's line |
|---|---|---|---|---|---|
| 100 -> 150 (from the base) | base100.hze (base image), core 1..200 | 691.7 s | 45,177,112 KiB (43.1 GiB) | 2,274 + 119 s | proved and verified 101..150 in 698 s (DEMO); the statement is the replay's: the cache at 150 committed |
| 150 -> 170 (a step on a step) | the 150 step (tip image), core | 549.1 s | 24,621,548 KiB (23.5 GiB) | 1,962 + 52 s | proved and verified 151..170 in 550 s (DEMO); the statement is the replay's: the cache at 170 committed |
| 150 -> 165 (after the reorg at 170) | the kept 150 step, core | 562.5 s | 13,491,412 KiB (12.9 GiB) | 1,856 + 43 s | proved and verified 151..165 in 563 s (DEMO); the statement is the replay's: the cache at 165 committed |

`hzengine pack`: 0.2 s, ~14 MB each. Each step proof file: 274,443 bytes. Correction (29.11.2026): the three steps are
NOT of similar size: 50, 20 and 15 blocks. A step's execution cost grows with its blocks (about 4M per early block plus
a fixed part; tip-source runs: 238M for 50 blocks, 112-152M for 20-30), and on CPU, with no segment cap, the step runs
as one segment whose size follows that cost: hence 43.1 / 23.5 / 12.9 GiB. Measured against the cap in
engine/results/cpu_segment_cap (45.1 GiB at no cap, 12.8 GiB at 4 GiB, 7.6 GiB at 2 GiB for the same 50-block step).

## Checks

- Base install: a wrong hash refused, a file that is not HZE1 refused, the base installs.
- First step 100 -> 150 publishes: `latest.json` height 150, mode tip, steps 1, format HZE1, the tip image and its
  key's pin, the published key files are the pinned keys; a reader's own call (`zapp-utreexo verify` under the pinned
  key, the node's hash at 150) exits 2 (DEMO: the core chain is below the minimum work); `latest.hze` = `utreexo-150.hze`.
- **Check-then-commit on a real proof:** the follower compared the verified proof's statement with zyncapp's replay
  (`expect` line) and only then committed the cache: one `the cache at 150 committed` line, `forest-150-*.bin` in
  place, no `.pending` file left in `work/`. Likewise at 170 and at 165.
- No new height: exit 0, nothing proved.
- Step on a step 150 -> 170: published, steps 2; it started from the saved forest of 150 (`UTREEXO_TIP_CACHE hit at
  150`, no replay); a reader's own call: DEMO. The reader's checks on it, all `[ ok ]`: the proof verifies against the
  tip image 6ecf6f43... under the pinned key 788f9ef4..., every step is the tip image, the chain starts from a walk of
  the base image 340f6675..., 2 steps from the base at 100 (the last from 150 to 170), 4 roots for 172 leaves, both
  steps rest on the core image c7fe0eb8..., block 170 = the node's 00000000d1145790..., the core tip 200 TIP UNCHECKED
  (no source given to the reader for it).
- A step that does not verify (a "prover" packing the base as the step): `ERROR: the new step does not verify to the
  node's block 180`, exit 1, the published folder unchanged.
- Reorg below the published height (the node's block 170 replaced): `REORG: the proven block 170 ... is no longer the
  node's`, `fell back to the kept proof of block 150` (orphaned state moved aside), stepped 150 -> 165 on the node's
  branch from the KEPT forest of 150; `latest.json` height 165, steps 2, leaves 165, 4 roots.
- Reorg below the base (the node's block 100 replaced): `ERROR: the base block 100 ... is no longer on the node's
  chain: install a new base`, exit 1.

No CI, no pods. The work dir on hazync-coord (/root/s34b) was removed after the run.
