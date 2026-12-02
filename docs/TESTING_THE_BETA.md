# Testing the 1.0.0 beta

Thank you for trying it. This beta is for finding what breaks before 1.0.0, and I can only test on the cards and
machines I have. A report that it worked first time is as useful as a bug report: it tells me which cards are safe for
the board at 1.0.0.

Proofs you make with the beta are tests. They do not count toward the public proof chain, which the board starts from
genesis at 1.0.0.

There are two tests. The first needs nothing but the release and a few minutes; the second needs a Bitcoin Core node.

| test | what it proves | needs |
|---|---|---|
| 1. block 170 | one real mainnet block (the first payment, Satoshi to Hal), from a given starting state | the release, an NVIDIA card or just a CPU |
| 2. the header chain | every block header from genesis to 975,278, in one proof | as above, plus a synced mainnet node |

When you are done, open a **Beta test report** issue: https://github.com/hazync/hazync/issues/new?template=beta_test_report.md

A security problem, above all any way to make an invalid block prove valid, goes to
https://github.com/hazync/hazync/security/advisories/new instead, never a public issue.

## Windows (NVIDIA card)

1. From https://github.com/hazync/hazync/releases/tag/v1.0.0-beta.1 download `hazync-engine-x86_64-windows-cuda.zip`
   and `hazync-keys-core.tar.gz`, and unzip the zip into a new folder.
2. Into that folder, download the block and the test script:
   - https://raw.githubusercontent.com/hazync/hazync/v1.0.0-beta.1/engine/gpu-gate/export_170.tgz
   - https://raw.githubusercontent.com/hazync/hazync/v1.0.0-beta.1/scripts/release-gpu-gate-windows.ps1
3. In PowerShell, in that folder:

   ```powershell
   powershell -ExecutionPolicy Bypass -File release-gpu-gate-windows.ps1 -Export export_170.tgz `
       -Keys ..\hazync-keys-core.tar.gz -Zip ..\hazync-engine-x86_64-windows-cuda.zip
   ```

   (Give the paths where you saved the two downloads.) It checks every file's hash, asks `nvidia-smi` which card you
   have, proves block 170, and writes `gate-windows.json`: the card, the driver, every hash and the time.
4. Attach `gate-windows.json` and `prove.log` to your report. On an RTX PRO 6000 Blackwell the prove took 18.5 s.

The Windows app (`hazync-setup-x86_64-windows.exe`) installs the same prover; the app itself has nothing to prove until
the board opens at 1.0.0, but please tell me if it installs, starts and finds your card.

## Linux

Every command below runs in one empty folder. With an NVIDIA card use the CUDA build; without one, the CPU build
(`hazync-engine-x86_64-linux-gnu`, much slower).

```bash
TAG=v1.0.0-beta.1
REL=https://github.com/hazync/hazync/releases/download/$TAG
RAW=https://raw.githubusercontent.com/hazync/hazync/$TAG/engine/gpu-gate
ENGINE=hazync-engine-x86_64-linux-gnu-cuda            # or hazync-engine-x86_64-linux-gnu (CPU)
for f in $ENGINE hazync-verify-x86_64-linux-gnu hazync-keys-core.tar.gz SHA256SUMS.txt SHA256SUMS.txt.asc; do
    curl -fLO "$REL/$f"; done
curl -fLO $RAW/export_170.tgz; curl -fLO $RAW/state_169.json
sha256sum -c --ignore-missing SHA256SUMS.txt          # every release file you fetched: OK (SECURITY.md checks the signature)
sha256sum export_170.tgz state_169.json               # b79dd796... and aced708a... (engine/gpu-gate/SHA256SUMS)
chmod +x $ENGINE hazync-verify-x86_64-linux-gnu
mkdir -p keys block && tar xzf hazync-keys-core.tar.gz -C keys && tar xzf export_170.tgz -C block
```

### Test 1: block 170

```bash
nvidia-smi -L                                          # your card (skip on CPU)
time ./$ENGINE prove-block --dir keys --export block --out proof 2>&1 | tee prove.log
./$ENGINE pack --dir keys --proof proof/block --out block_170.hze
./hazync-verify-x86_64-linux-gnu --anchor state_169.json \
    --expect 170:00000000d1145790a8694403d4063f323d499e655c83426834d4ce2f8dd4a2ee@170 block_170.hze
```

The last line must print **`SWIFTSYNC_VERIFY_DEMO`** and exit 2. That is the right answer here: the proof starts
from a given state at block 169, not from genesis, so it is checked as a demonstration. Any other verdict, or a FAIL,
is worth a report.

### Test 2: the header chain (with a mainnet node)

```bash
git clone --depth 1 -b $TAG https://github.com/hazync/hazync.git src
curl -fLO $REL/hazync-keys-headers.tar.gz; curl -fLO $REL/hazync-zapp-headers-x86_64-linux-gnu
chmod +x hazync-zapp-headers-x86_64-linux-gnu; mkdir -p hkeys && tar xzf hazync-keys-headers.tar.gz -C hkeys
(cd src/engine/gpu-gate && ./make-header-stream.sh)    # asks your node (bitcoin-cli) for headers 0..975,278
time ./$ENGINE prove --dir hkeys --input src/engine/gpu-gate/headers_0_975278.stream --out hproof 2>&1 | tee prove_headers.log
./$ENGINE pack --dir hkeys --proof hproof --out headers.hze
./hazync-zapp-headers-x86_64-linux-gnu \
    --expect 975278:00000000000000000001d951592f7a06f0d24697e4f9c362ae173fced55583e3@975278 headers.hze
```

It must print **`SWIFTSYNC_VERIFY_CURRENT`**: the whole header chain from genesis, proved and compared with block
975,278. `make-header-stream.sh` refuses a stream whose hash is not the pinned one, so a node on another chain cannot
give a wrong input.

## What I measured (for comparison)

| card | block 170 + header chain | header chain alone |
|---|---|---|
| RTX PRO 6000 Blackwell (Linux) | 307.9 s | about 277 s |
| RTX A6000 (Linux) | 795.6 s | |
| RTX PRO 6000 Blackwell Server (Windows) | | 407.1 s (block 170: 18.5 s) |
| CPU only, 8 server cores (Linux, the CPU build) | block 170: 9 min 40 s | |

Older cards work too (a GTX 1080 Ti proved on an earlier build); slower is fine, a failure is what I most want to hear
about.

## What to put in the report

The issue template asks for these; copy them from your terminal:

- your card (`nvidia-smi -L`) and driver (`nvidia-smi --query-gpu=driver_version --format=csv`), or "CPU only" and your
  CPU model;
- the OS and its version, and how much RAM;
- which build you used (CUDA or CPU, Windows or Linux);
- each test's time and the verifier's last line;
- anything that went wrong: the error text, and `prove.log` attached.
