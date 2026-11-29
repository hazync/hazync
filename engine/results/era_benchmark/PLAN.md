# The era benchmark: a plan (DRAFT 29.11.2026, not run; the block list and the cards are the user's to approve)

Why: the user (29.11.2026) wants a benchmark across many blocks of every era once a release candidate is near, for
the paper; it is also ROADMAP 5.1 (the cost estimate the re-prove's budget needs). It runs on the freeze candidate's
images, so a finding that moves an image id lands first.

What is measured, per block: GPU wall time from the block's inputs to its verified proof, split into chunks, trie and
aggregate; the number of chunks; the execution cost; peak GPU memory; the card's price at the time, so cost per block.
Inputs are built on CPU first (engine/results/era_costs/era.sh's route: the block from hazync-coord's node, its hints,
engine-export; no prep state needed), so the GPU time is proving only.

## Blocks (about 50; each picked for a reason, plus an even sample)

| group | heights | why |
|---|---|---|
| early chain | 1, 1,000, 50,000, 100,000, 150,000 | coinbase-only and light blocks: the floor of the cost |
| consensus edges (engine/results/edge_blocks) | 2,016, 91,842, 91,880, 185,956, 227,931, 363,725, 364,292, 388,381, 419,328, 481,824 | first retarget, BIP30 repeats, same-block spends, BIP34 / BIP66 / BIP65 / CSV / segwit activations, the largest legacy transaction |
| halvings | 210,000, 420,000, 630,000, 840,000 | one per era boundary (840,000: the runes launch block) |
| eras, evenly | 200,000, 250,000, 300,000, 400,000, 500,000, 600,000, 700,000, 800,000, 900,000 | the feasibility study's points, now proved, not only metered |
| taproot and after | 709,632 (taproot activation), 750,000, 775,000, 780,000 (inscription-heavy), 825,000, 850,000, 950,000, 976,379 | modern blocks; 976,379 is the reference block of every earlier measurement |
| the heaviest | the heaviest by inputs, by weight and by signature operations in each of 2015-2017, 2021-2023, 2024-2026 (picked from hazync-coord's block stats, cost-curve/blockstats.tsv) | the worst cases a prover meets |
| adversarial (engine/results/q7_attack_blocks) | tap_small, tap_full, mem_k1140, light_only | built attack blocks: the guest's limits |
| random | 10 heights drawn evenly at random (the seed recorded) | a check that the picked blocks are not the whole story |

## Cards

One reference card for the paper's numbers (the cheapest listing of the SKU the earlier measurements used, so the
results compare: RTX PRO 6000 or A40), and optionally a second SKU for the cost per block. A quote first, from the
measured cost of each block and the listing's price; harvest every log before a pod is released.

## Not yet decided (the user's)

- the block list above (add or drop);
- the card(s) and the budget;
- whether the CPU-only times (the Windows app's path) are measured on a few of the blocks too.
