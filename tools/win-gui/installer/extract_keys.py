#!/usr/bin/env python3
"""extract_keys.py <hazync-keys-*.tar.gz> <dest dir>: unpack an engine image's key tarball for the installer, after
checking its members (Fable f3 #12, 30.11.2026).

windows-installer.yml used to run `tar -xzf` on the release's key tarball before anything had looked inside it; the
member check lived only in release-sign.yml's sign job, which runs later. This applies the sign job's rules first:
the members are exactly the seven key files, each once, regular files, plain names (no ./, no .., no /, no \\, no
links, no devices), and nothing else. Then it writes each file itself (never tarfile.extract), so what lands in
<dest dir> is those seven names and no other path. The rules are release-sign.yml's KEYFILES check and
scripts/pack-keys.sh's layout; change all three together.

Exit 0 and one line per file on success; exit 1 with the reason, writing nothing, on any refusal.
"""
import hashlib
import os
import sys
import tarfile

KEYFILES = {"sdk.pk", "agg.vk", "openvm.toml", "guest.vmexe", "baseline.json", "image.json", "vk.bin"}


def main(argv):
    if len(argv) != 3:
        print(f"usage: {argv[0]} <keys.tar.gz> <dest dir>", file=sys.stderr)
        return 2
    src, dest = argv[1], argv[2]
    try:
        with tarfile.open(src, "r:gz") as t:
            ms = t.getmembers()
            names = [m.name for m in ms]
            odd = [m.name for m in ms if not m.isreg() or m.name not in KEYFILES]
            if odd or len(names) != len(set(names)) or set(names) != KEYFILES:
                print(f"::error::{src}: members must be exactly the key files, each once, plain names, regular files "
                      f"(odd: {odd[:3]}, {len(names)} members)")
                return 1
            data = {m.name: t.extractfile(m).read() for m in ms}
    except (OSError, KeyError, ValueError, tarfile.TarError) as e:
        print(f"::error::{src}: {e!r}")
        return 1
    if any(len(b) == 0 for b in data.values()):
        print(f"::error::{src}: an empty key file")
        return 1
    os.makedirs(dest, exist_ok=True)
    there = [n for n in sorted(data) if os.path.lexists(os.path.join(dest, n))]
    if there:
        print(f"::error::{dest} already holds {there}: refusing to overwrite")
        return 1
    for name in sorted(data):
        path = os.path.join(dest, name)
        with open(path, "xb") as f:
            f.write(data[name])
        print(f"{name} {hashlib.sha256(data[name]).hexdigest()} {len(data[name])}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
