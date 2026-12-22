| run | rc | verified here | wall s | leaves s | aggregate s | chunk proofs, sum s | trie s | peak GPU MiB | peak host RSS MiB |
|---|---|---|---|---|---|---|---|---|---|
| h976379_batched_r1 | 0 | ok | 79.152 | 51.4 | 24.7 | 107.4 | 28.4 | 73556 |  |
| h976379_direct_r1 | 0 | ok | 111.796 | 84.0 | 24.7 | 194.5 | 28.3 | 79068 |  |
| h976379_batched_r2 | 0 | ok | 78.943 | 51.4 | 24.6 | 107.6 | 28.3 | 73588 |  |
| h976379_direct_r2 | 0 | ok | 110.442 | 82.8 | 24.6 | 191.1 | 27.1 | 79036 |  |

Mean wall: batched 79.0 s (2 runs), all-direct 111.1 s (2 runs): all-direct / batched = 1.406x; batching saves 32.1 s (28.9% of the all-direct time).
