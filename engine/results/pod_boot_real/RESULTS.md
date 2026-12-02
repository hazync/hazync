# The engine pod boot on a real pod (02.12.2026)

engine/BOARD_ENGINE.md, Open: "the engine pod boot on a real pod". The sponsor bot's ENGINE boot script
(`sponsor_bot.boot_script(tag, engine=True, vk_pin=...)`), until now run only on the simulated pod of
coordinator/test_sponsor_engine.py, ran once on a real RunPod GPU against the published release v1.0.0-beta.1.

**Result: PASS.** Every marker the simulated test expects came out as a whole line, and `boot_accepted()` accepted the
output for the published core image id.

| | |
|---|---|
| date | 02.12.2026, pod rented 12:48:52Z, terminated 12:49:49Z |
| card | NVIDIA A40 (compute 8.6), driver 595.112.07, SECURE cloud |
| image | runpod/pytorch:2.4.0-py3.11-cuda12.4.1-devel-ubuntu22.04 (`sponsor_bot.IMAGE`) |
| price | $0.59/hr (cheapest in-stock of A40 $0.59, A6000 $0.69, L40S $1.09; A5000 none in stock) |
| time | ssh up 18 s after the deploy; `bash /workspace/boot.sh` 32 s (downloads, keys, CUDA runtime install, GPU smoke); 58 s from deploy to confirmed termination |
| cost | about $0.01 (58 s x $0.59/hr) |
| release | v1.0.0-beta.1 (commit 3f300611), manifest signature good (key 852C2B31...) |
| key pin | 550a26cfe07426f174e07487a736d664f4bf469ea9554b3068c9538e00ade753 (from the release's key tarball by `SshRunner.engine_key_pin`; agrees with reproduce/engine-release.tsv) |

The boot's whole stdout ([raw/boot.out](raw/boot.out)), stderr empty, exit 0:

```
SHA_OK
KEYS_OK
CUDART_OK
GPU_OK
MID=b65280b6ca504eded846fcae266a0ea463841f05930176de879d020f5d695bb2
```

The image id is the published core image (reproduce/engine-release.tsv, `core mainnet b65280b6...`). The GPU smoke proved
block 1 from its leaf bundle in 16 s (`LZ_PROVE_RANGE_DONE 1..=1 in 16 s`) and `verify-any range_1.bin 1` under the pinned
key printed `RANGE-OK lo=1 hi=1 ... image=b65280b6...` ([raw/harvest_noinfo.txt](raw/harvest_noinfo.txt)). For scale: the same
smoke with the release's CPU hzengine on the laptop took 474 s to the same `RANGE-OK`.

## What else the pod showed

- `ldd hazync-engine-x86_64-linux-gnu-cuda` on the pod: libcuda.so.1 (the driver), libstdc++, libgcc_s, libm, libc,
  libpthread, libdl, librt. **No libcudart**: the release hzengine links the CUDA runtime statically, as the 29.11 row
  says, so the boot's cuda-cudart-12-9 install (CUDART_OK) is not needed by hzengine on this card. It did install
  (libcudart.so.12.9.79 under /usr/local/cuda-12.9/targets/x86_64-linux/lib) and costs a few seconds; dropping it is
  a code change for another PR. Which of the two install paths ran (the image's NVIDIA apt repo or the keyring
  fallback) is not visible: the boot sends apt's output to /dev/null.
- Driver 595.112.07 runs the CUDA 12.9 static runtime on an A40 (one data point for the "driver version" question).

## Findings (not patched here)

1. **`SshRunner.prepare()` refuses the beta tag.** Its tag check is `re.fullmatch(r"v\d+\.\d+\.\d+", tag)`, which
   `v1.0.0-beta.1` does not match: with `SPONSOR_BOT_RELEASE=v1.0.0-beta.1` the bot stops with "could not resolve a
   release tag". Without it, prepare asks GitHub's `releases/latest`, which skips pre-releases and answers v0.27.1 (the
   last RISC Zero release, no engine files): an engine-mode bot cannot reach beta.1 today. This driver therefore calls
   prepare's parts (verify_manifest, the want.txt cut, engine_key_pin, boot_script) and not prepare itself; prepare
   also needs a live board's /api/meta.
2. `RunPod.create_pod` deploys SECURE cloud only (on purpose, see its comment); community listings were not tried.

## How it was run

[pod_boot_real.py](pod_boot_real.py), two steps:

1. `build` (laptop, gpg keyring with the release key): downloads SHA256SUMS.txt + .asc, `SshRunner.verify_manifest`,
   want.txt as prepare cuts it for `release_files(True)`, `SshRunner.engine_key_pin` (with
   `SPONSOR_BOT_ENGINE_VK_PIN` set to the published pin, which must agree), `boot_script("v1.0.0-beta.1", engine=True,
   vk_pin=...)`. leaf_1.bin was cut by the release's own CPU host:
   `HAZYNC_PREP_LEAF_BUNDLES=<dir> hazync-host-x86_64-linux-gnu libzync-prep 1 1 prover/testdata/libzync/mainnet genesis <out>`
   (sha256 6e35a527...596f, 1,214 bytes). boot.sh sha256 5ace64e7...6d09, want.txt 3d14cb42...b9be.
2. `run --live` (hazync-coord, RunPod key from a file, never printed): `sponsor_bot.RunPod` catalogue, cheapest in-stock
   of the four types within $0.50 for 25 minutes, `create_pod` with sponsor_bot's IMAGE, `boot_files()` copied by
   SshRunner's own scp, `bash /workspace/boot.sh` once over SshRunner's ssh options, `boot_accepted()`, a harvest
   (nvidia-smi, ldd, engine.env, gpu_smoke.log), then `terminate_confirmed` in a finally. The account listed 0 pods
   afterwards. Log: [raw/run_log.txt](raw/run_log.txt), summary: [raw/result.json](raw/result.json) (INFO trace lines dropped).
