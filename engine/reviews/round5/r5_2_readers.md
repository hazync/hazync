# R5-2: readers and their verdicts (566a9cbe..78f2c33e)

Reviewer: fresh read-only agent, 29.11.2026. Tree: /home/defenwycke/dev/hz-r5 at 78f2c33e (not modified).

## Summary

I read the whole reader diff (swiftsync-verify lib + CLI + zync-serve, its FFI and WASM, zapps/common, corecheck, and the
library, CLI, C ABI and WASM of assume, deposit, headers, hints, liveness, statement, utreexo (base and tip), zeroconf)
and the two followers (hazync-utreexo-follow, hazync-headers-follow). engine/verify-core and engine/journal have no
changes in this range. I found **no path where a failed, skipped or malformed check, a failed or disagreeing source, or
an unpinned key gives CURRENT / exit 0 / code 0**. Every reader computes its other checks' FAIL before it adds the tip
line, then calls the one `Verdict::judge`; failed source lines force FAIL in every CLI; a malformed TipClaim is FAIL
everywhere; DEMO plus NOT ON YOUR CHAIN is FAIL; only `Verdict::Current` maps to 0. The C headers drop the `*_OK`
macros, so old C callers fail to compile instead of silently misreading. The followers publish only on CURRENT/BEHIND
(utreexo, or DEMO with ALLOW_DEMO=1) and CURRENT (headers). The one real weakness is semantic, not a code path: the bare
`h:hash` form means "your CURRENT tip", and nothing can check that. Several docs and CLIs still tell users to pass
`h:hash` as "the block at the proof's height" (or "block H"). A caller who does that, with a node that is ahead, gets
CURRENT/exit 0 on a stale proof. That matters most for zeroconf and liveness, where BEHIND means spends are not covered
(finding 1). The other findings are Low/Info consistency issues. All unit and integration tests I ran passed (see
"checked and sound").

## Findings

### 1. `h:hash` (TipClaim::Tip) gives CURRENT for a stale proof when the caller follows the old or "block H" docs. Medium, high confidence

- `swiftsync-verify/src/lib.rs:550`: `TipClaim::Tip { h == height, hash == shown }` is `Current`. That is the only
  possible reading of an unverifiable claim. The claim's meaning changed in this diff, though, and the syntax did not.
  Before 28.11, `--expect h:hash` meant "the network's block at the proof's height". Since 28.11 it means "my current
  tip is h".
- Docs and comments in the new tree still state the old meaning:
  - `zapps/liveness/cli/src/main.rs:11`: "`--expect` (the network's block at the proof's height)".
  - `zapps/liveness/wasm/src/lib.rs:14`: "`expect` is the network's block at the proof's height".
  - `swiftsync-verify-ffi/src/lib.rs:124` (comment).
  - The deposit, headers and zeroconf CLIs still print the usage `--expect <height>:<hash>`
    (`zapps/common/src/lib.rs:59` IDENTITY_USAGE) with no `@<tip>` hint.
- hints and utreexo: `zapps/hints/src/lib.rs:202,222` and `zapps/utreexo/src/lib.rs:264,284`. When T = H and there is
  no `--expect-tip`, the placement string `--expect H:hash` becomes the tip claim. The CLI docs
  (`zapps/hints/cli/src/main.rs:37`, `zapps/utreexo/cli/src/main.rs:14`) tell the user to take that string from
  "YOUR node's header chain" (`getblockhash H`).
- `--expect` means two things at once. Beside a lookup it is a pin of the block at the proof's height
  (`zapps/common/src/lib.rs:308`, `swiftsync-verify/src/main.rs:249`: "give --expect <proof height>:<hash>"). Alone it
  is a claim about the current tip.
- Scenario:
  - A merchant runs `zapp-zeroconf --expect 970000:<getblockhash 970000>` on a proof whose tip is 970,000, while the
    node is at 970,006. The verdict is `ZAPP_ZEROCONF_CURRENT`, exit 0: "T is valid for your next block". The truth is
    BEHIND 6, and a spend in those 6 blocks is not covered.
  - The same happens with liveness "unspent" and statement balances.
  - The headers unit test `every_verdict_on_the_real_proof` (`4031:TIP` gives Current) and `tip_tests::every_status`
    show the library behaviour. The follower `hazync-utreexo-follow:214` itself passes `--expect-tip "$t:$tx"`: the
    node's hash at the core tip T, below the node's tip. So its verdict is always CURRENT where the truth is BEHIND.
    That is harmless there, but it shows how natural the misuse is.
- Fix:
  - Update the leftover docs and IDENTITY_USAGE to `[--expect <your tip height>:<hash>[@<tip height>]]`.
  - In the hints/utreexo CLIs, do not promote `--expect H:hash` to the tip claim when T = H, or say in the CURRENT line
    that it rests on "your tip is H".
  - For zeroconf (and liveness/deposit if you want), consider requiring a lookup source or the `@t` form before
    CURRENT, or print "CURRENT (on your word that block h is your tip)" when the only source is a bare `--expect`.
  - Make the followers pass `T:hash@<node tip>` so their logs and `verdict_here` are true.

### 2. The zeroconf CLI emits its JSON under every verdict but FAIL, with uppercase tokens. Low, high confidence

- `zapps/zeroconf/cli/src/main.rs:109-115`: `--json` prints the statement JSON for any `(v, Some(z))`, which includes
  NOT_ON_YOUR_CHAIN, TIP_UNCHECKED and BEHIND, with `"verdict": v.token()` ("CURRENT", "NOT_ON_YOUR_CHAIN").
- The utreexo CLI withholds machine output on NOT ON YOUR CHAIN, and on TIP UNCHECKED/DEMO without `--allow-demo`
  (`zapps/utreexo/cli/src/main.rs:180`). The WASM modules use lowercase `json()` ("current", "not-on-your-chain").
  Before this diff zeroconf printed "OK"/"DEMO", and DEMO already leaked a statement, so this is not a new class of leak.
- Scenario: a script that parses the zeroconf JSON for `fee`/`txid` and ignores the exit code acts on a tx valid only
  on a fork tip.
- Fix:
  - Withhold the JSON under NOT_ON_YOUR_CHAIN, and under TIP_UNCHECKED without an explicit flag, as utreexo does.
  - Use `v.json()` so CLI and WASM name verdicts the same way.

### 3. The statement WASM's max age is not tied to the `expect` tip. Low, high confidence

- `zapps/statement/wasm/src/lib.rs:101-105`: the age check uses the page's separate `tip_height` field. The verdict's
  BEHIND n comes from `expect`'s `@t`. The CLI doc says `--max-age` "bounds the n of a BEHIND n verdict".
- Scenario: in the WASM, `expect` "200:<hash>@500", `tip_height` 205, max age 10 gives `age_checked: true` and
  verdict "behind" with `behind: 300`, and `statement.ok` is true.
- In the CLI, `tip_height()` asks the lookups a second time (`zapps/common/src/lib.rs` `tip_height`). Two reads can
  straddle a new block, so the age and the BEHIND n can disagree by a block. The CLI fails closed when the sources
  disagree.
- Fix: in the WASM, refuse a `tip_height` that disagrees with an `InChain`/`Ends` claim's tip (or take the claim's tip
  when there is one). In the CLI, take the age from the same lookup as the claim.

### 4. Facts and statements are `ok: true` under BEHIND, and the staleness is only in the text. Low, medium confidence (design)

- `swiftsync-verify-wasm/src/lib.rs:272` and `zapps/liveness/wasm/src/lib.rs:99` mark each fact `ok: true` under
  "behind", with an "as of block h" prefix. The same holds for `statement.ok` (`zapps/statement/wasm/src/lib.rs`,
  `matches!(Current | Behind)`) and the hints/utreexo `--json` output (printed on BEHIND without `--allow-demo`).
- For tip-dependent facts (unspent coin, balance, zeroconf validity) BEHIND means "may no longer hold". A page that
  gates on the per-fact `ok` alone treats a stale "unspent" as proven now. The top-level verdict is right ("behind",
  exit 3), so this is a consumer trap, not a wrong verdict.
- Fix: keep `ok` true only for facts BEHIND cannot invalidate ("spent", inclusion), or add a per-fact `current: bool`.
  Say plainly in the JS glue comments that `ok` under "behind" is "as of".

### 5. Follower nits. Info, high confidence

- `coordinator/deploy/utreexo/hazync-utreexo-follow:196`: `json_exit` accepts exit 4 (TIP UNCHECKED) as well as 2 and
  3. This is used only for the data-reading `--json --allow-demo` calls. The publish gate is the positive verdict-line
  grep (`^ZAPP_UTREEXO_(OK|CURRENT|BEHIND): <net> ... after block $h $x `, line ~218, with exit status ignored). In
  `publish_latest` the JSON call runs only after that gate passed, so it is not exploitable. Exit 5 and exit 1 are
  correctly refused. A reorg between the gate and the JSON call gives exit 5 and then `die`.
- `hazync-headers-follow`: `verify_ok` needs exit 0 and the `^SWIFTSYNC_VERIFY_(OK|CURRENT): header chain from genesis
  to $h $x ` line. That is correct: a run is published only on CURRENT. `--set-base` passes `--expect H:X` for a base
  below the node's tip, so it reads CURRENT "on the follower's word" (finding 1's pattern, harmless here).
- Both followers still accept the old `*_OK` token from a pre-28.11 reader binary. That is fine, because the old
  readers gated OK on the tip check. Drop it once no old binary can be deployed.

### 6. Fail-closed but unexpected: the `@t` forms are refused beside lookups. Info, high confidence

- `place_and_judge` documents `--expect H:hash@t` as a valid placement (`zapps/hints/src/lib.rs` and
  `zapps/utreexo/src/lib.rs` doc comments). With `--mempool`/`--bitcoin-cli`, though, the CLIs route `--expect` through
  `Identity::resolve` (`zapps/common/src/lib.rs:125`, `parse_expect`) and `--expect-tip` through `tip_claim`'s
  agreement check (`:308`, `parse_expect`). Both refuse the `@t` form, which is FAIL.
- Fix: accept the `@t` form there too (compare its height and hash), or document "plain h:hash only beside a lookup".

### 7. NOT ON YOUR CHAIN now fills `out` in the C ABI, and a wrong hash is exit 5 where it was exit 1. Info, high confidence

- Before this diff, a mismatched `expect` was FAIL (1) and left `out` unfilled. Now it is 5 and `out` is filled
  (`swiftsync-verify-ffi/src/lib.rs` verify_inner; hints FFI; the assume FFI `aout`). Headers say so.
- A C integrator who wrote `if (rc != SWIFTSYNC_VERIFY_FAIL) use(out)` (the old DEMO-tolerant pattern) now consumes
  a fork tip's state, where the same mistake previously failed closed for a wrong expect. Removing the `_OK` macro
  forces a recompile, which makes callers look at the new codes. That mitigates this.
- Fix: none needed in code; one sentence in each header's return-code comment ("5 is a failure for anything that
  depends on the tip").

## Checked and sound

- **Verdict core** (`swiftsync-verify/src/lib.rs`):
  - `Verdict::judge` orders failed > malformed > (demo and not-on-chain gives FAIL) > demo > tip status.
  - `exit_code`: only Current is 0.
  - `judge_report_tip` computes `failed` before it pushes the tip line, and a report with no state is FAIL.
  - `verify()` itself now returns TipUnchecked, never Current (`:840`). `Bundle::make` still refuses Fail and anchored
    or non-low-work Demo.
- **TipClaim::parse**:
  - Overflow (`u32` parse after `canonical_decimal`) and leading zeros or a sign are refused.
  - `h:hash@t` with t < h is refused, as are a double `@`, an empty `@`, non-hex and a wrong length.
  - An uppercase hash is lowercased and the claim is trimmed. Unicode case changes fail the ASCII hex check.
- **judge_tip, every branch**:
  - A tip above the proof's tip is TIP UNCHECKED. A tip below it is NOT ON YOUR CHAIN.
  - `InChain` at another height is Malformed. `@t` with t >= height is Malformed. `@t` with t < height is NOT ON YOUR
    CHAIN.
  - No subtraction can underflow.
- **merge_lookups**: disagreeing hashes, mixed has/has-not, "tip >= height but no block", and empty input are all
  `Err`, which is a false line and FAIL. The tip is the max seen.
- **Core CLI** (`main.rs`):
  - A failed node or explorer lookup, a chainwork mismatch at the proven block, a merge error, and `--expect`
    disagreeing with a lookup all push a false line, so FAIL.
  - The node and explorer hashes are validated. The node's stderr is now `{:?}`-escaped (a forged verdict line is
    prevented).
- **Facts**: core CLI, FFI and WASM `verify_facts` (with or without facts) judge the tip whenever `expect` is given.
  Without one the verdict is TIP UNCHECKED (exit 4), where it was DEMO 2: not 0.
- **corecheck**:
  - `verify_core` / `zapp_failed` exclude exactly one false line, and only when the verdict is NOT ON YOUR CHAIN.
  - Under DEMO plus not-on-chain the verdict is FAIL, so `zapp_failed` is true.
  - `test_image_line` is a passing line.
- **Per zAPP**, each library, CLI, C ABI and WASM recomputes with `Verdict::judge` after its own checks:
  - **assume**: CLI, FFI, WASM.
  - **deposit**: lib; `accepted` only on Current/Behind, or TipUnchecked with `require_identity` off (exit 4). The CLI
    forces FAIL on a false source line and clears the statement.
  - **headers**: lib/CLI/WASM; `included` only on Current/Behind in the WASM, and cleared on FAIL.
  - **hints**: lib/CLI/FFI/WASM.
  - **liveness**: lib/CLI/FFI/WASM.
  - **statement**: CLI/WASM via `statement_verdict`; an unchallenged statement is DEMO.
  - **utreexo**: base and tip, lib/CLI/WASM.
  - **zeroconf**: lib/CLI/WASM.
- **`place_and_judge`'s T = H substitution** (judging `expect_at` against `tip_hash`, not `block_hash`) is sound: the
  guests assert `block_hash == tip_hash` when H = T:
  - `prover/zyncapps/methods/utreexo/src/main.rs:221-222`;
  - `prover/zyncapps/methods/hints/src/main.rs:175-176`;
  - utreexo-tip: the link of `T - H = 0` headers ends at `last == j.tip_hash`.
- **place_and_judge, other cases**:
  - H placed and T not on the chain gives NOT ON YOUR CHAIN.
  - H wrong gives NOT ON YOUR CHAIN, even if T is current.
  - T placed and H unplaced gives TIP UNCHECKED.
  - A placement at another height gives FAIL.
- **Pinned key**: no reader path in the diff weakens the pin. `zync-serve --proof` uses `read_pinned_key` and
  `with_pinned_engine_key`, and refuses a FAIL report or a history or trie of another chain. The followers check that
  the key file SHA-256 equals the pin, and that each key dir's `image.json` hashes to its image id.
- **Regressions vs 566a9cbe**:
  - The removed `tip_checked` / `identity_checked` / `gated()` gates are subsumed by TIP UNCHECKED: a valid chain with
    no source can no longer reach exit 0.
  - Old mismatches are not lost. A wrong `--expect` is now 5 (or 4 when above the tip), never 0.
  - The old "--expect at another height: FAIL" became "above: TIP UNCHECKED, below: NOT ON YOUR CHAIN". That is a
    change of category, still non-zero.
  - Old CLI parse panics (`fail("--expect: bad height")`) became library FAIL lines.
- **Tests run on the laptop** (`cargo test -j2 --offline`, scratch target dir):
  - swiftsync-verify `--lib`: 26 passed, including tip_tests.
  - zapps common, corecheck, headers, hints, utreexo, zeroconf: all passed.
  - statement (21 + 1), liveness (1 + 13 + 5, 1 ignored), assume (14 + 1 + 18), deposit (19 + 2): all passed. Zero
    failures across all ten zapp crates.
- **Time**: `--now` handling is unchanged in this range. There is no time in the TipClaim grammar, so there is no
  time-skew path in tip judging. `max_time` time-too-new checks are unchanged.

## Not covered

- I did not run the CLIs end to end against real proofs, live nodes or explorers, the WASM builds (node .mjs tests), the
  C tests, or the follower shell tests (they need stub binaries and block fixtures). I read the followers only.
- I did not run the fuzz crates or the regtest-test feature paths, or utreexo's `tip` feature tests beyond the default
  `cargo test`.
- I did not cover guest-side soundness beyond the H = T hash binding quoted above, `coordinator/deploy/headers-api`,
  release scripts (`release_gpu_gate.py` read only for verdict tokens), or the docs outside the scoped crates
  (engine/VERIFIER.md).
