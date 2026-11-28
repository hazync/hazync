# R4-6: does the direct signature path return exactly libsecp's verdict?

Reviewer: independent, read-only. Tree: r4tree at 566a9cbe. Date: 28.11.2026.

Files read: `engine/guest/batch_ecdsa_ovm.rs` (all), `engine/guest/msm_ovm.rs` (all),
`engine/guest/secp-0201-openvm-batch-liftx.patch` (all), `engine/guest/edits.py` (`hz_fe_sqrt`), `engine/guest/build.rs`
(the libsecp defines), `prover/methods/guest/src/main.rs` (install/finish sites: 1925, 2097, 2601-2617), `agg_lite.rs`
(how `all_valid` is consumed). OpenVM v2.1.0 at the pinned commit 05f3b73 (from `prover/Cargo.lock`):
`extensions/algebra/moduli-macros/src/lib.rs` (`from_le_bytes`, `as_le_bytes`, `assert_reduced`, `reduce_le_bytes`,
`sqrt`/`honest_host_sqrt`, `eq_impl`), `extensions/algebra/guest/src/lib.rs`, `extensions/ecc/guest/src/weierstrass.rs`.
libsecp256k1 v0.5.1 read with `git show v0.5.1:<file>` in `~/.cache/hz-libzync-base/secp256k1` (`ecdsa_verify`,
`ecdsa_sig_verify`, `schnorrsig_verify`, `xonly_pubkey_tweak_add_check`, `ec_pubkey_tweak_add_helper`,
`eckey_pubkey_tweak_add`, `ge_set_xo_var`).

**Caution for the next reviewer.** That cache's working tree is NOT pristine v0.5.1. It carries the risc0-era hooks
(HAZYNC_BIGINT2_ECDSA, HAZYNC_SCALAR_INV_ACCEL, a kind-2 hook that only short-circuits on 1, `field_bigint2.h`). The
engine's `base.sh:20-24` resets it to pristine and applies secp-0201/0202. Review against `git show v0.5.1:`, not the
working-tree files. I did that.

## Verdict

I found **no input for which the direct path (no valid hint) returns a verdict that differs from libsecp's**, for any of
the four kinds. A malicious prover cannot make the direct path return 1 where libsecp returns 0, or 2 where libsecp
returns 1. Two conditions sit under that conclusion. Both are OpenVM properties I did not re-derive from the circuits:

- OpenVM's `ISEQ_MOD` constrains both operands to be reduced. I relied on the moduli-macros comment "is_eq_mod
  enforces `self` is less than `modulus`".
- The SW `add_ne` and `double` chips constrain their outputs, apart from the cases `msm_ovm.rs:13-23` documents.

Confidence: high on the libsecp side, medium-high on the OpenVM side (the two conditions above).

The findings below are low or informational. None is a forgery.

## Per-kind walk-through

### Kind 2 (ECDSA): `ecdsa_impl.h` hook, `batch_ecdsa_ovm.rs:56,62-72`

What libsecp refuses before the hook:
- `secp256k1_ecdsa_verify` returns 0 when `scalar_is_high(s)` (libsecp itself refuses high s, so Core normalizes
  first). It also returns 0 when the pubkey fails to load.
- `sig_verify` returns 0 when r = 0 or s = 0 (patch line 22, ahead of the hook at 25-31).
- r and s are canonical scalars. DER and compact parsing reject overflow. Core's lax DER parser zeroes an overflowing
  signature, and libsecp then refuses it at the zero test.
- m comes from `scalar_set_b32(.., NULL)`, so it is reduced mod n.

Q is a parsed and validated `secp256k1_ge`. `hz_fe_limbs` normalizes a copy (patch 10-15), so `Fq::from_le_bytes`
(:65) always succeeds. The `FALLBACK; return 0` there cannot be reached, and it would only hand the check to libsecp
anyway.

Limb layout: riscv32 has no `__int128`, so the scalar is 8x32 and `d` holds little-endian u32 limbs. A 4x64 build
would have the same memory image on a little-endian target. `hz_fe_limbs` builds word k from bytes `b[28-4k..31-4k]`
of the big-endian `get_b32`, which gives little-endian words. `le()` is a transmute on a little-endian target (asserted
at :34). The layouts agree.

The hook computes u1 = e/s and u2 = r/s itself (:56) with `div_unsafe`. The divisor s lies in [1, n) because libsecp
already refused 0, so the 0/0 case that leaves the result unconstrained cannot occur. The modular chip constrains
y·s ≡ e (mod n), and `assert_reduced` (:69) makes y canonical. So u1 and u2 equal libsecp's `sn·m` and `sn·r` exactly.

R = u1·G + u2·Q (:70). `msm` drops identity bases. Q is never the identity, and u1 = 0 (e ≡ 0) gives a zero-bit
scalar with no windows. When R is the identity the hook returns 2 (:71), and libsecp returns 0 on
`gej_is_infinity(pr)`. They agree.

The r-vs-x(R) test is `accept_r` kind 0, `Fr::reduce_le_bytes(x(R)) == r` (:40):
- `rp.x().as_le_bytes()` calls `assert_reduced` (algebra/guest lib.rs:187-188), so x(R) is the canonical value in
  [0, p).
- `reduce_le_bytes` with one 32-byte chunk is `0·2^256 + x`, reduced and then asserted canonical. That gives
  x mod n.
- r < n, so x mod n == r exactly when x == r, or x == r + n with r + n < p. That is libsecp's test (`xr`, then
  `xr + n` when `xr < p - n`).

The x(R) ≥ n case is therefore covered, and the case r + n ≥ p cannot arise.

### Kind 1 (BIP340): `schnorrsig/main_impl.h` hook

What libsecp refuses before the hook:
- `rx` ≥ p (`fe_set_b32_limit`).
- s ≥ n (overflow).
- A pubkey that fails to load. `xonly_pubkey_load` gives P with even y.

**libsecp computes e itself**, from sig64[0..32], msg and P.x, then negates it. The hook receives (s, −e, P, rx)
after that, so the prover has no influence on the challenge. s = 0 is legal in libsecp. Both s = 0 and e = 0 lead to
the identity, which returns 2 here and 0 in libsecp.

`accept_r` kind 1 (:41) requires bytes(x(R)) == bytes(rx) and y(R) even. Both values are canonical: `as_le_bytes`
asserts it, and `hz_fe_limbs` normalizes rx, which is already < p. libsecp checks `!fe_is_odd(r.y) &&
fe_equal(rx, r.x)`, so the two agree.

### Kinds 3 and 4 (BIP341 tweak check): `extrakeys/main_impl.h` hook

libsecp loads P first (patch 67-69, unchanged ordering). The hook runs only when the tweak does not overflow,
`tweaked_pubkey32` < p, and parity ∈ {0, 1}. Each excluded input falls through to libsecp's own code, which returns 0:
- An overflowing tweak fails `tweak_add_helper`.
- A memcmp against canonical x(Q) can never match bytes ≥ p.
- `fe_is_odd(..) == parity` can never hold for a parity outside {0, 1}.

Inside the hook the kind is 3 + parity, with u1 = t (reduced, t = 0 allowed), u2 = 1 and base P. When Q = P + t·G is
the identity the hook returns 2, and libsecp returns 0 on `gej_is_infinity`. Otherwise `accept_r` kinds 3 and 4 (:42)
compare x and the parity of y, which is the memcmp plus the parity test. They agree.

### Point decompression (HAZYNC_LIFTX_OVM, patch 43-53; `edits.py:41-46`)

This hook is always compiled in (`build.rs:43`). It sends x³ + 7 to `hz_fe_sqrt` after normalizing it, so the
`from_be_bytes` panic cannot be reached.

OpenVM's `sqrt` has three outcomes:
- A square: the hinted root is asserted reduced and checked by squaring.
- A non-square: the hint is checked as √(a·non_qr). The non-QR itself is checked by Euler's criterion and asserted
  reduced.
- A dishonest hint: an infinite loop, so no proof is produced. That is a liveness problem, not a soundness one.

a = 0 skips the hint. It cannot occur anyway, because secp256k1 has no point of order 2.

`to_be_bytes` asserts reduced, so `fe_set_b32_limit(y)` always succeeds on a square, and `ret` matches libsecp's
`fe_sqrt` result. The parity fix-up afterwards is libsecp's own code. When the input is not a square, y is set to 0
instead of libsecp's unspecified value, but every caller (`eckey_pubkey_parse` for the compressed form, and
`xonly_pubkey_parse`) checks `ret` first. They agree.

### MSM exactness (`msm_ovm.rs`)

- Zero scalars and identity bases are handled.
- Equal-x additions are routed to the identity or a doubling (:80-85), and `add_ne` runs only on distinct x.
- The accumulators are doubled only while non-identity, and there is no 2-torsion.
- Signed-digit windows are bounded: Straus uses ≤ 65 windows with MAXW = 65, and Pippenger uses c ≤ 15.
- Scalars are read as raw bytes, but the direct path asserts them reduced (:69). A scalar off by a multiple of n would
  still give the same point.

I found no input where the MSM differs from Σ sᵢ·Pᵢ.

## Findings (ranked)

### F1 (low, completeness / griefing, not the direct path): a hinted invalid signature flips CHECKSIG to true, and finish() then marks a VALID block invalid

Evidence: `batch_ecdsa_ovm.rs:67-86` returns 1 for any tuple whose hint is well-formed (R on the curve, not the
identity, `accept_r` holds), whether or not the signature is valid. `main.rs:2097` then sets `all_valid = false` when
the batch fails, and `agg_lite.rs:544` / `main.rs:2323` turn that into `block_valid = false`.

Scenario: a consensus-valid block spends with `<invalid non-empty sig> <pk> CHECKSIG NOT` (NULLFAIL is policy only),
or in tapscript `CHECKSIG` with an empty signature goes another way. The prover supplies a hint for that signature:
- For ECDSA it is any R with x(R) mod n = r.
- For BIP340 it is any even-y R with x = r.

The script then takes the "valid" branch, and the batch equation fails with overwhelming probability, so the block is
proven *invalid*. A prover cannot obtain the opposite outcome (an invalid block proven valid): that would need
Σ zᵢ·(u1ᵢG + u2ᵢQᵢ − Rᵢ) = O with a nonzero term, at about 2⁻¹²⁸ per attempt with 128-bit Fiat-Shamir weights.

The impact depends on whether `block_valid = false` is ever *trusted* (for example, shown as "block X proven invalid"),
or only stops the chain proof (a liveness problem the prover could cause anyway by not proving). Confidence: high on the
mechanism, unknown on consumption.

Fix options: document that a chunk proof with `all_valid = false` is not evidence of invalidity; or have the host never
hint a tuple that collect mode marked as failing.

### F2 (informational): collect mode and the fallback counter are prover-chosen and not enforced

- `main.rs:1925`: `h.sig_collect` comes from the hint stream. In collect mode every call returns 0 (:57-61), libsecp
  decides, and `finish` returns true (:91). That is sound, only slower.
- `FALLBACK` is only logged (:127). A prover can push any check onto libsecp (a well-formed hint flag with a bad R,
  :75-79) or onto the direct path (flag ≠ 1). Each of those paths is exact, so this costs cycles only.

No action is needed beyond keeping the comment true: if `finish` ever gains a "fallback must be 0" assert, that would
change completeness, not soundness.

### F3 (informational, invariant to keep): a verification after finish() would be unchecked

`finish` takes `DEFERRED` (:90). Any hinted call that ran after it would be pushed into a fresh vector that nothing
checks: return 1 with no verification, which would be a forgery.

Today there are no signature checks after `finish` in `chunk_prove` (:2097, then commit). In mode 10 every case calls
`install`, and with `sig == 2` it calls `finish` per case (:2601-2617). Hints exist only when sig = 2, so modes 0 and 1
never defer anything.

Suggested hardening: set `HINTS` to empty (or a `FINISHED` flag) inside `finish`, so that any later call takes the
direct path.

### F4 (informational): the OpenVM assumptions this conclusion relies on

(a) `ISEQ_MOD` (`eq_impl`, used by `assert_reduced` on zkvm) constrains both operands to be reduced. Without it:
`as_le_bytes` could expose x + p, which flips the y parity for kinds 1/3/4 and shifts x mod n for kind 0. The sqrt root
could be non-canonical, which makes `set_b32_limit` fail and a valid key refused. The equal-x test in `add_into` could
lie.

(b) The `add_ne` and `double` outputs are constrained outside the documented unconstrained cases.

Both are OpenVM v2.1.0 guarantees, and I did not audit them in the circuits. A non-canonical output would make the
proof fail (`assert_reduced`); it cannot change a verdict. So (a) is the load-bearing one.

## Differential tests that would settle the remaining doubts

Run the hook in the guest (or on the host through batch-test, which uses OpenVM's host implementations; better still
under `openvm` execution, so that the `assert_reduced` / `eq_impl` paths run as on zkvm). For each case, compare the
patched libsecp with no hints (the direct path) against pristine v0.5.1 on the host.

1. **ECDSA, x(R) ∈ [n, p).** Pick k with x(kG) ≥ n (about 2⁻¹²⁸ of points, so search, or use a known vector such as
   Core's `script_tests` "r + n" cases, or build it from k·G for small k). Set r = x − n, build a valid signature, and
   expect 1. Then set r = x (≥ n, which parsing rejects) and expect a parse failure. Then perturb r by 1 and expect 2.
2. **ECDSA, u1 = 0 (e ≡ 0 mod n, including e = n written as a 32-byte digest).** Expect libsecp's verdict both for a
   valid (r, s) and for an invalid one.
3. **ECDSA, R = identity.** Choose Q = −(u1/u2)·G, i.e. d = −e/r mod n, so that u1·G + u2·Q = O. Expect 2 and 0.
4. **ECDSA, u1·G == ±u2·Q** (the equal-x branches of `add_into` inside Straus): d = ±e/r. Covers both the doubling
   and the cancellation.
5. **BIP340, s = 0; e = 0** (search the message so that e = 0 is impossible, so build s·G = e·P instead). **R with odd
   y but the right x; rx = p − 1; rx ≥ p; s = n − 1; s ≥ n.** Expect libsecp's result in each case.
6. **BIP341 tweak:** t = 0; t = n − 1; t ≥ n; t with t·G = −P (identity); `tweaked_pubkey32` ≥ p; parity 2 and −1;
   correct x with wrong parity; correct parity with x off by one.
7. **Decompression:** x with x³ + 7 a non-square (expect parse failure); x = p − 1; x ≥ p (expect parse failure in
   libsecp before the hook); the 0x06/0x07 hybrid forms with the wrong parity.
8. **Mode 10, sig modes 0 / 1 / 2 on Core's `script_tests.json` and `tx_valid` / `tx_invalid`**, including the NOT
   CHECKSIG / NULLFAIL-off vectors. Expect identical codes for modes 0 and 1 against Core. For mode 2 with hints only
   for valid signatures, also expect identical codes.
9. **F1 reproducer:** a NOT CHECKSIG script with an invalid signature plus a hand-made hint. This documents that the
   result is −2000 (batch failed) rather than 1, which pins the completeness behaviour.
10. **Random sweep:** 10⁵ random (valid, then one-bit-perturbed) signatures of each kind through the direct path
    against host libsecp. Count the branches reached in `add_into` (as `msm-test/build.rs` does) so that the equal-x
    branches are seen to be exercised.
