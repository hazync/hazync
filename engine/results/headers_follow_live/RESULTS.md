# The engine header follower, live on hazync-proof (01.12.2026)

ROADMAP 3.4: the header-chain zyncAPP proof kept at the mainnet tip on the ENGINE, for the v1.0.0-beta.1 release
(decided 01.12.2026). Beside the RISC Zero follower (hazync-headers-follow.*, untouched, still live).

## What is installed

| item | where | sha256 (first 16) | checked against |
|---|---|---|---|
| hazync-headers-follow | /opt/hazync-engine-headers/bin | 6ea36a936a8f9b85 | coordinator/deploy/headers/hazync-headers-follow at freeze/publish c14b2a7f |
| hdrtool.py | /opt/hazync-engine-headers/bin | 2275596c9571377e | engine/zapps/headers/hdrtool.py at c14b2a7f |
| hzengine (CPU) | /opt/hazync-engine-headers/bin | 83be7c442e5b7b29 | reproduce/hzengine.expected (release CPU build, hazync-coord /root/793-agent/H1) |
| zapp-headers | /opt/hazync-engine-headers/bin | 29e93ce3b052fa70 | reproduce/verifiers.expected (hazync-coord fresh build of 09aca85a) |
| key dir (7 files) | /opt/hazync-engine-headers/keys-headers | vk.bin 856061133fa2c437, guest.vmexe d44b9661ab3d28f4 | engine-release.tsv pin; engine-ids.expected vmexe; image.json -> 77d89201 |
| headers.env | /etc/hazync-engine/headers.env | 79c465d27ccdf64c | coordinator/deploy/engine/headers.env (this branch) |
| .service / .timer | /etc/systemd/system | d559205421b09091 / 6a0a5368a9d3361d | coordinator/deploy/engine/ (byte for byte) |
| base | /var/lib/hazync-engine-headers/base.hze | 8bc3431d148d6af9 | zapps/headers/tests/data/engine975278/proof.hze (genesis..975,278, image 77d89201) |

The base's tip hash equals the node's getblockhash 975278 (00000000000000000001d951...5583e3); `--set-base` verified
it before accepting it.

`HZ_SEG_MEM_GB=4` in headers.env: hzengine's CPU segment cap reads MemAvailable, not the unit's MemoryMax=24G. On
hazync-proof (about 43 GiB available) it would choose 8 GiB, predicted peak 28.1 GiB (3.3 x cap + 1.7), above the
unit's limit. At 4 the measured peak was 13.6G (predicted 14.9 GiB).

## The first catch-up (manual start of the unit, 01.12.2026)

- 3,070 headers, 975,279..978,348, proved and verified in **679 s** (15:56:15 to 16:07:34 UTC), **13.6G memory peak**
  (systemd), 56 min 30 s CPU time, Nice=19 on a box running the engine prep.
- The node's tip moved to 978,349 while it proved: published to 978,348 as BEHIND 1, as designed.
- Published folder `/var/lib/hazync-engine-headers/pub/`: base_0_975278.hze, run_975279_978348.hze, key.bin (pin
  85606113...), runs.json. PUBLISH is empty: nothing is uploaded; serving pub/ publicly is a separate step.

A reader's own check of the published pair, later (node tip 978,368):

```
zapp-headers --image 77d89201... --vk pub/key.bin --vk-sha256 856061133fa2c437... \
  --expect 978348:00000000000000000001d66d4e5f3deefbd4918689f4741ac87220e5043dd5ec@978368 \
  pub/base_0_975278.hze pub/run_975279_978348.hze
  [ ok ] chainwork ...15d1bb8ce79efbafd662ee632 >= Core's minimum ...145ec036acc5ba740052af1a0
  [ ok ] BEHIND 20: the proof's tip, block 978348 ..., is in your source's chain, whose tip is block 978368
SWIFTSYNC_VERIFY_BEHIND: header chain from genesis to 978348 ... (exit 3)
```

## The timer

Enabled 01.12.2026 (every 10 minutes, flock: one run at a time). Each run re-proves base+1..tip, so a run's length
grows with the tip: about 3,100 headers now, about 680 s on this box. {TIMER_RUN}

## Left

- Serving pub/ publicly (PUBLISH, or the site): not in this step.
- A new GPU base near the tip keeps the runs short (README "Memory: re-base before the run grows").
