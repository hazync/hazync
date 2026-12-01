# Verifying engine proofs: swiftsync-verify on OpenVM (roadmap 2.4, design, 26.11.2026)

Goal: the released verifiers (swiftsync-verify's CLI, its C ABI, its WASM, and corecheck) accept a proof of the
engine chain with the same checks and the same verdicts they give a RISC Zero receipt today (the verdict set itself
changed on 28.11.2026: "Verdicts" below).

**Decided (user, 26.11.2026): the new chain is OpenVM only, re-proved from genesis; no RISC Zero proofs in it.** So the
new verifier checks ENGINE proofs only. The frozen RISC Zero chain stays checkable with the verifier versions already
released (roadmap 6.4); the new release does not carry RISC Zero's verifier.

## Verdicts (decided 28.11.2026)

A proof alone cannot know it is stale: it shows a valid chain to its own tip, and nothing about the blocks after it.
Whether that tip is the network's CURRENT tip is a question for a tip source the reader trusts, and every reader already
takes one (`--expect`, `--bitcoin-cli`, `--mempool` / `--mempool-url`, the headers zAPP). Until 28.11.2026 the verdict
"OK" hid what that source said (or that none was given). It is replaced by verdicts that state the tip's freshness,
the same in every reader: swiftsync-verify's CLI, its C ABI and WASM module, `zapps/corecheck`, and every zAPP (assume,
deposit, headers, hints, liveness, statement, utreexo, zeroconf). One type implements it: `swiftsync_verify::Verdict`,
`TipClaim`, `judge_tip` (`zapps/common` asks the lookup sources; `zapps/corecheck` judges a core report).

| verdict | exit / C code | line token | WASM `verdict` | meaning |
|---|---|---|---|---|
| CURRENT | 0 | `_CURRENT` | `current` | valid from genesis, past the checkpoint and the minimum work, and its tip IS the source's current tip (a source that states its tip height: `h:hash@h`, a node, an explorer; never a bare `h:hash`) |
| FAIL | 1 | `_FAIL` | `fail` | a check failed, bad input, a source that failed, or two sources that disagree (unchanged) |
| PROVEN FROM GENESIS TO h | 2 | `_FROM_GENESIS` | `from-genesis` (+ `proven_to`: h) | (decided 01.12.2026) a valid chain from genesis to block h under a PUBLISHED image (or one you built, `--own-image`), every check passed, that has not yet reached Core's minimum chainwork and the image's checkpoint (block 970,000 mainnet, 325,000 signet): what the public re-prove from genesis reads as until it passes them. Its tip is not compared with your chain; a tip NOT on your chain is FAIL, as under DEMO |
| DEMO | 2 | `_DEMO` | `demo` | a valid chain from a supplied anchor, or under an image you named that is not a published one, or below the minimum work for a reason of a reader's own as well (a hints file whose format was not compared, an unpinned built-in zAPP image, an unchallenged statement) |
| BEHIND n | 3 | `_BEHIND` | `behind` (+ `behind`: n) | valid and past the checkpoint, and its tip is in the source's chain, n blocks below the source's tip: a stale proof, which still proves the chain to its own tip |
| TIP UNCHECKED | 4 | `_TIP_UNCHECKED` | `tip-unchecked` | valid and past the checkpoint, but no source placed its tip at the source's tip (none given, or a bare `h:hash`, which names a block but not the source's tip height); the line says how to check it. What "OK" was without a source |
| NOT ON YOUR CHAIN | 5 | `_NOT_ON_YOUR_CHAIN` | `not-on-your-chain` | valid blocks, but the proof's tip is not in the source's chain (a fork, privately mined blocks, or a source still syncing below it): a failure for anything that depends on the tip |

PROVEN FROM GENESIS replaced DEMO on 01.12.2026 for its one honest case, so a reader of the public re-prove sees how far
the chain is proven rather than a bare DEMO. It exits 2 like DEMO, so a script that branched on the exit code is
unchanged; one that matched the `_DEMO` token must accept `_FROM_GENESIS` (coordinator/check-spine.py does).
`swiftsync_verify::Verdict::or_genesis` makes it, applied after the caller-image cap, so a cap's DEMO stays DEMO.

Only CURRENT exits 0. A script that took exit 0 as "valid" now gets 4 for a valid chain checked against no source:
give it a source, or accept 3 and 4 as it needs. Under DEMO the tip is still reported (on the DEMO line), and a tip not on
the source's chain is FAIL, as any failed identity check was before. The C ABI's `SWIFTSYNC_VERIFY_OK` is gone
(`swiftsync_verify.h`: `_CURRENT` 0 .. `_NOT_ON_YOUR_CHAIN` 5); the WASM modules' `"ok"` is gone.

**What a zAPP's BEHIND means** (each reader says it in its reason): zeroconf, T's inputs are unspent as of the proof's
tip: spends in the n blocks since are not covered; liveness, "unspent" is as of the proof's tip ("spent" stays true);
statement, the balances are as of block h, n blocks ago; deposit, the deposit's block is in your chain and n blocks
deeper than the proof shows; headers, hints, utreexo, assume: the statement is about the proof's chain to its tip, which
is in yours.

**The tip source grammar** (every reader's `expect` / `expect_tip` string, the C ABI's `expect`, the WASM frames';
the bare form's meaning decided 29.11.2026: be exact):

- `<h>:<hash>@<t>`: the source's block at h is `hash`, and its tip is block t >= h (what a node or explorer lookup
  gives, or `--expect` with your tip height). The proof's tip there: CURRENT (t = h) or BEHIND t - h; another block
  there: NOT ON YOUR CHAIN; h another height than the proof's tip: FAIL (a lookup must be about the proof's height).
  The ONLY form that states the source's tip height, so the only one that gives CURRENT or BEHIND.
- `<h>:<hash>` (bare): block h of the source's chain is `hash`. It names a block, NOT the source's tip height, so it
  never gives CURRENT. The proof's tip there: TIP UNCHECKED, its line "block h is on your chain; how far your tip is
  past it is not known: pass h:hash@<your tip height>, or --bitcoin-cli / --mempool"; another block at h: NOT ON YOUR
  CHAIN; h another height than the proof's tip (above or below): TIP UNCHECKED (a block at another height cannot say
  whether the proof's tip is in the chain). Before 29.11.2026 it read "my current tip is h" and gave CURRENT, which
  the reader could not check (review round 5), and a bare h below the proof's tip was NOT ON YOUR CHAIN.
- `@<t>`: the source's chain ends at block t, below the proof's tip: NOT ON YOUR CHAIN.

Anything else is FAIL. Heights are canonical decimal, hashes 64 hex digits (display order, as `getblockhash` prints).

**How each source answers "is the proof's tip in your chain at height h?"**

- `--bitcoin-cli`: `getblockcount` (t), then, when t >= h, `getblockhash h` (and `getblockheader` for the chainwork,
  compared only when the block is the proof's tip: another block's chainwork says nothing about it).
- `--mempool` / `--mempool-url`: `/blocks/tip/height` (t), then, when t >= h, `/block-height/<h>`.
- The headers zAPP: its proven header chain is a source of the same kind (its tip height and its block at h, from the
  MMR it proves); a caller passes its answer as `<h>:<hash>@<t>`.
- `--expect h:hash@t`: your block at the proof's height h and your tip height t (`getblockhash h`, `getblockcount`), the
  caller's own lookup. A bare `--expect h:hash` names a block only (29.11.2026): TIP UNCHECKED at best. A bare block
  at another height cannot place the proof's tip (a block does not name its ancestors or descendants): TIP UNCHECKED,
  not a guessed BEHIND or NOT ON YOUR CHAIN, and the reason names the sources that can answer (`--bitcoin-cli`,
  `--mempool`) or the form that does (`--expect <h>:<hash>@<your tip height>`). Beside a lookup source, `--expect` must
  name the lookups' block at the proof's height (else FAIL: the sources disagree).
- The hints and utreexo zAPPs' `--expect` is block H's PLACEMENT (`zapp_hints::place_and_judge`,
  `zapp_utreexo::place_and_judge`). When the core tip T = H and no `--expect-tip` is given it is the tip claim too:
  `--expect H:hash@t` places block H and gives CURRENT (t = H) or BEHIND t - H; a bare `--expect H:hash` places block
  H (identity_checked) but states no tip height, so the tip is TIP UNCHECKED; a bare block at another height is not
  block H (FAIL, as a placement at another height is when T > H). When T > H, the `@t` of `--expect H:hash@t` is used
  too (Fable f2 #9, 30.11.2026; it was dropped): t < T is NOT ON YOUR CHAIN (your chain ends below the core tip);
  t >= T leaves the tip to `--expect-tip` (without one, TIP UNCHECKED, and the line says to give
  `--expect-tip T:<hash>@t`); an `--expect-tip` that states another tip height is FAIL (the two disagree).
- The followers pass the node's tip height, read when the proof is verified (after proving, never before):
  `hazync-utreexo-follow` gives `--expect-tip T:<getblockhash T>@<getblockcount>`, `hazync-headers-follow`
  `--expect T:<getblockhash T>@<getblockcount>` and refuses a run whose block T the node no longer has (a reorg during
  the run: nothing published). Both act on CURRENT or BEHIND, decided from the exit code (0 or 3) AND the verdict line
  of that code, and on nothing else (the utreexo follower on DEMO, exit 2, only with ALLOW_DEMO=1, below the minimum
  work). BEHIND is acted on because a follower publishes a proof for a reader to judge, not a verdict: a BEHIND proof
  is an exact proof of the node's chain to T, newer than the one it replaces, and the utreexo proof trails the tip by
  design (MARGIN, and the core proof's height); a header run takes longer than a block, so CURRENT alone would
  publish nothing while blocks keep coming. A reader judges the published proof's freshness with its own tip source. The release gate (`scripts/release_gpu_gate.py`) gives
  its fixtures `h:hash@h`.

Several lookup sources must agree on the block at h (and either all reach h or none); BEHIND counts from the highest tip
any of them gives.

**Facts under a verdict** (decided 29.11.2026). A fact (a coin, a liveness answer, a balance statement, a hints file, a
utreexo statement) can hold on the proven chain and still be stale or unplaced: under BEHIND n an unspent coin may have
been spent in the n blocks since; under TIP UNCHECKED, NOT ON YOUR CHAIN and DEMO the chain is not shown to be the
caller's current one. So every per-fact and per-statement `ok` is true ONLY when the fact holds AND the verdict is
CURRENT (`swiftsync_verify::FactStanding`, one implementation). A fact that does not hold stays `ok: false` (and makes
the verdict FAIL, as before). A fact that holds under any other verdict is `ok: false` with
`holds_at` (the proof's height H: it held on the proven chain at H) and `behind` (n under BEHIND n, 0 under CURRENT,
null when unknown), and its `what` starts "NOT CURRENT: holds at block H ...", so nothing is lost and a page gating on
`ok` never takes a stale fact.

Each fact carries its own height (Fable f2 #1, #2, 30.11.2026). A coin fact or journey whose `at` is below H, and a
liveness question `@at` below H, held at block `at`, not necessarily at H (a coin unspent at `at` may have been spent
in the blocks to H). Before, such a fact was `{"ok": true, "holds_at": H, "behind": 0}` under CURRENT. Now it is
`ok: false` under EVERY verdict, CURRENT included, with `holds_at: at` and `behind: (H - at) + n` (H - at under
CURRENT, null when the tip was not placed), and its `what` starts "NOT CURRENT: holds as of block <at>"
(`FactStanding::of_at`, `FactStanding::note_at`). A fact about the tip is as before. The C ABIs have no per-fact output, so
they refuse such a fact: FAIL, with the reason in `msg`. Trie facts were already tip-only. Where it applies:

| surface | the fact object |
|---|---|
| core WASM `verify_facts`, liveness WASM `verify_liveness` | each of `facts[]`: `{ok, what, holds_at, behind}` |
| statement WASM | `statement`: `{ok, what, holds_at, behind, total, scripts}` |
| hints WASM, utreexo WASM, `zapp-utreexo --json` | `statement`: `{ok, what, holds_at, behind}` (H the statement's block; `behind` counts from the core tip) |
| CLIs (`swiftsync-verify --coin/--journey/--trie`, `zapp-liveness --liveness`, `zapp-statement`) | the fact's line is `[ok]` only under CURRENT, `[NOT CURRENT: holds at block H]` (`, n behind`) under any other verdict, `[FAIL]` when it does not hold; a fact about block at < H is `[NOT CURRENT: holds at block <at>, <(H - at) + n> behind]` under CURRENT and BEHIND too. The exit code stays the proof's verdict: read the line |
| C ABIs (`swiftsync_verify_facts`, `zapp_liveness_verify`, `swiftsync_verify_hints`, `swiftsync_verify_assume`) | no per-fact output: the return code is the gate; the facts are current only under CURRENT (0); a coin fact, journey or liveness question below the proof's tip is FAIL |

Left as they were (not `ok` fields; each says what BEHIND means for it): deposit's `accepted` (true under CURRENT and
BEHIND: the deposit's block is only deeper in the caller's chain), headers' `included` (a block on a BEHIND chain stays
included), zeroconf's `tip_checked` and every reader's `identity_checked` (whether the tip was placed, not a fact). Scripts that read the old tokens accept both (check-spine, the headers and utreexo followers,
check-deployed-verifier); the release gate (`scripts/release_gpu_gate.py`) wants CURRENT for its `--expect` fixtures.
Tests: `swiftsync-verify/src/lib.rs` `tip_tests`, `tests/engine.rs` `tip_verdicts_on_the_real_proof` (every verdict on the
real 1..200 proof under a zero-work image, DEMO / FAIL under the real record), `zapps/common` and `zapps/corecheck`
(`every_verdict_on_a_zero_work_image`), and each zAPP's own; the facts' standing: `swiftsync-verify/src/lib.rs`
`facts_are_ok_only_under_current` and `a_fact_below_the_tip_is_never_ok`, `tests/engine.rs`
`a_fact_below_the_tip_is_not_current` (the change output of block 170's transaction, unspent after 180, spent in 181),
the liveness verdict tests (`a_question_below_the_tip_is_not_current`) and statement verdict tests, hints `every_verdict`.

**Caller-named images** (decided 29.11.2026, review round 3 R3-4 M1, engine/reviews/round3/ASSESSMENT.md). A reader
checks a proof against an image id; a PUBLISHED one is in the reader's built-in records (swiftsync-verify's `IMAGES`,
the zAPPs' built-in ids; none exists until the Stage 4 freeze), any other is one the CALLER names. The reader cannot know
which code a caller-named id stands for, so a valid chain under it is not shown to be the network's chain or program:

| verdict without a caller-named image | with one, no opt-in | with one and the opt-in |
|---|---|---|
| CURRENT, BEHIND n, TIP UNCHECKED | DEMO | unchanged |
| PROVEN FROM GENESIS TO h (01.12.2026) | DEMO | PROVEN FROM GENESIS TO h |
| DEMO (anchor, low work, the format not compared, an unpinned built-in zAPP image) | DEMO | DEMO |
| NOT ON YOUR CHAIN | NOT ON YOUR CHAIN (already a failure for anything that depends on the tip: the more severe of the two is kept) | NOT ON YOUR CHAIN |
| FAIL | FAIL | FAIL |

The cap is applied LAST (`Verdict::cap_caller_image`, after `Verdict::judge`), so it never turns NOT ON YOUR CHAIN into
FAIL the way a statement-level DEMO does; a report keeps whether the cap is what made it DEMO (`Report::image_capped`;
`Report::statement_demo` is the DEMO of the statement's own, what a reader re-judging the verdict passes on). Facts under
a capped DEMO are `ok: false` with `holds_at`, as under any DEMO. Every report says which images are the caller's: "the
<what> <id> is one you named, not a published one: this checker does not know its code, so the verdict is at most DEMO;
if you built it yourself, say so (--own-image; ...)", or with the opt-in "the <what> <id> is an image you built
yourself (--own-image): verdicts as for a published one". The opt-in, one statement covering every image named on the
call (the core image and the zAPP's own: hints, headers, utreexo base / tip, zeroconf, deposit's header-chain image):

- every reader CLI that takes an image id: `--own-image`;
- the C ABIs: the bit 0x80 ORed into the `network` byte (`SWIFTSYNC_IMG_OWN`, `ZAPP_ASSUME_OWN_IMAGE`,
  `ZAPP_LIVENESS_OWN_IMAGE`), into `format` for the hints C ABI (`ZAPP_HINTS_OWN_IMAGE`; its network is a string). A
  library from before the bit refuses it (unknown network / format: FAIL), never ignores it;
- the WASM frames: an optional LAST chunk, the own-image chunk (`swiftsync_verify::own_image_chunk`: `[u32 1][1]`; absent,
  empty or `[u32 1][0]` is no statement, anything else is refused), after every optional chunk (the core's lineage, the
  headers include JSON, the utreexo base image id: given empty to reach it); the glue's `ownImage: true` (only the boolean: `"false"`, `"0"`, a number or an object throws, Fable f2 #10); the JSON's
  `image_capped` (the statement module says it in `demo_because`).

In the library the statement is the core image's `own_build` (`Image::as_own_build`, `zapp_corecheck::image_for_own`),
which the zAPPs read for their own images too; the hints library takes `HintsAsk::own_image`, the headers library
`verify_headers_own`, the utreexo library `verify_utreexo_on_own` / `verify_utreexo_tip_on_own`. A published image is
never capped (`Image::caps_verdict` is false for it). The followers (`hazync-headers-follow`, `hazync-utreexo-follow`)
name their operator's own builds and pass `--own-image`; so does the release gate (`scripts/release_gpu_gate.py`),
whose images are the release's own builds (once the records are embedded, the flag changes nothing). Tests:
swiftsync-verify `tests/engine.rs` `tip_verdicts_on_the_real_proof` and `lib` `caller_named_images_cap`, corecheck
`every_verdict_on_a_zero_work_image`, and each zAPP's verdict paths, each under the caller-named image with and without
the opt-in.

## What changes and what does not

`swiftsync_verify::verify(&Inputs) -> Report` today does, in order:

1. decode the receipt (bincode `risc0_zkvm::Receipt`; kind checked first: succinct or Groth16, never Fake);
2. `receipt.verify(METHOD_ID)` (steps 1 and 8);
3. decode the journal as `ChainState` (step 2) and set the node format from its profile;
4. everything else (steps 3-12): self_id, profile, lineage and handovers, anchor, work, time, the verdict.

Only 1-3 know which prover made the proof. Steps 3-12 read the `ChainState` and the image record. So the port is:

- **A prover-specific front**: `fn proof_front(bytes, image) -> Result<(journal bytes, checks), checks>`, one per prover.
  The RISC Zero front is today's code moved, unchanged. The engine front is `engine/wasm-verify`'s `verify_full`
  (tested 26.11 natively, in Node and in a browser): the STARK against the image's verifying key, the image id
  recomputed from that key (SHA-256(exe ‖ vm)) and compared with the published id, and the proof's 32 public values
  equal to SHA-256(journal).
- **The statement checks unchanged**, fed the journal bytes. `cs.self_id == the image id` already ties the journal
  to the image; on the engine the self id is the engine image id (`--self-id`, results/*).
- **The image registry** (`Image`, pinned ids, handover list) gains the prover: an engine image is its 32-byte id plus
  its verifying key (agg.vk + baseline, ~96 KB bitcode; embedded like the RISC Zero ids are today, or shipped as a
  file whose hash is pinned). Handovers stay a list of image ids; an id says which prover it is.

## The proof file holds OpenVM's PLAIN encoding (26.11.2026 late)

`HZE1 | u32 LE length | proof | journal`, the proof as OpenVM's codec writes it (`decode_from_bytes_using_vk`), not the
zstd-compressed form: zstd is a C library, and without it no verifier build compiles C (the wasm engine graph has no
zstd / cc / cmake: checked with cargo tree), so the wasm build needs no C toolchain image. Cost: ~19% larger files
(block 200: 273,107 bytes vs 230,191). The test data was regenerated from the same proofs; every engine suite passes
(verify-core 1, swiftsync-verify 39, corecheck 7, liveness 18, assume 32, deposit 25, statement 21, headers 18,
wasm-verify native 1 and Node, the C ABI's test_engine.c, the engine wasm module's frame test: 1,406,503 bytes now).

## The verifying key must be PINNED (review finding, 26.11.2026 evening)

OpenVM's host verifier checks the STARK under `vk.mvk` (the internal-recursive layer's key) and then compares the
proof's public values (program commitment, initial memory, the app / leaf / internal-for-leaf key commitments) with
the baseline. Nothing ties `mvk` to the baseline or to the image id: those public values are whatever the circuit `mvk`
describes, so a forged `mvk` (a trivial circuit outputting the expected values) passes every check. The image id
(SHA-256(exe || vm)) therefore does NOT authenticate a key file. Every engine image record pins **SHA-256 of its key
file** (agg.vk + baseline, bitcode), checked before the key is decoded (verify-core `verify_full_bytes`, code 7). The
key may then travel with the proof or be shipped beside the verifier: either way only the pinned bytes pass. (In the
guest, child proofs go through the VM's own deferral circuit, which the image itself fixes: not affected.)

A published record's key is the only key its id takes (Fable f2 #3, 30.11.2026). The caller-image cap looks at the id
alone, so before this a caller could name a published id with `--vk forged.bin --vk-sha256 <its own hash>` and get
CURRENT for a key the reader cannot vouch for. Now an image whose record carries its own key refuses a caller key
under any other pin (FAIL: "image <id> has its own verifying key (pin ...): a key with another pin ... is refused");
the record's own pin is taken (the same bytes). Every surface goes through it: `Image::with_pinned_engine_key` (the
CLI, the C ABI, the core WASM) and `zapp_corecheck::with_key` (every zAPP), both calling `Image::check_caller_pin`.
`Image::with_method_id` no longer carries a record's key to another id. No record carries a key until the Stage 4
freeze, so today nothing changes for a caller; the tests stub a record with `with_engine_key_unchecked`
(`swiftsync-verify/src/lib.rs` `record_key_tests`, `zapps/corecheck` `with_key_on_a_record_with_a_key`).

## The proof file

The engine proof is a new container: a 4-byte magic (`HZE1`), then the zstd of OpenVM's codec encoding (what
`hzengine wasm-inputs` writes as proof.zst), then the journal. The magic is checked first, so a RISC Zero receipt (or
anything else) is refused with a clear line ("not an engine proof: check the old chain with release <x>") instead of
being handed to a decoder.

(Superseded: the recommendation of one verifier for BOTH provers. Not needed: the new chain has no RISC Zero proofs.)

## Work, in order

1. Move today's steps 1-3 into the RISC Zero front; the existing test suite must pass unchanged (no behaviour change).
   **Done 26.11** (`risc0_front`): the crate's tests 33 passed / 1 ignored, before and after; the CLI built from the old and
   the new lib.rs gives the same report, line for line (only the verifier's own clock differs, by the second), on block
   700,000's real receipt (it verifies against image 46666b6f... and runs the statement checks), block 976,000's, the
   hints vector, and a file that is not a receipt.
2. A shared crate for the engine front (`engine/verify-core`: wasm-verify's `verify_full` and `image_of`, no
   wasm-bindgen), used by wasm-verify and swiftsync-verify. It needs the abi-stable patch for wasm32 (OpenVM 2.1.0).
   **Done 26.11**: `hazync-engine-verify` (typed `Refusal`, wasm-verify's codes kept); its test on a real proof passes
   natively on OpenVM v2.1.0 as released; wasm-verify rebuilt on it passes natively and in Node (engine/wasm-verify/README.md).
   The abi-stable patch is still applied to an OpenVM copy OUTSIDE the repo: a release build must apply it from the
   repo (as engine/handover/assemble.sh does its patches), or get it upstream (roadmap 4.3).
   **26.11 late:** `engine/scripts/openvm_src.sh` makes that tree from the pinned commits (fetched and checked, then
   patched); next, swiftsync-verify-wasm/build.sh stages its output at a fixed path like its other path dependencies.
3. The engine front REPLACES the RISC Zero front in swiftsync-verify (behind the magic); engine images in the
   registry (the image's vk embedded, or a file whose hash is pinned); the RISC Zero-only parts (receipt kinds, dev
   mode, Groth16, `earlier_image_named_by`) leave with it. The journal stays RISC Zero's serde word format (the
   engine guest writes the same bytes), so only its decoder is kept.
   **Started 26.11 (late):** `verify_engine(&Inputs, &EngineKey)` behind the `engine` feature (off by default until the
   wasm build carries OpenVM's patch); steps 2-12 moved into `statement_checks`, shared by both fronts; `EngineKey` =
   the key file's bytes + its pin. The proof file (HZE1) comes from `hzengine wasm-inputs` (proof.hze, vk.sha256).
   Registry records for engine images and the CLI / C ABI / WASM entry points: to do (and then the RISC Zero front goes).
4. Tests: the engine chain 1..200's proof of block 200 accepted, its Report the same as the RISC Zero chain's for
   the same block (apart from the image lines); every negative the RISC Zero suite has, ported (flipped proof byte, wrong image, journal
   edit, another image's vk); the fact checks (swiftsync-verify's block / coin / trie / tx facts) on the engine chain.
   **First part done 26.11 (late)** (swiftsync-verify/tests/engine.rs, `--features engine`): the engine chain's proof of
   block 200 (keys-ch) passes EVERY check (proof, ChainState v2 with self_id, profile 0xf1 incl. node format 2, time,
   block forest, lineage, genesis anchor, coin log; verdict Demo only for low work and the checkpoint); refused: a
   journal bit, a proof byte, a non-pinned key, another pin, another image's record, a RISC Zero receipt's bytes, a
   truncated file; the RISC Zero front refuses an engine file. Suites: default 33 passed, `engine` 35, 1 ignored each;
   the CLI's reports on real RISC Zero receipts identical before and after (same --now). Coin facts (zync-path on the
   engine chain's history.bin) on the verified engine state: block 1's coinbase UNSPENT at 200 (with its preimage), block
   9's coinbase SPENT at 170 by tx 1 input 0; refused: a path node, a wrong preimage, no preimage, spent claimed
   unspent. Trie, tx and journey facts: to do (they need the engine chain's trie dump / tx facts from the host).
5. The C ABI and WASM builds; corecheck; the web page (Stage 3.5).
   **The key in the image RECORD, 26.11 late:** `Image.engine_key: Option<EngineVk>` (bytes + pin); plain `verify`
   checks an engine file under the record's key (refused, with the reason, when the record has none), so corecheck and
   every zAPP surface take engine proofs from the record alone: a published engine image embeds its key; a reader's
   rebuild uses `Image::with_engine_key(file)`. corecheck (`--features engine`, tests/engine.rs): block 200's engine
   core proof with `expect 200:<tip>` all checks ok, tip_checked; another expected block FAIL; the RISC Zero record
   FAIL ("no engine verifying key"). All dependents compile (deposit, liveness, statement, assume, common, ffi, wasm).
   **C ABI, 26.11 late:** `swiftsync_verify_engine_facts(proof, ..., vk, vk_len, vk_pin, facts, expect, ...)`
   (swiftsync-verify-ffi `--features engine`; header documents that the pin must be the PUBLISHED one). test_engine.c
   on the engine chain's block 200: DEMO with profile 0xf1 and 209 coins; with block 9's coinbase spent-fact DEMO; FAIL
   for: the fact with another spender, another pin, a journal bit, no key, an engine proof given to swiftsync_verify.
   The default library: test.c's output identical to test.out (17 lines).
   **WASM probe 26.11 late** (a scratch copy of swiftsync-verify-wasm, `--features engine` on swiftsync-verify):
   compiles for wasm32-unknown-unknown as a RAW module (no JS glue) given three things: (a) OpenVM's abi-stable patch;
   (b) stark-backend's nologging patch and EVERY stark-backend crate [patch]ed to that one copy: without it stark-sdk's
   metrics stack pulls quanta -> web-sys -> wasm-bindgen and the module imports `__wbindgen_*` placeholders; (c) a
   random source that REFUSES, for both getrandom versions OpenVM's VM crate links through rand (0.2 `custom`
   feature + register_custom_getrandom!, 0.3 `--cfg getrandom_backend="custom"` + `__getrandom_v03_custom`):
   verification never draws randomness (Fiat-Shamir), so any call failing is the safe answer. Result: **1,264,189
   bytes, imports: none**. Not yet run on a proof (needs the frame's key + pin: network code bit 0x40, next).
   For the reproducible build: build.sh must make the patched sources (engine/scripts/openvm_src.sh) and stage them at
   a fixed path, and add the cfg to its RUSTFLAGS.
   **The real crate, 26.11 late:** swiftsync-verify-wasm `--features engine`; frame network bit 0x40 = an engine proof
   file, followed by the key and its 32-byte pin (a constant of the page). Built (scratch copy with the [patch]es and
   the cfg, OpenVM from openvm_src.sh): 1,503,705 bytes, `test-engine-frame.mjs` in Node: block 200 verdict demo, no
   failed check, 71 ms; refused: a journal bit, a non-pinned key, another pin, an engine file without bit 0x40.
   The DEFAULT module (no engine) is unchanged in behaviour: test-vectors.mjs output identical to test-vectors.out (15
   verdicts), test-facts-frame.mjs FACTS_FRAME_OK; its bytes do change (shared code moved), so the next release pins a
   new sha. Cargo.lock gains the engine graph as optional edges only (every old package, version and checksum kept).
   Left for the reproducible build (release tooling, the user's call before it ships): the build container has no git
   and its image is published by digest, so make the patched tree on the HOST with openvm_src.sh, pin a manifest
   (SHA-256 per file) in the repo, verify it in the container, stage it at a fixed path, pass the [patch] tables with
   `cargo --config`, and a separate locked lockfile for the engine graph.
6. Review rounds (the user's rule) before any release.

## The verifier-side zAPPs on engine proofs (roadmap 2.5; 26.11.2026 late)

Each with `--features engine`, a test (tests/engine.rs) on the engine chain's proof of mainnet 1..200, its image record
carrying the key; inputs made from the ENGINE chain where they depend on the node format:

| zAPP | test | result |
|---|---|---|
| corecheck | verify_core + expect 200:<tip> | all checks ok, tip matched; wrong tip and keyless record FAIL |
| liveness | 5 claims (block 9 coin spent at 170; Hal's coin unspent with its value; change spent at 181; change unspent after 170, opened through the forest; created/coinbase pinned), proofs from the engine history (`zapp-liveness prove`) | all hold; 7 wrong questions and a format-1 proof refused |
| assume | Core v31.1's real UTXO snapshot at 200; assumevalid | 204 coins, Core's hash_serialized_3; the 199 snapshot and a changed byte refused; block 200 named |
| deposit | block 170's Satoshi-to-Hal tx, core proof alone (bundle from the engine proof + engine history) | every check ok (in the fully validated chain, output 0 = 10 BTC, 31 confirmations); another amount, a deeper ask, and a bundle from the RISC Zero run's history refused |
| headers | the header zAPP's engine proof of headers 0..4,031 (`verify_headers_with` + key) | accepted, tip = block 4,031's hash, chainwork 0xfc00fc00fc0 (4,032 headers); refused: another tip, a journal bit, another pin, another image, a repeated run, an engine file without the key, a non-engine file |
| deposit, header-bound | the core tip 200 placed in the engine header chain 0..4,031 (MMR path, 11 hashes) | every check ok: 3,862 confirmations (31 fully validated, 3,831 proof of work only); one more refused; the header run without its key refused |
| utreexo (27.11) | the utreexo zAPP's own engine proofs: the base (roots after block 100, core tip 200) and a tip step 100 -> 150 on it (`verify_utreexo_with` / `verify_utreexo_tip_with` + the utreexo image's key; CLI `--vk`) | both accepted, DEMO (below minimum work), blocks 100 / 150 / 200 matched; 12 refusals (another block or core tip, a journal bit, a proof byte, another image id, a pin not the key's, another image's key, a tip proof as a base, another core image, signet, the engine file read as a RISC Zero receipt, a tip step under another base) |
| hints (27.11) | the hints zAPP's own engine proof for H = 200 with the host's hints and undo files (`verify_hints_with` + key; CLI `--vk`) | accepted, DEMO, block 200 matched: 209 outputs indexed, 204 unspent, 10,000 BTC; refused: a hints byte, an undo byte, another block 200, a journal bit, a proof byte, another image id, a pin not the key's, another core image, the file without a key |
| zeroconf (27.11, new module zapps/zeroconf) | the zeroconf zAPP's engine proof with REAL children (regtest, T valid for block 111 on tip 110; core keys-rtch from the state at 109) | accepted, DEMO (a given anchor): T's txid, wtxid, fee 10,000, weight 1,031, sigops 1; 13 refusals (another txid, another tip, genesis claimed, another anchor, another core image, the core profile without node format 2, time-too-new, a journal bit, a proof byte, another image id, a pin not the key's, a non-engine file; no tip given: DEMO) |
| statement | two fresh keys' zero balances (absence proofs) on the engine chain's trie at 200 (native prep; its state = the engine-proven one but self_id), BIP-322 signed | holds; a claimed 1 sat refused; the format-1 trie file refused by the store (OldRoot) |

| core facts | trie facts on the engine chain's trie at 200 (Hal's coin unspent with its origin, its script's balance and complete history, an absent outpoint) and Hal's coin journey (zync-path journey) | all hold; a wrong claim on each trie fact refused |

Each zAPP's default suite unchanged (deposit 23, statement 20, corecheck 6, headers 17 passed; swiftsync-verify 33 default,
39 with `engine`; utreexo 3 + 10, and 6 with `tip`; hints 2).

With a key, utreexo and hints trust the named core image as an ENGINE build (`Image::with_node2`, profile bit 7): an engine zAPP
proof can only rest on an engine core proof, because its child is verified in the same VM. Its wasm module has no
engine build yet (like the other zAPP modules: only swiftsync-verify-wasm has one).

**Engine image RECORDS wait for the Stage 4 freeze, on purpose:** `Image::by_network` takes the LAST record of a network
as its current image, so a record for a development image would change what every default caller checks against. At
the freeze: the record (id, profile with PROFILE_NODE2, the new chain's anchor, checkpoint) with its key embedded
(include_bytes of the key file, its pin beside it, a unit test that the two agree and that image_id_of(key) = the id).

Left: the zAPP CLIs / C ABIs / WASM taking a key for a
reader's own rebuild (published records will carry it), trie / tx / journey facts in the core verifier.

## The reproducible engine WASM build (26.11.2026 late)

`swiftsync-verify-wasm/build.sh --engine` -> `swiftsync_verify_wasm_engine.wasm`, in the PUBLISHED build image
(ghcr.io/hazync/hazync-wasm-build@sha256:d46e4164..., unchanged; no CI run): on the host, engine/scripts/openvm_src.sh
fetches OpenVM + stark-backend v2.1.0 at the pinned commits and applies the three patches under the crate's target/; the
build refuses unless engine/scripts/tree_digest.sh gives the pinned 38eccd09... (2,123 files), and the CONTAINER
recomputes that digest before staging the tree; then `Cargo.engine.lock` (generated by the container's own cargo
1.99.0: the default lock plus the patched path crates, minus zstd / zstd-safe / zstd-sys / pkg-config), the [patch]
tables by `cargo --config`, the refusing random source's cfg.
**Measured:** 1,405,695 bytes, sha256 2b1b8a33...; a SECOND build with OpenVM re-fetched and re-patched from nothing
gave the SAME sha256; the module passes test-engine-frame.mjs in Node (block 200 demo, the four refusals).

Found on the way, fixed: cargo loads EVERY path dependency, optional or not, so the default build failed once
swiftsync-verify named engine/verify-core (optional): build.sh now stages it always. The default module: 1,241,166
bytes (1,240,367 before the verifier port's code; no OpenVM crate in its graph). Transitional cost: the default build
also clones OpenVM's and stark-backend's git repositories (cargo resolves the optional git dependency's manifest);
gone when the engine path becomes the only one (then the pinned tree is staged for every build).

## When the RISC Zero front goes: at the cutover, not before

Nothing blocks the removal any more (the engine wasm build is reproducible). But until the cutover (roadmap 6.3) the
published verifiers must keep checking the chain that is LIVE, the RISC Zero one; the engine path stays opt-in
(`--features engine`, `build.sh --engine`) on this branch. At the cutover, in one change: `engine` becomes the only
front (the default), the RISC Zero front, its receipt kinds, dev-mode check, Groth16 and earlier-image logic go, the
engine image records go in with their embedded keys, the zAPP fixtures move to engine proofs, the published module
shas are renewed (README, the site, deploy.sh), and the old chain stays checkable with the last RISC Zero release.

## The cutover (27.11.2026): engine proofs only

Done on this branch (engine/CUTOVER.md C2-C4). The sections above are the record of how it got here; where they name
`--features engine`, the RISC Zero front or a built-in RISC Zero image, that is the code before this change.

- swiftsync-verify: no `engine` feature (hazync-engine-verify always on), no risc0-zkvm or bincode in its graph. The
  journal encoding, `Journal` and the id word layout come from engine/journal (hazync-journal). Gone: the RISC Zero
  front, `receipt_kind`, `decode_receipt`, `receipt_well_formed`, `BABYBEAR_P`, `earlier_image_named_by`,
  `dev_mode_env`. `verify` takes an engine proof file only; anything else is a FAIL that names v0.27.1's verifier.
- Image records: one per network (mainnet, signet) with the network's parameters, profile with PROFILE_NODE2, and no
  image id or key until the Stage 4 freeze. `verify` on such a record FAILs with "no engine image is published for
  <net> yet: give the image id and its key". Every CLI takes `--image`, `--vk` and `--vk-sha256` (the key's pin
  from the record or the reader's own build; since review R1-6 #1, 27.11.2026, a key is never pinned to itself: the
  image id does not bind the key), the C ABIs take the image id, the key and its pin (a key whose SHA-256 is not the pin is FAIL),
  the WASM frames carry the key and its pin. **Since the Stage 4 freeze (01.12.2026, v1.0.0-beta.1)** each network's
  record IS the published image (reproduce/engine-release.tsv), its key built in: a reader gives no id or key for it
  (`--image`, `--vk`, `--vk-sha256` only name an image they rebuilt), and its report says "the core image <id> is the
  published one, built into this checker". The published zAPP images are `swiftsync_verify::ZAPP_IMAGES` (id and
  pin); each zAPP crate embeds its own key and checks it against that pin.
- zapps/corecheck: `with_key(image, vk, pin)` (cached); `verify_core` lost its `pinned` argument and `image_used` is
  gone (an engine proof verifies against one image only). REGTEST_IMAGE (tests only) is the engine harness image
  2d740159 (keys-rtch), with no key.
- Every zAPP verifier (assume, deposit, headers, hints, liveness, statement, utreexo, zeroconf) is engine only, with no
  risc0-zkvm in any graph; the built-in zAPP image ids (headers, hints, utreexo base and tip) are empty until published.
- Test vectors: swiftsync-verify/vectors holds the engine proof of mainnet 1..200 and its one-change copies
  (make_vectors.py), 16 cases; the RISC Zero receipts and the tests that only exercised them are deleted (the commit
  messages list them). The regtest harness's RISC Zero receipts are no longer checked by any test: its OK-verdict
  tests wait until the harness is proved on the engine.

- WASM (C5): every module is engine only. engine/scripts/wasm_ovm.sh (sourced by swiftsync-verify-wasm/build.sh and
  scripts/wasm-build.sh) makes the patched OpenVM tree once per checkout (target/wasm-openvm-src, digest 38eccd09,
  re-checked in the container) and stages it for every build; `build.sh --engine` is a no-op and there is one core
  module, swiftsync_verify_wasm.wasm. Each crate's Cargo.lock is the engine graph's (host and container cargo resolve the
  same file); each module carries the refusing random source. Measured 27.11.2026, laptop and a fresh clone on
  hazync-coord equal: core 423,774 bytes (167,586 gzipped; 1,241,166 before), assume 350,201, deposit 389,072, headers
  320,971, hints 285,545, liveness 382,030, statement 1,680,473, utreexo 299,448 (the READMEs pin each sha). Node tests
  on engine proofs: core vectors 14/14, engine frame 1 + 4 refusals, facts frame 7/7; assume 18/18, deposit 28, headers
  40, hints 10/10, liveness 30/30, statement 18/18 (and its CLI flow 39/39), utreexo 23.

## Making the files a reader takes (27.11.2026)

`hzengine pack --dir <keys> --proof <P> --out P.hze --key key.bin` writes the proof file (HZE1) and the image's key
file, and prints the image id and the key's pin (SHA-256 of the key file). It checks the file with verify-core first,
so it never writes a file a reader would refuse. `wasm-inputs` stays for the verifier builds' test inputs.

## Which key bytes a proof binds (27.11.2026)

The C4 work found that in keys-hdr's key file (zapps/headers/tests/data/engine4031) a changed byte among the last ~24
still verified the header proof. `engine/verify-core/examples/vktail.rs` flips each of the last N bytes, decodes, and
runs the full check. Measured: those bytes are the key's last field, `baseline.expected_def_hook_commit` (8 u32
varints; flipping a varint's length byte is refused at decode). On the headers proof (no child proofs) every other
flip still verifies; on block 200's core proof (swiftsync-verify/tests/data/engine200, which verifies child proofs
in-guest) every one of the 20 is refused. OpenVM v2.1.0 crates/verify/src/lib.rs (~line 259) says why: with deferral
flag 0 (no deferrals) the proof's own def_hook_commit must be unset and the key's value is never compared; with flag 2
it must equal the key's. So a proof without deferrals does not depend on that field. Nothing to fix: the pin
(SHA-256 of the whole key file) binds every byte a reader takes, and a deferral-carrying proof binds the field itself.

## Every consumer checks the anchor (review R2-2 L1, 27.11.2026)

A chain proof's base step accepts ANY anchor state: the guest takes the state before its first block from the input
and commits `anchor_id = link_digest(that state)` (prover/methods/guest/src/main.rs, is_base == 1). Everything a reader
learns from a proof therefore rests on the reader comparing `anchor_id` with the network's PINNED genesis anchor
(`Image.genesis_anchor_hex`; swiftsync-verify's statement checks do), or with a state it trusts for itself (then the
verdict is at most DEMO). A join keeps the left child's anchor and never re-checks it. Any new consumer of a ChainState
(a zAPP reader, a C ABI, a service) must make the same comparison; one that skips it accepts an invented chain whose
every other field the guest checked faithfully.
