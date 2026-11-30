# If the release key leaks

What I do if the release signing key is lost, leaked, or might have been. Written 30.11.2026 (Fable review f3 #14).

## The key and where it is trusted

One OpenPGP key (Ed25519) signs both Hazync's and Ghost's releases:

```
777FE81F 8CC077FD 3D08055E 852C2B31 90F5B928   (expires 25.04.2028)
```

The private key exists in three places:

| where | who can use it |
|---|---|
| hazync/hazync, environment `release` (GPG_PRIVATE_KEY, GPG_PASSPHRASE) | only the `sign` job of `.github/workflows/release-sign.yml`, on a `v*` tag or main, after I approve the run |
| bitcoin-ghost/ghost, repository secrets of the same names | Ghost's release workflows |
| my own keyring | me |

The key is trusted, with no way to withdraw that trust remotely, by:

- **the Hazync Windows app's updater** (`tools/win-gui/appupdate.py`): the public key is compiled in and is the only
  signer it accepts, until 25.04.2028. There is no revocation check. If the key is compromised, every installed app
  keeps trusting it.
- **Ghost's updater and installer** (`scripts/ghost-auto-update.sh`, `scripts/install-node.sh` in bitcoin-ghost/ghost):
  pinned by fingerprint.
- **people who verify by hand**, following SECURITY.md (GitHub's `defenwycke.gpg`, keyservers).

It is also the **encryption recipient of the offsite copies of the sponsor signing identities**
(`coordinator/deploy/hazync-offsite-keys.service`): whoever holds the private key can decrypt those copies.

## What a leak lets someone do

With the key alone, an attacker can sign a manifest, but the updaters only fetch from this repository's releases over
TLS. To get a signed bad build onto an installed app they also need to publish a release here (write access to
hazync/hazync, or my GitHub account), or to sit in the network path and break TLS. With the key and my GitHub
account, they can ship a signed update to every installed app. So the key and the account are protected together,
and I treat a leak of either as possibly both.

Proofs are not affected: a proof verifies against a published image id and key pin, whoever built the binary. The
reproducible builds (`reproduce/`) let anyone check a binary without the signature.

## The steps, in order

1. **Stop signing.** Delete the two secrets from hazync/hazync's `release` environment and from bitcoin-ghost/ghost,
   and disable the release workflows in both repositories (Actions → the workflow → Disable). If my GitHub account
   might be affected, change its password, revoke its sessions and tokens, and check its SSH and GPG keys first.
2. **Revoke the key.** gpg wrote a revocation certificate when the key was made
   (`~/.gnupg/openpgp-revocs.d/777FE81F8CC077FD3D08055E852C2B3190F5B928.rev`; I keep a copy offline, since the
   laptop might be what was compromised). Remove the `:` that gpg puts in front of its armour line, then
   `gpg --import <file>`, `gpg --send-keys 852C2B3190F5B928`, and replace the key on my GitHub account with the revoked
   one, so `defenwycke.gpg` shows the revocation.
3. **Find what was signed.** For each release of both projects since the earliest moment the key could have leaked,
   compare every asset with the reproducible records (`reproduce/*.expected`, the image ids in the manifest's first
   line). An asset that does not match comes off the release, and I say which one.
4. **Tell people.** A notice at the top of SECURITY.md and of the README, in the release notes of the latest release,
   and in a post: what happened, from when, which releases I checked, and that the Windows app and Ghost's updater
   must be reinstalled by hand (step 6).
5. **Make a new key** and publish its fingerprint in two independent places (this repository and my GitHub account,
   plus keyservers). Put it in the `release` environment only. Whether Ghost moves to the same new key or its own
   is a decision for that day.
6. **Ship the installed apps a new key.** An installed app will refuse any release signed by the new key, and keeps
   trusting the old one until it expires. The only remedy today is a reinstall by hand from a release verified against
   the new key, which step 4 asks people to do.
7. **Re-encrypt the offsite copies.** Re-encrypt the sponsor identities to the new key, delete the old copies, and
   treat the identities themselves as exposed (the old key decrypts the old copies): rotate them and the storage keys
   in that bundle.

## What would make step 6 better (not done)

The updaters trust exactly one key, compiled in, so a compromise cannot be fixed remotely. A future app version should
accept a short list of keys: the current one plus a backup key kept offline, which is never used except to sign a
statement that retires the current one. Moving to that takes one release signed by today's key that ships the new
updater. I plan it together with the separate Hazync key, so installed apps move over without a reinstall.
