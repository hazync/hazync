## What changed


## Evidence
<!-- Commands run and their result. A test counts only if it can fail: say which positive control
     you ran, or why none applies. Measured numbers say what, on what, and what is still unmeasured. -->


## Image id impact
<!-- Since CUTOVER C8 (28.11.2026) every image is an engine (OpenVM) image: id = SHA-256(exe || vm), built by
     reproduce/engine-ids.sh. The published images are reproduce/engine-release.tsv (the Stage 4 freeze, 01.12.2026):
     a change that moves one needs a new release of it and its built-in records (swiftsync-verify IMAGES and
     ZAPP_IMAGES, each zAPP's keys/, the Windows app's pin); the RISC Zero pins in reproduce/ (METHOD_ID, LIBZYNC_IDS)
     are v0.27.1's record. -->
- [ ] Touches nothing a guest compiles: no change under `prover/methods/guest/`, `prover/zyncapps/methods/`,
      `libzync/`, `coinbase-smt/`, `engine/guest/`, `engine/zapps/`, `engine/platform/`, `patches/` or
      `reproduce/engine-locks`, nor to the OpenVM version or the guest toolchain
- [ ] Changes a guest or what it links. Even a comment moves the id. Say why, and give the ids before and after
      from `reproduce/engine-ids.sh` for the images it touches (`IMAGES="core ..."`); after the freeze, a published
      image's record is re-pinned only with a release

## Docs
- [ ] Docs updated, or not needed because:
- [ ] Adds or changes a coordinator route, or an environment variable read by `coordinator/server.py`,
      `coordinator/hazync` or `coordinator/run-workers.sh`: ran `python3 scripts/gen-coordinator-reference.py`
      and committed `docs/COORDINATOR_REFERENCE.md` (CI fails on drift)
