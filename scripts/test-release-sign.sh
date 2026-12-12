#!/usr/bin/env bash
# The release signature is bound to the tag and cannot be laundered (review 11-12, release #2).
#
# Runs the two key-holding steps of .github/workflows/release-sign.yml, taken from the YAML itself, on synthetic
# release assets with a throwaway GPG key and a stub `gh`:
#   - a correct set signs, and the manifest names the tag, the tag's commit and its image;
#   - (the engine release, 28.11.2026) a key tarball that is not its record (image.json's id, vk.bin's pin), a core
#     verifier without the core image or without the core key pin (review round 5), a Windows zip without exactly one hzengine.exe, an installer that is not one, and
#     a tag with no reproduce/engine-release.tsv are refused. The records here are synthetic (the real ones come with
#     the Stage 4 freeze);
#   - key tarballs made by the real packer (scripts/pack-keys.sh, what package-release.sh and engine-ids.sh use) are
#     accepted, byte-identical whatever the files' mode and time, and the packer refuses a directory short of a key file;
#   - a re-sign over unchanged assets passes; a re-sign after an asset was swapped is refused; a release whose
#     existing manifest does not verify is refused.
#
#   scripts/test-release-sign.sh                      # must PASS
#   scripts/test-release-sign.sh --control            # the same steps with the three checks cut out: MUST FAIL
#   scripts/test-release-sign.sh --workflow <file>    # another copy of the workflow
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
WF=.github/workflows/release-sign.yml; CONTROL=0
case "${1:-}" in
  --control)  CONTROL=1 ;;
  --workflow) WF=$2 ;;
esac
command -v gpg >/dev/null || { echo "SKIP: no gpg"; exit 0; }
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
fails=0
check() { if [ "$1" = 1 ]; then echo "  ok   $2"; else echo "  FAIL $2"; fails=$((fails+1)); fi; }

step() {   # step <job> <name> -> the step's run script
    python3 - "$WF" "$1" "$2" <<'PY'
import sys, yaml
d = yaml.safe_load(open(sys.argv[1]))
for st in d["jobs"][sys.argv[2]]["steps"]:
    if st.get("name") == sys.argv[3]:
        print(st["run"]); break
else:
    sys.exit(f"no step {sys.argv[3]!r}")
PY
}
WRITE=$(step sign "Write SHA256SUMS over the binaries") || exit 1
SIGN=$(step sign "PGP-sign SHA256SUMS") || exit 1
if [ "$CONTROL" = 1 ]; then
    # the steps as they were before the review: the image check, the binding and the re-sign guard taken out
    WRITE=$(python3 -c '
import sys; s = sys.stdin.read()
i = s.index("# EVERY HOST AND VERIFIER"); j = s.index("sha256sum $bins; } > ../SHA256SUMS.txt") + len("sha256sum $bins; } > ../SHA256SUMS.txt")
print(s[:i] + "sha256sum $bins > ../SHA256SUMS.txt" + s[j:])' <<< "$WRITE") || exit 1
    SIGN=$(python3 -c '
import sys; s = sys.stdin.read()
i = s.index("if [ -s prev/SHA256SUMS.txt ]; then"); j = s.index("\nfi\n", i) + 4
print(s[:i] + s[j:])' <<< "$SIGN") || exit 1
    echo "CONTROL: the signing steps without the image check, the binding and the re-sign guard -- the checks below MUST fail"
fi

# a throwaway signing key
export GNUPGHOME=$T/gnupg; mkdir -m 700 "$GNUPGHOME"
gpg --batch --quiet --passphrase '' --quick-gen-key "test <test@invalid>" ed25519 sign never 2>/dev/null
GPG_PRIVATE_KEY=$(gpg --batch --armor --export-secret-keys); export GPG_PRIVATE_KEY GPG_PASSPHRASE=''
# a stub gh: `release view --json assets` lists dist/
mkdir -p "$T/bin"; cat > "$T/bin/gh" <<'SH'
#!/bin/bash
[ "$1 $2" = "release view" ] && { ls "$WS/dist" | grep '^hazync-'; exit 0; }
exit 0
SH
chmod +x "$T/bin/gh"; export PATH="$T/bin:$PATH" RELEASE_TAG=v9.9.9 REPO=test/test GITHUB_RUN_ID=1 GH_TOKEN=x

# workspace <name> [bad-host|bad-wasm-twice]: a release's assets, the tag tree, no previous manifest
workspace() {
    WS=$T/$1; export WS; rm -rf "$WS"; mkdir -p "$WS/dist" "$WS/prev" "$WS/tagtree/scripts" "$WS/tagtree/reproduce"
    cp scripts/release-assets.txt "$WS/tagtree/scripts/"; cp reproduce/LIBZYNC_IDS "$WS/tagtree/reproduce/"
    # the assets and the tag's records, made together (a record = the key tarball's image id and vk.bin pin)
    python3 - "$WS/dist" "${2:-}" "$WS/tagtree/scripts/release-assets.txt" "$WS/tagtree/reproduce/engine-release.tsv" <<'PY'
import hashlib, io, json, os, sys, tarfile, zipfile
d, mode, lst, rec = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
names = [l.split()[1] for l in open(lst) if l.split()[:1] in (["release"], ["sign"]) and l.split()[1].startswith("hazync-")]
records = {}
for n in names:
    if n.startswith("hazync-keys-") and n.endswith(".tar.gz"):
        name = n[len("hazync-keys-"):-len(".tar.gz")]
        exe, vm, vk = os.urandom(32).hex(), os.urandom(32).hex(), os.urandom(256)
        records[name] = (hashlib.sha256(bytes.fromhex(exe + vm)).hexdigest(), hashlib.sha256(vk).hexdigest())
        if mode == "bad-keys" and name == "headers":
            vk = os.urandom(256)                       # a key that is not the record's pinned one
        members = [("vk.bin", vk), ("image.json", json.dumps({"exe": exe, "vm": vm}).encode())] + \
            [(fn, fn.encode()) for fn in ("sdk.pk", "agg.vk", "openvm.toml", "guest.vmexe", "baseline.json")]
        if name == "headers" and mode == "dotslash":   # R3-6 #3: names the old check normalised with lstrip("./")
            members = [("./" + fn, data) for fn, data in members]
        if name == "headers" and mode == "dup-member":  # a second vk.bin: `tar -x` keeps the LAST one
            members.append(("vk.bin", os.urandom(256)))
        if name == "headers" and mode == "dotdot":
            members.append(("../vk.bin", os.urandom(256)))
        with tarfile.open(os.path.join(d, n), "w:gz") as t:
            for fn, data in members:
                ti = tarfile.TarInfo(fn); ti.size = len(data); t.addfile(ti, io.BytesIO(data))
idh, pinh = records["core"]
raw, hx = bytes.fromhex(idh), idh.encode()
for n in names:
    if n.startswith("hazync-keys-"):
        continue
    body = os.urandom(64)
    # a core verifier carries the core id (as hex text) and the core key pin (raw bytes; review round 5)
    if n in ("hazync-verify-x86_64-linux-gnu", "hazync-verify-aarch64", "hazync-verify.wasm"): body += hx + os.urandom(16) + bytes.fromhex(pinh)
    if mode == "bad-verifier" and n == "hazync-verify.wasm": body = os.urandom(200)
    if mode == "bad-verifier-pin" and n == "hazync-verify-aarch64": body = os.urandom(64) + hx + os.urandom(16)
    if n == "hazync-setup-x86_64-windows.exe": body = b"MZ" + os.urandom(64) + b"Inno Setup Setup Data (6.4.0)" + os.urandom(64)
    if mode == "not-installer" and n == "hazync-setup-x86_64-windows.exe": body = b"MZ" + os.urandom(200)
    p = os.path.join(d, n)
    if n.endswith(".zip"):
        with zipfile.ZipFile(p, "w") as z:
            bad = mode == "bad-zip" or (mode == "bad-cpu-zip" and n == "hazync-engine-x86_64-windows-cpu.zip")
            z.writestr("host.exe" if bad else "hzengine.exe", os.urandom(64)); z.writestr("cudart64_12.dll", b"x")
    else:
        open(p, "wb").write(body)
if mode != "no-records":
    with open(rec, "w") as f:
        f.write("# name network image pin\n")
        for name, (img, pin) in sorted(records.items()):
            if mode == "missing-record" and name == "headers":
                continue                               # R3-6 #3: a key tarball on the release with no record
            f.write(f"{name} {'signet' if name.endswith('-signet') else 'mainnet'} {img} {pin}\n")
        if mode == "dup-record":                       # a second core line: the old dict kept the LAST
            f.write(f"core mainnet {os.urandom(32).hex()} {os.urandom(32).hex()}\n")
PY
    # ...and the tag tree's reproducibility records and source files the signer compares them with (Fable f3 #2),
    # written FROM the assets, so a correct release matches; a mode breaks one of them
    python3 - "$WS/dist" "${2:-}" "$WS/tagtree" <<'PY'
import glob, hashlib, json, os, re, sys, tarfile
d, mode, t = sys.argv[1], sys.argv[2], sys.argv[3]
sha = lambda b: hashlib.sha256(b).hexdigest()
def put(rel, data):
    os.makedirs(os.path.dirname(os.path.join(t, rel)), exist_ok=True)
    open(os.path.join(t, rel), "wb").write(data if isinstance(data, bytes) else data.encode())
rb = lambda n: open(os.path.join(d, n), "rb").read()
ex = "# hzengine\n" + "".join(f"{a} {os.urandom(32).hex() if mode == 'bad-hzengine' and a.endswith('cuda') else sha(rb(a))}\n"
                               for a in ("hazync-engine-x86_64-linux-gnu", "hazync-engine-x86_64-linux-gnu-cuda"))
put("reproduce/hzengine.expected", ex)
# the verifier and zAPP CLIs (Fable f3 #4): bad-cli breaks one hash, cli-extra records an asset the release lacks
clis = sorted(os.path.basename(p) for p in glob.glob(os.path.join(d, "hazync-verify-*")) + glob.glob(os.path.join(d, "hazync-zapp-*-x86_64-linux-gnu"))
              if not p.endswith((".wasm", ".js")))
vx = "# verifiers\n" + "".join(f"{a} {os.urandom(32).hex() if mode == 'bad-cli' and a == 'hazync-zapp-utreexo-x86_64-linux-gnu' else sha(rb(a))}\n" for a in clis)
if mode == "cli-extra":
    vx += f"hazync-zapp-nothere-x86_64-linux-gnu {os.urandom(32).hex()}\n"
put("reproduce/verifiers.expected", vx)
# the Linux product host (30.11.2026): bad-host breaks its hash, host-extra records a host the release lacks
hx = "# host\n" + f"hazync-host-x86_64-linux-gnu {os.urandom(32).hex() if mode == 'bad-host' else sha(rb('hazync-host-x86_64-linux-gnu'))}\n"
if mode == "host-extra":
    hx += f"hazync-host-x86_64-linux-gnu-other {os.urandom(32).hex()}\n"
if mode != "host-norecord":
    put("reproduce/host.expected", hx)
ids = "# engine ids\n"
for tb in sorted(glob.glob(os.path.join(d, "hazync-keys-*.tar.gz"))):
    name = os.path.basename(tb)[len("hazync-keys-"):-len(".tar.gz")]
    try:
        with tarfile.open(tb) as z:
            im = json.loads(z.extractfile("image.json").read()); vk = z.extractfile("vk.bin").read()
            vmexe = z.extractfile("guest.vmexe").read()
    except (KeyError, ValueError, tarfile.TarError):
        continue                                       # the malformed-tarball modes: refused before this check
    img = sha(bytes.fromhex(im["exe"] + im["vm"])); pin = sha(vk); vx = sha(vmexe)
    if name == "headers" and mode == "ids-image": img = os.urandom(32).hex()
    if name == "headers" and mode == "ids-pin": pin = os.urandom(32).hex()
    if name == "headers" and mode == "ids-vmexe": vx = os.urandom(32).hex()
    if name == "headers" and mode == "ids-missing": continue
    ids += f"{name} {img} exe {im['exe']} vm {im['vm']} vmexe {vx} pin {pin}\n"
put("reproduce/engine-ids.expected", ids)
def readme(w):
    h = os.urandom(32).hex() if mode == "bad-wasm-pin" and w == "hazync-zapp-hints.wasm" else sha(rb(w))
    return f"| sha256 (this commit, `./build.sh`) | `{h}` (synthetic) |\n"
put("swiftsync-verify-wasm/README.md", readme("hazync-verify.wasm"))
put("swiftsync-verify-wasm/swiftsync-verify.js", rb("hazync-verify.js"))
for w in sorted(glob.glob(os.path.join(d, "hazync-zapp-*.wasm"))):
    n = os.path.basename(w)[len("hazync-zapp-"):-len(".wasm")]
    put(f"zapps/{n}/wasm/README.md", readme(os.path.basename(w)))
    js = rb(f"hazync-zapp-{n}.js")
    put(f"zapps/{n}/wasm/zapp-{n}.js", js + (b"//changed" if mode == "bad-glue" and n == "deposit" else b""))
put("coordinator/server.py", rb("hazync-coordinator.py") + (b"#x" if mode == "bad-coord" else b""))
put("coordinator/run-workers.sh", rb("hazync-run-workers.sh"))
# the sample proof: release_records.py checks it byte-for-byte against the tag's engine200 fixture
put("swiftsync-verify/tests/data/engine200/proof.hze", rb("hazync-sample-proof.hze"))
# the worker: the tree's copy says VERSION = "dev"; the release's is stamped with the tag (package-release.sh)
src = b'#!/usr/bin/env python3\nVERSION = "dev"\n' + os.urandom(16).hex().encode() + b"\n"
stamped = src.replace(b'VERSION = "dev"', b'VERSION = "9.9.9"')
put("coordinator/hazync", src)
open(os.path.join(d, "hazync-worker"), "wb").write(src if mode == "bad-worker" else stamped)
put("reproduce/hzengine.Dockerfile", "FROM scratch\n"); put("reproduce/hzengine-nvcc.sh", "#!/bin/sh\n")
put("reproduce/hzengine-release.sh", "#!/bin/sh\nCUDA_ARCH_PIN=61,120\nNVCC_THREADS_PIN=4\n")
put("engine/ci/a.patch", "a\n"); put("engine/ci/b.patch", "b\n")
put("reproduce/engine-locks/hzengine-release.Cargo.lock", "lock\n")
PY
    git -C "$WS/tagtree" init -q && git -C "$WS/tagtree" -c user.name=t -c user.email=t@t add -A \
        && git -C "$WS/tagtree" -c user.name=t -c user.email=t@t commit -qm tag
    # hazync-engine-build.txt: hzengine-release.sh's HZENGINE_BUILD for this tag's commit and files
    python3 - "$WS/dist" "${2:-}" "$WS/tagtree" "$(git -C "$WS/tagtree" rev-parse HEAD)" <<'PY'
import glob, hashlib, os, sys
d, mode, t, commit = sys.argv[1:5]
sha = lambda b: hashlib.sha256(b).hexdigest()
r = lambda p: open(os.path.join(t, p), "rb").read()
L = [f"commit {os.urandom(20).hex() if mode == 'build-commit' else commit}",
     f"image reproduce/hzengine.Dockerfile + hzengine-nvcc.sh {sha(r('reproduce/hzengine.Dockerfile') + r('reproduce/hzengine-nvcc.sh'))}",
     "rustc 1.97.1 (synthetic)", "cuda_arch 61,120 nvcc_threads 4"]
L += [f"patch {os.path.basename(p)} {os.urandom(32).hex() if mode == 'build-patch' and p.endswith('b.patch') else sha(open(p, 'rb').read())}"
      for p in sorted(glob.glob(os.path.join(t, "engine/ci/*.patch")))]
L += [f"lock {sha(r('reproduce/engine-locks/hzengine-release.Cargo.lock'))}"]
open(os.path.join(d, "hazync-engine-build.txt"), "w").write("\n".join(L) + "\n")
PY
    ID=$(awk '$1=="core" {print $3}' "$WS/tagtree/reproduce/engine-release.tsv" 2>/dev/null)
}
write() { (cd "$WS" && bash --noprofile --norc -eo pipefail -c "$WRITE") > "$WS/write.log" 2>&1; }
sign()  { (cd "$WS" && bash --noprofile --norc -eo pipefail -c "$SIGN")  > "$WS/sign.log" 2>&1; }

# 1. a correct release
workspace good
write; w=$?; sign; s=$?
check "$([ $w = 0 ] && [ $s = 0 ] && gpg --verify "$WS/SHA256SUMS.txt.asc" "$WS/SHA256SUMS.txt" 2>/dev/null && echo 1)" "a correct release is written and signed"
commit=$(git -C "$WS/tagtree" rev-parse HEAD)
check "$(grep -qx "# hazync v9.9.9 commit $commit image $ID" "$WS/SHA256SUMS.txt" 2>/dev/null && echo 1)" "the signed manifest names the tag, its commit and the image"
check "$( (cd "$WS/dist" && sha256sum --strict -c ../SHA256SUMS.txt >/dev/null 2>&1) && echo 1)" "sha256sum --strict -c still checks it (the binding lines are comments)"
GOOD=$WS

# 2. not this tag's images
workspace badkeys bad-keys; write
check "$([ $? != 0 ] && grep -q "hazync-keys-headers.tar.gz's vk.bin is not the headers record's pinned key" "$WS/write.log" && echo 1)" "a key tarball whose vk.bin is not its record's pinned key is refused"
workspace badver bad-verifier; write
check "$([ $? != 0 ] && grep -q "hazync-verify.wasm does not carry the core image" "$WS/write.log" && echo 1)" "a core verifier without the core image is refused"
workspace badpin bad-verifier-pin; write
check "$([ $? != 0 ] && grep -q "hazync-verify-aarch64 does not carry the core key pin" "$WS/write.log" && echo 1)" "a core verifier with the core image but not its key pin is refused"
workspace badzip bad-zip; write
check "$([ $? != 0 ] && grep -q "does not hold exactly one hzengine.exe" "$WS/write.log" && echo 1)" "a Windows zip without hzengine.exe is refused"
workspace badcpuzip bad-cpu-zip; write
check "$([ $? != 0 ] && grep -q "zip hazync-engine-x86_64-windows-cpu.zip does not hold exactly one hzengine.exe" "$WS/write.log" && echo 1)" \
      "the Windows CPU engine zip without hzengine.exe is refused (the CUDA one right)"
workspace norec no-records; write
check "$([ $? != 0 ] && grep -q "no engine image is published at this tag" "$WS/write.log" && echo 1)" "a tag with no reproduce/engine-release.tsv is refused"
workspace notinst not-installer; write
check "$([ $? != 0 ] && grep -q "is not an Inno Setup installer" "$WS/write.log" && echo 1)" "a Windows installer that is not an installer is refused"
# review R3-6 #3 (28.11.2026)
workspace norecord missing-record; write
check "$([ $? != 0 ] && grep -q "hazync-keys-headers.tar.gz has no record" "$WS/write.log" && echo 1)" "a key tarball with no record is refused (it was signed unchecked)"
workspace duprec dup-record; write
check "$([ $? != 0 ] && grep -q "names 'core' twice" "$WS/write.log" && echo 1)" "a record name given twice is refused (the last one silently won)"
workspace dotslash dotslash; write
check "$([ $? != 0 ] && grep -q "hazync-keys-headers.tar.gz: members must be exactly the key files" "$WS/write.log" && echo 1)" "tar members named ./vk.bin are refused (no name normalising)"
workspace dupmem dup-member; write
check "$([ $? != 0 ] && grep -q "hazync-keys-headers.tar.gz: members must be exactly the key files" "$WS/write.log" && echo 1)" "a tarball with two vk.bin members is refused (tar -x keeps the last)"
workspace dotdot dotdot; write
check "$([ $? != 0 ] && grep -q "hazync-keys-headers.tar.gz: members must be exactly the key files" "$WS/write.log" && echo 1)" "a tarball member ../vk.bin is refused"

# Fable f3 #2 (30.11.2026): what is signed is what the tag's tree builds
for c in "bad-hzengine:hazync-engine-x86_64-linux-gnu-cuda is not reproduce/hzengine.expected's:a CUDA hzengine that is not reproduce/hzengine.expected's" \
         "bad-cli:hazync-zapp-utreexo-x86_64-linux-gnu is not reproduce/verifiers.expected's:a zAPP CLI that is not reproduce/verifiers.expected's" \
         "cli-extra:records hazync-zapp-nothere-x86_64-linux-gnu, which is not on the release:a verifier record whose asset is not on the release" \
         "bad-host:hazync-host-x86_64-linux-gnu is not reproduce/host.expected's:a Linux host that is not reproduce/host.expected's" \
         "host-extra:records hazync-host-x86_64-linux-gnu-other, which is not on the release:a host record whose asset is not on the release" \
         "host-norecord:the tag has no reproduce/host.expected:a tag with no reproduce/host.expected" \
         "ids-image:the headers record's image:a record whose image id is not reproduce/engine-ids.expected's" \
         "ids-pin:the headers record's key pin:a record whose key pin is not reproduce/engine-ids.expected's" \
         "ids-vmexe:hazync-keys-headers.tar.gz's guest.vmexe is not the program:a key tarball whose guest.vmexe is not the recorded program" \
         "ids-missing:the headers record is not in reproduce/engine-ids.expected:a record reproduce/engine-ids.expected does not have" \
         "bad-wasm-pin:hazync-zapp-hints.wasm is not the module:a zAPP wasm module that is not its README's pin" \
         "bad-glue:hazync-zapp-deposit.js is not the tag's:a zAPP glue file that is not the tag's" \
         "bad-coord:hazync-coordinator.py is not the tag's:a coordinator that is not the tag's coordinator/server.py" \
         "bad-worker:hazync-worker is not the tag's coordinator/hazync stamped:a worker not stamped with this tag" \
         "build-commit:hazync-engine-build.txt does not name this commit:a build record of another commit" \
         "build-patch:hazync-engine-build.txt's image / cuda_arch / patch / lock lines are not the tag's:a build record whose patch hash is not the tag's"; do
    IFS=: read -r mode msg what <<< "$c"
    workspace "f2-$mode" "$mode"; write
    check "$([ $? != 0 ] && grep -qF "$msg" "$WS/write.log" && echo 1)" "$what is refused"
done

# 3. the real packer's tarballs (scripts/pack-keys.sh): each synthetic tarball unpacked and packed again by it
workspace packed
for tb in "$WS"/dist/hazync-keys-*.tar.gz; do
    k=$WS/keys/$(basename "$tb" .tar.gz); mkdir -p "$k" && tar -xzf "$tb" -C "$k" && rm "$tb" && scripts/pack-keys.sh "$k" "$tb"
done
write; check "$([ $? = 0 ] && echo 1)" "key tarballs made by scripts/pack-keys.sh pass the signing check"
k=$WS/keys/hazync-keys-core; cp -a "$k" "$k.2"; chmod 600 "$k.2"/*; touch -d 2001-02-03 "$k.2"/*
(umask 077 && scripts/pack-keys.sh "$k.2" "$WS/core2.tar.gz")
check "$(cmp -s "$WS/core2.tar.gz" "$WS/dist/hazync-keys-core.tar.gz" && echo 1)" "pack-keys.sh gives the same bytes whatever the files' mode, time and the umask"
rm "$k.2/vk.bin"; scripts/pack-keys.sh "$k.2" "$WS/core3.tar.gz" 2>/dev/null
check "$([ $? != 0 ] && [ ! -e "$WS/core3.tar.gz" ] && echo 1)" "pack-keys.sh refuses a key directory without vk.bin"

# 4. re-signs: the good release's assets AND its tag's records (each workspace makes fresh ones)
# (the good tag's whole tree, its commit included: the records and files the signer compares with are the tag's)
goodtag() { cp "$GOOD"/dist/* "$WS/dist/"; cp "$GOOD"/SHA256SUMS.txt "$GOOD"/SHA256SUMS.txt.asc "$WS/prev/"
            rm -rf "$WS/tagtree" && cp -a "$GOOD/tagtree" "$WS/tagtree"; }
workspace resign; goodtag
write && sign; check "$([ $? = 0 ] && echo 1)" "a re-sign over unchanged assets passes"
workspace swap; goodtag
# (an asset with no tree record, so the write step passes and the re-sign comparison is what refuses it)
python3 -c "import zipfile,sys,os; z=zipfile.ZipFile(sys.argv[1],'w'); z.writestr('host.exe', os.urandom(64)); z.close()" "$WS/dist/hazync-host-x86_64-windows-cpu.zip"
write; sign; check "$([ $? != 0 ] && grep -q "differ from the hashes" "$WS/sign.log" && echo 1)" "a re-sign after swapping hazync-host-x86_64-windows-cpu.zip is refused"
workspace swaph; goodtag
echo "swapped" > "$WS/dist/hazync-host-x86_64-linux-gnu"
write; check "$([ $? != 0 ] && grep -q "hazync-host-x86_64-linux-gnu is not reproduce/host.expected's" "$WS/write.log" && echo 1)" "a re-sign after swapping hazync-host-x86_64-linux-gnu is refused (it is not the tag's record)"
workspace swapw; goodtag
echo "#!/bin/sh  swapped" > "$WS/dist/hazync-worker"
write; check "$([ $? != 0 ] && grep -q "hazync-worker is not the tag's coordinator/hazync" "$WS/write.log" && echo 1)" "a re-sign after swapping hazync-worker is refused (it is not the tag's worker)"
workspace forged; goodtag
sed -i 's/^\([0-9a-f]\)/0/' "$WS/prev/SHA256SUMS.txt"
write; sign; check "$([ $? != 0 ] && grep -q "does not verify" "$WS/sign.log" && echo 1)" "a release whose existing manifest does not verify is refused"

# 5. Fable f3 #1, #8, #13 (30.11.2026): the steps around the signature, each run from the YAML with a stub `gh`
GATE_STEP=$(step release-gate "The tag's commit is on main and passed the release CI gate") || exit 1
MOVED_STEP=$(step sign "The tag still points at the commit release-gate passed") || exit 1
PRIOR_STEP=$(step prior-signature "Read and verify the release's existing manifest") || exit 1
DECIDE_STEP=$(step build-aarch64-verifier "Keep the release's own, or attach this build (decided here, uploaded by attach-aarch64-verifier)") || exit 1
ATTACHI_STEP=$(step attach-installer "Attach to the release") || exit 1
G=$T/gate; mkdir -p "$G/bin" "$G/rel" "$G/tagtree/scripts" "$G/tagtree/tools/win-gui"
cp scripts/release-ci-gate.sh "$G/tagtree/scripts/"
cp tools/win-gui/appupdate.py tools/win-gui/verify_manifest.py "$G/tagtree/tools/win-gui/"
git -C "$G/tagtree" init -q && git -C "$G/tagtree" -c user.name=t -c user.email=t@t add -A \
    && git -C "$G/tagtree" -c user.name=t -c user.email=t@t commit -qm tag
GCOMMIT=$(git -C "$G/tagtree" rev-parse HEAD)
cat > "$G/bin/gh" <<'SH'
#!/bin/bash
# a stub of the gh calls these steps make: answers from files under $G
echo "$*" >> "$G/gh.log"
if [ "$1" = api ]; then
    case "$*" in
        *compare/main...*) [ -n "${COMPARE:-}" ] || exit 1; echo "$COMPARE" ;;
        *check-runs*)      cat "$G/cr.ndjson" ;;
        *actions/runs*)    cat "$G/wr.ndjson" ;;
        *)                 exit 1 ;;
    esac
    exit 0
fi
case "$1 $2" in
    "release view")     [ -z "${VIEW_FAIL:-}" ] || exit 1; ls "$G/rel" ;;
    "release download") [ -z "${DL_FAIL:-}" ] || exit 1
                        shift 2; pats=(); dir=.
                        while [ $# -gt 0 ]; do case "$1" in -p) pats+=("$2"); shift ;; -D) dir=$2; shift ;; esac; shift; done
                        mkdir -p "$dir"
                        for p in "${pats[@]}"; do for f in "$G/rel"/$p; do [ -f "$f" ] && cp "$f" "$dir/"; done; done ;;
    "release upload")   exit 0 ;;
esac
exit 0
SH
chmod +x "$G/bin/gh"
# every required job green: the non-full ones on a push run (suite 1), the full ones on a workflow_dispatch run (suite 2)
ci_green() {
    python3 - "$G" "$(sed -n 's/^REQUIRED="\(.*\)"$/\1/p' scripts/release-ci-gate.sh)" \
              "$(sed -n 's/^FULL_REQUIRED="\(.*\)"$/\1/p' scripts/release-ci-gate.sh)" "${1:-}" <<'PY'
import json, re, sys
g, req, full, drop = sys.argv[1:5]
ex = lambda s: [x for n in s.split() for x in ((lambda m: [f"{m.group(1)} ({i})" for i in range(int(m.group(2)))] if m else [n])
                (re.fullmatch(r"([A-Za-z0-9_-]+)\[([1-9][0-9]*)\]", n)))]
fl = set(ex(full))
with open(f"{g}/cr.ndjson", "w") as f:
    for i, n in enumerate(ex(req)):
        if n != drop:
            f.write(json.dumps({"name": n, "status": "completed", "conclusion": "success", "id": 100 + i,
                                "check_suite": {"id": 2 if n in fl else 1}, "app": {"slug": "github-actions"}}) + "\n")
open(f"{g}/wr.ndjson", "w").write('{"check_suite_id": 1, "event": "push", "path": ".github/workflows/adversarial.yml"}\n'
                                  '{"check_suite_id": 2, "event": "workflow_dispatch", "path": ".github/workflows/adversarial.yml"}\n')
PY
}
gstep() {   # gstep <script> [VAR=value...]: run one step in $G with the stub gh; its output file is $G/out
    local s=$1; shift; : > "$G/out"
    (cd "$G" && env PATH="$G/bin:$PATH" G="$G" GITHUB_OUTPUT="$G/out" GH_TOKEN=x REPO=test/test TAG=v9.9.9 RAW_TAG=v9.9.9 \
        "$@" bash --noprofile --norc -eo pipefail -c "$s") > "$G/log" 2>&1
}
ci_green
gstep "$GATE_STEP" COMPARE=identical; check "$([ $? = 0 ] && grep -qx "commit=$GCOMMIT" "$G/out" && echo 1)" "release-gate: a tag on main's head with CI green passes, and names the commit"
gstep "$GATE_STEP" COMPARE=behind;    check "$([ $? = 0 ] && echo 1)" "release-gate: a tag on an ancestor of main passes"
gstep "$GATE_STEP" COMPARE=ahead;     check "$([ $? != 0 ] && grep -q "is not on main" "$G/log" && echo 1)" "release-gate: a tag on a commit main never had (ahead) is refused"
gstep "$GATE_STEP" COMPARE=diverged;  check "$([ $? != 0 ] && grep -q "is not on main" "$G/log" && echo 1)" "release-gate: a tag on a side branch (diverged) is refused"
gstep "$GATE_STEP" COMPARE=;          check "$([ $? != 0 ] && grep -q "cannot compare" "$G/log" && echo 1)" "release-gate: an unreadable comparison is refused"
ci_green soundness-suite
gstep "$GATE_STEP" COMPARE=identical; check "$([ $? != 0 ] && grep -q "soundness-suite: no run" "$G/log" && echo 1)" "release-gate: a tag on main whose CI is not green is refused"
: > "$G/cr.ndjson"; echo 'junk' > "$G/cr.ndjson"
gstep "$GATE_STEP" COMPARE=identical RELEASE_CI_UNREADABLE_OK=1; check "$([ $? != 0 ] && echo 1)" "release-gate: RELEASE_CI_UNREADABLE_OK=1 in the environment is not honoured"
ci_green
gstep "$MOVED_STEP" GATED="$GCOMMIT"; check "$([ $? = 0 ] && echo 1)" "sign: the tag still on the gated commit passes"
gstep "$MOVED_STEP" GATED="$(printf '%040d' 0)"; check "$([ $? != 0 ] && grep -q "a moved tag" "$G/log" && echo 1)" "sign: a tag moved after release-gate passed is refused"

# prior-signature: the real v0.26.1 manifest and signature (tools/win-gui/test_appupdate.py's copy, as published)
python3 - "$G/real" <<'PY'
import os, sys
d = sys.argv[1]
sys.path.insert(0, "tools/win-gui")
import test_appupdate as ta
os.makedirs(d, exist_ok=True)
open(os.path.join(d, "SHA256SUMS.txt"), "wb").write(ta.REAL_MANIFEST)
open(os.path.join(d, "SHA256SUMS.txt.asc"), "w").write(ta.REAL_ASC)
PY
rel() { rm -rf "$G/rel"; mkdir -p "$G/rel"; for f in "$@"; do cp "$G/real/$f" "$G/rel/"; done; }
rel SHA256SUMS.txt SHA256SUMS.txt.asc
gstep "$PRIOR_STEP" RAW_TAG=v0.26.1
check "$([ $? = 0 ] && grep -qx "aarch64=d654d2f7f9869e42000cd9691284b35a42dde40cd25a721965441d40757b5383" "$G/out" \
         && grep -qx "installer=ef4210f10cc7696ea8f77a6f79eba928f6adcc99fea321f0900cf9af67ff0054" "$G/out" && echo 1)" \
      "prior-signature: a verified manifest gives the signed aarch64 verifier and installer hashes"
gstep "$PRIOR_STEP" RAW_TAG=v0.26.2; check "$([ $? != 0 ] && echo 1)" "prior-signature: a signed manifest of another tag is refused"
sed -i 's/^ef4210f1/ef4210f2/' "$G/rel/SHA256SUMS.txt"
gstep "$PRIOR_STEP" RAW_TAG=v0.26.1; check "$([ $? != 0 ] && grep -q "not signed by the maintainer key" "$G/log" && echo 1)" "prior-signature: an edited manifest (bad signature) is refused, not read as 'signed'"
rel SHA256SUMS.txt
gstep "$PRIOR_STEP" RAW_TAG=v0.26.1; check "$([ $? != 0 ] && grep -q "no SHA256SUMS.txt.asc" "$G/log" && echo 1)" "prior-signature: a manifest with no signature is refused"
rel SHA256SUMS.txt SHA256SUMS.txt.asc
gstep "$PRIOR_STEP" RAW_TAG=v0.26.1 DL_FAIL=1; check "$([ $? != 0 ] && grep -q "did not download" "$G/log" && echo 1)" "prior-signature: a listed manifest that does not download is refused, not read as 'not signed'"
gstep "$PRIOR_STEP" RAW_TAG=v0.26.1 VIEW_FAIL=1; check "$([ $? != 0 ] && echo 1)" "prior-signature: an unreadable asset list is refused"
rel
gstep "$PRIOR_STEP" RAW_TAG=v0.26.1; check "$([ $? = 0 ] && grep -qx "aarch64=" "$G/out" && grep -qx "installer=" "$G/out" && echo 1)" "prior-signature: no manifest (a first signing): nothing is signed"

# build-aarch64-verifier's decision: keep only the SIGNED copy
rm -rf "$G/rel"; mkdir -p "$G/rel"; echo "an aarch64 verifier" > "$G/rel/hazync-verify-aarch64"
AH=$(sha256sum "$G/rel/hazync-verify-aarch64" | cut -c1-64)
gstep "$DECIDE_STEP" SIGNED=;      check "$([ $? = 0 ] && grep -qx "attach=true" "$G/out" && echo 1)" "aarch64: a copy on the release no verified manifest names is replaced, not kept and signed"
gstep "$DECIDE_STEP" SIGNED="$AH"; check "$([ $? = 0 ] && grep -qx "attach=false" "$G/out" && echo 1)" "aarch64: the signed copy is kept (a re-sign)"
gstep "$DECIDE_STEP" SIGNED="$(printf '%064d' 0)"; check "$([ $? != 0 ] && grep -q "is not the signed one" "$G/log" && echo 1)" "aarch64: a copy whose hash is not the signed one is refused"
rm "$G/rel/hazync-verify-aarch64"
gstep "$DECIDE_STEP" SIGNED=;      check "$([ $? = 0 ] && grep -qx "attach=true" "$G/out" && echo 1)" "aarch64: none on the release: this build is attached"
check "$(python3 - "$WF" <<'PY'
import sys, yaml
d = yaml.safe_load(open(sys.argv[1]))
st = [s for s in d["jobs"]["build-aarch64-verifier"]["steps"] if "check-release-verifiers.sh --cli ./kept/" in (s.get("run") or "")]
print(1 if st and all("GH_TOKEN" not in (s.get("env") or {}) for s in st) else 0)
PY
)" "aarch64: the step that runs the downloaded copy holds no token"

# attach-installer: decided by prior-signature's verified answer, not its own unverified download
echo "an installer" > "$G/hazync-setup-x86_64-windows.exe"; : > "$G/gh.log"
gstep "$ATTACHI_STEP" SIGNED=;       check "$([ $? = 0 ] && grep -q "release upload v9.9.9 .*--clobber" "$G/gh.log" && echo 1)" "installer: not signed yet: this build is attached"
: > "$G/gh.log"
gstep "$ATTACHI_STEP" SIGNED="$AH";  check "$([ $? = 0 ] && ! grep -q "release upload" "$G/gh.log" && ! grep -q "release download" "$G/gh.log" && echo 1)" "installer: signed: kept, and no unverified manifest is read"

# the signing job runs in the `release` environment (its secrets and its required reviewer)
check "$(python3 -c 'import sys,yaml; print(1 if yaml.safe_load(open(sys.argv[1]))["jobs"]["sign"].get("environment") == "release" else 0)' "$WF")" "sign runs in the 'release' environment"
check "$(python3 -c '
import sys, yaml
j = yaml.safe_load(open(sys.argv[1]))["jobs"]
print(1 if all("release-gate" in (j[n].get("needs") or []) for n in ("sign", "build-aarch64-verifier", "build-installer", "prior-signature")) else 0)' "$WF")" \
      "sign, both builds and prior-signature wait for release-gate"

# beta.1 review (02.12.2026): the Windows zips are CI's (windows-provenance), and a first signing's installer packs exactly
# the assets signed (installer-inputs.sha256). The step runs over a fake dist/ and installer-build/.
check "$(python3 -c '
import sys, yaml
j = yaml.safe_load(open(sys.argv[1]))["jobs"]
p = j["windows-provenance"]
print(1 if {"prior-signature", "windows-provenance"} <= set(j["sign"].get("needs") or []) and "release-gate" in (p.get("needs") or [])
      and p.get("permissions") == {"contents": "read", "actions": "read"} else 0)' "$WF")" \
      "sign waits for windows-provenance and prior-signature; windows-provenance is read-only and gated"
WZ=$(step sign "The Windows zips are CI's, and the installer packs exactly what is signed")
wz() {   # wz <label> <want rc> <mutation>: a correct first signing, mutated, then the step
    local d="$T/wz"; rm -rf "$d"; mkdir -p "$d/dist" "$d/installer-build"
    for f in hazync-engine-x86_64-windows-cuda.zip hazync-engine-x86_64-windows-cpu.zip hazync-host-x86_64-windows-cpu.zip \
             hazync-worker hazync-keys-core.tar.gz; do echo "$f bytes" > "$d/dist/$f"; done
    echo INSTALLER > "$d/dist/hazync-setup-x86_64-windows.exe"; cp "$d/dist/hazync-setup-x86_64-windows.exe" "$d/installer-build/"
    (cd "$d/dist" && sha256sum hazync-engine-x86_64-windows-cuda.zip hazync-host-x86_64-windows-cpu.zip hazync-keys-core.tar.gz \
        hazync-worker hazync-engine-x86_64-windows-cpu.zip) > "$d/installer-build/installer-inputs.sha256"
    local allowed="" z; for z in "$d"/dist/*.zip; do allowed="$allowed $(basename "$z")=$(sha256sum "$z" | cut -c1-64)"; done
    local rc=0
    (cd "$d" && ALLOWED="$allowed" LEGACY="" SIGNED_INSTALLER="" bash --noprofile --norc -c "$3"'
'"$WZ") > "$d/log" 2>&1 || rc=$?
    check "$([ "$rc" = "$2" ] && echo 1)" "$1"
}
wz "windows: CI's zips and an installer packing exactly the signed assets pass" 0 ":"
wz "windows: an inputs list with Windows line endings (CRLF, as the Windows runner writes it) passes" 0 \
   "sed -i 's/\$/\r/' installer-build/installer-inputs.sha256"
wz "windows: CRLF does not hide a packed worker that is not the asset signed" 1 \
   "sed -i 's/^[0-9a-f]*  hazync-worker\$/$(printf %064d 0)  hazync-worker/; s/\$/\r/' installer-build/installer-inputs.sha256"
wz "windows: a zip that is no CI run's (swapped on the release) is refused" 1 "echo x >> dist/hazync-engine-x86_64-windows-cuda.zip"
wz "windows: an installer that packed a worker since restored on the release is refused" 1 \
   "sed -i 's/^[0-9a-f]*  hazync-worker\$/$(printf %064d 0)  hazync-worker/' installer-build/installer-inputs.sha256"
wz "windows: an installer on the release that is not the one this run built is refused" 1 "echo OTHER > dist/hazync-setup-x86_64-windows.exe"
wz "windows: a first signing without installer-inputs.sha256 is refused" 1 "rm installer-build/installer-inputs.sha256"
wz "windows: an inputs list that does not name the worker is refused" 1 \
   "grep -v hazync-worker installer-build/installer-inputs.sha256 > x; mv x installer-build/installer-inputs.sha256"
wz "windows: a re-sign keeps an already signed installer (its inputs were checked against that manifest)" 0 \
   "export SIGNED_INSTALLER=abc; rm installer-build/installer-inputs.sha256"
wz "windows: a tag from before the check (legacy) is signed as before" 0 "export LEGACY=1 ALLOWED="

if [ "$CONTROL" = 1 ]; then
    if [ "$fails" -ge 4 ]; then echo "CONTROL OK: $fails checks fail on the workflow without the fix, as they must"; exit 0; fi
    echo "CONTROL BROKEN: only $fails failed -- this test proves nothing"; exit 1
fi
[ "$fails" = 0 ] && echo PASS || { echo "FAIL ($fails)"; for f in "$T"/*/write.log "$T"/*/sign.log; do echo "== $f"; tail -5 "$f"; done; }
[ "$fails" = 0 ] || exit 1
exit 0
