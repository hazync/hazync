# Signet board rehearsal and the board-side reorg test (05/06.12.2026)

The 1.0.0 mainnet board install (docs/ENGINE_BOARD_INSTALL.md) rehearsed on signet on hazync-coord, CPU only, no paid
GPUs, nothing public. hazync-proof and api.hazync.org were not touched.

## 1. The install

`coordinator/deploy/engine/install-board.sh coordinator/deploy/engine/board-signet.conf --ref ops/engine-board-install
--host <signet host> --host-lz /root/signet-prep/bin/host_lz --verify <beta.2 hazync-verify> --keys <beta.2
hazync-keys-core-signet.tar.gz>`, then `--start`.

| what | where |
|---|---|
| code | /opt/hazync-engine-signet (checkout of this branch), bin/host = the signet host built from the v1.0.0-beta.1 tag (signet_tip_test), keys = the release's core-signet keys (pin b85307ad) |
| coordinator | hazync-engine-signet-coordinator, 127.0.0.1:8930, user hazync, state /var/lib/hazync-engine-signet-board; method_id 4d7e85ba (core-signet), genesis tip 3b67ead0 (from the host) |
| board pass | hazync-engine-signet-boardprep / -boardfetch, /srv/hazync-engine-signet-board, blocks 1..333,899, LEAF_WINDOW 500 (500 bundles in 3 s, then waits) |
| tip run (D1) | the existing signet-prep / signet-fetch (/root/signet-prep), X = 333,900; drop-in zzz-board-ack.conf: HAZYNC_REORG_ACK=1, ack dir /var/lib/hazync-engine-signet-board/reorg-acks-tip; the coordinator reads it through BindReadOnlyPaths (/root is 0700) |
| checks, pruner, node tip | -check-reorg (5 min), -check-proofs (nightly), -prune-leaves (10 min, board pass only), -node-tip (5 min); no check-spine (mainnet only), no offsite, no OnFailure alerts |
| backups | the signet units before the change: /root/signet-prep/units-backup-05.12-board/ |

The installer refused twice on the way, both its own bugs, fixed: it read the wrong line of `host method-id`; a `put` in
a pipeline lost the record of changed files (so `--start` would not have restarted what changed). A second run with the
same config prints `nothing changed`. The node-tip unit failed once: `bitcoin-cli -chain=signet` on a datadir whose
bitcoin.conf already says `signet=1` is refused by bitcoin-cli (config fixed: no chain flag).

At start the coordinator refused the tip run's three old records once each (epochs 1-3, the signet reorgs of 03-05.12
that prep rewound with ACK=0): `[reorg] REFUSED record prep-tip/<E>.json ... prep is not waiting on it`. No alert, no
ack, nothing applied: as designed.

## 2. End to end on the signet board (CPU worker, beta.2 CPU hzengine, signet host)

| block | result | time |
|---|---|---|
| 333,900 (tip run, claimed first: the coordinator's 300 s bundle cache predated the board pass's first bundles) | killed by the worker at 1,800 s (HAZYNC_FIRST_PROGRESS): the engine host prints no segment progress, so the worker's watchdog sees none; retried once, then stopped by me | - |
| 1 (backfill) | accepted: "the coordinator re-verified your proof and put it on the board" | 1,044 s (3 threads, HAZYNC_FIRST_PROGRESS=14400) |
| 2 (backfill) | accepted | 1,032 s |

## 3. Board-side reorg replay (IN PROGRESS at the time of writing)

Set-up: a copy of the signet prep's stores at its save point 333,000 (/root/signet-replay, copy_replay.sh, 221 s,
56 GB), its own prep + fetcher in follow mode with HAZYNC_REORG_ACK=1 (replay_prep.sh), fed by rpc_replay_proxy.py,
which shows the signet node as it was before the 05.12 fork: chain ends at 333,439 = the OLD block 00000010f36c...
(still held by the node as a valid-fork tip). A second board from the same installer (board-signetreplay.conf,
127.0.0.1:8931, X = 333,438). The copy re-prepped 333,001..333,439 (old branch) on its own.

- 333,438 (shared by both branches): proved on the CPU and accepted by the replay board (3,639 s).
- 333,439 (OLD branch, 2,851 inputs): proving on the CPU (over 94 min at the time of writing).

Next (not yet done): switch world.json to {"mode": "real"}; expect the fetcher to mark fork 333,438 depth 1, prep to
move state 333,439 to out/orphaned/1 and write records/1.json, the coordinator to move 333,439's vrange and proof to
vranges_orphaned / proofs/orphaned/1 and ack, prep to continue on the real chain; then resubmit the old receipt
(expect 409 reorged, not counted) and prove the new 333,439. ledger.py prints the ledger before and after.

