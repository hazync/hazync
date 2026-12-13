# The RunPod prover image on a real GPU pod: the test before the template goes public

Everything here has run without a GPU (tools/runpod/test-entrypoint.sh, and the image itself with the CPU engine
against a local stand-in board). What only a real pod can show is below. It costs RunPod money, so it runs when the
user arranges it. Use a throwaway key made for the test, never a real one.

## Setup

- Image: `ghcr.io/hazync/hazync-prover:<tag>` from publish-pod-image.yml (or one pushed for the test). The package
  must be public: the workflow's last step says so.
- A board that serves the engine image: `COORD_URL` set to it. Until the engine board is live at api.hazync.org, that
  is the engine coordinator wherever it runs (its unit listens on 8920). Against the libzync board the selftest MUST
  refuse (image mismatch), which is itself check 3.
- A PRIVATE template made from template.json (runpod-template.py with `"public": false`, or by hand in the console),
  and two secrets in the test account: `hazync_key` (a fresh `new-key` key) and `hazync_handle` (e.g. `podtest`).
- Cheapest in-stock SECURE card first (A40 / A6000 class); then one 2-GPU pod for check 6.

## Checks, in order

1. **No secret.** Deploy with the `hazync_key` secret absent. Expect, in the pod's Logs: `NO WORKER KEY`, the
   instructions, and the container exiting 64. Write down what RunPod does next: restart the container in a loop, or
   leave it stopped. Either way the pod is billed: stop it. (If RunPod restarts in a tight loop, consider a hold before
   exiting; today the entrypoint exits at once.)
2. **Unfilled placeholder.** Deploy with the secret named differently (e.g. `hazync-key`). Expect the "asks for a RunPod
   secret that your account does not have" line and exit 64. This shows what RunPod puts in the variable when a secret
   is missing (the literal `{{ ... }}` or empty); both are handled.
3. **Valid secret, wrong board** (optional, free of claims): `COORD_URL=https://api.hazync.org` while it still serves the
   libzync board. Expect the selftest's `METHOD_ID MISMATCH` and `STOPPED: the selftest failed`, nothing claimed.
4. **Valid secret, engine board, one GPU.** Expect, in order: `credited to: podtest   public key: <hex>` (compare with
   the test key's public key), the GPU line from nvidia-smi, `engine: CUDA, 1 GPU(s)`, the selftest's `✓ matches the
   coordinator`, `✓ verified a real board proof`, `✓ proved a real block end to end`, `ALL GOOD`, then `started 2
   proving`, and `[worker N]` lines with `✓` submissions. On the board: blocks credited to `podtest` under that public
   key. Record: time from deploy to the first `✓`, the selftest's block-1 time, blocks per hour over 30 minutes.
5. **The key is not in the log.** Download the pod's full log; `grep -c <the test key>` must be 0.
6. **Two GPUs (data-parallel).** A 2-GPU pod with the defaults: `engine: CUDA, 2 GPU(s), one block per card
   (2 worker(s))`, `HAZYNC_ENGINE_GPUS` unset, each worker pinned to its own card (`CUDA_VISIBLE_DEVICES` 0 and 1,
   each with its own GPU lock), so both cards prove different blocks at once — `nvidia-smi` shows both busy, not
   one idle, and blocks/hour is near 2x check 4's. (For intra-block proving of one big block split across both
   cards instead, set `HAZYNC_ENGINE_GPUS=2`.)
7. **Stop.** Stop the pod from the console during a prove. Record the times of `stop requested: draining` and of the
   last line (or of the log ending): that is RunPod's stop grace, which sets a sensible `HAZYNC_DRAIN_WAIT` default.
   On the board: the claimed blocks are free again within a minute (not held for the claim's hour), and no block
   stays claimed by `podtest`.
8. **Terminate and redeploy.** Terminate, deploy again with the same secrets: the same public key and handle, and the
   board credits both pods' blocks to one contributor.
9. **Disk.** After an hour of check 4: `df -h /` and `du -sh /root/.hazync /root/hazync-workers` from the log (or a
   one-off `HAZYNC_WORKERS=1` run with SSH), to confirm the template's 20 GB container disk and how fast it fills
   (the worker keeps each block's receipt and bundle).
10. **Driver floor.** Note the host's driver and CUDA version (`nvidia-smi` header). If a 12.x host below 12.9 is
    offered, one run there settles whether template.json's `allowedCudaVersions` can widen.

Harvest the full log of every pod before terminating it.
