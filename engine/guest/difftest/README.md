# difftest: the engine's direct signature path against unmodified libsecp256k1 v0.5.1

Review round 4, plan item 8 (../../reviews/round4/PLAN.md). On the engine, a signature check with no valid hint is
decided by batch_ecdsa_ovm.rs (u1·G + u2·Q, then accept_r), called from libsecp through secp-0201's hooks. This test
runs the same inputs through two libraries linked into one binary and requires every answer to be equal:

- ENGINE: libsecp v0.5.1 + the SHIPPED secp-0201-openvm-batch-liftx.patch + secp-0202-sha-openvm-native.patch (as
  base.sh applies them), with engine/guest/build.rs's defines (HAZYNC_BATCH_ECDSA, HAZYNC_LIFTX_OVM, HAZYNC_SHA_OVM,
  ECMULT_WINDOW_SIZE 15, ECMULT_GEN_KB 22) and USE_FORCE_WIDEMUL_INT64 (the riscv32 guest's 8 x u32 scalar limbs, the
  layout the hooks pass). Its hooks are answered by the SHIPPED ../batch_ecdsa_ovm.rs + ../msm_ovm.rs and the
  hz_fe_sqrt text from ../edits.py, compiled natively on OpenVM's own k256 / ecc / algebra guest crates (their host
  implementations). No hints are installed, so every hook call takes the direct path.
- PRISTINE: libsecp v0.5.1, commit 642c885b6102725e25623738529895a95addc4f4, checked out from git objects into a fresh
  directory (build.rs asserts the commit and an empty `git status`), no patches, library-default configuration; its
  symbols are renamed `pristine_*` so both link.

Compared per case: ECDSA = key parse, compact signature parse, verify, normalise, verify after normalise (Core
normalises; high s reaches the hook only that way); BIP340 = x-only key parse, schnorrsig_verify; BIP341 = x-only key
parse, xonly_pubkey_tweak_add_check. The table also counts what the hook answered (none = not reached, 0 = fallback to
libsecp, 1 / 2 = decided directly) and checks every crafted case against what its construction intends (an "intent"
error means the corpus, not the engine, is wrong).

What is substituted (build.rs, src/main.rs), and nothing else:
1. OpenVM's `Sqrt` is a hinted operation with no host implementation (`unimplemented!()` off the zkVM): in hz_fe_sqrt's
   text `x.sqrt()` becomes `host_sqrt(&x)` = a^((p+1)/4) on OpenVM's Fq, Some iff its square is a.
2. OpenVM's SHA-256 extension (`zkvm_sha256_impl`, secp-0202) is RustCrypto's FIPS 180-4 compression on the same
   native-word state.
3. `env::log` / `sha2` come from batch-test's host shims (only `finish`, not called here, uses them).
4. `#[no_mangle]` on hazync_batch_defer / hz_fe_sqrt moves to counting wrappers that call the shipped functions.
Not covered natively: the zkVM circuit's behaviour (what is constrained). This checks the code's decisions.

Controls (must FAIL to agree; the run fails if one does not): copies of batch_ecdsa_ovm.rs with one line of accept_r
broken: ECDSA without the r + n case, BIP340 without the even-y test, BIP341 without the parity test.

Run (laptop, no zkVM, no GPU; deterministic):

    cargo run --release -- [--scale 600] [--seed 0x48415a594e430004] [--jobs N] [--no-controls]

The libsecp objects come from $HZ_SECP_REPO, else ~/.cache/hz-libzync-base/secp256k1's git objects (its working tree
is patched and is NOT used), else a clone of github.com/bitcoin-core/secp256k1. Results: RESULTS.md.
