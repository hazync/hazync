# The whole-chain model against the board's own A40 hours (22.12.2026)

This checks the whole-chain estimate (engine/results/era_benchmark/RESULTS.md, engine/bench/era/estimate.py) against what
the public board's A40 pods actually used.

## The work measured

- **When:** 19.12.2026 21:35 to 22.12.2026 06:30 UTC.
- **Who:** handle `defenwycke` on the engine board (core image f59101e1).
- **What was proved:** 25,599 blocks, at heights 70 to 43,263, and 13,817 folds.
- **Where the counts come from:** `vranges` rows with that handle in that window. A row with `lo = hi` is a block; a row
  with `lo < hi` is a fold.
- **What ran it:** four secure-cloud A40 pods (one prove + fold + anchor, one prove + fold, two prove-only), several
  workers per card.
- **What it cost:** 183.8 GPU-hours billed, $109.28 (RunPod's per-pod billing records).

## The model's prediction for the same work

`compare.py` reuses estimate.py's fit on the two A40 era runs. It averages the fit over the chainscan.tsv rows in
70..43,263 (86 rows, every 500th block) and adds the A40-scaled join for each fold.

| A40 run | fit (wall = a + b·inputs + c·weight) | block | join | blocks + the folds done | blocks + one join per block |
|---|---|---|---|---|---|
| r-NVIDIAA40-par | a 14.73 s, R² 0.94 | 14.73 s | 13.12 s | 155.1 GPU-h | 198.1 GPU-h |
| r-NVIDIAA40-rep | a 16.03 s, R² 0.94 | 16.03 s | 13.79 s | 166.9 GPU-h | 212.0 GPU-h |

## Result

**For the work actually done (25,599 blocks, 13,817 folds), the board used 183.8 GPU-hours against the model's
155.1-166.9.** That is 10-18% above the model's floor.

The extra time covers:
- anchoring, which the model leaves out;
- claim waits and idle time;
- retries.

Running several workers per card works the other way: it gives more throughput per GPU-hour than the model's
one-block-at-a-time runs.

## What this does and does not test

Blocks 70 to 43,263 are nearly empty, so their predicted time is almost exactly the fit's intercept `a`. This checks
the intercept and the join, the cost per proof whatever the block holds. It does NOT check the slopes on inputs and
weight, which make up most of the whole-chain figure. Those are tested only by the era benchmark's own fit (R² 0.92-0.95).

## Rerun

```
python3 -I compare.py <a checkout holding engine/bench/era and engine/results/era_benchmark>
```

The counts and hours above are inputs, written into compare.py: they come from the board ledger and RunPod's billing
records, neither of which is public.
