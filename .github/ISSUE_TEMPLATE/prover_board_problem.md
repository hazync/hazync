---
name: Board or prover problem
about: A worker that fails, stalls or is rejected, or a board that looks wrong
---

<!-- The board at api.hazync.org runs the RISC Zero chain, which stopped on 26.11.2026 (engine/ROADMAP.md 5.4): it
     takes no new proofs, and its proofs stay checkable with v0.27.1. The engine board comes with the next release.
     On the engine, most rejections are an image id that differs from the coordinator's (`method-id` on both sides).
     Run `hazync-worker selftest` first and include its output. CONTRIBUTING.md
     ("If something breaks", "Several workers on one key") covers the common cases. -->

**What happened**


**Versions**
- `hazync-worker` release (`grep '^VERSION' hazync-worker`):
- Your image id (`<host> method-id` with your `HAZYNC_ENGINE_KEYS`, or `host.exe method-id` on Windows):
- Coordinator's image id (`curl -s <coordinator>/api/meta`):
- `hzengine` build (CPU or CUDA, where it came from) and `HAZYNC_ENGINE_GPUS` if you set it:

**Machine**
- OS (Linux, Windows native, Windows via WSL2):
- GPU (`nvidia-smi -L`) and driver, or CPU only:
- RAM, and provider if rented:
- Launcher: `hazync-run-workers.sh` with `MODE=`, `hazync-worker` directly, or the Windows GUI:
- Workers claiming on this key, across every box that shares it (the board allows 4 open claims per key):
- Restarted or killed workers in the last hour? (their claims stay open until they lapse):

**Work**
- Block or range (for example `39413` or `1-2`):
- Handle shown on the board:
- Approximate time (UTC):

**Alert** (if `hazync-worker notify` pushed one: its title and text)

```
```

**`hazync-worker selftest` output**

```
```

**Worker log** (the lines around the failure; `hazync-run-workers.sh` writes `worker_<i>.log` under `LOG_DIR`, default `~/hazync-workers`)

```
```
