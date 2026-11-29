# difftest results, 28.11.2026

Run on the laptop (WSL2, 16 threads), `cargo run --release` (scale 600, seed 0x48415a594e430004, 16 workers), engine
tree at origin/engine/openvm f6db3200. Pristine libsecp: commit 642c885b6102725e25623738529895a95addc4f4 (tag v0.5.1),
checked out from git objects into a fresh directory, `git status --porcelain` empty (asserted by build.rs).

Result: 104,804 cases, 0 mismatches between the engine path and pristine libsecp; 84,413 decided by the direct path
(hook answer 1 or 2), 0 hook fallbacks; 0 corpus-intent errors. Each control (one broken line of accept_r) is caught,
only in its target category. Wall time 12 min 36 s. Not constructible, so not in the corpus: BIP340 e = 0 mod n (a hash
preimage), a valid BIP340 signature with s = 0 or with x(R) >= n (a dlog / 2^-128 event); those are only tested as
invalid edge values (s = 0, r = n, p-1, p, p+1, 2^256-1).

Output, verbatim:

```
libsecp v0.5.1 objects from: /home/defenwycke/.cache/hz-libzync-base/secp256k1 @ 642c885b6102725e25623738529895a95addc4f4
corpus: 104804 cases (seed 0x48415a594e430004, scale 600), 16 worker processes

SHIPPED batch_ecdsa_ovm.rs vs pristine libsecp v0.5.1 (296.0 s, 90302 hz_fe_sqrt calls):
  category                                         cases  pr_acc  en_acc  mism intent | hook:   none  0=fb   1=ok  2=bad
  bip340.edge.key                                   1350       0       0     0      0 | hook:   1050     0      0    300
  bip340.edge.r                                     1350       0       0     0      0 | hook:    450     0      0    900
  bip340.edge.s                                     1350       0       0     0      0 | hook:    900     0      0    450
  bip340.invalid.R_infinity                         1350       0       0     0      0 | hook:      0     0      0   1350
  bip340.invalid.R_infinity_r0                       450       0       0     0      0 | hook:      0     0      0    450
  bip340.invalid.R_odd_y                            1800       0       0     0      0 | hook:      0     0      0   1800
  bip340.invalid.key_bitflip                        3600       0       0     0      0 | hook:   1825     0      0   1775
  bip340.invalid.key_small_large_x                  1800       0       0     0      0 | hook:      0     0      0   1800
  bip340.invalid.key_x_nonsquare                     600       0       0     0      0 | hook:    600     0      0      0
  bip340.invalid.msg_bitflip                        3600       0       0     0      0 | hook:      0     0      0   3600
  bip340.invalid.sig_bitflip                        3600       0       0     0      0 | hook:      0     0      0   3600
  bip340.random.bytes                                600       0       0     0      0 | hook:    290     0      0    310
  bip340.random.real_key                             600       0       0     0      0 | hook:      0     0      0    600
  bip340.valid.handmade                             1800    1800    1800     0      0 | hook:      0     0   1800      0
  bip340.valid.libsecp_signed                       3600    3600    3600     0      0 | hook:      0     0   3600      0
  bip341.invalid.Q_infinity                         1350       0       0     0      0 | hook:      0     0      0   1350
  bip341.invalid.internal_x_nonsquare                600       0       0     0      0 | hook:    600     0      0      0
  bip341.invalid.parity_not_0_1                     5400       0       0     0      0 | hook:   5400     0      0      0
  bip341.invalid.tweak_ge_n                         1800       0       0     0      0 | hook:   1800     0      0      0
  bip341.invalid.tweak_plus_n                        114       0       0     0      0 | hook:    114     0      0      0
  bip341.invalid.tweaked_bitflip                    5400       0       0     0      0 | hook:      0     0      0   5400
  bip341.invalid.wrong_parity                       5400       0       0     0      0 | hook:      0     0      0   5400
  bip341.random.bytes                                600       0       0     0      0 | hook:    313     0      0    287
  bip341.valid.internal_small_large_x               1800    1800    1800     0      0 | hook:      0     0   1800      0
  bip341.valid.random                               3486    3486    3486     0      0 | hook:      0     0   3486      0
  bip341.valid.tweak_n_minus_1                        57      57      57     0      0 | hook:      0     0     57      0
  bip341.valid.tweak_zero                             57      57      57     0      0 | hook:      0     0     57      0
  ecdsa.edge.msg                                     600       0       0     0      0 | hook:      0     0      0    600
  ecdsa.edge.r                                      1500       0       0     0      0 | hook:    900     0      0    600
  ecdsa.edge.s                                      1500       0       0     0      0 | hook:    900     0      0    600
  ecdsa.invalid.R_infinity                           600       0       0     0      0 | hook:      0     0      0    600
  ecdsa.invalid.key_bitflip                         6000       0       0     0      0 | hook:   3746     0      0   2254
  ecdsa.invalid.key_small_large_x_random_sig        3600       0       0     0      0 | hook:      0     0      0   3600
  ecdsa.invalid.key_x_nonsquare                      600       0       0     0      0 | hook:    600     0      0      0
  ecdsa.invalid.msg_bitflip                         6000       0       0     0      0 | hook:      0     0      0   6000
  ecdsa.invalid.random_u_s_off                      2400       0       0     0      0 | hook:      0     0      0   2400
  ecdsa.invalid.sig_bitflip                         6000       0       0     0      0 | hook:      0     0      0   6000
  ecdsa.invalid.xR_ge_n_r_plus_n_plus_1              901       0       0     0      0 | hook:      0     0      0    901
  ecdsa.random.bytes                                 600       0       0     0      0 | hook:    303     0      0    297
  ecdsa.random.bytes_uncompressed                    600       0       0     0      0 | hook:    600     0      0      0
  ecdsa.valid.doubling                               600     600     600     0      0 | hook:      0     0    600      0
  ecdsa.valid.e_zero                                 600     600     600     0      0 | hook:      0     0    600      0
  ecdsa.valid.high_s                                6000    6000    6000     0      0 | hook:      0     0   6000      0
  ecdsa.valid.key_small_large_x                     3600    3600    3600     0      0 | hook:      0     0   3600      0
  ecdsa.valid.libsecp_signed                        6000    6000    6000     0      0 | hook:      0     0   6000      0
  ecdsa.valid.random_u                              2400    2400    2400     0      0 | hook:      0     0   2400      0
  ecdsa.valid.small_xR                               288     288     288     0      0 | hook:      0     0    288      0
  ecdsa.valid.xR_ge_n_r_plus_n                       901     901     901     0      0 | hook:      0     0    901      0
  TOTAL 104804 cases: 0 mismatches, 84413 decided by the direct path (hook 1/2), 0 hook fallbacks (0), 0 corpus-intent errors

CONTROL 1 (ecdsa accept_r without the r + n case) on the 51290 ecdsa.* cases (205.8 s): 901 mismatches [ecdsa.valid.xR_ge_n_r_plus_n: 901]
  e.g. case 34800 [ecdsa.valid.xR_ge_n_r_plus_n] ECDSA sig64=000000000000000000000000000000002305ce98f8ac8963ad781ab399c7b5523824bedcd8d407293bda3b081955efb31904ac03f5fb6db2ad94d8ae8906b2e0 msg32=707f7a96d5ea5321442233f1616ae12a5c01766f6bdac8e5d4e39b9de7fbbb2f pubkey=037f6b3a196bab3b117152bef876f18e334282e681893b8a04f08a49c833364114  engine [1, 1, 0, 0, 0] pristine [1, 1, 1, 0, 1] last hook answer 2

CONTROL 2 (bip340 accept_r without the even-y test) on the 27450 bip340.* cases (96.2 s): 1800 mismatches [bip340.invalid.R_odd_y: 1800]
  e.g. case 65091 [bip340.invalid.R_odd_y] BIP340 sig64=2788891f25e8c63bc9883c2c36cd4e68cc2d6e0818b255377a3eeab3fb6b99afe8ca4d47e8344429e87ee366327c16040f12c01edc4edc18fc3658af730f7443 msg32=48df7d4d55e6cf4edf7fd88d5a350e9887ac892c4f015967fefd1eead1815f69 xonly=b22d5fe4cd8a9a8c46161f193deeb4c9b758fb24b92ffd7e3381040c358f22e8  engine [1, 1] pristine [1, 0] last hook answer 1

CONTROL 3 (bip341 accept_r without the parity test) on the 26064 bip341.* cases (193.4 s): 5400 mismatches [bip341.invalid.wrong_parity: 5400]
  e.g. case 100001 [bip341.invalid.wrong_parity] BIP341 tweaked32=bdd80bbfc82528dfddff158e2aa162a58a470a97c32f19c74816343d8adcce58 parity=0 internal32=fffffffffffffffffffffffffffffffffffffffffffffffffffffffefffffc23 tweak32=2e192e38c4c528568309cdd2660e4650fde0057727d4f003ef0db2b8b5387195  engine [1, 1] pristine [1, 0] last hook answer 1

RESULT: PASS

real	12m36.027s
user	113m9.670s
sys	0m40.892s
```

## Re-run, 29.11.2026 (review round 5, R5-1 #1)

The run above was at f6db3200, before review round 4's `assert_reduced` edits to batch_ecdsa_ovm.rs. Re-run on the
laptop at engine/openvm b3ba4d0f (engine/guest last changed at bbe5d0eb; batch_ecdsa_ovm.rs as merged in 53c03bf8), the same
command, seed and scale: **RESULT: PASS**. 104,804 cases, 0 mismatches, 84,413 decided by the direct path, 0 hook
fallbacks, 0 corpus-intent errors; the shipped file in 385.9 s (90,302 hz_fe_sqrt calls, as before). Controls: 1 (ecdsa
accept_r without r + n) 901 mismatches, only ecdsa.valid.xR_ge_n_r_plus_n; 2 (bip340 without the even-y test) 1,800,
only bip340.invalid.R_odd_y; 3 (bip341 without the parity test) 5,400, only bip341.invalid.wrong_parity: each caught,
only in its category, the same counts as at f6db3200.
