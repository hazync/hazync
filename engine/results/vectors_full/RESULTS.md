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
