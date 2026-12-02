# Signet tip test on the v1.0.0-beta.1 release artefacts (02.12.2026)

The signet tip followed for a time-boxed run: each new signet block proved on one rented GPU as it was mined, and each
proof checked on hazync-coord under the pinned signet key, seaming onto the previous block's proof. Approved as a test
of about $2-3 (cap $3.00, at most 3 hours of pod time). Run A1 (30.11.2026) did the same on pre-release artefacts; this
run uses what v1.0.0-beta.1 ships.

## Result

**17 of 17 blocks proved and verified (333,419..333,435), 14 of them tip blocks detected by the node. From the node
seeing a block to its proof verified here: median 51 s, worst 82 s, best 43 s. Pod: 1x RTX A6000, 2.84 h at
$0.69/hr = ~$1.96** (RunPod's bill is the record). No failures. No pod left (the account listed 0 pods before and after).

| what | value |
|---|---|
| date | 02.12.2026, pod 14:33:37 - 17:23:49 CET |
| card | 1x NVIDIA RTX A6000, secure, $0.69/hr (the only listing in stock of A5000 / A40 / A6000 / L40S; A5000 $0.27, A40 $0.59 and L40S $1.09 had no stock) |
| caps | `--budget-usd 3` (stop at 0.85 of it) and `--minutes 170`; the minutes stopped it |
| boot | 87 s (SHA_OK KEYS_OK CUDART_OK GPU_OK, MID = 4d7e85ba); the smoke leaf 333,418 took 51 s (first CUDA start) |
| hzengine | release CUDA build `hazync-engine-x86_64-linux-gnu-cuda` 5c055f58 (= reproduce/hzengine.expected) |
| image / key | core-signet 4d7e85ba, pin b85307ad (reproduce/engine-release.tsv), keys from the release's hazync-keys-core-signet.tar.gz |
| host (pod + the check here) | signet host built from the v1.0.0-beta.1 tag, ef0ea48c (`cd prover && HAZYNC_LIBZYNC=1 HAZYNC_NETWORK=signet cargo build --release --locked -p host`; genesis tip 3b67ead0) |
| chain | linear: 333,419 a base step on prep's S(333,418) (the anchor), each later block a recursive step verifying the previous proof in-guest |
| pod busy | 865 s of the 10,212 s rented (8.5%); signet gave 14 blocks in 2.8 h, with gaps of 20-30 min |

Per block (`results.tsv` has every step; `blocks.jsonl` the raw record; `run.log` the controller's log). "node" is when
the controller saw the node report the height (polled every 5 s); "bundle" when prep's `leaf_<h>.bin` appeared;
"verified" when the proof fetched from the pod passed `verify-any <chain_h> 333419 --check-end` here (RANGE-OK
lo=333419 hi=h, end=board: the proof's end state equals prep's state_h.json).

| height | hash | node | bundle (prep ready) | prove on card | verified here | node -> verified |
|---|---|---|---|---:|---|---:|
| 333,419 | 00000001c9fd...057a | backlog | 14:35:02 | 92.5 s (base, 4 chunks) | 14:36:42 | (backlog) |
| 333,420 | 00000011092b...0c35 | backlog | 14:35:02 | 40.7 s | 14:37:31 | (backlog) |
| 333,421 | 000000074ddc...bf86 | backlog | 14:35:02 | 16.8 s (0 chunks) | 14:37:57 | (backlog) |
| 333,422 | 000000005e46...91fc | 14:59:34 | 14:59:39 | 66.8 s | 15:00:56 | 82 s |
| 333,423 | 0000000371d9...a668 | 15:05:31 | 15:05:36 | 32.9 s | 15:06:20 | 49 s |
| 333,424 | 000000017552...f22e | 15:06:45 | 15:06:50 | 27.3 s | 15:07:27 | 43 s |
| 333,425 | 00000007af13...aa54 | 15:09:32 | 15:09:37 | 28.4 s | 15:10:15 | 43 s |
| 333,426 | 0000001141f2...d496 | 15:23:31 | 15:23:36 | 41.7 s | 15:24:25 | 54 s |
| 333,427 | 000000090058...19c4 | 15:29:26 | 15:29:31 | 35.3 s | 15:30:14 | 48 s |
| 333,428 | 0000000b79ff...314f | 15:32:39 | 15:32:44 | 29.6 s | 15:33:22 | 43 s |
| 333,429 | 0000000bf372...d7b0 | 15:40:27 | 15:40:37 | 40.4 s | 15:41:26 | 59 s |
| 333,430 | 00000001be73...08b7 | 16:10:44 | 16:10:49 | 66.4 s | 16:12:06 | 82 s |
| 333,431 | 00000002968d...f4ca | 16:14:06 | 16:14:16 | 32.1 s | 16:14:54 | 48 s |
| 333,432 | 00000005d431...20c5 | 16:21:00 | 16:21:05 | 40.4 s | 16:21:54 | 54 s |
| 333,433 | 0000000b5578...3bc4 | 16:37:35 | 16:37:40 | 49.8 s | 16:38:41 | 66 s |
| 333,434 | 00000003bb39...8be8 | 17:07:53 | 17:07:58 | 66.9 s (3 chunks) | 17:09:15 | 82 s |
| 333,435 | 0000000e3b43...e871 | 17:15:51 | 17:15:56 | 36.9 s | 17:16:39 | 48 s |

Where the time goes (tip blocks): prep's bundle 5-10 s after the node; push 2 s; prove 27-67 s on the card (of it,
the signature hints pass 5-27 s on the pod's CPU and the aggregate 9-13 s); pack 1-2 s; fetch + the check here <1 s.
Prove time follows the block's signature count, as in A1.

The final proof, `chain_333435.bin` (277,611 bytes, kept on hazync-coord in the run directory), also passes the
release's standalone verifier (`hazync-verify-x86_64-linux-gnu --network signet --image 4d7e85ba --vk ... --vk-sha256
b85307ad --anchor state_333418.json --bitcoin-cli ...`): every check ok, CURRENT at the node's tip 333,435, except
`[FAIL] anchor_id is the GIVEN anchor at height 333418 -- NOT genesis`, which is the verdict an anchored (demo) chain
must get.

## Before renting: one block on the CPU (cpu_one_block.sh, cpu_333416.out)

Block 333,416 proved on hazync-coord's CPUs 0-7 (nice 10) with the release CPU hzengine 83be7c44, the same keys and the
signet host: **602 s** (hints 49.7 s, chunk + trie proofs 258.5 s, the rest the aggregate; 8.4 GiB peak when read mid-run), pack 0 s.
Checks of the packed proof:

- signet host `verify-any chain_333416.bin 333416 --check-end`: RANGE-OK ... end=board;
- **the release's (mainnet) host refuses it: `REJECT profile 0xf5, this coordinator's image commits 0xf1`**: the
  product host is built for one network, so the check here needs a signet host, which is never a release asset. The run
  used the signet host built from the tag for both proving and the check;
- the standalone verifier: as above (all ok but the NOT genesis anchor line).

## Failures and findings

This run: none. From run A1 (30.11-01.12.2026, never written up until now; its log, results and blocks are in
`a1_30_11/`): 1x A40 at $0.59/hr, pre-release artefacts (image 9a68319c, pin 96442cac, hzengine eb96f2e9, host
db46b47b), **59 of 60 blocks proved and verified** (333,160..333,218), node -> verified median 60 s, worst 132 s over
56 tip blocks, prove median 37.8 s, worst 98.7 s; pod 18.71 h, ~$11.04. Not fixed here (no code changed in this PR):

1. **A signet reorg ends a linear chain, and the controller cannot follow it.** Prep stopped before 333,219 with
   `PREP_STOPPED_REORG before block 333219: /root/signet-prep/blocks/REORG is there` (signet-prep's prep.log); after
   the rewind to 333,217 the new 333,219's bundle sat on another 333,218, and the pod refused it, correctly:
   `HAZYNC_LEAF_PREV: /workspace/tip/333218/chain_333218.bin's state at 333218 is not the bundle's S(333218) (tip
   fefb6ff4... vs f733bea9...): not the chain prep cut the witnesses on` (`a1_30_11/prove_333219.log`). tip_engine.py
   has no reorg path: it neither notices the node's tip changing hash nor re-proves from the fork point (the
   chain_<h> proofs to do it are kept on the pod).
2. **The controller waits for a bundle with no stall limit.** `run_blocks` sleeps until the next bundle or the
   deadline; with prep stopped, A1's pod idled from 05:22 to 15:15 (block 333,219 "detect-to-verified 34111 s"),
   ~9.9 h, ~$5.8 of the $11.04. Only the day cap (and the operator) ended it. A limit like "node ahead of the last
   bundle for N minutes = stall, harvest and release" would have saved it.
3. **`coordinator/tip_signet_a1.sh` names pre-release artefacts** (hzengine eb96f2e9, pin 96442cac, image 9a68319c):
   after v1.0.0-beta.1 its sha check refuses the release hzengine, and `tip_engine.py prepare` would refuse its keys
   against reproduce/engine-ids.expected (core-signet is now 4d7e85ba). `run_tip_test.sh` here is the same script on
   the release artefacts.
4. **No released binary checks a signet proof the way the controller does.** `verify-any` exists only in a host built
   for the proof's network (finding above), and the release ships only the mainnet host. The release's
   `hazync-verify` does take `--network signet`, so a reader has a released path; the controller's `--host` does not.

## Files

- `run_tip_test.sh`: the run (tip_engine.py's signet path with the release artefacts; `--live` rents);
- `cpu_one_block.sh`, `cpu_333416.out`, `cpu_333416_verify_standalone.log`: the CPU check before renting;
- `run.log`, `results.tsv`, `blocks.jsonl`, `artefacts.json`, `pod.json`: this run;
- `a1_30_11/`: run A1's log, results, blocks, artefacts and the 333,219 refusal.
