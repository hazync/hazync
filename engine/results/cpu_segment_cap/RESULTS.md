# CPU proving: the segment cap against peak memory and time (29.11.2026)

Why: on a machine with no GPU `seg_cap_gib` (engine/host/src/engine.rs) returns no cap, so OpenVM's default segment
size applies; the utreexo follower's first real step (50 blocks) peaked at 43.1 GiB (coordinator/deploy/utreexo/test
/RESULTS_real_28.11.2026.md) and an 8 GB laptop could not run it. The cap is prover-side only (no key, no commitment).

Input: the 50-block utreexo tip step 50 -> 100 (/root/c8w/ts3/f_100.bin: execution cost 238,489,202, 5,841,815
instructions), proved with `hzengine prove` on the METERING tip image (keys-utreexo-tip-m: children accepted without
proofs, so no old proof files are needed; the real step's peak at no cap was 43.1 GiB, this one's 45.1 GiB). CPU build of
hzengine (/root/c8w/hzengine), hazync-coord, 4 cores (`taskset -c 12-15`, nice 10), beside other jobs. Peak RSS from
getrusage (RUSAGE_CHILDREN maxrss). One run each.

| HZ_SEG_MEM_GB | segments | peak RSS | wall | CPU (user + sys) |
|---|---|---|---|---|
| none (OpenVM default) | 1 | 47,301,852 KiB (45.1 GiB) | 425.3 s | 1,364 + 84 s |
| 8 | 2 | 25,162,248 KiB (24.0 GiB) | 436.2 s | 1,508 + 51 s |
| 4 | 3 | 13,471,264 KiB (12.8 GiB) | 489.2 s | 1,686 + 57 s |
| 2 | 6 | 7,960,768 KiB (7.6 GiB) | 735.8 s | 2,581 + 74 s |
| 1 | 22 | 6,652,700 KiB (6.3 GiB) | 1,940.2 s | 6,952 + 160 s |

Read: from 8 down to 2 GiB the peak is about 2.8 x the cap + 1.7 GiB; below that a floor of ~6 GiB stays (the parts that
do not scale with the segment), while the time grows steeply (2 GiB +73%, 1 GiB +356% against no cap). So on CPU: 8 GiB
costs 3% time for half the memory; 4 GiB 15% for a quarter; 2 GiB is the smallest worth using; a machine with less than
~10 GiB free cannot prove this step at any cap. One input, one run each: other guests (a core chunk) may have another
fixed part; not measured.

## A heavy core chunk (29.11.2026)

Block 962,000's chunk 0 (/root/c8w/v2/cx/e_962000/chunk_00.in: execution cost 3,516,154,214, 78,193,363 instructions,
about 15x the utreexo step), core image 755f5c5a (keys-def), the same box and setup:

| HZ_SEG_MEM_GB | segments | peak RSS | wall | CPU (user + sys) |
|---|---|---|---|---|
| 8 | 24 | 27,708,204 KiB (26.4 GiB) | 4,153.0 s | 13,605 + 634 s |
| 4 | 58 | 14,015,164 KiB (13.4 GiB) | 6,372.9 s | 21,756 + 775 s |

Its peak per GiB of cap is higher than the utreexo step's (26.4 against 24.0 at 8 GiB): the first formula (2.8 x cap +
1.7) under-predicted it by 10%. The default now predicts 3.3 x cap + 1.7 GiB (28.1 / 14.9 / 8.3 at 8 / 4 / 2), above
every point measured on either input, so its 8 GiB cap needs 37.5 GiB available, 4 GiB 19.9, 2 GiB 11.1. The time cost
on the chunk: 4 GiB 53% over 8 GiB (the utreexo step: 12%). No run at no cap (one segment of a 3.5G-cost chunk would not
fit this box beside its other jobs).

APPLIED 29.11.2026 (agreed; engine/host/src/engine.rs cpu_seg_cap_gib), one change: below the 2 GiB line it uses 2 GiB
with a warning instead of refusing, because the cap is chosen before the input's size is known. The proposal was: a CPU default from the machine's available memory, e.g. the largest of
8 / 4 / 2 GiB whose predicted peak (2.8 x cap + 1.7 GiB) fits in ~75% of MemAvailable, and a clear refusal below
the 2 GiB line; HZ_SEG_MEM_GB still overrides.
