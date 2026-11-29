# Review round 5: the final round (29.11.2026)

Four fresh read-only reviewers read only what changed since round 4's commit (566a9cbe..78f2c33e), plus the settled
release and signing path, each given the code and a question, not earlier conclusions:

| report | scope | here |
|---|---|---|
| r5_1 | everything a guest proves (every image id): round 4's fixes, the extension outputs, the zeroconf floor | after the disclosure (below) |
| r5_2 | the readers and their verdicts, on every surface, and the followers that act on them | [r5_2_readers.md](r5_2_readers.md) |
| r5_3 | the prover side and host tools, the CI drivers | after the disclosure (below) |
| r5_4 | the release and signing path, reproducibility, the CI workflows | [r5_4_release.md](r5_4_release.md) |

Result: no report found a way to prove a false statement, to get CURRENT from a reader after a failed or skipped
check or an unpinned key, or to fail an honest block. Every finding is assessed in [ASSESSMENT.md](ASSESSMENT.md):
fixed (with its commit), on engine/RELEASE_PLAN.md's freeze list, or noted. Two findings became my decisions and are
done: a bare `--expect h:hash` never gives CURRENT, and a fact is `ok: true` only under CURRENT (engine/VERIFIER.md).

r5_1 and r5_3 read review round 4's fix of a finding in how a dependency's API is used (engine/reviews/round4/
WITHHELD.md). That pattern may affect other projects built on the same dependency, so those two reports, like round
4's own decision record and test, are published after the dependency has been told privately and has had time to act.
