# Coordinator reference

**Generated. Do not edit by hand.** Regenerate with `python3 scripts/gen-coordinator-reference.py`; CI runs `--check`, which fails when this page and the code disagree. The code is authoritative: `coordinator/server.py` for the HTTP API and its configuration, `coordinator/hazync` for the worker CLI (shipped as `hazync-worker`), `coordinator/run-workers.sh` for the launcher (shipped as `hazync-run-workers.sh`). Routes, variables, defaults, read sites, signature checks and status codes are extracted from the source; the one-line meanings are kept in the generator and checked against the code in both directions.

Out of scope: `coordinator/sponsor_bot.py` (see `docs/COORDINATOR.md`) and the deploy units under `coordinator/deploy/` (see `coordinator/deploy/RUNBOOK.md`).

## HTTP API

Paths are as `server.py` sees them. The public coordinator is behind nginx, which maps them as follows (`coordinator/deploy/nginx-hazync.conf`):

| nginx location | proxied to |
|---|---|
| `= /api/state` | `http://127.0.0.1:8920/api/state` |
| `/api/` | `http://127.0.0.1:8920/api/` |

Nginx limits the API to `10r/s` per client address; `client_max_body_size 8m`.

Applies to every route, from `H` in `server.py`:

- Every response carries `Access-Control-Allow-Origin: *`.
- `GET /api/*` is limited per client IP by `rate_ok(ip, "r", RATE_MAX_GET)`, and POST by `rate_ok(ip)` (`RATE_MAX`), both over `RATE_WINDOW`; over the limit is `429`. `X-Forwarded-For` is used only from `TRUSTED_PROXIES`, and `RATE_EXEMPT` bypasses the limit.
- A POST body over `MAX_BODY` is `413`; an unknown POST path is `404`.
- A POST whose `User-Agent` starts `hazync-worker/` has that version recorded against the caller's key (`note_client_version`).
- Signatures are ed25519, `pubkey` 32 bytes and `sig` 64 bytes, hex.

### GET

| path | query | handler | status codes | purpose |
|---|---|---|---|---|
| `/api/bot/<rest>` | — | — | — | The sponsor bot's API (#351), read side: `/api/bot/queue` (sponsorships that hold, oldest payment first, each with `todo`, the heights nobody has proven), `/api/bot/blocks?h=` (up to 2,000 heights: `covered`, `proofs` by key and time, a live `claimed`, `held`), `/api/bot/sponsorship/<id>` (name, status, `held`). Only a direct loopback connection with no `X-Forwarded-For`, signed with the key in `SPONSOR_BOT_PUBKEY_FILE`: `X-Hazync-Bot-Ts`, `X-Hazync-Bot-Nonce`, `X-Hazync-Bot-Sig` over `bot_message` (method, path with query, ts, nonce, body hash); a nonce is used once. `401` unsigned or stale, `403` wrong key, replay or not loopback, `503` no key configured. Not rate limited. |
| `/api/state` | `full` | `state_cached()` | 200 | Board snapshot: `progress`, `blocked` (the frontier's next block and why), the board window, `leaderboard`, `recent` submissions, `claims`, `fold_claims` (#333), `frontier_proof`, `timeline`, `signatures`, `verify_mode`. ⛔ **`vranges` is NOT included by default** (#543): the list reached 19.8 MB and 33 s and the endpoint 504'd at the edge, so nothing could read it. Fetch it from `/api/vranges`, which has its own cache and `ETag`, or ask for `?full=1`. `?slim=1` is still accepted and is now the default behaviour. Coalesced for `STATE_CACHE_TTL` (`state_cached`). |
| `/api/vranges` | — | `vranges_cached()` | 200, 304 | The full verified-range index (`lo`, `hi`, `handle`, `fold`, `proof` link), built by `build_vranges`. Single-flight cache for `VRANGES_CACHE_TTL`; weak `ETag`, `304` on `If-None-Match`. |
| `/api/blockstatus` | `prover` | `known_handles_cached()`, `block_status_cached()` | 200, 304, 404 | Every block's furthest state as runs `[lo, hi, status]` (3 proven, 4 folded, 5 anchored). `?prover=<handle>` keeps only ranges that prover proved; `404` for an unknown handle. `ETag`/`304`. |
| `/api/block/<height>` | — | `block_detail()` | 200, 400, 404 | Everything about one block: proofs covering it, who anchored it, a live claim, a public sponsor. `400` unless the segment is 1-9 digits; `404` above the chain tip. A live fold claim covering the block is `fold_claim` (#333). |
| `/api/sponsor` | — | `sponsor_info()` | 200 | Sponsorship settings: `open`, `max_blocks`, `payments` (true once BTCPay is configured: `payments_enabled()`), `priced`, `bands`, `btc_usd`, `name_max`. See `docs/COORDINATOR.md`. |
| `/api/sponsor/quote` | `lo`, `hi` | `sponsor_quote()` | 200, 400, 409 | Minimum USD and sats for `?lo=&hi=`. Answers while sponsorship is closed; refuses spans that are not open (proven, anchored, claimed or already held). |
| `/api/sponsor/status/<token>` | — | `sponsor_status()` | 200, 404 | One sponsorship, looked up by the sha256 of its private token (`[A-Za-z0-9_-]{16,128}`); `404` otherwise. |
| `/api/sponsors` | — | `sponsors_public()` | 200 | Public table of sponsorships whose status is paid, proving or proven and whose settled amount covers the minimum (`SPONSOR_PUBLIC_SQL`). |
| `/api/donations` | — | `donations_public()` | 200 | Public donations record for hazync.org/donations/: every settled BTCPay invoice reduced to date and amount, newest first, cached for `DONATIONS_TTL`. Publishes no txid, address or invoice id — that would make the whole donations wallet public. Amounts are `paidAmount` (what arrived), not `amount` (what the invoice asked for). Returns `{error}` rather than an empty list when BTCPay cannot be read, so a failure never renders as 'nobody has ever donated'. |
| `/api/provers` | — | `provers_public()` | 200 | Every contributor with work, best first, for hazync.org/provers/. Same rows as `/api/state`'s `leaderboard` and built by the same `prover_rows()`, but NOT truncated — state ships eight because the block map polls it every ten seconds. Moderated keys are hidden here as there; `progress.contributors` counts them, so the tile and this list differ on purpose. Cached `PROVERS_TTL`. |
| `/api/pick` | — | `pick()` | 200, 404 | Advice only, claims nothing: the first block after the frontier that is not proven here or at a peer, not held, not (on the first pass) being proven at a peer, and has a witness. `404` if none. |
| `/api/meta` | — | `expected_method_id()`, `frontier_hi()`, `handover_meta()`, `source_sha256()`, `reorg_meta()`, `tip_run_meta()` | 200 | Pre-flight: `method_id` (the `method-id` output of `HAZYNC_HOST`), `frontier`, `reproduce` (`reproduce/METHOD_ID`) and `source_sha256` of the running `server.py`; the newest `reorg`, `reorg_alert`, and `tip_run` (REORG.md §19: the handover height, each run's highest bundle, the tip run's position; null with one run). |
| `/api/spinelease` | — | `spine_lease_view()` | 200 | Who holds the anchor lease: `{held, holder, since, until, ttl}`, or `{held: false, ttl}` when nobody does. |
| `/api/foldable` | `limit` | `foldable()` | 200 | Sibling pairs of the canonical fold tree whose parent is not yet verified. `?limit=` clamped to 1-32, default 32 (`FOLDABLE_DEFAULT`; 8 before #333). A pair under a live fold claim is left out. |
| `/api/spine` | — | `spine_head()` | 200, 404 | Spine head metadata (`lo`, `hi`, `out_tip`, `out_leaves`, `range_work`, `sha256`, `bytes`, `handle`, `pubkey`, `ts`); `404` before the first spine. |
| `/api/spine/segments` | — | `spine_segments()`, `spine_head()` | 200 | Who absorbed each block into the spine, as runs keyed on pubkey (#244). Cached for `VRANGES_CACHE_TTL`. |
| `/api/spine/proof` | — | `spine_head()` | 200, 404 | The spine receipt bytes, served as `hazync-spine-1-<hi>.hzk`. Check with `hazync-verify`. |
| `/api/zync/proof` | — | — | 200, 404 | The receipt the zyncAPP facts are at (`ZYNC_PROOF`, kept beside the facts by the zAPP follower: `hazync-engine-zapp-follow-tip` on the engine board), served as `hazync-zapp.hzk`; `404` when unset or missing. Untrusted: the page verifies it, then checks each fact against it. |
| `/api/zapp/deposit/<rest>` | — | `zapp_relay()` | 200, 400, 404, 502 | Deposit bundles, relayed from the box's own deposit builder when `ZAPP_DEPOSIT_URL` is set: only `/tip` and `/deposit/<txid>`; anything else is `400` before it reaches the service, `404` when no service is set, `502` when it is down or its answer is over 4 MiB (a 4xx or 503 from the service is passed on). Untrusted: the page checks the bundle against the reader's own question. (Coin liveness is relayed the same way under `/api/zapp/live/`, with `ZAPP_LIVE_URL`: only `/tip`, `/live/<height\|tip>/<txid>/<vout>` and `/supply/<proof tip>/<height>`, a block's coin totals for the page to check against the proof.) |
| `/api/x/<rest>` | — | `explorer_relay()` | 200, 400, 404, 502 | The explorer data service (`coordinator/explorer_api.py`), relayed when `EXPLORER_URL` is set: only `/blocks?n=`, `/block/<height>`, `/tx/<txid>`, `/engine`, `/race`, `/edge?lo=&n=` and `/headers?lo=&n=` (up to 2,016 raw headers, for `hazync headers --to-tip`), the query rebuilt from whole numbers; anything else is `400` before it reaches the service, `404` when no service is set, `502` when it is down or its answer is over 16 MiB. Block contents come from the box's node, not from a proof. |
| `/api/zync/<rest>` | `at` | `zync_relay()` | 200, 400, 404, 502 | zyncAPP facts (hazync.org/zapp/), relayed from the box's own `zync-serve` when `ZYNC_SERVE_URL` is set: only `/tip`, `/trie/balance/<spk>`, `/trie/history/<spk>` and `/trie/coin/<spk>/<txid>/<vout>`; anything else is `400` before it reaches the service, a query string is dropped (but `at=<height>`, passed on as a height with `ZYNC_RELAY_AT=1`), `404` when no service is set, `502` when it is down. Untrusted: the page checks every fact against a proof it verifies itself. |
| `/api/proof/<id>` | — | `parse_any_range()` | 200, 404 | A retained verified receipt for range id `n` or `lo-hi`, served as `hazync-<lo>[-<hi>].hzk`. The id is shape-checked by `parse_any_range` before it becomes a path. Re-verify with `host verify-any <file> <lo>`, which needs the state before `lo`: the leaf bundle from `/api/witness/<lo>` saved as `leaf_<lo>.bin` in `$HAZYNC_BRIDGE_OUT` (the host defaults to `/root/bridge_bundles`); none is needed for `lo` = 1. |
| `/api/witnesses` | `from`, `count` | `bulk_plan()`, `bundle_path()` | 200, 400 | Bulk bundle sync (#69): a streamed tar of `MANIFEST.json` (`served`, `missing`) then the bundles for `?from=&count=`, `count` at most `BULK_MAX`. `400` on a malformed request. |
| `/api/witness/<height>` | — | `parse_range()`, `bundle_path()` | 200, 404 | One block's prepared input, served raw from `bundle_path()`: on a libzync (`HAZYNC_LIBZYNC=1`) board the binary leaf bundle `leaf_<n>.bin` (`LZLEAF` magic) from the bridge directory; on a first-design (CORE) board the bridge bundle `bundle_<n>.json`; else the legacy `block_<n>.json`. Accepts a height or a range id (its `lo`). `404` if none exists: the public board prunes a leaf once its block is proved below the frontier, so it serves block 1 and blocks near the frontier. |
| `/<path>` | — | — | 200, 404 | Static files under `COORD_WEB`, contained to that directory; `/` serves `index.html`. Not rate limited. |

### POST

| path | body fields read | handler | signature checked (key over message, as named in the handler) | status codes | purpose |
|---|---|---|---|---|---|
| `/api/bot/<rest>` | — | — | sponsor bot key over `bot_message` | — | The sponsor bot's API (#351), write side, signed and loopback-only as above: `/api/bot/key` `{pubkey, sponsorship_id, handle}` registers a key in `sponsor_keys` only for a sponsorship that holds and only with the handle its name gives (the trial key, `sponsorship_id` null, only as `SPONSOR: Hazync trial`), never for a second sponsorship (`409`); `/api/bot/proving` `{sponsorship_id}` moves `paid` to `proving` only while it holds (`409` otherwise); `/api/bot/reconcile` marks proven every hold whose span is covered. |
| `/api/submit` | `range`, `pubkey`, `sig`, `receipt`, `handle` | `submit()` | `pk` over `receipt` | 200, 400, 403, 409, 413, 422, 503 | Submit a receipt for range id `range`, signed over the receipt bytes. A range wider than one block must be tiled exactly by verified ranges (a fold, #281). Blocks held for a sponsorship are accepted only from that sponsorship's registered key. Verified with `host verify-any`; a bad signature or proof is `422`, not `403`. No prior claim is required. |
| `/api/claim` | `pubkey`, `handle`, `sig`, `ts`, `_client_ip`, `nonce` | `claim()` | `pk` over `f'claim:{nonce}:{ts}'.encode()` | 200, 400, 403, 409, 429 | Take the earliest block that is not proven or held, width 1; frontier+1 is re-offered first when a cover of it cannot seam (#281). A claim signed by its key over `claim:<nonce>:<ts>` (within `BEAT_SKEW`) speaks for that key: the per-key cap and the re-take wait count signed and unsigned claims apart, and a signature that does not verify is refused, not treated as unsigned (#310). Unsigned claims are accepted unless `CLAIM_REQUIRE_SIG=1`. A `nonce` makes a retried claim return the same block (#268); a signed claim's nonce must be 16-64 hex, since it is also the claim's id that `/api/release` names. Advisory: `submit` never requires it. |
| `/api/spine` | `pubkey`, `sig`, `receipt`, `handle` | `submit_spine()` | `pk` over `receipt` | 200, 400, 403, 409, 413 | Submit a new spine head, signed over the receipt. `host verify-range` must pass (full genesis pin), then `verify-any` supplies `lo`/`hi`; `lo` must be 1 and `hi` must exceed the current head (`409` otherwise). Recorded as a `spine:1-<hi>` submission. |
| `/api/beat` | `range`, `pubkey`, `sig`, `ts` | `beat()` | `pk` over `f'{rid}:{ts}'.encode()` | 200, 400, 401, 403, 409 | Keep the caller's own claim alive. Signed over `<range>:<ts>` with `ts` as integer seconds within `BEAT_SKEW`. Only the assignee of a live claim may beat it, and not past `CLAIM_MAX`. Rejected beats are logged (`log_beat_rejection`). |
| `/api/rotate` | `sig_old`, `sig_new`, `ts`, `handle`, `old_pubkey`, `new_pubkey` | `rotate()` | `old` over `msg`; `new` over `msg` | 200, 400, 403, 409, 410 | Off by default: `410` unless `ROTATE_ENABLED=1` (#311). Key rotation (#113): both `old_pubkey` and `new_pubkey` sign `hazync-rotate-v1:<old>:<new>:<ts>` (`rotate_message`), `ts` within `ROTATE_MAX_SKEW`. Refuses keys on the moderation list, an old key that already rotated (`409`) and cycles. Records an edge in `rotations`; `vranges` and `submissions` are not rewritten, the old key keeps working, and its work resolves to the head. Used by `hazync rotate`. |
| `/api/sponsor` | `amount_sats`, `lo`, `hi`, `name` | `sponsor_request()` | **none** | 202, 400, 409, 429, 503 | Sponsorship request `{lo, hi, name, amount_sats}`. `503` unless `SPONSOR_OPEN=1`; `amount_sats` must reach the span's minimum. Returns `202` with the private status token once; only its sha256 is stored. Without payments connected it only records the request. With BTCPay connected it opens an invoice for the pledge in sats (status `invoiced`, `checkout_url` in the answer) that holds the blocks while it is open; `503` if BTCPay fails (nothing recorded), `429` over the unpaid-hold caps. |
| `/api/foldclaim` | `pubkey`, `result`, `handle`, `ts`, `nonce`, `sig` | `fold_claim()` | `pk` over `f'foldclaim:{rid}:{nonce}:{ts}'.encode()` | 200, 400, 403, 409, 429 | Reserve one pair offered by `/api/foldable` for `FOLD_CLAIM_TTL` seconds, so other folders are not offered it (#333). Signed by its key over `foldclaim:<result>:<nonce>:<ts>` within `BEAT_SKEW`. Only a key with a verified submission may hold one (`403` with `unproven` otherwise), at most `FOLD_CLAIM_CAP` at a time (`429`); `409` if another key holds the pair or it is already proven. The holder asking again gets its claim back, never extended. Held in memory. Advisory: `submit` accepts a valid fold from anyone, and a verified fold releases its claim. |
| `/api/release` | `ts`, `claim`, `range`, `pubkey`, `sig`, `nonce` | `release()` | `pk` over `f'release:{rid}:{claim_id}:{nonce}:{ts}'.encode()` | 200, 400, 403, 404, 409 | Hand a claimed block back before its claim lapses (#725). A release gives back ONE claim: the key's LIVE claim on `range`, and only if it is the claim named by `claim` (the `nonce` that claim was made with; 16-64 hex, which a signed claim's nonce must be). The row goes back to `open` and `claim()` offers it to anyone at once. Signed over `release:<range>:<claim>:<nonce>:<ts>`; `ts` integer seconds within `BEAT_SKEW`; `nonce` 16-64 hex, fresh per release. The same signed release sent again gets the first answer and changes nothing (nonces kept in memory for 2 x `BEAT_SKEW`); a nonce reused for another block is `409`. `409` with a `status`: `verified` (already proven), `lapsed`, `unreleasable` (an unsigned claim, which has no id to name), `reclaimed` (the key holds the block under a later claim than the one named: that claim stays); someone else's claim is `409` too, a block with no row `404`. Used by `hazync run` on SIGTERM/Ctrl-C and by `hazync release <n> <claim>`. Deploy the coordinator before the worker and the app. |
| `/api/spinelease` | `pubkey`, `handle`, `release`, `ts`, `sig` | `spine_lease()` | `pk` over `msg.encode()` | 200, 400, 403, 409 | Take or renew the anchor lease, so only one worker extends the spine at a time and the others fold instead of racing it. Signed by its key over `spinelease:<ts>` (`spinelease:release:<ts>` with `release: true`) within `BEAT_SKEW`. The holder asking again renews it for `SPINE_LEASE_TTL` seconds; another key gets `409` with `holder` and `until`; a release from the holder frees it at once. Held in memory. Advisory: `POST /api/spine` accepts any spine that advances, lease or not. |

`OPTIONS` on any path: CORS pre-flight: `204` with `Access-Control-Allow-Origin: *`.

Status codes are those the handler can return directly; the global `404`, `413` and `429` above apply as well.

⚠ The comment above the dispatch in `H.do_POST` says allocation endpoints are gone ("no claim, no heartbeat"). It predates `/api/claim` and `/api/beat` coming back; the dispatch table is what runs.

## Coordinator environment (`coordinator/server.py`)

In the order the file reads them. "—" means no default in the call: the variable is unset unless provided.

| variable | default as written | read in | meaning |
|---|---|---|---|
| `COORD_PORT` | `'8899'` | constant `PORT` | Listen port. |
| `COORD_BIND` | `'0.0.0.0'` | constant `BIND` | Listen address. Use `127.0.0.1` behind a reverse proxy; a non-loopback bind in an insecure mode refuses to start (see `COORD_ALLOW_PUBLIC_INSECURE`). |
| `COORD_DB` | `'coordinator.db'` / — | constant `DB`, `reorg_to_cmd()`, `reorg_ack_cmd()` | SQLite database path. |
| `COORD_WEB` | `os.path.join(os.path.dirname(__file__), 'web')` | constant `WEB` | Directory served as static files. |
| `TIP_HEIGHT` | `'958301'` | constant `TIP_FLOOR` | Floor for `chain_tip()`, which bounds acceptable range ids and the progress denominator. |
| `TIP_CACHE_TTL` | `'300'` | constant `TIP_TTL` | Seconds `_servable_high()` caches the highest block with a bundle on disk. |
| `TIP_FILE` | `'/var/lib/hazync/node_tip'` | constant `TIP_FILE` | File holding the node's height, written by `deploy/hazync-node-tip.*`. |
| `TIP_FILE_MAX_AGE` | `'3600'` | constant `TIP_FILE_AGE` | Seconds after which `TIP_FILE` is ignored as stale. |
| `RANGE_SIZE` | `'1000'` | constant `RANGE_SIZE` | Width of a board row, the legacy claim grid, and the default `BULK_MAX`. |
| `SEED_RANGES` | `'60'` | constant `SEED` | Number of `RANGE_SIZE` rows `init_db()` seeds. |
| `WITNESS_DIR` | `os.path.join(os.path.dirname(__file__), 'witnesses')` | constant `WITNESS` | Legacy per-block witnesses, `block_<n>.json`. |
| `HAZYNC_BRIDGE_OUT` | `''` | constant `BRIDGE_DIR` | Archive-node bundle directory, `bundle_<n>.json`; empty means none. |
| `HAZYNC_LIBZYNC` | — | constant `LIBZYNC` | `1`: a libzync coordinator. The bridge directory holds prep's `leaf_<n>.bin`, `HAZYNC_HOST` is a libzync host, `GENESIS_TIP` is `host libzync-genesis-tip`, and `verify-any` is given the claimed start height. |
| `BULK_MAX` | `str(RANGE_SIZE)` | constant `BULK_MAX` | Maximum `count` for one `GET /api/witnesses`. |
| `HAZYNC_HOST` | `''` | constant `HOST_BIN` | Host binary run for `verify-any`, `verify-range` and `method-id`. |
| `VERIFY_MODE` | `'mock' if not HOST_BIN else 'real'` | constant `VERIFY` | `real` runs the host; `mock` accepts without verifying and still needs `COORD_ALLOW_MOCK`. |
| `COORD_STATE` | `os.path.join(os.path.dirname(__file__), 'state')` | constant `STATE_DIR` | Scratch directory for receipts while they are verified. |
| `COORD_PROOFS` | `os.path.join(os.path.dirname(__file__), 'proofs')` | constant `PROOFS_DIR` | Retained receipts, `proof_<id>.bin`, served by `/api/proof/`. |
| `COORD_SPINE` | `os.path.join(os.path.dirname(__file__), 'spine')` | constant `SPINE_DIR` | `spine.bin` and `spine.json`. |
| `GENESIS_TIP` | `'6fe28c0ab6f1b372c1a6a246ae63f74f931e8365e15a089c68d6190000000000'` | constant `GENESIS_TIP` | Genesis block hash (internal byte order) used by `is_genesis_anchored`. |
| `CLAIM_TTL` | `'3600'` | constant `CLAIM_TTL` | Seconds a claim stays live after `COALESCE(last_beat, claimed_at)`; a claim that has never beaten is released sooner, at `CLAIM_GRACE`. |
| `CLAIM_MAX` | `'86400'` | constant `CLAIM_MAX` | Hard cap in seconds from `claimed_at`, whatever the beats. |
| `CLAIM_GRACE` | `'600'` | constant `CLAIM_GRACE` | Seconds before a claim that has never beaten is released (#296). |
| `CLAIM_OPEN_MAX` | `'4'` | constant `CLAIM_OPEN_MAX` | Live claims one key may hold at once; a further claim is refused with 429 until one is proven or lapses. `0` means no limit. |
| `CLAIM_NEW_IP_MAX` | `'8'` | constant `CLAIM_NEW_IP_MAX` | Live claims that keys with no proven block may hold together from one IP (0: no limit; RATE_EXEMPT addresses are exempt); a key with a proven block is limited by CLAIM_OPEN_MAX only. |
| `CLAIM_RETAKE_WAIT` | `'3600'` | constant `CLAIM_RETAKE_WAIT` | Seconds before a key may re-take a block its own claim let lapse without a heartbeat; other keys are offered it at once. `0` means straight away. |
| `CLAIM_REQUIRE_SIG` | `'0'` | constant `CLAIM_REQUIRE_SIG` | `1` refuses claims that are not signed by their key (#310). Off by default: workers up to v0.21.4 do not sign claims. |
| `FOLD_CLAIM_TTL` | `'60'` | constant `FOLD_CLAIM_TTL` | Seconds a fold claim (`POST /api/foldclaim`) holds its pair. Held in memory, so a restart forgets them (#333). |
| `FOLD_CLAIM_CAP` | `'2'` | constant `FOLD_CLAIM_CAP` | Live fold claims one key may hold at once; a further one is refused with 429 (#333). |
| `SPINE_LEASE_TTL` | `'600'` | constant `SPINE_LEASE_TTL` | Seconds the anchor lease (`POST /api/spinelease`) lasts after the holder's last renewal (default 600). Held in memory, so a restart frees it. |
| `BEAT_SKEW` | `'120'` | constant `BEAT_SKEW` | Allowed distance in seconds between a beat's signed `ts` and server time. |
| `MAX_ATTEMPTS` | `'3'` | constant `MAX_ATTEMPTS` | Block-implicating failures after which a range is PARKED as `failed` (#460). A parked range keeps its interval and is never offered again; recover it with `coordinator/deploy/hazync-unpark.py`. |
| `MAX_ENV_FAILURES` | `'12'` | constant `MAX_ENV_FAILURES` | Environmental failures after which the coordinator says so in the journal (#460). It never parks: an OOM on an oversubscribed GPU is evidence about the fleet, not about the block. |
| `CLAIM_WIDTH` | `'1'` | constant `CLAIM_WIDTH` | Second accepted claim-id grid in `parse_range`, beside `RANGE_SIZE`. |
| `MAX_BODY` | `str(8 << 20)` | constant `MAX_BODY` | Maximum POST body and base64 receipt length, in bytes (`413` above it). |
| `MAX_HANDLE` | `'48'` | constant `MAX_HANDLE` | Handle length cap. A registered sponsor key gets room for `SPONSOR: ` plus a 40-character name if that is longer (`handle_cap`). |
| `RATE_MAX` | `'120'` | constant `RATE_MAX` | POST requests per IP per window. |
| `RATE_MAX_GET` | `'600'` | constant `RATE_MAX_GET` | `GET /api/*` requests per IP per window. |
| `RATE_WINDOW` | `'60'` | constant `RATE_WINDOW` | Rate-limit window, seconds. |
| `RATE_MAP_MAX` | `'50000'` | constant `RATE_MAP_MAX` | Rate map size at which aged-out keys are evicted. |
| `STATE_CACHE_TTL` | `'1.5'` | constant `STATE_TTL` | Seconds `/api/state` is coalesced. |
| `TRUSTED_PROXIES` | `'127.0.0.1,::1'` | constant `TRUSTED_PROXIES` | Peers whose `X-Forwarded-For` is believed, comma-separated. |
| `HANDLE_DENY` | `'satoshi,satoshinakamoto,admin,administrator,official,bitcoinghost,bitcoinghostofficial,hazync,moderator,mod,root,system,team,support,staff'` | constant `HANDLE_DENY` | Reserved handles, compared after reducing to lowercase letters and digits. |
| `MOD_BLOCK_FILE` | `os.path.join(os.path.dirname(__file__), 'mod_block.txt')` | constant `MOD_BLOCK_FILE` | Takedown list of pubkeys hidden from the public board; re-read on every call. |
| `VRANGES_CACHE_TTL` | `'120'` | constant `VRANGES_TTL` | Cache TTL for `/api/vranges` and `/api/spine/segments`. |
| `BLOCKSTATUS_CACHE_TTL` | `'30'` | constant `BLOCKSTATUS_TTL` | Cache TTL for `/api/blockstatus`, the block map's colours. Separate from `VRANGES_CACHE_TTL` because that one is sized for the ~25 s index rebuild while this endpoint rebuilds in ~338 ms; served staleness is this plus the map's poll interval. |
| `VERIFY_CONCURRENCY` | `str(max(1, os.cpu_count() or 2))` | constant `_verify_sem` | Maximum concurrent receipt verifications (`_verify_sem`). |
| `RATE_EXEMPT` | `''` | constant `RATE_EXEMPT` | IPs exempt from rate limiting, comma-separated. |
| `DB_BUSY_TIMEOUT` | `'15'` | constant `DB_BUSY_TIMEOUT` | SQLite busy timeout, seconds. |
| `PEER_COORDINATORS` | `''` | constant `PEERS` | Peer coordinator base URLs, comma-separated; enables peer sync. |
| `PEER_TTL` | `'300'` | constant `PEER_TTL` | Seconds peers' proven and busy heights are cached. |
| `PEER_BUSY_MAX_WIDTH` | `'10000'` | constant `PEER_BUSY_MAX_WIDTH` | Widest peer claim honoured as busy, blocks. |
| `PEER_BUSY_MAX_TOTAL` | `'200000'` | constant `PEER_BUSY_MAX_TOTAL` | Most busy heights accepted from peers. |
| `COORD_ALLOW_UNSIGNED` | — | `__main__`, `verify_sig()` | If set and no ed25519 library is present, `verify_sig` accepts everything. Development only. |
| `ROTATE_MAX_SKEW` | `'300'` | constant `ROTATE_MAX_SKEW` | Allowed distance in seconds between a rotation's `ts` and server time. |
| `ROTATE_ENABLED` | `'0'` | constant `ROTATE_ENABLED` | `1` turns on `POST /api/rotate`. Default `0`: rotation answers `410`, because a stolen `key.hex` can sign both halves of a rotation (#311). |
| `COORD_ALLOW_MOCK` | — | `__main__`, `verify_receipt()`, `verify_spine()` | Required for `VERIFY_MODE=mock` to accept anything. |
| `HAZYNC_LZ_STATE_DIR` | `''` | constant `LZ_STATE_DIR` | prep's state directory (its `out/`). The backstop compares every verified range with the block hashes in its `state_<h>.json`; it also gives the default record directory. Unset: no reorg handling. |
| `HAZYNC_LZ_REORG_DIR` | `os.path.join(LZ_STATE_DIR, 'reorg', 'records') if LZ_STATE_DIR else ''` | constant `REORG_DIR` | Where prep writes reorg records. Default `$HAZYNC_LZ_STATE_DIR/reorg/records`. |
| `HAZYNC_LZ_REORG_ACK_DIR` | `''` | constant `REORG_ACK_DIR` | Where the coordinator writes its ack of an applied record. Default: the record directory. On hazync-proof prep runs as root, so point both sides at a directory this service owns. |
| `HAZYNC_LZ_TIP_FROM` | `'0'` | constant `TIP_FROM` | D1 (REORG.md §19): the first block the TIP RUN serves (X); blocks below come from the board pass. `0`: one run. |
| `HAZYNC_LZ_TIP_STATE_DIR` | `''` | constant `TIP_STATE_DIR` | The tip run's `out/` (its `state_<h>.json` for h >= X - 1, `PREP_TIP.json`, `REWIND`, `reorg/records`). |
| `HAZYNC_LZ_TIP_BRIDGE_OUT` | `''` | constant `TIP_BRIDGE_DIR` | The tip run's leaf bundles (blocks from X). |
| `HAZYNC_LZ_TIP_REORG_DIR` | `''` | constant `TIP_REORG_DIR` | The tip run's reorg records. Default: `<HAZYNC_LZ_TIP_STATE_DIR>/reorg/records`. |
| `HAZYNC_LZ_TIP_REORG_ACK_DIR` | `''` | constant `TIP_REORG_ACK_DIR` | Where its records are acked (the tip run's prep `HAZYNC_REORG_ACK_DIR`); must differ from the board pass's (start-up refuses one directory for both, exit 3). |
| `TIP_CLAIM_FIRST` | `'0'` | constant `TIP_CLAIM_FIRST` | `1`: claims hand out the tip run's blocks before the backfill's, to workers able to prove them (`tip: true` in the claim, or earned: TIP_CLAIM_EARNED_S). Off by default; the shipped tip-run.conf sets it (REORG.md §19, decision 3). |
| `HAZYNC_LZ_BLOCKS_DIR` | `''` | constant `BOARD_BLOCKS_DIR` | The board pass's block directory (its fetcher's): a reorg stop marker there (blocks/REORG, REORG_TOO_DEEP) fences the run above its fork. Unset: no fence. |
| `HAZYNC_LZ_TIP_BLOCKS_DIR` | `''` | constant `TIP_BLOCKS_DIR` | The tip run's block directory: the same fence for the tip run (REORG.md §19, review MEDIUM 2). |
| `REORG_POLL_S` | `'2'` | constant `REORG_POLL_S` | Seconds between scans of the record directory. |
| `REORG_FAILURE_GRACE` | `str(CLAIM_MAX)` | constant `REORG_FAILURE_GRACE` | Seconds after a rewind during which a failed verification of an orphaned block answers `409 reorged` and is not counted against the block. Default `CLAIM_MAX`. |
| `SPINE_HEADS_KEEP` | `'2016'` | constant `SPINE_HEADS_KEEP` | Blocks of spine heads kept below the head (`spine/heads/`) so a rewind can fall back to a kept head. |
| `COORD_CRASH_FILE` | — | `reorg_rewind()` | Test hook for the end-to-end harness: if this file exists, a rewind dies between its file moves and its commit, as a crash would. Never set in production. |
| `REORG_AUTO_MAX_DEPTH` | `'2016'` | constant `REORG_AUTO_MAX_DEPTH` | A rewind deeper than this below the highest verified block is never applied from a record, only by a person with `--reorg-to`. |
| `REORG_BACKSTOP_S` | `'60'` | constant `REORG_BACKSTOP_S` | Seconds between backstop runs (verified ranges against prep's chain; writes `meta.reorg_backstop_at`). |
| `REORG_REWIND_QUIET_S` | `str(2 * 3600)` | constant `REORG_REWIND_QUIET_S` | Seconds prep's `out/REWIND` keeps the backstop quiet; an older one no longer does. |
| `REORG_META_TTL` | `'5'` | constant `REORG_META_TTL` | Seconds `/api/meta`'s `reorg` block is cached. |
| `FRONTIER_CACHE_TTL` | `'2'` | constant `FRONTIER_TTL` | Seconds the frontier chain is cached (single-flight). |
| `FRONTIER_SETTLE` | `'30'` | constant `FRONTIER_SETTLE` | Seconds a verified cover of frontier+1 must predate the frontier snapshot before `claim()` re-offers it and `/api/state` calls it unseamable (#339). |
| `CACHE_MAX_STALE` | `'60'` | constant `CACHE_MAX_STALE` | Seconds past its TTL that `/api/state` and `/api/blockstatus` may still be served while they rebuild in the background; beyond it the caller rebuilds. |
| `SPONSOR_OPEN` | `'0'` | constant `SPONSOR_OPEN` | `1` opens `POST /api/sponsor`. |
| `SPONSOR_MAX_BLOCKS` | `'1000'` | constant `SPONSOR_MAX_BLOCKS` | Largest span one sponsorship may cover. |
| `SPONSOR_PRICE_BANDS` | `list(SPONSOR_PRICE_BANDS_DEFAULT) (when unset)` | constant `SPONSOR_PRICE_BANDS` | JSON `[[lo, hi, usd_per_block], ...]`; set but invalid means unpriced. |
| `SPONSOR_BTC_USD` | — | constant `SPONSOR_BTC_USD` | Dollars per bitcoin for converting minimums to sats when payments are not connected (with BTCPay, its store rate is used); unset means no sats minimum. |
| `SPONSOR_HOLD_ALERT` | `str(6 * 3600)` | constant `SPONSOR_HOLD_ALERT` | Age in seconds after which a hold on the frontier's next block is reported in `/api/state`. |
| `BTCPAY_URL` | `''` | constant `BTCPAY_URL` | BTCPay Server base URL, e.g. `https://donate.hazync.org`. Payments are connected only with this, `BTCPAY_STORE_ID` and a readable `BTCPAY_API_KEY_FILE`. |
| `BTCPAY_STORE_ID` | `''` | constant `BTCPAY_STORE_ID` | The BTCPay store sponsorship invoices are opened in. |
| `BTCPAY_API_KEY_FILE` | `''` | constant `BTCPAY_API_KEY_FILE` | File holding a Greenfield API key for that store only (create and view invoices, view store settings). Kept in a file so the unit never shows it. |
| `BTCPAY_TIMEOUT` | `'15'` | constant `BTCPAY_TIMEOUT` | Seconds a call to BTCPay may take. |
| `SPONSOR_INVOICE_MINUTES` | `'30'` | constant `SPONSOR_INVOICE_MINUTES` | Minutes a sponsorship invoice stays payable, and holds its blocks. |
| `SPONSOR_INVOICE_WATCH` | `str(3 * 86400)` | constant `SPONSOR_INVOICE_WATCH` | Seconds after expiry the poller keeps asking BTCPay about an invoice, so a late payment is credited. |
| `SPONSOR_POLL_S` | `'30'` | constant `SPONSOR_POLL_S` | Seconds between payment polls. |
| `SPONSOR_CONFIRMING_HOLD` | `str(2 * 3600)` | constant `SPONSOR_CONFIRMING_HOLD` | Seconds a payment BTCPay has seen but not confirmed keeps an unpaid hold, re-armed each poll. |
| `SPONSOR_UNPAID_HOLD_MAX` | `'5000'` | constant `SPONSOR_UNPAID_HOLD_MAX` | Most blocks all unpaid invoices together may hold. |
| `SPONSOR_OPEN_INVOICES_PER_IP` | `'3'` | constant `SPONSOR_OPEN_INVOICES_PER_IP` | Most unpaid invoices one address may have open. |
| `SPONSOR_RETURN_URL` | `'https://hazync.org/sponsors/'` | constant `SPONSOR_RETURN_URL` | Where the checkout sends a sponsor back to; `#t=<token>` is appended. |
| `SPONSOR_RATE_TTL` | `'60'` | constant `SPONSOR_RATE_TTL` | Seconds BTCPay's bitcoin price is cached. |
| `SPONSOR_RATE_STALE` | `'600'` | constant `SPONSOR_RATE_STALE` | Seconds the last good BTCPay price is still used when BTCPay stops answering. |
| `DONATIONS_TTL` | `'300'` | constant `DONATIONS_TTL` | Seconds the public donations record is cached before BTCPay is asked again. |
| `DONATIONS_MAX` | `'250'` | constant `DONATIONS_MAX` | How many recent invoices the donations record asks BTCPay for in one call. |
| `SPONSOR_BOT_PUBKEY_FILE` | `''` | constant `SPONSOR_BOT_PUBKEY_FILE` | File holding the sponsor bot's ed25519 public key (hex). Unset or unreadable: every `/api/bot/` request is refused `503`. |
| `SPONSOR_BOT_SKEW` | `'120'` | constant `SPONSOR_BOT_SKEW` | Seconds a sponsor bot request's timestamp may be off; its nonce is remembered twice as long. |
| `PROVERS_TTL` | `'30'` | constant `PROVERS_TTL` | Seconds the full prover list is cached before it is rebuilt. |
| `ZYNC_SERVE_URL` | `''` | constant `ZYNC_SERVE` | The local `zync-serve` behind `/api/zync/*` (e.g. `http://127.0.0.1:8601`). Unset: no relay. |
| `ZYNC_PROOF` | `''` | constant `ZYNC_PROOF` | The receipt `/api/zync/proof` serves: the proof of 1..H the zync-serve facts are at. Unset: `404`. |
| `ZYNC_RELAY_AT` | `'0'` | constant `ZYNC_RELAY_AT` | `1`: the relay passes `?at=<height>` on (zync-serve's tip mode serves two heights, ZAPP_FOLLOWER Z4). Unset: dropped (an older zync-serve refuses it). |
| `ZAPP_LIVE_URL` | `''` | constant `ZAPP_LIVE` | The local coin-liveness producer behind `/api/zapp/live/*` (e.g. `http://127.0.0.1:8603`). Unset: `404`. |
| `ZAPP_DEPOSIT_URL` | `''` | constant `ZAPP_DEPOSIT` | The local deposit bundle builder behind `/api/zapp/deposit/*` (e.g. `http://127.0.0.1:8604`). Unset: `404`. |
| `EXPLORER_URL` | `''` | constant `EXPLORER` | The local explorer data service behind `/api/x/*` (e.g. `http://127.0.0.1:8606`). Unset: `404`. |
| `LZ_HANDOVER_AT` | `'0'` | constant `LZ_HANDOVER_AT` | Handover height H: the first block the new image proves (docs/HANDOVER.md). With the old image's host the board is in the `pre` era (nothing reaches H); with a host whose lineage pins a handover at H it is `post` (claims start at H+1; block H arrives as the [1..H] spine). `0`: no handover. |
| `LZ_HANDOVER_ERA` | — | `handover_era()` | `pre` or `post`: stands in for the host's lineage in mock mode (tests). Unset in production. |
| `TIP_CLAIM_EARNED_S` | `'3600'` | constant `TIP_CLAIM_EARNED_S` | Seconds: a worker whose single tip block was verified within this of its claim gets tip blocks first without saying `tip: true`. |
| `BEAT_LOG_WINDOW` | `'600'` | constant `BEAT_LOG_WINDOW` | Seconds identical beat rejections are collapsed into one log line. |
| `COORD_ALLOW_PUBLIC_INSECURE` | — | `__main__` | Allows a non-loopback bind in an insecure mode. Not for production. |
| `PEER_SYNC_INTERVAL` | `'300'` | `__main__` | Seconds between peer sync passes (only when `PEER_COORDINATORS` is set). |

Startup (`__main__`) refuses a non-loopback `COORD_BIND` when `VERIFY_MODE` is not `real`, `COORD_ALLOW_MOCK` or `COORD_ALLOW_UNSIGNED` is set, or the ed25519 library is missing, unless `COORD_ALLOW_PUBLIC_INSECURE` is set.

## Worker CLI (`coordinator/hazync`, shipped as `hazync-worker`)

Every request sends `User-Agent: hazync-worker/{VERSION}`. `VERSION` is `"dev"` in the source and is stamped with the release by `scripts/package-release.sh`; a `dev` build refuses to POST to the default public coordinator (`_guard_dev_writes`).

### Commands

From `main()`'s dispatch table; usage and summary from the module docstring.

| command | handler | usage | summary |
|---|---|---|---|
| `id` | `cmd_id()` | `hazync id` | create/show your signing identity (ed25519) |
| `pick` | `cmd_pick()` | `hazync pick` | show the board frontier (does not claim anything) |
| `prove` | `cmd_prove()` | `hazync prove <id>` | prove that range on this box -> ~/.hazync/receipts/<id>.bin (submits nothing) |
| `selftest` | `cmd_selftest()` | `hazync selftest` | pre-flight: prover present, guest id matches, verifies a real proof, PROVES block 1 (slow on CPU) |
| `submit` | `cmd_submit()` | `hazync submit <id>` | sign the receipt with your key and submit it for verification |
| `run` | `cmd_run()` | `hazync run [id] --distributed` | REFUSED: mode 6 went with RISC Zero (CUTOVER C8); use HAZYNC_ENGINE_GPUS |
| `spine` | `cmd_spine()` | `hazync spine [n]` | advance the genesis-anchored spine n steps, each absorbing the widest chunk available (default: all) |
| `fold` | `cmd_fold()` | `hazync fold [n]` | fold n adjacent proven ranges into wider ones (default 1) — helps everyone |
| `auto` | `cmd_auto()` | `hazync auto` | fold one pair if the board offers one, else prove one block (#890: a pod balances itself) |
| `rotate` | `cmd_rotate()` | `hazync rotate <key.hex>` | move an older key's blocks onto this box's identity (both keys sign; off unless the coordinator sets ROTATE_ENABLED=1, #311) |
| `notify` | `cmd_notify()` | `hazync notify new` | push to your phone (ntfy) when this worker stops or cannot work; also: test \| off \| <topic or URL> |
| `release` | `cmd_release()` | `hazync release <id> <claim>` | hand a block you claimed back to the board now (claim = the id on its 'claimed block' line) |
| `headers` | `cmd_headers()` | `hazync headers --to-tip` | then the newer headers to Bitcoin's tip, as a second proof after the first (v1.0.4) |

### Environment

| variable | default as written | read in | meaning |
|---|---|---|---|
| `HAZYNC_HOME` | `os.path.expanduser('~/.hazync')` | constant `HOME` | Identity (`key.hex`, `handle`) and receipts. A different directory is a different contributor. |
| `COORD_URL` | `DEFAULT_COORD` | constant `COORD` | Coordinator base URL. |
| `HAZYNC_HOST` | `''` | `_find_host()` | Prover binary. Unset: looked for beside the CLI, in `$HAZYNC_HOME/bin` and `$HAZYNC_HOME`, then `hazync-*` names on `PATH`. Never the working directory, and the bare name `host` only beside the CLI (#312). |
| `WITNESS_DIR` | `str(HOME / 'witnesses')` | constant `WITNESS` | Legacy per-block witnesses for the replay path. |
| `BUNDLE_DIR` | `str(HOME / 'bundles')` | constant `BUNDLES` | Bundles fetched from the coordinator for the bridge path. |
| `HAZYNC_ALLOW_DEV_WRITES` | — | `_guard_dev_writes()` | `1`, `true` or `yes` lets a source checkout (`VERSION = "dev"`) POST to the default public coordinator. |
| `HAZYNC_NTFY` | `''` / — | `_ntfy_url()`, `cmd_notify()`, constant `_SETTINGS` | An ntfy topic or URL for alerts when this worker stops or cannot work; overrides what `hazync notify` saved. `off` disables. |
| `HAZYNC_NTFY_REPEAT` | `'3600'` | `notify()` | Seconds before the same problem is pushed again. |
| `HAZYNC_GPU_LOCK` | `'/tmp/hazync-gpu.lock'` | `gpu_lock()` | Lock file serialising GPU jobs on one box; `none` disables it. |
| `HAZYNC_STALL_MIN` | `'600'` | `_prove_watched_inner()` | Minimum seconds without segment progress before a prove is killed. An engine prove (`HAZYNC_ENGINE` set) prints no segment lines: it is killed after this long with no output line and no CPU use by its process group (where CPU cannot be read, the larger of this and `HAZYNC_FIRST_PROGRESS`). |
| `HAZYNC_FIRST_PROGRESS` | `'1800'` | `_prove_watched_inner()` | Seconds allowed before the first segment completes. |
| `HAZYNC_ASSEMBLY_MIN` | `'1800'` | `_prove_watched_inner()` | Floor, in seconds, of the silent lift-and-join budget after the last segment. |
| `HAZYNC_PROVE_TIMEOUT` | `('86400' if engine else '21600') if watch else '5400'` | `_prove_watched_inner()` | Outer bound, seconds, for one host invocation (24 h for an engine prove, 6 h for another watched prove, 90 min otherwise). |
| `HAZYNC_TICK` | `'60'` | `_prove_watched_inner()` | Seconds between progress lines; a beat is sent on a tick only if a segment finished (an engine prove: output or CPU use) since the last one. |
| `HAZYNC_CPU_SAMPLE` | `'10'` | `_prove_watched_inner()` | Seconds between readings of an engine prove's CPU use (Linux `/proc`). |
| `HAZYNC_ENGINE_QUIET_MAX` | `'10800'` | `_prove_watched_inner()` | Seconds an engine prove may go without an output line, whatever its CPU does (default 3 h). Past it the prove is killed as spinning and not retried; so is one that reaches `HAZYNC_PROVE_TIMEOUT`. |
| `HAZYNC_ENGINE_PROOF_MAX` | `'43200'` | `_prove_watched_inner()` | Seconds an engine prove may go without completing a proof (the host's `engine: <name> proved in` line), counted from its start or its last one, whatever its output or CPU does (default 12 h). Past it the prove is killed and not retried. |
| `HAZYNC_FOLD_CONCURRENCY` | `'1'` | `_fold_conc()` | Folds run concurrently within one tree level. |
| `HAZYNC_SUBMIT_RETRIES` | `'5'` | `_submit_retries()` | How often a submission answered 503 `retry` (the board could not read a state just then) is sent again. Default 5. |
| `HAZYNC_TIP` | — | `claim_body()` | `1`: this box can prove a mainnet tip block in reasonable time; claims say `tip: true` and a board with TIP_CLAIM_FIRST offers tip blocks first. |
| `HAZYNC_SPINE_VRANGES_TTL` | `'300'` | constant `SPINE_VRANGES_TTL` | Seconds `hazync spine` reuses its copy of `/api/vranges`. |
| `HAZYNC_SPINE_MIN_WIDTH` | `'1'` | constant `SPINE_MIN_WIDTH` | `hazync spine` waits until the folded piece at its edge is this many blocks wide (capped at the widest the fold tree allows there) before absorbing it. Default 1: absorb at once. 64 frees most of a shared card for folding (ROADMAP 7.2). |
| `HAZYNC_SPINE_MAX_WAIT` | `'1800'` | constant `SPINE_MAX_WAIT` | The longest `hazync spine` waits at one edge for HAZYNC_SPINE_MIN_WIDTH, in seconds (default 1800); then it absorbs what there is. |
| `HAZYNC_SPINE_WAIT_POLL` | `'60'` | constant `SPINE_WAIT_POLL` | Seconds between checks while `hazync spine` waits for a wider piece (default 60). |
| `HAZYNC_PLAIN` | — | `_interactive()` | `1` turns off the terminal header and menu even at a terminal (pods, the launcher and pipes never get them); the menu sets it for the commands it runs. |
| `TERM` | `''` | `_interactive()` | `dumb` (or unset) keeps the worker plain: no header or menu. |
| `NO_COLOR` | — | `_paint()` | Set to anything: the terminal header and menu print without colour (https://no-color.org). |
| `COLORTERM` | `''` | `_paint()` | `truecolor` or `24bit`: the header uses the site's exact colours; otherwise the nearest of 256. |
| `HAZYNC_RELEASE` | `'v' + VERSION if VERSION != 'dev' else ''` | `_release_base()` | `hazync headers`: the release tag to download from (default: this worker's own version). |
| `HAZYNC_ENGINE` | `''` | `_find_engine()` | `hazync headers`: the engine binary to prove the header chain with. Default: the release's engine next to the worker (the CUDA build when `nvidia-smi` is found), then on `PATH`. |
| `HAZYNC_HEADERS_KEYS` | `d / 'keys'` | `_headers()` | `hazync headers`: a directory holding the header-chain keys, instead of downloading `hazync-keys-headers.tar.gz`. |
| `HAZYNC_HEADERS_STREAM` | `d / HDR_STREAM` | `_headers()` | `hazync headers`: a headers file to prove, instead of downloading `hazync-headers-0-975278.stream`. It is checked against the release's hash either way. |
| `BITCOIN_CLI` | `'bitcoin-cli'` | `_tip_from_node()` | `hazync headers --to-tip`: the command that reaches your own node (default `bitcoin-cli`). When it answers, the newer headers come from it; otherwise from the board's `/api/x/headers`. |
| `HAZYNC_ZAPP_HEADERS` | `d / 'zapp-headers'` | `_headers_tip()` | `hazync headers --to-tip`: a header-chain verifier (`hazync-zapp-headers`) to use instead of downloading the release's. It checks the two proofs together. |

### Set for the host binary

| variable | value | set in | meaning |
|---|---|---|---|
| `HAZYNC_PLAIN` | `'1'` | `_child()` | The terminal menu runs each command plain, without a second header. |
| `HAZYNC_PROGRESS_EVERY` | `'1' (unless already set)` | `_run_with_seg_retry()` | Makes the host print one line per completed segment, which the watchdog reads (#256). |
| `HAZYNC_BRIDGE_OUT` | `BUNDLES` / `str(wd)` | `cmd_prove()`, `cmd_selftest()` | Bundle directory for `prove-range-bridge`. |
| `HAZYNC_WITNESS_DIR` | `WITNESS` | `cmd_prove()` | Witness directory for the replay path `prove-range`. |
| `HAZYNC_SEG_PO2` | `str(_po2)` | `_run_with_seg_retry()` | Segment size for this attempt, stepping down on failure; an inherited value sets the first attempt. |

## Launcher (`coordinator/run-workers.sh`, shipped as `hazync-run-workers.sh`)

`run-workers.sh [N] [--drain|--stop]`: N defaults to `4`. `--drain` stops the loops and waits for the blocks in flight to be submitted; `--stop` stops at once and abandons them. Starting, it checks the host's guest id against `/api/meta` and runs a GPU smoke prove before starting any loop, then restarts each loop's command until it exits `78` (`EX_CONFIG`). Exit `75` (`EX_TEMPFAIL`, nothing to claim right now) waits 30 s and is not a failure. With alerts set up (`hazync notify`), a loop pushes after `NOTIFY_FAIL_STREAK` failures in a row, on recovery and when it stops, and the launcher pushes when it refuses to start.

### Environment

| variable | default as written | meaning |
|---|---|---|
| `COORD_URL` | `https://api.hazync.org` | Coordinator base URL, used for the `/api/meta` guest-id pre-flight. |
| `LOG_DIR` | `$HOME/hazync-workers` | Per-worker logs `worker_<i>.log` and bundle directories `bundles_<i>`. |
| `MODE` | `prove` | What the loops run; see the modes table. |
| `HAZYNC_FOLD_WORKERS` | `1` | In `mixed`, how many workers fold (default 1); the rest prove, but for the spine worker (the last, when N > 2). Refused if it leaves no worker proving (ROADMAP 7.2). |
| `DRAIN_WAIT` | `7200` | Seconds `--drain` waits for blocks in flight to be submitted before it stops them anyway (default 7200). |
| `HAZYNC_HOST` | (required) | Prover binary. Required, and must be executable. |
| `HAZYNC_ENGINE` | `(empty)` | The OpenVM prover (`hzengine`), for the engine board (engine/BOARD_ENGINE.md). Set: the workers prove through it, `HAZYNC_HOST` drives them; checked executable before anything is claimed. Unset: the host proves alone. |
| `HAZYNC_ENGINE_KEYS` | (required) | The image's key directory (the release's `hazync-keys-core.tar.gz` unpacked). Required with `HAZYNC_ENGINE`; every key file must be present before anything is claimed. |
| `HAZYNC_ENGINE_VK` | `$HAZYNC_ENGINE_KEYS/vk.bin` | The key file readers verify with (default `$HAZYNC_ENGINE_KEYS/vk.bin`); its SHA-256 must be `HAZYNC_ENGINE_VK_PIN`. |
| `HAZYNC_ENGINE_VK_PIN` | `(empty)` | The release's published core key pin (64 hex digits). Required with `HAZYNC_ENGINE`: the image id does not authenticate a key file, the pin does (engine/VERIFIER.md). |
| `HAZYNC_BASE` | `$HOME/hazync-build` | Core/secp source root, exported to the workers. |
| `SKIP_GPU_SMOKE` | `(empty)` | Non-empty skips the pre-flight `prove-block` on a box with a GPU (#261). |
| `HAZYNC_HOME` | `$HOME/.hazync` | Where the handle check looks for `handle`. |
| `HAZYNC_ENGINE_GPUS` | `1` | How many GPUs one engine prove spans (intra-block). Default 1: data-parallel, one worker pinned per card, each proving a different block. Set `>1` to split a single block's segments across that many cards instead; the launcher then leaves worker placement alone and does not spread. |
| `CUDA_VISIBLE_DEVICES` | `(empty)` | Honoured if the operator sets it: the launcher then leaves worker-to-GPU placement as given and does not spread. Left unset on a multi-GPU box under the data-parallel default so the launcher can pin each worker to its own card. |
| `HAZYNC_GPU_LOCK` | `/tmp/hazync-gpu-$CUDA_VISIBLE_DEVICES.lock` | Honoured if the operator sets it: the GPU lock path used while proving. Left unset under the data-parallel default so the launcher can give each pinned card its own (`/tmp/hazync-gpu-<device>.lock`), which stops the cards serialising on one lock. |
| `NOTIFY_FAIL_STREAK` | `5` | Failures in a row before a worker loop pushes an alert (`hazync notify`); exit 75, nothing to claim right now, does not count. |

### Set for the workers

| variable | value | meaning |
|---|---|---|
| `CUDA_DEVICE_ORDER` | `PCI_BUS_ID` | Set to `PCI_BUS_ID` for each spread worker so the pinned `CUDA_VISIBLE_DEVICES` index matches `nvidia-smi`'s; CUDA's default fastest-first order would point the engine's per-card memory probe at the wrong card on a mixed-card box. |
| `CUDA_VISIBLE_DEVICES` | `$(( (i - 1) % _ngpu ))` | In the data-parallel default on a multi-GPU box, pins worker `i` to GPU `(i-1) % _ngpu`, so each worker proves a different block on its own card. Not set when the operator already set it, or when `HAZYNC_ENGINE_GPUS` opts into intra-block proving. |
| `HAZYNC_ENGINE_GPUS` | `1` | Forced to `1` for each spread worker, so its engine prove stays on the single card it was pinned to. |
| `BUNDLE_DIR` | `$LOG_DIR/bundles_$i` | One bundle directory per worker loop. |

### Modes

| `MODE` | loops |
|---|---|
| `prove` | every loop runs `hazync run` |
| `fold` | every loop runs `hazync fold` |
| `mixed` | with N > 2 loop N advances the spine, the HAZYNC_FOLD_WORKERS loops below it (default 1) fold, and the rest prove. Run it on ONE box: the spine needs one worker fleet-wide |
| `spine` | every loop runs `hazync spine` |
| `auto` | every loop runs `hazync auto`: it folds one pair if the board offers a free one, else proves one block, so the pod's split between proving and folding follows the board's backlog (#890). It never anchors |
