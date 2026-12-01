# sigbatch: randomized differential fuzz of the engine's batch signature check

`engine/guest/difftest` checks the direct (no-hint) signature path against libsecp on a fixed corpus. This harness
covers what it does not: the **hinted batch path** (a prover-chosen R per signature, deferred to one batch equation in
`finish()`), driven the way the guest runs a chunk, with **adversarial hints**, on random batches.

## What runs

Linked into one binary (build.rs, the same construction as difftest):

- ENGINE: libsecp v0.5.1 + the shipped `secp-0201` / `secp-0202` patches with `engine/guest/build.rs`'s defines; its
  hooks are answered by the shipped `batch_ecdsa_ovm.rs` + `msm_ovm.rs` and `edits.py`'s `hz_fe_sqrt`, compiled
  natively on OpenVM's own k256 / ecc / algebra guest crates. Substitutions (as difftest): OpenVM's hinted `Sqrt` is
  `a^((p+1)/4)` on OpenVM's Fq; OpenVM's SHA-256 extension is RustCrypto's compression function; `env::log` writes
  to a buffer the harness reads back.
- PRISTINE: libsecp v0.5.1, unpatched, symbols renamed.
- RustCrypto k256 0.13.4: the second, independent oracle (ECDSA after normalising s, BIP340 `verify_raw`, the BIP341
  tweak check by group arithmetic) and the MSM reference.
- The hint producer is the production one, `libzync::host` (`sig_records`, `sig_hint`, `sig_hint_forged`).

**Pass `batch`.** Each iteration draws a batch of 1 to 400 items (ECDSA, BIP340, BIP341 tweak checks: libsecp-signed,
hand-made, chosen-R, x(R) >= n, small x(R), doubling, e = 0, R at infinity incl. the r = 0 forgery shape, odd-y R,
high s, hybrid keys, extreme-x keys, keys shared across the batch, edge r / s / msg / key values, bit flips, random
bytes), and one more item to verify after `finish()`. Then, as a chunk runs:

1. COLLECT: `install(true)`, every item through the ENGINE library; the hook logs BATCHREC records.
2. HINTS: one strategy per record: honest (`sig_hint`), the forger's (`sig_hint_forged` 0/1/2: an R that passes the
   per-signature test), (0,0), -R, R + G, a random point, random bytes, a coordinate + p, a bad valid flag, another
   record's hint, the honest R with valid forced to 1. 15% of batches are all-honest. Then maybe a batch-level tamper:
   truncate, extra records, shift by one, no hints. The after-finish item's records are appended as leftover records
   (the forger's, mostly).
3. HINTED: `install(false, hints)`, every item through the ENGINE library, `finish()`, then the after-finish item.

Properties (each violation is a FINDING with a `--repro` line):

| | |
|---|---|
| S1 | `finish()` true implies every item's ENGINE answers equal unmodified libsecp's |
| S2 | an item libsecp accepts is never refused by the ENGINE, whatever the hints |
| S3 | the item verified after `finish()` gets libsecp's answers (no hint outlives its batch, R4-6 F3) |
| C1 | all-honest hints and no tamper: `finish()` true and every answer equal |
| P0 | collect mode (no hints) gives libsecp's answers |
| oracle | unmodified libsecp and k256 agree on every item (else an ORACLE line; the run fails) |

**Pass `msm`.** `msm_ovm.rs` against a naive k256 sum: 1 to 304 points (Straus at <= 4 live points, Pippenger above)
drawn from identity, G, -G, a few bases, their negations and small multiples, and repeats of earlier points (equal and
opposite points in a bucket); scalars 0, 1, -1, -2, powers of two, 2^k - 1, 128-bit, < 2^16, random, and scalars
built window by window (digits 0, half - 1, half, half + 1, 2^c - 1). Half the runs force the window size to a value
in the file's own range (a probe copy of the file, build.rs: the one substituted line), so every c in 1..=15 is
exercised, not only the sizes small batches pick.

**Modes** (`--mode`): `shipped` (the merged files); positive controls that must produce findings: `old` (the files
before review round 1, `engine/guest/batch-test/old/`), `ctl_no_accept_r` (the hinted path without its
per-signature test), `ctl_from_xy` (review R1-3 #1 alone: `from_xy` lets (0,0) through as the identity).

## Run

    cargo build --release        # HZ_SECP_REPO=<a secp256k1 git clone> as difftest
    B=target/release/hazync-fuzz-sigbatch
    $B --pass batch --mode shipped --secs 600 --jobs 8 [--seed HEX]
    $B --pass msm   --mode shipped --secs 600 --jobs 8
    $B --pass batch --mode old --secs 60 --jobs 8 --stop-on-first --expect-findings    # control
    $B --repro batch shipped 0x...                                                    # one iteration, verbose

Exit 0 = PASS (no finding, no oracle disagreement; with `--expect-findings`: at least one finding).

## Scope

- Native execution of the guest's Rust and C: the decisions the code makes. Not what the zkVM circuits constrain
  (OpenVM's chips are assumed to compute what their host implementations compute; review R4-6 states the two
  conditions this rests on).
- The weights' binding (review R1-3 #2: R.y in the transcript) needs a subset-sum attack across many flipped R; random
  hints cannot find it. `engine/guest/batch-test` (test b) checks the transcript bytes directly.
- Q reaches the hook only after libsecp has parsed it, so off-curve or infinite keys are tested through the public
  API (parse), not by calling the hook with garbage Q.
- Not constructible here: a valid BIP340 signature with s = 0 or e = 0 (hash preimages), a valid one with x(R) >= n
  (a dlog); only their invalid forms are in the corpus.

Results: RESULTS.md.
