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

## 3. Board-side reorg replay

Set-up: a copy of the signet prep's stores at its save point 333,000 (/root/signet-replay, copy_replay.sh, 221 s,
56 GB), its own prep + fetcher in follow mode with HAZYNC_REORG_ACK=1 (replay_prep.sh), fed by rpc_replay_proxy.py,
which shows the signet node as it was before the 05.12 fork: chain ends at 333,439 = the OLD block 00000010f36c...
(still held by the node as a valid-fork tip). A second board from the same installer (board-signetreplay.conf,
127.0.0.1:8931, X = 333,438). The copy re-prepped 333,001..333,439 (old branch) on its own.

- 333,438 (shared by both branches): proved on the CPU and accepted by the replay board (3,639 s).
- 333,439 (OLD branch): proved on the CPU and accepted (the first attempts were killed by beta.2's worker watchdog, the
  #836 bug; see section 4).

**The switch (06.12.2026).** world.json set to {"mode": "real"} shortly before 04:55:45 UTC. Every board check passed:

| check | expected | seen |
|---|---|---|
| reorg recorded | fork 333,438, depth 1, epoch 1, from prep's tip | epoch 1, fork 333,438, depth 1, source prep-tip, 04:55:45 UTC, 16 s after the switch as I watched it |
| orphan moved | 333,439's vrange and proof out of the counted set | vranges_orphaned [333439, epoch 1]; proofs/orphaned/1/proof_333439.bin + DONE; moved: 1 vrange, 1 range, 1 proof, 0 claims, 0 sponsorships |
| ack | the coordinator acks prep's record | reorg-acks-tip/1.ack, record sha 435f7081..., coord_epoch 1 |
| rewind | prep moves to the new branch, state done | rewinding -> done at 05:05:26 (9 min 41 s) |
| counted ledger | only 333,438 | ranges: 333,438 verified; frontier unchanged |
| old receipt resubmitted during the rewind | refused, not counted | "state cannot be read right now ... nothing was counted" |
| old receipt resubmitted after the rewind | refused as reorged, not counted | "chain reorganised under it ... nothing to do" |
| api/meta | the reorg visible to everyone | reorg {epoch 1, fork 333,438, depth 1, state done, detail /api/reorg/1}, reorg_alert none |

The new 333,439 (000000058842...) is proving on the CPU with main's worker (#836), for the last row below.

| new block | expected | seen |
|---|---|---|
| new 333,439 proved and accepted on the new branch | accepted, counted, frontier moves | accepted 07.12.2026 00:26:30 UTC after the board re-verified it (worker: "the coordinator re-verified your proof and put it on the board"); /api/block/333439: status proved, one proof (ghost:e89672), the orphaned proof listed apart under epoch 1 (ghost:f17446). Proved on CPU: chunks c00 6,450.6 s and c02 10,894.2 s, trie 10,728.3 s, final step 7,519.0 s. The frontier stays 0: this is a tip board (leaves only, no genesis spine), so "frontier moves" was the wrong expectation for it |

## 4. Found: the beta.2 worker's watchdog kills engine proves

The old 333,439 was killed twice by beta.2's worker: first at HAZYNC_FIRST_PROGRESS (1,800 s), then, relaunched at
14,400 s, again at 14,400 s although chunks c00-c02 had proved (2,931, 3,873 and 4,962 s): the old watchdog did not count
finished engine chunks as progress and never beat the claim. Fixed on main by #836 (activity = any output or the prove's
process-group CPU; the claim is beaten every tick; 3 h output-quiet and 24 h outer caps, neither retried); the new
333,439 runs on that worker.
