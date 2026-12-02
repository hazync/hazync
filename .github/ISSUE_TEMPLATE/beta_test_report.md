---
name: Beta test report
about: How the 1.0.0 beta ran on your machine (it worked, or it did not)
title: "Beta test: <your card or CPU>, <Windows/Linux>"
labels: beta-test
---

<!-- Thank you. The steps are in docs/TESTING_THE_BETA.md. A report that it worked first time is as useful as a bug
     report. A way to make an invalid block prove valid goes to the Security tab (private), not here. -->

**Release:** v1.0.0-beta.1

**Machine**
- Card (`nvidia-smi -L`), or CPU model if you have no NVIDIA card:
- Driver (`nvidia-smi --query-gpu=driver_version --format=csv`):
- OS and version:
- RAM:
- Build used (Windows CUDA zip / Linux CUDA / Linux CPU / the Windows app):

**Test 1: block 170**
- Time:
- The verifier's last line (expected `SWIFTSYNC_VERIFY_DEMO`, exit 2):

**Test 2: the header chain** (only with a mainnet node)
- Time:
- The verifier's last line (expected `SWIFTSYNC_VERIFY_CURRENT`):

**The Windows app** (if you tried it): did it install, start and find your card?

**What went wrong, if anything** (error text; attach `prove.log`, and on Windows `gate-windows.json`)

```
```
