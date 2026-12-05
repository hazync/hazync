# Long fuzz campaign at 3f300611 (v1.0.0-beta.1): triage, 04.12.2026

Campaign: hazync-coord, 02.12.2026 02:42 UTC to 04.12.2026 04:03 UTC, CPUs 8-15 at nice 10, under
`/root/fuzz-3f300611/` (RUN.md, `out/{native,sigbatch,zapps}/`: results.tsv, logs, artifacts, FINDINGS). Triage: the
same box, `/root/fuzz-triage/` (nice 10-19, CPUs 8-13). Each artifact was replayed on the campaign's own 3f300611
binaries and on fuzz binaries built from main **bdfa3163** (v1.0.0-beta.2) into `/root/fuzz-triage/target`.

**Verdict: no soundness finding.** No forged input was accepted anywhere. There is 1 robustness bug in product code: a
per-call leak in `zapp_utreexo`, 240 B per call. Every other finding is a harness or tooling artifact: 16 native
timeouts, 10 exit-time leaks from the harnesses' own one-time images, and 2 harness oracle errors (common_identity,
already fixed in 1db6455f; deposit_bundle, still open). There were no sanitizer reports, no differential mismatches and
no signature-batch oracle disagreements. Two coverage gaps are left (see the last section). The utreexo_verify target
got 1 second of fuzzing, not 11 hours.

## Clean totals

| family | rounds | wall | work | result |
|---|---|---|---|---|
| sigbatch (shipped mode, 3 workers) | 32: 16 batch x 2 h, 16 msm x 1 h | 48.0 h | 1,493,144 batches (42,626,505 items); 360,900 msm iterations | 32/32 `RESULT: PASS`, 0 oracle disagreements (libsecp vs k256), 0 findings |
| native realvector | 1 | minutes | 5 blocks, 16,787 real mainnet inputs | 16,787 verified, 0 rejected; byte-flip control refused 73,806 of 83,816 flips (88%) |
| native differential.py (plain build) | 15 x 200,000 cases | about 1 h (207-293 s each) | 43,305,343 checks | 15/15 DIFFERENTIAL_OK, 0 mismatches |
| native memsafety (ASan + UBSan) | 16 x 3 h | 48 h | case count not printed (see below) | 0 sanitizer reports, 0 FINDING lines; only the 7 known fail-closed asserts |
| zAPP libFuzzer (ASan) | 13 full 11 h runs (39,601 s each) + 3 cut short | about 148.6 h | 18,121,657,095 executions | no crash or panic in product code; findings below |

Per zAPP target: full 11 h runs on assume_core_receipt, assume_side_inputs, assume_snapshot_check,
assume_snapshot_decode, common_identity (the re-run), deposit_tx, liveness_ask, liveness_fact, liveness_proof,
statement_check, statement_fields, statement_p2pk and utreexo_decode. Three runs were cut short:
deposit_bundle (5 h 26 min, stopped by its oracle), common_identity's first run (6 min, harness oracle) and
utreexo_verify (1 s, 3 executions, stopped by a leak in its seed corpus). Of the 13 full runs, 4 had rc=0. The other 9
reached the full time and then failed only on the exit-time leak check (rows 3-4 below).

## Findings

Replay commands use `B=<target dir>/x86_64-unknown-linux-gnu/release` and
`A=/root/fuzz-3f300611/out/zapps/artifacts`. The 3f300611 target dirs are `/root/fuzz-3f300611/repo/zapps/<zapp>/fuzz/target`.
The bdfa3163 target dir is `/root/fuzz-triage/target`.

| # | target | finding | class | still at bdfa3163? | proposed fix |
|---|---|---|---|---|---|
| 1 | native memsafety, rounds 1-16 | rc=124 in every round | (a) tooling: `timeout 3h` ended each round. A round is 10,484 seed transactions x 2,000 mutants, far more than 3 h. The logs hold only `INFO assert (fail-closed)` lines: the same 7 per round, the known ones (export 9 `HzCoinsView::AccessCoin` bounds; exports 18-21 `flags & P2SH` / `flags & WITNESS`; see engine/fuzz/native/RESULTS.md). No `FINDING` line, no ASan/UBSan text. `run_forked` flushes stdout before every fork, so a finding could not have been lost in a buffer. | the harness and engine/guest are unchanged | Harness: size the rounds to finish (for example `memsafety 50 <seed>`), or shuffle the seed order by the round seed and print the summary on SIGTERM. See coverage gap 1. |
| 2 | common_identity (first run) | panic `WRONG: --expect "200:<hash>\r...\r@200"`: expected CURRENT, got Malformed (fuzz/src/lib.rs:67) | (a) harness oracle: `names_block_200` trims, the parser does not (the stricter answer) | no: fixed by 1db6455f, which is on main. The artifact `crash-f664fc3d…` replays clean on the patched 3f300611 binary and on bdfa3163 (`$B/common_identity $A/common/common_identity/crash-f664fc3dc0e67f8e82e13ae001b47c0ab38c9b7e`) | done |
| 3 | common_identity (re-run), statement_p2pk, statement_check, statement_fields, liveness_fact, liveness_proof | rc=1 after the full 11 h: `AddressSanitizer: 96905 byte(s) leaked in 5 allocation(s)`, artifact `crash-da39a3…` (the EMPTY input) | (a) harness: the leak report comes at process exit. The harness's `OnceLock` closure (common/fuzz/src/lib.rs:22, statement/fuzz/src/lib.rs:32, liveness/fuzz/src/lib.rs:72) builds `with_method_id(..).with_engine_key_unchecked(VK)`. It keeps the derived state and drops the `&'static Image`, so both leaked Images become unreachable: 2 x 176 B, plus 64 B, 64 B and the 96,425 B key. This happens once. The size is the same after 1, 20 and 200 corpus inputs (`/root/fuzz-triage/growth.sh`), and libFuzzer's per-input leak check never fired in 11 h. | yes, identical (same sizes at bdfa3163) | Harness: keep the `&'static Image` in the `OnceLock`, or run with `-detect_leaks=0` at exit (keep the per-input check). |
| 4 | assume_core_receipt, assume_side_inputs, assume_snapshot_check | rc=1 after the full 11 h: `176 byte(s) leaked in 1 allocation(s)`, empty-input artifact | (a) harness: assume/fuzz/src/lib.rs:30 `image()` keeps the final Image in its `OnceLock` but leaks the intermediate `with_method_id` Image once. The size is constant for 1/20/200 inputs. | yes, identical | as row 3 |
| 5 | deposit_bundle | panic at fuzz/src/lib.rs:140: `WRONG-OK: ask 5: a bundle that is not a reference bundle gives a statement (FromGenesis(200))` | (a) harness oracle, **not a forgery**. The artifact is the genuine reference bundle `b0` (the core proof 1..200 alone, block 170's tx f4184f…) with one change: `"ask": 4` became `5`. Ask 5 has `allow_demo: true` and a bare `expect_tip: "4031:…"`, which is above the core tip. The product gives `FromGenesis(200)` (below the checkpoint, so DEMO class). `accepted` is false: assertion 133 held, and it requires CURRENT, BEHIND or TIP UNCHECKED for `accepted`. The statement is shown only because the caller asked with `allow_demo` (deposit/src/lib.rs:473, as documented on `DepositAsk::allow_demo`). Its content is the true statement of bundle b0. The oracle's table lists b0 as answering asks [0, 4] only, but any non-FAIL bundle gives a statement under `allow_demo`. | yes, reproduces at bdfa3163 (`$B/deposit_bundle $A/deposit/deposit_bundle/crash-1e312d24d47da1ca9ce74657ab027b9822189fc3`; the product change since then, deposit/src/lib.rs:459, only moves h, which is 200 here either way) | Harness: list b0 as answering ask 5. Or apply the reference-bundle check to `rep.accepted` only, and check a not-accepted statement against the reference statement of the same bundle. |
| 6 | utreexo_verify | `leak-f439cb8a…` found in the seed corpus after 3 executions: `240 byte(s) leaked in 2 allocation(s)` | **(b) product leak, per call.** `zapp_utreexo::core_image` (utreexo/src/lib.rs:49 at 3f300611, :64 at bdfa3163) calls `Image::with_method_id` on every `verify_utreexo*` call that names a core image. That leaks a 176 B Image plus a 64 B id string through `Box::leak` (swiftsync-verify/src/lib.rs:186). It grows linearly: 1 call gives 240 B in 2 objects, 10 calls give 2,400 B in 20 objects (`$B/utreexo_verify -detect_leaks=0 <10 copies of the artifact>`). With `own` set it adds 176 B more per call (`as_own_build`). `tip.rs:103` (`verify_utreexo_tip_on_own`) has the same pattern. It matters a little: the CLI is one call per process, but a WASM page (wasm/src/lib.rs:127/130) or a Rust embedder that loops grows without bound, about 240-416 B per verification. It has no effect on any verdict. | yes, identical | Product: resolve the core image through a cache, as `zapp_corecheck::image_for` does (bounded `HashMap`, `MAX_CACHED_IMAGES`), in `core_image` and before `as_own_build`. `zapp_hints` (hints/src/lib.rs:196/202, not fuzzed here) has the same per-call `with_method_id` / `as_own_build` and wants the same fix. |

Products that hold their caller-named images in a bounded per-process cache already avoid this: corecheck's
`image_for` / `with_key`, and the harnesses that keep the image in a `OnceLock`. `zync_serve` resolves its image once
at startup.

## Coverage gaps (not findings)

1. The native memsafety rounds never finished their seed list. No log reached `== random garbage ==`. Each round
   restarted at seed transaction 1 with a new mutation seed, so the 16 rounds stayed in the head of the 10,484
   transactions, and the garbage section never ran. The rounds did not print their case count. The fix is in row 1.
2. utreexo_verify got 1 second, not 11 h: libFuzzer stops on a leak in the initial corpus. Re-run it for 11 h with
   `-detect_leaks=0`, or after row 6's fix.
3. deposit_bundle ran 5 h 26 min of its 11 h. Re-run after row 5's harness fix.

## Files

Triage scripts on hazync-coord:

- `/root/fuzz-triage/sym.sh` symbolizes a log's last LSan report.
- `/root/fuzz-triage/growth.sh` and `growth_all.sh` measure leaked bytes after 1, 20 and 200 corpus inputs.
- Their outputs are `growth_3f300611.txt`, `growth_bdfa3163.txt` and `sym_rest.txt`.
- `/root/fuzz-triage/repo` is the bdfa3163 checkout, and `build.log` is its fuzz build log.
