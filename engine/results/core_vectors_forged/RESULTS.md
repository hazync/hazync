# Forged signature hints on the engine, Core 28's vectors (02.12.2026)

The engine's batched signature path (engine/guest/batch_ecdsa_ovm.rs, msm_ovm.rs, secp-0201 patch) run on Bitcoin
Core v28.0's base script and transaction vectors with honest hints, and with each forging strategy. This is the
engine's version of RISC Zero's c10e11 run (experimental/libzync-bench/core_vectors/RESULT_c10e11_sig6.txt). Until
now only the plain path (mode 10, libsecp) had been run on the engine on every vector (engine/results/core_vectors).
The batched path ran in CI only on a sample: every 4th base case, in 8 shards, through scripts/libzync/ci/vectors.sh.

## What ran

- **Binaries and image: CI's, not rebuilt.** They are the `libzync-hosts` artifact of adversarial.yml run 46949611085
  (push to main at 3d92fc0c; main ae116482 adds only docs on top). That is the release CPU `hzengine` (sha256
  83be7c44...), the product host `host_m` (e16e8289...), and the **core-selftest** image (id fc438eaa..., exe
  333c642a..., vm 00e00077..., the release keys' vm). The image is the core guest with the test feature `selftest`,
  built by reproduce/engine-ids.sh. No release image, no image id and nothing under reproduce/ changed.
  scripts/check-versions.sh passes.
- **Cases:** `core_vectors_base.json` from the same artifact (sha256 732f92b1...). This is core_vectors.py
  `--no-variants` over the Core tree the guest is built from: 1,420 cases (1,207 script_tests, 213 tx_valid /
  tx_invalid), the same set as c10e11.
- **Execution only:** `host core-vectors <cases> 500 [--sig X]` on `hzengine serve` (OpenVM execute, no GPU, no
  proof), on a laptop, about 3 minutes per run (raw/run.sh.txt). The host already had every mode (bench.rs
  `core_vectors_cmd`):
  - `--sig honest`: a collect run (mode 10, sig 1) logs each verify's batch record; hints R = u1·G + u2·Q; then the
    hinted run (sig 2) and the batch check per case.
  - `--sig forged` (variant 0): every verify is claimed VALID with R = (r, y), where y has the parity the
    signature's own check wants (`libzync::host::sig_hint_forged`). The hint passes the per-signature test
    (accept_r) by construction. On an invalid signature this R fails the batch equation.
  - `--sig forged-odd` (1): the same R with the opposite parity.
  - `--sig forged-rn` (2): ECDSA x = r + n.
  - `--sig forged-mixed` (3): every other verify forged as in variant 0, the rest honest.
- **Per-case breakdown (new, analyze.py):** the host prints only totals. Its work files keep each execution's guest
  log and journal, so analyze.py replays the host's split-on-abort recursion and gives each case its verdict. For a
  hinted run it also gives the case's batch line (`batch: deferred=n fallback=f ok=b`) and its number of verify
  records. summarize.py builds the table below. libsecp's verdicts are the reference.

## Results

| run | cases | agree | differ | Core-rejected that pass | Core-accepted: pass / batch-fail / other-fail | batch ok but verdict != libsecp | verifies seen / deferred / direct | cases with a deferred verify | Core-rejected with a deferred verify: batch failed / batch ok |
|---|---|---|---|---|---|---|---|---|---|
| libsecp | 1420 | 1420 | 0 | 0 | 788 / 0 / 0 | 0 | - | - | - |
| honest | 1420 | 1420 | 0 | 0 | 788 / 0 / 0 | 0 | 236 / 183 / 53 | 130 | 0 / 17 |
| forged | 1420 | 1420 | 0 | 0 | 708 / 80 / 0 | 0 | 236 / 217 / 13 | 164 | 41 / 5 |
| forged-odd | 1420 | 1420 | 0 | 0 | 721 / 67 / 0 | 0 | 236 / 217 / 13 | 164 | 39 / 7 |
| forged-rn | 1420 | 1420 | 0 | 0 | 788 / 0 / 0 | 0 | 236 / 183 / 53 | 130 | 0 / 17 |
| forged-mixed | 1420 | 1420 | 0 | 0 | 711 / 77 / 0 | 0 | 236 / 217 / 13 | 164 | 39 / 7 |

In every run, 68 of the agreeing cases agree by a guest abort where Core catches a throw (script numbers), as on
RISC Zero.

- **No case Core rejects passed under any forging strategy** (column 5: 0 in every run). Forged hints were really
  tried on Core-rejected cases: 46 such cases had a forged verify deferred to the batch under variant 0, 46 under
  variant 1 and 46 under variant 3. The batch check failed in 41, 39 and 39 of them. In the rest (5, 7, 7) the forged
  R was the honest R (a valid signature in a case that Core rejects for another reason), and the verdict is
  libsecp's.
- **No wrong verdict either way:** in every run, every case whose batch check passed has exactly libsecp's verdict
  (column 7: 0). A hint the batch accepted never turned a valid signature into "invalid", or the reverse. So
  `<sig> <pk> CHECKSIG NOT` cannot be flipped. The code agrees: a hint can only claim VALID (`valid == 1`). Any other
  hint, a hint that is not a curve point, or a hint that fails accept_r is checked directly (MSM, 1 / 2) or by
  libsecp (0), never trusted.
- **Core-accepted cases under forged hints** only lose liveness: 80 / 67 / 0 / 77 fail with the batch check (-2000),
  and none fails any other way. These are **the same numbers as RISC Zero's c10e11** (80 / 67 / 0 / 77).
- **Honest hints:** 1,420 / 1,420 agree, verdict for verdict the same as libsecp, the same as c10e11. 183 verifies
  were deferred to the batch in 130 cases, so the batched path was exercised, not bypassed by fallback.

## Limits (read these before quoting the numbers)

- **The surface is small.** Of 1,420 base cases, only 236 signature verifies reach the hook, in 130 cases (honest
  run). The rest fail or succeed before any signature check (encoding, script logic, no signature). The forged
  strategies are tested on those verifies only.
- **forged-rn tests nothing here:** for real signatures, r + n ≥ p, so the host falls back to the honest hint. Its
  row is identical to the honest one, as on RISC Zero.
- **The strategies cover every hint the guest accepts into the batch.** accept_r only admits R with x == r (Schnorr:
  even y; ECDSA: x ≡ r mod n, so x = r or r + n, either parity). Variants 0 and 1 together give every verify both
  admissible R. Variant 3 mixes forged and honest within a case. A hint that is out of order or malformed falls back
  to the direct check. The run cannot measure the batch equation's soundness against an adaptive prover who picks R
  after seeing z: z comes from the transcript, which includes R.x and R.y (review R1-3 #2).
- Only the 1,420 base cases. The flag-variant set (22,666) runs libsecp and honest in CI every night, sampled 1 in 4
  on pull requests. Forged hints run only on the base cases, there as here.

## Files

- analyze.py, summarize.py: the per-case replay and the table.
- raw/<run>.log: the host's output for each run (OpenVM's INFO tracing removed). raw/<run>.cases.jsonl: one line per
  case (label, Core's expectation, guest code, batch line). raw/summary.md: the table. raw/run.sh.txt: the driver,
  with the scratch paths replaced by $CI / $RUN.
