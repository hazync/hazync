#!/usr/bin/env python3
"""Generate docs/COORDINATOR_REFERENCE.md from the coordinator's own source.

    python3 scripts/gen-coordinator-reference.py            # rewrite the doc
    python3 scripts/gen-coordinator-reference.py --check    # fail if the committed doc has drifted
    python3 scripts/gen-coordinator-reference.py --control  # prove --check can fail

WHY GENERATED. `/api/rotate` shipped in #113 and was documented nowhere; `claim`, `beat` and several
environment variables were each described in a different doc with a different default. A hand-kept API
reference drifts the day a route is added. So the facts that CAN be read from the code — every route,
every environment variable, its default as written, where it is read, which handlers check a signature,
which status codes a handler returns — are read from it, with `ast` rather than regex, so a reformat does
not change the answer.

What cannot be derived is a one-line MEANING. That lives in the maps below, and they are held to the code
in both directions: a route or variable with no description fails, and a description for something the
code no longer has fails. That is what stops the maps rotting the way a hand-written page does.

The output deliberately carries no line numbers, timestamps or commit ids, so it changes only when the
code's behaviour does.
"""
import argparse
import ast
import difflib
import os
import re
import shutil
import sys
import tempfile
import tokenize

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOC = "docs/COORDINATOR_REFERENCE.md"
SOURCES = {
    "server": "coordinator/server.py",
    "cli": "coordinator/hazync",
    "launcher": "coordinator/run-workers.sh",
    "nginx": "coordinator/deploy/nginx-hazync.conf",
}

# ── hand-written meanings, each checked against the handler when written ─────────────────────────────
# Keyed "METHOD path" exactly as extracted. Prefix routes end in "/" plus a placeholder.
ROUTES = {
    "GET /api/state":
        "Board snapshot: `progress`, `blocked` (the frontier's next block and why), the board window, "
        "`leaderboard`, `recent` submissions, `claims`, `fold_claims` (#333), `frontier_proof`, `timeline`, `signatures`, "
        "`verify_mode`. ⛔ **`vranges` is NOT included by default** (#543): the list reached 19.8 MB and 33 s and the endpoint 504'd at the edge, so nothing could read it. Fetch it from `/api/vranges`, which has its own cache and `ETag`, or ask for `?full=1`. `?slim=1` is still accepted and is now the default behaviour. Coalesced for `STATE_CACHE_TTL` (`state_cached`).",
    "GET /api/vranges":
        "The full verified-range index (`lo`, `hi`, `handle`, `fold`, `proof` link), built by "
        "`build_vranges`. Single-flight cache for `VRANGES_CACHE_TTL`; weak `ETag`, `304` on "
        "`If-None-Match`.",
    "GET /api/blockstatus":
        "Every block's furthest state as runs `[lo, hi, status]` (3 proven, 4 folded, 5 anchored). "
        "`?prover=<handle>` keeps only ranges that prover proved; `404` for an unknown handle. `ETag`/`304`.",
    "GET /api/block/<height>":
        "Everything about one block: proofs covering it, who anchored it, a live claim, a public sponsor. "
        "`400` unless the segment is 1-9 digits; `404` above the chain tip. A live fold claim covering the block is `fold_claim` (#333).",
    "GET /api/sponsor":
        "Sponsorship settings: `open`, `max_blocks`, `payments` (true once BTCPay is configured: `payments_enabled()`), `priced`, `bands`, "
        "`btc_usd`, `name_max`. See `docs/COORDINATOR.md`.",
    "GET /api/sponsor/quote":
        "Minimum USD and sats for `?lo=&hi=`. Answers while sponsorship is closed; refuses spans that are "
        "not open (proven, anchored, claimed or already held).",
    "GET /api/sponsor/status/<token>":
        "One sponsorship, looked up by the sha256 of its private token (`[A-Za-z0-9_-]{16,128}`); "
        "`404` otherwise.",
    "GET /api/sponsors":
        "Public table of sponsorships whose status is paid, proving or proven and whose settled amount "
        "covers the minimum (`SPONSOR_PUBLIC_SQL`).",
    "GET /api/provers":
        "Every contributor with work, best first, for hazync.org/provers/. Same rows as `/api/state`'s "
        "`leaderboard` and built by the same `prover_rows()`, but NOT truncated — state ships eight "
        "because the block map polls it every ten seconds. Moderated keys are hidden here as there; "
        "`progress.contributors` counts them, so the tile and this list differ on purpose. Cached "
        "`PROVERS_TTL`.",
    "GET /api/donations":
        "Public donations record for hazync.org/donations/: every settled BTCPay invoice reduced to date "
        "and amount, newest first, cached for `DONATIONS_TTL`. Publishes no txid, address or invoice id "
        "— that would make the whole donations wallet public. Amounts are `paidAmount` (what arrived), "
        "not `amount` (what the invoice asked for). Returns `{error}` rather than an empty list when "
        "BTCPay cannot be read, so a failure never renders as 'nobody has ever donated'.",
    "GET /api/pick":
        "Advice only, claims nothing: the first block after the frontier that is not proven here or at a "
        "peer, not held, not (on the first pass) being proven at a peer, and has a witness. `404` if none.",
    "GET /api/meta":
        "Pre-flight: `method_id` (the `method-id` output of `HAZYNC_HOST`), `frontier`, `reproduce` "
        "(`reproduce/METHOD_ID`) and `source_sha256` of the running `server.py`; the newest `reorg`, `reorg_alert`, "
        "and `tip_run` (REORG.md §19: the handover height, each run's highest bundle, the tip run's position; null with "
        "one run).",
    "GET /api/spinelease":
        "Who holds the anchor lease: `{held, holder, since, until, ttl}`, or `{held: false, ttl}` when nobody does.",
    "GET /api/foldable":
        "Sibling pairs of the canonical fold tree whose parent is not yet verified. `?limit=` clamped to "
        "1-32, default 32 (`FOLDABLE_DEFAULT`; 8 before #333). A pair under a live fold claim is left out.",
    "GET /api/spine":
        "Spine head metadata (`lo`, `hi`, `out_tip`, `out_leaves`, `range_work`, `sha256`, `bytes`, "
        "`handle`, `pubkey`, `ts`); `404` before the first spine.",
    "GET /api/spine/segments":
        "Who absorbed each block into the spine, as runs keyed on pubkey (#244). Cached for "
        "`VRANGES_CACHE_TTL`.",
    "GET /api/spine/proof":
        "The spine receipt bytes, served as `hazync-spine-1-<hi>.hzk`. Check with `hazync-verify`.",
    "GET /api/zync/proof":
        "The receipt the zyncAPP facts are at (`ZYNC_PROOF`, kept beside the facts by the zAPP follower: `hazync-engine-zapp-follow-tip` on the engine board), served "
        "as `hazync-zapp.hzk`; `404` when unset or missing. Untrusted: the page verifies it, then checks each fact "
        "against it.",
    "GET /api/zapp/deposit/<rest>":
        "Deposit zAPP bundles, relayed from the box's own bundle builder when `ZAPP_DEPOSIT_URL` is set: only `/tip` "
        "and `/deposit/<txid>` (64 lowercase hex); anything else is `400` before it reaches the service, `404` when no "
        "service is set, `502` when it is down or its answer is over 4 MiB. Untrusted: the page checks the bundle "
        "against the reader's own question.",
    "GET /api/zync/<rest>":
        "zyncAPP facts (hazync.org/zapp/), relayed from the box's own `zync-serve` when `ZYNC_SERVE_URL` is set: only "
        "`/tip`, `/trie/balance/<spk>`, `/trie/history/<spk>` and `/trie/coin/<spk>/<txid>/<vout>`; anything else is "
        "`400` before it reaches the service, a query string is dropped (but `at=<height>`, passed on as a height with "
        "`ZYNC_RELAY_AT=1`), `404` when no service is set, `502` when it is down. Untrusted: the page checks every fact "
        "against a proof it verifies itself.",
    "GET /api/zapp/deposit/<rest>":
        "Deposit bundles, relayed from the box's own deposit builder when `ZAPP_DEPOSIT_URL` is set: only `/tip` and "
        "`/deposit/<txid>`; anything else is `400` before it reaches the service, `404` when no service is set, `502` "
        "when it is down or its answer is over 4 MiB (a 4xx or 503 from the service is passed on). Untrusted: the page "
        "checks the bundle against the reader's own question. (Coin liveness is relayed the same way under "
        "`/api/zapp/live/`, with `ZAPP_LIVE_URL`: only `/tip`, `/live/<height|tip>/<txid>/<vout>` and "
        "`/supply/<proof tip>/<height>`, a block's coin totals for the page to check against the proof.)",
    "GET /api/x/<rest>":
        "The explorer data service (`coordinator/explorer_api.py`), relayed when `EXPLORER_URL` is set: only "
        "`/blocks?n=`, `/block/<height>`, `/tx/<txid>`, `/engine`, `/race`, `/edge?lo=&n=` and `/headers?lo=&n=` (up to 2,016 raw headers, for `hazync headers --to-tip`), the query rebuilt from "
        "whole numbers; anything else is `400` before it reaches the service, `404` when no service is set, `502` "
        "when it is down or its answer is over 16 MiB. Block contents come from the box's node, not from a proof.",
    "GET /api/proof/<id>":
        "A retained verified receipt for range id `n` or `lo-hi`, served as `hazync-<lo>[-<hi>].hzk`. The "
        "id is shape-checked by `parse_any_range` before it becomes a path. Re-verify with "
        "`host verify-any <file> <lo>`, which needs the state before `lo`: the leaf bundle from "
        "`/api/witness/<lo>` saved as `leaf_<lo>.bin` in `$HAZYNC_BRIDGE_OUT` (the host defaults to `/root/bridge_bundles`); none is needed for `lo` = 1.",
    "GET /api/witnesses":
        "Bulk bundle sync (#69): a streamed tar of `MANIFEST.json` (`served`, `missing`) then the bundles "
        "for `?from=&count=`, `count` at most `BULK_MAX`. `400` on a malformed request.",
    "GET /api/witness/<height>":
        "One block's prepared input, served raw from `bundle_path()`: on a libzync (`HAZYNC_LIBZYNC=1`) board the "
        "binary leaf bundle `leaf_<n>.bin` (`LZLEAF` magic) from the bridge directory; on a first-design (CORE) board the bridge "
        "bundle `bundle_<n>.json`; else the legacy `block_<n>.json`. Accepts a height or a range id (its `lo`). "
        "`404` if none exists: the public board prunes a leaf once its block is proved below the frontier, so it "
        "serves block 1 and blocks near the frontier.",
    "GET /<path>":
        "Static files under `COORD_WEB`, contained to that directory; `/` serves `index.html`. Not rate "
        "limited.",
    "OPTIONS *":
        "CORS pre-flight: `204` with `Access-Control-Allow-Origin: *`.",
    "POST /api/submit":
        "Submit a receipt for range id `range`, signed over the receipt bytes. A range wider than one "
        "block must be tiled exactly by verified ranges (a fold, #281). Blocks held for a sponsorship are "
        "accepted only from that sponsorship's registered key. Verified with `host verify-any`; a bad "
        "signature or proof is `422`, not `403`. No prior claim is required.",
    "POST /api/claim":
        "Take the earliest block that is not proven or held, width 1; frontier+1 is re-offered first when "
        "a cover of it cannot seam (#281). A claim signed by its key over `claim:<nonce>:<ts>` (within "
        "`BEAT_SKEW`) speaks for that key: the per-key cap and the re-take wait count signed and unsigned claims "
        "apart, and a signature that does not verify is refused, not treated as unsigned (#310). Unsigned claims "
        "are accepted unless `CLAIM_REQUIRE_SIG=1`. A `nonce` makes a retried claim return the same block (#268); a signed claim's nonce must be 16-64 hex, since it is also the claim's id that `/api/release` names. "
        "Advisory: `submit` never requires it.",
    "POST /api/spine":
        "Submit a new spine head, signed over the receipt. `host verify-range` must pass (full genesis "
        "pin), then `verify-any` supplies `lo`/`hi`; `lo` must be 1 and `hi` must exceed the current head "
        "(`409` otherwise). Recorded as a `spine:1-<hi>` submission.",
    "POST /api/spinelease":
        "Take or renew the anchor lease, so only one worker extends the spine at a time and the others fold instead "
        "of racing it. Signed by its key over `spinelease:<ts>` (`spinelease:release:<ts>` with `release: true`) "
        "within `BEAT_SKEW`. The holder asking again renews it for `SPINE_LEASE_TTL` seconds; another key gets `409` "
        "with `holder` and `until`; a release from the holder frees it at once. Held in memory. Advisory: "
        "`POST /api/spine` accepts any spine that advances, lease or not.",
    "POST /api/foldclaim":
        "Reserve one pair offered by `/api/foldable` for `FOLD_CLAIM_TTL` seconds, so other folders are not "
        "offered it (#333). Signed by its key over `foldclaim:<result>:<nonce>:<ts>` within `BEAT_SKEW`. Only a key "
        "with a verified submission may hold one (`403` with `unproven` otherwise), at most `FOLD_CLAIM_CAP` at a "
        "time (`429`); `409` if another key holds the pair or it is already proven. The holder asking again gets its "
        "claim back, never extended. Held in memory. Advisory: `submit` accepts a valid fold from anyone, and a "
        "verified fold releases its claim.",
    "POST /api/beat":
        "Keep the caller's own claim alive. Signed over `<range>:<ts>` with `ts` as integer seconds within "
        "`BEAT_SKEW`. Only the assignee of a live claim may beat it, and not past `CLAIM_MAX`. Rejected "
        "beats are logged (`log_beat_rejection`).",
    "POST /api/release":
        "Hand a claimed block back before its claim lapses (#725). A release gives back ONE claim: the key's LIVE claim on `range`, and only if it is the claim named by `claim` (the `nonce` that claim was made with; 16-64 hex, which a signed claim's nonce must be). The row goes back to `open` and `claim()` offers it to anyone at once. Signed over `release:<range>:<claim>:<nonce>:<ts>`; `ts` integer seconds within `BEAT_SKEW`; `nonce` 16-64 hex, fresh per release. The same signed release sent again gets the first answer and changes nothing (nonces kept in memory for 2 x `BEAT_SKEW`); a nonce reused for another block is `409`. `409` with a `status`: `verified` (already proven), `lapsed`, `unreleasable` (an unsigned claim, which has no id to name), `reclaimed` (the key holds the block under a later claim than the one named: that claim stays); someone else's claim is `409` too, a block with no row `404`. Used by `hazync run` on SIGTERM/Ctrl-C and by `hazync release <n> <claim>`. Deploy the coordinator before the worker and the app.",

    "POST /api/rotate":
        "Off by default: `410` unless `ROTATE_ENABLED=1` (#311). Key rotation (#113): both `old_pubkey` and "
        "`new_pubkey` sign `hazync-rotate-v1:<old>:<new>:<ts>` "
        "(`rotate_message`), `ts` within `ROTATE_MAX_SKEW`. Refuses keys on the moderation list, an old key "
        "that already rotated (`409`) and cycles. Records an edge in `rotations`; `vranges` and "
        "`submissions` are not rewritten, the old key keeps working, and its work resolves to the head. "
        "Used by `hazync rotate`.",
    "GET /api/bot/<rest>":
        "The sponsor bot's API (#351), read side: `/api/bot/queue` (sponsorships that hold, oldest payment first, "
        "each with `todo`, the heights nobody has proven), `/api/bot/blocks?h=` (up to 2,000 heights: `covered`, "
        "`proofs` by key and time, a live `claimed`, `held`), `/api/bot/sponsorship/<id>` (name, status, `held`). "
        "Only a direct loopback connection with no `X-Forwarded-For`, signed with the key in "
        "`SPONSOR_BOT_PUBKEY_FILE`: `X-Hazync-Bot-Ts`, `X-Hazync-Bot-Nonce`, `X-Hazync-Bot-Sig` over "
        "`bot_message` (method, path with query, ts, nonce, body hash); a nonce is used once. `401` unsigned or "
        "stale, `403` wrong key, replay or not loopback, `503` no key configured. Not rate limited.",
    "POST /api/bot/<rest>":
        "The sponsor bot's API (#351), write side, signed and loopback-only as above: `/api/bot/key` "
        "`{pubkey, sponsorship_id, handle}` registers a key in `sponsor_keys` only for a sponsorship that holds and "
        "only with the handle its name gives (the trial key, `sponsorship_id` null, only as `SPONSOR: Hazync "
        "trial`), never for a second sponsorship (`409`); `/api/bot/proving` `{sponsorship_id}` moves `paid` to "
        "`proving` only while it holds (`409` otherwise); `/api/bot/reconcile` marks proven every hold whose "
        "span is covered.",
    "POST /api/sponsor":
        "Sponsorship request `{lo, hi, name, amount_sats}`. `503` unless `SPONSOR_OPEN=1`; "
        "`amount_sats` must reach the span's minimum. Returns `202` with the private status token once; only "
        "its sha256 is stored. Without payments connected it only records the request. With BTCPay connected "
        "it opens an invoice for the pledge in sats (status `invoiced`, `checkout_url` in the answer) that holds "
        "the blocks while it is open; `503` if BTCPay fails (nothing recorded), `429` over the unpaid-hold caps.",
}

# Keyed "<source key>:<NAME>".
ENV = {
    "server:ZAPP_LIVE_URL": "The local coin-liveness service behind `/api/zapp/live/*` (e.g. `http://127.0.0.1:8603`). Unset: `404`.",
    "server:ZAPP_DEPOSIT_URL": "The local deposit bundle builder behind `/api/zapp/deposit/*` (e.g. `http://127.0.0.1:8604`). Unset: `404`.",
    "server:ZYNC_PROOF": "The receipt `/api/zync/proof` serves: the proof of 1..H the zync-serve facts are at. Unset: `404`.",
    "server:ZYNC_SERVE_URL": "The local `zync-serve` behind `/api/zync/*` (e.g. `http://127.0.0.1:8601`). Unset: no relay.",
    "server:ZYNC_RELAY_AT": "`1`: the relay passes `?at=<height>` on (zync-serve's tip mode serves two heights, ZAPP_FOLLOWER Z4). Unset: dropped (an older zync-serve refuses it).",
    "server:ZAPP_LIVE_URL": "The local coin-liveness producer behind `/api/zapp/live/*` (e.g. `http://127.0.0.1:8603`). Unset: `404`.",
    "server:ZAPP_DEPOSIT_URL": "The local deposit bundle builder behind `/api/zapp/deposit/*` (e.g. `http://127.0.0.1:8604`). Unset: `404`.",
    "server:EXPLORER_URL": "The local explorer data service behind `/api/x/*` (e.g. `http://127.0.0.1:8606`). Unset: `404`.",
    "server:HAZYNC_LZ_TIP_FROM": "D1 (REORG.md §19): the first block the TIP RUN serves (X); blocks below come from the board pass. `0`: one run.",
    "server:HAZYNC_LZ_TIP_STATE_DIR": "The tip run's `out/` (its `state_<h>.json` for h >= X - 1, `PREP_TIP.json`, `REWIND`, `reorg/records`).",
    "server:HAZYNC_LZ_TIP_BRIDGE_OUT": "The tip run's leaf bundles (blocks from X).",
    "server:HAZYNC_LZ_TIP_REORG_DIR": "The tip run's reorg records. Default: `<HAZYNC_LZ_TIP_STATE_DIR>/reorg/records`.",
    "server:HAZYNC_LZ_TIP_REORG_ACK_DIR": "Where its records are acked (the tip run's prep `HAZYNC_REORG_ACK_DIR`); must differ from the board pass's (start-up refuses one directory for both, exit 3).",
    "server:HAZYNC_LZ_BLOCKS_DIR": "The board pass's block directory (its fetcher's): a reorg stop marker there (blocks/REORG, REORG_TOO_DEEP) fences the run above its fork. Unset: no fence.",
    "server:HAZYNC_LZ_TIP_BLOCKS_DIR": "The tip run's block directory: the same fence for the tip run (REORG.md §19, review MEDIUM 2).",
    "server:TIP_CLAIM_FIRST": "`1`: claims hand out the tip run's blocks before the backfill's, to workers able to prove them (`tip: true` in the claim, or earned: TIP_CLAIM_EARNED_S). Off by default; the shipped tip-run.conf sets it (REORG.md §19, decision 3).",
    "server:TIP_CLAIM_EARNED_S": "Seconds: a worker whose single tip block was verified within this of its claim gets tip blocks first without saying `tip: true`.",
    # coordinator/server.py
    "server:COORD_PORT": "Listen port.",
    # reorg handling (docs/libzync/REORG.md §5–§7)
    "server:HAZYNC_LZ_STATE_DIR": "prep's state directory (its `out/`). The backstop compares every verified range "
                                  "with the block hashes in its `state_<h>.json`; it also gives the default record "
                                  "directory. Unset: no reorg handling.",
    "server:HAZYNC_LZ_REORG_DIR": "Where prep writes reorg records. Default `$HAZYNC_LZ_STATE_DIR/reorg/records`.",
    "server:HAZYNC_LZ_REORG_ACK_DIR": "Where the coordinator writes its ack of an applied record. Default: the record "
                                      "directory. On hazync-proof prep runs as root, so point both sides at a "
                                      "directory this service owns.",
    "server:REORG_POLL_S": "Seconds between scans of the record directory.",
    "server:REORG_FAILURE_GRACE": "Seconds after a rewind during which a failed verification of an orphaned block "
                                  "answers `409 reorged` and is not counted against the block. Default `CLAIM_MAX`.",
    "server:SPINE_HEADS_KEEP": "Blocks of spine heads kept below the head (`spine/heads/`) so a rewind can fall back "
                               "to a kept head.",
    "server:COORD_CRASH_FILE": "Test hook for the end-to-end harness: if this file exists, a rewind dies between its "
                               "file moves and its commit, as a crash would. Never set in production.",
    "server:REORG_AUTO_MAX_DEPTH": "A rewind deeper than this below the highest verified block is never applied from "
                                   "a record, only by a person with `--reorg-to`.",
    "server:REORG_BACKSTOP_S": "Seconds between backstop runs (verified ranges against prep's chain; writes "
                               "`meta.reorg_backstop_at`).",
    "server:REORG_REWIND_QUIET_S": "Seconds prep's `out/REWIND` keeps the backstop quiet; an older one no longer does.",
    "server:REORG_META_TTL": "Seconds `/api/meta`'s `reorg` block is cached.",
    "server:LZ_HANDOVER_AT": "Handover height H: the first block the new image proves (docs/HANDOVER.md). With the old "
                             "image's host the board is in the `pre` era (nothing reaches H); with a host whose lineage "
                             "pins a handover at H it is `post` (claims start at H+1; block H arrives as the [1..H] spine). "
                             "`0`: no handover.",
    "server:LZ_HANDOVER_ERA": "`pre` or `post`: stands in for the host's lineage in mock mode (tests). Unset in production.",
    "server:COORD_BIND": "Listen address. Use `127.0.0.1` behind a reverse proxy; a non-loopback bind in an "
                         "insecure mode refuses to start (see `COORD_ALLOW_PUBLIC_INSECURE`).",
    "server:COORD_DB": "SQLite database path.",
    "server:COORD_WEB": "Directory served as static files.",
    "server:TIP_HEIGHT": "Floor for `chain_tip()`, which bounds acceptable range ids and the progress "
                         "denominator.",
    "server:TIP_CACHE_TTL": "Seconds `_servable_high()` caches the highest block with a bundle on disk.",
    "server:TIP_FILE": "File holding the node's height, written by `deploy/hazync-node-tip.*`.",
    "server:TIP_FILE_MAX_AGE": "Seconds after which `TIP_FILE` is ignored as stale.",
    "server:RANGE_SIZE": "Width of a board row, the legacy claim grid, and the default `BULK_MAX`.",
    "server:SEED_RANGES": "Number of `RANGE_SIZE` rows `init_db()` seeds.",
    "server:WITNESS_DIR": "Legacy per-block witnesses, `block_<n>.json`.",
    "server:HAZYNC_BRIDGE_OUT": "Archive-node bundle directory, `bundle_<n>.json`; empty means none.",
    "server:HAZYNC_LIBZYNC": "`1`: a libzync coordinator. The bridge directory holds prep's `leaf_<n>.bin`, `HAZYNC_HOST` is a libzync host, `GENESIS_TIP` is `host libzync-genesis-tip`, and `verify-any` is given the claimed start height.",
    "server:BULK_MAX": "Maximum `count` for one `GET /api/witnesses`.",
    "server:HAZYNC_HOST": "Host binary run for `verify-any`, `verify-range` and `method-id`.",
    "server:VERIFY_MODE": "`real` runs the host; `mock` accepts without verifying and still needs "
                          "`COORD_ALLOW_MOCK`.",
    "server:COORD_STATE": "Scratch directory for receipts while they are verified.",
    "server:COORD_PROOFS": "Retained receipts, `proof_<id>.bin`, served by `/api/proof/`.",
    "server:COORD_SPINE": "`spine.bin` and `spine.json`.",
    "server:GENESIS_TIP": "Genesis block hash (internal byte order) used by `is_genesis_anchored`.",
    "server:CLAIM_TTL": "Seconds a claim stays live after `COALESCE(last_beat, claimed_at)`; a claim that has "
                        "never beaten is released sooner, at `CLAIM_GRACE`.",
    "server:CLAIM_MAX": "Hard cap in seconds from `claimed_at`, whatever the beats.",
    "server:CLAIM_GRACE": "Seconds before a claim that has never beaten is released (#296).",
    "server:CLAIM_NEW_IP_MAX": "Live claims that keys with no proven block may hold together from one IP (0: no limit; "
                               "RATE_EXEMPT addresses are exempt); a key with a proven block is limited by CLAIM_OPEN_MAX only.",
    "server:CLAIM_OPEN_MAX": "Live claims one key may hold at once; a further claim is refused with 429 until one is "
                             "proven or lapses. `0` means no limit.",
    "server:CLAIM_REQUIRE_SIG": "`1` refuses claims that are not signed by their key (#310). Off by default: workers "
                                "up to v0.21.4 do not sign claims.",
    "server:CLAIM_RETAKE_WAIT": "Seconds before a key may re-take a block its own claim let lapse without a heartbeat; "
                                "other keys are offered it at once. `0` means straight away.",
    "server:SPINE_LEASE_TTL": "Seconds the anchor lease (`POST /api/spinelease`) lasts after the holder's last "
                              "renewal (default 600). Held in memory, so a restart frees it.",
    "server:FOLD_CLAIM_TTL": "Seconds a fold claim (`POST /api/foldclaim`) holds its pair. Held in memory, so a "
                             "restart forgets them (#333).",
    "server:FOLD_CLAIM_CAP": "Live fold claims one key may hold at once; a further one is refused with 429 (#333).",
    "server:BEAT_SKEW": "Allowed distance in seconds between a beat's signed `ts` and server time.",
    "server:MAX_ATTEMPTS": "Block-implicating failures after which a range is PARKED as `failed` "
                           "(#460). A parked range keeps its interval and is never offered again; "
                           "recover it with `coordinator/deploy/hazync-unpark.py`.",
    "server:MAX_ENV_FAILURES": "Environmental failures after which the coordinator says so in the "
                               "journal (#460). It never parks: an OOM on an oversubscribed GPU is "
                               "evidence about the fleet, not about the block.",
    "server:CLAIM_WIDTH": "Second accepted claim-id grid in `parse_range`, beside `RANGE_SIZE`.",
    "server:MAX_BODY": "Maximum POST body and base64 receipt length, in bytes (`413` above it).",
    "server:MAX_HANDLE": "Handle length cap. A registered sponsor key gets room for `SPONSOR: ` plus a "
                         "40-character name if that is longer (`handle_cap`).",
    "server:RATE_MAX": "POST requests per IP per window.",
    "server:RATE_MAX_GET": "`GET /api/*` requests per IP per window.",
    "server:RATE_WINDOW": "Rate-limit window, seconds.",
    "server:RATE_MAP_MAX": "Rate map size at which aged-out keys are evicted.",
    "server:STATE_CACHE_TTL": "Seconds `/api/state` is coalesced.",
    "server:CACHE_MAX_STALE": "Seconds past its TTL that `/api/state` and `/api/blockstatus` may still be "
                              "served while they rebuild in the background; beyond it the caller rebuilds.",
    "server:TRUSTED_PROXIES": "Peers whose `X-Forwarded-For` is believed, comma-separated.",
    "server:HANDLE_DENY": "Reserved handles, compared after reducing to lowercase letters and digits.",
    "server:MOD_BLOCK_FILE": "Takedown list of pubkeys hidden from the public board; re-read on every call.",
    "server:VRANGES_CACHE_TTL": "Cache TTL for `/api/vranges` and `/api/spine/segments`.",
    "server:BLOCKSTATUS_CACHE_TTL": "Cache TTL for `/api/blockstatus`, the block map's colours. Separate from `VRANGES_CACHE_TTL` because that one is sized for the ~25 s index rebuild while this endpoint rebuilds in ~338 ms; served staleness is this plus the map's poll interval.",
    "server:VERIFY_CONCURRENCY": "Maximum concurrent receipt verifications (`_verify_sem`).",
    "server:RATE_EXEMPT": "IPs exempt from rate limiting, comma-separated.",
    "server:DB_BUSY_TIMEOUT": "SQLite busy timeout, seconds.",
    "server:PEER_COORDINATORS": "Peer coordinator base URLs, comma-separated; enables peer sync.",
    "server:PEER_TTL": "Seconds peers' proven and busy heights are cached.",
    "server:PEER_BUSY_MAX_WIDTH": "Widest peer claim honoured as busy, blocks.",
    "server:PEER_BUSY_MAX_TOTAL": "Most busy heights accepted from peers.",
    "server:COORD_ALLOW_UNSIGNED": "If set and no ed25519 library is present, `verify_sig` accepts "
                                   "everything. Development only.",
    "server:ROTATE_MAX_SKEW": "Allowed distance in seconds between a rotation's `ts` and server time.",
    "server:ROTATE_ENABLED": "`1` turns on `POST /api/rotate`. Default `0`: rotation answers `410`, because a stolen "
                             "`key.hex` can sign both halves of a rotation (#311).",
    "server:COORD_ALLOW_MOCK": "Required for `VERIFY_MODE=mock` to accept anything.",
    "server:FRONTIER_CACHE_TTL": "Seconds the frontier chain is cached (single-flight).",
    "server:FRONTIER_SETTLE": "Seconds a verified cover of frontier+1 must predate the frontier snapshot before "
                              "`claim()` re-offers it and `/api/state` calls it unseamable (#339).",
    "server:SPONSOR_OPEN": "`1` opens `POST /api/sponsor`.",
    "server:SPONSOR_MAX_BLOCKS": "Largest span one sponsorship may cover.",
    "server:SPONSOR_PRICE_BANDS": "JSON `[[lo, hi, usd_per_block], ...]`; set but invalid means unpriced.",
    "server:SPONSOR_BTC_USD": "Dollars per bitcoin for converting minimums to sats when payments are not "
                              "connected (with BTCPay, its store rate is used); unset means no sats minimum.",
    "server:SPONSOR_BOT_PUBKEY_FILE": "File holding the sponsor bot's ed25519 public key (hex). Unset or unreadable: "
                                      "every `/api/bot/` request is refused `503`.",
    "server:SPONSOR_BOT_SKEW": "Seconds a sponsor bot request's timestamp may be off; its nonce is remembered twice as long.",
    "server:SPONSOR_HOLD_ALERT": "Age in seconds after which a hold on the frontier's next block is "
                                 "reported in `/api/state`.",
    "server:BTCPAY_URL": "BTCPay Server base URL, e.g. `https://donate.hazync.org`. Payments are connected only "
                         "with this, `BTCPAY_STORE_ID` and a readable `BTCPAY_API_KEY_FILE`.",
    "server:BTCPAY_STORE_ID": "The BTCPay store sponsorship invoices are opened in.",
    "server:BTCPAY_API_KEY_FILE": "File holding a Greenfield API key for that store only (create and view "
                                  "invoices, view store settings). Kept in a file so the unit never shows it.",
    "server:BTCPAY_TIMEOUT": "Seconds a call to BTCPay may take.",
    "server:SPONSOR_INVOICE_MINUTES": "Minutes a sponsorship invoice stays payable, and holds its blocks.",
    "server:SPONSOR_INVOICE_WATCH": "Seconds after expiry the poller keeps asking BTCPay about an invoice, so a "
                                    "late payment is credited.",
    "server:SPONSOR_POLL_S": "Seconds between payment polls.",
    "server:SPONSOR_CONFIRMING_HOLD": "Seconds a payment BTCPay has seen but not confirmed keeps an unpaid hold, "
                                      "re-armed each poll.",
    "server:SPONSOR_UNPAID_HOLD_MAX": "Most blocks all unpaid invoices together may hold.",
    "server:SPONSOR_OPEN_INVOICES_PER_IP": "Most unpaid invoices one address may have open.",
    "server:SPONSOR_RETURN_URL": "Where the checkout sends a sponsor back to; `#t=<token>` is appended.",
    "server:SPONSOR_RATE_TTL": "Seconds BTCPay's bitcoin price is cached.",
    "server:SPONSOR_RATE_STALE": "Seconds the last good BTCPay price is still used when BTCPay stops answering.",
    "server:PROVERS_TTL": "Seconds the full prover list is cached before it is rebuilt.",
    "server:DONATIONS_TTL": "Seconds the public donations record is cached before BTCPay is asked again.",
    "server:DONATIONS_MAX": "How many recent invoices the donations record asks BTCPay for in one call.",
    "server:BEAT_LOG_WINDOW": "Seconds identical beat rejections are collapsed into one log line.",
    "server:COORD_ALLOW_PUBLIC_INSECURE": "Allows a non-loopback bind in an insecure mode. Not for "
                                          "production.",
    "server:PEER_SYNC_INTERVAL": "Seconds between peer sync passes (only when `PEER_COORDINATORS` is set).",
    # coordinator/hazync (shipped as hazync-worker)
    "cli:HAZYNC_TIP": "`1`: this box can prove a mainnet tip block in reasonable time; claims say `tip: true` and a board with TIP_CLAIM_FIRST offers tip blocks first.",
    "cli:HAZYNC_SUBMIT_RETRIES": "How often a submission answered 503 `retry` (the board could not read a state just then) is sent again. Default 5.",
    "cli:HAZYNC_HOME": "Identity (`key.hex`, `handle`) and receipts. A different directory is a different "
                       "contributor.",
    "cli:COORD_URL": "Coordinator base URL.",
    "cli:HAZYNC_HOST": "Prover binary. Unset: looked for beside the CLI, in `$HAZYNC_HOME/bin` and "
                       "`$HAZYNC_HOME`, then `hazync-*` names on `PATH`. Never the working directory, and "
                       "the bare name `host` only beside the CLI (#312).",
    "cli:WITNESS_DIR": "Legacy per-block witnesses for the replay path.",
    "cli:BUNDLE_DIR": "Bundles fetched from the coordinator for the bridge path.",
    "cli:HAZYNC_ALLOW_DEV_WRITES": "`1`, `true` or `yes` lets a source checkout (`VERSION = \"dev\"`) POST to "
                                   "the default public coordinator.",
    "cli:HAZYNC_GPU_LOCK": "Lock file serialising GPU jobs on one box; `none` disables it.",
    "cli:HAZYNC_STALL_MIN": "Minimum seconds without segment progress before a prove is killed. An engine prove "
                            "(`HAZYNC_ENGINE` set) prints no segment lines: it is killed after this long with no "
                            "output line and no CPU use by its process group (where CPU cannot be read, the larger "
                            "of this and `HAZYNC_FIRST_PROGRESS`).",
    "cli:HAZYNC_FIRST_PROGRESS": "Seconds allowed before the first segment completes.",
    "cli:HAZYNC_ASSEMBLY_MIN": "Floor, in seconds, of the silent lift-and-join budget after the last "
                               "segment.",
    "cli:HAZYNC_PROVE_TIMEOUT": "Outer bound, seconds, for one host invocation (24 h for an engine prove, 6 h "
                                "for another watched prove, 90 min otherwise).",
    "cli:HAZYNC_TICK": "Seconds between progress lines; a beat is sent on a tick only if a segment finished "
                       "(an engine prove: output or CPU use) since the last one.",
    "cli:HAZYNC_CPU_SAMPLE": "Seconds between readings of an engine prove's CPU use (Linux `/proc`).",
    "cli:HAZYNC_ENGINE_QUIET_MAX": "Seconds an engine prove may go without an output line, whatever its CPU does "
                                   "(default 3 h). Past it the prove is killed as spinning and not retried; so is one "
                                   "that reaches `HAZYNC_PROVE_TIMEOUT`.",
    "cli:HAZYNC_ENGINE_PROOF_MAX": "Seconds an engine prove may go without completing a proof (the host's `engine: "
                                   "<name> proved in` line), counted from its start or its last one, whatever its "
                                   "output or CPU does (default 12 h). Past it the prove is killed and not retried.",
    "cli:HAZYNC_FOLD_CONCURRENCY": "Folds run concurrently within one tree level.",
    "cli:HAZYNC_SPINE_VRANGES_TTL": "Seconds `hazync spine` reuses its copy of `/api/vranges`.",
    "cli:HAZYNC_ENGINE": "`hazync headers`: the engine binary to prove the header chain with. Default: the release's engine next to the worker (the CUDA build when `nvidia-smi` is found), then on `PATH`.",
    "cli:HAZYNC_HEADERS_KEYS": "`hazync headers`: a directory holding the header-chain keys, instead of downloading `hazync-keys-headers.tar.gz`.",
    "cli:BITCOIN_CLI": "`hazync headers --to-tip`: the command that reaches your own node (default `bitcoin-cli`). When it answers, the newer headers come from it; otherwise from the board's `/api/x/headers`.",
    "cli:HAZYNC_ZAPP_HEADERS": "`hazync headers --to-tip`: a header-chain verifier (`hazync-zapp-headers`) to use instead of downloading the release's. It checks the two proofs together.",
    "cli:HAZYNC_HEADERS_STREAM": "`hazync headers`: a headers file to prove, instead of downloading `hazync-headers-0-975278.stream`. It is checked against the release's hash either way.",
    "cli:HAZYNC_RELEASE": "`hazync headers`: the release tag to download from (default: this worker's own version).",
    "cli:HAZYNC_PLAIN": "`1` turns off the terminal header and menu even at a terminal (pods, the launcher and pipes never get them); the menu sets it for the commands it runs.",
    "cli:TERM": "`dumb` (or unset) keeps the worker plain: no header or menu.",
    "cli:NO_COLOR": "Set to anything: the terminal header and menu print without colour (https://no-color.org).",
    "cli:COLORTERM": "`truecolor` or `24bit`: the header uses the site's exact colours; otherwise the nearest of 256.",
    "cli:HAZYNC_SPINE_MIN_WIDTH": "`hazync spine` waits until the folded piece at its edge is this many blocks wide (capped at the widest the fold tree allows there) before absorbing it. Default 1: absorb at once. 64 frees most of a shared card for folding (ROADMAP 7.2).",
    "cli:HAZYNC_SPINE_MAX_WAIT": "The longest `hazync spine` waits at one edge for HAZYNC_SPINE_MIN_WIDTH, in seconds (default 1800); then it absorbs what there is.",
    "cli:HAZYNC_SPINE_WAIT_POLL": "Seconds between checks while `hazync spine` waits for a wider piece (default 60).",
    "cli:HAZYNC_NTFY": "An ntfy topic or URL for alerts when this worker stops or cannot work; overrides what "
                       "`hazync notify` saved. `off` disables.",
    "cli:HAZYNC_NTFY_REPEAT": "Seconds before the same problem is pushed again.",
    # coordinator/run-workers.sh
    "launcher:COORD_URL": "Coordinator base URL, used for the `/api/meta` guest-id pre-flight.",
    "launcher:LOG_DIR": "Per-worker logs `worker_<i>.log` and bundle directories `bundles_<i>`.",
    "launcher:MODE": "What the loops run; see the modes table.",
    "launcher:HAZYNC_FOLD_WORKERS": "In `mixed`, how many workers fold (default 1); the rest prove, but for the spine worker (the last, when N > 2). Refused if it leaves no worker proving (ROADMAP 7.2).",
    "launcher:HAZYNC_HOST": "Prover binary. Required, and must be executable.",
    "launcher:HAZYNC_BASE": "Core/secp source root, exported to the workers.",
    "launcher:HAZYNC_ENGINE": "The OpenVM prover (`hzengine`), for the engine board (engine/BOARD_ENGINE.md). Set: the workers prove through it, `HAZYNC_HOST` drives them; checked executable before anything is claimed. Unset: the host proves alone.",
    "launcher:HAZYNC_ENGINE_KEYS": "The image's key directory (the release's `hazync-keys-core.tar.gz` unpacked). Required with `HAZYNC_ENGINE`; every key file must be present before anything is claimed.",
    "launcher:HAZYNC_ENGINE_VK": "The key file readers verify with (default `$HAZYNC_ENGINE_KEYS/vk.bin`); its SHA-256 must be `HAZYNC_ENGINE_VK_PIN`.",
    "launcher:HAZYNC_ENGINE_VK_PIN": "The release's published core key pin (64 hex digits). Required with `HAZYNC_ENGINE`: the image id does not authenticate a key file, the pin does (engine/VERIFIER.md).",
    "launcher:DRAIN_WAIT": "Seconds `--drain` waits for blocks in flight to be submitted before it stops them anyway (default 7200).",
    "launcher:SKIP_GPU_SMOKE": "Non-empty skips the pre-flight `prove-block` on a box with a GPU (#261).",
    "launcher:HAZYNC_ENGINE_GPUS": "How many GPUs one engine prove spans (intra-block). Default 1: data-parallel, "
                                   "one worker pinned per card, each proving a different block. Set `>1` to split a "
                                   "single block's segments across that many cards instead; the launcher then leaves "
                                   "worker placement alone and does not spread.",
    "launcher:CUDA_VISIBLE_DEVICES": "Honoured if the operator sets it: the launcher then leaves worker-to-GPU "
                                     "placement as given and does not spread. Left unset on a multi-GPU box under the "
                                     "data-parallel default so the launcher can pin each worker to its own card.",
    "launcher:HAZYNC_GPU_LOCK": "Honoured if the operator sets it: the GPU lock path used while proving. Left unset "
                                "under the data-parallel default so the launcher can give each pinned card its own "
                                "(`/tmp/hazync-gpu-<device>.lock`), which stops the cards serialising on one lock.",
    "launcher:HAZYNC_HOME": "Where the handle check looks for `handle`.",
    "launcher:NOTIFY_FAIL_STREAK": "Failures in a row before a worker loop pushes an alert (`hazync notify`); exit 75, "
                                  "nothing to claim right now, does not count.",
}

# Variables the CLI or launcher sets for the processes it starts. Keyed "<source key>:<NAME>".
PASSED = {
    "cli:HAZYNC_PLAIN": "The terminal menu runs each command plain, without a second header.",
    "cli:HAZYNC_BRIDGE_OUT": "Bundle directory for `prove-range-bridge`.",
    "cli:HAZYNC_WITNESS_DIR": "Witness directory for the replay path `prove-range`.",
    "cli:HAZYNC_SEG_PO2": "Segment size for this attempt, stepping down on failure; an inherited value "
                          "sets the first attempt.",
    "cli:HAZYNC_PROGRESS_EVERY": "Makes the host print one line per completed segment, which the watchdog "
                                 "reads (#256).",
    "launcher:BUNDLE_DIR": "One bundle directory per worker loop.",
    "launcher:CUDA_VISIBLE_DEVICES": "In the data-parallel default on a multi-GPU box, pins worker `i` to GPU "
                                     "`(i-1) % _ngpu`, so each worker proves a different block on its own card. Not set "
                                     "when the operator already set it, or when `HAZYNC_ENGINE_GPUS` opts into "
                                     "intra-block proving.",
    "launcher:HAZYNC_ENGINE_GPUS": "Forced to `1` for each spread worker, so its engine prove stays on the single "
                                   "card it was pinned to.",
    "launcher:CUDA_DEVICE_ORDER": "Set to `PCI_BUS_ID` for each spread worker so the pinned `CUDA_VISIBLE_DEVICES` "
                                  "index matches `nvidia-smi`'s; CUDA's default fastest-first order would point the "
                                  "engine's per-card memory probe at the wrong card on a mixed-card box.",
}

MODES = {
    "prove": "every loop runs `hazync run`",
    "fold": "every loop runs `hazync fold`",
    "mixed": "with N > 2 loop N advances the spine, the HAZYNC_FOLD_WORKERS loops below it (default 1) fold, and the rest prove. Run it on "
             "ONE box: the spine needs one worker fleet-wide",
    "spine": "every loop runs `hazync spine`",
    "auto": "every loop runs `hazync auto`: it folds one pair if the board offers a free one, else proves one block, so the "
            "pod's split between proving and folding follows the board's backlog (#890). It never anchors",
}


# ── extraction ───────────────────────────────────────────────────────────────────────────────────────
def _src(node):
    return ast.unparse(node)


def _is_environ(node):
    return (isinstance(node, ast.Attribute) and node.attr == "environ"
            and isinstance(node.value, ast.Name) and node.value.id == "os")


def _parents(tree):
    par = {}
    for n in ast.walk(tree):
        for ch in ast.iter_child_nodes(n):
            par[ch] = n
    return par


def _site(node, par):
    """Where a read happens, named by something that survives an edit: a function or a constant."""
    cur, assign = node, None
    while cur in par:
        cur = par[cur]
        if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return f"`{cur.name}()`"
        if isinstance(cur, ast.If) and "__main__" in _src(cur.test):
            return "`__main__`"
        if isinstance(cur, (ast.Assign, ast.AnnAssign)) and assign is None:
            assign = cur
    if assign is not None:
        tgt = assign.targets[0] if isinstance(assign, ast.Assign) else assign.target
        return f"constant `{_src(tgt)}`"
    return "module"


def python_env(path):
    """Every environment read: os.environ.get / os.getenv / os.environ[...], with the default as written."""
    tree = ast.parse(open(path).read())
    par = _parents(tree)
    out = {}

    def add(name, default, node):
        e = out.setdefault(name, {"defaults": [], "sites": [], "consts": [], "line": node.lineno})
        e["line"] = min(e["line"], node.lineno)
        if default not in e["defaults"]:
            e["defaults"].append(default)
        s = _site(node, par)
        if s not in e["sites"]:
            e["sites"].append(s)
        if s.startswith("constant "):
            e["consts"].append(s[len("constant `"):-1])

    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.args \
                and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str):
            f = n.func
            env_get = f.attr == "get" and _is_environ(f.value)
            getenv = f.attr == "getenv" and isinstance(f.value, ast.Name) and f.value.id == "os"
            if env_get or getenv:
                default = _src(n.args[1]) if len(n.args) > 1 else None
                p = par.get(n)
                if default is None and isinstance(p, ast.BoolOp) and isinstance(p.op, ast.Or) \
                        and p.values[0] is n:
                    default = " or ".join(_src(v) for v in p.values[1:])
                add(n.args[0].value, default, n)
        if isinstance(n, ast.Subscript) and _is_environ(n.value) \
                and isinstance(n.slice, ast.Constant) and isinstance(n.slice.value, str):
            default = None
            cur = n
            while cur in par:
                cur = par[cur]
                if isinstance(cur, ast.IfExp) and f'"{n.slice.value}" in os.environ' in _src(cur.test).replace("'", '"'):
                    default = f"{_src(cur.orelse)} (when unset)"
                    break
                if isinstance(cur, ast.If) and f'"{n.slice.value}"' in _src(cur.test).replace("'", '"'):
                    default = "(only read when set)"
                    break
            add(n.slice.value, default, n)
    # A constant read from the environment and never referenced again is configuration that does nothing.
    loads = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
            loads[n.id] = loads.get(n.id, 0) + 1
    for e in out.values():
        e["unused"] = bool(e["consts"]) and all(loads.get(c, 0) == 0 for c in e["consts"])
    return dict(sorted(out.items(), key=lambda kv: kv[1]["line"]))    # ast.walk is breadth-first


def python_passed(path):
    """Variables the CLI sets for the host: dict(os.environ/env, NAME=...) and env.setdefault("NAME", ...)."""
    tree = ast.parse(open(path).read())
    par = _parents(tree)
    out = {}
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call):
            continue
        if isinstance(n.func, ast.Name) and n.func.id == "dict" and n.args:
            for kw in n.keywords:
                if kw.arg and kw.arg.isupper():
                    e = out.setdefault(kw.arg, {"values": [], "sites": []})
                    v = _src(kw.value)
                    if v not in e["values"]:
                        e["values"].append(v)
                    s = _site(n, par)
                    if s not in e["sites"]:
                        e["sites"].append(s)
        if isinstance(n.func, ast.Attribute) and n.func.attr == "setdefault" and len(n.args) == 2 \
                and isinstance(n.args[0], ast.Constant) and str(n.args[0].value).isupper():
            e = out.setdefault(n.args[0].value, {"values": [], "sites": []})
            v = _src(n.args[1]) + " (unless already set)"
            if v not in e["values"]:
                e["values"].append(v)
            s = _site(n, par)
            if s not in e["sites"]:
                e["sites"].append(s)
    return out


def _comments(path):
    """{line: trailing comment text} for a Python file."""
    out = {}
    with open(path, "rb") as f:
        for tok in tokenize.tokenize(f.readline):
            if tok.type == tokenize.COMMENT:
                out[tok.start[0]] = tok.string.lstrip("#").strip()
    return out


def _int_choices(node):
    """The int literals an expression can be: a constant, or either arm of a conditional."""
    if isinstance(node, ast.Constant) and isinstance(node.value, int) and not isinstance(node.value, bool):
        return {node.value}
    if isinstance(node, ast.IfExp):
        return _int_choices(node.body) | _int_choices(node.orelse)
    return set()


def _returned_codes(fn, funcs=None, _seen=None):
    """Status codes a handler can return: `return 409, {...}` directly, `code, out = 404, {...}` followed by
    `return code, out`, and — when `funcs` is given — the same inside the module-level helpers it returns
    the result of (`return _release_row(...)` / `code, out = _helper(...)`), followed transitively."""
    _seen = set() if _seen is None else _seen
    if fn.name in _seen:
        return set()
    _seen.add(fn.name)
    codes, returned_names = set(), set()
    for n in ast.walk(fn):
        if isinstance(n, ast.Return) and isinstance(n.value, ast.Tuple) and n.value.elts:
            first = n.value.elts[0]
            codes |= _int_choices(first)
            if isinstance(first, ast.Name):
                returned_names.add(first.id)
    for n in ast.walk(fn):
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Tuple) \
                and n.targets[0].elts and isinstance(n.targets[0].elts[0], ast.Name) \
                and n.targets[0].elts[0].id in returned_names:
            if isinstance(n.value, ast.Tuple) and n.value.elts:
                codes |= _int_choices(n.value.elts[0])
            elif funcs and isinstance(n.value, ast.Call) and isinstance(n.value.func, ast.Name) \
                    and n.value.func.id in funcs:
                codes |= _returned_codes(funcs[n.value.func.id], funcs, _seen)
        if funcs and isinstance(n, ast.Return) and isinstance(n.value, ast.Call) \
                and isinstance(n.value.func, ast.Name) and n.value.func.id in funcs:
            codes |= _returned_codes(funcs[n.value.func.id], funcs, _seen)
    return codes


def _sig_checks(fn):
    out = []
    for n in ast.walk(fn):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "verify_sig" \
                and len(n.args) == 3:
            out.append((_src(n.args[0]), _src(n.args[2])))
    return out


def server_routes(path):
    src = open(path).read()
    tree = ast.parse(src)
    funcs = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "H")
    meth = {n.name: n for n in cls.body if isinstance(n, ast.FunctionDef)}
    routes = []

    def called(body):
        names, codes, params = [], set(), []
        for stmt in body:
            for n in ast.walk(stmt):
                if not isinstance(n, ast.Call):
                    continue
                if isinstance(n.func, ast.Name):
                    if n.func.id in funcs:
                        if not n.func.id.startswith("_") and n.func.id not in names:
                            names.append(n.func.id)
                        codes |= _returned_codes(funcs[n.func.id], funcs)
                    if n.func.id == "_int" and n.args and isinstance(n.args[0], ast.Constant):
                        if n.args[0].value not in params:
                            params.append(n.args[0].value)
                if isinstance(n.func, ast.Attribute):
                    a = n.func
                    if a.attr in ("_send", "send_response") and n.args \
                            and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, int):
                        codes.add(n.args[0].value)
                    if a.attr == "get" and n.args and isinstance(n.args[0], ast.Constant) \
                            and isinstance(n.args[0].value, str) \
                            and ("parse_qs" in _src(a.value) or _src(a.value) == "q"):
                        if n.args[0].value not in params:
                            params.append(n.args[0].value)
        return names, codes, params

    # GET: the if-chain in do_GET, in code order.
    for stmt in meth["do_GET"].body:
        if not isinstance(stmt, ast.If):
            continue
        t = stmt.test
        path = prefix = None
        if isinstance(t, ast.Compare) and isinstance(t.left, ast.Name) and t.left.id == "p" \
                and isinstance(t.ops[0], ast.Eq) and isinstance(t.comparators[0], ast.Constant):
            path = t.comparators[0].value
        elif isinstance(t, ast.Call) and isinstance(t.func, ast.Attribute) and t.func.attr == "startswith" \
                and _src(t.func.value) == "p" and isinstance(t.args[0], ast.Constant):
            prefix = t.args[0].value
        elif isinstance(t, ast.BoolOp):
            continue                                    # the /api/ rate-limit guard, reported globally
        if path is None and prefix is None:
            continue
        names, codes, params = called(stmt.body)
        routes.append({"method": "GET", "path": path, "prefix": prefix, "handlers": names,
                       "codes": codes, "params": params, "auth": []})
    routes.append({"method": "GET", "path": None, "prefix": "/", "static": True, "handlers": [],
                   "codes": {200, 404}, "params": [], "auth": []})
    if "do_OPTIONS" in meth:
        _, codes, _ = called(meth["do_OPTIONS"].body)
        routes.append({"method": "OPTIONS", "path": "*", "prefix": None, "handlers": [], "codes": codes,
                       "params": [], "auth": []})

    # POST: a prefix handled before the allow-list (the sponsor bot's API, #351) is a route of its own.
    for stmt in meth["do_POST"].body:
        t = stmt.test if isinstance(stmt, ast.If) else None
        if isinstance(t, ast.Call) and isinstance(t.func, ast.Attribute) and t.func.attr == "startswith" \
                and _src(t.func.value) == "p" and isinstance(t.args[0], ast.Constant):
            _, codes, _ = called(stmt.body)
            routes.append({"method": "POST", "path": None, "prefix": t.args[0].value, "handlers": [],
                           "codes": codes, "params": [], "auth": []})
    # POST: the allow-list tuple and the dispatch dict must agree.
    allowed, dispatch = [], {}
    for n in ast.walk(meth["do_POST"]):
        if isinstance(n, ast.Compare) and _src(n.left) == "p" and isinstance(n.ops[0], ast.NotIn) \
                and isinstance(n.comparators[0], ast.Tuple):
            allowed = [e.value for e in n.comparators[0].elts]
        if _dispatch_dict(n):
            dispatch = {k.value: v.id for k, v in zip(n.keys, n.values)}
    problems = []
    if set(allowed) != set(dispatch):
        problems.append(f"do_POST allow-list {sorted(allowed)} and dispatch table {sorted(dispatch)} disagree")
    for p in allowed:
        fn = funcs.get(dispatch.get(p, ""))
        codes = _returned_codes(fn, funcs) if fn else set()
        routes.append({"method": "POST", "path": p, "prefix": None,
                       "handlers": [dispatch[p]] if p in dispatch else [], "codes": codes, "params": [],
                       "auth": _sig_checks(fn) if fn else [],
                       "fields": _body_fields(fn) if fn else []})

    stale_post_comment = "Allocation endpoints are GONE" in src
    return routes, problems, stale_post_comment


def _dispatch_dict(n):
    """A literal {"name": function, ...}: string keys, bare-name values. Excludes response bodies such as
    {"error": "not found"}, which share the shape of the keys but not of the values."""
    return (isinstance(n, ast.Dict) and n.keys
            and all(isinstance(k, ast.Constant) and isinstance(k.value, str) for k in n.keys)
            and all(isinstance(v, ast.Name) for v in n.values))


def _body_fields(fn):
    out = []
    for n in ast.walk(fn):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "get" \
                and _src(n.func.value) == "body" and n.args and isinstance(n.args[0], ast.Constant):
            if n.args[0].value not in out:
                out.append(n.args[0].value)
    return out


def route_key(r):
    if r.get("static"):
        return "GET /<path>"
    if r["method"] == "OPTIONS":
        return "OPTIONS *"
    if r["path"] is not None:
        return f"{r['method']} {r['path']}"
    placeholder = {"/api/block/": "<height>", "/api/sponsor/status/": "<token>", "/api/proof/": "<id>",
                   "/api/witness/": "<height>"}.get(r["prefix"], "<rest>")
    return f"{r['method']} {r['prefix']}{placeholder}"


def cli_commands(path):
    src = open(path).read()
    tree = ast.parse(src)
    doc = ast.get_docstring(tree) or ""
    documented = {}
    for line in doc.splitlines():
        m = re.match(r"\s+hazync (\w+)(.*?)#\s*(.*)$", line)
        if m:
            documented[m.group(1)] = (("hazync " + m.group(1) + m.group(2)).strip(), m.group(3).strip())
    main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")
    table = {}
    for n in ast.walk(main):
        if _dispatch_dict(n):
            table = {k.value: v.id for k, v in zip(n.keys, n.values)}
    version = re.search(r'^VERSION\s*=\s*"([^"]*)"', src, re.M)
    ua = re.search(r'^UA\s*=\s*f?"([^"]*)"', src, re.M)
    return table, documented, (version.group(1) if version else None), (ua.group(1) if ua else None)


def shell_env(path):
    src = open(path).read()
    reads, sets = {}, {}
    for m in re.finditer(r"\$\{([A-Z_][A-Z0-9_]*)(:?[-?=])([^}]*)\}", src):
        name, op, val = m.groups()
        e = reads.setdefault(name, [])
        d = "(required)" if "?" in op else val
        if d not in e:
            e.append(d)
    for m in re.finditer(r"^\s*export ([A-Z_][A-Z0-9_]*)=(.*)$", src, re.M):
        name, val = m.groups()
        if f"${{{name}:" in val:
            continue                                    # `export X="${X:-default}"` is a read, listed above
        # The export sits inside a single-quoted `bash -c` body, so the raw text is '"'"$X"'"' soup.
        # Quotes carry no meaning in the rendered value; drop them.
        sets.setdefault(name, []).append(val.strip().replace("'", "").replace('"', ""))
    modes = re.search(r'case "\$MODE" in\s*\n\s*([a-z|]+)\)', src)
    header = re.search(r"#\s+MODE\s+(.*?)\s+\(default", src)
    n_default = re.search(r'^N="\$\{1:-(\d+)\}"', src, re.M)
    return reads, sets, (modes.group(1).split("|") if modes else []), \
        (header.group(1) if header else None), (n_default.group(1) if n_default else None)


def nginx_locations(path):
    if not os.path.exists(path):
        return [], None
    src = open(path).read()
    locs = re.findall(r"location\s+(=\s+)?(\S+)\s*\{[^}]*?proxy_pass\s+(\S+);", src, re.S)
    rate = re.search(r"limit_req_zone\s+\S+\s+zone=(\S+)\s+rate=(\S+);", src)
    body = re.search(r"client_max_body_size\s+(\S+);", src)
    return [(("= " if eq else "") + loc, target) for eq, loc, target in locs], \
        (rate.group(2) if rate else None, body.group(1) if body else None)


# ── rendering ────────────────────────────────────────────────────────────────────────────────────────
def _cell(s):
    return str(s).replace("|", "\\|").replace("\n", " ")


def _codes(c):
    return ", ".join(str(x) for x in sorted(c)) if c else "—"


def build(root):
    paths = {k: os.path.join(root, v) for k, v in SOURCES.items()}
    problems = []
    routes, p, stale_post_comment = server_routes(paths["server"])
    problems += p
    senv = python_env(paths["server"])
    cenv = python_env(paths["cli"])
    cpassed = python_passed(paths["cli"])
    table, documented, version, ua = cli_commands(paths["cli"])
    lreads, lsets, modes, mode_header, n_default = shell_env(paths["launcher"])
    locs, (rate, body) = nginx_locations(paths["nginx"])

    # descriptions must match the code in both directions
    keys = [route_key(r) for r in routes]
    for k in keys:
        if k not in ROUTES:
            problems.append(f"route `{k}` is in coordinator/server.py but has no description in ROUTES")
    for k in ROUTES:
        if k not in keys:
            problems.append(f"ROUTES describes `{k}`, which coordinator/server.py no longer serves")
    have_env = {f"server:{n}" for n in senv} | {f"cli:{n}" for n in cenv} | {f"launcher:{n}" for n in lreads}
    for k in sorted(have_env - set(ENV)):
        problems.append(f"environment variable `{k}` is read but has no description in ENV")
    for k in sorted(set(ENV) - have_env):
        problems.append(f"ENV describes `{k}`, which is no longer read")
    have_passed = {f"cli:{n}" for n in cpassed} | {f"launcher:{n}" for n in lsets}
    for k in sorted(have_passed - set(PASSED)):
        problems.append(f"variable `{k}` is set for a child process but has no description in PASSED")
    for k in sorted(set(PASSED) - have_passed):
        problems.append(f"PASSED describes `{k}`, which is no longer set")
    for c in sorted(set(table) - set(documented)):
        problems.append(f"`hazync {c}` is dispatched in main() but missing from the module docstring")
    for c in sorted(set(documented) - set(table)):
        problems.append(f"the module docstring lists `hazync {c}`, which main() does not dispatch")
    for m in modes:
        if m not in MODES:
            problems.append(f"run-workers.sh MODE `{m}` has no description in MODES")
    for m in MODES:
        if m not in modes:
            problems.append(f"MODES describes `{m}`, which run-workers.sh no longer accepts")

    L = []
    w = L.append
    w("# Coordinator reference")
    w("")
    w("**Generated. Do not edit by hand.** Regenerate with `python3 scripts/gen-coordinator-reference.py`; "
      "CI runs `--check`, which fails when this page and the code disagree. The code is authoritative: "
      "`coordinator/server.py` for the HTTP API and its configuration, `coordinator/hazync` for the worker "
      "CLI (shipped as `hazync-worker`), `coordinator/run-workers.sh` for the launcher (shipped as "
      "`hazync-run-workers.sh`). Routes, variables, defaults, read sites, signature checks and status codes "
      "are extracted from the source; the one-line meanings are kept in the generator and checked against "
      "the code in both directions.")
    w("")
    w("Out of scope: `coordinator/sponsor_bot.py` (see `docs/COORDINATOR.md`) and the deploy units under "
      "`coordinator/deploy/` (see `coordinator/deploy/RUNBOOK.md`).")
    w("")
    w("## HTTP API")
    w("")
    w("Paths are as `server.py` sees them. The public coordinator is behind nginx, which maps them as "
      "follows (`coordinator/deploy/nginx-hazync.conf`):")
    w("")
    if locs:
        w("| nginx location | proxied to |")
        w("|---|---|")
        for loc, target in locs:
            w(f"| `{_cell(loc)}` | `{_cell(target)}` |")
        w("")
    extras = []
    if rate:
        extras.append(f"nginx limits the API to `{rate}` per client address")
    if body:
        extras.append(f"`client_max_body_size {body}`")
    if extras:
        s = "; ".join(extras) + "."
        w(s[0].upper() + s[1:])
        w("")
    w("Applies to every route, from `H` in `server.py`:")
    w("")
    w("- Every response carries `Access-Control-Allow-Origin: *`.")
    w("- `GET /api/*` is limited per client IP by `rate_ok(ip, \"r\", RATE_MAX_GET)`, and POST by "
      "`rate_ok(ip)` (`RATE_MAX`), both over `RATE_WINDOW`; over the limit is `429`. `X-Forwarded-For` is "
      "used only from `TRUSTED_PROXIES`, and `RATE_EXEMPT` bypasses the limit.")
    w("- A POST body over `MAX_BODY` is `413`; an unknown POST path is `404`.")
    w("- A POST whose `User-Agent` starts `hazync-worker/` has that version recorded against the caller's key "
      "(`note_client_version`).")
    w("- Signatures are ed25519, `pubkey` 32 bytes and `sig` 64 bytes, hex.")
    w("")
    w("### GET")
    w("")
    w("| path | query | handler | status codes | purpose |")
    w("|---|---|---|---|---|")
    for r in routes:
        if r["method"] != "GET":
            continue
        k = route_key(r)
        path = k.split(" ", 1)[1]
        q = ", ".join(f"`{x}`" for x in r["params"]) or "—"
        h = ", ".join(f"`{x}()`" for x in r["handlers"]) or "—"
        w(f"| `{_cell(path)}` | {q} | {_cell(h)} | {_codes(r['codes'])} | {_cell(ROUTES.get(k, ''))} |")
    w("")
    w("### POST")
    w("")
    w("| path | body fields read | handler | signature checked (key over message, as named in the handler) | status codes | purpose |")
    w("|---|---|---|---|---|---|")
    for r in routes:
        if r["method"] != "POST":
            continue
        k = route_key(r)
        fields = ", ".join(f"`{x}`" for x in r.get("fields", [])) or "—"
        h = ", ".join(f"`{x}()`" for x in r["handlers"]) or "—"
        auth = "; ".join(f"`{pk}` over `{msg}`" for pk, msg in r["auth"]) or \
            ("sponsor bot key over `bot_message`" if r["prefix"] == "/api/bot/" else "**none**")
        w(f"| `{k.split(' ', 1)[1]}` | {fields} | {h} | {_cell(auth)} | {_codes(r['codes'])} | {_cell(ROUTES.get(k, ''))} |")
    w("")
    for r in routes:
        if r["method"] == "OPTIONS":
            w(f"`OPTIONS` on any path: {ROUTES.get('OPTIONS *', '')}")
            w("")
    w("Status codes are those the handler can return directly; the global `404`, `413` and `429` above "
      "apply as well.")
    if stale_post_comment:
        w("")
        w("⚠ The comment above the dispatch in `H.do_POST` says allocation endpoints are gone (\"no claim, no "
          "heartbeat\"). It predates `/api/claim` and `/api/beat` coming back; the dispatch table is what runs.")
    w("")

    def env_table(env, key):
        w("| variable | default as written | read in | meaning |")
        w("|---|---|---|---|")
        for name in env:
            e = env[name]
            d = " / ".join("—" if x is None else f"`{_cell(x)}`" for x in e["defaults"])
            meaning = ENV.get(f"{key}:{name}", "")
            if e.get("unused"):
                meaning += " ⚠ Read into a constant that nothing in the file uses."
            w(f"| `{name}` | {d} | {_cell(', '.join(e['sites']))} | {_cell(meaning)} |")
        w("")

    w("## Coordinator environment (`coordinator/server.py`)")
    w("")
    w("In the order the file reads them. \"—\" means no default in the call: the variable is unset unless "
      "provided.")
    w("")
    env_table(senv, "server")
    w("Startup (`__main__`) refuses a non-loopback `COORD_BIND` when `VERIFY_MODE` is not `real`, "
      "`COORD_ALLOW_MOCK` or `COORD_ALLOW_UNSIGNED` is set, or the ed25519 library is missing, unless "
      "`COORD_ALLOW_PUBLIC_INSECURE` is set.")
    w("")
    w("## Worker CLI (`coordinator/hazync`, shipped as `hazync-worker`)")
    w("")
    w(f"Every request sends `User-Agent: {ua}`. `VERSION` is `\"{version}\"` in the source and is stamped "
      "with the release by `scripts/package-release.sh`; a `dev` build refuses to POST to the default "
      "public coordinator (`_guard_dev_writes`).")
    w("")
    w("### Commands")
    w("")
    w("From `main()`'s dispatch table; usage and summary from the module docstring.")
    w("")
    w("| command | handler | usage | summary |")
    w("|---|---|---|---|")
    for c, fn in table.items():
        usage, summary = documented.get(c, ("", ""))
        w(f"| `{c}` | `{fn}()` | `{_cell(usage)}` | {_cell(summary)} |")
    w("")
    w("### Environment")
    w("")
    env_table(cenv, "cli")
    w("### Set for the host binary")
    w("")
    w("| variable | value | set in | meaning |")
    w("|---|---|---|---|")
    for name, e in cpassed.items():
        v = " / ".join(f"`{_cell(x)}`" for x in e["values"])
        w(f"| `{name}` | {v} | {_cell(', '.join(e['sites']))} | {_cell(PASSED.get('cli:' + name, ''))} |")
    w("")
    w("## Launcher (`coordinator/run-workers.sh`, shipped as `hazync-run-workers.sh`)")
    w("")
    w(f"`run-workers.sh [N] [--drain|--stop]`: N defaults to `{n_default}`. `--drain` stops the loops and waits for the blocks in flight to be submitted; `--stop` stops at once and abandons them. Starting, it checks the host's guest id against "
      "`/api/meta` and runs a GPU smoke prove before starting any loop, then restarts each loop's command "
      "until it exits `78` (`EX_CONFIG`). Exit `75` (`EX_TEMPFAIL`, nothing to claim right now) waits 30 s and is not "
      "a failure. With alerts set up (`hazync notify`), a loop pushes after `NOTIFY_FAIL_STREAK` failures in a row, on "
      "recovery and when it stops, and the launcher pushes when it refuses to start.")
    w("")
    w("### Environment")
    w("")
    w("| variable | default as written | meaning |")
    w("|---|---|---|")
    for name, ds in lreads.items():
        d = " / ".join("`(empty)`" if x == "" else ("(required)" if x == "(required)" else f"`{_cell(x)}`")
                       for x in ds)
        w(f"| `{name}` | {d} | {_cell(ENV.get('launcher:' + name, ''))} |")
    w("")
    w("### Set for the workers")
    w("")
    w("| variable | value | meaning |")
    w("|---|---|---|")
    for name, vals in lsets.items():
        v = " / ".join(f"`{_cell(x)}`" for x in vals)
        w(f"| `{name}` | {v} | {_cell(PASSED.get('launcher:' + name, ''))} |")
    w("")
    w("### Modes")
    w("")
    w("| `MODE` | loops |")
    w("|---|---|")
    for m in modes:
        w(f"| `{m}` | {_cell(MODES.get(m, ''))} |")
    w("")
    if mode_header is not None:
        listed = [x.strip() for x in mode_header.split("|")]
        missing = [m for m in modes if m not in listed]
        if missing:
            w(f"⚠ The script's own header comment lists `MODE` as `{mode_header}`, omitting "
              + ", ".join(f"`{m}`" for m in missing) + "; the `case` statement accepts the modes above.")
            w("")
    return "\n".join(L).rstrip() + "\n", problems


# ── modes ────────────────────────────────────────────────────────────────────────────────────────────
def check(root, doc_path, quiet=False):
    text, problems = build(root)
    ok = True
    for p in problems:
        if not quiet:
            print(f"FAIL {p}")
        ok = False
    try:
        committed = open(doc_path).read()
    except FileNotFoundError:
        committed = ""
    if committed != text:
        ok = False
        if not quiet:
            print(f"FAIL {os.path.relpath(doc_path, ROOT)} is stale — regenerate with "
                  f"`python3 scripts/gen-coordinator-reference.py`:")
            for line in list(difflib.unified_diff(committed.splitlines(), text.splitlines(),
                                                  "committed", "generated", lineterm=""))[:60]:
                print("    " + line)
    return ok


def control():
    """Prove --check can fail: each mutation of a COPY of the sources must be caught, and the pristine
    copy must pass. A check that passes all four is broken, not green."""
    doc = os.path.join(ROOT, DOC)
    if not check(ROOT, doc, quiet=True):
        print("FAIL control: the unmodified tree does not pass --check; run --check for the reason")
        return 1
    cases = [
        ("a POST route removed (/api/rotate)", "server",
         lambda s: s.replace('"/api/beat", "/api/rotate", "/api/sponsor")', '"/api/beat", "/api/sponsor")')
                    .replace('"/api/rotate": rotate, ', "")),
        ("a GET route removed (/api/meta)", "server",
         lambda s: s.replace('if p == "/api/meta":', 'if p == "/api/meta-gone":')),
        ("a default changed (CLAIM_TTL)", "server",
         lambda s: s.replace('os.environ.get("CLAIM_TTL", "3600")', 'os.environ.get("CLAIM_TTL", "3601")')),
        ("an undescribed variable added to the CLI", "cli",
         lambda s: s.replace('COORD   = os.environ.get("COORD_URL"',
                             'NEWVAR  = os.environ.get("HAZYNC_NEW_UNDOCUMENTED", "1")\n'
                             'COORD   = os.environ.get("COORD_URL"')),
    ]
    failed = 0
    for label, key, mutate in cases:
        with tempfile.TemporaryDirectory() as tmp:
            for k, rel in SOURCES.items():
                src = os.path.join(ROOT, rel)
                if os.path.exists(src):
                    os.makedirs(os.path.dirname(os.path.join(tmp, rel)), exist_ok=True)
                    shutil.copy(src, os.path.join(tmp, rel))
            target = os.path.join(tmp, SOURCES[key])
            before = open(target).read()
            after = mutate(before)
            if after == before:
                print(f"FAIL control '{label}': the mutation did not apply — the source moved; update the control")
                failed = 1
                continue
            open(target, "w").write(after)
            if check(tmp, doc, quiet=True):
                print(f"FAIL control '{label}': --check PASSED on mutated source — it cannot detect this drift")
                failed = 1
            else:
                print(f"  ok   control '{label}': detected")
    return failed


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--check", action="store_true", help="fail if the committed doc differs from the code")
    g.add_argument("--control", action="store_true", help="show that --check detects removed routes and drift")
    a = ap.parse_args()
    doc = os.path.join(ROOT, DOC)
    if a.control:
        sys.exit(control())
    if a.check:
        if check(ROOT, doc):
            print(f"  ok   {DOC} matches the code")
            sys.exit(0)
        sys.exit(1)
    text, problems = build(ROOT)
    if problems:
        for p in problems:
            print(f"FAIL {p}")
        sys.exit(1)
    with open(doc, "w") as f:
        f.write(text)
    print(f"wrote {DOC}")


if __name__ == "__main__":
    main()
