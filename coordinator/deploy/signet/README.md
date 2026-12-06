# Signet engine prep (hazync-coord)

`signet-prep.service` and `signet-fetch.service` run the engine prep on signet, following its tip, with automatic reorg
rewinds on (`HAZYNC_REORG_AUTO=1`; no board, so `HAZYNC_REORG_ACK=0`). Installed as /etc/systemd/system/ on
hazync-coord on 05.12.2026, replacing transient units that a reset would have removed.

The first start rewound a real one-block signet reorg by itself (fork 333,438, epoch 2: the orphaned state moved to
`out/orphaned/2`, the record `out/reorg/records/2.json`) and continued from the save point at 333,000.
`RestartPreventExitStatus=3 4` keeps a refusal (no save point, or a fork beyond the automatic window) stopped for a person.
