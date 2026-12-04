# The engine rig against Bitcoin Core v28.0 (02.12.2026, hazync-coord)

**Result: PASS. 97 of 97 cases give Core v28.0's accept/reject verdict** (36 accept, 61 reject), and Core's reason where
the rig requires it (`rig_reclassify.py`: "97 of 97 cases ran: AGREE 97"; `rig.sh`: "rig: ALL PASSED", exit 0).
No case changes verdict between Core v28.0 and the Core 31.1 run of 26.11.2026 (`engine/results/rig_engine`).

## What ran

- **The rig:** `scripts/libzync/ci/rig.sh` at the release commit 3f300611 (v1.0.0-beta.1), the driver CI's
  `libzync-rig` job runs (`.github/workflows/adversarial.yml`), here unsharded: `experimental/libzync-bench/core_rules/rig.py`
  builds a 232-block regtest base chain and each case's block with Core v28.0's own `test_framework`, gives each to
  `bitcoind` (`submitblock`, the reference) and to the regtest core guest, and `engine/scripts/rig_reclassify.py` reads the
  guest's verdicts (with its guest logs). `RIG_COINLOG=1`, so `missing_coin` is judged too.
- **Mode: EXECUTE ONLY, no proving, no GPU.** The engine's dev mode (`HAZYNC_ENGINE_DEV=1`) on the regtest METERING image
  `core-regtest-meter` (features regtest + bench-noverify): every guest run is executed and its claims checked, nothing
  proved. This is the mode CI uses.
- **Binaries:** the `libzync-hosts` artifact of the release commit's push run of `adversarial` (run 46766326096, built by CI
  from 3f300611): `host_reg` sha256, `hzengine`, and `keys/core-regtest-meter` (image id
  `f95b61dbda193271e29dcdd225f66fda24dc644541073c4a01261e72c9b57462`; the release core mainnet image of the same build is
  `b65280b6…`).
  - `hzengine` sha256 `83be7c442e5b7b29ced5ab88c7da5ff28447469200d725584874fd2dec2b02e9`
  - `host_reg` sha256 `e5e798201de16e334b60cfc878c702182cab761a81665b628130aa1028914e46`
- **Bitcoin Core v28.0:** `https://bitcoincore.org/bin/bitcoin-core-28.0/bitcoin-28.0-x86_64-linux-gnu.tar.gz`, sha256
  `7fe294b02b25b51acb8e8e0a0eb5af6bbafa7cd0c5b0e5fcbb61263104a82fbc`, checked against that release's `SHA256SUMS`
  (sha256 of the SUMS file `d1384c7cbb9027bc5642943d675d25f2edd88e34207e0aaa307babf097d6d023`): OK. `bitcoind -version`:
  "Bitcoin Core version v28.0.0"; the node reports `/Satoshi:28.0.0/`. The `test_framework` from
  `github.com/bitcoin/bitcoin` tag v28.0 at `110183746150428e6385880c79f8c5733b1361ba` (checked).
- **Command** (hazync-coord, `/root/rig-core28`, CPUs 0-7, nice 10; no other unit touched):

```sh
systemd-run --unit=rigcore28 --property=CPUAffinity=0-7 --property=Nice=10 --setenv=HOME=/root \
  --working-directory=/root/rig-core28 ... bash -c \
  "bash src/scripts/libzync/ci/rig.sh hosts/host_reg hosts/hzengine hosts/keys/core-regtest-meter \
     core/bitcoin-28.0/bin/bitcoind core/core-src out"
# src = git checkout 3f300611; hosts = gh run download 46766326096 -n libzync-hosts
```

  19:12:49 to 20:55:51 UTC (103 min), rig.sh exit 0.

## Raw labels and the reclassification

`rig.py`'s own summary is "RIG 97 cases, 87 agree, 0 deferred, 10 to look at". The 10 are the known reading issue of the
engine (`engine/results/rig_engine`): 8 HOST-FAIL (`missing_coin`, `spend_spent_coinbase`, `time_equal_mtp`, `bad_version`,
`bad_bits`, `unknown_prev`, `version_1`, `version_2`: the guest refused by panic and its reason is in the guest log, not
the host's text) and 2 REASON (`double_spend_in_block`, `spend_later_in_block`: the reason is in the whole guest log, the
host passes on its last lines). `rig_reclassify.py` applies `rig.py`'s own `in_guest` and `reason_ok` rules to the host
text plus each case's guest logs: all 10 AGREE with Core's reason, every other case unchanged. The CI jobs of the same
commit gave the same (shard 0: 49/49, shard 1: 48/48, both on Core 28.0). Files: `reclassified.txt` (the final
labels), `rig_verdicts_raw.txt` (`rig.py`'s per-case lines).

## Against Core 31.1 (26.11.2026)

Same 96 cases plus `tap_heap_794` (the 31.1 work ran it separately: accept on both). **No accept/reject verdict differs.**
Only Core's reason STRING differs, in 15 cases, and the rig accepts either as that rule:
- 14 script failures: Core 28.0 reports a failed script check from its check queue as `block-validation-failed`
  (`validation.cpp` ConnectBlock, v28.0); Core 31.1 reports `block-script-verify-flag-failed`. `rig.py` already maps
  both (its comment at the reason table).
- `cb_missing`: Core 28.0's `submitblock` answers `decode-failed` (the block without a coinbase fails its decode
  check), Core 31.1 answers `bad-cb-missing`. Rejected by both; the guest refuses it.

## Every case

| case | Core v28.0 verdict | Core v28.0 answer | guest | Core 31.1 answer (26.11) | difference |
|---|---|---|---|---|---|
| `bad_bits` | reject | `bad-diffbits` | AGREE | `bad-diffbits` | same |
| `bad_merkle` | reject | `bad-txnmrklroot` | AGREE | `bad-txnmrklroot` | same |
| `bad_version` | reject | `bad-version(0x00000003)` | AGREE | `bad-version(0x00000003)` | same |
| `bip30_child_of_repeat` | accept | `accept` | AGREE | `accept` | same |
| `bip30_repeat_spent` | accept | `accept` | AGREE | `accept` | same |
| `bip30_repeat_unspent` | reject | `bad-txns-BIP30` | AGREE | `bad-txns-BIP30` | same |
| `bip68_disabled` | accept | `accept` | AGREE | `accept` | same |
| `bip68_height_met` | accept | `accept` | AGREE | `accept` | same |
| `bip68_height_unmet` | reject | `bad-txns-nonfinal` | AGREE | `bad-txns-nonfinal` | same |
| `bip68_time_met` | accept | `accept` | AGREE | `accept` | same |
| `bip68_time_unmet` | reject | `bad-txns-nonfinal` | AGREE | `bad-txns-nonfinal` | same |
| `bip68_uint_version` | reject | `bad-txns-nonfinal` | AGREE | `bad-txns-nonfinal` | same |
| `bip68_v1_ignored` | accept | `accept` | AGREE | `accept` | same |
| `cb_exact` | accept | `accept` | AGREE | `accept` | same |
| `cb_fee_too_much` | reject | `bad-cb-amount` | AGREE | `bad-cb-amount` | same |
| `cb_missing` | reject | `decode-failed` | AGREE | `bad-cb-missing` | reason string differs, verdict same |
| `cb_multiple` | reject | `bad-cb-multiple` | AGREE | `bad-cb-multiple` | same |
| `cb_overpay` | reject | `bad-cb-amount` | AGREE | `bad-cb-amount` | same |
| `cb_script_long` | reject | `bad-cb-length` | AGREE | `bad-cb-length` | same |
| `cb_script_short` | reject | `bad-cb-length` | AGREE | `bad-cb-length` | same |
| `cb_wrong_height` | reject | `bad-cb-height` | AGREE | `bad-cb-height` | same |
| `chain_in_block` | accept | `accept` | AGREE | `accept` | same |
| `cltv_future` | reject | `block-validation-failed` | AGREE | `block-script-verify-flag-failed` | reason string differs, verdict same |
| `cltv_met` | accept | `accept` | AGREE | `accept` | same |
| `csv_op_met` | accept | `accept` | AGREE | `accept` | same |
| `csv_op_unmet` | reject | `bad-txns-nonfinal` | AGREE | `bad-txns-nonfinal` | same |
| `double_spend_in_block` | reject | `bad-txns-inputs-missingorspent` | AGREE | `bad-txns-inputs-missingorspent` | same |
| `exactly_mature` | accept | `accept` | AGREE | `accept` | same |
| `high_hash` | reject | `high-hash` | AGREE | `high-hash` | same |
| `in_below_out` | reject | `bad-txns-in-belowout` | AGREE | `bad-txns-in-belowout` | same |
| `locktime_final_seq` | accept | `accept` | AGREE | `accept` | same |
| `locktime_height_future` | reject | `bad-txns-nonfinal` | AGREE | `bad-txns-nonfinal` | same |
| `locktime_height_ok` | accept | `accept` | AGREE | `accept` | same |
| `locktime_time_mtp` | reject | `bad-txns-nonfinal` | AGREE | `bad-txns-nonfinal` | same |
| `locktime_time_past` | accept | `accept` | AGREE | `accept` | same |
| `merkle_mutated` | reject | `bad-witness-merkle-match` | AGREE | `bad-witness-merkle-match` | same |
| `missing_coin` | reject | `bad-txns-inputs-missingorspent` | AGREE | `bad-txns-inputs-missingorspent` | same |
| `multisig_dummy` | reject | `block-validation-failed` | AGREE | `block-script-verify-flag-failed` | reason string differs, verdict same |
| `multisig_ok` | accept | `accept` | AGREE | `accept` | same |
| `multisig_order` | reject | `block-validation-failed` | AGREE | `block-script-verify-flag-failed` | reason string differs, verdict same |
| `no_commit_no_witness` | accept | `accept` | AGREE | `accept` | same |
| `nonce_too_big_witness` | reject | `bad-witness-nonce-size` | AGREE | `bad-witness-nonce-size` | same |
| `one_short_of_mature` | reject | `bad-txns-premature-spend-of-coinbase` | AGREE | `bad-txns-premature-spend-of-coinbase` | same |
| `oversize_weight` | reject | `bad-blk-length` | AGREE | `bad-blk-length` | same |
| `p2sh_ok` | accept | `accept` | AGREE | `accept` | same |
| `p2sh_redeem_fails` | reject | `block-validation-failed` | AGREE | `block-script-verify-flag-failed` | reason string differs, verdict same |
| `premature` | reject | `bad-txns-premature-spend-of-coinbase` | AGREE | `bad-txns-premature-spend-of-coinbase` | same |
| `prevout_null` | reject | `bad-txns-prevout-null` | AGREE | `bad-txns-prevout-null` | same |
| `script_fails` | reject | `block-validation-failed` | AGREE | `block-script-verify-flag-failed` | reason string differs, verdict same |
| `sig_high_s` | accept | `accept` | AGREE | `accept` | same |
| `sig_must_fail` | accept | `accept` | AGREE | `accept` | same |
| `sig_must_fail_but_good` | reject | `block-validation-failed` | AGREE | `block-script-verify-flag-failed` | reason string differs, verdict same |
| `sig_not_der` | reject | `block-validation-failed` | AGREE | `block-script-verify-flag-failed` | reason string differs, verdict same |
| `sig_p2pkh` | accept | `accept` | AGREE | `accept` | same |
| `sig_p2pkh_other_key` | reject | `block-validation-failed` | AGREE | `block-script-verify-flag-failed` | reason string differs, verdict same |
| `sig_p2wpkh` | accept | `accept` | AGREE | `accept` | same |
| `sig_p2wpkh_bad` | reject | `block-validation-failed` | AGREE | `block-script-verify-flag-failed` | reason string differs, verdict same |
| `sig_zero_r` | reject | `block-validation-failed` | AGREE | `block-script-verify-flag-failed` | reason string differs, verdict same |
| `sigops_at_limit` | accept | `accept` | AGREE | `accept` | same |
| `sigops_limit` | reject | `bad-blk-sigops` | AGREE | `bad-blk-sigops` | same |
| `sigops_p2sh_over` | reject | `bad-blk-sigops` | AGREE | `bad-blk-sigops` | same |
| `sigops_p2sh_under` | accept | `accept` | AGREE | `accept` | same |
| `sigops_witness_over` | reject | `bad-blk-sigops` | AGREE | `bad-blk-sigops` | same |
| `sigops_witness_under` | accept | `accept` | AGREE | `accept` | same |
| `spend_later_in_block` | reject | `bad-txns-inputs-missingorspent` | AGREE | `bad-txns-inputs-missingorspent` | same |
| `spend_spent_coinbase` | reject | `bad-txns-inputs-missingorspent` | AGREE | `bad-txns-inputs-missingorspent` | same |
| `split_tx` | accept | `accept` | AGREE | `accept` | same |
| `split_tx_bad` | reject | `bad-txns-nonfinal` | AGREE | `bad-txns-nonfinal` | same |
| `tap_heap_794` | accept | `accept` | AGREE | `-` | not in that run (accept on 26.11 evening, own run) |
| `taproot_key` | accept | `accept` | AGREE | `accept` | same |
| `taproot_key_bad` | reject | `block-validation-failed` | AGREE | `block-script-verify-flag-failed` | reason string differs, verdict same |
| `taproot_script` | accept | `accept` | AGREE | `accept` | same |
| `taproot_script_bad_sig` | reject | `block-validation-failed` | AGREE | `block-script-verify-flag-failed` | reason string differs, verdict same |
| `taproot_tweak_parity` | reject | `block-validation-failed` | AGREE | `block-script-verify-flag-failed` | reason string differs, verdict same |
| `time_above_mtp` | accept | `accept` | AGREE | `accept` | same |
| `time_equal_mtp` | reject | `time-too-old` | AGREE | `time-too-old` | same |
| `tx_64_bytes` | accept | `accept` | AGREE | `accept` | same |
| `tx_dup_inputs` | reject | `bad-txns-inputs-duplicate` | AGREE | `bad-txns-inputs-duplicate` | same |
| `tx_huge_out` | reject | `bad-txns-vout-toolarge` | AGREE | `bad-txns-vout-toolarge` | same |
| `tx_negative_out` | reject | `bad-txns-vout-negative` | AGREE | `bad-txns-vout-negative` | same |
| `tx_no_inputs` | reject | `decode-failed` | AGREE | `decode-failed` | same |
| `tx_no_outputs` | reject | `bad-txns-vout-empty` | AGREE | `bad-txns-vout-empty` | same |
| `tx_null_prevout` | reject | `bad-cb-multiple` | AGREE | `bad-cb-multiple` | same |
| `tx_total_huge` | reject | `bad-txns-txouttotal-toolarge` | AGREE | `bad-txns-txouttotal-toolarge` | same |
| `txns_duplicate` | reject | `bad-txns-duplicate` | AGREE | `bad-txns-duplicate` | same |
| `unknown_prev` | reject | `prev-blk-not-found` | AGREE | `prev-blk-not-found` | same |
| `valid_empty` | accept | `accept` | AGREE | `accept` | same |
| `valid_p2wsh` | accept | `accept` | AGREE | `accept` | same |
| `valid_spend` | accept | `accept` | AGREE | `accept` | same |
| `valid_zero_fee` | accept | `accept` | AGREE | `accept` | same |
| `version_1` | reject | `bad-version(0x00000001)` | AGREE | `bad-version(0x00000001)` | same |
| `version_2` | reject | `bad-version(0x00000002)` | AGREE | `bad-version(0x00000002)` | same |
| `version_4` | accept | `accept` | AGREE | `accept` | same |
| `weight_over` | reject | `bad-blk-weight` | AGREE | `bad-blk-weight` | same |
| `weight_under` | accept | `accept` | AGREE | `accept` | same |
| `witness_mismatch` | reject | `bad-witness-merkle-match` | AGREE | `bad-witness-merkle-match` | same |
| `witness_no_commit` | reject | `unexpected-witness` | AGREE | `unexpected-witness` | same |
