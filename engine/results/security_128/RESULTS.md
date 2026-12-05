# A higher per-circuit soundness target: how far, and what it costs (EXPERIMENT, 05.12.2026)

Branch exp/security-128, never a release: other parameters mean other verifying keys, another CHILD_DAG_COMMIT and
another image id.

## Can it reach 128 bits?

No, not on OpenVM v2.1.0 by parameters. stark-backend's calculator (crates/stark-backend/src/soundness/calculator.rs
at a6b4761) takes the minimum over its components (l.159-165). Several have no proof-of-work in front of them and are
`|F_ext| - log2(degree)`: GKR sumcheck (l.215-227), zerocheck, constraint batching, stacked reduction (l.259-346), and
in WHIR the γ batching (l.461, "not protected by PoW") and the out-of-domain sample (l.481-490; l.821-830:
`|F_ext| - m_i + 1 - 2 log2 L`). `|F_ext|` is BabyBear^4 = 123.6 bits (`D_EF = 4`, stark-sdk
src/config/baby_bear_poseidon2.rs:37-38; soundness/mod.rs:29-31), so no circuit can pass ~123 bits, and the OOD term
caps each layer lower: 124.6 - (log stacked height - k_whir).

`examples/security_sweep.rs` on the published core keys (sweep_core_*.out): blowup base..base+2, unique / list decoding
(m 1-3), k_whir 4-6, query grinding 20/25/30, targets 100-128, the other grinding raised to the least value that
reaches the target. Every target >= 108 (app), >= 110 (leaf, hook), >= 112 (internal) is unreachable; 128 is unreachable
on every layer. Ceilings with k_whir 4: app 104.6, leaf 107.6, internal 109.6, hook 108.6 (k_whir 6: +2, then the
app's stacked reduction, 109.9, caps it). 128 needs a bigger challenge field (BabyBear^5: 154.6 bits), which the
OpenVM recursion circuits do not support (`D_EF` hard-wired, 55 files in crates/recursion/src).

## The experiment profile (HZ_SECURITY_PROFILE=exp-max, engine/host/src/security.rs)

Each layer at its k_whir-4 ceiling, production blowup and production query grinding (20); more queries, more grinding
in the earlier rounds, internal and hook moved from list to unique decoding.

| layer | now: regime, queries per WHIR round, grinding fold/mu/LogUp | bits | exp-max | bits |
|---|---|---|---|---|
| app VM | UD, 193/88/81/81, 5/15/18 | 100.1 | UD, 205/94/86/86, 6/18/21 | 104.6 |
| leaf | UD, 118/84/81, 4/13/18 | 100.0 | UD, 130/93/89, 7/19/24 | 107.6 |
| internal, internal recursive | LD m=2, 68/30/20, 18/20/19 | 100.1 | UD, 108/92/90, 7/17/25 | 109.6 |
| deferral hook | LD m=1, 193/42/24, 12/11/18 | 100.1 | UD, 132/94/90, 7/14/25 | 108.6 |

Measured on the generated keys with examples/soundness.rs (soundness_both_profiles.out): all 10 keys at the ceiling;
the circuits' shapes (AIRs, constraints, interactions, columns) unchanged. The production profile on this branch gives
the release's keys byte for byte (sdk.pk f0155abe, agg.vk 15d415ec), image b65280b6, pin 550a26cf.

Images built in the pinned container (reproduce/engine-ids.sh, SECURITY_PROFILE, commit 5c90ea89, hazync-coord):
production `core b65280b6... pin 550a26cf...`; exp-max `core 91543939aa302a07b46e8361a4507353a33603ab1b3b4cecdc05181089893028
pin 067d8367de1281cd43e9bbe350f2ed96cc3c114c94a4c0ca4e23722d04435891` (vm c8688a1e...).

## CPU cost (block 170, hazync-coord)

Block 170 (1 chunk + the trie + the aggregate), `engine/bench/security_128/cpu_compare.sh` (same binary for both
profiles, interleaved, each profile's own export), hzengine CPU build of this branch, AMD EPYC 9645, cores 4-15,
nice 10, HZ_SEG_MEM_MB 8192 for both. Raw: cpu170_raw.txt.

| profile | round | wall s | chunk s | trie s | aggregate s | peak RSS MiB | .hze bytes (proof) | verify (in process) | key pin |
|---|---|---|---|---|---|---|---|---|---|
| production | 1 | 372.0 | 82.1 | 74.3 | 191.7 | 13,975 | 275,443 (273,107) | 0.02 s | 550a26cf |
| exp-max | 1 | 447.1 | 87.0 | 86.0 | 251.2 | 13,662 | 737,939 (735,603) | 0.05 s | 067d8367 |
| production | 2 | 406.6 | 85.1 | 77.9 | 220.2 | 13,999 | 275,443 | 0.03 s | 550a26cf |
| exp-max | 2 ⚠ | 643.5 | 141.8 | 127.4 | 336.8 | 13,601 | 737,939 | 0.05 s | 067d8367 |

- **Round 1 is the cleanest pair** (my container builds had finished; the load was not recorded, the next check at 13:53 already showed another job): exp-max costs **+20% wall** (chunk +6%, trie +16%,
  aggregate +31%). The aggregate grows most: it verifies its children in-guest (more queries to check) and its
  internal / internal-recursive layers now use unique decoding (290 opened queries per proof instead of 118).
- ⚠ Round 2's exp-max proof overlapped another job on the box (load ~19 on 16 cores at 13:53); rounds 3-4 were
  stopped at load 25-92 (other agents' engine runs; production r3 took 930 s). Only round 1 is a number; round 2's
  production row is plausible (+9% vs r1), its exp-max row is not.
- **Proof size x2.68** (the final proof is an internal-recursive proof: unique decoding's queries are what grows).
- Both proofs verified on the box (`hzengine verify`, rc 0) and packed with their own pin ("verified as the readers
  verify it"): **the exp-max proof verifies** under its key. Peak memory unchanged.

- Verify timing, 3 runs each of `hzengine verify` on the round-1 .hze (verify_loop.txt; box under load): the
  verification itself (Sdk::verify_proof) 0.09-0.12 s production, 0.20-0.21 s exp-max (~2x); the process wall
  (~80 s) is key loading, not verification. Cross-check: the exp-max proof under the production keys and the
  production proof under the exp-max keys both fail (rc 1).

## GPU A/B, one RTX PRO 6000 Blackwell Server Edition (05.12.2026)

Same pod (RunPod secure, $2.69/hr), same branch CUDA binary for both arms, block 962,000, one warm-up each, then 5
alternating rounds. Every proof verified on the pod and again on the laptop under its own pinned key (10/10).
Raw rows: `gpu_pro6000se_h962000.tsv`; log `~/sec128-gpu/live1.log`.

| | production (100.1 bits floor) | exp-max (104.6 bits floor) | ratio |
|---|---|---|---|
| prove wall, 5 rounds | 48.2-50.4 s, mean 49.5 s | 51.4-52.8 s, mean 52.4 s | **1.058x (+5.8%)** |
| leaves / aggregate (mean) | 31.6 s / 15.7 s | 33.5 s / 16.3 s | 1.06x / 1.04x |
| proof (.hze) | 277,759 B | 740,255 B | **2.67x** |
| peak GPU memory | 72.6 GiB | 72.7 GiB | same |

Pod 15 min 41 s (20:23:23 to 20:39:04 UTC), about $0.70. The CPU pair (+20%) was on a loaded box; the GPU figure is the one to quote.
