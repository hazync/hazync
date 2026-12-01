# Core's vectors, every case, on the round-4 core image (29.11.2026)

CI's driver (scripts/libzync/ci/vectors.sh at 78f2c33e), SAMPLE=1 (every case, as the nightly and manual runs), all 8
shards, on hazync-coord in two lanes of 4 cores (`taskset`), beside other jobs (load 12-21). Inputs: the libzync-hosts
artifact of the C8.5 local CI (/root/c85/rigdeps/hosts: host_m, the release CPU hzengine with the C8.5 metered-execute
change, keys/core = core image a9a65f56..., core_vectors.json / core_vectors_base.json from Core 28's tree).

**Result: every shard ALL PASSED; 48 of 48 runs 0 differ.**

| run | cases (all shards) | result |
|---|---|---|
| libsecp path | 22,666 | all agree with Core, 0 differ |
| batched path, honest hints | 22,666 | all agree, 0 differ |
| batched, four forged-hint variants (all valid, opposite parity, x = r + n, mixed) | 1,420 base cases each | nothing Core rejects passes, 0 differ |

Some agreements are by a guest abort where Core catches a throw (79-89 per shard on the libsecp run), as before the
cutover. Under forged hints some Core-valid cases fail (liveness only, never a false accept), as before. Wall time:
09:00 to 10:00, about 13-18 minutes a shard. The earlier run on the old binary (each execute ~55 s: 108 cases in 15 h)
was stopped: the C8.5 change (one VM instance per process) makes each execute ~0.2 s.
Logs: hazync-coord /root/vfull/shard<n>.log.

## Every case on the self-test image core-selftest (hazync#793, 30.11.2026)

A release core image refuses mode 10 since hazync#793, so Core's vectors run on core-selftest (f66533d7..., the core
guest of 578c8efa with the test feature selftest). scripts/libzync/ci/vectors.sh as on the branch, SAMPLE=1, all 8
shards one after another on hazync-coord (`taskset -c 4-7`), host and hzengine built natively from 578c8efa, cases
from Core 28's tree (22,666; 1,420 base). **Every shard ALL PASSED; 48 of 48 runs 0 differ:** libsecp 22,666 and
honest hints 22,666 (679 agreements each by a guest abort where Core catches a throw); each of the four forged-hint
variants 1,420 (68 by abort). Logs: hazync-coord /root/793-agent/vout-s<n>.log.

## The self-test modes on the release and self-test images (hazync#793, 01.12.2026)

scripts/libzync/ci/selftest_modes.sh on hazync-coord, the images of 08f9e2fe (S1 builds, reference layout): the release
core b65280b6 refuses modes 8, 9 and 10 with the guest's own refusal and commits nothing; the release core-signet
4d7e85ba refuses mode 16 likewise; the self-test images core-selftest fc438eaa and core-signet-selftest 49ea620b run
each and give the known answers (a changed txid fails the signet check). **24 PASS, 0 FAIL, ALL PASSED**
(selftest_modes_08f9e2fe.txt).

**Again on the 08f9e2fe self-test image (01.12.2026).** 08f9e2fe moved core-selftest to fc438eaa (signet's mode 16 under
the selftest feature too), so every shard ran again: the same vectors.sh, SAMPLE=1, 8 shards on hazync-coord
(`taskset -c 4-7`), keys from the S1 container build. **Every shard ALL PASSED; 48 of 48 runs 0 differ:** libsecp 22,666
and honest hints 22,666 (679 by a guest abort each), each forged-hint variant 1,420 (68 by abort): the same totals as on
f66533d7. Logs: hazync-coord /root/793-agent/vout2-s<n>.log.
