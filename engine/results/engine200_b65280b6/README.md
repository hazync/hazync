# engine200 under the freeze candidate's core image b65280b6 (01.12.2026)

The engine chain's proof of mainnet 1..200 proved again by the core image of engine/openvm after hazync#793
(b65280b6ca504eded846fcae266a0ea463841f05930176de879d020f5d695bb2, key pin 550a26cf...): the replacement for
swiftsync-verify/tests/data/engine200's proof, which is still the older image c7fe0eb8 (keys-ch). Staged here, NOT
swapped in yet: the swap is a freeze step with a cascade (below), to go through first.

## How it was made

`engine/scripts/pod/engine200.py` on hazync-coord (`--card "NVIDIA A40" --budget-usd 3 --minutes 240`): one A40 pod at
$0.59/hr, the release CUDA hzengine (reproduce/hzengine.expected, 5c055f58...), the core keys of the S1 container
build of 08f9e2fe (reproduce/engine-ids.expected), the product host of the merge round (reproduce/host.expected,
e16e8289...), prover/testdata/libzync/mainnet's blocks. The product host's `libzync-prove-range 1 200 <blocks>
genesis`: **rc 0, 2,887 s** (times.tsv: per block); harvested (sha-checked), the pod released, about $0.48.
Then here: `hzengine wasm-inputs --dir <keys> --proof chain/block_200.ovm` (the release CPU hzengine): native verify
true, the flipped-byte control refused.

| file | sha256 |
|---|---|
| proof.hze | 3ac9b37f2b16750239ff9ace6425b456f5ee5c26931d044c756bd742d061d98b |
| vk.bin | 550a26cfe07426f174e07487a736d664f4bf469ea9554b3068c9538e00ade753 (= vk.sha256, the core key pin) |
| image_id | b65280b6ca504eded846fcae266a0ea463841f05930176de879d020f5d695bb2 |

**The product host's smoke on it** (reproduce/host-release.sh's commands, the e16e8289 host, this vk.bin and pin):
method-id b65280b6...; prep 1..200 from genesis; `verify-any proof.hze 1 --check-end` → RANGE-OK lo=1 hi=200 ...
image=b65280b6... anchored=1 end=board; a proof byte flipped → "forged, tampered or corrupt".

**history.bin is byte-identical** to the fixture's (133bcec0...): it is the chain's data, not the image's. So the
fixture's coin, trie and journey facts (coin_*.json, trie_*.json, journey_*.json) do not change.

## The swap (a freeze step; not done)

Files that name the old core image c7fe0eb8 or its pin b5b94f9c (`git grep`, 01.12.2026, history docs left out):

1. **The fixture and its copy:** swiftsync-verify/tests/data/engine200/{proof.hze, vk.bin, vk.sha256, image_id};
   swiftsync-verify/vectors/mainnet_1_200_engine.{hze, vk, image_id, sspf} and the tampered variants made from them
   (*_flipped, *_length_past_end, *_trailing_byte, *_truncated), manifest.json.
2. **Recorded test outputs** to re-run: swiftsync-verify/test.out, swiftsync-verify-ffi/test.out,
   scripts/libzync/assume_check_200.out, zapps/assume/test-assume.out, zapps/deposit/test_deposit.out,
   zapps/liveness/vectors/run.out, zapps/statement/test_statement.out.
3. **zAPP fixtures made against the OLD core proof** (their own proofs bind c7fe0eb8, and they were made by older zAPP
   images too, e.g. utreexo 340f6675): zapps/hints (tests/engine.rs, test.sh, scripts/libzync/hints_verify_test.sh),
   zapps/utreexo (tests/data/engine, tests/engine.rs, verdict_paths.rs, fuzz, README, test.sh), zapps/statement
   (src/lib.rs's example text, fuzz corpus). Two ways:
   - **(a) keep them on the old proof**: move today's engine200 to e.g. tests/data/engine200-ch and point these tests
     there; they test the verifier code under their own pinned keys, which does not need the release image. Cheap.
   - **(b) re-prove them** over the new core proof (zAPP proofs on a pod each). Only needed if a release step
     verifies them with a verifier's built-in records.
   My recommendation: (a) now; (b) only where release.sh / release-sign.yml needs a zAPP proof under the published
   images (the engine gate fixtures, engine/gpu-gate, are made from the frozen images anyway).
4. **Then the built-in records:** the verifiers' embedded core record (and each zAPP verifier's own), the Windows app's
   CANONICAL_ENGINE_VK_PIN (550a26cf...), reproduce/engine-release.tsv (which images the release publishes: a
   release-contents decision), reproduce/verifiers.expected re-recorded.
