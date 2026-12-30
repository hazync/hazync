# Hazync — security review & status

## Reporting a vulnerability

Report it privately through GitHub's private vulnerability reporting:
<https://github.com/hazync/hazync/security/advisories/new> (the **Security** tab, then **Report a
vulnerability**). A report there is visible only to you and the maintainers. Conduct reports under
[`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md) may use the same form. Please do not open a public issue for a
way to make an invalid block prove valid.

**No commissioned professional audit has happened.** The findings so far come from our own cold review rounds
(fresh reviewers given the code, not the author's conclusions). We fix what is found, retest, and record it in the
open: the status below, the round-by-round record in [`docs/libzync/LIBZYNC.md`](docs/libzync/LIBZYNC.md) §5.
**Independent review is explicitly invited**; if you find a way to make an invalid block prove valid, that is the
finding that matters most.

This page covers the **Hazync engine** (v1.0.0-beta.1 and later): Hazync's prover running on **OpenVM v2.1.0**,
which replaced RISC Zero on 26.11.2026. The chain is proved again from genesis on it. The published images and their
pinned keys are [`reproduce/engine-release.tsv`](reproduce/engine-release.tsv); the core mainnet image is `f59101e1`
under key `69ed5f10` (since v1.0.0-beta.3). What a proof rests on is set out in [`docs/SOUNDNESS.md`](docs/SOUNDNESS.md), what the verifier
checks and what its verdicts mean in [`engine/VERIFIER.md`](engine/VERIFIER.md), and how to review it in
[`docs/EXTERNAL_REVIEW.md`](docs/EXTERNAL_REVIEW.md).

The property that makes this worth reviewing: the prover runs **real Bitcoin Core v28 consensus code**
(`interpreter.cpp`, `SignatureHash`, `CheckTransaction`, merkle, PoW and retarget) and libsecp256k1 0.5.1 inside the
zkVM, so there is no reimplementation of script validation to diverge from Core. What is NOT Core's code, and is
therefore where a soundness bug is most likely: the batch check of each chunk's signature equations, the block-level
rules the aggregate applies from the chunks' facts, the coin log, the counting trie and the joins, and, new with the
engine, the layer that runs all of this on OpenVM ([`engine/REVIEW_SCOPE.md`](engine/REVIEW_SCOPE.md): 1,616 lines
plus 382 lines of patches). [`docs/libzync/LIBZYNC.md`](docs/libzync/LIBZYNC.md) §6 says exactly who decides what,
and [`docs/libzync/CONSENSUS_RULES.md`](docs/libzync/CONSENSUS_RULES.md) goes through Core's rules one by one.

## Supported versions

| release | engine | status |
|---|---|---|
| v1.0.1 (latest full release) | the engine, OpenVM v2.1.0, core image `f59101e1` ([`reproduce/engine-release.tsv`](reproduce/engine-release.tsv)) | supported; the public chain is proved from genesis under this image |
| v0.27.1 (last RISC Zero release) | libzync on RISC Zero, image `46666b6f` ([`reproduce/LIBZYNC_IDS`](reproduce/LIBZYNC_IDS)), RISC Zero 3.1.0 | supported for verifying RISC Zero proofs only; RISC Zero proving stopped on 26.11.2026 |
| v0.24.0 to v0.27.0 | libzync on RISC Zero, images `8888d59c` / `46666b6f`, RISC Zero 3.1.0 | not maintained; use v0.27.1 to verify their proofs |
| v0.23.0 | libzync on RISC Zero, image `863c9ce3`, RISC Zero 3.0.5 | **withdrawn**: do not deploy; 3.1.0 verifiers refuse its proofs |
| v0.22.1 and earlier | the first design, image `37987b85` (since v0.21.0) | not maintained; v0.22.1 still verifies its proofs |

## Verifying releases

Each release carries a PGP-signed `SHA256SUMS.txt` (signed in CI by the release-signing workflow). From v0.25.0
its first line names what it is for, `# hazync <tag> commit <sha> image <id>`, and the signature covers that line
too: check that the tag is the one you downloaded and the image is the one the release notes publish. Before
signing, the workflow checks that every host and verifier carries that image, and a re-sign may not change a
hash that was already signed. The
maintainer key is:

```
defenwycke <defenwycke@icloud.com>
777FE81F 8CC077FD 3D08055E 852C2B31 90F5B928
```

From a release's assets, download the binary **keeping its asset filename** (here the verifier, `hazync-verify-x86_64-linux-gnu`) plus `SHA256SUMS.txt` and `SHA256SUMS.txt.asc`, then. A pre-release is not `latest`, so name its tag in the links:

```bash
command -v gpg || sudo apt install -y gnupg   # a minimal Ubuntu (container, cloud image) has no gpg; as root, drop sudo
TAG=v1.0.0-beta.3
curl -LO https://github.com/hazync/hazync/releases/download/$TAG/hazync-verify-x86_64-linux-gnu
curl -LO https://github.com/hazync/hazync/releases/download/$TAG/SHA256SUMS.txt
curl -LO https://github.com/hazync/hazync/releases/download/$TAG/SHA256SUMS.txt.asc
curl -s https://github.com/defenwycke.gpg | gpg --import   # the key, from the account that publishes
                                                           # the releases (see "second source" below)
gpg --verify SHA256SUMS.txt.asc SHA256SUMS.txt   # must report a GOOD signature from the key above
sha256sum -c --ignore-missing SHA256SUMS.txt      # → hazync-verify-x86_64-linux-gnu: OK
```

**The second source is `https://github.com/defenwycke.gpg`.** A fingerprint published in the same
repository you are auditing is not independent evidence — anyone who could alter the releases could
alter this file. GitHub serves the maintainer's key from the *account* the releases come from, which is
a different system with a different compromise path, so agreement between the two is worth something.
Fetching it is also the whole import step above; `gpg --recv-keys 852C2B3190F5B928` from a keyserver
works too and is a third, independent source.

Whichever you use, the fingerprint must be:

```
777FE81F 8CC077FD 3D08055E 852C2B31 90F5B928
```

**The key expires 2028-04-25.** After that, signatures on releases made before then still verify but
`gpg` reports the key as expired — that is the key's lifetime ending, not evidence of tampering.

**The Windows app's Update button pins this key.** It checks `SHA256SUMS.txt.asc` against the key above, compiled
into the app (`tools/win-gui/appupdate.py`), and refuses any other signer, any signature made after 2028-04-25, and
any release not newer than the installed one. So rotating or replacing the release key means every installed app
fails closed: it will not update itself until the person installs a release carrying the new key by hand. Plan the
rotation before 2028-04-25, and say so in the release notes of the last release signed by this key. What I do if
the key leaks is in [`docs/KEY_COMPROMISE.md`](docs/KEY_COMPROMISE.md).

**`gpg` will also warn that the key "is not certified with a trusted signature".** That is expected and
is not a problem with the signature: it means *you* have not personally signed this key, which nobody
has on a fresh keyring. What matters is the `Good signature` line and that the fingerprint matches the
one above. If you want the warning to go away, sign the key locally (`gpg --lsign-key
852C2B3190F5B928`) — but check the fingerprint against a second source first, because that is the step
the warning is asking you to think about.

`--ignore-missing` matters: the manifest covers **every** published asset (in v1.0.0-beta.1, 49 of them: the
Linux and Windows hosts, the engine (hzengine) for Linux and Windows on CPU and CUDA, the x86-64 and aarch64
verifiers, every zyncAPP's CLI and browser module, the key files of each published image, the Windows installer, the
worker and the scripts; `scripts/release-assets.txt` is the list), so a plain
`sha256sum -c` reports `FAILED open or read` and exits non-zero for each one you didn't download. That is the
command complaining about a missing file, not about a bad checksum — but it looks alarming, so use the flag and
check only what you fetched. (The flag cannot tell you that the file you meant to check is absent; to catch that
too, pipe only the lines you want to `sha256sum -c -`, as [`CONTRIBUTING.md`](CONTRIBUTING.md) does.)

(If you saved a binary under another name, `sha256sum -c` won't find it — either keep the asset filename as above, or run `sha256sum <file>` and compare the digest to the matching line in `SHA256SUMS.txt` by eye.)

A good signature plus a matching checksum means the binary is the maintainer's published build. Note
that the *stronger* guarantee is reproducibility, not the signature: anyone can rebuild the guest and
confirm its image id and key pin match the published ones in `reproduce/engine-release.tsv` (rebuilt by
`reproduce/engine-ids.sh` in `reproduce/engine.Dockerfile`; CI rebuilds and compares them), and any proof verifies
against that image and key regardless of who built the prover. The verifiers, hzengine, the Linux host and the
browser modules rebuild byte for byte too (`reproduce/*.expected`). The
signature adds provenance on top of that.

## Status

**No commissioned professional audit has happened, and no external audit of the engine or libzync.** That is the
first thing wanted before anyone relies on a proof for money.

- **The proof system beneath it.** The engine is **OpenVM v2.1.0** (STARK backend, about 100 bits of security for
  every key of the published images by stark-backend's own calculator: `engine/results/security_params`). OpenVM's
  own audits cover earlier versions; whether they hold for v2.1.0's changes since is asked of OpenVM and is a gate
  for 1.0.0 ([`engine/RELEASE_PLAN.md`](engine/RELEASE_PLAN.md)). None of our patches to OpenVM touches a
  constraint, a key or a verifier check ([`engine/OPENVM_PATCHES.md`](engine/OPENVM_PATCHES.md)). An OpenVM key must
  be pinned: the image id does not bind it, so every verifier checks the key against the published SHA-256.
- **Review so far.** Five cold review rounds of the engine code (27-29.11.2026, [`engine/reviews/`](engine/reviews/))
  and a further independent round (30.11.2026), each finding assessed and fixed or recorded. Round 1 found and fixed
  a batch-signature forgery introduced by the port; round 4 found and fixed a binding hole in how proofs of proofs
  are checked (details are withheld until the upstream disclosure is complete); round 5 found no way to prove a false
  statement or get a false CURRENT. The product code the engine runs had fifteen rounds before it:
  [`docs/libzync/LIBZYNC.md`](docs/libzync/LIBZYNC.md) §5. More rounds run during the beta.
- **Testing.** Core's own script and transaction vectors run identically on the engine and the previous prover
  (`engine/results/core_vectors`); the same blocks give the same results on both (edge blocks, a rig of blocks built
  to hit each rule); every tampered proof, key, journal and handover tried is refused; the release itself proves real
  blocks on real Linux and Windows GPUs before it is published. A long fuzz campaign runs on the released code.
- **Known limits.** [`docs/libzync/LIBZYNC.md`](docs/libzync/LIBZYNC.md) §7 and [`engine/VERIFIER.md`](engine/VERIFIER.md).

## Where an hour of review is worth most

1. The batch signature check on OpenVM's secp256k1 extension (`engine/guest/batch_ecdsa_ovm.rs`, `msm_ovm.rs` and
   the lift-x patch): a hint that makes an invalid signature pass, or the edge cases of x = r + n.
2. The compat layer that runs the guest on OpenVM (`engine/platform`): that verifying a proof inside the guest binds
   exactly the proof it names, and that the committed journal is what the public values say.
3. The aggregate's block rules from chunk facts: fees, weight, sigops, BIP30/34/68, and that every input is covered
   exactly once.
4. The coin log and the counting trie ([`docs/libzync/COINLOG.md`](docs/libzync/COINLOG.md)), and node format 2: a
   missing or spent coin that opens as unspent, or a trie fact that verifies with the wrong answer.
5. Joins and handovers ([`engine/HANDOVER.md`](engine/HANDOVER.md)): two proofs joined that do not meet, or a
   handover that changes what a chain states.
6. The verifiers (`engine/verify-core`, `swiftsync-verify`, each zyncAPP's verify, their WASM builds): a proof
   accepted that does not say what the verdict claims, or a key accepted that is not the pinned one.

[`engine/REVIEW_SCOPE.md`](engine/REVIEW_SCOPE.md) maps every engine file on the soundness path.

The first design's review record (before 1.0: the original CORE guest `37987b85`, audit rounds 1-11 and its status table) is kept in
[`docs/history/SECURITY_CORE.md`](docs/history/SECURITY_CORE.md) and
[`docs/history/SECURITY_AUDIT_LOG.md`](docs/history/SECURITY_AUDIT_LOG.md).
