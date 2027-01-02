#!/usr/bin/env python3
"""
Hazync Proof Party — coordinator service (MVP).

Hands out block ranges + witnesses, receives signed proof receipts, VERIFIES them (nobody can cheat —
a bad proof fails verification), records signed attribution in an open ledger, and serves the
data-driven dashboard. Stdlib only for the core; ed25519 signature checking uses `cryptography` if
present (else runs in dev mode, clearly flagged).

Run:  python3 server.py            # serves http://localhost:8899  (dashboard + /api)
Config via env:
  COORD_PORT=8899          COORD_DB=coordinator.db        COORD_WEB=./web
  TIP_HEIGHT=958301        RANGE_SIZE=1000                SEED_RANGES=60
  WITNESS_DIR=./witnesses  (per-range witness files: witness_<lo>-<hi>.json)
  HAZYNC_HOST=../prover/target/release/host              # for receipt verification (verify-range)
  VERIFY_MODE=real|mock    # 'mock' accepts any receipt (dev/testing without a GPU-proved receipt)
The full submit→verify→credit loop is real; VERIFY_MODE=mock only stubs the STARK check so the rest
can be tested without a GPU.
"""
import os, sys, json, sqlite3, hashlib, subprocess, base64, time, threading, tarfile, io, re, unicodedata, secrets, bisect, math
import collections
import shutil
from fractions import Fraction
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import urllib.request
import urllib.error
from urllib.parse import urlparse, parse_qs

PORT       = int(os.environ.get("COORD_PORT", "8899"))
BIND       = os.environ.get("COORD_BIND", "0.0.0.0")   # set to 127.0.0.1 when behind a reverse proxy
DB         = os.environ.get("COORD_DB", "coordinator.db")
WEB        = os.environ.get("COORD_WEB", os.path.join(os.path.dirname(__file__), "web"))
TIP_FLOOR  = int(os.environ.get("TIP_HEIGHT", "958301"))  # a FLOOR now, not the answer — see chain_tip()
TIP_TTL    = float(os.environ.get("TIP_CACHE_TTL", "300"))
# Where the node's REAL height is published. The coordinator runs as `hazync` and bitcoind's datadir is
# root-only (mode 700, cookie 600), so it cannot ask the node itself; a small root-side timer writes the
# height here instead (see deploy/hazync-node-tip.*). Absent or stale -> we fall back to the floor,
# which is exactly the behaviour that existed before this file was consulted at all.
TIP_FILE     = os.environ.get("TIP_FILE", "/var/lib/hazync/node_tip")
TIP_FILE_AGE = float(os.environ.get("TIP_FILE_MAX_AGE", "3600"))   # older than this = not to be trusted
RANGE_SIZE = int(os.environ.get("RANGE_SIZE", "1000"))
SEED       = int(os.environ.get("SEED_RANGES", "60"))
WITNESS    = os.environ.get("WITNESS_DIR", os.path.join(os.path.dirname(__file__), "witnesses"))
BRIDGE_DIR = os.environ.get("HAZYNC_BRIDGE_OUT", "")   # archive-node bundle dir (co-located); serves bundle_<n>.json
# A libzync coordinator (ROADMAP H-B e; prover/host/src/lz_coord.rs): HAZYNC_HOST is a libzync host, the bundles are
# prep's leaf_<n>.bin, GENESIS_TIP is `host libzync-genesis-tip`, and verify-any is told the claimed start height.
LIBZYNC = os.environ.get("HAZYNC_LIBZYNC") == "1"


def _bridge_files(blk):
    """The bridge's file for block `blk` (a libzync coordinator: prep's leaf bundle), as a list (empty: no bridge). With
    a tip run (REORG.md §19, D1), blocks from HAZYNC_LZ_TIP_FROM on are that run's bundles."""
    d = _bridge_dir_for(blk)
    if d and LIBZYNC and reorg_fence(blk, state=False) is not None:
        return []                       # its run stopped for a reorg below it: the bundle is the orphaned branch's
    return [os.path.join(d, f"leaf_{blk}.bin" if LIBZYNC else f"bundle_{blk}.json")] if d else []

# ── How high does this coordinator go? ────────────────────────────────────────────────────────────
#
# This used to be one constant, `TIP_HEIGHT`, hardcoded to a chain height. That is a value which goes
# stale at ~144 blocks a day by construction, and it was answering three questions that do not have
# the same answer:
#
#   1. Which range ids are ACCEPTABLE on submission?  Should be generous. Rejecting a valid proof of a
#      real block because our constant lagged the chain is the worst failure of the three.
#   2. Which blocks may we HAND OUT?                  The honest ceiling is what the bridge can serve.
#                                                     Offering work we cannot supply a bundle for just
#                                                     burns a contributor's time.
#   3. What is the progress DENOMINATOR?              Public, so it should not silently overstate.
#
# So: scan for the highest block we can actually serve, cache it, and derive both answers from that.
#
# `chain_tip()` is floored at TIP_HEIGHT and used for (1) and (3). The floor matters — without it a
# bridge that is still backfilling would shrink the valid-id window under submissions that are already
# in flight, and an unmounted bridge directory would take the board to zero.
#
# `provable_tip()` is NOT floored and is used for (2). If we cannot serve a single bundle it returns 0
# and `pick` honestly reports that it has nothing, rather than handing out a height that will fail.
_tip_cache = {"t": 0.0, "v": None}
_tip_lock  = threading.Lock()

def _servable_high(force=False):
    """Highest block with a bundle (or legacy witness) on local disk, or None. Cached for TIP_TTL.

    One `scandir` per directory rather than a stat per height: the bundle set is ~220,000 files and a
    per-height probe would be O(chain). Not a `max()` over a listing comprehension either — the point
    is to touch each name once and keep no list.
    """
    now = time.time()
    with _tip_lock:
        if not force and _tip_cache["v"] is not None and now - _tip_cache["t"] < TIP_TTL:
            return _tip_cache["v"]
    hi = board = None
    board_unread = False
    # (directory, prefix, extension, the heights it serves, is it the board pass's): with a tip run (D1) its bundles
    # count from TIP_FROM only (its sample bundles below X are not served), and the board pass's below TIP_FROM only
    lz = ("leaf_" if LIBZYNC else "bundle_", ".bin" if LIBZYNC else ".json")
    dirs = [(BRIDGE_DIR, *lz, (0, TIP_FROM or None), True), (WITNESS, "block_", ".json", (0, None), False)]
    if TIP_FROM:
        dirs.append((TIP_BRIDGE_DIR, *lz, (TIP_FROM, None), False))
    for d, pre, ext, (lo_ok, hi_ex), is_board in dirs:
        if not d:
            continue
        try:
            with os.scandir(d) as it:
                for e in it:
                    n = e.name
                    if n.startswith(pre) and n.endswith(ext):
                        core = n[len(pre):-len(ext)]
                        if core.isdigit():
                            v = int(core)
                            if v < lo_ok or (hi_ex is not None and v >= hi_ex):
                                continue
                            if hi is None or v > hi:
                                hi = v
                            if is_board and (board is None or v > board):
                                board = v
        except OSError:
            # missing or unreadable directory is "nothing here", not a crash; but the board pass's highest bundle is
            # kept from the last scan: None would make the gap jump skip every block below TIP_FROM (review, LOW 11)
            board_unread = board_unread or is_board
            continue
    with _tip_lock:
        if board_unread and TIP_FROM:
            board = _tip_cache.get("board")
        _tip_cache.update(t=now, v=hi, board=board)
    return hi


def _board_servable_high():
    """The board pass's highest bundle (cached with _servable_high), or None: above it and below TIP_FROM nothing is
    served (the gap between the backfill and the tip run, REORG.md §19), and the allocation scans jump it."""
    _servable_high()
    with _tip_lock:
        return _tip_cache.get("board")


def _skip_gap(h, board=False):
    """`h`, or TIP_FROM when h lies in the gap no run serves (above the board pass's highest bundle, below TIP_FROM): a
    scan from 1 to the tip run's bundles would otherwise test ~970,000 heights for a file under the claim lock. A scan
    passes `board` (_board_servable_high(), read once per scan)."""
    if TIP_FROM and h < TIP_FROM:
        b = _board_servable_high() if board is False else board
        if b is None or h > b:
            return TIP_FROM
    return h

def node_tip():
    """The archive node's real height, or None if we cannot currently trust an answer.

    Published to a file by a root-side timer because bitcoind's datadir is not readable by the user this
    process runs as. Staleness is the whole point of the check: if the writer dies, the last number it
    left behind would otherwise freeze the denominator at a value that looks live and is not — which is
    the failure this function exists to end, just with a different constant."""
    try:
        st = os.stat(TIP_FILE)
        if time.time() - st.st_mtime > TIP_FILE_AGE:
            return None                       # writer has stopped; prefer an honest fallback to a fossil
        with open(TIP_FILE) as f:
            v = int(f.read().strip())
        return v if v > 0 else None
    except (OSError, ValueError):
        return None                           # missing, unreadable or garbage — same as never configured

def chain_tip():
    """Exclusive upper bound for range-id validation and the progress denominator. Never below TIP_HEIGHT.

    Takes the highest of three answers, because each one is a lower bound on the truth and none of them
    is reliably the truth on its own: the node's height when a fresh one is published, whatever the
    bridge can serve, and the compiled-in floor. A hardcoded floor used alone goes stale the day it is
    written — the board reported a chain height of 958,301 while the node sat at 962,795 — and it
    silently overstates progress, which point (3) above says it must not do."""
    h = _servable_high()
    n = node_tip()
    return max(TIP_FLOOR, 0 if h is None else h + 1, 0 if n is None else n + 1)

def provable_tip():
    """Exclusive upper bound for ALLOCATION. Zero when we cannot serve anything at all."""
    h = _servable_high()
    return 0 if h is None else h + 1
# Bulk bundle sync (#69). Seeding a new coordinator from a peer means ~220,000 bundles; one request
# each is not a sync, it is a denial of service you perform on yourself. The cap is per REQUEST, not
# per operator — a client walks it in chunks — and defaults to one RANGE_SIZE so a chunk is the same
# unit everything else here is measured in.
BULK_MAX   = int(os.environ.get("BULK_MAX", str(RANGE_SIZE)))
HOST_BIN   = os.environ.get("HAZYNC_HOST", "")
VERIFY     = os.environ.get("VERIFY_MODE", "mock" if not HOST_BIN else "real")
STATE_DIR  = os.environ.get("COORD_STATE", os.path.join(os.path.dirname(__file__), "state"))
PROOFS_DIR = os.environ.get("COORD_PROOFS", os.path.join(os.path.dirname(__file__), "proofs"))  # kept, downloadable
SPINE_DIR  = os.environ.get("COORD_SPINE", os.path.join(os.path.dirname(__file__), "spine"))    # the genesis-anchored head
GENESIS_TIP = os.environ.get("GENESIS_TIP", "6fe28c0ab6f1b372c1a6a246ae63f74f931e8365e15a089c68d6190000000000")


def is_genesis_anchored(in_tip, lo):
    """Does this range descend from the real genesis, rather than merely being a valid transition?

    ONE definition, used by both the frontier rule (which decides what may advance the chain) and the
    `anchored` label reported to clients (#59). They were written out separately, and two copies of a
    security-relevant predicate drift — the dangerous direction being a label that says "anchored"
    for something the frontier would refuse.

    Sound because `verify-any` pins the full genesis in-boundary (`assert_genesis_in_boundary`)
    whenever `in_tip` is the genesis tip, so a range cannot fabricate its way into this by asserting a
    genesis in-tip with an invented UTXO set or difficulty. `lo == 1` is required as well: block 0 is
    unprovable, so a genesis-descended range starts at 1.
    """
    try:
        return in_tip == GENESIS_TIP and int(lo) == 1
    except (TypeError, ValueError):
        return False

# Block 0 is the most famous block in Bitcoin, so people WILL try to prove it, submit it and sponsor it.
# It cannot be proved: it is the in-boundary every range proof is pinned to (`is_genesis_anchored`), in
# the same way Bitcoin Core writes it into chainparams rather than validating it. Every entry point says
# so in the same words, and refuses BEFORE doing any work -- no DB row, no signature check, no STARK
# verification -- so the curious cost the board nothing.
GENESIS_MESSAGE = ("Block 0 is the genesis block. It is the fixed starting point every Hazync proof is anchored "
                   "to -- Bitcoin itself never validates it, it is written into the software -- so there is "
                   "nothing to prove and no proof of it can exist. Proving starts at block 1.")

def genesis_refusal(lo, hi, what="Submit"):
    """(400, body) for any range that includes block 0, else None. `what` names the retry."""
    if lo != 0:
        return None
    msg = GENESIS_MESSAGE + (f" {what} blocks 1 to {hi} instead." if hi >= 1 else "")
    return 400, {"error": msg, "genesis": True}

# A claim expires this long after it is TAKEN — not after a heartbeat stops, because there are no
# heartbeats. A worker that dies mid-block leaves nothing to reap; the block simply reopens on its own.
CLAIM_TTL  = int(os.environ.get("CLAIM_TTL", "3600"))    # 1 hour, then anyone may take it
CLAIM_MAX  = int(os.environ.get("CLAIM_MAX", "86400"))   # hard cap: release a claim after this long regardless
# #296: a claim that has NEVER heartbeat is released after this, not after CLAIM_TTL.
#
# Liveness is COALESCE(last_beat, claimed_at), which is right and deliberate — workers predating the
# beat send none, and falling back to claimed_at keeps them working (#251). But it gives a claim that
# has never beaten the full hour, identical to one being actively proved. Measured on the live board
# 2026-09-13: 237 blocks held by two contributors who were not proving them, while the most productive
# prover on the board held TWO claims, because a healthy claim turns over in seconds.
#
# 600s is not a guess. Measured over 55,920 successful ranges, claim -> VERIFIED is p50 27s, p90 101s,
# p99 319s — so this is nearly double the p99 of a whole completed prove, and the grace only has to
# cover claim -> FIRST beat, which is shorter still: the beat is progress-gated and segment 1 lands in
# about 4s even on a 1,012-segment block. The headroom is for a slow witness fetch on a poor link.
#
# ⚠ Releasing a claim CANCELS NOTHING. Submission is free-running, so a worker that finishes after its
# claim lapsed still submits successfully; the cost of being wrong here is duplicate work, not lost
# work. That is what makes a short grace safe.
CLAIM_GRACE = int(os.environ.get("CLAIM_GRACE", "600"))  # never-beaten claims: released after this
# Live claims one key may hold at once (0: no limit). A worker proves one block at a time, so an honest key
# holds about one per GPU; measured 2026-09-14, no proving key held more than 1. `ghost:dda215` held 26 to 61
# blocks it never proved, re-claiming in bursts as CLAIM_GRACE released them: another contributor's worker on
# the same IP proved 9,116 of its 9,133 claimed blocks, and the frontier waited over an hour behind one.
CLAIM_OPEN_MAX = int(os.environ.get("CLAIM_OPEN_MAX", "4"))
# Live claims all NEW keys (no verified block yet) from one IP may hold together (0: no limit). Keys are free, so
# CLAIM_OPEN_MAX alone let one IP take a block per fresh key: the Fable review (11-12) took blocks 2..21 with 20
# made-up keys, and at the POST rate limit one IP could hold ~1,200 of the lowest open blocks. A key with a verified
# block has spent real work and is limited by CLAIM_OPEN_MAX only; RATE_EXEMPT addresses (our own boxes) are exempt.
CLAIM_NEW_IP_MAX = int(os.environ.get("CLAIM_NEW_IP_MAX", "8"))
# Seconds before a key may re-take a block its OWN claim let lapse without a single beat (0: straight away). The
# grace (#296) frees such a block early so OTHER workers can take it; the same key must not simply take it back,
# or one unworked block consumes that key and nobody else is offered it (the 39,318 rule). Measured 2026-09-14:
# `ghost:dda215` re-claimed frontier block 67,532 every time it lapsed, for over three hours.
CLAIM_RETAKE_WAIT = int(os.environ.get("CLAIM_RETAKE_WAIT", "3600"))
# #310: refuse claims that are not signed by their key. Off by default, because workers up to v0.21.4 sign none;
# until it is on, an unsigned claim still works but cannot use up a signed claim's cap or re-take wait.
CLAIM_REQUIRE_SIG = os.environ.get("CLAIM_REQUIRE_SIG", "0") == "1"
# test_claim_signed.py --control sets this to show its checks can fail: every claim is then unsigned, as before
# #310. Never set it otherwise.
_CONTROL_CLAIMS_UNSIGNED = False
# #333: folding stays unallocated underneath (submit accepts a valid fold from anyone), but a folder may reserve the
# pair it is about to fold for FOLD_CLAIM_TTL seconds, so the other folders are not offered it. Measured before this
# (2026-09-15): three folders drawing at random from the same 8 candidates threw away 1,809 valid folds in 14 h,
# 10-25% of each folder's work, at ~14 s of GPU a fold (p50 on an A40).
FOLDABLE_DEFAULT = 32                                          # candidates offered when ?limit= is absent (was 8)
FOLD_CLAIM_TTL = int(os.environ.get("FOLD_CLAIM_TTL", "60"))   # ~4x a measured fold, covering fetches and submit
FOLD_CLAIM_CAP = int(os.environ.get("FOLD_CLAIM_CAP", "2"))    # live fold claims one key may hold at once
# Set only by test_fold_claims.py --control: fold claims are granted but ignored, as before #333.
_CONTROL_FOLD_CLAIMS_IGNORED = False
# The anchor lease (30.12.2026): one key at a time holds the right to extend the spine, renewing it as it works. Advisory,
# like every claim: submit_spine still accepts any spine that advances, so a lease can waste nothing but a second
# anchor's time, and it frees by itself SPINE_LEASE_TTL seconds after the holder's last renewal. Ten minutes covers a
# spine step waiting on a card shared with proving, and a SPINE_MIN_WIDTH wait renews on every pass.
SPINE_LEASE_TTL = int(os.environ.get("SPINE_LEASE_TTL", "600"))
_spine_lease = {}                  # {"pubkey", "handle", "until", "since"}: the live lease, or {} for none
_spine_lease_lock = threading.Lock()
_CONTROL_SPINE_LEASE_IGNORED = False   # the test's control: every ask is granted, as before the lease
# Set only by test_blocker_message.py --control: restores the latching `_continuous` test (#360), which
# compared this claim's age to the whole stall and so could never be true again after one hand-over.
_CONTROL_BLOCKER_CONTINUOUS = False
# A claim is LIVE (it holds its block) while it beats within CLAIM_TTL, or has never beaten and is inside
# CLAIM_GRACE, and is younger than CLAIM_MAX. One definition, for the blocks that are held and for the cap.
LIVE_CLAIM_SQL = ("status='claimed' AND COALESCE(last_beat, claimed_at) > ? AND claimed_at > ?"
                  " AND (last_beat IS NOT NULL OR claimed_at > ?)")


def _live_claim_args(now):
    return (now - CLAIM_TTL, now - CLAIM_MAX, now - CLAIM_GRACE)
# How far a signed beat's timestamp may sit from ours. It bounds REPLAY of a captured beat, so it
# wants to be small; it also has to absorb ordinary clock drift on a contributor's box plus request
# latency, so it cannot be tiny. Two minutes is comfortably above NTP-corrected drift and well under
# CLAIM_TTL, so a replayed beat can extend an abandoned claim by at most this much.
BEAT_SKEW  = int(os.environ.get("BEAT_SKEW", "120"))
MAX_ATTEMPTS = int(os.environ.get("MAX_ATTEMPTS", "3"))  # park a range as 'failed' after this many BLOCK-implicating failures
MAX_ENV_FAILURES = int(os.environ.get("MAX_ENV_FAILURES", "12"))  # separate, looser cap for environmental (capacity) failures

# Failure signatures that say something about the BOX, not the block. An out-of-memory on an
# oversubscribed GPU is not evidence that a block is unprovable — on 2026-07-28 block 29664 failed
# repeatedly this way and then proved perfectly once worker count dropped from 4 to 2. Counting those
# toward MAX_ATTEMPTS would park good blocks during any capacity incident, which is precisely backwards:
# the whole point of parking is to stop burning GPU on blocks that CANNOT be proved.
#
# These still count, against a looser cap, so a permanently mis-sized box cannot loop forever in silence.
_ENV_ERR = ("out of memory", "oom", "cudaerror", "cuda error", "hash_rows",
            "illegal memory access", "allocation failed", "no cuda-capable device",
            # A deliberate shutdown says nothing about the block either. Workers are restarted routinely
            # (config changes, redeploys) and each restart releases whatever was in flight, so counting
            # those would park good blocks purely for being unlucky enough to be mid-prove at the time.
            "received signal", "keyboardinterrupt", "systemexit")

def record_submission_failure(c, rid, note):
    """Count one failed submission against `rid`, and park it if the BLOCK is the suspect.

    ⛔ A NAMED FUNCTION ON PURPOSE (hazync#460). Inline in the submit handler, the only way to test
    this was to re-implement it in the test -- which proves the test right, not the code. That is the
    shape that let the whole subsystem sit inert through 123,331 proven blocks.

    ⚠ ONLY BLOCK-IMPLICATING FAILURES PARK. An environmental failure raises `env_failures` and NEVER
    parks: an OOM on an oversubscribed GPU says nothing about the block -- 29664 failed that way
    repeatedly on 2026-07-28 and then proved perfectly once workers dropped from 4 to 2. Parking on
    capacity would take good blocks off the board during exactly the incident when the board can
    least spare them.

    Returns "parked", "env" or "counted", so a caller (and a test) can see which branch ran.
    """
    err = (note or "")[:500]
    now = time.time()
    if is_env_failure(err):
        c.execute("UPDATE ranges SET env_failures=COALESCE(env_failures,0)+1, "
                  "last_error=?, last_failed_at=? WHERE id=?", (err, now, rid))
        # ⚠ SATURATION IS AN OPERATOR SIGNAL, NOT A PARK. Past MAX_ENV_FAILURES the block is not the
        # suspect -- the fleet is. Say so, so a capacity incident is visible in the journal instead
        # of being inferred from a frontier that quietly stopped.
        env = c.execute("SELECT env_failures FROM ranges WHERE id=?", (rid,)).fetchone()
        if env and (env["env_failures"] or 0) >= MAX_ENV_FAILURES:
            print(f"[board] range {rid}: {env['env_failures']} ENVIRONMENTAL failures "
                  f"(MAX_ENV_FAILURES={MAX_ENV_FAILURES}) -- this is the FLEET, not the block; it is "
                  f"NOT parked. Last: {err[:120]}", flush=True)
        return "env"

    c.execute("UPDATE ranges SET attempts=COALESCE(attempts,0)+1, "
              "last_error=?, last_failed_at=? WHERE id=?", (err, now, rid))
    att = c.execute("SELECT attempts FROM ranges WHERE id=?", (rid,)).fetchone()
    if att and (att["attempts"] or 0) >= MAX_ATTEMPTS:
        # ⛔ AND ONLY FROM A NON-TERMINAL STATUS. A range that has since verified must not be dragged
        # back to 'failed' by a late submission from a slow worker: the proof is on disk and the
        # frontier may already have moved past it.
        cur = c.execute("UPDATE ranges SET status='failed' WHERE id=? AND status!='verified'", (rid,))
        if cur.rowcount:
            print(f"[board] range {rid} PARKED after {att['attempts']} block-implicating failures "
                  f"(MAX_ATTEMPTS={MAX_ATTEMPTS}). It keeps its interval and will not be offered "
                  f"again. Recover with: hazync-unpark.py --unpark {rid} --reason '<why>'. "
                  f"Last: {err[:120]}", flush=True)
            return "parked"
    return "counted"


def is_env_failure(err):
    e = (err or "").lower()
    return any(s in e for s in _ENV_ERR)
# Width of a claim-next assignment, in blocks. 1 = per-block (the default and the safe operating point).
#
# This replaces the earlier boolean SERVE_WIDE, which implicitly meant RANGE_SIZE (1000). That was tried
# in production on 2026-07-28 and STALLED THE BOARD: a 1000-block range is a ~67-minute commitment, a
# hard failure anywhere in it discards the whole range, and with OOMs occurring regularly not one range
# ever completed — throughput went from 2,220 blocks/hr to 1 block in 40 minutes while the GPUs stayed
# busy. The frontier cannot advance until a range COMPLETES, so a width you cannot reliably finish is
# worse than no widening at all.
#
# The fold-distribution argument for widening still holds (#28) — it is the reliability that has to be
# earned. Failure probability scales with duration, so the width must be short enough to survive the
# board's actual failure rate. Raise it deliberately and watch a range COMPLETE before trusting it.
try:
    CLAIM_WIDTH = max(1, int(os.environ.get("CLAIM_WIDTH", "1")))
except ValueError:
    CLAIM_WIDTH = 1
MAX_BODY   = int(os.environ.get("MAX_BODY", str(8 << 20)))   # reject POST bodies larger than this (8 MiB)
MAX_HANDLE = int(os.environ.get("MAX_HANDLE", "48"))         # cap contributor handle length
RATE_MAX   = int(os.environ.get("RATE_MAX", "120"))          # max writes (POST) per IP per window
RATE_MAX_GET = int(os.environ.get("RATE_MAX_GET", "600"))    # max reads (GET /api/*) per IP per window
RATE_WINDOW= int(os.environ.get("RATE_WINDOW", "60"))        # rate-limit window (seconds)
RATE_MAP_MAX = int(os.environ.get("RATE_MAP_MAX", "50000"))  # bound the rate map (evict stale keys past this)
STATE_TTL  = float(os.environ.get("STATE_CACHE_TTL", "1.5")) # coalesce /api/state recomputes under load
# Only honour X-Forwarded-For when the direct peer is a known proxy — otherwise any client could spoof
# it to bypass the per-IP rate limit and grow the rate map without bound.
TRUSTED_PROXIES = set(x.strip() for x in os.environ.get("TRUSTED_PROXIES", "127.0.0.1,::1").split(",") if x.strip())
# Reserved / impersonation handles that may not be registered on the public board (normalised: letters
# and digits only, lowercased). A takedown list of pubkeys lives in MOD_BLOCK_FILE (see blocked_pubkeys).
HANDLE_DENY = set(x.strip().lower() for x in os.environ.get("HANDLE_DENY",
    "satoshi,satoshinakamoto,admin,administrator,official,bitcoinghost,bitcoinghostofficial,hazync,"
    "moderator,mod,root,system,team,support,staff").split(",") if x.strip())
MOD_BLOCK_FILE = os.environ.get("MOD_BLOCK_FILE", os.path.join(os.path.dirname(__file__), "mod_block.txt"))

try:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    HAVE_ED = True
except Exception:
    HAVE_ED = False

_lock = threading.Lock()
_rate = {}          # (kind, ip) -> [timestamps] sliding window, guarded by _rate_lock
_rate_lock = threading.Lock()
# vranges is served separately (#35): it is ~99.9% of the old /api/state payload and changes only when a
# range is verified, so a 10s cache + ETag turns a re-poll into a 304 instead of re-shipping the index.
# 120 s, not 10. A rebuild of the full index takes ~25 s at 69k rows (5.8 MB), so a 10 s cache under
# ordinary board traffic was rebuilding back to back; see vranges_cached. Also the TTL of /api/spine/segments.
VRANGES_TTL = float(os.environ.get("VRANGES_CACHE_TTL", "120"))
# ⛔ /api/blockstatus DOES NOT BELONG ON THAT TTL. 120 s is sized for the ~25 s vranges rebuild above,
# and blockstatus is a different shape entirely: measured on the live DB 2026-09-30, 230,126 rows,
# SELECT id,lo,hi 239 ms + paint 78 ms + runs 6 ms = **338 ms**, 74x cheaper. Sharing the number meant
# the map's freshness was governed by the cost of an index it does not use.
#
# 📏 WHAT THE 120 COST: the map serves `blockstatus` up to TTL + the client's poll old, so at 120 s TTL
# and a 60 s poll a block could read OPEN for ~180 s after it was proved — while clicking that same
# square called /api/block/<n>, which queries vranges live and said "proved". Two views of one block
# disagreeing on screen, reproduced on 134,097 and 134,098.
#
# ⚠ THE POLL IS THE FLOOR, not this. 30 s here with the 30 s poll in board.js gives a ~60 s worst case;
# lowering this alone could never beat the poll interval, so the two move together or not at all.
BLOCKSTATUS_TTL = float(os.environ.get("BLOCKSTATUS_CACHE_TTL", "30"))
_state_lock = threading.Lock()
# Bound concurrent STARK verifications. submit() runs verify-any OUTSIDE _lock (so it can't stall
# claims/heartbeats), but without a cap a burst of submits would spawn unlimited concurrent `host
# verify-any` subprocesses (each up to 120s + a multi-MiB receipt) and exhaust this small box's CPU/RAM.
_verify_sem = threading.Semaphore(int(os.environ.get("VERIFY_CONCURRENCY", str(max(1, (os.cpu_count() or 2))))))

# Hosts exempt from rate limiting (comma-separated IPs). A party's OWN provers legitimately issue far
# more claim/heartbeat/submit traffic from a single IP than any limit sensible for the public, and the
# tempting fix — raising RATE_MAX to a huge number — disables the limiter for everyone, on a public
# write endpoint. Exempt the known prover instead and keep real limits for the rest.
RATE_EXEMPT = {x.strip() for x in os.environ.get("RATE_EXEMPT", "").split(",") if x.strip()}

def rate_ok(ip, kind="w", limit=RATE_MAX):
    """Sliding-window per-IP limiter (kind 'w'=writes/POST, 'r'=reads/GET). True if within budget.
    The map is bounded: once it grows past RATE_MAP_MAX we evict keys whose window has fully aged out,
    so a spoofed/rotating source key can't grow it without limit."""
    if ip in RATE_EXEMPT:
        return True
    now = time.time()
    with _rate_lock:
        if len(_rate) > RATE_MAP_MAX:
            for k in [k for k, v in _rate.items() if not v or now - v[-1] >= RATE_WINDOW]:
                _rate.pop(k, None)
        key = (kind, ip)
        q = [t for t in _rate.get(key, ()) if now - t < RATE_WINDOW]
        if len(q) >= limit:
            _rate[key] = q
            return False
        q.append(now); _rate[key] = q
        return True

def note_client_version(c, pk, body):
    """Record the release a contributor's worker is running (#293). Advisory: nothing is refused for it.

    Written on claim AND on submit, because the two answer different questions. A worker that claims
    and never submits is the failure this exists to diagnose — block 39,413 pinned the frontier for
    five hours with claims, heartbeats, zero submissions and no error — so recording only on submit
    would be silent for exactly the case that needs it.

    Never overwrites a known version with an unknown one: a contributor running several boxes may
    have one on an old CLI that sends no User-Agent at all, and letting that erase what the others
    reported would make the field flicker between a version and nothing."""
    v = (body or {}).get("_client_version")
    if not v:
        return
    try:
        c.execute("UPDATE contributors SET last_version=?, last_version_at=? WHERE pubkey=?",
                  (str(v)[:32], time.time(), pk))
    except Exception:
        pass          # a column that is not there yet must never cost someone their proof

def blocked_pubkeys():
    """Takedown list: pubkeys (hex, lowercased) to hide from the public board. One per line in
    MOD_BLOCK_FILE ('#' comments allowed). Re-read each call so a moderator edit takes effect without a
    restart; the file is tiny. Missing file → empty set (no moderation)."""
    try:
        with open(MOD_BLOCK_FILE) as f:
            return set(l.strip().lower() for l in f if l.strip() and not l.startswith("#"))
    except Exception:
        return set()

def handle_reserved(h):
    """True if a handle normalises (letters+digits, lowercased) to a reserved/impersonation name that
    may not be registered — blocks 'Satoshi Nakamoto', 'bitcoinghost official', 'admin', etc."""
    norm = "".join(ch for ch in str(h or "").lower() if ch.isalnum())
    return norm in HANDLE_DENY

# Handles beginning "SPONSOR" belong to the sponsor proving bot's registered keys (`sponsor_keys`): the
# bot submits a sponsorship's blocks as "SPONSOR: <name>". Checked on a folded form so the obvious fakes
# are caught too: NFKC (fullwidth letters), lowercase, letters and digits only, and the digits that pass
# for the prefix's letters (0 for o, 5 for s). "SPONSOR :", "s.p.o.n.s.o.r" and "Sp0nsor" all fold to
# "sponsor...". NOT caught: look-alike letters from other scripts (a Cyrillic о). Also refused: any
# ordinary handle that happens to start that way ("Sponsorship fan"), which is the price of the rule.
SPONSOR_HANDLE_PREFIX = "SPONSOR: "
_HANDLE_FOLD = str.maketrans({"0": "o", "5": "s"})

def _handle_fold(h):
    t = unicodedata.normalize("NFKC", str(h or "")).lower()
    return "".join(ch for ch in t if ch.isalnum()).translate(_HANDLE_FOLD)

def sponsor_key_registered(pubkey):
    if not pubkey:
        return False
    try:
        c = db()
        try:
            return c.execute("SELECT 1 FROM sponsor_keys WHERE pubkey=?", (str(pubkey).lower(),)).fetchone() is not None
        finally:
            c.close()
    except sqlite3.OperationalError:          # a database from before the table: nothing is registered
        return False

def handle_cap(pubkey):
    """MAX_HANDLE, except a registered sponsor key's handle, which fits "SPONSOR: " and a whole name."""
    return max(MAX_HANDLE, len(SPONSOR_HANDLE_PREFIX) + SPONSOR_NAME_MAX) if sponsor_key_registered(pubkey) else MAX_HANDLE

def handle_refused(handle, pubkey):
    """handle_reserved, plus the sponsor prefix for any key the sponsor bot has not registered."""
    return handle_reserved(handle) or (_handle_fold(handle).startswith("sponsor") and not sponsor_key_registered(pubkey))

def clean_handle(h, cap=None):
    """A display handle: printable, trimmed, length-capped, and stripped of HTML-significant characters
    (< > & " ') so it is safe to render on the public dashboard. This is the single server-side choke
    point (CLI, API, and any future consumer all pass through it); the dashboard also escapes at every
    render sink, so the two layers are defence-in-depth against stored XSS. `cap` defaults to MAX_HANDLE
    (handle_cap gives a registered sponsor key room for a whole name)."""
    h = "".join(ch for ch in str(h or "anon")
                if ch.isprintable() and ch not in "<>&\"'").strip()
    return (h[:(cap or MAX_HANDLE)] or "anon")

def is_hex(s, nbytes):
    """True if s is exactly nbytes of lowercase/upper hex (ed25519 pubkey=32, sig=64)."""
    try:
        return isinstance(s, str) and len(s) == nbytes * 2 and bytes.fromhex(s) is not None
    except Exception:
        return False

DB_BUSY_TIMEOUT = float(os.environ.get("DB_BUSY_TIMEOUT", "15"))

def db():
    c = sqlite3.connect(DB, timeout=DB_BUSY_TIMEOUT)
    c.row_factory = sqlite3.Row
    return c

def raise_open_file_limit(want=65536):
    """Lift the soft open-file limit towards the hard one, and say what it ended up as.

    systemd hands a service a SOFT limit of 1024 however high the hard limit is (524288 on the box), and
    Python never raises it. Every in-flight request holds a socket, and every one touching the database
    holds the DB, its -wal and often a temp file: on 2026-09-13 a stampede of /api/vranges rebuilds took
    the process to exactly 1024 descriptors, after which `sqlite3.connect` failed with "unable to open
    database file" and every claim and submit timed out. Raising the soft limit is always permitted."""
    try:
        import resource
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        target = want if hard == resource.RLIM_INFINITY else min(want, hard)
        if soft < target:
            resource.setrlimit(resource.RLIMIT_NOFILE, (target, hard))
        return resource.getrlimit(resource.RLIMIT_NOFILE)[0]
    except Exception as e:                    # not fatal: the service still runs at its old limit
        print(f"[hazync-coordinator] WARNING: could not raise the open-file limit: {e}", flush=True)
        return None

def init_db():
    c = db()
    # #265: WAL, so readers never block writers. In the default rollback journal every /api/state,
    # /api/meta and frontier read holds a SHARED lock that stops claim/submit/beat from writing; under a
    # 10-card fleet the reads overlapped continuously, writers starved while holding _lock, and the board
    # API jammed (148 threads, 504s). journal_mode=WAL is persistent in the file; setting it here means a
    # fresh DB -- or one restored from a pre-WAL backup -- cannot bring the rollback journal back.
    mode = c.execute("PRAGMA journal_mode=WAL").fetchone()[0]
    if str(mode).lower() != "wal":
        print(f"[hazync-coordinator] WARNING: journal_mode={mode}, not WAL -- reads will block writes (#265)", flush=True)
    c.executescript("""
      CREATE TABLE IF NOT EXISTS ranges(
        id TEXT PRIMARY KEY, lo INTEGER, hi INTEGER,
        status TEXT DEFAULT 'open',            -- open | claimed | verified
        assignee TEXT, handle TEXT,
        receipt_sha TEXT, claimed_at REAL, verified_at REAL, last_beat REAL);
      CREATE TABLE IF NOT EXISTS contributors(
        pubkey TEXT PRIMARY KEY, handle TEXT, blocks INTEGER DEFAULT 0, first_seen REAL,
        -- #293: the client release last seen from this contributor, and when. Nullable on purpose:
        -- every worker in the field predates this, so "unknown" is the honest answer for them and
        -- must not be confused with "old". Advisory only — nothing is ever refused for its version.
        last_version TEXT, last_version_at REAL);
      CREATE TABLE IF NOT EXISTS submissions(
        id INTEGER PRIMARY KEY AUTOINCREMENT, range_id TEXT, pubkey TEXT, handle TEXT,
        receipt_sha TEXT, sig TEXT, verified INTEGER, note TEXT, ts REAL);
      -- ⚠ ONE WRITER, ON THE REQUEST'S OWN CONNECTION (hazync#463). The only live key is
      -- `frontier_mark` (#281), written inline in the stall reading. There used to be `meta_get` /
      -- `meta_set` helpers here; they were added in 5fee15a for a stored `frontier_hi`, orphaned
      -- the same day by fe22580 when the frontier became a COMPUTED walk, and sat uncalled after.
      -- They are gone rather than re-wired: each opened its OWN connection and committed, which
      -- inside a handler that already holds `c` would commit that handler's other writes early.
      CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
      CREATE TABLE IF NOT EXISTS vranges(
        id TEXT PRIMARY KEY, lo INTEGER, hi INTEGER, in_tip TEXT, out_tip TEXT,
        pubkey TEXT, handle TEXT, ts REAL, out_leaves INTEGER, range_work TEXT);
      -- #113 key rotation. APPEND-ONLY: no row here ever rewrites `vranges` or `submissions`, so the
      -- ledger still says exactly which key signed which proof and the audit trail is unchanged.
      -- Attribution is resolved at READ time by following the edges. `old_pubkey` is the PRIMARY KEY,
      -- which is what makes the graph a forest of simple paths: a key may rotate at most once, so it
      -- can never fork into two heads and leave "which one owns the blocks" ambiguous.
      CREATE TABLE IF NOT EXISTS rotations(
        old_pubkey TEXT PRIMARY KEY, new_pubkey TEXT NOT NULL,
        msg_ts REAL, sig_old TEXT, sig_new TEXT, created REAL);
    """)
    n = c.execute("SELECT COUNT(*) FROM ranges").fetchone()[0]
    if n == 0:
        rows = []
        for i in range(SEED):
            lo = i * RANGE_SIZE
            hi = lo + RANGE_SIZE - 1
            rows.append((f"{lo}-{hi}", lo, hi))
        c.executemany("INSERT INTO ranges(id,lo,hi) VALUES(?,?,?)", rows)
        print(f"[seed] created {SEED} ranges of {RANGE_SIZE} blocks (0..{SEED*RANGE_SIZE-1})")
    try: c.execute("ALTER TABLE ranges ADD COLUMN last_beat REAL")  # migrate older DBs
    except Exception: pass
    for col in ("attempts INTEGER DEFAULT 0", "env_failures INTEGER DEFAULT 0", "last_error TEXT",
                "last_failed_at REAL", "last_assignee TEXT",    # failure tracking
                "claim_nonce TEXT",                              # #268: makes a retried claim idempotent
                "claim_signed INTEGER",                          # #310: the claim was signed by its key
                "claim_ip TEXT"):                                # CLAIM_NEW_IP_MAX: where a new key's claim came from
        try: c.execute(f"ALTER TABLE ranges ADD COLUMN {col}")
        except Exception: pass
    for col in ("out_leaves INTEGER", "range_work TEXT",
                "in_bhash TEXT", "out_bhash TEXT",   # H7/S1: full-boundary continuity digest
                "image TEXT"):                       # handover: the image that proved it (NULL = the board's first)
        try: c.execute(f"ALTER TABLE vranges ADD COLUMN {col}")
        except Exception: pass
    # #293: the live board's contributors table predates these, and CREATE TABLE IF NOT EXISTS does
    # not add a column to a table that already exists — so the running coordinator would keep the old
    # shape and every read of last_version would raise. Migrated the same way as the columns above.
    for col in ("last_version TEXT", "last_version_at REAL"):
        try: c.execute(f"ALTER TABLE contributors ADD COLUMN {col}")
        except Exception: pass
    # Sponsorship (docs/COORDINATOR.md). A sponsorship paid at least its minimum HOLDS its blocks until
    # they are proven: coverage_and_held() keeps them out of every claim (SPONSOR_HOLD_SQL). Its name is
    # published only then too, and nothing can set a paid status until payments are connected. `requested` -> `invoiced` -> `paid` -> `proving` -> `proven`; a payment
    # below the minimum settles as `underpaid`; or `expired` / `cancelled` / `refunded`.
    # min_usd is the minimum in whole dollars and min_sats the sats it came to at the bitcoin price when
    # it was requested (the public rule compares against min_sats), pledged_sats what the sponsor said
    # they would pay, paid_sats what actually settled. The private status link is stored only as its sha256.
    c.executescript("""
      CREATE TABLE IF NOT EXISTS sponsorships(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        lo INTEGER NOT NULL, hi INTEGER NOT NULL,
        name TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'requested',
        created_at REAL NOT NULL,
        min_usd INTEGER, min_sats INTEGER, pledged_sats INTEGER, paid_sats INTEGER,
        invoice_id TEXT, paid_at REAL, proven_at REAL, token_hash TEXT, note TEXT);
      CREATE INDEX IF NOT EXISTS sponsorships_span ON sponsorships(lo, hi);
      -- The sponsor proving bot's keys: one per sponsorship (sponsorship_id NULL for its trial key). A
      -- handle beginning "SPONSOR" is refused for any key that is not here, so nobody else can put a
      -- sponsor's name on the board. The bot inserts a key before any pod uses it.
      CREATE TABLE IF NOT EXISTS sponsor_keys(
        pubkey TEXT PRIMARY KEY, sponsorship_id INTEGER, handle TEXT NOT NULL, created_at REAL NOT NULL);
    """)
    # A table from before the minimum and the link (a preview copy made on 2026-09-13) has neither, and
    # CREATE TABLE IF NOT EXISTS leaves it as it is. Add what is missing before indexing token_hash.
    have = {r[1] for r in c.execute("PRAGMA table_info(sponsorships)")}
    for col, decl in (("min_usd", "INTEGER"), ("min_sats", "INTEGER"), ("pledged_sats", "INTEGER"),
                      ("paid_sats", "INTEGER"), ("token_hash", "TEXT")):
        if col not in have:
            c.execute(f"ALTER TABLE sponsorships ADD COLUMN {col} {decl}")
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS sponsorships_token ON sponsorships(token_hash)")
    # Payments through BTCPay (docs/history/SPONSORSHIP.md, "Payments"). checkout_url is where the sponsor pays;
    # hold_until is how long an UNPAID invoice keeps its blocks from other sponsors and from claims (the invoice's
    # expiry, pushed out while a payment is still confirming); watch_until is how long the poller keeps asking
    # BTCPay about it, so a payment that arrives after expiry is still credited.
    for col, decl in (("checkout_url", "TEXT"), ("invoice_expires_at", "REAL"), ("hold_until", "REAL"),
                      ("watch_until", "REAL"), ("invoice_status", "TEXT")):
        if col not in have:
            c.execute(f"ALTER TABLE sponsorships ADD COLUMN {col} {decl}")
    # One row per payment BTCPay reports against a sponsorship's invoice: the on-chain txid-vout or the Lightning
    # payment hash, in sats. The accounts ledger (a txid per entry) is built from these.
    c.execute("CREATE TABLE IF NOT EXISTS sponsor_payments(sponsorship_id INTEGER NOT NULL, payment_id TEXT NOT NULL,"
              " method TEXT, sats INTEGER NOT NULL, status TEXT NOT NULL, received_at REAL, seen_at REAL NOT NULL,"
              " PRIMARY KEY(sponsorship_id, payment_id))")
    # claim() counts one key's live claims under the global lock (CLAIM_OPEN_MAX): an index, not a table scan.
    c.execute("CREATE INDEX IF NOT EXISTS ranges_assignee_status ON ranges(assignee, status)")
    # replays are refused by receipt sha before any verification (review 11-12, board #6)
    c.execute("CREATE INDEX IF NOT EXISTS submissions_receipt_sha ON submissions(receipt_sha, verified)")
    c.execute("CREATE INDEX IF NOT EXISTS ranges_receipt_sha ON ranges(receipt_sha)")
    # Reorgs (docs/libzync/REORG.md §7, P4): one row per rewind applied, and the rows it moved out of vranges and
    # ranges, kept as a record with their epoch (reorg_rewind).
    c.execute("CREATE TABLE IF NOT EXISTS reorgs(epoch INTEGER PRIMARY KEY, src TEXT NOT NULL, record_sha TEXT UNIQUE,"
              " prep_epoch INTEGER, fork INTEGER NOT NULL, fork_hash TEXT, depth INTEGER, orphaned TEXT, new TEXT,"
              " moved TEXT, state TEXT NOT NULL, at REAL NOT NULL, done_at REAL)")
    _orphan_table(c, "vranges")
    _orphan_table(c, "ranges")
    c.execute("CREATE INDEX IF NOT EXISTS vranges_orphaned_span ON vranges_orphaned(lo, hi)")
    c.execute("CREATE INDEX IF NOT EXISTS vranges_hi ON vranges(hi)")      # the rewind and the backstop select by hi
    c.commit(); c.close()

def canonical_range_id(lo, hi):
    """The one spelling of [lo..hi]: 'N' for a single block, 'lo-hi' (lo < hi) for anything wider."""
    return str(lo) if lo == hi else f"{lo}-{hi}"

def range_id_refusal(rid, lo, hi):
    """(400, body) if `rid` is not the canonical spelling of [lo..hi], else None.

    The ranges row, the stored proof file and the "already proven" check are all keyed by the id
    STRING, and parse_any_range is int()-based, so `5-5`, `05`, `+5` and ` 5` all parse as block 5 while
    each looks like a block nobody has proven. Measured 2026-09-14 on a scratch board: a second key
    submitted block 5 under four spellings and every one was accepted, verified (up to 120 s of CPU
    each) and stored as another proof file. Nothing was overwritten, but the board could be made to
    verify and store the same block without limit. One spelling per range closes that."""
    canon = canonical_range_id(lo, hi)
    if str(rid) == canon:
        return None
    return 400, {"error": f"range id {str(rid)!r} is not in canonical form -- submit it as '{canon}' "
                          f"(one block is 'N', a range is 'lo-hi' with lo < hi; no padding, signs or spaces)",
                 "canonical": canon}

def parse_any_range(rid):
    """Validate a range id for SUBMISSION (not for claiming). Any `n` or `lo-hi` with lo <= hi < chain_tip().

    Claims are restricted to an aligned grid so two claim ids can never partially overlap — that is
    what parse_range enforces, and it is right for allocation. Submissions are a different question:
    **folding produces arbitrary widths by construction** (`[100..199] + [200..299] -> [100..299]`),
    so requiring grid alignment here rejects the output of `hazync fold` outright. It did: a folded
    [1..2] came back "invalid range id" after the fold had already been done.

    Accepting any range costs nothing, because the id is not what is trusted — verify_receipt pins
    the real [lo..hi] out of the receipt and rejects a submission whose id disagrees with it. An
    invented id buys a row that then fails verification.

    Still strict about SHAPE: every part must parse as an int, so this remains safe to use as the
    path sanitiser for /api/proof/<id>.
    """
    try:
        parts = [int(x) for x in str(rid).split("-")]
    except Exception:
        return None
    if len(parts) == 1:
        n = parts[0]
        return (n, n) if 0 <= n < chain_tip() else None
    if len(parts) != 2:
        return None
    lo, hi = parts
    if lo < 0 or hi >= chain_tip() or hi < lo:
        return None
    return (lo, hi)

def parse_range(rid):
    """Validate a claim id. Two accepted forms:
         'n'      → a single block n (any n in [0, chain_tip())) — 'I just want to do one block'.
         'lo-hi'  → a range, must be RANGE_SIZE-aligned and exactly RANGE_SIZE long.
       Aligned ranges and single blocks are the only shapes allowed, so two different claim
       ids can never partially overlap (no double-claim ambiguity). Returns (lo, hi)."""
    try:
        parts = [int(x) for x in str(rid).split("-")]
    except Exception:
        return None
    if len(parts) == 1:                                  # single block
        n = parts[0]
        return (n, n) if 0 <= n < chain_tip() else None
    if len(parts) != 2:
        return None
    lo, hi = parts
    if lo < 0 or hi >= chain_tip() or hi < lo:
        return None
    width = hi - lo + 1
    # Two accepted grids: the legacy RANGE_SIZE one (existing board ids) and the current CLAIM_WIDTH.
    # Both require alignment, so ids on the same grid can never PARTIALLY overlap. Full containment
    # across grids is still possible and is caught by overlapping(), which is interval-based.
    for g in {RANGE_SIZE, CLAIM_WIDTH}:
        if g > 1 and width == g and lo % g == 0:
            return lo, hi
    return None

_SRC_SHA = {"v": None}
def source_sha256():
    """sha256 of the server source this process is ACTUALLY running, exposed via /api/meta.

    Deployment drift is invisible otherwise. On 2026-07-28 the production coordinator was found on a
    stale branch (`fix/r1-hardening-rebaseline`, months of commits behind main) with UNCOMMITTED local
    edits to server.py and backup.sh — changes that existed nowhere in git. Nothing reported it, and a
    naive redeploy would have silently destroyed them.

    Hashing the file rather than shelling out to `git` is deliberate: a deployment need not be a git
    checkout, and `git describe` reports the checkout, not what the running process actually loaded.
    This catches an in-place edit that git status would show as clean if the file were untracked.

    Compare against the repo with scripts/check-deployment.sh."""
    if _SRC_SHA["v"] is None:
        try:
            with open(os.path.abspath(__file__), "rb") as fh:
                _SRC_SHA["v"] = hashlib.sha256(fh.read()).hexdigest()
        except Exception:
            _SRC_SHA["v"] = "unknown"                  # never fail a request over provenance reporting
    return _SRC_SHA["v"]

def overlapping(c, lo, hi, exclude_id):
    """Any live range whose block interval intersects [lo, hi], other than exclude_id.

    The old guard was ID-based: claim-next skipped ids already in ('claimed','verified','failed'). That
    is only sound while every claim is the same shape. It is not — parse_range accepts BOTH a single
    block and a RANGE_SIZE-aligned range, and those overlap: block 29664 sits inside 29000-29999, yet
    the two ids are different strings, so both could be claimed and proved at once. Nothing detected it.

    It has been latent only because claim-next exclusively serves single blocks, so the shapes are never
    mixed in practice. Serving wider ranges (#28) is exactly what would activate it — against the ~34k
    single-block receipts already on the board — so the check has to become interval-based first.

    Note 'failed' counts as live: a parked range still owns its interval, otherwise a wide range could
    be claimed straight over the top of the very block that is failing."""
    return [r["id"] for r in c.execute(
        "SELECT id FROM ranges WHERE status IN ('claimed','verified','failed') "
        "AND id != ? AND lo <= ? AND hi >= ?", (exclude_id, hi, lo))]

# ── peer coordinators (hazync#69) ─────────────────────────────────────────────────────────────────
#
# A second coordinator is a full peer — its own archive node, bridge and board — not a mirror. Two of
# them will hand the same height to different provers, which is WASTEFUL, not incorrect: the duplicate
# proof is perfectly valid, it just bought nothing. At one contributor that is invisible; at scale it
# is the whole problem.
#
# This is the cheap 80% of the fix: ask peers what they have already proven and stop offering those
# heights. No protocol, no consensus, no claim gossip — just an exclusion set. Collisions shrink to the
# in-flight window (someone proving a height a peer has claimed but not yet finished), which is bounded
# by one proof time rather than by the whole board.
#
# FAILS OPEN, deliberately and in both directions:
#   * no peers configured -> no fetch, no behaviour change at all. This is inert until someone opts in.
#   * a peer unreachable  -> its heights are simply not excluded, and local work continues.
# A coordinator that stalled because a PEER was down would be a worse availability story than the one
# this feature exists to improve. The cost of getting it wrong is a duplicate proof; the cost of
# blocking is an idle fleet.
#
# NOT trusted, and it does not need to be: an entry here only ever REMOVES a height from what we offer.
# A malicious peer's worst case is withholding work from our provers — a denial of service against
# ourselves, visible as an idle board — never accepting a proof we should have rejected. Nothing here
# touches verification, the frontier, or what lands on the board.
def bundle_path(blk):
    """The file that serves block `blk`, or None.

    Same precedence as /api/witness/<h>: the archive-node bundle first (in-boundary + real root_prev +
    inclusion proofs, provable with NO replay), then the legacy per-block witness. Kept as one function
    so the single and bulk endpoints cannot drift into serving different files for the same height.
    """
    for f in _bridge_files(blk) \
             + [os.path.join(WITNESS, f"block_{blk}.json")]:
        if os.path.exists(f):
            return f
    return None


def bulk_plan(frm, count):
    """Which heights a bulk request will serve, and which it cannot. Pure — no I/O beyond existence.

    Returns (heights, missing, error). `error` is a string when the request itself is malformed, in
    which case the caller returns 400 rather than an empty archive: "you asked for something invalid"
    and "that range is genuinely empty" are different answers and a syncing client must be able to
    tell them apart. Silently returning nothing for a bad `from` would look like the end of the chain.
    """
    if frm is None or frm < 0:
        return [], [], "from must be a non-negative integer"
    if count is None or count < 1:
        return [], [], "count must be at least 1"
    if count > BULK_MAX:
        return [], [], f"count exceeds BULK_MAX ({BULK_MAX}) — request the range in chunks"
    heights, missing = [], []
    for h in range(frm, frm + count):
        (heights if bundle_path(h) else missing).append(h)
    return heights, missing, None


PEERS = [u.strip().rstrip("/") for u in os.environ.get("PEER_COORDINATORS", "").split(",") if u.strip()]
PEER_TTL = int(os.environ.get("PEER_TTL", "300"))
_peer_cache = {"t": 0.0, "heights": set()}

def peer_proven_heights():
    """Heights peers report as proven. Empty set when no peers, unreachable, or malformed."""
    if not PEERS:
        return set()
    now = time.time()
    with _state_lock:
        if now - _peer_cache["t"] < PEER_TTL:
            return _peer_cache["heights"]
    got = set()
    for base in PEERS:
        try:
            req = urllib.request.Request(f"{base}/api/vranges", headers={"User-Agent": "hazync-coordinator"})
            with urllib.request.urlopen(req, timeout=10) as r:
                # Bound the read: a peer (or something impersonating one) must not be able to make us
                # allocate unbounded memory just by answering.
                doc = json.loads(r.read(64 * 1024 * 1024).decode())
            for v in doc.get("vranges", []):
                lo, hi = int(v["lo"]), int(v["hi"])
                if 0 <= lo <= hi and hi - lo < 1_000_000:
                    got.update(range(lo, hi + 1))
        except Exception:
            continue          # unreachable or junk: contribute nothing, never raise
    with _state_lock:
        _peer_cache.update(t=now, heights=got)
    return got

_peer_busy_cache = {"t": 0.0, "heights": set()}
# A peer's IN-FLIGHT claims are advisory, so they get a much tighter cap than proven heights. A claim
# is one block or a small chunk; anything larger is not a claim we should honour, whether it comes from
# a bug or from a peer trying to reserve the chain.
PEER_BUSY_MAX_WIDTH = int(os.environ.get("PEER_BUSY_MAX_WIDTH", "10000"))
PEER_BUSY_MAX_TOTAL = int(os.environ.get("PEER_BUSY_MAX_TOTAL", "200000"))

def peer_busy_heights():
    """Heights peers say are CLAIMED right now — work in flight, not yet proven (hazync#69).

    `peer_proven_heights` stops us redoing FINISHED work. This stops us starting work someone else is
    doing at this moment, which is the rest of the collision window the issue describes.

    Three things make this safe to act on despite coming from an untrusted peer:

      * **Stale claims are ignored.** `/api/state` already marks a claim stale once its heartbeat
        exceeds CLAIM_TTL. An abandoned claim on a peer must not reserve a block here for an hour.
      * **It is capped**, per entry and in total. A peer cannot reserve the chain by reporting one
        enormous claim, by accident or otherwise.
      * **It is a PREFERENCE, not a veto** — see `pick`. If avoiding peer claims leaves nothing to do,
        we take the work anyway. Duplicate work is waste; an idle prover is also waste, and a peer
        must never be able to choose the second one for us.

    Fails open, like its sibling: an unreachable or malformed peer contributes nothing.
    """
    if not PEERS:
        return set()
    now = time.time()
    with _state_lock:
        if now - _peer_busy_cache["t"] < PEER_TTL:
            return _peer_busy_cache["heights"]
    got = set()
    for base in PEERS:
        try:
            req = urllib.request.Request(f"{base}/api/state?slim=1",
                                         headers={"User-Agent": "hazync-coordinator"})
            with urllib.request.urlopen(req, timeout=10) as r:
                doc = json.loads(r.read(64 * 1024 * 1024).decode())
            for b in doc.get("board", []):
                if b.get("status") != "claimed" or b.get("stale"):
                    continue
                lo, hi = int(b["lo"]), int(b["hi"])
                if 0 <= lo <= hi and hi - lo < PEER_BUSY_MAX_WIDTH:
                    got.update(range(lo, hi + 1))
                if len(got) > PEER_BUSY_MAX_TOTAL:
                    got = set()                 # implausible: treat the whole peer as uninformative
                    break
        except Exception:
            continue
    with _state_lock:
        _peer_busy_cache.update(t=now, heights=got)
    return got

def sync_from_peers(limit=200):
    """Pull proofs peers have that we do not, RE-VERIFY each, and adopt the ones that pass (hazync#69).

    This is what makes multiple coordinators easy rather than hard, and it is worth being explicit
    about why there is no consensus protocol here:

      * A proof is SELF-AUTHENTICATING. It verifies against METHOD_ID no matter who is holding it, so
        there is no canonical store to agree on — every coordinator simply keeps its own copy.
      * The frontier is a PURE FUNCTION of the verified set (`_frontier_chain`). Two coordinators
        holding the same set compute the same frontier by construction. Convergence is arithmetic,
        not agreement.

    So federation reduces to: fetch the peer's index, download what we lack, verify it OURSELVES, and
    store it. The union converges. No leader, no quorum, no clock.

    WE NEVER TRUST THE PEER. Every receipt goes through the same `verify_receipt()` a submission does —
    real STARK verification against our own METHOD_ID — and a range whose receipt does not prove what
    the peer claims is dropped. The worst a hostile peer can do is waste our bandwidth serving junk we
    reject; it cannot put anything on our board.

    That contract covers the RECEIPT. It does not cover the peer's other strings, and audit #3 (F-4)
    found the gap: the range id is peer-controlled and reaches a filesystem path. Every peer-supplied
    id is now shape-validated through `parse_any_range` before it is used for anything at all. If you
    add a new peer-supplied field here, validate it at the point of entry — this docstring's promise
    is about proofs, and it is not self-executing for everything else that arrives in the same JSON.

    Attribution is preserved: the peer reports the handle that earned it, and we record that rather
    than crediting ourselves. Adopting someone's proof is not the same as having proved it.

    `limit` bounds one pass so a fresh coordinator syncing a large peer makes steady progress instead
    of one enormous transaction.
    """
    if not PEERS:
        return {"adopted": 0, "rejected": 0, "peers": 0}
    c = db()
    have = {r["id"] for r in c.execute("SELECT id FROM vranges")}
    c.close()
    adopted = rejected = 0
    for base in PEERS:
        try:
            req = urllib.request.Request(f"{base}/api/vranges", headers={"User-Agent": "hazync-coordinator"})
            with urllib.request.urlopen(req, timeout=15) as r:
                doc = json.loads(r.read(64 * 1024 * 1024).decode())
        except Exception:
            continue                                   # peer down: nothing to do, never fatal
        for v in doc.get("vranges", []):
            if adopted + rejected >= limit:
                break
            rid = str(v.get("id") or f'{v["lo"]}-{v["hi"]}' if v.get("lo") != v.get("hi") else str(v.get("lo")))
            # AUDIT #3 F-4 — VALIDATE THE PEER'S id BEFORE IT IS USED FOR ANYTHING.
            #
            # `rid` is peer-controlled and reaches a URL, a SQL parameter and — the one that matters —
            # open(os.path.join(PROOFS_DIR, f"proof_{rid}.bin"), "wb"). A `/` or `..` in it is an
            # arbitrary file write. Today that is incidentally unreachable on Linux, because the
            # "proof_" prefix becomes the first path component and traversal past it needs a directory
            # literally named proof_* to exist, so resolution fails with ENOENT and the surrounding
            # `except` swallows it. That is luck, not a control: one stray mkdir away, on an input this
            # feature's own contract calls untrusted, in code that is not wired up yet and will be.
            #
            # parse_any_range requires every part to parse as an int, which is exactly the shape gate
            # the submit path already relies on to sanitise /api/proof/<id>. Same function, so the two
            # paths cannot diverge on what an id is allowed to be.
            if parse_any_range(rid) is None:
                rejected += 1
                continue
            # ...and it must be THE spelling of the range the peer says it proves (beta.1 review, 02.12.2026): the id
            # was taken as given, so {id: '500', lo: 1, hi: 2} with a real proof of 1..2 was stored as range '500'
            # (submit for block 500 then answered "already proven", /api/proof/500 served the proof of 1..2). The
            # rule submit applies through range_id_refusal.
            try:
                plo, phi = int(v["lo"]), int(v["hi"])
            except (KeyError, TypeError, ValueError):
                rejected += 1
                continue
            if plo < 1 or phi < plo or rid != canonical_range_id(plo, phi):
                rejected += 1
                continue
            if rid in have:
                continue
            try:
                preq = urllib.request.Request(f"{base}/api/proof/{rid}",
                                              headers={"User-Agent": "hazync-coordinator"})
                with urllib.request.urlopen(preq, timeout=60) as pr:
                    receipt = pr.read(MAX_BODY)
            except Exception:
                continue
            # The claimed range is the peer's word; verify_receipt checks the RECEIPT proves it.
            rng = {"id": rid, "lo": int(v["lo"]), "hi": int(v["hi"])}
            ok, _note, meta = verify_receipt(receipt, rng)
            if not ok or not meta:
                rejected += 1
                continue
            handle = clean_handle(v.get("handle") or "peer")
            with _lock:
                c = db()
                c.execute("INSERT OR REPLACE INTO ranges(id,lo,hi,status) VALUES(?,?,?,'verified')",
                          (rid, rng["lo"], rng["hi"]))
                c.execute("INSERT OR REPLACE INTO vranges(id,lo,hi,in_tip,out_tip,pubkey,handle,ts,"
                          "out_leaves,range_work,in_bhash,out_bhash)"
                          " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                          (rid, int(meta["lo"]), int(meta["hi"]), meta["in_tip"], meta["out_tip"],
                           "", handle, time.time(), meta.get("out_leaves", 0),
                           str(meta.get("range_work", "0")), str(meta.get("in_bhash", "")),
                           str(meta.get("out_bhash", ""))))
                c.commit(); c.close()
                _frontier_invalidate()        # #265: a new verified range can move the frontier
            try:
                os.makedirs(PROOFS_DIR, exist_ok=True)
                with open(os.path.join(PROOFS_DIR, f"proof_{rid}.bin"), "wb") as pf:
                    pf.write(receipt)
            except Exception:
                pass
            have.add(rid)
            adopted += 1
    return {"adopted": adopted, "rejected": rejected, "peers": len(PEERS)}

def coverage_and_held(c, now):
    """The two sets `claim` and `pick` must agree on: blocks already COVERED, and blocks HELD.

    They did not agree, and the disagreement is what made the 30,050 freeze read as self-healing while
    it was not. `pick` asked whether a RANGE ID `str(n)` existed; `claim` asked whether the HEIGHT n was
    covered by any verified range. A wide range covers heights whose ids never existed, so `/api/pick`
    returned block 30,051 all day -- a block `claim()` would never hand out. Anyone debugging from the
    endpoint concluded the board was already recovering.

    One function, so the two answers cannot drift again.
    """
    proven = set()
    for row in c.execute("SELECT lo, hi FROM vranges"):
        proven.update(range(row["lo"], row["hi"] + 1))
    # #296: a claim that has never beaten is held only for CLAIM_GRACE. One that HAS beaten keeps the
    # full CLAIM_TTL, however slow it is — the test is progress, not speed.
    held = {r["lo"] for r in c.execute("SELECT lo FROM ranges WHERE " + LIVE_CLAIM_SQL, _live_claim_args(now))}
    # Sponsor holds (SPONSOR_HOLD_SQL) are held whoever asks. Adding them HERE is what keeps them out of every
    # path that hands out blocks: claim()'s scan, its frontier-blocker re-offer (#284), and pick(). The
    # sponsor bot does not claim; it proves its blocks with `hazync-worker run <n>`.
    for sp in _sponsor_holds(c):
        held.update(range(sp["lo"], sp["hi"] + 1))
    # An unpaid invoice holds its blocks here too, for its payment window, so nobody proves them while the
    # sponsor is paying.
    for sp in _sponsor_pending(c, now):
        held.update(range(sp["lo"], sp["hi"] + 1))
    # A PARKED range (record_submission_failure: MAX_ATTEMPTS block-implicating failures) is held until an operator
    # un-parks it (deploy/hazync-unpark.py). It was in neither set, so claim()'s scan, its #281 re-offer and pick()
    # handed it straight back out, and parking never held (beta.1 review, 02.12.2026).
    for r in c.execute("SELECT lo, hi FROM ranges WHERE status='failed'"):
        held.update(range(r["lo"], r["hi"] + 1))
    return proven, held

def pick(body):
    """Suggest the next open BLOCK after the frontier. Per-block is the DEFAULT proving unit: one block
    per `hazync run` — no fold, low memory, and it matches the board's per-block proofs (so `/api/proof/<n>`
    stays valid). Block 1 pins to genesis. A bigger aligned chunk is opt-in via `hazync run <lo>-<hi>`."""
    fr = frontier_hi()
    c = db()
    proven, held = coverage_and_held(c, time.time())
    c.close()
    peers = peer_proven_heights()          # empty unless PEER_COORDINATORS is set
    busy = peer_busy_heights()             # ditto — heights a peer is proving RIGHT NOW (#69)

    # TWO PASSES, and the second one is the point.
    #
    # Pass 1 avoids both finished peer work and peer work in flight. Pass 2 drops the in-flight part.
    # Without that fallback, a peer could idle every other coordinator by claiming a wide span — and so
    # could a peer that simply died holding claims, until its TTL expired. Duplicate work is waste; an
    # idle prover is also waste, and a peer must not get to choose which one we suffer.
    #
    # Proven heights are NOT relaxed in pass 2: redoing finished work buys nothing at any time, and
    # unlike a claim it cannot be a transient state we are racing.
    # The ceiling is what the BRIDGE can serve, not a hardcoded chain height. `witness_available` is
    # the exact check and the ceiling is what stops it running away: without the bound, a coordinator
    # with no bundles would stat its way through two million heights before admitting it has nothing.
    _ceiling = provable_tip()
    _board_hi = _board_servable_high()
    for avoid_busy in (True, False):
        n = max(1, fr + 1)
        for _ in range(2_000_000):
            n = _skip_gap(n, _board_hi)
            if n >= _ceiling:
                break
            # The SAME test claim() applies, so what this suggests is what that would hand out. The
            # frontier's own blocker is the one exception, and it belongs to claim(): re-offering a
            # covered block is an allocation decision, and pick is advice.
            if n not in proven and n not in held and n not in peers and era_open(n) \
               and not (avoid_busy and n in busy) and witness_available(n):
                return 200, {"range": str(n), "lo": n, "hi": n, "cmd": f"hazync run {n}"}
            n += 1
        if not busy:
            break                          # pass 2 would ask exactly the same question
    return 404, {"error": "no open block available"}

def verify_sig(pubkey_hex, sig_hex, message: bytes) -> bool:
    """ed25519 signature over the receipt bytes. Fails closed if the crypto lib is missing, unless
    COORD_ALLOW_UNSIGNED=1 is explicitly set (dev/testing) — otherwise a missing lib would let anyone
    spoof any pubkey on the public board."""
    if not HAVE_ED:
        return bool(os.environ.get("COORD_ALLOW_UNSIGNED"))  # fail closed on a public board
    try:
        pk = Ed25519PublicKey.from_public_bytes(bytes.fromhex(pubkey_hex))
        pk.verify(bytes.fromhex(sig_hex), message)
        return True
    except Exception:
        return False

# ---------------------------------------------------------------- #113 key rotation ---------------
# A contributor who loses the box holding `key.hex` loses the ability to add to their own total, and
# their existing blocks are stranded under a name nobody can sign for again. They do still hold the
# one thing that proves continuity — the ability to sign with the OLD key — and until now there was
# nothing to present it to.
#
# The message is signed by BOTH keys. That is what makes the endpoint safe without any operator
# involvement: signing with the old key is the only way to make the claim at all (so nobody can annex
# your blocks), and requiring the new key too means nobody can push their history onto someone else's
# identity without that person's consent. `msg_ts` bounds replay.
ROTATE_MSG_VERSION = "hazync-rotate-v1"
ROTATE_MAX_SKEW    = float(os.environ.get("ROTATE_MAX_SKEW", "300"))  # seconds either side of our clock
ROTATE_MAX_DEPTH   = 32   # cycle/runaway guard; a real contributor rotates a handful of times at most
# #311: rotation is OFF unless the operator turns it on. Whoever holds a copy of key.hex can sign both halves of a
# rotation, so an open endpoint let a stolen key move a contributor's attribution for good. Nobody had ever rotated
# on the public board (0 rows on 2026-09-15), proving from a new box is copying key.hex, and a lost key could never
# rotate anyway because the old key must sign.
ROTATE_ENABLED     = os.environ.get("ROTATE_ENABLED", "0") == "1"

def rotate_message(old_pk: str, new_pk: str, ts) -> bytes:
    """The exact bytes both keys sign. Lowercased and integer-truncated so the client and the server
    cannot disagree about casing or float formatting and produce a signature that will not verify."""
    return f"{ROTATE_MSG_VERSION}:{old_pk.lower()}:{new_pk.lower()}:{int(ts)}".encode()

def rotation_map():
    """All rotation edges as {old: new}. Small (one row per rotation ever), so read it whole."""
    c = db()
    try:
        rows = c.execute("SELECT old_pubkey,new_pubkey FROM rotations").fetchall()
    except Exception:
        return {}                       # table absent on a coordinator that has not migrated yet
    finally:
        c.close()
    return {r["old_pubkey"]: r["new_pubkey"] for r in rows}

def resolve_pubkey(pk, rmap=None):
    """Follow rotation edges to the current head. Terminates on a cycle or a corrupt chain rather than
    hanging the request thread — `rotate()` refuses to create a cycle, but a hand-edited DB must not be
    able to wedge the board."""
    if rmap is None:
        rmap = rotation_map()
    cur = (pk or "").lower()
    seen = {cur}
    for _ in range(ROTATE_MAX_DEPTH):
        nxt = rmap.get(cur)
        if nxt is None or nxt in seen:
            return cur
        seen.add(nxt)
        cur = nxt
    return cur

def known_receipt(c, sha):
    """The proof a receipt with this sha256 is already the VERIFIED proof of (a range id or spine:1-<hi>), else None.
    Every public proof the board serves is one of these, so a replay is refused here, by a lookup, before it can cost
    a STARK verification or hold a verify slot (review 11-12, board #6)."""
    # a range only while it is VERIFIED with this receipt now (a range reset to be proven again takes its proof again)
    r = c.execute("SELECT id FROM ranges WHERE receipt_sha=? AND status='verified' LIMIT 1", (sha,)).fetchone()
    if r:
        return r["id"]
    # a spine, from its record (the spine only ever moves forward, so an older one is a replay too)
    r = c.execute("SELECT range_id FROM submissions WHERE receipt_sha=? AND verified=1 AND range_id LIKE 'spine:%' LIMIT 1",
                  (sha,)).fetchone()
    return r["range_id"] if r else None

def _spine_hi(head):
    """The spine head's hi as an int (0 for no spine, or a head this cannot read)."""
    try:
        return int(head.get("hi", 0)) if head else 0
    except (TypeError, ValueError, AttributeError):
        return 0


def spine_seed_row(c, sha):
    """The verified range a receipt known_receipt() refuses is the proof of, if submitting it as the spine would still
    ADVANCE the spine, else None: a range that starts at genesis (lo 1; lo 0 is a legacy [0..hi] genesis-seed row) and
    ends above the spine's head (or there is no spine yet). Returns {id, hi, pubkey, handle, sig}: the range, and the
    key that PROVED it with its signature over these same receipt bytes, from its submission row.

    Such a receipt is a genesis-anchored proof of [1..hi], so it is a valid head, and on a fresh board it is the only one
    there is: the worker seeds an empty spine with /api/proof/1 (`hazync spine`), and the replay pre-check refused it as
    "already the verified proof of 1", so the spine stayed empty for good (measured 16.11.2026 on the v0.26.0 board).
    It is not a replay of anything the spine holds. A receipt that would not advance the spine (its own replay, an older
    head, a range at or below the head) is refused as before. submit_spine bounds what the exception can cost: one
    verification of a given receipt at a time (_spine_seed_inflight), none once the head has reached it, and none again
    after it FAILED as the spine until the head moves (_spine_seed_failed)."""
    r = c.execute("SELECT id, hi FROM ranges WHERE receipt_sha=? AND status='verified' AND lo<=1 AND hi>? "
                  "ORDER BY hi DESC LIMIT 1", (sha, _spine_hi(spine_head()))).fetchone()
    if not r:
        return None
    w = c.execute("SELECT pubkey, handle, sig FROM submissions WHERE range_id=? AND receipt_sha=? AND verified=1 "
                  "ORDER BY id LIMIT 1", (r["id"], sha)).fetchone()
    return {"id": r["id"], "hi": int(r["hi"]), "pubkey": w["pubkey"] if w else None,
            "handle": w["handle"] if w else None, "sig": w["sig"] if w else None}


# A known genesis range's proof let through to verify_spine (spine_seed_row) must not reopen what the replay pre-check
# closed (review 11-12, board #6): unbounded STARK verifications of a public receipt.
#   _spine_seed_inflight  shas being verified as the spine now: a concurrent submit of the same bytes is refused, so N
#                         racing copies cost ONE verification, not N
#   _spine_seed_failed    sha -> the head's hi when it FAILED verification as the spine (an older image's row, a 180 s
#                         timeout, a stricter verifier): refused again, with no verification, until the head moves.
#                         Bounded (oldest dropped); in memory, so a restart costs at most one more try per receipt.
_spine_seed_inflight = set()
_spine_seed_failed = collections.OrderedDict()
_SPINE_SEED_FAILED_MAX = 1024


def _tail_words(text, n=160):
    """The last n characters of a verifier's output, cut at a word: a cut inside a word read "of of this coordinator's
    engine image" (the tail of "proof", then "of"), on every refused note since the engine board started."""
    text = text.strip()
    if len(text) <= n:
        return text
    tail = text[-n:]
    sp = tail.find(" ")
    return "…" + (tail[sp + 1:] if 0 <= sp < 40 else tail)


def verify_receipt(receipt: bytes, rng):
    """Verify a submitted range receipt on CPU — no folding, no GPU (the 'verify-only' coordinator).

    Runs `host verify-any` (real STARK verification, without the genesis assertion), confirms the receipt
    is for the claimed [lo..hi], and reports the boundary tips. The coordinator records each verified
    range and chains them by tip (out_tip of k == in_tip of k+1) to compute the genesis-anchored frontier
    — so any block can be proved OUT OF ORDER and verified independently, and the frontier advances as
    contiguous runs connect. Forging/wrong proofs fail verify-any; a range claiming the wrong [lo..hi] is
    rejected. Folding into one succinct proof, when wanted, is separate GPU work. Returns
    (ok, note, meta) where meta = {in_tip, out_tip}. 'mock' stubs the STARK step for GPU-less testing.
    """
    if VERIFY == "mock":
        if not os.environ.get("COORD_ALLOW_MOCK"):  # S2: fail closed — never silently accept-everything in prod
            return False, "mock verification is disabled; set COORD_ALLOW_MOCK=1 to allow (GPU-less testing only)", None
        # anchored=False, not omitted: a missing key would default to False anyway, but stating it
        # keeps the mock's shape identical to the real path — the drift the comment at the other mock
        # records having happened once already.
        return True, "mock-verified (VERIFY_MODE=mock)", {"in_tip": "mock:%d" % rng["lo"], "out_tip": "mock:%d" % rng["hi"], "out_leaves": 0, "range_work": "0", "in_bhash": "0", "out_bhash": "0", "anchored": False}
    if not HOST_BIN or not os.path.exists(HOST_BIN):
        return False, "no HAZYNC_HOST binary configured for real verification", None
    os.makedirs(STATE_DIR, exist_ok=True)
    # unique per receipt+thread: verification now runs lock-free, so concurrent submits must not share a path
    tmp = os.path.join(STATE_DIR, f"in_{rng['id']}_{hashlib.sha256(receipt).hexdigest()[:12]}_{threading.get_ident()}.bin")
    with open(tmp, "wb") as f:
        f.write(receipt)
    try:
        # libzync: a receipt names only the DIGEST of the state before its range, so the host is told the claimed
        # start and checks it against that state (genesis, or leaf_<lo>.bin's prev)
        # and (--check-end) that the state it ends on is the board's own at hi: without it a prover could mine its own
        # block on the real state before it (difficulty 1 early on) and have a block that is not Bitcoin's accepted
        env, view = _lz_verify_env(max(rng["lo"], 1), rng["hi"], tmp)
        try:
            r = subprocess.run([HOST_BIN, "verify-any", tmp] + ([str(max(rng["lo"], 1)), "--check-end"] if LIBZYNC else []),
                               capture_output=True, timeout=120, env=env)
        finally:
            if view:
                shutil.rmtree(view, ignore_errors=True)
        out = r.stdout.decode(errors="replace")  # S3: parse ONLY stdout, never fold stderr/RUST_LOG in
        # take the single line the verifier prints (it starts with RANGE-OK) — no free-text can inject keys
        line = next((l for l in out.splitlines() if l.startswith("RANGE-OK")), None)
        if r.returncode != 0 or line is None:
            both = (r.stdout + r.stderr).decode(errors="replace")
            # The host classifies the failure: "MISMATCH" == a different guest build (the common
            # contributor mistake); otherwise a genuinely INVALID proof (forged/tampered/corrupt). Don't
            # mask a real forgery as a benign build mismatch — report each as what it is.
            if "MISMATCH" in both:
                return False, ("receipt rejected: your prover's guest image id (METHOD_ID) does not match this "
                               "coordinator's — you built a different guest. Use the prebuilt release binary, or "
                               "the reproducible build (reproduce/Dockerfile); expected id is in reproduce/METHOD_ID."), None
            # REORG §4: the verifier's words for a receipt made on a branch the board no longer has are kept at the
            # FRONT of the note (the tail below cuts them off: they are followed by two 64-hex hashes), so a failure a
            # recent reorg explains is recognised (reorg_failure_excused) and not counted against the new block
            shaped = next((x for x in _REORG_SHAPED if x in both), None)
            if shaped:
                return False, f"receipt rejected — {shaped} (the board's chain may have moved under it: a reorg?): " + _tail_words(both), None
            return False, "receipt rejected — not a valid proof (forged/tampered/corrupt): " + _tail_words(both), None
        kv = dict(t.split("=", 1) for t in line[len("RANGE-OK"):].split() if "=" in t)
        if LIBZYNC and kv.get("end") != "board":
            # an older host ignores --check-end: fail closed rather than accept an unchecked end
            return False, "verifier did not check the receipt's end state against the board's (host too old for --check-end)", None
        if kv.get("fake") and not os.environ.get("COORD_ALLOW_MOCK"):
            return False, "receipt rejected — a dev-mode fake receipt is not a proof (accepted only under COORD_ALLOW_MOCK, testing)", None
        lo, hi = int(kv["lo"]), int(kv["hi"])
        # Genesis seed: block 0 is unprovable (its in-boundary IS the genesis anchor), so a claimed
        # [0..hi] range is satisfied by a [1..hi] receipt whose in_tip verify-any pins to GENESIS_TIP.
        # Accept it and report the PROVEN [1..hi] so the frontier chains from prev_hi=0 -> lo=1.
        genesis_seed = (rng["lo"] == 0 and lo == 1 and hi == rng["hi"])
        if not genesis_seed and (lo != rng["lo"] or hi != rng["hi"]):
            return False, f"receipt proves [{lo}..{hi}], not the claimed [{rng['lo']}..{rng['hi']}]", None
        # "verified" and "genesis-anchored" are DIFFERENT claims, and callers conflate them (#59).
        # A verified mid-chain range attests a correct transition between the boundaries it states —
        # not that those boundaries descend from the real genesis. Surface which one this is.
        #
        # Derived here rather than read from the host's `anchored=` token on purpose: this is the
        # SAME condition _frontier_chain uses to decide what may advance the frontier (in_tip ==
        # GENESIS_TIP and lo == 1), so the label cannot drift from the rule that actually governs.
        # It also does not depend on which host binary is installed — an older one omits the token,
        # and defaulting a missing token to "not anchored" would mislabel genuinely anchored ranges.
        anchored = is_genesis_anchored(kv["in_tip"], lo)
        return True, f"range [{lo}..{hi}] VERIFIED", {"lo": lo, "hi": hi, "in_tip": kv["in_tip"], "out_tip": kv["out_tip"],
                "out_leaves": int(kv.get("out_leaves", 0)), "range_work": kv.get("range_work", "0"),
                "in_bhash": kv.get("in_bhash", ""), "out_bhash": kv.get("out_bhash", ""),
                "anchored": anchored, "image": kv.get("image")}
    except Exception as e:
        return False, f"verify error: {e}", None
    finally:
        try: os.remove(tmp)
        except Exception: pass

# ── the spine: the genesis-anchored head (#30) ────────────────────────────────────────────────────
#
# The board proves blocks; the spine is the single artifact that says "everything from genesis to N is
# valid", and it ADVANCES rather than being re-folded (`spine [1..N] + chunk [N+1..M] -> [1..M]`).
#
# The coordinator does not build it — extending is a PROVE op and this box has no GPU. It stores,
# verifies and serves it. Whoever advances the spine is a LIVENESS single point of failure, not a
# soundness one: every extension is re-verified here, and because per-block receipts are retained
# anyone can rebuild the spine from scratch without re-proving anything.

def spine_head():
    """Current spine metadata, or None. Cheap: reads a small json, never the receipt."""
    try:
        with open(os.path.join(SPINE_DIR, "spine.json")) as f:
            return json.load(f)
    except Exception:
        return None

def verify_spine(receipt: bytes):
    """Verify a submitted spine head. Returns (ok, note, meta).

    TWO checks, deliberately, because they answer different questions and neither implies the other:

      `verify-range`  enforces the FULL genesis in-boundary — lo == 1, in_tip == genesis, the empty
                      accumulator, nBits, epoch start and the median-time window. Gate on its exit
                      code only; nothing is parsed out of it, so there is no free-text to trust.
      `verify-any`    re-verifies and prints one machine-readable RANGE-OK line, which is where lo/hi
                      and the tips come from.

    Using verify-any alone would accept a range that is valid but anchored anywhere — exactly the
    fabricated-anchor case the genesis pin exists to refuse. Parsing verify-range's prose instead
    would mean trusting free text for consensus-relevant numbers. So: gate on one, read from the other.
    """
    if VERIFY == "mock":
        if not os.environ.get("COORD_ALLOW_MOCK"):
            return False, "mock verification is disabled; set COORD_ALLOW_MOCK=1 (GPU-less testing only)", None
        # Must carry EVERY key submit_spine reads, or mock mode dies on a KeyError deep inside the
        # commit path — which is the one mode that exists specifically for boxes without a GPU.
        # verify_receipt's mock already returns the full shape; this one did not, and nothing noticed
        # until a test drove it.
        return True, "mock-verified (VERIFY_MODE=mock)", {"lo": 1, "hi": 0, "out_tip": "mock",
                                                          "in_tip": GENESIS_TIP, "out_leaves": 0,
                                                          "range_work": "0"}
    if not HOST_BIN or not os.path.exists(HOST_BIN):
        return False, "no HAZYNC_HOST binary configured for real verification", None
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = os.path.join(STATE_DIR, f"spine_{hashlib.sha256(receipt).hexdigest()[:12]}_{threading.get_ident()}.bin")
    with open(tmp, "wb") as f:
        f.write(receipt)
    try:
        # A libzync host has no `verify-range`: its `verify-any <rcpt> 1` is the genesis gate (it refuses a receipt
        # whose anchor is not the digest of the genesis state), and its RANGE-OK line is read below as before.
        # --check-end: the spine must also END on the board's own state at its hi, or a longer chain of blocks mined
        # from genesis (difficulty 1 early on) would replace the real spine and nothing real could extend it again
        if LIBZYNC and TIP_FROM:
            # with a tip run (D1, review LOW 8): the spine's height first (verify-any without --check-end reads no state:
            # its start is genesis), then --check-end against a view of the ONE state its end needs, from the run that
            # holds that height (as the zAPP follower does): never a leaf bundle's `prev`, never the other run's state
            g = subprocess.run([HOST_BIN, "verify-any", tmp, "1"], capture_output=True, timeout=180)
            line0 = next((l for l in g.stdout.decode(errors="replace").splitlines() if l.startswith("RANGE-OK")), None)
            hi0 = dict(t.split("=", 1) for t in line0.split() if "=" in t).get("hi") if line0 else None
            if g.returncode == 0 and hi0 and hi0.isdigit():
                env, view = _lz_verify_env(1, int(hi0), tmp)
                try:
                    g = subprocess.run([HOST_BIN, "verify-any", tmp, "1", "--check-end"], capture_output=True, timeout=180, env=env)
                finally:
                    shutil.rmtree(view, ignore_errors=True)
        elif LIBZYNC:
            g = subprocess.run([HOST_BIN, "verify-any", tmp, "1", "--check-end"], capture_output=True, timeout=180)
        else:
            g = subprocess.run([HOST_BIN, "verify-range", tmp], capture_output=True, timeout=180)
        if g.returncode != 0:
            both = (g.stdout + g.stderr).decode(errors="replace")
            if "MISMATCH" in both:
                return False, ("spine rejected: guest image id (METHOD_ID) does not match this coordinator's — "
                               "it was built against a different guest."), None
            # The usual cause is a receipt that verifies but is not anchored at genesis.
            return False, "spine rejected — not a genesis-anchored range proof: " + both[-200:], None
        # libzync: the gate above already printed the RANGE-OK line; verify once, not twice (each is a full STARK check)
        r = g if LIBZYNC else subprocess.run([HOST_BIN, "verify-any", tmp], capture_output=True, timeout=180)
        line = next((l for l in r.stdout.decode(errors="replace").splitlines() if l.startswith("RANGE-OK")), None)
        if r.returncode != 0 or line is None:
            return False, "spine rejected — verify-any produced no RANGE-OK line", None
        kv = dict(t.split("=", 1) for t in line[len("RANGE-OK"):].split() if "=" in t)
        if LIBZYNC and kv.get("end") != "board":
            return False, "spine rejected — the verifier did not check its end state against the board's (host too old)", None
        if kv.get("fake") and not os.environ.get("COORD_ALLOW_MOCK"):
            return False, "spine rejected — a dev-mode fake receipt is not a proof (accepted only under COORD_ALLOW_MOCK, testing)", None
        lo, hi = int(kv["lo"]), int(kv["hi"])
        if lo != 1:
            return False, f"spine must start at block 1, got [{lo}..{hi}]", None
        return True, f"spine [1..{hi}] VERIFIED genesis-anchored", {
            "lo": lo, "hi": hi, "in_tip": kv.get("in_tip", ""), "out_tip": kv.get("out_tip", ""),
            "out_leaves": int(kv.get("out_leaves", 0)), "range_work": kv.get("range_work", "0"),
            "in_bhash": kv.get("in_bhash", ""), "out_bhash": kv.get("out_bhash", ""),
            "image": kv.get("image"), "lineage": kv.get("lineage")}
    except Exception as e:
        return False, f"spine verify error: {e}", None
    finally:
        try: os.remove(tmp)
        except Exception: pass

def rotate(body):
    """#113 — move attribution from one key to a new one, proven by a signature from BOTH.

    Records an edge; never rewrites history. `/api/state` resolves through it, so the leaderboard and
    the contributor count follow immediately while `vranges` and `submissions` keep saying exactly
    which key signed what.

    The old key is NOT retired. A still-running box that nobody has stopped keeps submitting happily
    and its work resolves forward to the head, which is the failure-free outcome; retiring it would
    turn a forgotten worker into silent data loss."""
    if not ROTATE_ENABLED:
        return 410, {"error": "key rotation is switched off on this coordinator (#311). To prove from a new box, "
                              "copy your key.hex there; your blocks stay with that key."}
    old  = (body.get("old_pubkey") or "").strip().lower()
    new  = (body.get("new_pubkey") or "").strip().lower()
    s_old, s_new = body.get("sig_old", ""), body.get("sig_new", "")
    if HAVE_ED:
        if not is_hex(old, 32) or not is_hex(new, 32):
            return 400, {"error": "old_pubkey and new_pubkey must be 32-byte hex (ed25519)"}
        if not is_hex(s_old, 64) or not is_hex(s_new, 64):
            return 400, {"error": "sig_old and sig_new must be 64-byte hex (ed25519)"}
    if not old or not new:
        return 400, {"error": "old_pubkey and new_pubkey required"}
    if old == new:
        return 400, {"error": "old_pubkey and new_pubkey are the same key"}
    try:
        ts = float(body.get("ts"))
    except (TypeError, ValueError):
        return 400, {"error": "ts required (unix seconds, and must be inside the signed message)"}
    if abs(time.time() - ts) > ROTATE_MAX_SKEW:
        return 400, {"error": f"ts is more than {int(ROTATE_MAX_SKEW)}s from server time — replay guard"}

    msg = rotate_message(old, new, ts)
    if not verify_sig(old, s_old, msg):
        return 403, {"error": "old-key signature invalid"}
    if not verify_sig(new, s_new, msg):
        return 403, {"error": "new-key signature invalid"}

    blk = blocked_pubkeys()
    if old in blk or new in blk:
        return 403, {"error": "key is on the moderation list"}

    with _lock:
        rmap = rotation_map()
        if old in rmap:
            return 409, {"error": f"{old[:10]} has already rotated to {rmap[old][:10]}"}
        # Following the NEW key must not lead back to the old one. Without this, A->B then B->A makes a
        # closed loop with no head, and every read of either identity depends on which key it started
        # from. resolve_pubkey() would survive it (bounded), but the totals would be nonsense.
        if resolve_pubkey(new, rmap) == old:
            return 400, {"error": "rotation would create a cycle"}
        c = db()
        c.execute("INSERT INTO rotations(old_pubkey,new_pubkey,msg_ts,sig_old,sig_new,created)"
                  " VALUES(?,?,?,?,?,?)", (old, new, ts, s_old, s_new, time.time()))
        # The head needs a contributors row for its handle, and it may never have submitted anything —
        # rotating to a brand-new key is the whole point. Carry the old handle unless one was supplied.
        row = c.execute("SELECT handle FROM contributors WHERE pubkey=?", (old,)).fetchone()
        handle = clean_handle(body.get("handle") or (row["handle"] if row else None), handle_cap(new))
        if handle_refused(handle, new):
            c.close()
            return 400, {"error": "that handle is reserved — please pick another"}
        c.execute("INSERT OR IGNORE INTO contributors(pubkey,handle,first_seen) VALUES(?,?,?)",
                  (new, handle, time.time()))
        c.commit(); c.close()
        head = resolve_pubkey(old)
    return 200, {"ok": True, "old": old, "new": new, "resolved": head, "handle": handle}

def submit_spine(body):
    """Accept an extended spine. Monotonic: a head that does not advance is refused."""
    pk, sig = body.get("pubkey", ""), body.get("sig", "")
    receipt_b64, handle = body.get("receipt", ""), clean_handle(body.get("handle"), handle_cap(pk))
    if not receipt_b64: return 400, {"error": "receipt required"}
    if handle_refused(handle, pk): return 400, {"error": "that handle is reserved — please pick another"}
    if HAVE_ED and not is_hex(pk, 32): return 400, {"error": "pubkey must be 32-byte hex (ed25519)"}
    if HAVE_ED and not is_hex(sig, 64): return 400, {"error": "sig must be 64-byte hex (ed25519)"}
    if len(receipt_b64) > MAX_BODY: return 413, {"error": "receipt too large"}
    try: receipt = base64.b64decode(receipt_b64)
    except Exception: return 400, {"error": "receipt must be base64"}
    if not verify_sig(pk, sig, receipt):
        return 403, {"error": "signature invalid"}
    _sha = hashlib.sha256(receipt).hexdigest()
    _seed = None
    with _lock:
        c = db()
        _known = known_receipt(c, _sha)
        # a genesis range's own proof may still seed or advance the spine (16.11.2026: an empty spine never started)
        _row = spine_seed_row(c, _sha) if _known else None
        c.close()
        if _row is not None:
            if _spine_seed_failed.get(_sha) == _spine_hi(spine_head()):
                return 409, {"error": f"this receipt (the proof of {_known}) already failed verification as the spine "
                                      f"at this head; it is not verified again until the spine moves"}
            if _sha in _spine_seed_inflight:
                return 409, {"error": f"this receipt (the proof of {_known}) is being verified as the spine right now"}
            _spine_seed_inflight.add(_sha)
            _seed, _known = _row, None
    if _known:
        return 409, {"error": f"this receipt is already the verified proof of {_known}: a replay does not advance the spine"}
    try:
        return _submit_spine_verified(receipt, _sha, _seed, pk, sig, handle)
    finally:
        if _seed is not None:
            with _lock:
                _spine_seed_inflight.discard(_sha)


def _submit_spine_verified(receipt, sha, seed, pk, sig, handle):
    """submit_spine past the replay pre-check: verify, then advance the head. `seed` is spine_seed_row's row when the
    receipt is a known genesis range's own proof (else None)."""
    _ep0 = reorg_epoch()                      # REORG §4: a rewind applied while this verifies is caught at commit
    with _verify_sem:
        if seed is not None:
            # the slot may have been a long wait: if the head has reached this range meanwhile, it cannot advance it,
            # and refusing here costs a file read, not a STARK verification
            _now = _spine_hi(spine_head())
            if _now >= seed["hi"]:
                return 409, {"error": f"spine already at [1..{_now}]; the proof of {seed['id']} does not advance it"}
        ok, note, meta = verify_spine(receipt)
    if not ok:
        if seed is not None:
            with _lock:
                _spine_seed_failed[sha] = _spine_hi(spine_head())
                _spine_seed_failed.move_to_end(sha)
                while len(_spine_seed_failed) > _SPINE_SEED_FAILED_MAX:
                    _spine_seed_failed.popitem(last=False)
        return 400, {"error": note}
    if seed is not None and seed["pubkey"]:
        # The proof is the range's prover's, not the submitter's: the head, its submission row (the spine's credit,
        # spine_segments) and its signature are theirs. The prover signed these same receipt bytes when submitting
        # the range, so the recorded sig still verifies against the recorded key. (review of #752, L1)
        pk, sig, handle = seed["pubkey"], seed["sig"], seed["handle"]

    # Monotonic under the lock. Two workers may extend concurrently (duplicate spine work is harmless
    # by design); the shorter result must not overwrite the longer one.
    with _lock:
        cur = spine_head()
        if cur and meta["hi"] <= int(cur.get("hi", 0)):
            return 409, {"error": f"spine already at [1..{cur['hi']}]; submitted [1..{meta['hi']}] does not advance it",
                         "head": cur}
        # REORG §4: a head that ends on the orphaned branch (verified against prep's files as they were) is refused
        c = db()
        try:
            _why = reorg_refusal(c, 1, int(meta["hi"]), meta, _ep0, check_in=False)
        finally:
            c.close()
        if _why:
            return 409, {"error": _why, "reorged": True}
        os.makedirs(SPINE_DIR, exist_ok=True)
        head = {"lo": 1, "hi": meta["hi"], "out_tip": meta["out_tip"], "out_leaves": meta["out_leaves"],
                "range_work": meta["range_work"], "sha256": hashlib.sha256(receipt).hexdigest(),
                "bytes": len(receipt), "handle": handle, "pubkey": pk, "ts": time.time(),
                # the block it ends on (internal-order hex, as verify-any prints it): a follower notices a reorg's
                # fall-back by it (ZAPP_FOLLOWER.md §7)
                "out_bhash": str(meta.get("out_bhash", ""))}
        # The handover (docs/HANDOVER.md §6): block H has no per-block range (it is never claimable), so the
        # spine that crosses it is recorded as vrange [1..H]. Without that row the frontier walk stops at H-1 for
        # good; with it, N's ranges from H+1 seam onto its out_tip. Only in N's era, and only a spine ending AT H:
        # the receipt verified genesis-anchored, with N's lineage, ending on the board's own state at H.
        _hand = (handover_era() == "post" and meta["hi"] == LZ_HANDOVER_AT and meta.get("in_bhash"))
        if _hand:
            c = db()
            # a known range's own proof (seed) keeps whatever row its range already recorded, and who proved it
            c.execute(("INSERT OR IGNORE" if seed is not None else "INSERT OR REPLACE")
                      + " INTO vranges(id,lo,hi,in_tip,out_tip,pubkey,handle,ts,out_leaves,range_work,"
                      "in_bhash,out_bhash,image) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (f"1-{meta['hi']}", 1, meta["hi"], GENESIS_TIP, meta["out_tip"], pk, handle, time.time(),
                       meta.get("out_leaves", 0), str(meta.get("range_work", "0")),
                       str(meta.get("in_bhash", "")), str(meta.get("out_bhash", "")), meta.get("image")))
            c.commit(); c.close()
            _frontier_invalidate()
        # Write both atomically-ish: receipt first, then the json that advertises it. A crash between
        # the two leaves a stale json pointing at a shorter spine, which is safe; the reverse would
        # advertise a head whose bytes are absent.
        tmp_bin = os.path.join(SPINE_DIR, ".spine.bin.tmp")
        with open(tmp_bin, "wb") as f: f.write(receipt)
        os.replace(tmp_bin, os.path.join(SPINE_DIR, "spine.bin"))
        tmp_js = os.path.join(SPINE_DIR, ".spine.json.tmp")
        with open(tmp_js, "w") as f: json.dump(head, f)
        os.replace(tmp_js, os.path.join(SPINE_DIR, "spine.json"))
        spine_keep_head(receipt, head)        # REORG §7: kept, so a rewind can fall back to it

        # Record it as WORK, not just as an artifact (#114). Until now this path verified a
        # signature and then discarded the identity: `spine.json` kept the handle of whoever last
        # advanced the head, and nothing recorded the other N-1 absorptions at all. A contributor
        # running `MODE=spine` — which CONTRIBUTING actively recommends — watched the activity feed
        # stay silent and their leaderboard number stay frozen while their GPU ran flat out, and the
        # only rational conclusion available to them was that it was broken.
        #
        # `contributors.blocks` is deliberately NOT incremented. That column means "blocks of chain
        # covered", and an absorption covers nothing new — it re-expresses blocks already proven as
        # one checkable file. Adding to it would double-count coverage and inflate the board's
        # headline number. Crediting effort separately is a real design question; showing the work is
        # not, so this does the second and leaves the first open.
        #
        # `spine:` prefix rather than a bare `1-N` so consumers can tell an absorption from a fold of
        # the same span. It is deliberately NOT parseable by parse_any_range, which is what sanitises
        # /api/proof/<id>: there is no per-range receipt to serve for a spine head, and a row that
        # cannot be turned into a path cannot be used to reach for one.
        try:
            c = db()
            c.execute("INSERT INTO submissions(range_id,pubkey,handle,receipt_sha,sig,verified,note,ts)"
                      " VALUES(?,?,?,?,?,1,?,?)",
                      (f"spine:1-{meta['hi']}", pk, handle, head["sha256"], sig,
                       f"spine advanced to [1..{meta['hi']}] ({len(receipt)} bytes)", head["ts"]))
            c.commit(); c.close()
        except Exception as e:
            # The spine is already written and advertised; failing to log it must not fail the
            # submission. Losing a feed row is cosmetic, rejecting a valid spine is not.
            print(f"[spine] submitted ok but could not record the submission row: {e}")
    return 200, {"ok": True, "note": note, "head": head}

# ── reorgs: the coordinator's side (docs/libzync/REORG.md §4, §5 steps 4-6, §7; phase P4) ─────────────────────────
#
# Prep (`libzync-prep-rewind`, P3) moves its files above the fork F aside, then writes a RECORD, `<E>.json`, in its
# `out/reorg/records/`, and waits for this coordinator's ACK, `<E>.ack`, before it removes its intent and prep publishes
# anything of the new branch. The coordinator applies a record in ONE transaction (reorg_rewind): every verified range
# and every range row with hi > F is moved to `vranges_orphaned` / `ranges_orphaned` (a record, never deleted: removing
# them from vranges is REQUIRED, because libzync prints range_work=0 and the frontier's most-work rule then falls back
# to the highest hi, which an orphaned branch proven higher would win), live claims above F are voided, sponsorships
# proven over orphaned heights go back to `proving`, the proofs move to `proofs/orphaned/<E>/` (FIRST: the new chain's
# proof of the same id would overwrite them), the spine falls back to the newest kept head at or below F
# (`spine/heads/`), and the caches are dropped. Contributors keep their credit (§14 decision 3).
#
# The ack goes to HAZYNC_LZ_REORG_ACK_DIR (default: the records' own directory). On hazync-proof prep runs as root and
# this service as `hazync`, so prep's out/ is not writable here: point both sides (prep: HAZYNC_REORG_ACK_DIR) at a
# directory this service owns.
#
# An epoch is this coordinator's own number (`reorgs.epoch`): max(the last one + 1, prep's epoch), so it equals prep's
# while the two move in step, and stays unique when they do not (a manual --reorg-to, or prep restarted from genesis
# under a fresh LZ_ROOT, whose epochs start at 1 again). A record is known by the sha256 of its bytes.
LZ_STATE_DIR = os.environ.get("HAZYNC_LZ_STATE_DIR", "")
REORG_DIR = os.environ.get("HAZYNC_LZ_REORG_DIR", os.path.join(LZ_STATE_DIR, "reorg", "records") if LZ_STATE_DIR else "")
REORG_ACK_DIR = os.environ.get("HAZYNC_LZ_REORG_ACK_DIR", "") or REORG_DIR

# ── D1, the tip run (docs/libzync/REORG.md §3, §14 decision 1, §19) ───────────────────────────────────────────────────
#
# Two prep runs feed this board. The BOARD PASS (HAZYNC_BRIDGE_OUT, HAZYNC_LZ_STATE_DIR: libzync-board-prep, paced by
# proving) serves blocks 1..X-1; the TIP RUN (the paper prep, libzync-prep, following the node's tip) serves every block
# from X = HAZYNC_LZ_TIP_FROM on, and the state X-1 its bundles are cut against. Both run the same host from genesis,
# so their states agree where both have them (checked: the start-up and the backstop compare them, _handover_check).
#
#   block b's bundle        the tip run's if b >= X, else the board pass's            (_bridge_dir_for)
#   state_<h>.json          the tip run's if h >= X - 1, else the board pass's        (_state_dir_for)
#   reorg records / acks    each run's own records directory and ack directory        (_reorg_sources)
#   verify-any              a per-call view of exactly the two states it reads        (_lz_verify_env)
#
# Unset (HAZYNC_LZ_TIP_FROM empty or 0): one run, exactly as before.
TIP_FROM = int(os.environ.get("HAZYNC_LZ_TIP_FROM", "0") or 0)
TIP_STATE_DIR = os.environ.get("HAZYNC_LZ_TIP_STATE_DIR", "") if TIP_FROM else ""
TIP_BRIDGE_DIR = os.environ.get("HAZYNC_LZ_TIP_BRIDGE_OUT", "") if TIP_FROM else ""
TIP_REORG_DIR = (os.environ.get("HAZYNC_LZ_TIP_REORG_DIR", "")
                 or (os.path.join(TIP_STATE_DIR, "reorg", "records") if TIP_STATE_DIR else "")) if TIP_FROM else ""
TIP_REORG_ACK_DIR = (os.environ.get("HAZYNC_LZ_TIP_REORG_ACK_DIR", "") or TIP_REORG_DIR) if TIP_FROM else ""
# claim() hands out the tip run's blocks before the backfill's (a deployment decision, REORG.md §19: off by default)
TIP_CLAIM_FIRST = os.environ.get("TIP_CLAIM_FIRST", "0") == "1"
# Each run's block directory (its fetcher's), where a reorg STOP leaves its marker (blocks/REORG, blocks/REORG_TOO_DEEP:
# REORG.md §4, §11). With automatic rewinds off, that marker is the only sign of a reorg until a person rewinds: prep has
# stopped, but its bundles and states above the fork are still the orphaned branch's. The board then FENCES that run
# above the fork (reorg_fence): nothing above it is served, claimed, verified or credited until the marker goes (review
# of D1, MEDIUM 2). Unset: no fence for that run.
BOARD_BLOCKS_DIR = os.environ.get("HAZYNC_LZ_BLOCKS_DIR", "")
TIP_BLOCKS_DIR = os.environ.get("HAZYNC_LZ_TIP_BLOCKS_DIR", "") if TIP_FROM else ""
_fence_cache = {"t": 0.0, "v": {}}


def _marker_fences(fresh=False):
    """{run: fence height} for each run whose block directory holds a reorg marker: the marker's fork, or, when it
    names none (REORG_TOO_DEEP beyond J), the run's first height minus one (all of it). A tip-run fork below X - 1
    fences the board pass too (its blocks above the fork are the orphaned ones as well; review round 2, LOW 6).
    Cached for a second; `fresh` reads the markers now (the commit check, review round 2, LOW 5)."""
    now = time.time()
    if not fresh and now - _fence_cache["t"] < 1.0:
        return _fence_cache["v"]
    out = {}
    for run, d, floor in (("board", BOARD_BLOCKS_DIR, 0), ("tip", TIP_BLOCKS_DIR, max(TIP_FROM - 1, 0))):
        if not d:
            continue
        for name in ("REORG", "REORG_TOO_DEEP"):
            p = os.path.join(d, name)
            if not os.path.exists(p):
                continue
            try:
                with open(p) as f:
                    fork = json.load(f).get("fork")
                fence = int(fork) if fork is not None else floor
            except (OSError, ValueError, TypeError, AttributeError):
                fence = floor                # a marker that does not read fences the whole run: fail closed
            out[run] = min(out.get(run, fence), fence)
    if TIP_FROM and out.get("tip") is not None and out["tip"] < TIP_FROM - 1:
        out["board"] = min(out.get("board", out["tip"]), out["tip"])
    _fence_cache.update(t=now, v=out)
    return out


def reorg_fence(h, state=True, fresh=False):
    """The fence over height h (a state when `state`, else a block's bundle): the run that holds h stopped for a reorg
    whose fork is below h. Returns the fork, or None (no fence)."""
    if not (BOARD_BLOCKS_DIR or TIP_BLOCKS_DIR):
        return None
    run = "tip" if TIP_FROM and h >= (TIP_FROM - 1 if state else TIP_FROM) else "board"
    f = _marker_fences(fresh).get(run)
    return f if f is not None and h > f else None


def _bridge_dir_for(blk):
    """The directory of block `blk`'s bundle: the tip run's from TIP_FROM on, else the board pass's."""
    return TIP_BRIDGE_DIR if TIP_FROM and blk >= TIP_FROM else BRIDGE_DIR


def _state_dir_for(h):
    """The directory of state_<h>.json (the state AFTER block h): the tip run's from TIP_FROM - 1 on (the state its first
    bundle is cut against), else the board pass's."""
    return TIP_STATE_DIR if TIP_FROM and h >= TIP_FROM - 1 else LZ_STATE_DIR


def _reorg_sources():
    """(src, state dir, records dir, ack dir) per prep run whose reorg records this board follows. `src` is what the
    `reorgs` row records: `prep` (the board pass, as before D1) or `prep-tip`."""
    out = [("prep", LZ_STATE_DIR, REORG_DIR, REORG_ACK_DIR)]
    if TIP_FROM:
        out.append(("prep-tip", TIP_STATE_DIR, TIP_REORG_DIR, TIP_REORG_ACK_DIR))
    return out


def _tip_config_problem():
    """Why the tip run's configuration cannot work (start-up refuses it, exit 3), or None."""
    if not TIP_FROM:
        return None
    if not LIBZYNC:
        return "HAZYNC_LZ_TIP_FROM is set on a coordinator that is not libzync (HAZYNC_LIBZYNC=1)"
    if TIP_FROM < 2:
        return f"HAZYNC_LZ_TIP_FROM={TIP_FROM}: the tip run takes over at a block above 1"
    miss = [k for k, v in (("HAZYNC_LZ_TIP_STATE_DIR", TIP_STATE_DIR), ("HAZYNC_LZ_TIP_BRIDGE_OUT", TIP_BRIDGE_DIR),
                           ("HAZYNC_LZ_STATE_DIR", LZ_STATE_DIR), ("HAZYNC_BRIDGE_OUT", BRIDGE_DIR)) if not v]
    if miss:
        return f"HAZYNC_LZ_TIP_FROM={TIP_FROM} needs {', '.join(miss)}"
    rp = lambda x: os.path.realpath(x)
    # the reorg fence needs both runs' block directories: without them a stop marker is never seen and the fence fails
    # OPEN (review round 2, LOW-MEDIUM 4)
    for k, v in (("HAZYNC_LZ_TIP_BLOCKS_DIR", TIP_BLOCKS_DIR), ("HAZYNC_LZ_BLOCKS_DIR", BOARD_BLOCKS_DIR)):
        if not v or not os.path.isdir(v) or not os.access(v, os.R_OK | os.X_OK):
            return f"{k}={v or '(unset)'} is not a readable directory: the reorg fence would never see a stop marker"
    if rp(TIP_STATE_DIR) == rp(LZ_STATE_DIR) or rp(TIP_BRIDGE_DIR) == rp(BRIDGE_DIR):
        return "the tip run's state or bundle directory is the board pass's: two runs need two directories"
    # the two runs number their epochs independently: one ack directory would let one run's ack <E>.ack answer the
    # other's record <E>.json (and the ack's sha256 would refuse it: a rewind that waits 10 min and stops)
    if rp(TIP_REORG_ACK_DIR) == rp(REORG_ACK_DIR) or rp(TIP_REORG_DIR) == rp(REORG_DIR):
        return ("the tip run's reorg records or acks share the board pass's directory "
                "(HAZYNC_LZ_TIP_REORG_ACK_DIR must be its own; prep's side: HAZYNC_REORG_ACK_DIR)")
    return None


def _state_bytes(d, h):
    """state_<h>.json in `d`, parsed, or None (missing, empty after a crash, or not JSON)."""
    try:
        with open(os.path.join(d, f"state_{int(h)}.json")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _handover_check():
    """D1's invariant: where both runs hold a state, it is the same state (both prep the same chain from genesis with
    the same host), so a range the board pass proved up to X-1 joins one the tip run's bundle starts at X. Compared at
    the highest height both hold at or below X-1 (the board pass's newest state there). Returns None (agree, or nothing
    to compare yet) or what differs."""
    if not TIP_FROM:
        return None
    top = _board_state_top()
    if top is None:
        return _UNKNOWN
    a, b = _state_bytes(LZ_STATE_DIR, top), _state_bytes(TIP_STATE_DIR, top)
    if a is None or b is None:
        return _UNKNOWN          # the tip run behind the board pass there (restarted from genesis), or a torn file
    if a != b:
        diff = sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))
        return f"the board pass and the tip run disagree on state_{top}.json (fields {diff[:6]}): REORG.md §19"
    return None


# _handover_check's "nothing compared" (a missing or torn state): neither raises nor clears the alert (round 2, LOW 9)
_UNKNOWN = "unknown"


_board_top_cache = {"t": 0.0, "v": None}


def _board_state_top():
    """The board pass's newest state_<h>.json at or below TIP_FROM - 1, or None. From its PREP_TIP.json (P2, the height
    its stores are at), capped at X-1; cached a minute (the backstop calls it every minute)."""
    now = time.time()
    if now - _board_top_cache["t"] < 60:
        return _board_top_cache["v"]
    v = None
    try:
        with open(os.path.join(LZ_STATE_DIR, "PREP_TIP.json")) as f:
            v = min(int(json.load(f)["height"]), TIP_FROM - 1)
    except (OSError, ValueError, KeyError, TypeError):
        v = None
    if v is not None and v < 1:
        v = None
    _board_top_cache.update(t=now, v=v)
    return v


def lz_states_unreadable(lo, hi):
    """With a tip run (the per-call view): the first of state_<lo-1>.json (lo > 1) and state_<hi>.json, in the run that
    holds it, that is missing, empty (a write torn by a power loss: states between save points are not synced) or not
    JSON; else None. The verifier would read the same file and fail with a parse or "no state" error, which the board
    would count against the block (review of D1, LOW-MEDIUM 7)."""
    if not (LIBZYNC and TIP_FROM):
        return None
    for h in ([lo - 1] if lo > 1 else []) + [hi]:
        if _state_bytes(_state_dir_for(h), h) is None:
            return h
    return None


def _lz_verify_env(lo, hi, tag):
    """(env, view dir or None) for `verify-any <rcpt> lo --check-end` of the range [lo..hi]. One run: the process's own
    environment (HAZYNC_LZ_STATE_DIR, HAZYNC_BRIDGE_OUT), as before D1. With a tip run: a fresh directory holding only
    the two states the verifier reads, each linked from the run _state_dir_for names (state_<lo-1>.json, unless lo is
    1, and state_<hi>.json), as both its state directory and its bundle directory (it holds no bundle, so the verifier
    takes the state files). The commit-time check (reorg_refusal) reads the same files, so the two cannot disagree
    about which run a height belongs to. The caller removes the view."""
    if not (LIBZYNC and TIP_FROM):
        return None, None
    view = f"{tag}.view"
    shutil.rmtree(view, ignore_errors=True)
    os.makedirs(view)
    for h in ([lo - 1] if lo > 1 else []) + [hi]:
        src = os.path.join(_state_dir_for(h), f"state_{h}.json")
        dst = os.path.join(view, f"state_{h}.json")
        if not os.path.lexists(dst):
            os.symlink(src, dst)
    env = dict(os.environ, HAZYNC_LZ_STATE_DIR=view, HAZYNC_BRIDGE_OUT=view)
    return env, view


def sweep_views():
    """At start-up: verification views a crash left behind under COORD_STATE (review, LOW 11)."""
    try:
        for n in os.listdir(STATE_DIR):
            if n.endswith(".view"):
                shutil.rmtree(os.path.join(STATE_DIR, n), ignore_errors=True)
    except OSError:
        pass


REORG_POLL_S = float(os.environ.get("REORG_POLL_S", "2"))
# a failed verification of a block a reorg orphaned within this long is answered 409 `reorged` and NOT counted against
# the block (it would otherwise park the new chain's block after MAX_ATTEMPTS workers finished their orphaned claims)
REORG_FAILURE_GRACE = float(os.environ.get("REORG_FAILURE_GRACE", str(CLAIM_MAX)))
# how many blocks of spine heads below the head are kept for a fall-back (REORG.md §7: J = 2,016, ~0.46 GB)
SPINE_HEADS_KEEP = int(os.environ.get("SPINE_HEADS_KEEP", "2016"))
SPINE_HEADS = os.path.join(SPINE_DIR, "heads")
# what a failed verification says when the receipt was made on a branch the board no longer has (lz_coord.rs verify_any)
_REORG_SHAPED = ("not anchored on the state before", "is not the board's", "has no state at block", "no leaf bundle")


def lz_state_tip(h, d=None):
    """The block hash of prep's state_<h>.json as verify-any prints it (in_bhash / out_bhash: the state's tip_hash bytes
    in hex, internal order), or None (no state directory, no file, or one that does not read). From the run that holds
    height h (_state_dir_for), or from `d`."""
    if d is None and h >= 0 and reorg_fence(int(h)) is not None:
        return None                     # fenced: the run that holds h stopped for a reorg below it (reorg_fence)
    d = d or (_state_dir_for(int(h)) if h >= 0 else "")
    if not d or h < 0:
        return None
    try:
        with open(os.path.join(d, f"state_{int(h)}.json")) as f:
            t = json.load(f)["tip_hash"]
        return bytes(t).hex() if len(t) == 32 else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _display(x):
    """A hash in internal-order hex as Bitcoin displays it (byte-reversed), or the input if it is not 32 bytes of hex."""
    try:
        b = bytes.fromhex(x)
        return b[::-1].hex() if len(b) == 32 else x
    except (TypeError, ValueError):
        return x


def reorg_epoch(c=None):
    """The newest applied epoch (0: none)."""
    own = c is None
    c = c or db()
    try:
        r = c.execute("SELECT MAX(epoch) FROM reorgs").fetchone()
        return int(r[0] or 0)
    finally:
        if own:
            c.close()


def _reorgs_since(c, epoch):
    """Forks of the epochs applied after `epoch`."""
    return [int(r[0]) for r in c.execute("SELECT fork FROM reorgs WHERE epoch > ?", (epoch,))]


def reorg_refusal(c, lo, hi, meta, epoch_at_start, check_in=True):
    """§4: the check at COMMIT, under _lock, of a receipt verified OUTSIDE it. Returns the reason to refuse, or None.

    1. A rewind applied while it was being verified, with its fork below hi: the files verify-any read may have been
       the orphaned branch's.
    2. The receipt's boundary hashes against prep's states AS THEY ARE NOW: in_bhash = state_<lo-1>.json's block,
       out_bhash = state_<hi>.json's. A state that is missing (moved by a rewind) or does not read refuses too: fail
       closed. Only where verify-any's own check means anything: a libzync coordinator with a state directory, and a
       real verifier (the pure mock has no boundary hashes); lo = 1 starts on the genesis anchor, not on a state file."""
    if any(f < hi for f in _reorgs_since(c, epoch_at_start)):
        return f"reorged: a chain reorganisation below block {hi} was applied while this proof was being verified"
    # a reorg STOP (the fetcher's marker) that appeared while it was being verified: read now, not from the cache
    _fe = reorg_fence(hi, fresh=True) if LIBZYNC else None
    if _fe is not None:
        return f"reorged: the prep run holding block {hi} stopped for a chain reorganisation at block {_fe}"
    if LIBZYNC and LZ_STATE_DIR and VERIFY != "mock" and meta:
        if check_in and lo > 1:
            want = lz_state_tip(lo - 1)
            if want is None or str(meta.get("in_bhash", "")).lower() != want:
                return f"reorged: the proof starts on a block {lo - 1} that is not the board's block {lo - 1} now"
        want = lz_state_tip(hi)
        if want is None or str(meta.get("out_bhash", "")).lower() != want:
            return f"reorged: the proof ends on a block {hi} that is not the board's block {hi} now"
    return None


def reorg_failure_excused(c, lo, hi, note, now=None):
    """A verification failure that a recent reorg explains (the receipt was made on the orphaned branch): its range lies
    above a fork applied within REORG_FAILURE_GRACE, and verify-any's message is one of the reorg-shaped ones."""
    now = time.time() if now is None else now
    if not any(s in (note or "") for s in _REORG_SHAPED):
        return False
    return c.execute("SELECT 1 FROM reorgs WHERE fork < ? AND at > ? LIMIT 1", (hi, now - REORG_FAILURE_GRACE)).fetchone() is not None


# -- spine heads (§7): every accepted head is kept, so a rewind can fall back to the newest one at or below the fork --

def _spine_head_files(hi):
    return os.path.join(SPINE_HEADS, f"spine_{hi}.bin"), os.path.join(SPINE_HEADS, f"spine_{hi}.json")


def _write_atomic(path, data):
    tmp = path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def spine_keep_head(receipt, head):
    """Keep an accepted head as spine/heads/spine_<hi>.{bin,json} (the receipt first: a json is never without its
    bytes), and drop heads more than SPINE_HEADS_KEEP blocks below it. Never fails the submission that called it."""
    try:
        os.makedirs(SPINE_HEADS, exist_ok=True)
        b, j = _spine_head_files(int(head["hi"]))
        _write_atomic(b, receipt)
        _write_atomic(j, json.dumps(head).encode())
        # below the window, all but the newest go: a fall-back must always find a head below any fork in the window
        # (review of P4, M3: heads 10 and 3000 with a 2,016 window kept 3000 alone, so a fork at 2000 had none)
        below = [h for h in spine_heads() if h < int(head["hi"]) - SPINE_HEADS_KEEP]
        for h in below[:-1]:
            for p in _spine_head_files(h)[::-1]:
                try: os.remove(p)
                except OSError: pass
    except Exception as e:
        print(f"[spine] head [1..{head.get('hi')}] accepted, but not kept for a reorg fall-back: {e}", flush=True)


def spine_heads():
    """The heights of the kept heads that have both files, ascending."""
    try:
        names = os.listdir(SPINE_HEADS)
    except OSError:
        return []
    hs = set()
    for n in names:
        if n.startswith("spine_") and n.endswith(".json") and n[6:-5].isdigit():
            if os.path.exists(os.path.join(SPINE_HEADS, f"spine_{n[6:-5]}.bin")):
                hs.add(int(n[6:-5]))
    return sorted(hs)


def spine_seed_heads():
    """At start-up: the current head into heads/ if it is not there (a spine from before heads were kept)."""
    head = spine_head()
    if not head or not os.path.exists(os.path.join(SPINE_DIR, "spine.bin")):
        return
    try:
        if int(head.get("hi", 0)) not in spine_heads():
            with open(os.path.join(SPINE_DIR, "spine.bin"), "rb") as f:
                spine_keep_head(f.read(), head)
    except (OSError, TypeError, ValueError) as e:
        print(f"[spine] could not keep the current head for a reorg fall-back: {e}", flush=True)


def _spine_rewind(fork, epoch):
    """The spine back to the newest kept head at or below `fork`; heads above it (and the current one, if it is above)
    move to spine/orphaned/<epoch>/. With no kept head at or below the fork there is no spine afterwards (it is
    rebuilt by `hazync spine` from the proofs). Idempotent, and a rerun after a crash part-way finishes it (review of
    P4, M2): the new bytes are written before the head that advertises them, and a spine.bin with no spine.json is set
    from the kept heads too. Returns (old hi, new hi or None)."""
    head = spine_head()
    old = _spine_hi(head)
    od = os.path.join(SPINE_DIR, "orphaned", str(epoch))
    above = [h for h in spine_heads() if h > fork]
    bin_ = os.path.join(SPINE_DIR, "spine.bin")
    if head and old <= fork and not above:
        return old, old
    if not head and not above and not os.path.exists(bin_):
        return 0, None
    os.makedirs(od, exist_ok=True)
    # the current head, if it is above the fork and not among the kept ones: copied into the record first
    if head and old > fork and old not in above:
        for src, dst in ((bin_, f"spine_{old}.bin"), (os.path.join(SPINE_DIR, "spine.json"), f"spine_{old}.json")):
            if os.path.exists(src) and not os.path.exists(os.path.join(od, dst)):
                with open(src, "rb") as f:
                    _write_atomic(os.path.join(od, dst), f.read())
    for h in above:
        for p in _spine_head_files(h):
            if os.path.exists(p):
                os.replace(p, os.path.join(od, os.path.basename(p)))
    if head and old <= fork:
        return old, old
    keep = [h for h in spine_heads() if h <= fork]
    if not keep:
        # no head to fall back to: no spine (the advertised head first, then its bytes)
        for p in (os.path.join(SPINE_DIR, "spine.json"), bin_):
            try: os.remove(p)
            except OSError: pass
        return old, None
    # the bytes first, then the head that advertises them: a crash in between leaves spine.json above the fork,
    # which a rerun (the record is not applied until the commit) sees and finishes
    b, j = _spine_head_files(keep[-1])
    with open(b, "rb") as f:
        _write_atomic(bin_, f.read())
    with open(j, "rb") as f:
        _write_atomic(os.path.join(SPINE_DIR, "spine.json"), f.read())
    return old, keep[-1]


def _orphan_table(c, name):
    """`<name>_orphaned`: the same columns as `name`, plus `epoch` (columns a later migration adds to `name` are added
    here too)."""
    cols = [r[1] for r in c.execute(f"PRAGMA table_info({name})")]
    c.execute(f"CREATE TABLE IF NOT EXISTS {name}_orphaned AS SELECT *, 0 AS epoch FROM {name} WHERE 0")
    have = {r[1] for r in c.execute(f"PRAGMA table_info({name}_orphaned)")}
    for col in cols:
        if col not in have:
            c.execute(f"ALTER TABLE {name}_orphaned ADD COLUMN {col}")
    return cols


def reorg_rewind(fork, src, record=None, record_sha=None, prep_epoch=None, now=None):
    """§7: rewind the ledger to `fork` in ONE transaction, under _lock (no submission commits meanwhile). Idempotent: a
    record already applied (by its sha256) returns its epoch. Files move BEFORE the commit, so a crash in between is
    finished by the rerun with the same epoch. Returns {epoch, fork, moved: {...}, applied: bool}."""
    now = time.time() if now is None else now
    fork = int(fork)
    if fork < 0:
        raise ValueError("fork must be >= 0")
    with _lock:
        c = db()
        try:
            if record_sha:
                r = c.execute("SELECT epoch FROM reorgs WHERE record_sha=?", (record_sha,)).fetchone()
                if r:
                    return {"epoch": int(r[0]), "fork": fork, "applied": False}
            epoch = max(reorg_epoch(c) + 1, int(prep_epoch or 0))
            vcols, rcols = _orphan_table(c, "vranges"), _orphan_table(c, "ranges")
            vids = [r[0] for r in c.execute("SELECT id FROM vranges WHERE hi > ?", (fork,))]
            rids = [r[0] for r in c.execute("SELECT id FROM ranges WHERE hi > ?", (fork,))]
            claims = c.execute(f"SELECT COUNT(*) FROM ranges WHERE hi > ? AND {LIVE_CLAIM_SQL}",
                               (fork, *_live_claim_args(now))).fetchone()[0]
            # 1. files: the proofs (must move before a new chain's proof of the same id can be written), the spine
            pd = os.path.join(PROOFS_DIR, "orphaned", str(epoch))
            for rid in sorted(set(vids) | set(rids)):
                p = os.path.join(PROOFS_DIR, f"proof_{rid}.bin")
                if os.path.exists(p):
                    os.makedirs(pd, exist_ok=True)
                    os.replace(p, os.path.join(pd, f"proof_{rid}.bin"))
            proofs = len([n for n in os.listdir(pd) if n.startswith("proof_")]) if os.path.isdir(pd) else 0   # (a crashed attempt's too)
            spine_old, spine_new = _spine_rewind(fork, epoch)
            # test hook (the end-to-end harness): die between the file moves and the commit, as a crash would; a file,
            # so a running coordinator can be armed for one rewind
            _cf = os.environ.get("COORD_CRASH_FILE")
            if _cf and os.path.exists(_cf):
                os.remove(_cf)
                print(f"[reorg] COORD_CRASH_FILE: dying between the file moves and the commit of epoch {epoch}", flush=True)
                os._exit(9)
            # 2. the ledger
            vc = ",".join(vcols)
            c.execute(f"INSERT INTO vranges_orphaned({vc},epoch) SELECT {vc},? FROM vranges WHERE hi > ?",
                      (epoch, fork))
            c.execute("DELETE FROM vranges WHERE hi > ?", (fork,))
            rc = ",".join(rcols)
            c.execute(f"INSERT INTO ranges_orphaned({rc},epoch) SELECT {rc},? FROM ranges WHERE hi > ?", (epoch, fork))
            c.execute("DELETE FROM ranges WHERE hi > ?", (fork,))
            sp = c.execute("UPDATE sponsorships SET status='proving', proven_at=NULL WHERE status='proven' AND hi > ?",
                           (fork,)).rowcount
            orphaned = (record or {}).get("orphaned") or []
            depth = (record or {}).get("depth")
            if depth is None:
                depth = (max(int(h) for h, _ in orphaned) - fork) if orphaned else None
            moved = {"vranges": len(vids), "ranges": len(rids), "claims_voided": claims, "proofs": proofs,
                     "sponsorships_reopened": sp, "spine": [spine_old, spine_new]}
            c.execute("INSERT INTO reorgs(epoch,src,record_sha,prep_epoch,fork,fork_hash,depth,orphaned,new,moved,state,at)"
                      " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                      (epoch, src, record_sha, prep_epoch, fork, (record or {}).get("fork_hash"), depth,
                       json.dumps(orphaned), json.dumps((record or {}).get("new") or []), json.dumps(moved),
                       "rewinding", now))
            # one row in the audit log (submissions stays append-only); spine walks restart from the head kept here
            c.execute("INSERT INTO submissions(range_id,pubkey,handle,receipt_sha,sig,verified,note,ts)"
                      " VALUES(?,?,?,?,?,?,?,?)",
                      (f"reorg:{epoch}:spine-{spine_new or 0}", "", None, record_sha, "", 0,
                       f"chain reorganisation at block {fork} ({src}): {len(vids)} proof(s) above it orphaned", now))
            c.execute("INSERT OR REPLACE INTO meta(k,v) VALUES('reorg_epoch',?)", (str(epoch),))
            c.commit()
        finally:
            c.close()
        # the epoch's orphaned proofs are complete: the offsite copy writes its marker only after this (round 3)
        if os.path.isdir(pd):
            _write_atomic(os.path.join(pd, "DONE"), json.dumps({"epoch": epoch, "fork": fork, "at": now}).encode())
        with _fold_lock:
            for k in [k for k, v in _fold_claims.items() if int(v.get("hi", 0)) > fork]:
                del _fold_claims[k]
        _spine_seed_failed.clear()
    # 3. caches: every single-flight entry (not a busy flag another thread waits on), the frontier, the served tip
    with _sf_lock:
        _sf_gen[0] += 1
        for k in [k for k in _sf if not k.endswith(":busy")]:
            del _sf[k]
    _servable_high(force=True)
    print(f"[reorg] epoch {epoch}: the ledger is back at block {fork} ({src}): {json.dumps(moved)}", flush=True)
    return {"epoch": epoch, "fork": fork, "moved": moved, "applied": True}


def _read_record(path):
    """(record dict, sha256 of its bytes), or (None, reason)."""
    try:
        with open(path, "rb") as f:
            raw = f.read()
        r = json.loads(raw)
        if not isinstance(r, dict) or int(r["epoch"]) < 1 or int(r["fork"]) < 0:
            return None, "epoch and fork must be numbers (epoch >= 1)"
        r["orphaned"] = [[int(h), str(x)] for h, x in (r.get("orphaned") or [])]
        return r, hashlib.sha256(raw).hexdigest()
    except (OSError, ValueError, KeyError, TypeError) as e:
        return None, str(e)


def _ack(name, record, sha, epoch, ack_dir=None):
    ack_dir = ack_dir or REORG_ACK_DIR
    os.makedirs(ack_dir, exist_ok=True)
    _write_atomic(os.path.join(ack_dir, f"{name}.ack"),
                  json.dumps({"epoch": int(record["epoch"]), "record_sha256": sha, "coord_epoch": epoch,
                              "fork": int(record["fork"]), "at": time.time()}).encode())


_reorg_noted = {}
_reorg_alert = {"v": None}
# a rewind deeper than this below the board's highest verified block is never applied from a record, only by a person
# with --reorg-to (review of P4, M1: a record of fork 0 would orphan the whole ledger); J by default
REORG_AUTO_MAX_DEPTH = int(os.environ.get("REORG_AUTO_MAX_DEPTH", "2016"))


def _note(name, key, msg):
    """Print `msg` once per (record, reason)."""
    if _reorg_noted.get(name) != key:
        print(msg, flush=True)
        _reorg_noted[name] = key


def _prep_waiting_on(epoch, state_dir=None):
    """Is prep's rewind of `epoch` in progress: out/REWIND there and naming it? Prep keeps its intent until the ack
    comes, so a record without it is one prep is no longer waiting for (review of P4, M1). In the run whose state
    directory is `state_dir` (default: the board pass's)."""
    state_dir = state_dir or LZ_STATE_DIR
    if not state_dir:
        return False
    try:
        with open(os.path.join(state_dir, "REWIND")) as f:
            return int(json.load(f)["epoch"]) == int(epoch)
    except (OSError, ValueError, KeyError, TypeError):
        return False


def reorg_poll(startup=False):
    """One pass over prep's records, in epoch order. An applied record whose ack is missing is acked again. A record
    not applied yet is applied and acked only while prep is waiting on it (out/REWIND names its epoch), its fork is
    within REORG_AUTO_MAX_DEPTH of the board's highest verified block, and prep's orphaned state at F+1 has moved
    (§5 step 3); otherwise it is refused, loudly, and not acked. A record that does not read stops a start-up (§17)
    and is refused while running. Then: rewinds whose new branch has appeared (state_<F+1>.json of another block) are
    marked `done`; and the backstop (review of P4, H1): the board's highest verified range must end on prep's state at
    its height, or /api/meta says so (`reorg_alert`) and the journal does once. Returns the epochs applied."""
    done = []
    for src, sdir, rdir, adir in _reorg_sources():
        done += _reorg_poll_source(src, sdir, rdir, adir, startup)
    _reorg_mark_done()
    if startup:
        _backstop_at[0] = time.time()
        reorg_backstop()
    _write_done_files()
    return done


def _reorg_poll_source(src, sdir, rdir, adir, startup):
    """reorg_poll for one prep run (D1: the board pass, `prep`, and the tip run, `prep-tip`): its records in `rdir`, its
    intent in `sdir`, its acks to `adir`. Names in the journal carry the run when there are two."""
    done = []
    tag = "" if src == "prep" else f"{src}/"
    if rdir and os.path.isdir(rdir):
        names = sorted((n[:-5] for n in os.listdir(rdir) if n.endswith(".json") and n[:-5].isdigit()), key=int)
        for name in names:
            rec, sha = _read_record(os.path.join(rdir, name + ".json"))
            if rec is None:
                if startup:
                    raise RuntimeError(f"reorg record {tag}{name}.json does not read ({sha}): fix or move it before starting")
                _note(tag + name, sha, f"[reorg] record {tag}{name}.json does not read ({sha}): not applied, not acked")
                continue
            c = db()
            try:
                row = c.execute("SELECT epoch FROM reorgs WHERE record_sha=?", (sha,)).fetchone()
                top = _verified_top(c, src)
            finally:
                c.close()
            if row:
                a = os.path.join(adir, name + ".ack")
                try:
                    ok = json.load(open(a)).get("record_sha256") == sha
                except (OSError, ValueError):
                    ok = False
                if not ok:
                    _ack(name, rec, sha, int(row[0]), adir)
                continue
            f = int(rec["fork"])
            if not _prep_waiting_on(rec["epoch"], sdir):
                _note(tag + name, "stale", f"[reorg] REFUSED record {tag}{name}.json (fork {f}): prep is not waiting on it (no "
                      f"out/REWIND of epoch {rec['epoch']}): not applied, not acked. A rewind the board must follow by hand: "
                      f"server.py --reorg-to {f} (REORG.md §11)")
                continue
            if top - f > REORG_AUTO_MAX_DEPTH:
                _note(tag + name, "deep", f"[reorg] REFUSED record {tag}{name}.json: fork {f} is {top - f} below the board's highest "
                      f"verified block {top} (REORG_AUTO_MAX_DEPTH {REORG_AUTO_MAX_DEPTH}): only by hand, server.py "
                      f"--reorg-to {f} (REORG.md §11); prep waits and then stops")
                continue
            first = next((x for h, x in rec["orphaned"] if h == f + 1), None)
            if first is not None and lz_state_tip(f + 1, sdir) is not None and _display(lz_state_tip(f + 1, sdir)) == first:
                _note(tag + name, "unmoved", f"[reorg] record {tag}{name}.json: prep's state {f + 1} is still the orphaned block; "
                      f"waiting for its files to move (REORG.md §5 step 3)")
                continue
            # D1 (REORG.md §19): a fork of the tip run below X - 1 orphans blocks the BOARD PASS holds too (its states and
            # bundles above the fork are not moved by the tip run's rewind, and they would serve and re-verify the orphaned
            # blocks). Practically impossible (X is far below the tip by the time the board pass reaches it), and not
            # handled by itself: refused, loudly, for a person (stop both, rewind the board pass, then the ledger)
            _b = lz_state_tip(f + 1, LZ_STATE_DIR)
            if src == "prep-tip" and f < TIP_FROM - 1 and _b is not None and _display(_b) == first:
                _note(tag + name, "below-x", f"[reorg] REFUSED record {tag}{name}.json: the tip run's fork {f} is below the "
                      f"handover height {TIP_FROM} and the board pass holds the ORPHANED block {f + 1}: the board pass must be rewound "
                      f"too, by hand (REORG.md §19); not applied, not acked")
                continue
            r = reorg_rewind(f, src, record=rec, record_sha=sha, prep_epoch=int(rec["epoch"]))
            _ack(name, rec, sha, r["epoch"], adir)
            done.append(r["epoch"])
    return done


def _verified_top(c, src):
    """The highest verified block of a run's region: the board pass's (`prep`) below TIP_FROM when there is a tip run,
    else the board's highest. REORG_AUTO_MAX_DEPTH and the backstop's window count from it (review, LOW 11)."""
    if src == "prep" and TIP_FROM:
        return c.execute("SELECT MAX(hi) FROM vranges WHERE hi < ?", (TIP_FROM,)).fetchone()[0] or 0
    return c.execute("SELECT MAX(hi) FROM vranges").fetchone()[0] or 0


def _reorg_mark_done():
    """Rewinds whose new branch has appeared (state_<F+1>.json of another block, in the run that wrote the record) are
    marked `done`."""
    c = db()
    try:
        newest = reorg_epoch(c)
        for r in c.execute("SELECT epoch, fork, orphaned, src FROM reorgs WHERE state='rewinding'").fetchall():
            f = int(r["fork"])
            orph = dict((int(h), x) for h, x in json.loads(r["orphaned"] or "[]"))
            sd = {"prep": LZ_STATE_DIR, "prep-tip": TIP_STATE_DIR}.get(r["src"]) or _state_dir_for(f + 1)
            t = lz_state_tip(f + 1, sd) if sd else "none"
            # done: the new branch's state at F+1 is there, or a newer rewind superseded this one (A -> B -> A would
            # otherwise leave the first one `rewinding` for good: its F+1 is A's block again; review round 3, LOW)
            if r["epoch"] < newest or (t is not None and (not sd or _display(t) != orph.get(f + 1))):
                c.execute("UPDATE reorgs SET state='done', done_at=? WHERE epoch=?", (time.time(), r["epoch"]))
                with _sf_lock:
                    _sf.pop("reorg:meta", None)
        c.commit()
    finally:
        c.close()


def _write_done_files():
    """DONE in every applied epoch's proofs/orphaned/<E>/ that lacks it (round 4, L5: a rewind applied by a coordinator
    from before DONE existed, or one whose DONE write was lost); the offsite copy writes its marker only after it."""
    c = db()
    try:
        rows = c.execute("SELECT epoch, fork, at FROM reorgs").fetchall()
    finally:
        c.close()
    for r in rows:
        d = os.path.join(PROOFS_DIR, "orphaned", str(r["epoch"]))
        if os.path.isdir(d) and not os.path.exists(os.path.join(d, "DONE")):
            _write_atomic(os.path.join(d, "DONE"), json.dumps({"epoch": r["epoch"], "fork": r["fork"], "at": r["at"]}).encode())


_backstop_at = [0.0]
REORG_BACKSTOP_S = float(os.environ.get("REORG_BACKSTOP_S", "60"))
REORG_REWIND_QUIET_S = float(os.environ.get("REORG_REWIND_QUIET_S", str(2 * 3600)))


def reorg_backstop(now=None):
    """The board must hold only prep's chain (review of P4, H1 and round 3, M2): every verified range in the window (hi
    within REORG_AUTO_MAX_DEPTH of the highest) must end on prep's state at its hi now, and start after prep's state at
    lo-1. A mismatch LATCHES `meta.reorg_alert` (in the database: it survives a restart, and hazync-lz-check-reorg
    pages on it) until a rewind whose fork is below every mismatched height is applied after it. Not checked while
    prep's out/REWIND is there (a rewind in progress moves the states before the record is applied)."""
    now = time.time() if now is None else now
    if not (LIBZYNC and LZ_STATE_DIR and VERIFY != "mock"):
        return None
    c = db()
    try:
        row = c.execute("SELECT v FROM meta WHERE k='reorg_alert'").fetchone()
        latched = json.loads(row[0]) if row and row[0] else None
        if latched and c.execute("SELECT 1 FROM reorgs WHERE fork < ? AND at > ? LIMIT 1",
                                 (min(latched["heights"]), latched["at"])).fetchone():
            c.execute("DELETE FROM meta WHERE k='reorg_alert'")
            c.commit()
            print(f"[reorg] alert cleared: a rewind below {min(latched['heights'])} was applied", flush=True)
            latched = None
        # a rewind in progress in either run (D1: the board pass and the tip run) quiets it
        rw_age = None
        for _src, sdir, _r, _a in _reorg_sources():
            try:
                age = now - os.stat(os.path.join(sdir, "REWIND")).st_mtime
            except OSError:
                continue
            rw_age = age if rw_age is None else min(rw_age, age)
        # quiet while a rewind is in progress, but not for ever (round 4, L4): an intent older than REORG_REWIND_QUIET_S
        # is a rewind that stopped, and the board's rows are checked again
        if rw_age is None or rw_age > REORG_REWIND_QUIET_S:
            # the window below each run's own highest verified block (D1: a tip block verified at the tip must not end
            # the comparison of the backfill's ranges, ~970,000 blocks below it; review, LOW 11)
            top = _verified_top(c, None)
            rows = c.execute("SELECT lo, hi, in_bhash, out_bhash FROM vranges WHERE hi > ? AND out_bhash != ''",
                             (top - REORG_AUTO_MAX_DEPTH,)).fetchall()
            if TIP_FROM:
                btop = _verified_top(c, "prep")
                rows += c.execute("SELECT lo, hi, in_bhash, out_bhash FROM vranges WHERE hi > ? AND hi < ? AND hi <= ? "
                                  "AND out_bhash != ''", (btop - REORG_AUTO_MAX_DEPTH, TIP_FROM, top - REORG_AUTO_MAX_DEPTH)).fetchall()
            tips, bad, empty = {}, [], set()

            def tipof(h):
                # a zero-length state is a torn write after a power loss (prep replays over it, round 5): not compared
                if h not in tips:
                    try:
                        z = os.path.getsize(os.path.join(_state_dir_for(h), f"state_{h}.json")) == 0
                    except OSError:
                        z = False
                    tips[h] = "EMPTY" if z else lz_state_tip(h, _state_dir_for(h))   # the files, not the fence
                if tips[h] == "EMPTY":
                    empty.add(h)
                return tips[h]

            def off(h, want):
                t = tipof(h)
                return t != "EMPTY" and t != str(want).lower()
            for r in rows:
                if off(int(r["hi"]), r["out_bhash"]) or (int(r["lo"]) > 1 and r["in_bhash"] and off(int(r["lo"]) - 1, r["in_bhash"])):
                    bad.append(int(r["hi"]))
            note = {"compared": len(rows), "empty_states": len(empty)}
            # D1: the two runs agree where both have a state (REORG.md §19). Its own key (`handover_alert`, which
            # hazync-lz-check-reorg pages on too), set while they differ and cleared as soon as they agree again: it
            # neither latches for ever nor blocks the latch of a verified range off prep's chain (review, LOW-MEDIUM 6)
            hv = _handover_check()
            had = c.execute("SELECT v FROM meta WHERE k='handover_alert'").fetchone()
            if hv is _UNKNOWN:
                note["handover"] = "not compared (a state missing or torn)"
            elif hv:
                note["handover"] = hv
                if not had:
                    c.execute("INSERT OR REPLACE INTO meta(k,v) VALUES('handover_alert',?)",
                              (json.dumps({"at": now, "height": _board_state_top(), "msg": hv}),))
                    c.commit()
                    print(f"[reorg] ALERT {hv}", flush=True)
            elif had:
                c.execute("DELETE FROM meta WHERE k='handover_alert'")
                c.commit()
                print("[reorg] the board pass and the tip run agree again: handover alert cleared", flush=True)
            if bad and not latched:
                latched = {"heights": sorted(set(bad))[:100], "count": len(bad), "at": now,
                           "msg": f"{len(bad)} verified range(s) are not on prep's chain now (from block {min(bad)}): "
                                  f"a reorg the board did not follow; REORG.md §11"}
                c.execute("INSERT OR REPLACE INTO meta(k,v) VALUES('reorg_alert',?)", (json.dumps(latched),))
                c.commit()
                print(f"[reorg] ALERT {latched['msg']}", flush=True)
        else:
            note = {"compared": 0, "quiet": f"prep's out/REWIND is there ({rw_age:.0f} s): a rewind in progress"}
        c.execute("INSERT OR REPLACE INTO meta(k,v) VALUES('reorg_backstop_at',?)", (str(now),))
        # what this run did (round 5, LOW 4): a quiet run compared nothing, and the check must not say otherwise
        c.execute("INSERT OR REPLACE INTO meta(k,v) VALUES('reorg_backstop_note',?)", (json.dumps(note),))
        c.commit()
    finally:
        c.close()
    _reorg_alert["v"] = latched["msg"] if latched else None
    return latched


def _reorg_row(r):
    orph = json.loads(r["orphaned"] or "[]")
    return {"epoch": r["epoch"], "fork": r["fork"], "depth": r["depth"], "state": r["state"], "at": r["at"],
            "done_at": r["done_at"], "source": r["src"],
            # capped (review of P4, L3): /api/meta is every worker's pre-flight; the whole list is /api/reorg/<epoch>
            "orphaned": {"count": len(orph), "first": orph[0] if orph else None, "last": orph[-1] if orph else None},
            "detail": f"/api/reorg/{r['epoch']}"}


def reorg_meta():
    """/api/meta's `reorg`: the newest rewind, or None. Cached a few seconds (/api/meta is hit by every worker)."""
    def build():
        c = db()
        try:
            r = c.execute("SELECT * FROM reorgs ORDER BY epoch DESC LIMIT 1").fetchone()
        finally:
            c.close()
        return _reorg_row(r) if r else None
    return _single_flight("reorg:meta", REORG_META_TTL, build)


REORG_META_TTL = float(os.environ.get("REORG_META_TTL", "5"))


def tip_run_meta():
    """/api/meta's `tip_run` (D1, REORG.md §19), or None with one run: the handover height, the highest block each run
    serves a bundle for, and where the tip run's stores are (its PREP_TIP.json: height and age, for the stall check)."""
    if not TIP_FROM:
        return None
    def build():
        pt = None
        try:
            st = os.stat(os.path.join(TIP_STATE_DIR, "PREP_TIP.json"))
            with open(os.path.join(TIP_STATE_DIR, "PREP_TIP.json")) as f:
                pt = {"height": int(json.load(f)["height"]), "age_s": round(time.time() - st.st_mtime)}
        except (OSError, ValueError, KeyError, TypeError):
            pass
        hi = _servable_high()
        return {"from": TIP_FROM, "servable_high": hi if hi is not None and hi >= TIP_FROM else None,
                "board_servable_high": _board_servable_high(), "prep_tip": pt, "claim_first": TIP_CLAIM_FIRST,
                "fences": _marker_fences()}
    return _single_flight("tiprun:meta", REORG_META_TTL, build)


def reorg_detail(epoch):
    """/api/reorg/<epoch>: one rewind in full (every orphaned block, the node's new ones, what moved)."""
    c = db()
    try:
        r = c.execute("SELECT * FROM reorgs WHERE epoch=?", (epoch,)).fetchone()
    finally:
        c.close()
    if not r:
        return 404, {"error": "no such reorg"}
    d = _reorg_row(r)
    d.update(orphaned=json.loads(r["orphaned"] or "[]"), new=json.loads(r["new"] or "[]"),
             moved=json.loads(r["moved"] or "{}"), fork_hash=r["fork_hash"])
    return 200, d


def reorg_loop():
    while True:
        try:
            reorg_poll()
        except Exception as e:                      # noqa: BLE001 -- never let this thread die
            print(f"[reorg] poll failed, will retry: {e!r}", flush=True)
        # the backstop on its own (round 4, M2): a poll that keeps failing must not silence it, and its heartbeat
        # (meta reorg_backstop_at) going stale is what hazync-lz-check-reorg pages on when it cannot run at all
        if time.time() - _backstop_at[0] >= REORG_BACKSTOP_S:
            _backstop_at[0] = time.time()
            try:
                reorg_backstop()
            except Exception as e:                  # noqa: BLE001
                print(f"[reorg] backstop failed, will retry: {e!r}", flush=True)
        time.sleep(REORG_POLL_S)


def _tree_node(lo, hi):
    """True if [lo..hi] is a node of the canonical fold tree.

    Width must be a power of two and the range must be ALIGNED to its own width (blocks are numbered
    from 1, so [1..2] and [3..4] are nodes; [2..3] is not). This is what makes folding converge.
    """
    w = hi - lo + 1
    return w > 0 and (w & (w - 1)) == 0 and (lo - 1) % w == 0

def foldable(limit=FOLDABLE_DEFAULT):
    """Sibling pairs of the canonical fold tree whose parent does not exist yet (#37).

    THIS USED TO OFFER ANY ADJACENT PAIR, AND THAT DOES NOT CONVERGE. Every fold produces a range that
    immediately becomes a new operand, so "any adjacent pair whose exact span is missing" wanders into
    every (start, width) combination instead of building a tree. Measured on the live board before this
    was fixed: **581 folds covering 96 blocks**, where a tree needs 95 — 486 of them redundant, and the
    widths produced were 8 ranges of width 2, 8 of width 3, 8 of width 4 … which is O(n^2) by
    inspection. Every one of those proofs is VALID; they are just work nobody needed.

    So: only two aligned siblings of equal width may fold, and their parent is the next node up. That
    is N-1 folds for N blocks, at log depth, which is what the design assumed all along.

    Still unallocated and still advisory — several candidates are returned so concurrent workers spread
    out, and a duplicate fold is discarded as already proven. Cheap waste is fine; unbounded waste is
    not.

    NOTHING AT OR BELOW THE SPINE'S HEAD. The spine absorbs from hi+1 upward, so a node that starts at
    or below its head can never be absorbed, and the spine already proves every block it covers from
    genesis. Offering lowest-first without this floor pointed every folder at exactly that region.
    Measured on the live board, 2026-09-11: two cards folding bought the spine nothing, 228 blocks/hr
    against 230 without them. The pairs on offer sat at or behind the spine (a 128-block node finished
    85 blocks behind it), and where folders and spine met, the spine reached N+1 before (N+1, N+2) was
    folded on 92 of 93 steps. With the floor, folding starts just above the spine and runs ahead of it.
    """
    head = spine_head()
    try:
        floor = int(head.get("hi", 0)) if head else 0
    except (TypeError, ValueError, AttributeError):
        floor = 0
    claimed = live_fold_claims()          # #333: pairs another folder holds for the next minute
    with _lock:
        c = db()
        rows = c.execute("SELECT id, lo, hi FROM vranges ORDER BY lo").fetchall()
        c.close()
    starts, have = {}, set()
    for r in rows:
        starts.setdefault(r["lo"], []).append(r)
        have.add((r["lo"], r["hi"]))
    out = []
    for r in rows:
        lo, hi = r["lo"], r["hi"]
        if lo <= floor:
            continue                      # at or below the spine: it can never absorb this node
        if not _tree_node(lo, hi):
            continue                      # not a tree node — folding from it does not converge
        _e = handover_era()
        if _e == "post" and lo <= LZ_HANDOVER_AT:
            continue                      # handover: this host's image cannot join the predecessor's receipts
        w = hi - lo + 1
        if ((lo - 1) // w) % 2 != 0:
            continue                      # right-hand sibling; its left partner drives the fold
        for s in starts.get(hi + 1, ()):
            if s["hi"] - s["lo"] + 1 != w:
                continue                  # siblings must be the same width
            if _e == "pre" and s["hi"] >= LZ_HANDOVER_AT:
                continue                  # handover: nothing at or above H is the predecessor's to fold
            if (lo, s["hi"]) in have:
                continue                  # parent already exists
            res = str(lo) if lo == s["hi"] else f"{lo}-{s['hi']}"
            if res in claimed:
                continue                  # #333: another folder holds this pair; it is offered again when that lapses
            out.append({"left": r["id"], "right": s["id"], "lo": lo, "hi": s["hi"], "result": res})
            if len(out) >= limit:
                return out
    return out

_fold_lock = threading.Lock()
_fold_claims = {}       # #333: result id -> {"pubkey", "handle", "nonce", "lo", "hi", "at"}. In memory on purpose.
_proven_keys = set()    # keys seen with verified work. Only ever grows, so a hit never needs the database again.


def _prune_fold_claims(now):
    """Drop fold claims older than FOLD_CLAIM_TTL. Caller holds _fold_lock."""
    for k in [k for k, v in _fold_claims.items() if now - v["at"] >= FOLD_CLAIM_TTL]:
        del _fold_claims[k]


def live_fold_claims(now=None):
    """{result: claim} for fold claims inside FOLD_CLAIM_TTL.

    Kept in memory, not in the database: a claim lives for a minute, and a restart that forgets them only means a
    minute of the old behaviour (folders may pick the same pair), never a wrong board. Empty under the --control
    switch, so the tests can show that hiding claimed pairs is what they measure."""
    now = time.time() if now is None else now
    with _fold_lock:
        _prune_fold_claims(now)
        return {} if _CONTROL_FOLD_CLAIMS_IGNORED else dict(_fold_claims)


def release_fold_claim(rid):
    """A verified fold ends its claim at once, so the board does not show it for the rest of the minute."""
    with _fold_lock:
        _fold_claims.pop(rid, None)


def key_has_proven_work(pk):
    """True if `pk` has at least one verified submission: a proof, a fold or a spine step.

    #333: only such a key may hold fold claims. Keys cost nothing to make and a claim hides a pair from every other
    folder, so without this a handful of throwaway keys could claim every candidate once a minute and starve
    folding. A real proof per key is the price of that. A key without one still folds exactly as before, unclaimed.
    A key that has just rotated (#113) counts from its own first verified work, not its old key's."""
    if pk in _proven_keys:
        return True
    c = db()
    try:
        hit = c.execute("SELECT 1 FROM submissions WHERE pubkey=? AND verified=1 LIMIT 1", (pk,)).fetchone()
    finally:
        c.close()
    if hit:
        _proven_keys.add(pk)
    return bool(hit)


def spine_lease(body):
    """Take or renew the anchor lease (POST /api/spinelease). One key holds it at a time, so only one worker extends the
    spine and the others fold instead of racing it for the same next piece (two anchors cost twice the card time and
    move the spine no faster: the board keeps only the first to land).

    Signed by its key over `spinelease:<ts>`. A replay inside BEAT_SKEW can only renew the holder's own lease. The holder
    asking again renews it; anyone else gets 409 with who holds it and until when. `release: true` from the holder
    gives it up. The lease is advisory: submit_spine does not look at it."""
    pk = str(body.get("pubkey", ""))
    handle = clean_handle(body.get("handle"), handle_cap(pk))
    if handle_refused(handle, pk): return 400, {"error": "that handle is reserved — please pick another"}
    if HAVE_ED and not is_hex(pk, 32): return 400, {"error": "pubkey must be 32-byte hex (ed25519)"}
    try:
        ts = int(body.get("ts"))
    except (TypeError, ValueError):
        return 400, {"error": "an anchor lease needs an integer ts (unix seconds)"}
    now = time.time()
    if abs(now - ts) > BEAT_SKEW:
        return 400, {"error": f"anchor lease timestamp outside +/-{BEAT_SKEW}s — check your clock"}
    release = bool(body.get("release"))
    msg = f"spinelease:{'release:' if release else ''}{ts}"
    if not verify_sig(pk, str(body.get("sig") or ""), msg.encode()):
        return 403, {"error": "the anchor lease signature does not match that pubkey"}
    with _spine_lease_lock:
        cur = _spine_lease
        live = bool(cur) and cur["until"] > now
        if release:
            if live and cur["pubkey"] == pk:
                _spine_lease.clear()
            return 200, {"ok": True, "released": True}
        if live and cur["pubkey"] != pk and not _CONTROL_SPINE_LEASE_IGNORED:
            return 409, {"error": f"another worker is anchoring ('{cur['handle']}'); fold instead",
                         "holder": cur["handle"], "until": int(cur["until"]), "held": False}
        since = cur["since"] if live and cur["pubkey"] == pk else now
        _spine_lease.clear()
        _spine_lease.update(pubkey=pk, handle=handle, until=now + SPINE_LEASE_TTL, since=since)
        return 200, {"ok": True, "held": True, "until": int(now + SPINE_LEASE_TTL), "ttl": SPINE_LEASE_TTL}


def spine_lease_view():
    """The live anchor lease for GET /api/spinelease: who holds it and until when, or {"held": false}."""
    now = time.time()
    with _spine_lease_lock:
        cur = dict(_spine_lease)
    if not cur or cur["until"] <= now:
        return {"held": False, "ttl": SPINE_LEASE_TTL}
    return {"held": True, "holder": cur["handle"], "since": int(cur["since"]), "until": int(cur["until"]),
            "ttl": SPINE_LEASE_TTL}


def fold_claim(body):
    """Reserve one foldable pair for FOLD_CLAIM_TTL seconds (#333). Advisory, like a block claim.

    `submit` still accepts a valid fold from anyone, claimed or not, so a bug here can waste effort but never refuse
    good work. What a claim does is hide the pair from `GET /api/foldable`, so the other folders pick something else
    instead of folding the same pair and losing the race at submit.

    Signed by its key over `foldclaim:<result>:<nonce>:<ts>`, and only a key with proven work may hold one
    (key_has_proven_work), at most FOLD_CLAIM_CAP at a time. The holder asking again, such as a retry after a lost
    response (#268), gets its claim back with the time it has left; a claim is never extended."""
    pk = str(body.get("pubkey", ""))
    rid = str(body.get("result", ""))
    handle = clean_handle(body.get("handle"), handle_cap(pk))
    if handle_refused(handle, pk): return 400, {"error": "that handle is reserved — please pick another"}
    if HAVE_ED and not is_hex(pk, 32): return 400, {"error": "pubkey must be 32-byte hex (ed25519)"}
    nonce = str(body.get("nonce") or "")[:64]
    if not nonce:
        return 400, {"error": "a fold claim needs a nonce"}
    try:
        ts = int(body.get("ts"))
    except (TypeError, ValueError):
        return 400, {"error": "a fold claim needs an integer ts (unix seconds)"}
    now = time.time()
    if abs(now - ts) > BEAT_SKEW:
        return 400, {"error": f"fold claim timestamp outside +/-{BEAT_SKEW}s — check your clock"}
    rng = parse_any_range(rid)
    if not rng or rng[1] <= rng[0] or not _tree_node(rng[0], rng[1]):
        return 400, {"error": "result must be the fold of two sibling ranges, as offered by /api/foldable"}
    if not verify_sig(pk, str(body.get("sig") or ""), f"foldclaim:{rid}:{nonce}:{ts}".encode()):
        return 403, {"error": "the fold claim signature does not match that pubkey"}
    if not key_has_proven_work(pk):
        return 403, {"error": "fold claims are for keys with proven work on the board: fold unclaimed, or prove a "
                              "block first", "unproven": True}
    with _lock:
        c = db()
        r = c.execute("SELECT status FROM ranges WHERE id=?", (rid,)).fetchone()
        c.close()
    if r and r["status"] == "verified":
        return 409, {"error": "already proven", "result": rid}
    with _fold_lock:
        _prune_fold_claims(now)
        cur = _fold_claims.get(rid)
        if cur and cur["pubkey"] == pk:
            left = max(0, int(FOLD_CLAIM_TTL - (now - cur["at"])))
            return 200, {"ok": True, "result": rid, "ttl": FOLD_CLAIM_TTL, "expires_in": left}
        if cur and not _CONTROL_FOLD_CLAIMS_IGNORED:
            return 409, {"error": "another worker is folding this pair", "result": rid,
                         "expires_in": max(0, int(FOLD_CLAIM_TTL - (now - cur["at"])))}
        held = sum(1 for v in _fold_claims.values() if v["pubkey"] == pk)
        if FOLD_CLAIM_CAP > 0 and held >= FOLD_CLAIM_CAP and not _CONTROL_FOLD_CLAIMS_IGNORED:
            return 429, {"error": f"this key already holds {held} fold claims (at most {FOLD_CLAIM_CAP}): finish one, "
                                  f"or fold this pair unclaimed", "open_fold_claims": held, "max": FOLD_CLAIM_CAP}
        _fold_claims[rid] = {"pubkey": pk, "handle": handle, "nonce": nonce, "lo": rng[0], "hi": rng[1], "at": now}
    return 200, {"ok": True, "result": rid, "ttl": FOLD_CLAIM_TTL, "expires_in": FOLD_CLAIM_TTL}


FRONTIER_TTL = float(os.environ.get("FRONTIER_CACHE_TTL", "2"))
# #339: how long before a frontier snapshot a verified cover must have been recorded for claim() and state() to read
# "it covers frontier+1 and the frontier is not past it" as a cover that cannot seam. A younger one may seam and simply
# not be in the snapshot yet. The slack also covers a submit that stamps vranges.ts a moment before it commits.
FRONTIER_SETTLE = float(os.environ.get("FRONTIER_SETTLE", "30"))
# #324: how far past its TTL a background-refreshed entry may still be served. Beyond this the caller
# rebuilds in line, so a refresh that keeps failing surfaces as an error instead of an ever-older board.
CACHE_MAX_STALE = float(os.environ.get("CACHE_MAX_STALE", "60"))
_sf_lock = threading.Lock()
_sf = {}            # key -> {"t": ts, "v": value} and key+":busy" -> threading.Event while recomputing


_sf_gen = [0]       # bumped by a reorg rewind: a value computed before it is not stored after it (review of P4, L2)


def _sf_store(key, fn):
    g = _sf_gen[0]
    v = fn()
    with _sf_lock:
        if g == _sf_gen[0]:
            _sf[key] = {"t": time.time(), "v": v}
    return v


def _sf_refresh(key, fn, ev):
    """The background half of `_single_flight(background=True)`. It always releases the busy flag, so one
    failed rebuild cannot leave the entry marked as refreshing for ever."""
    try:
        _sf_store(key, fn)
    except Exception as ex:
        print(f"[cache] background refresh of {key} failed, serving the previous value: {ex!r}",
              file=sys.stderr, flush=True)
    finally:
        with _sf_lock:
            _sf.pop(key + ":busy", None)
        ev.set()


def _single_flight(key, ttl, fn, background=False):
    """#265: a TTL cache that recomputes on ONE thread. While a recompute is running, other callers get
    the previous value (stale-while-revalidate); only a cold start makes them wait for the first value.
    A plain TTL cache stampedes the moment a recompute takes longer than its TTL -- every request misses
    and recomputes, which is exactly what piled 148 threads onto the coordinator.

    #324: that still left ONE caller paying: the one that found the entry stale ran the rebuild itself.
    /api/state takes ~3.5 s to rebuild against a 1.5 s TTL, so on 2026-09-14 one board request in every
    ~5.5 s waited 3.4-4.4 s, and nginx queued every visitor behind it. With `background`, that caller
    also gets the previous value and the rebuild runs on its own thread. A cold start, or an entry more
    than CACHE_MAX_STALE past its TTL, still rebuilds in line."""
    now = time.time()
    with _sf_lock:
        e = _sf.get(key)
        if e is not None and now - e["t"] < ttl:
            return e["v"]
        ev = _sf.get(key + ":busy")
        leader = ev is None
        if leader:
            ev = _sf[key + ":busy"] = threading.Event()
    if not leader:
        if e is not None:
            return e["v"]
        ev.wait(timeout=60)
        with _sf_lock:
            e = _sf.get(key)
        if e is not None:
            return e["v"]
    if background and e is not None and now - e["t"] < ttl + CACHE_MAX_STALE:
        try:
            threading.Thread(target=_sf_refresh, args=(key, fn, ev), daemon=True, name="sf:" + key).start()
            return e["v"]
        except RuntimeError:
            pass                     # no thread to spare: rebuild in line below, as before #324
    try:
        return _sf_store(key, fn)
    finally:
        if leader:
            with _sf_lock:
                _sf.pop(key + ":busy", None)
            ev.set()


def _frontier_snapshot():
    """#339: the cached frontier walk as (taken_at, chain), `taken_at` being when its read of vranges BEGAN.

    A cached frontier can be behind the database, and a caller that sets it against something it reads fresh has to
    know by how much. claim() and state() both made that comparison without knowing, so a block verified after the
    snapshot looked like a cover that cannot seam. See _cover_settled."""
    return _single_flight("frontier_chain", FRONTIER_TTL, lambda: (time.time(), _frontier_chain()))


def _frontier_chain_cached():
    """#265: the frontier walk for DISPLAY and pre-flight callers only (frontier_hi -> /api/meta, which every
    worker hits; frontier_proof -> state). It loads all of vranges, so it is single-flight with a short TTL,
    and invalidated whenever this server writes vranges. `_frontier_chain` itself stays uncached: it is the
    S1/F1/H9 trust boundary that seam_fuzz drives directly, and a cache there would answer for other data."""
    return _frontier_snapshot()[1]


def _frontier_invalidate():
    with _sf_lock:
        _sf.pop("frontier_chain", None)


def _cover_settled(c, n, taken_at):
    """#339: had the frontier snapshot taken at `taken_at` already seen every verified range covering block `n`?

    Only then does "a verified range covers frontier+1 and the frontier is not past it" mean the cover cannot seam
    (#281). A cover recorded later may seam perfectly and just not be in the snapshot yet."""
    return c.execute("SELECT 1 FROM vranges WHERE lo <= ? AND hi >= ? AND COALESCE(ts, 0) > ? LIMIT 1",
                     (n, n, taken_at - FRONTIER_SETTLE)).fetchone() is None


def _frontier_chain():
    """Select the MOST-WORK genesis-anchored chain (Bitcoin's rule), not merely the tallest one.

    Verified ranges form a DAG — a valid seam requires `b.lo == a.hi + 1`, so `lo` strictly increases —
    and among EVERY genesis-anchored, seam-continuous, height-contiguous chain we pick the one with the
    greatest cumulative `range_work`. This is what stops a party who can *prove* a longer LOW-difficulty
    genesis fork from shadowing the real chain: a taller fork with less total work loses, exactly as in
    Bitcoin. (Greatest-hi — the previous rule, itself the fix for the single-block-at-a-boundary stall —
    is subsumed: on the honest chain more blocks means more work; only a fork makes the two rules differ.)

    A seam binds the FULL boundary — tip-hash linkage (`b.in_tip == a.out_tip`) AND UTXO/difficulty/MTP
    continuity (`b.in_bhash == a.out_bhash`, S1/F1) AND height contiguity (`b.lo == a.hi + 1`, H9). The
    genesis-connecting range's in-boundary is pinned by `verify-any` (assert_genesis_in_boundary), so a
    genesis anchor means `in_tip == GENESIS_TIP` and `lo == 1`. Returns (hi, tip_hash, cum_work, leaves).
    """
    c = db()
    rows = [dict(r) for r in c.execute(
        "SELECT lo,hi,in_tip,out_tip,out_leaves,range_work,in_bhash,out_bhash "
        "FROM vranges ORDER BY lo, ts").fetchall()]  # F2: deterministic order; lo-asc is a topo order
    c.close()
    def rwork(r):
        try: return int(r["range_work"] or 0)
        except Exception: return 0
    # predecessors indexed by their out-boundary tip, for O(1) seam lookup
    by_out = {}
    for i, r in enumerate(rows):
        r["_i"] = i
        by_out.setdefault(r["out_tip"], []).append(r)
    # DP in lo order (a seam strictly increases lo, so predecessors are processed first): best[_i] = the
    # max cumulative range_work of any genesis-anchored seam-chain ending at that range (absent => the
    # range is not reachable from genesis and can never be the frontier).
    best = {}
    frontier = (0, GENESIS_TIP, 0, 0)   # (hi, tip_hash, cum_work, leaves) — empty until a genesis chain lands
    for r in rows:
        if not r["in_bhash"]:
            continue  # F3: no boundary digest (pre-migration / NULL) — not chainable
        if is_genesis_anchored(r["in_tip"], r["lo"]):
            cw = rwork(r)                      # genesis-anchored: verify-any pinned its full in-boundary (H9 lo==1)
        else:
            best_pred = None
            for p in by_out.get(r["in_tip"], ()):            # tip-hash linkage
                if (str(p["out_bhash"]) == str(r["in_bhash"])  # S1/F1: full-boundary continuity
                        and p["hi"] + 1 == r["lo"]             # H9: height contiguity
                        and p["_i"] in best):                 # predecessor reachable from genesis
                    pw = best[p["_i"]]
                    if best_pred is None or pw > best_pred:
                        best_pred = pw
            if best_pred is None:
                continue  # no genesis-anchored seam-chain reaches this range
            cw = best_pred + rwork(r)
        best[r["_i"]] = cw
        if cw > frontier[2] or (cw == frontier[2] and r["hi"] > frontier[0]):
            frontier = (r["hi"], r["out_tip"], cw, r["out_leaves"] or 0)
    return frontier

def frontier_hi():
    """Highest block covered by a contiguous, boundary-continuous chain of verified ranges from genesis."""
    return _frontier_chain_cached()[0]

def proven_count():
    """Distinct blocks covered by any verified range. A single block can legitimately be verified both
    inside an aligned range (e.g. 0-999) and as a standalone single-block range (500); a naive
    SUM(hi-lo+1) would count it twice and inflate the headline number/percentage. Merge the intervals
    so each height counts once. vranges are RANGE_SIZE-coarse (+ a few singles), so this stays cheap."""
    c = db()
    rows = c.execute("SELECT lo,hi FROM vranges").fetchall()
    c.close()
    total, cur_lo, cur_hi = 0, None, None
    for lo, hi in sorted((r["lo"], r["hi"]) for r in rows):
        if cur_hi is None or lo > cur_hi + 1:
            if cur_hi is not None: total += cur_hi - cur_lo + 1
            cur_lo, cur_hi = lo, hi
        else:
            cur_hi = max(cur_hi, hi)
    if cur_hi is not None: total += cur_hi - cur_lo + 1
    return total

def fold_spans(c):
    """Every verified range that was MADE BY FOLDING, in submission order, as (lo, hi) spans.

    One walk, one definition, two callers: `folded_count` (how much of the chain has been folded) and
    `build_vranges` (which rows to flag so a client need not guess). Before this each caller invented
    its own test and they disagreed -- the block map called any wide range a fold, which credits the
    #281 overlap ranges with 250 blocks that were proved outright, not folded.

    ⛔ ORDER IS LOAD-BEARING. `is_fold_seam` asks what was ALREADY VERIFIED when a range arrived, so
    the walk must be in `ts` order. /api/vranges is served ORDER BY lo, and computing this from that
    payload yields ZERO folds -- a fold's children sort after it, so every seam test fails. That is why
    the flag is published rather than left to the client to work out.
    """
    by_start, ends_at, spans = {}, {}, []
    for r in c.execute("SELECT id,lo,hi FROM vranges ORDER BY ts ASC, rowid ASC"):
        lo, hi = r["lo"], r["hi"]
        if hi > lo and is_fold_seam(lo, hi, by_start, ends_at):
            spans.append((r["id"], lo, hi))
        ends_at.setdefault(lo, set()).add(hi)
        if by_start.get(lo, -1) < hi:
            by_start[lo] = hi
    return spans

def folded_count():
    """Distinct blocks inside at least one range that was made by folding.

    BLOCKS, not fold operations. The leaderboard's `folded` column counts operations (8,393 today);
    the home page states a percentage of the chain, so it needs the 9,854 blocks those operations
    cover. Merged the same way as `proven_count`, because a block is folded into several nodes as the
    tree deepens and must count once.

    Measured on the live board: 0.146s over 54,667 rows, and `state()` is cached.
    """
    c = db()
    spans = [(lo, hi) for _id, lo, hi in fold_spans(c)]
    c.close()
    total, cur_lo, cur_hi = 0, None, None
    for lo, hi in sorted(spans):
        if cur_hi is None or lo > cur_hi + 1:
            if cur_hi is not None: total += cur_hi - cur_lo + 1
            cur_lo, cur_hi = lo, hi
        else:
            cur_hi = max(cur_hi, hi)
    if cur_hi is not None: total += cur_hi - cur_lo + 1
    return total

def is_fold_seam(lo, hi, by_start, ends_at):
    """Was [lo..hi] made by FOLDING two ranges that were already verified, or by proving it outright?

    Both shapes are legitimate and the submit gate says so in as many words: a range either covers
    fresh territory, or is exactly tiled by ranges already on the board. Only the second is a fold, and
    until now the leaderboard could not tell them apart — so a fold was credited as if its blocks had
    been proven by whoever folded them, and the columns summed to more chain than exists.

    `fold-range` is BINARY — [lo..m] + [m+1..hi] — so the test is exact rather than heuristic: does some
    earlier range start at `lo` and end at an `m` whose successor range ends exactly at `hi`. Measured
    against a slower rule that asks whether strictly-narrower earlier ranges tile the span at all: same
    verdict on every row, 0.18s instead of minutes.

    It matters for seven ranges today, all of them from the #281 overlap: bip-448's five that broke new
    ground with bad bounds, and the two G H O S T proved to repair the frontier over blocks that already
    looked covered. Calling those folds would take ~250 blocks of real proving off two people."""
    for m in ends_at.get(lo, ()):               # earlier ranges [lo..m]
        if by_start.get(m + 1) == hi:           # and an earlier [m+1..hi] meeting it at the seam
            return True
    return False

def contributions_by_pubkey():
    """Per-contributor work, split by KIND: proved / folded / anchored.

    `blocks` alone was never the full story and quietly overstated itself. It counted distinct blocks
    covered by ANY range someone submitted, so folding a wide range credited the folder with blocks
    other people proved: measured on the live board, the columns summed to 43,868 against 42,711 blocks
    actually proven — 1,157 counted twice, once for the prover and once for the folder. Splitting the
    kinds stops that, and gives folding and anchoring their own numbers instead of dissolving them into
    somebody else's.

    ⚠ The proved column still does not SUM to the headline, and should not be made to. Two people can
    prove the same block: during the #281 overlap repair, G H O S T re-proved [30051..30100] and
    [30101..30149] over bounds bip-448 had already covered, so the columns run exactly 99 blocks above
    `proven` today. Both did that work. What was wrong before was crediting a FOLDER with blocks someone
    else proved; genuine duplicate proving is not the same thing and is not hidden here.

    ANCHORING counts spine absorptions. It deliberately adds no blocks: an absorption covers nothing
    new, it re-expresses blocks already proven as one checkable file. That is why it could never be
    folded into `blocks` without inflating the headline, and why it needs a column of its own — the
    open question the spine-write comment records.

    Keyed by RESOLVED pubkey (#113), so a rotated key's work lands on its current head.

    The resolve has to happen BEFORE the sort, and that is the whole subtlety. Two keys belonging to
    the same person interleave — the old box proved 100-199 and the new one 150-249 — so summing their
    separately-merged totals would count 150-199 twice and hand a rotation a phantom bonus. Merging is
    only overlap-safe over a single ordered sequence, so the merged identity must be re-sorted as one."""
    rmap = rotation_map()
    c = db()
    # ts order, because "already verified when this arrived" is what separates a fold from a proof.
    vr = c.execute("SELECT pubkey,lo,hi FROM vranges ORDER BY ts ASC, rowid ASC").fetchall()
    spine = c.execute("SELECT pubkey FROM submissions WHERE range_id LIKE 'spine:1-%'").fetchall()
    # REORG §7 / §14 decision 3: a block proved and then orphaned by a reorg keeps its credit (a real block the board
    # asked for), counted apart as `orphaned`. One per (epoch, block): the new chain's block at that height is another.
    try:
        orph = c.execute("SELECT pubkey,lo,hi,epoch FROM vranges_orphaned").fetchall()
    except sqlite3.OperationalError:
        orph = []
    c.close()

    folded, anchored, by_start, ends_at, rows = {}, {}, {}, {}, []
    for r in vr:
        lo, hi = r["lo"], r["hi"]
        if hi > lo and is_fold_seam(lo, hi, by_start, ends_at):
            pk = resolve_pubkey(r["pubkey"], rmap)
            folded[pk] = folded.get(pk, 0) + 1
        else:
            rows.append(r)                      # a proof: its blocks count toward `proved`
        ends_at.setdefault(lo, set()).add(hi)
        if by_start.get(lo, -1) < hi:
            by_start[lo] = hi
    for s in spine:
        pk = resolve_pubkey(s["pubkey"], rmap)
        anchored[pk] = anchored.get(pk, 0) + 1
    items = sorted((resolve_pubkey(r["pubkey"], rmap), r["lo"], r["hi"]) for r in rows)
    out, cur_pk, cur_lo, cur_hi = {}, None, None, None
    for pk, lo, hi in items:
        if pk != cur_pk:
            if cur_hi is not None: out[cur_pk] = out.get(cur_pk, 0) + (cur_hi - cur_lo + 1)
            cur_pk, cur_lo, cur_hi = pk, lo, hi
            continue
        if lo > cur_hi + 1:
            out[cur_pk] = out.get(cur_pk, 0) + (cur_hi - cur_lo + 1)
            cur_lo, cur_hi = lo, hi
        else:
            cur_hi = max(cur_hi, hi)
    if cur_hi is not None: out[cur_pk] = out.get(cur_pk, 0) + (cur_hi - cur_lo + 1)
    orphaned, seen = {}, set()
    for r in orph:
        pk = resolve_pubkey(r["pubkey"], rmap)
        if r["lo"] == r["hi"] and (pk, r["epoch"], r["lo"]) not in seen:   # a proof; a wide row is a fold
            seen.add((pk, r["epoch"], r["lo"]))
            orphaned[pk] = orphaned.get(pk, 0) + 1
    # `proved` keeps the orphaned blocks (the credit is kept), `orphaned` says how many of them there are
    return {pk: {"proved": out.get(pk, 0) + orphaned.get(pk, 0), "folded": folded.get(pk, 0),
                 "anchored": anchored.get(pk, 0), "orphaned": orphaned.get(pk, 0)}
            for pk in set(out) | set(folded) | set(anchored) | set(orphaned)}

def frontier_proof():
    """The genesis-anchored frontier as a chain-state (the real committed proof output the hero panel
    shows). Empty (height 0) until the first genesis-anchored proof lands."""
    hi, tip_hash, cum_work, leaves = _frontier_chain_cached()
    return {"height": hi, "tip_hash": tip_hash, "cum_work": cum_work, "leaves": leaves}

def timeline(fr, segs=240):
    """Whole-chain genesis→tip strip, bucketed into `segs` segments (bounded payload at any chain size).

    Each segment reports the strongest status of the blocks it covers:
      'frontier' — inside the contiguous genesis-anchored frontier (solid green, done + chained)
      'ahead'    — verified but past the frontier (out-of-order proof, not yet connected to genesis)
      'claimed'  — someone is proving it right now
      'open'     — nobody on it
    Returns {segs, per_seg (bytes 0=open/1=claimed/2=ahead/3=frontier), frontier_seg}.
    """
    per = bytearray(segs)  # 0 open
    _tip = chain_tip()
    bps = _tip / segs if segs else _tip
    c = db()
    vr = c.execute("SELECT lo,hi FROM vranges").fetchall()
    cl = c.execute("SELECT lo,hi FROM ranges WHERE status='claimed'").fetchall()
    c.close()
    def mark(lo, hi, val):
        s0 = int(lo / bps); s1 = min(segs - 1, int(hi / bps))
        for s in range(max(0, s0), s1 + 1):
            if per[s] < val: per[s] = val
    for r in cl: mark(r["lo"], r["hi"], 1)          # claimed
    for r in vr: mark(r["lo"], r["hi"], 2)          # verified (ahead)
    fr_seg = int(fr / bps) if bps else 0
    if fr > 0:                                       # fr==0 means nothing proven — no green
        for s in range(min(fr_seg + 1, segs)):       # contiguous frontier overrides to solid green
            if s * bps <= fr: per[s] = 3
    return {"segs": segs, "per_seg": list(per), "frontier_seg": fr_seg}

def build_vranges(c, blk):
    """The full verified-range index, so a client can browse or search ANY block, not just the frontier
    window. Extracted from state() so /api/state and /api/vranges cannot drift into two answers."""
    # Which rows are folds can only be decided in ts order (see fold_spans), and this is served in lo
    # order -- so the answer is computed here and published. `fold` is emitted only when true: it is
    # ~8k of 55k rows, and a false on every row would add a quarter of a megabyte to a 4 MB payload.
    folds = {rid for rid, _lo, _hi in fold_spans(c)}
    out = []
    for r in c.execute("SELECT id,lo,hi,handle,pubkey FROM vranges ORDER BY lo"):
        v = dict(lo=r["lo"], hi=r["hi"],
                 handle=(r["handle"] if (r["pubkey"] or "").lower() not in blk else "[removed]"))
        if r["id"] in folds:
            v["fold"] = 1
        if os.path.exists(os.path.join(PROOFS_DIR, f"proof_{r['id']}.bin")):
            v["proof"] = f"/api/proof/{r['id']}"      # downloadable receipt, re-verifiable by anyone
        out.append(v)
    return out

def spine_absorption(n):
    """How block `n` entered the spine: in one wide fold, or one block at a time.

    ⛔ WHY THIS EXISTS (hazync#486). The block panel reported "Folded: No fold on record" beside
    "Anchored: inside the single proof from block 1", which reads as a contradiction — a missing step
    in a pipeline — and prompted exactly that question from the operator. Both lines were correct and
    neither told the story.

    A block reaches the spine one of two ways. Normally the spine swallows a node of the FOLD TREE:
    `extend-spine` takes `[1..N] + [N+1..M]` for any M at the same cost, so a folded range moves the
    head M-N blocks for the price of one. When the fold tree has not reached that height there is no
    wide range to take, and `spine_chunks` falls back to the single-block path — one advance per
    block. That block genuinely has no fold record, and saying so without saying WHY makes a healthy
    fallback look like a fault.

    Measured on the live board 2026-09-23: the spine sat 12,622 blocks past the end of the folded
    region, so every block in that gap was absorbed individually at roughly one per 15 seconds.

    Returns the advance that absorbed `n` — its width, and the range it carried — or None.
    """
    c = db()
    try:
        rows = c.execute("SELECT range_id,handle FROM submissions"
                         " WHERE range_id LIKE 'spine:1-%' OR range_id LIKE 'reorg:%' ORDER BY ts ASC, rowid ASC").fetchall()
    finally:
        c.close()
    prev_hi, found = 0, None
    for r in rows:
        back = _reorg_spine_back(r["range_id"])
        if back is not None:         # a reorg set the spine back (REORG §7): what it absorbed above is gone
            prev_hi = min(prev_hi, back)
            if found and found["hi"] > back:
                found = None
            continue
        try:
            hi = int(r["range_id"].split("-", 1)[1])
        except (IndexError, ValueError):
            continue
        if hi <= prev_hi:
            continue                 # a re-advertised head or a lost race covers no new blocks
        if prev_hi < n <= hi:
            # ⚠ `lo` is the first block THIS advance carried, which is one past the previous head —
            # not the `lo` of the spine receipt, which is always 1.
            found = {"lo": prev_hi + 1, "hi": hi, "width": hi - prev_hi,
                     "handle": r["handle"], "folded_range": hi - prev_hi > 1}
        prev_hi = hi
    return found


def _reorg_spine_back(range_id):
    """The spine head a reorg's audit row (`reorg:<epoch>:spine-<hi>`) set the spine back to, or None for any other
    row."""
    if not range_id.startswith("reorg:"):
        return None
    try:
        return int(range_id.rsplit("spine-", 1)[1])
    except (IndexError, ValueError):
        return 0


def spine_segments():
    """Who absorbed each block into the spine, as runs of [lo..hi] by one contributor.

    Every absorption already writes a permanent row — `spine:1-<hi>`, with the absorbing pubkey and
    handle — so this invents nothing; it re-reads rows the coordinator has kept all along. The feed
    showed them (`recent` is the same table, `LIMIT 40`) but only for about as long as it took the
    next forty submissions to arrive, so the site could name who proved and who folded a block and
    then went silent on who anchored it — the step that actually made it checkable in one go.

    The spine only ever moves forward, so a row is exactly "this contributor took the head from where
    it was to <hi>", and the blocks in between are theirs. Consecutive rows by the same pubkey are one
    run, which is why this is a handful of segments rather than one entry per advance.

    ⛔ Keyed on PUBKEY, not handle. Two anonymous contributors both present as null and merging them
    would credit one person with the other's work; a rename mid-run would split it for no reason.

    A row at or below the head it already had covers no new blocks — a re-advertised head, or two
    submissions racing — and is skipped rather than emitted as an empty or backwards segment.

    ⛔ THE FIRST ROW IS THE ONE ASSUMPTION HERE. A row says the head reached <hi>; it does not say
    where it came from, so the earliest surviving row is taken to have started at block 1. If the log
    were ever truncated at the bottom, that assumption hands its contributor every block below their
    advance — one silent, plausible-looking, wrong segment. It cannot happen by ordinary operation
    (nothing deletes from `submissions`, and a re-baseline invalidates the spine receipt itself, so a
    rebuilt spine starts from 0 with a fresh log), but it is an assumption rather than a fact, so the
    first recorded advance is published as `first_advance_hi` for a caller that wants to check it
    rather than discovering the over-credit by reading a name that looks odd."""
    c = db()
    try:
        blk = blocked_pubkeys()      # the moderation list state() and recent apply, so handles agree
        rows = c.execute("SELECT range_id,pubkey,handle FROM submissions"
                         " WHERE range_id LIKE 'spine:1-%' OR range_id LIKE 'reorg:%' ORDER BY ts ASC, rowid ASC").fetchall()
    finally:
        c.close()
    segs, prev_hi, prev_pk, first_hi = [], 0, None, None
    for s in rows:
        back = _reorg_spine_back(s["range_id"])
        if back is not None:         # a reorg set the spine back (REORG §7): the segments above it are gone
            segs = [dict(g, hi=min(g["hi"], back)) for g in segs if g["lo"] <= back]
            prev_hi, prev_pk = min(prev_hi, back), (prev_pk if segs else None)
            continue
        try:
            hi = int(s["range_id"].split("-", 1)[1])
        except (IndexError, ValueError):
            continue                 # not a head this understands; skip rather than guess a height
        if hi <= prev_hi:
            continue
        pk = (s["pubkey"] or "").lower()
        if segs and pk == prev_pk:
            segs[-1]["hi"] = hi
            # Someone who names themselves partway through a run, or renames, is shown under the name
            # they use NOW — carrying the first row's handle would leave a run reading "anonymous"
            # under a contributor who has since said who they are.
            segs[-1]["handle"] = "[removed]" if pk in blk else s["handle"]
        else:
            segs.append({"lo": prev_hi + 1, "hi": hi,
                         "handle": "[removed]" if pk in blk else s["handle"]})
        if first_hi is None:
            first_hi = hi
        prev_hi, prev_pk = hi, pk
    return segs, first_hi

def vranges_cached():
    """Serialised /api/vranges with a TTL and an ETag, returned as (bytes, etag).

    This is ~99.9% of what /api/state used to ship (3,393,853 of 3,397,846 bytes at 38,507 entries) and
    it only changes when a range is verified — but the board polled it every 10 seconds, and it grows
    with the chain. Splitting it out takes the steady-state poll from ~313 KB gzipped to a few KB, and
    the ETag makes an unchanged index a 304 rather than a re-download.

    Single-flight, like state_cached (#265). It was a plain TTL cache, and on 2026-09-13 that took the
    board down for ~20 minutes: a rebuild had grown to ~25 s, so under ordinary traffic every request that
    arrived during one missed the cache and started its own. ~350 threads ended up rebuilding at once, each
    holding a connection, the -wal and a temp file, until the process hit its 1024 open files and nothing
    could open the database -- claims and submits included. Now one thread rebuilds and everyone else gets
    the previous index meanwhile; only a cold start waits."""
    def build():
        c = db()
        try:
            blk = blocked_pubkeys()      # same moderation list state() applies, so handles match exactly
            payload = {"vranges": build_vranges(c, blk), "range_size": RANGE_SIZE}
        finally:
            c.close()                    # explicitly: a connection must not depend on the GC to be released
        v = json.dumps(payload).encode()
        return v, '"' + hashlib.sha256(v).hexdigest()[:32] + '"'
    return _single_flight("vranges", VRANGES_TTL, build)

def _etag_matches(header, etag):
    """True when an If-None-Match header names this ETag, weak or strong.

    nginx gzips responses on the way out and turns the ETag into a WEAK one, `W/"..."`, and that is
    what a browser sends back. Comparing the raw header with the strong tag never matched, so every
    revalidation of /api/vranges re-downloaded the whole index. Measured 2026-09-13 through hazync.org:
    `W/"..."` answered 200 and 572 KB, the bare `"..."` answered 304."""
    if not header or not etag:
        return False
    want = etag[2:] if etag.startswith("W/") else etag
    for t in header.split(","):
        t = t.strip()
        if t == "*" or (t[2:] if t.startswith("W/") else t) == want:
            return True
    return False

def fold_ids_cached():
    """Ids of every verified range that is a FOLD (see fold_spans), cached like the index it is read from."""
    def build():
        c = db()
        try:
            return frozenset(rid for rid, _lo, _hi in fold_spans(c))
        finally:
            c.close()
    return _single_flight("fold:ids", VRANGES_TTL, build)

def known_handles_cached():
    """Every handle that has a verified range, moderation applied. Bounds the per-prover cache keys."""
    def build():
        c = db()
        try:
            blk = blocked_pubkeys()
            return frozenset(r["handle"] for r in c.execute("SELECT DISTINCT handle,pubkey FROM vranges")
                             if r["handle"] and (r["pubkey"] or "").lower() not in blk)
        finally:
            c.close()
    return _single_flight("handles", VRANGES_TTL, build)

def spine_segments_cached():
    return _single_flight("spine:segs:list", VRANGES_TTL, lambda: spine_segments()[0])

def block_status(prover=None):
    """Every block's furthest state, as runs, for the block map: [[lo, hi, status], ...] with 3 proven,
    4 folded and 5 anchored (the numbers blockmap.js already uses). A block in no run is open.

    The map used to build this from /api/vranges, every verified range with its handle (5.8 MB, 568 KB
    gzipped at 70k rows), on every load and every five minutes. Runs are a few thousand entries. Claims
    are not included: they change by the second and already ride on /api/state.

    With `prover`, only the ranges that prover PROVED -- not the folds they made -- so the map can light
    up one prover's blocks. A blocked contributor never matches."""
    tip = chain_tip()
    spine_hi = (spine_head() or {}).get("hi") or 0
    folds = fold_ids_cached()
    c = db()
    try:
        blk = blocked_pubkeys()
        if prover is None:
            rows = c.execute("SELECT id,lo,hi FROM vranges").fetchall()
        else:
            rows = [r for r in c.execute("SELECT id,lo,hi,pubkey FROM vranges WHERE handle=?", (prover,))
                    if (r["pubkey"] or "").lower() not in blk and r["id"] not in folds]
    finally:
        c.close()
    top = max([tip, spine_hi] + [r["hi"] for r in rows])
    st = bytearray(top + 1)
    # A fold outranks a single proof, and the genesis proof outranks both: proofs first, folds over them.
    for want_fold, code in ((False, b"\x03"), (True, b"\x04")):
        for r in rows:
            if (r["id"] in folds) == want_fold:
                lo, hi = max(1, r["lo"]), r["hi"]
                if hi >= lo:
                    st[lo:hi + 1] = code * (hi - lo + 1)
    if prover is None and spine_hi:
        st[1:spine_hi + 1] = b"\x05" * spine_hi
    runs = [[m.start(), m.end() - 1, m.group(1)[0]] for m in re.finditer(rb"([\x01-\xff])\1*", bytes(st))]
    return {"tip": tip, "spine_hi": spine_hi, "frontier": frontier_hi(), "prover": prover, "runs": runs}

def block_status_cached(prover=None):
    """(bytes, etag) for /api/blockstatus, single-flight like the index it replaces for the map."""
    def build():
        v = json.dumps(block_status(prover)).encode()
        return v, '"' + hashlib.sha256(v).hexdigest()[:32] + '"'
    # #324: background for the same reason as state_cached: the map's visitor must not wait on a rebuild.
    # ⚠ BLOCKSTATUS_TTL, not VRANGES_TTL: see the note where it is defined. This endpoint is 338 ms to
    # rebuild against ~25 s for the index that set the shared number.
    return _single_flight("blockstatus" if prover is None else "blockstatus:p:" + prover,
                          BLOCKSTATUS_TTL, build, background=True)

def _parse_price_bands(raw):
    """SPONSOR_PRICE_BANDS: a JSON list of [lo, hi, usd_per_block], heights inclusive, the price a WHOLE
    number of dollars. Set but unparseable, empty, a zero, negative or fractional price, a band starting
    below block 1, or two bands that overlap all mean unpriced (None), and nothing can be sponsored. Unset
    means SPONSOR_PRICE_BANDS_DEFAULT."""
    if not raw:
        return None
    try:
        bands = json.loads(raw)
        out = []
        for b in bands:
            lo, hi, sats = b
            if not all(isinstance(v, int) and not isinstance(v, bool) for v in (lo, hi, sats)):
                return None
            if lo < 1 or hi < lo or sats < 1:
                return None
            out.append((lo, hi, sats))
    except (ValueError, TypeError):
        return None
    out.sort()
    if not out or any(out[i][0] <= out[i - 1][1] for i in range(1, len(out))):
        return None
    return out

SPONSOR_OPEN = os.environ.get("SPONSOR_OPEN", "0") == "1"
SPONSOR_MAX_BLOCKS = int(os.environ.get("SPONSOR_MAX_BLOCKS", "1000"))
SPONSOR_NAME_MAX = 40                               # characters (code points); the site's form reads it from GET /api/sponsor
# The minimum per block, in whole dollars, by height (decided 2026-09-14, after the first sponsor bot trial).
# Measured on one RTX 4090 at $0.74 an hour, the slowest trial block cost $0.18 at 180k-200k (a 2.0 MB bundle)
# and $0.22 at 200k-230k (3.7 MB), 248 to 441 seconds per MB. At the slowest rate the heaviest 1% of blocks
# cost about $0.27 up to 200,000 and $0.57 from there to 230,000. Above 230,000 the only measured block is
# 966,256 ($1.39 of GPU time), and the bridge has built no bundles there yet: a sponsorship above them is held
# until it does, and the quote's `waiting` says how many blocks wait. Blocks above 1,000,000 are $6 each; the
# top band runs to SPONSOR_BAND_TOP, meaning "and above", and no block can be sponsored before it is mined.
# docs/COORDINATOR.md has the figures.
SPONSOR_BAND_TOP = 10 ** 9
SPONSOR_PRICE_BANDS_DEFAULT = [(1, 200000, 1), (200001, 400000, 2), (400001, 600000, 3),
                               (600001, 800000, 4), (800001, 1000000, 5), (1000001, SPONSOR_BAND_TOP, 6)]
SPONSOR_PRICE_BANDS = (_parse_price_bands(os.environ["SPONSOR_PRICE_BANDS"]) if "SPONSOR_PRICE_BANDS" in os.environ
                       else list(SPONSOR_PRICE_BANDS_DEFAULT))

def _parse_btc_usd(raw):
    """SPONSOR_BTC_USD: dollars per bitcoin, to turn a dollar minimum into sats. No default: a bitcoin price
    written into the code would be wrong within the day. Unset or not a positive finite number -> None."""
    try:
        v = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(v) or v <= 0:
        return None
    return int(v) if v.is_integer() else v

SPONSOR_BTC_USD = _parse_btc_usd(os.environ.get("SPONSOR_BTC_USD"))
SPONSOR_PUBLIC = ("paid", "proving", "proven")     # the only statuses that ever show a sponsor's name
# A name is public only when BOTH hold: the status says paid, and what settled covers the minimum. Every
# query that returns a sponsor's name to anyone but the sponsor uses this, so an `underpaid` row, or a
# `paid` row set by hand below its minimum, never shows.
SPONSOR_PUBLIC_SQL = ("status IN ('paid','proving','proven') AND paid_sats IS NOT NULL"
                      " AND min_sats IS NOT NULL AND paid_sats >= min_sats")

# A HOLD (docs/history/SPONSORSHIP.md, "Holds"): a sponsorship paid at least its minimum and not yet proven keeps
# its blocks for the sponsor proving bot. No claim or pick ever offers a held block to anyone, and a proof of
# a held block is accepted only from a key registered for that sponsorship (_hold_refusal). The hold ends when the whole span is covered
# (submit() moves the sponsorship to `proven`) or it is cancelled or refunded. It has no expiry, so /api/state
# reports a hold on the frontier's next block once it is older than SPONSOR_HOLD_ALERT.
SPONSOR_HOLD_SQL = ("status IN ('paid','proving') AND paid_sats IS NOT NULL"
                    " AND min_sats IS NOT NULL AND paid_sats >= min_sats")
SPONSOR_HOLD_ALERT = int(os.environ.get("SPONSOR_HOLD_ALERT", str(6 * 3600)))

# Payments (docs/history/SPONSORSHIP.md, "Payments"). Connected only when all three are set and the key file can be read:
# the key is a Greenfield API key limited to one store (create and view invoices, view store settings for the
# rate), kept in a root-only file and never in the unit's environment, where `systemctl show` would print it.
BTCPAY_URL = os.environ.get("BTCPAY_URL", "").rstrip("/")
BTCPAY_STORE_ID = os.environ.get("BTCPAY_STORE_ID", "")
BTCPAY_API_KEY_FILE = os.environ.get("BTCPAY_API_KEY_FILE", "")
BTCPAY_TIMEOUT = float(os.environ.get("BTCPAY_TIMEOUT", "15"))
SPONSOR_INVOICE_MINUTES = int(os.environ.get("SPONSOR_INVOICE_MINUTES", "30"))
# BTCPay keeps watching an expired invoice for its monitoring window, and a payment it sees then is still a
# payment: the operator decided (2026-09-17) that a late payment is CREDITED. The poller asks for this long.
SPONSOR_INVOICE_WATCH = int(os.environ.get("SPONSOR_INVOICE_WATCH", str(3 * 86400)))
SPONSOR_POLL_S = int(os.environ.get("SPONSOR_POLL_S", "30"))
# A payment BTCPay has seen but not yet confirmed keeps the unpaid hold this much longer, re-armed on every poll.
SPONSOR_CONFIRMING_HOLD = int(os.environ.get("SPONSOR_CONFIRMING_HOLD", str(2 * 3600)))
# An unpaid invoice costs nothing to open, so unpaid holds are capped: in total, and per requesting address.
SPONSOR_UNPAID_HOLD_MAX = int(os.environ.get("SPONSOR_UNPAID_HOLD_MAX", "5000"))
SPONSOR_OPEN_INVOICES_PER_IP = int(os.environ.get("SPONSOR_OPEN_INVOICES_PER_IP", "3"))
SPONSOR_RETURN_URL = os.environ.get("SPONSOR_RETURN_URL", "https://hazync.org/sponsors/")
# ⚠ ONE DEFINITION, TWO READERS. _sponsor_request_invoice writes this prefix onto every sponsor
# invoice's orderId, and _donation_rows uses it to keep sponsorships out of the public donations
# record. Written out twice, the two would drift and sponsorships would quietly reappear as
# donations; there is nothing else on the invoice that distinguishes them.
SPONSOR_ORDER_PREFIX = "hazync-sponsorship-"
SPONSOR_RATE_TTL = int(os.environ.get("SPONSOR_RATE_TTL", "60"))
SPONSOR_RATE_STALE = int(os.environ.get("SPONSOR_RATE_STALE", "600"))   # the last good rate is used this long

class BTCPayError(Exception):
    pass

def _btcpay_key():
    if not BTCPAY_API_KEY_FILE:
        return None
    try:
        with open(BTCPAY_API_KEY_FILE) as f:
            k = f.read().strip()
    except OSError:
        return None
    return k or None

def payments_enabled():
    return bool(BTCPAY_URL and BTCPAY_STORE_ID and _btcpay_key())

def _btcpay(method, path, body=None):
    """One Greenfield call; the parsed JSON, or BTCPayError. The error never carries the key."""
    key = _btcpay_key()
    if not (BTCPAY_URL and BTCPAY_STORE_ID and key):
        raise BTCPayError("payments are not configured")
    req = urllib.request.Request(f"{BTCPAY_URL}/api/v1/stores/{BTCPAY_STORE_ID}{path}", method=method,
                                 data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": f"token {key}", "Content-Type": "application/json",
                                          "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=BTCPAY_TIMEOUT) as r:
            return json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        raise BTCPayError(f"BTCPay answered {e.code} to {method} {path}") from None
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise BTCPayError(f"BTCPay unreachable for {method} {path}: {type(e).__name__}") from None

_rate_cache = {"at": 0.0, "ok_at": 0.0, "rate": None}
_rate_lock = threading.Lock()

def sponsor_btc_usd():
    """Dollars per bitcoin. With payments connected it is BTCPay's store rate, the same source that prices the
    invoice, cached SPONSOR_RATE_TTL and served stale for at most SPONSOR_RATE_STALE if BTCPay stops answering.
    Without payments it is SPONSOR_BTC_USD, as before."""
    if not payments_enabled():
        return SPONSOR_BTC_USD
    now = time.time()
    with _rate_lock:
        if now - _rate_cache["at"] >= SPONSOR_RATE_TTL:
            _rate_cache["at"] = now
            try:
                rows = _btcpay("GET", "/rates?currencyPair=BTC_USD")
                row = next((r for r in rows or [] if r.get("currencyPair") == "BTC_USD"), None)
                v = _parse_btc_usd((row or {}).get("rate"))
                if v is not None:
                    _rate_cache.update(rate=v, ok_at=now)
            except BTCPayError as e:
                print(f"[sponsor] rate: {e}", flush=True)
        if _rate_cache["rate"] is not None and now - _rate_cache["ok_at"] <= SPONSOR_RATE_STALE:
            return _rate_cache["rate"]
    return None

# An UNPAID hold: an open invoice keeps its blocks from other sponsors and from claims while the sponsor pays.
# It is SOFT: submit() still accepts a proof of them from anyone (_hold_refusal reads paid holds only), because an
# unpaid invoice is free to open and must not be able to lock provers out.
SPONSOR_PENDING_SQL = "status='invoiced' AND hold_until IS NOT NULL AND hold_until > ?"

def _sponsor_pending(c, now, lo=None, hi=None):
    """Sponsorships holding their blocks on an unpaid invoice, oldest first; only those overlapping lo..hi."""
    q, args = "SELECT id,lo,hi,created_at,hold_until FROM sponsorships WHERE " + SPONSOR_PENDING_SQL, (now,)
    if lo is not None:
        q, args = q + " AND lo<=? AND hi>=?", args + (hi, lo)
    try:
        return c.execute(q + " ORDER BY created_at ASC, id ASC", args).fetchall()
    except sqlite3.OperationalError:          # a database from before the columns; init_db adds them on start
        return []

def _sponsor_holds(c, lo=None, hi=None):
    """Held sponsorships, oldest payment first; only those overlapping lo..hi when given."""
    q, args = "SELECT id,lo,hi,status,paid_at FROM sponsorships WHERE " + SPONSOR_HOLD_SQL, ()
    if lo is not None:
        q, args = q + " AND lo<=? AND hi>=?", (hi, lo)
    try:
        return c.execute(q + " ORDER BY paid_at ASC, id ASC", args).fetchall()
    except sqlite3.OperationalError:          # a database from before the table; init_db adds it on start
        return []

def _sponsor_mark_proven(c, lo, hi, now=None):
    """Every held sponsorship overlapping lo..hi whose WHOLE span is now covered by verified ranges becomes
    `proven`, which ends its hold. Covered by anyone counts. Called by submit() under the lock, on the
    connection that has just recorded the range, before it commits. Returns the ids it moved."""
    done = []
    for sp in _sponsor_holds(c, lo, hi):
        need = sp["lo"]
        for r in c.execute("SELECT lo, hi FROM vranges WHERE lo<=? AND hi>=? ORDER BY lo", (sp["hi"], sp["lo"])):
            if r["lo"] > need:
                break
            need = max(need, r["hi"] + 1)
            if need > sp["hi"]:
                break
        if need > sp["hi"]:
            c.execute("UPDATE sponsorships SET status='proven', proven_at=? WHERE id=? AND status IN ('paid','proving')",
                      (now or time.time(), sp["id"]))
            done.append(sp["id"])
    return done

def _hold_refusal(c, lo, hi, pubkey):
    """(sponsorship id, first block) if [lo..hi] would newly prove a block held for a sponsorship and `pubkey`
    is not a key registered for THAT sponsorship in sponsor_keys; else None.

    The sponsor paid for those blocks, so another prover must not take them, and their credit, by submitting
    them directly: claims never offer them (coverage_and_held), and this closes the other door. Only blocks
    not yet covered by verified ranges count, so a fold that re-expresses blocks already proven takes nothing."""
    for sp in _sponsor_holds(c, lo, hi):
        a, b = max(lo, sp["lo"]), min(hi, sp["hi"])
        covered = set()
        for r in c.execute("SELECT lo, hi FROM vranges WHERE lo<=? AND hi>=?", (b, a)):
            covered.update(range(max(a, r["lo"]), min(b, r["hi"]) + 1))
        first = next((h for h in range(a, b + 1) if h not in covered), None)
        if first is None:
            continue
        try:
            mine = c.execute("SELECT 1 FROM sponsor_keys WHERE pubkey=? AND sponsorship_id=?",
                             (str(pubkey).lower(), sp["id"])).fetchone() is not None
        except sqlite3.OperationalError:          # a database from before the table
            mine = False
        if not mine:
            return sp["id"], first
    return None

def _hold_message(held):
    return {"error": f"block {held[1]:,} is held for sponsorship #{held[0]}: only the sponsor's prover can prove it"}

def _is_public_sponsorship(r):
    return (r["status"] in SPONSOR_PUBLIC and r["paid_sats"] is not None and r["min_sats"] is not None
            and r["paid_sats"] >= r["min_sats"])

def sponsor_min_usd(lo, hi):
    """The minimum for blocks lo..hi in whole dollars: the sum of each block's band price, or None if any
    block is in no band. The bands are a deliberate OVERESTIMATE of compute, so paying the minimum means
    the blocks can be proven whatever cards cost that day; anyone may pay more."""
    if not SPONSOR_PRICE_BANDS:
        return None
    total, covered = 0, 0
    for blo, bhi, usd in SPONSOR_PRICE_BANDS:
        a, b = max(lo, blo), min(hi, bhi)
        if a <= b:
            total += (b - a + 1) * usd
            covered += b - a + 1
    return total if covered == hi - lo + 1 else None

def sponsor_min_sats(min_usd, btc_usd=None):
    """A dollar minimum in sats at `btc_usd` (sponsor_btc_usd() when not given), rounded UP so it never falls
    short; None without both. Exact arithmetic: a float division would turn exactly 1,000 sats into
    1,000.0000000001 and round up."""
    rate = sponsor_btc_usd() if btc_usd is None else btc_usd
    if min_usd is None or rate is None:
        return None
    return math.ceil(Fraction(min_usd * 100_000_000) / Fraction(str(rate)))

def _public_sponsor(c, n):
    """The sponsor shown on block n, if any. Only a sponsorship PAID AT LEAST ITS MINIMUM is shown: an
    unpaid request is text anyone can type, and showing it would let anyone put a name on any block."""
    try:
        r = c.execute("SELECT id,name,lo,hi,status FROM sponsorships WHERE lo<=? AND hi>=? AND "
                      + SPONSOR_PUBLIC_SQL + " ORDER BY paid_at ASC, id ASC LIMIT 1",
                      (n, n)).fetchone()
    except sqlite3.OperationalError:          # a database from before the table; init_db adds it on start
        return None
    return dict(id=r["id"], name=r["name"], lo=r["lo"], hi=r["hi"], status=r["status"]) if r else None

def block_detail(n):
    """Everything about one block, for the block map's pop-up and the explorer's block page: every proof
    that covers it (with who made it and whether it is a fold), who anchored it, a live claim, and a
    paid sponsor. Replaces downloading the whole index to look up one block."""
    tip = chain_tip()
    if n > tip:
        return 404, {"error": "not mined yet", "block": n, "tip": tip}
    spine_hi = (spine_head() or {}).get("hi") or 0
    fr = frontier_hi()
    folds = fold_ids_cached()
    now = time.time()
    c = db()
    try:
        blk = blocked_pubkeys()
        rows = c.execute("SELECT id,lo,hi,handle,pubkey,ts FROM vranges WHERE lo<=? AND hi>=?"
                         " ORDER BY (hi-lo) ASC, ts ASC", (n, n)).fetchall()
        claim = c.execute("SELECT lo,hi,handle,assignee,claimed_at,last_beat FROM ranges"
                          " WHERE status='claimed' AND lo<=? AND hi>=? ORDER BY lo LIMIT 1", (n, n)).fetchone()
        sponsor = _public_sponsor(c, n)
        hold = _sponsor_holds(c, n, n)
        try:                                   # REORG §7: proofs of this height on a branch a reorg orphaned
            orows = c.execute("SELECT id,lo,hi,handle,pubkey,ts,epoch,out_bhash FROM vranges_orphaned WHERE lo<=? AND hi>=?"
                              " ORDER BY epoch DESC, (hi-lo) ASC", (n, n)).fetchall()
        except sqlite3.OperationalError:
            orows = []
    finally:
        c.close()
    proofs = [{"lo": r["lo"], "hi": r["hi"], "ts": r["ts"], "fold": r["id"] in folds,
               "handle": r["handle"] if (r["pubkey"] or "").lower() not in blk else "[removed]",
               "proof": f"/api/proof/{r['id']}"
               if os.path.exists(os.path.join(PROOFS_DIR, f"proof_{r['id']}.bin")) else None}
              for r in rows]
    orphaned = [{"epoch": r["epoch"], "lo": r["lo"], "hi": r["hi"], "ts": r["ts"],
                 "block_hash": _display(r["out_bhash"]) if r["lo"] <= n == r["hi"] and r["out_bhash"] else None,
                 "handle": r["handle"] if (r["pubkey"] or "").lower() not in blk else "[removed]",
                 "proof": f"/api/proof/orphaned/{r['epoch']}/{r['id']}"
                 if os.path.exists(os.path.join(PROOFS_DIR, "orphaned", str(r["epoch"]), f"proof_{r['id']}.bin")) else None}
                for r in orows]
    cl = None
    if claim:
        beat = int(now - (claim["last_beat"] or claim["claimed_at"] or now))
        cl = {"lo": claim["lo"], "hi": claim["hi"], "elapsed": int(now - (claim["claimed_at"] or now)),
              "stale": beat > CLAIM_TTL,
              "handle": claim["handle"] if (claim["assignee"] or "").lower() not in blk else "[removed]"}
    if n == 0:
        status = "genesis"
    elif n <= spine_hi:
        status = "spined"
    elif any(p["fold"] for p in proofs):
        status = "folded"
    elif proofs:
        status = "proved"
    elif cl and not cl["stale"]:
        status = "claimed"
    else:
        status = "open"
    anchored_by = None
    absorbed = None
    if 0 < n <= spine_hi:
        seg = next((sg for sg in spine_segments_cached() if sg["lo"] <= n <= sg["hi"]), None)
        anchored_by = seg["handle"] if seg else None
        # ⛔ HOW it got in, not just who put it there (hazync#486). Without this the panel can only
        # say "no fold on record" for a block the spine took one at a time, which reads as a fault
        # rather than as the fold tree not having reached it yet.
        absorbed = spine_absorption(n)
    # #333: a live fold claim covering this block, so its page can say it is being folded right now. Read fresh here
    # because a fold claim lasts a minute and the site refreshes /api/state only about once a minute.
    fc = next(({"result": k, "lo": v["lo"], "hi": v["hi"], "elapsed": int(now - v["at"]),
                "expires_in": max(0, int(FOLD_CLAIM_TTL - (now - v["at"]))),
                "handle": v["handle"] if (v["pubkey"] or "").lower() not in blk else "[removed]"}
               for k, v in sorted(live_fold_claims(now).items(), key=lambda kv: kv[1]["hi"] - kv[1]["lo"])
               if v["lo"] <= n <= v["hi"]), None)
    return 200, {"block": n, "tip": tip, "frontier": fr, "spine_hi": spine_hi, "status": status,
                 "unbroken": 0 < n <= fr, "proofs": proofs, "claim": cl, "fold_claim": fc, "anchored_by": anchored_by,
                 "absorbed": absorbed, "orphaned": orphaned,
                 "sponsor": sponsor,
                 # A paid sponsorship keeps this block for the sponsor bot: normal workers are never offered it.
                 "held": ({"sponsorship": hold[0]["id"], "since": int(now - (hold[0]["paid_at"] or now))}
                          if hold else None),
                 **({"note": GENESIS_MESSAGE} if n == 0 else {})}

# Control, formatting, surrogate and private-use characters: where a right-to-left override, a zero-width
# joiner that makes "Jo<ZWJ>hn" look like "John", or an invisible letter would hide. NOT unassigned (Cn):
# this Python's Unicode tables are older than browsers', so refusing Cn refused emoji newer than it (U+1FAE0
# is unassigned to Python 3.10) that the site's form, checking the same rule, had already accepted.
_SPONSOR_NAME_HIDDEN = ("Cc", "Cf", "Cs", "Co")

def _clean_sponsor_name(v):
    """1 to SPONSOR_NAME_MAX characters, counted in code points after inner whitespace is collapsed, with
    no hidden character. The site's form (assets/board.js nameCheck) applies exactly this rule, so a name
    it lets through is never refused here."""
    if not isinstance(v, str):
        return None
    t = " ".join(v.split())
    if not 1 <= len(t) <= SPONSOR_NAME_MAX or any(unicodedata.category(ch) in _SPONSOR_NAME_HIDDEN for ch in t):
        return None
    return t

def sponsor_info():
    return {"open": SPONSOR_OPEN, "max_blocks": SPONSOR_MAX_BLOCKS, "payments": payments_enabled(),
            "priced": bool(SPONSOR_PRICE_BANDS), "bands": [list(b) for b in SPONSOR_PRICE_BANDS or []],
            "btc_usd": sponsor_btc_usd(), "name_max": SPONSOR_NAME_MAX}

def _sponsor_span(lo, hi):
    """Validate a span to sponsor: (code, error) on a bad one, else (None, (lo, hi)). Shared by the quote
    and the request, so the form hears the same refusal whichever it asked first."""
    try:
        lo = int(lo)
        hi = int(lo if hi is None else hi)
    except (TypeError, ValueError):
        return 400, {"error": "lo and hi must be block heights"}
    tip = chain_tip()
    _genesis = genesis_refusal(lo, hi, what="Sponsor")
    if _genesis:
        return _genesis
    if lo < 1 or hi < lo or hi > tip:
        return 400, {"error": f"blocks must run from 1 to {tip}, lowest first"}
    if hi - lo + 1 > SPONSOR_MAX_BLOCKS:
        return 400, {"error": f"at most {SPONSOR_MAX_BLOCKS} blocks in one sponsorship"}
    if hi <= ((spine_head() or {}).get("hi") or 0):
        return 409, {"error": "those blocks are already proven and anchored"}
    # Every block must still be OPEN: not proven, not being proven right now, not already sponsored. Paying
    # for a block the chain already has, or that a worker is minutes from finishing, buys nothing; and two
    # sponsors cannot hold the same block. An unpaid request holds nothing, so it does not block anyone.
    now = time.time()
    c = db()
    try:
        pr = c.execute("SELECT lo FROM vranges WHERE lo<=? AND hi>=? ORDER BY lo LIMIT 1", (hi, lo)).fetchone()
        cl = c.execute("SELECT lo FROM ranges WHERE status='claimed' AND lo<=? AND hi>=?"
                       " AND COALESCE(last_beat, claimed_at) > ? AND claimed_at > ?"
                       " AND (last_beat IS NOT NULL OR claimed_at > ?) ORDER BY lo LIMIT 1",
                       (hi, lo, now - CLAIM_TTL, now - CLAIM_MAX, now - CLAIM_GRACE)).fetchone()
        sp = _sponsor_holds(c, lo, hi)
        pend = _sponsor_pending(c, now, lo, hi)
    finally:
        c.close()
    if pr:
        return 409, {"error": f"block {max(pr['lo'], lo):,} is already proven, so it cannot be sponsored"}
    if cl:
        return 409, {"error": f"block {cl['lo']:,} is being proven right now, so it cannot be sponsored"}
    if sp:
        return 409, {"error": f"block {max(sp[0]['lo'], lo):,} is already sponsored, so it cannot be sponsored again"}
    if pend:
        return 409, {"error": f"block {max(pend[0]['lo'], lo):,} is waiting for another sponsor's payment; "
                              f"try again in a few minutes"}
    return None, (lo, hi)

def sponsor_quote(lo, hi):
    """GET /api/sponsor/quote?lo=&hi= -- the minimum for a span. Answers while sponsorship is closed too,
    so the form can show the minimum before anyone can pay it."""
    code, v = _sponsor_span(lo, hi)
    if code:
        return code, v
    lo, hi = v
    usd = sponsor_min_usd(lo, hi)
    # Blocks with nothing to prove from yet (no bridge bundle or witness): a sponsorship holds them until the
    # bridge builds them, and the form says so before anyone pays.
    waiting = sum(1 for h in range(lo, hi + 1) if bundle_path(h) is None)
    rate = sponsor_btc_usd()
    return 200, {"lo": lo, "hi": hi, "blocks": hi - lo + 1, "min_usd": usd, "min_sats": sponsor_min_sats(usd, rate),
                 "btc_usd": rate, "priced": usd is not None, "waiting": waiting}

_sponsor_request_lock = threading.Lock()
_open_invoices_by_ip = {}                # address -> [(sponsorship id, hold_until)], for SPONSOR_OPEN_INVOICES_PER_IP

def sponsor_request(body):
    """POST /api/sponsor {lo, hi, name, amount_sats}. Closed unless SPONSOR_OPEN=1. The pledge must be at least
    the span's minimum. The answer carries the private status link's token, once: only its sha256 is kept.

    Without payments connected it only RECORDS a request: nothing is charged, queued or proven. With payments
    connected (payments_enabled) it opens a BTCPay invoice for the pledge in sats and answers with its
    checkout link; the invoice holds the blocks while it is open, and the poller (sponsor_payments_poll) moves
    the sponsorship on as BTCPay reports payment (docs/history/SPONSORSHIP.md, "Payments")."""
    if not SPONSOR_OPEN:
        return 503, {"error": "Sponsorship is not open yet.", "open": False}
    if not isinstance(body, dict):
        return 400, {"error": "expected a JSON object with lo, hi, name and amount_sats"}
    code, v = _sponsor_span(body.get("lo"), body.get("hi"))
    if code:
        return code, v
    lo, hi = v
    name = _clean_sponsor_name(body.get("name"))
    if not name:
        return 400, {"error": f"a name of 1 to {SPONSOR_NAME_MAX} visible characters is required"}
    min_usd = sponsor_min_usd(lo, hi)
    if min_usd is None:
        return 503, {"error": "No minimum is set for these blocks yet, so they cannot be sponsored."}
    min_sats = sponsor_min_sats(min_usd)
    if min_sats is None:
        return 503, {"error": "No bitcoin price is set to turn the minimum into sats, so these blocks cannot be sponsored yet."}
    amount = body.get("amount_sats")
    if not isinstance(amount, int) or isinstance(amount, bool) or amount < 1:
        return 400, {"error": "amount_sats must be a whole number of sats", "min_sats": min_sats, "min_usd": min_usd}
    if amount < min_sats:
        return 400, {"error": f"the minimum for these blocks is ${min_usd}, {min_sats} sats", "min_sats": min_sats,
                     "min_usd": min_usd}
    token = secrets.token_urlsafe(24)
    if payments_enabled():
        return _sponsor_request_invoice(body, lo, hi, name, min_usd, min_sats, amount, token)
    c = db()
    try:
        cur = c.execute("INSERT INTO sponsorships(lo,hi,name,status,created_at,min_usd,min_sats,pledged_sats,token_hash)"
                        " VALUES(?,?,?,'requested',?,?,?,?,?)",
                        (lo, hi, name, time.time(), min_usd, min_sats, amount, hashlib.sha256(token.encode()).hexdigest()))
        c.commit()
        sid = cur.lastrowid
    finally:
        c.close()
    return 202, {"id": sid, "token": token, "status": "requested", "lo": lo, "hi": hi, "blocks": hi - lo + 1,
                 "name": name, "min_usd": min_usd, "min_sats": min_sats, "pledged_sats": amount,
                 "message": "Recorded. Payments are not connected yet, so nothing has been charged and nothing"
                            " is queued. Keep your status link: it is the only way back to this sponsorship."}

def _sponsor_request_invoice(body, lo, hi, name, min_usd, min_sats, amount, token):
    """The payments half of sponsor_request: open an invoice, and hold the blocks while it is open.

    Serialised by _sponsor_request_lock, span check and all, so two sponsors paying for the same block at the same
    moment cannot both be given an invoice for it. BTCPay is called inside the lock; requests are rare and the
    call is bounded by BTCPAY_TIMEOUT."""
    ip = str(body.get("_client_ip") or "")
    now = time.time()
    with _sponsor_request_lock:
        code, v = _sponsor_span(lo, hi)                     # again, under the lock: the check that matters
        if code:
            return code, v
        for k in [k for k, v in _open_invoices_by_ip.items() if all(t <= now for _, t in v)]:
            del _open_invoices_by_ip[k]
        mine = [(sid, t) for sid, t in _open_invoices_by_ip.get(ip, []) if t > now]
        if ip and SPONSOR_OPEN_INVOICES_PER_IP > 0 and len(mine) >= SPONSOR_OPEN_INVOICES_PER_IP:
            return 429, {"error": "you already have unpaid invoices open; pay one or let it expire first"}
        c = db()
        try:
            unpaid = sum(r["hi"] - r["lo"] + 1 for r in _sponsor_pending(c, now))
            if unpaid + (hi - lo + 1) > SPONSOR_UNPAID_HOLD_MAX:
                return 429, {"error": "too many blocks are waiting on unpaid invoices right now; try again shortly"}
            cur = c.execute("INSERT INTO sponsorships(lo,hi,name,status,created_at,min_usd,min_sats,pledged_sats,"
                            "token_hash) VALUES(?,?,?,'requested',?,?,?,?,?)",
                            (lo, hi, name, now, min_usd, min_sats, amount, hashlib.sha256(token.encode()).hexdigest()))
            c.commit()
            sid = cur.lastrowid
        finally:
            c.close()
        # Priced in SATS, the unit the minimum and the public rule are kept in, so what settles compares with
        # min_sats exactly. The rate that set min_sats is BTCPay's own (sponsor_btc_usd).
        req = {"amount": str(amount), "currency": "SATS",
               "metadata": {"orderId": f"{SPONSOR_ORDER_PREFIX}{sid}",
                            "itemDesc": f"Hazync: prove block{'' if lo == hi else 's'} "
                                        f"{lo:,}{'' if lo == hi else f' to {hi:,}'}"},
               # ⛔ redirectAutomatically MUST BE SET. BTCPay defaults it to false, and a redirectURL
               # that nobody follows is not a redirect: measured on the first real sponsorship
               # (2026-09-26), the sponsor paid and was left sitting on donate.hazync.org -- a BTCPay
               # invoice page with no Hazync branding -- needing to spot a small "return to store"
               # link. The destination was correct and complete all along (/sponsors/#t=<token>
               # renders "Paid, and these blocks are being proven now"); nobody was ever taken to it.
               "checkout": {"expirationMinutes": SPONSOR_INVOICE_MINUTES,
                            "monitoringMinutes": max(1, SPONSOR_INVOICE_WATCH // 60),
                            "redirectAutomatically": True,
                            "redirectURL": f"{SPONSOR_RETURN_URL}#t={token}"}}
        try:
            inv = _btcpay("POST", "/invoices", req)
            inv_id, link = str(inv["id"]), str(inv["checkoutLink"])
            expires = float(inv.get("expirationTime") or (now + SPONSOR_INVOICE_MINUTES * 60))
        except (BTCPayError, KeyError, TypeError, ValueError) as e:
            print(f"[sponsor] invoice for sponsorship #{sid} failed: {e}", flush=True)
            c = db()
            try:
                c.execute("DELETE FROM sponsorships WHERE id=? AND status='requested'", (sid,))
                c.commit()
            finally:
                c.close()
            return 503, {"error": "Payments are unavailable right now, so nothing was recorded or charged. "
                                  "Please try again later."}
        c = db()
        try:
            c.execute("UPDATE sponsorships SET status='invoiced', invoice_id=?, checkout_url=?, invoice_expires_at=?,"
                      " hold_until=?, watch_until=?, invoice_status='New' WHERE id=?",
                      (inv_id, link, expires, expires, expires + SPONSOR_INVOICE_WATCH, sid))
            c.commit()
        finally:
            c.close()
        if ip:
            _open_invoices_by_ip[ip] = mine + [(sid, expires)]
    return 202, {"id": sid, "token": token, "status": "invoiced", "lo": lo, "hi": hi, "blocks": hi - lo + 1,
                 "name": name, "min_usd": min_usd, "min_sats": min_sats, "pledged_sats": amount,
                 "checkout_url": link, "invoice_expires_at": expires,
                 "message": "Pay the invoice to sponsor these blocks; they are kept for you until it expires. Keep "
                            "your status link: it is the only way back to this sponsorship."}

def _sats(v):
    """A Greenfield decimal amount in BTC, as whole sats (rounded down: never credit a fraction nobody paid)."""
    from decimal import Decimal, InvalidOperation
    try:
        return int(Decimal(str(v)) * 100_000_000)
    except (InvalidOperation, ValueError, TypeError):
        return 0

def sponsor_payments_poll(now=None):
    """Ask BTCPay about every sponsorship whose invoice is still worth asking about, and move each one on.

      settled >= min_sats             -> paid, whenever it arrives: a late payment is credited (2026-09-17)
      a payment still confirming      -> stays invoiced, and its hold is pushed out SPONSOR_CONFIRMING_HOLD
      expired or invalid, some settled -> underpaid (kept as a donation; becomes paid if the rest arrives)
      expired or invalid, nothing      -> expired (becomes paid if a payment arrives while it is watched)

    Only payments BTCPay calls Settled count. Every transition is guarded by the status it moves from, so a
    repeated poll changes nothing. Returns {sponsorship id: new status} for what moved."""
    if not payments_enabled():
        return {}
    now = time.time() if now is None else now
    c = db()
    try:
        rows = c.execute("SELECT id,lo,hi,status,min_sats,invoice_id,hold_until FROM sponsorships"
                         " WHERE status IN ('invoiced','expired','underpaid') AND invoice_id IS NOT NULL"
                         " AND COALESCE(watch_until, 0) > ?", (now,)).fetchall()
    finally:
        c.close()
    moved = {}
    for r in rows:
        try:
            inv = _btcpay("GET", f"/invoices/{r['invoice_id']}")
            methods = _btcpay("GET", f"/invoices/{r['invoice_id']}/payment-methods")
        except BTCPayError as e:
            print(f"[sponsor] poll #{r['id']}: {e}", flush=True)
            continue
        pays = []
        for m in methods or []:
            for p in m.get("payments") or []:
                pays.append((str(p.get("id")), str(m.get("paymentMethodId") or ""), _sats(p.get("value")),
                             str(p.get("status") or ""), p.get("receivedDate")))
        settled = sum(v for _, _, v, st, _ in pays if st == "Settled")
        confirming = any(st == "Processing" for _, _, _, st, _ in pays)
        inv_status = str((inv or {}).get("status") or "")
        new, hold = r["status"], r["hold_until"]
        if str((inv or {}).get("additionalStatus") or "") == "Marked":
            # Someone changed the invoice by hand in BTCPay. That is an operator's decision about THIS sponsorship,
            # and the operator sets its status here too; the poller does not guess which way it went.
            print(f"[sponsor] poll #{r['id']}: invoice {r['invoice_id']} was marked {inv_status} by hand; "
                  f"left as {r['status']}", flush=True)
            continue
        if settled >= (r["min_sats"] or 0) and settled > 0:
            new = "paid"
        elif confirming or inv_status == "Processing":
            if r["status"] == "invoiced":
                hold = max(hold or 0, now + SPONSOR_CONFIRMING_HOLD)
        elif inv_status in ("Expired", "Invalid", "Settled"):
            new = "underpaid" if settled > 0 else ("expired" if r["status"] == "invoiced" else r["status"])
        c = db()
        try:
            for pid, meth, sats, st, rec in pays:
                c.execute("INSERT INTO sponsor_payments(sponsorship_id,payment_id,method,sats,status,received_at,seen_at)"
                          " VALUES(?,?,?,?,?,?,?) ON CONFLICT(sponsorship_id,payment_id) DO UPDATE SET"
                          " sats=excluded.sats, status=excluded.status, seen_at=excluded.seen_at",
                          (r["id"], pid, meth, sats, st, rec, now))
            if new == "paid":
                cur = c.execute("UPDATE sponsorships SET status='paid', paid_sats=?, paid_at=?, invoice_status=?"
                                " WHERE id=? AND status=?", (settled, now, inv_status, r["id"], r["status"]))
                if cur.rowcount:
                    moved[r["id"]] = "paid"
                    # Paid late, after other provers finished the span: the hold ends at once.
                    _sponsor_mark_proven(c, r["lo"], r["hi"], now)
            elif new != r["status"]:
                cur = c.execute("UPDATE sponsorships SET status=?, paid_sats=?, invoice_status=? WHERE id=? AND status=?",
                                (new, settled or None, inv_status, r["id"], r["status"]))
                if cur.rowcount:
                    moved[r["id"]] = new
            else:
                c.execute("UPDATE sponsorships SET hold_until=?, invoice_status=?, paid_sats=? WHERE id=? AND status=?",
                          (hold, inv_status, settled or None, r["id"], r["status"]))
            c.commit()
        finally:
            c.close()
    for sid, st in moved.items():
        print(f"[sponsor] sponsorship #{sid} -> {st}", flush=True)
    return moved

def _status_runs():
    """The block map's runs, from the same cache /api/blockstatus serves, with their upper ends for bisect."""
    runs = json.loads(block_status_cached()[0])["runs"]
    return runs, [r[1] for r in runs]

def _proven_in(lo, hi, runs):
    """Blocks in lo..hi that are proven, folded or anchored (every run is one of those)."""
    runs, ends = runs
    n, i = 0, bisect.bisect_left(ends, lo)
    while i < len(runs) and runs[i][0] <= hi:
        a, b, code = runs[i]
        if code >= 3:
            n += min(b, hi) - max(a, lo) + 1
        i += 1
    return n

def _queue_ahead(c, r):
    """Public paid sponsorships paid before this one, still waiting; None unless this one is waiting."""
    if r["status"] != "paid" or r["paid_at"] is None:
        return None
    return c.execute("SELECT COUNT(*) FROM sponsorships WHERE status='paid' AND " + SPONSOR_PUBLIC_SQL
                     + " AND (paid_at < ? OR (paid_at = ? AND id < ?))",
                     (r["paid_at"], r["paid_at"], r["id"])).fetchone()[0]

_SPONSOR_COLS = "id,lo,hi,name,status,created_at,min_usd,min_sats,pledged_sats,paid_sats,paid_at,proven_at"

def sponsor_status(token):
    """GET /api/sponsor/status/<token> -- one sponsorship, for whoever holds its private link."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", token or ""):
        return 404, {"error": "no sponsorship with that link"}
    c = db()
    try:
        try:
            r = c.execute(f"SELECT {_SPONSOR_COLS} FROM sponsorships WHERE token_hash=?",
                          (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
        except sqlite3.OperationalError:
            r = None
        if not r:
            return 404, {"error": "no sponsorship with that link"}
        ahead = _queue_ahead(c, r)
    finally:
        c.close()
    out = {k: r[k] for k in ("id", "lo", "hi", "name", "status", "min_usd", "min_sats", "pledged_sats", "paid_sats",
                             "created_at", "paid_at", "proven_at")}
    out.update(blocks=r["hi"] - r["lo"] + 1, proven_blocks=_proven_in(r["lo"], r["hi"], _status_runs()),
               queue_ahead=ahead, public=_is_public_sponsorship(r))
    # The way back to paying, for whoever holds the private link, while the invoice can still be paid.
    if r["status"] == "invoiced":
        c = db()
        try:
            inv = c.execute("SELECT checkout_url, invoice_expires_at FROM sponsorships WHERE id=?", (r["id"],)).fetchone()
        finally:
            c.close()
        out.update(checkout_url=inv["checkout_url"], invoice_expires_at=inv["invoice_expires_at"])
    return 200, out

def sponsors_public():
    """GET /api/sponsors -- every public sponsorship, newest payment first, for the sponsors page. Only
    what the block map would show anyway plus the amount: never the pledge, the invoice, the note or the
    link."""
    c = db()
    try:
        try:
            rows = c.execute(f"SELECT {_SPONSOR_COLS} FROM sponsorships WHERE {SPONSOR_PUBLIC_SQL}"
                             " ORDER BY paid_at DESC, id DESC").fetchall()
        except sqlite3.OperationalError:
            rows = []
        aheads = [_queue_ahead(c, r) for r in rows]
    finally:
        c.close()
    runs = _status_runs() if rows else None
    return {"sponsorships": [{"id": r["id"], "name": r["name"], "lo": r["lo"], "hi": r["hi"],
                              "blocks": r["hi"] - r["lo"] + 1, "status": r["status"],
                              "paid_sats": r["paid_sats"], "min_usd": r["min_usd"], "min_sats": r["min_sats"],
                              "paid_at": r["paid_at"],
                              "proven_at": r["proven_at"], "proven_blocks": _proven_in(r["lo"], r["hi"], runs),
                              "queue_ahead": ahead} for r, ahead in zip(rows, aheads)],
            "open": SPONSOR_OPEN, "priced": bool(SPONSOR_PRICE_BANDS)}

# ---------- the public donations record (hazync-web#41) ----------
#
# ⛔ WHAT THIS DELIBERATELY DOES NOT PUBLISH. No transaction id, no Bitcoin address, no invoice id.
# Publishing txids would make each donation independently checkable, which is the stronger claim --
# but it also makes the whole donations wallet public: every address, the running balance, and every
# payment out of it. That is a larger disclosure than a donations list needs, and it cannot be undone
# once it is published. The page says plainly that it is our own record and not proof.
#
# ⛔ AND IT PUBLISHES WHAT ARRIVED, NOT WHAT WAS ASKED FOR. `amount` is the invoice's price;
# `paidAmount` is what was actually received. Measured 2026-09-26: an invoice priced at £5.00 was paid
# with £12.87, because the donor's wallet had a minimum. Publishing `amount` would have understated a
# real donation by £7.87 and would understate every overpayment the same way -- a donations page that
# credits people with less than they gave is worse than no page.
DONATIONS_TTL = float(os.environ.get("DONATIONS_TTL", "300"))
DONATIONS_MAX = int(os.environ.get("DONATIONS_MAX", "250"))
_SETTLED = ("settled", "complete", "confirmed")


def _donation_rows():
    """Settled invoices, newest first, reduced to date + amount. Raises BTCPayError if it cannot ask."""
    inv = _btcpay("GET", f"/invoices?take={DONATIONS_MAX}")
    if not isinstance(inv, list):
        # ⚠ BTCPay answers an auth failure with an OBJECT. Treating that as an empty list would
        # publish "no donations have been received" on the strength of a revoked key.
        raise BTCPayError("BTCPay did not return a list of invoices")
    out = []
    for i in inv:
        if not isinstance(i, dict) or str(i.get("status", "")).lower() not in _SETTLED:
            continue
        # ⛔ A SPONSORSHIP IS NOT A DONATION. Sponsor invoices are raised against this same store, so
        # the first real one (2026-09-26, 2000 sats for block 196,001) landed straight in the
        # donations record. It is money received either way, but /donations/ says "every donation",
        # and a sponsorship already has its own public row on /sponsors/ with the block it bought --
        # counting it twice, under a name that does not describe it, overstates donations.
        #
        # ⚠ The marker is the orderId the coordinator sets when it raises the invoice
        # (SPONSOR_ORDER_PREFIX), not the amount or the currency: those are indistinguishable from a
        # donation of the same size.
        if str(((i.get("metadata") or {}) if isinstance(i.get("metadata"), dict) else {})
               .get("orderId") or "").startswith(SPONSOR_ORDER_PREFIX):
            continue
        ts = i.get("createdTime") or 0
        try:
            ts = int(ts)
        except (TypeError, ValueError):
            continue
        if ts <= 0:
            continue
        try:
            paid = float(i.get("paidAmount") or 0)
        except (TypeError, ValueError):
            paid = 0.0
        if paid <= 0:
            try:
                paid = float(i.get("amount") or 0)
            except (TypeError, ValueError):
                continue
        if paid <= 0:
            continue
        out.append({"utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts)),
                    "amount": round(paid, 2),
                    "currency": i.get("currency") or "GBP"})
    out.sort(key=lambda r: r["utc"], reverse=True)
    return out


def donations_public():
    def build():
        try:
            rows = _donation_rows()
        except BTCPayError as e:
            # ⛔ A FAILURE IS NOT AN EMPTY LIST. `donations: []` renders as "nobody has ever donated",
            # which is both false and the single worst thing this page can say. The client checks for
            # the key's absence and says it could not load the record.
            return {"error": str(e), "generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        return {"donations": rows, "count": len(rows),
                "generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    return _single_flight("donations:public", DONATIONS_TTL, build)

# ---------- the sponsor bot's API (#351) ----------
#
# The sponsor bot rents GPUs with real money and runs pod-handling code against a third-party API, so it is the
# part most likely to be compromised. It used to write coordinator.db directly; now it has no database access at
# all and asks here instead. Every change it can make is one this code checks (a sponsorship moves from `paid`
# to `proving` only while it holds; a key is registered only for a held sponsorship, with the handle its name
# gives), never a status or a row the bot supplies. The bot's own cost log lives in the bot's own database.
#
# Authentication: the bot's ed25519 key, whose public half is in SPONSOR_BOT_PUBKEY_FILE. Every request carries
#   X-Hazync-Bot-Ts     integer unix seconds, within SPONSOR_BOT_SKEW
#   X-Hazync-Bot-Nonce  16 to 64 hex characters, never used twice within the window
#   X-Hazync-Bot-Sig    ed25519 over bot_message(method, path with query, ts, nonce, body)
# and the routes answer only a direct loopback connection with no X-Forwarded-For: the bot runs on the
# coordinator's own box, and a proxied request, signed or not, is never the bot.
SPONSOR_BOT_PUBKEY_FILE = os.environ.get("SPONSOR_BOT_PUBKEY_FILE", "")
SPONSOR_BOT_SKEW = int(os.environ.get("SPONSOR_BOT_SKEW", "120"))
SPONSOR_BOT_MAX_HEIGHTS = 2000
_bot_nonces = {}
_bot_nonce_lock = threading.Lock()

def bot_message(method, path, ts, nonce, body):
    return (f"hazync-sponsor-bot-v1\n{method}\n{path}\n{ts}\n{nonce}\n"
            f"{hashlib.sha256(body or b'').hexdigest()}").encode()

def _bot_pubkey():
    if not SPONSOR_BOT_PUBKEY_FILE:
        return None
    try:
        with open(SPONSOR_BOT_PUBKEY_FILE) as f:
            k = f.read().strip().lower()
    except OSError:
        return None
    return k if is_hex(k, 32) else None

def bot_auth_refusal(peer, headers, method, path, body, now=None):
    """None if this is the sponsor bot, else (code, body). `headers` is anything with .get()."""
    if peer not in ("127.0.0.1", "::1") or headers.get("X-Forwarded-For"):
        return 403, {"error": "the sponsor bot API answers only the coordinator's own box"}
    pub = _bot_pubkey()
    if not pub:
        return 503, {"error": "the sponsor bot API is not configured (SPONSOR_BOT_PUBKEY_FILE)"}
    ts, nonce, sig = headers.get("X-Hazync-Bot-Ts"), headers.get("X-Hazync-Bot-Nonce"), headers.get("X-Hazync-Bot-Sig")
    now = time.time() if now is None else now
    if not (ts and re.fullmatch(r"[0-9]{1,12}", ts) and nonce and re.fullmatch(r"[0-9a-f]{16,64}", nonce)
            and sig and is_hex(sig, 64)):
        return 401, {"error": "a bot request needs X-Hazync-Bot-Ts, X-Hazync-Bot-Nonce and X-Hazync-Bot-Sig"}
    if abs(now - int(ts)) > SPONSOR_BOT_SKEW:
        return 401, {"error": f"bot request timestamp outside +/-{SPONSOR_BOT_SKEW}s"}
    if not verify_sig(pub, sig, bot_message(method, path, ts, nonce, body)):
        return 403, {"error": "the bot request signature does not verify"}
    with _bot_nonce_lock:
        for k in [k for k, t in _bot_nonces.items() if t < now - 2 * SPONSOR_BOT_SKEW]:
            del _bot_nonces[k]
        if nonce in _bot_nonces:
            return 403, {"error": "that bot request was already used"}
        _bot_nonces[nonce] = now
    return None

def _covered_in(c, lo, hi):
    got = set()
    for r in c.execute("SELECT lo, hi FROM vranges WHERE lo<=? AND hi>=?", (hi, lo)):
        got.update(range(max(lo, r["lo"]), min(hi, r["hi"]) + 1))
    return got

def bot_queue():
    """GET /api/bot/queue: every sponsorship that holds its blocks, oldest payment first, with the heights in its
    span nobody has proven yet (`todo`)."""
    c = db()
    try:
        out = []
        for h in _sponsor_holds(c):
            r = c.execute("SELECT id,lo,hi,name,status,paid_at,paid_sats,min_sats FROM sponsorships WHERE id=?",
                          (h["id"],)).fetchone()
            cov = _covered_in(c, r["lo"], r["hi"])
            out.append({**{k: r[k] for k in r.keys()}, "todo": [x for x in range(r["lo"], r["hi"] + 1) if x not in cov]})
    finally:
        c.close()
    return 200, {"sponsorships": out}

def bot_blocks(query):
    """GET /api/bot/blocks?h=1,2,3: for each height, whether it is proven, every proof covering it (by key and
    time), whether a live claim holds it, and which sponsorship holds it."""
    raw = (parse_qs(query).get("h") or [""])[0]
    try:
        heights = sorted({int(x) for x in raw.split(",") if x.strip()})
    except ValueError:
        return 400, {"error": "h must be comma-separated block heights"}
    if not heights or len(heights) > SPONSOR_BOT_MAX_HEIGHTS or heights[0] < 0:
        return 400, {"error": f"between 1 and {SPONSOR_BOT_MAX_HEIGHTS} block heights"}
    now = time.time()
    c = db()
    try:
        out = {}
        for h in heights:
            proofs = [{"pubkey": r["pubkey"], "ts": r["ts"]} for r in c.execute(
                "SELECT pubkey, ts FROM vranges WHERE lo<=? AND hi>=? ORDER BY ts", (h, h))]
            claimed = c.execute("SELECT 1 FROM ranges WHERE status='claimed' AND lo<=? AND hi>=?"
                                " AND COALESCE(last_beat, claimed_at) > ? LIMIT 1", (h, h, now - CLAIM_TTL)).fetchone()
            hold = next(iter(_sponsor_holds(c, h, h)), None)
            out[str(h)] = {"covered": bool(proofs), "proofs": proofs, "claimed": bool(claimed),
                           "held": hold["id"] if hold else None}
    finally:
        c.close()
    return 200, {"blocks": out}

def bot_sponsorship(sid):
    """GET /api/bot/sponsorship/<id>: its name and status, and whether it holds its blocks."""
    c = db()
    try:
        r = c.execute("SELECT id,lo,hi,name,status FROM sponsorships WHERE id=?", (sid,)).fetchone()
        held = bool(r) and c.execute("SELECT 1 FROM sponsorships WHERE id=? AND " + SPONSOR_HOLD_SQL, (sid,)).fetchone() is not None
    finally:
        c.close()
    if not r:
        return 404, {"error": "no such sponsorship"}
    return 200, {**{k: r[k] for k in r.keys()}, "held": held}

SPONSOR_TRIAL_NAME = "Hazync trial"

def sponsor_handle_for(name):
    """The board handle a sponsorship's key proves under: "SPONSOR: <name>", cleaned as every handle is."""
    return clean_handle(SPONSOR_HANDLE_PREFIX + str(name or ""), len(SPONSOR_HANDLE_PREFIX) + SPONSOR_NAME_MAX)

def bot_register_key(body):
    """POST /api/bot/key {pubkey, sponsorship_id (null for the trial key), handle}. A key for a sponsorship only
    while it holds, and only with the handle its name gives; the trial key only as "SPONSOR: Hazync trial". A
    key already registered for a different sponsorship is refused. Idempotent."""
    if not isinstance(body, dict):
        return 400, {"error": "expected a JSON object"}
    pub = str(body.get("pubkey") or "").lower()
    if not is_hex(pub, 32):
        return 400, {"error": "pubkey must be 32 bytes of hex"}
    sid = body.get("sponsorship_id")
    if sid is not None and (isinstance(sid, bool) or not isinstance(sid, int)):
        return 400, {"error": "sponsorship_id must be a whole number or null"}
    c = db()
    try:
        if sid is None:
            want = sponsor_handle_for(SPONSOR_TRIAL_NAME)
        else:
            r = c.execute("SELECT name FROM sponsorships WHERE id=? AND " + SPONSOR_HOLD_SQL, (sid,)).fetchone()
            if not r:
                return 409, {"error": f"sponsorship #{sid} does not hold its blocks, so no key is registered for it"}
            want = sponsor_handle_for(r["name"])
        if body.get("handle") != want:
            return 400, {"error": "that is not the handle this sponsorship proves under", "handle": want}
        have = c.execute("SELECT sponsorship_id FROM sponsor_keys WHERE pubkey=?", (pub,)).fetchone()
        if have is not None and have["sponsorship_id"] != sid:
            return 409, {"error": "that key is already registered for another sponsorship"}
        if have is None:
            c.execute("INSERT INTO sponsor_keys(pubkey, sponsorship_id, handle, created_at) VALUES(?,?,?,?)",
                      (pub, sid, want, time.time()))
            c.commit()
    finally:
        c.close()
    return 200, {"ok": True, "pubkey": pub, "sponsorship_id": sid, "handle": want}

def bot_proving(body):
    """POST /api/bot/proving {sponsorship_id}: `paid` -> `proving`, only while the sponsorship holds."""
    sid = body.get("sponsorship_id") if isinstance(body, dict) else None
    if isinstance(sid, bool) or not isinstance(sid, int):
        return 400, {"error": "sponsorship_id must be a whole number"}
    c = db()
    try:
        r = c.execute("SELECT status FROM sponsorships WHERE id=? AND " + SPONSOR_HOLD_SQL, (sid,)).fetchone()
        if not r:
            return 409, {"error": f"sponsorship #{sid} does not hold its blocks"}
        c.execute("UPDATE sponsorships SET status='proving' WHERE id=? AND status='paid' AND " + SPONSOR_HOLD_SQL, (sid,))
        c.commit()
    finally:
        c.close()
    return 200, {"ok": True, "sponsorship_id": sid, "status": "proving"}

def bot_reconcile():
    """POST /api/bot/reconcile: every held sponsorship whose whole span is covered becomes `proven`, as submit()
    does, for blocks that arrived by another path. Returns the ids moved."""
    with _lock:
        c = db()
        try:
            done = _sponsor_mark_proven(c, 1, SPONSOR_BAND_TOP)
            c.commit()
        finally:
            c.close()
    return 200, {"proven": done}

PROVERS_TTL = float(os.environ.get("PROVERS_TTL", "30"))


def provers_public():
    """Every contributor with work, for hazync.org/provers/. Cached; /api/state stays at eight."""
    def build():
        c = db()
        try:
            rows, _ = prover_rows(c, blocked_pubkeys())
        finally:
            c.close()
        return {"provers": rows, "count": len(rows)}
    return _single_flight("provers:public", PROVERS_TTL, build)


# ---------- who has done work, in one place (hazync-web#42) ----------
#
# ⛔ ONE BUILDER, TWO READERS. /api/state ships the TOP 8 because the block map polls it every ten
# seconds and /api/provers ships the lot for the provers page. Those lists must agree about who
# counts and who is hidden, and the rules are not trivial: moderation has to follow key rotations,
# rotated-away keys must not appear beside the head they resolve to, and a contributor who only
# FOLDS or only ANCHORS still counts. Written out twice, the two would drift, and the symptom would
# be a page quietly disagreeing with the tile beside it — which is exactly what sent us here.
#
# ⚠ The count on the tile (`contributors`) is deliberately NOT len(this): it counts everyone with
# work including moderated keys, while this list hides them. See state().
def prover_rows(c, blocked):
    """Every contributor with work, best first. Full list; callers slice it."""
    dbp = contributions_by_pubkey()
    rmap = rotation_map()
    blk_resolved = blocked | {resolve_pubkey(b, rmap) for b in blocked}
    handles = {r["pubkey"]: r["handle"] for r in c.execute("SELECT pubkey,handle FROM contributors")}
    try:
        versions = {r["pubkey"]: r["last_version"]
                    for r in c.execute("SELECT pubkey,last_version FROM contributors")}
    except Exception:
        versions = {}
    rows = sorted(
        (dict(id=pk[:10], handle=handles.get(pk), blocks=v["proved"],
              proved=v["proved"], folded=v["folded"], anchored=v["anchored"],
              orphaned=v.get("orphaned", 0), version=versions.get(pk))
         for pk, v in dbp.items()
         if pk.lower() not in blk_resolved and (v["proved"] or v["folded"] or v["anchored"])),
        # Ranked on blocks proved, the headline number; folds and absorptions break ties beneath it
        # rather than competing with it, since one fold is not worth one block and nothing here says
        # what it is worth. `blocks` is kept as an alias so an existing client does not break.
        key=lambda d: (d["proved"], d["folded"], d["anchored"]), reverse=True)
    return rows, dbp


def state(slim=False):
    now = time.time()
    _tip_now = chain_tip()    # read once: the board must not report a pct and a tip from two scans
    c = db()
    proven = proven_count()   # distinct covered blocks (overlap-safe), not SUM(hi-lo+1) which double-counts
    folded = folded_count()   # blocks inside a range made by FOLDING -- see fold_spans
    blk = blocked_pubkeys()   # moderation takedown list — hide these pubkeys from the public board
    # board window: all verified + claimed, then a few open around the frontier
    _fr_taken, _fr_chain = _frontier_snapshot()   # #339: the blocker judgement below needs to know its age
    fr = _fr_chain[0]
    # rolling window around the frontier: a little behind, then open blocks ahead (synthesised so the
    # board shows what's next to prove even before those range rows exist).
    start = max(0, (fr // RANGE_SIZE) - 1) * RANGE_SIZE
    existing = {r["id"]: r for r in c.execute("SELECT * FROM ranges WHERE lo >= ? ORDER BY lo LIMIT 60", (start,))}
    board = []
    for i in range(18):
        lo = start + i * RANGE_SIZE; hi = lo + RANGE_SIZE - 1
        if lo >= chain_tip(): break
        rid = f"{lo}-{hi}"; r = existing.get(rid)
        if r and r["status"] in ("claimed", "verified"):
            _h = r["handle"] if (r["assignee"] or "").lower() not in blk else "[removed]"
            b = {"id": rid, "lo": lo, "hi": hi, "status": r["status"], "handle": _h}
            if r["status"] == "claimed":
                b["elapsed"] = int(now - (r["claimed_at"] or now))
                b["beat"] = int(now - (r["last_beat"] or r["claimed_at"] or now))
                b["stale"] = b["beat"] > CLAIM_TTL
        else:
            b = {"id": rid, "lo": lo, "hi": hi, "status": "open", "handle": None}
        board.append(b)
    # DISTINCT blocks per contributor (interval-merge) — reconciles with the headline 'proven' by
    # construction; a stored per-submit counter can drift on overlapping submissions.
    _all_provers, _dbp = prover_rows(c, blk)
    # A contributor counts if they did ANY of the three. Someone who only folds or only anchors was
    # invisible here before, which is the whole point of splitting the kinds.
    ncontrib = sum(1 for v in _dbp.values() if v["proved"] or v["folded"] or v["anchored"])
    # Fold OPERATIONS chain-wide, the leaderboard's column summed. `folded` above counts BLOCKS inside a
    # fold; this counts folds, which is what "N of the proven - 1 folds it takes to make one proof" needs.
    folds = sum(v["folded"] for v in _dbp.values())
    # ⚠ THE TOP 8 ONLY. /api/state is polled every ten seconds by the block map, and #35 exists because
    # this payload was once 5.8 MB. The full list is /api/provers, which one page fetches once.
    leaders = _all_provers[:8]
    recent = [dict(range=s["range_id"], handle=(s["handle"] if s["pubkey"].lower() not in blk else "[removed]"),
                   verified=bool(s["verified"]), ts=s["ts"], note=s["note"],
                   # typed so a client need not parse the id: a reorg's audit row is not a proof (REORG §7)
                   kind=("reorg" if str(s["range_id"]).startswith("reorg:") else
                         "spine" if str(s["range_id"]).startswith("spine:") else "range"))
              # 40, not 8: the feed now carries three kinds of work (proved / folded / spine) and the
              # board filters them client-side. At 8 rows a single fast prover fills the window and
              # the other two kinds are invisible under every filter, which is the problem #114 was
              # about. Still a few KB.
              for s in c.execute("SELECT * FROM submissions ORDER BY ts DESC LIMIT 40")]
    # full verified + claimed lists so the client can browse/search/filter any block, not just the
    # frontier window (each is small: claims are few, verified ranges are RANGE_SIZE-coarse).
    vranges = build_vranges(c, blk) if not slim else []
    claims = []
    for r in c.execute("SELECT lo,hi,handle,assignee,claimed_at,last_beat FROM ranges WHERE status='claimed' ORDER BY lo"):
        beat = int(now - (r["last_beat"] or r["claimed_at"] or now))
        claims.append(dict(lo=r["lo"], hi=r["hi"],
                           handle=(r["handle"] if (r["assignee"] or "").lower() not in blk else "[removed]"),
                           elapsed=int(now - (r["claimed_at"] or now)), stale=beat > CLAIM_TTL))
    # #333: pairs a folder has reserved for the next minute, so the board can show folding in progress.
    fold_claims = [dict(result=k, lo=v["lo"], hi=v["hi"],
                        handle=(v["handle"] if (v["pubkey"] or "").lower() not in blk else "[removed]"),
                        elapsed=int(now - v["at"]), expires_in=max(0, int(FOLD_CLAIM_TTL - (now - v["at"]))))
                   for k, v in sorted(live_fold_claims(now).items(), key=lambda kv: kv[1]["lo"])]
    # Blocks parked after MAX_ATTEMPTS, plus how long the frontier has been stuck. Without this a stall
    # is invisible: the frontier is the lowest unproven block, so ONE bad block pins it while every other
    # signal stays green — `proven` keeps climbing as workers prove ahead of the gap, which is exactly
    # how a 45-minute stall went unnoticed on 2026-07-28.
    failed = [dict(id=r["id"], lo=r["lo"], hi=r["hi"], attempts=r["attempts"],
                   last_error=(r["last_error"] or "")[:200],
                   since=int(now - (r["last_failed_at"] or now)))
              for r in c.execute("SELECT id,lo,hi,attempts,last_error,last_failed_at FROM ranges "
                                 "WHERE status='failed' ORDER BY lo")]
    # Find what covers the next needed block by INTERVAL, not by id. Looking up id == str(fr+1) is the
    # same id-vs-interval mistake fixed in the claim path, and it reads exactly backwards once ranges
    # can be wide: with 38000-38999 claimed and being proved, the row whose id is "38000" is a distinct,
    # untouched single-block row, so the blocker reported "open, attempts 0, stalled_for 0" — i.e. it
    # said nothing is happening while a worker was 200 blocks into proving it.
    #
    # A LIVE range covering the block is the real answer; the bare single-block row is the fallback for
    # when nothing covers it (genuinely open, which is the interesting stall case).
    nb = fr + 1
    blocker = c.execute(
        "SELECT id,status,attempts,last_failed_at,claimed_at,verified_at,assignee,handle,last_beat FROM ranges "
        "WHERE lo <= ? AND hi >= ? AND status IN ('claimed','verified','failed') "
        "ORDER BY (hi-lo) ASC LIMIT 1", (nb, nb)).fetchone()
    if blocker is None:
        blocker = c.execute("SELECT id,status,attempts,last_failed_at,claimed_at,verified_at,assignee,handle,last_beat"
                            " FROM ranges WHERE id=?", (str(nb),)).fetchone()
    # #281: measure the stall from when the FRONTIER last moved, not from the blocking row's own
    # timestamp.
    #
    # Two separate reasons the old reading could not work. It exempted `verified` rows, so a range
    # sitting over the blocker reported 0 — even though a verified range covering fr+1 is a stall BY
    # DEFINITION: if it could advance the frontier, fr would already be past it. And the row is the
    # wrong clock anyway, because `claim()` does INSERT OR REPLACE on it: every time a worker takes
    # the blocking block the timestamp resets, so a blocker re-claimed every CLAIM_TTL would look
    # permanently fresh while nothing at all advanced.
    #
    # The frontier's own high-water mark has neither problem. It moves only on real progress, and
    # nothing else writes it.
    row = c.execute("SELECT v FROM meta WHERE k='frontier_mark'").fetchone()
    stalled_for = 0
    try:
        prev_hi, prev_ts = str(row["v"]).split(":", 1) if row else (None, None)
    except Exception:
        prev_hi, prev_ts = None, None          # malformed mark: re-stamp rather than report nonsense
    if prev_hi is None or int(prev_hi) != fr:
        c.execute("INSERT OR REPLACE INTO meta(k,v) VALUES('frontier_mark',?)", (f"{fr}:{now}",))
        c.commit()
    else:
        stalled_for = max(0, int(now - float(prev_ts)))

    # #285: `stalled_for` alone stops meaning "something is wrong" as the frontier climbs. Measured
    # across all 230,000 bundles on 2026-09-12, the median bundle grows 354x with height -- 6 KB near
    # genesis, 2.16 MB by block 220,000 -- and a 1.88 MB block is ~880 segments and ~52 minutes of
    # entirely healthy proving. Above roughly block 180,000 the MEDIAN block takes tens of minutes, so
    # a healthy board would sit at stalled_for 1,800-3,600 permanently and the number added to make a
    # frozen frontier visible would stop distinguishing one.
    #
    # So publish the judgement too, rather than leaving every consumer to infer it. The frontier is
    # merely WAITING when a live worker holds the blocker; it needs a human when:
    #   * a VERIFIED range covers it -- it can never seam onto the frontier (the #281 case);
    #   * nobody holds it and nobody has for longer than a claim cycle -- the work is not being done;
    #   * it has failed its way to MAX_ATTEMPTS.
    _st = blocker["status"] if blocker else "open"
    _att = (blocker["attempts"] if blocker else 0) or 0
    _hold = next(iter(_sponsor_holds(c, nb, nb)), None)
    _pending = None if _hold else next(iter(_sponsor_pending(c, now, nb, nb)), None)
    if _st == "verified" and not _cover_settled(c, nb, _fr_taken):
        # #339: verified after the frontier above was read, so it may seam perfectly; this snapshot cannot say. On
        # 2026-09-15 the live board called 69,737 unseamable 20 s after it was proven, on a clean chain.
        _attn, _attn_why = False, ("a range covering this block was verified moments ago; "
                                   "the frontier has not caught up with it yet")
    elif _st == "verified":
        _attn, _attn_why = True, ("a verified range covers this block but cannot seam onto the frontier; "
                                  "it will never advance until the block is re-proved")
    elif _att >= MAX_ATTEMPTS:
        _attn, _attn_why = True, f"the blocking range has failed {_att} times (MAX_ATTEMPTS={MAX_ATTEMPTS})"
    elif _st == "claimed":
        # ⛔ "a live worker is proving it" was the whole answer, and for block 39,413 it was the whole
        # answer for FIVE HOURS: claimed, re-claimed, heartbeating, zero submissions, needs_attention
        # false. The claim was live every time it was looked at; what nobody could see was that the
        # same worker kept taking it and never finishing.
        #
        # So say WHO holds it and WHAT THEY ARE RUNNING (#293), and stop calling it benign once the
        # frontier has sat through several claim cycles. 39,413 turned out to be #286 — assembling
        # 1,012 segment receipts took 757s against a 600s silence timeout that release removed — and
        # the holder's version is the single fact that would have said so without proving it again.
        _vrow = None
        try:
            if blocker["assignee"]:
                _vrow = c.execute("SELECT last_version FROM contributors WHERE pubkey=?",
                                  (blocker["assignee"],)).fetchone()
        except Exception:
            _vrow = None
        _ver = (_vrow["last_version"] if _vrow else None) or "unknown"
        _who = (blocker["handle"] or "an anonymous prover")
        # ⛔ But "over two claim cycles" alone cannot tell 39,413 from a block that is simply big. Block
        # 55,862 (3,261 segments) held the frontier 2h43m on 2026-09-13 under ONE claim — claimed once,
        # beating until 6 s before its only submission, verified 9,830 s after the claim — and was
        # flagged "may be failing on a bug already fixed" while running the latest release.
        #
        # ⛔ The first attempt at that test compared this claim's age to the STALL's:
        #     _continuous = _claim_age >= stalled_for - CLAIM_TTL
        # `claim()` does INSERT OR REPLACE with claimed_at=now, so every hand-over resets _claim_age
        # while stalled_for keeps growing. Once a block has changed hands even ONCE, the expression can
        # never be true again for the rest of that block's life: the exemption it guards became
        # unreachable, and the current holder was accused however healthily it was proving. Block 74,928
        # on 2026-09-17 — 814 inputs, held 2h37m, beating every ~50 s, by a prover with four completed
        # blocks of 2.3-3.3 h behind it — was reported as "may be failing on a bug already fixed".
        #
        # What actually separates them is how long THIS claim has survived. 39,413 was a
        # kill-retry-reclaim loop (#286: a 757 s assembly against a 600 s silence timeout), so no single
        # claim there ever lived a full cycle. A worker grinding a big block holds one that outlives a
        # cycle and keeps beating. So SETTLED (this claim is older than one claim cycle) AND LIVE (it has
        # beaten within one) is waiting, not stuck — judged on the current claim, never on the history.
        # CLAIM_MAX still caps a hold outright.
        _claim_age = int(now - (blocker["claimed_at"] or now))
        _beat_age = int(now - (blocker["last_beat"] or blocker["claimed_at"] or now))
        _settled = _claim_age >= CLAIM_TTL
        if _CONTROL_BLOCKER_CONTINUOUS:                 # test_blocker_message.py --control
            _settled = _claim_age >= stalled_for - CLAIM_TTL
        _live = _beat_age <= CLAIM_TTL
        if stalled_for > 2 * CLAIM_TTL and not (_settled and _live):
            _attn = True
            if not _live:
                _attn_why = (f"{_who} has held this block for {_claim_age}s but its last heartbeat was "
                             f"{_beat_age}s ago, so no proving progress is landing "
                             f"(hazync-worker/{_ver})")
            else:
                # The block has been re-taken repeatedly — but say that about the BLOCK, not about
                # whoever happens to hold it now. "{who} has re-taken this block" was the misleading
                # half: on a hand-over the current holder inherits an accusation it has not earned,
                # which is what #360 was filed for.
                _attn_why = (f"this block has been re-taken repeatedly and claims keep turning over: "
                             f"the frontier has sat for {stalled_for}s and no single claim has lasted "
                             f"a full cycle (CLAIM_TTL={CLAIM_TTL}). {_who} took it {_claim_age}s ago "
                             f"and is beating (hazync-worker/{_ver}), so a worker is retrying rather "
                             f"than finishing")
        elif stalled_for > 2 * CLAIM_TTL:
            _attn = False
            _attn_why = (f"{_who} has held this block for {_claim_age // 3600}h "
                         f"{_claim_age % 3600 // 60}m and is still heartbeating ({_beat_age}s ago, "
                         f"hazync-worker/{_ver}) — a large block, not a stall")
        else:
            # The same liveness as LIVE_CLAIM_SQL: beaten within CLAIM_TTL, or never beaten and inside CLAIM_GRACE, and
            # younger than CLAIM_MAX. A lapsed claim stays in the table until someone re-claims the block, so without
            # this a dead claim read as "a live worker" (2026-11-12: stopped workers' claims, the frontier moved onto one).
            _holds = (_claim_age < CLAIM_MAX and
                      (_beat_age < CLAIM_TTL if blocker["last_beat"] is not None else _claim_age < CLAIM_GRACE))
            _attn = False
            if _holds:
                _attn_why = f"a live worker is proving it ({_who}, hazync-worker/{_ver})"
            else:
                _attn_why = (f"{_who}'s claim lapsed (last heard from {_beat_age}s ago); the block is open to any "
                             f"prover")
    elif _hold:
        # Normal workers are kept off a held block, so "nobody has held it for a claim cycle" would be a false
        # alarm; the real question is whether the sponsor bot is getting to it.
        _held_for = int(now - (_hold["paid_at"] or now))
        if _held_for > SPONSOR_HOLD_ALERT:
            _attn, _attn_why = True, (f"held for sponsorship #{_hold['id']} for {_held_for}s, longer than "
                                      f"SPONSOR_HOLD_ALERT={SPONSOR_HOLD_ALERT}; normal workers are kept off it, "
                                      f"so only the sponsor bot can move the frontier, and it has not")
        else:
            _attn, _attn_why = False, f"held for sponsorship #{_hold['id']}; the sponsor bot proves it"
    elif _pending:
        # Bounded by the invoice: it expires (or its payment confirms) within SPONSOR_INVOICE_MINUTES, or
        # SPONSOR_CONFIRMING_HOLD while a payment confirms.
        _attn, _attn_why = False, f"waiting for sponsorship #{_pending['id']} to be paid"
    elif stalled_for > CLAIM_TTL:
        _attn, _attn_why = True, (f"nobody has held this block for {stalled_for}s, longer than a claim "
                                  f"cycle (CLAIM_TTL={CLAIM_TTL})")
    else:
        _attn, _attn_why = False, "open and waiting for a prover to take it"
    c.close()
    return {
        # spine_hi sits NEXT TO frontier deliberately. The spine is the only shippable artifact — the
        # single genesis-anchored proof /api/spine/proof serves and the README's 30-second demo
        # downloads — and it is driven by one serial job that, until hazync#74, nothing ran. A stalled
        # spine is INVISIBLE from every other signal: proven climbs, frontier climbs, every gate stays
        # green, and only this number quietly stops. Reporting it beside frontier makes the gap
        # (frontier - spine_hi) a thing you can see rather than something you have to notice.
        # None means no spine at all, which is different from a stale one and should read differently.
        "progress": {"proven": proven, "folded": folded, "folds": folds, "frontier": fr, "tip": _tip_now,
                     "pct": round(100.0*fr/_tip_now, 3) if _tip_now else 0, "contributors": ncontrib,
                     "spine_hi": (spine_head() or {}).get("hi")},
        "failed": failed,
        # `block` is the block the frontier needs next; `id` is the RANGE responsible for it, which is
        # not the same thing once ranges can be wide — reporting str(fr+1) as the id hid a claimed
        # 38000-38999 behind an untouched single-block row of the same name.
        #
        # #281: THIS KEY DID NOT EXIST. `blocker` and `stalled_for` were computed a few lines above and
        # then dropped on the floor — the comment describing them survived, the value never reached the
        # API. So the one signal built to make a frozen frontier visible could not be read by anything:
        # not the board, not a monitor, not a human with curl. The thirteen-hour freeze on 2026-09-11
        # went unreported for two compounding reasons: the `verified` exemption above returned 0, and
        # even that 0 was never published. A signal nobody can read is not a signal.
        "blocked": {"block": nb,
                    "id": blocker["id"] if blocker else None,
                    "status": blocker["status"] if blocker else "open",
                    "attempts": (blocker["attempts"] if blocker else 0) or 0,
                    "sponsorship": _hold["id"] if _hold else None,
                    "stalled_for": stalled_for,
                    "needs_attention": _attn, "why": _attn_why},
        "board": board, "leaderboard": leaders, "recent": recent,
        "vranges": vranges, "claims": claims, "fold_claims": fold_claims, "range_size": RANGE_SIZE,
        "frontier_proof": frontier_proof(),
        "timeline": timeline(fr),
        "signatures": "ed25519" if HAVE_ED else "dev (no signature lib installed)",
        "verify_mode": VERIFY,
    }

def state_cached(slim=False):
    """Serialised /api/state with a short TTL. state() does full-table scans + a frontier walk on every
    call, so under an anonymous GET flood recomputing it per request is the cheapest way to pin the box.
    A ~1.5s cache collapses a burst into one recompute while keeping the board effectively live.

    Slim and full are cached SEPARATELY: they are different payloads, and sharing one slot would serve
    whichever was computed last to both callers."""
    # #265: single-flight. The old "a rare cold-start double-compute is harmless" stopped being rare once a
    # recompute took longer than STATE_TTL under load: every request missed and recomputed at once.
    # #324: background, so the caller that finds it stale is not the one who waits ~3.5 s for the rebuild.
    return _single_flight("state:" + ("slim" if slim else "full"), STATE_TTL,
                          lambda: json.dumps(state(slim=slim)).encode(), background=True)

_MID_CACHE = {"v": None}

# ── zyncAPP facts (ROADMAP R4) ───────────────────────────────────────────────────────────────────────────────────────
# A zyncAPP page (hazync.org/zapp/) asks for counting-trie facts about a script or a coin. They come from `zync-serve`
# (swiftsync-verify), which holds the trie at a proof's tip and runs only on this box (127.0.0.1). The coordinator
# relays a fixed set of read-only paths to it and nothing else. It adds no trust: the page verifies the proof with the
# browser verifier and checks every fact against it, so a wrong answer from here, or from zync-serve, is refused there.
ZYNC_SERVE = os.environ.get("ZYNC_SERVE_URL", "")            # e.g. http://127.0.0.1:8601; unset: no relay (404)
# The proof the fact service's answers are at (ROADMAP O2): a genesis-anchored receipt ending at zync-serve's tip, kept in
# step with it by hazync-lz-zapp-follow. Served as /api/zync/proof so a page fetches the proof and the facts from one
# place; unset or missing: 404 (the page falls back to its shipped proof).
ZYNC_PROOF = os.environ.get("ZYNC_PROOF", "")
_ZYNC_PATH = re.compile(r"^/(tip|trie/balance/[0-9a-f]{2,20000}|trie/history/[0-9a-f]{2,20000}"
                        r"|trie/coin/[0-9a-f]{2,20000}/[0-9a-f]{64}/[0-9]{1,10})$")


ZYNC_RELAY_AT = os.environ.get("ZYNC_RELAY_AT", "0") == "1"

# The coin-liveness zAPP's producer (`hazync-zapp-liveness serve`, docs/libzync/LIVENESS_ZAPP.md §6), local only, over
# the same history as the fact service: /api/zapp/live/<at|tip>/<txid>/<vout>, /api/zapp/live/tip and
# /api/zapp/live/supply/<proof tip>/<height> (a block's coin totals, Bitcoin's supply after it). Untrusted, as the
# facts: the page verifies the board's proof and checks the liveness proof against it and against its own question.
ZAPP_LIVE = os.environ.get("ZAPP_LIVE_URL", "")             # e.g. http://127.0.0.1:8603; unset: 404
_LIVE_PATH = re.compile(r"^/(tip|live/(tip|[0-9]{1,9})/[0-9a-f]{64}/[0-9]{1,10}|supply/[0-9]{1,9}/[0-9]{1,9})$")


# The deposit zAPP's bundle builder (hazync-engine-zapp-deposit.py), local only: /api/zapp/deposit/tip and
# /api/zapp/deposit/deposit/<txid>. Untrusted, as the facts: the page checks the bundle against the reader's own question.
ZAPP_DEPOSIT = os.environ.get("ZAPP_DEPOSIT_URL", "")       # e.g. http://127.0.0.1:8604; unset: 404
_DEPOSIT_PATH = re.compile(r"^/(tip|deposit/[0-9a-f]{64})$")


# The explorer data service (coordinator/explorer_api.py), local only: block contents, transactions and board activity for
# hazync.org's explorer pages, /api/x/*. Read-only; what it says about blocks comes from the node, not from a proof, and
# the pages say so. The query is rebuilt here from whole numbers, never passed on as given.
EXPLORER = os.environ.get("EXPLORER_URL", "")                # e.g. http://127.0.0.1:8606; unset: 404
_X_PATH = re.compile(r"^/x/(blocks\?n=[0-9]{1,2}|block/[0-9]{1,7}|tx/[0-9a-f]{64}|engine|race|edge\?lo=[0-9]{1,7}&n=[0-9]{1,4}|headers\?lo=[0-9]{1,7}&n=[0-9]{1,4})$")


def explorer_relay(path, query):
    """(status, body) for /api/x/<path>: the path checked, and the only query values it takes (n, lo) as whole numbers."""
    q = parse_qs(query or "")
    num = lambda k, d: (q.get(k) or [d])[0]
    if path == "/blocks":
        path = f"/blocks?n={num('n', '8')}"
    elif path == "/edge":
        path = f"/edge?lo={num('lo', '')}&n={num('n', '1000')}"
    elif path == "/headers":
        path = f"/headers?lo={num('lo', '')}&n={num('n', '2016')}"
    return zapp_relay(EXPLORER, _X_PATH, "/x" + path, "explorer data", 16 * 1024 * 1024)


def zapp_relay(base, path_re, path, what, limit):
    """(status, body) for one zAPP producer: only paths matching path_re, only when its URL (base) is set."""
    if not base:
        return 404, f"no {what} service on this coordinator"
    if not path_re.match(path):
        return 400, f"not a {what} path"
    try:
        with urllib.request.urlopen(base.rstrip("/") + path, timeout=150) as r:
            body = r.read(limit + 1)
        if len(body) > limit:
            return 502, f"the {what} service's answer is too large"
        return 200, body
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read(4096)).get("error") or f"refused: {e.code}"
        except Exception:
            msg = f"refused: {e.code}"
        return (e.code if 400 <= e.code < 500 or e.code == 503 else 502), f"the {what} service: {str(msg)[:300]}"
    except Exception as e:
        return 502, f"the {what} service is unreachable: {type(e).__name__}"


def live_relay(path):
    """(status, body) for a liveness request: only /tip and /live/<at|tip>/<txid>/<vout>, only with ZAPP_LIVE_URL set."""
    if not ZAPP_LIVE:
        return 404, "no liveness service on this coordinator"
    if not _LIVE_PATH.match(path):
        return 400, "not a liveness path (/tip, /live/<height|tip>/<txid>/<vout>, /supply/<tip>/<height>)"
    try:
        with urllib.request.urlopen(ZAPP_LIVE.rstrip("/") + path, timeout=30) as r:
            body = r.read(1024 * 1024 + 1)
        if len(body) > 1024 * 1024:
            return 502, "the liveness service's answer is too large"
        return 200, body
    except urllib.error.HTTPError as e:
        return (e.code if 400 <= e.code < 500 else 502), f"the liveness service refused: {e.code}"
    except Exception as e:
        return 502, f"the liveness service is unreachable: {type(e).__name__}"


def zync_relay(path, at=None):
    """(status, body) for a zyncAPP fact request. Only the read-only paths above, only when ZYNC_SERVE_URL is set. `at`
    (ZAPP_FOLLOWER §5, Z4: the height of the proof the page holds; zync-serve's tip mode serves the two newest pinned
    heights) is passed on as `?at=<h>`, a height and nothing else."""
    if not ZYNC_SERVE:
        return 404, "no zyncAPP fact service on this coordinator"
    if not _ZYNC_PATH.match(path):
        return 400, "not a zyncAPP fact path (/tip, /trie/balance/<spk>, /trie/history/<spk>, /trie/coin/<spk>/<txid>/<vout>)"
    # passed on only to a fact service that takes it (ZYNC_RELAY_AT=1: zync-serve's tip mode, set at the Z3 switch); an
    # older zync-serve reads `?at=` as part of the script and refuses the request
    if at is not None and ZYNC_RELAY_AT:
        if not re.fullmatch(r"[0-9]{1,9}", at):
            return 400, "at: a block height"
        path += f"?at={int(at)}"
    try:
        with urllib.request.urlopen(ZYNC_SERVE.rstrip("/") + path, timeout=20) as r:
            body = r.read(8 * 1024 * 1024 + 1)
        if len(body) > 8 * 1024 * 1024:
            return 502, "the fact service's answer is too large"
        return 200, body
    except urllib.error.HTTPError as e:
        return (e.code if 400 <= e.code < 500 else 502), f"the fact service refused: {e.code}"
    except Exception as e:
        return 502, f"the fact service is unreachable: {type(e).__name__}"


def expected_method_id():
    # The guest image id this coordinator verifies against == HOST_BIN's method-id. Exposed via /api/meta
    # so a contributor can pre-flight `host method-id` BEFORE proving, instead of discovering a mismatch
    # only when their first submit is rejected. Cached — a binary's id never changes at runtime.
    if _MID_CACHE["v"] is None and HOST_BIN:
        try:
            r = subprocess.run([HOST_BIN, "method-id"], capture_output=True, text=True, timeout=30)
            _MID_CACHE["v"] = next((t for t in r.stdout.split()
                                    if len(t) == 64 and all(ch in "0123456789abcdef" for ch in t)), None)
        except Exception:
            pass
    return _MID_CACHE["v"]


# ── handover: moving the board from image O to image N at block H (docs/HANDOVER.md §6) ────────────────
#
# LZ_HANDOVER_AT=H names the first block the new image proves. The ERA comes from the host itself: a host whose
# `libzync-lineage` pins a handover AT H is N ("post"); any other host is O ("pre"), capped below H. So the same
# setting is deployed before the switch (it stops O claims reaching H) and after it (restart with N's host).
#   pre:  claims and submissions only below H; folds only of pairs below H.
#   post: claims only above H. Block H is never claimable: it is the handover step, which arrives as a spine
#         ([1..H], genesis-anchored, image N) and is recorded as vrange [1..H] so the frontier walks on to H+1.
#         O's ranges below H stay (verify-any accepts them through the lineage); new ones must end below H.
LZ_HANDOVER_AT = int(os.environ.get("LZ_HANDOVER_AT", "0") or 0)
_LINEAGE_CACHE = {"v": None}


def host_lineage():
    """HOST_BIN's `libzync-lineage`, parsed: {"method_id", "handovers": [{"image", "first_height", "verifier"}],
    "lineage"}. Cached (a binary's lineage never changes). LZ_HANDOVER_ERA=pre|post stands in for it in mock mode."""
    if _LINEAGE_CACHE["v"] is None:
        out = {"method_id": None, "handovers": [], "lineage": "0" * 64}
        if HOST_BIN:
            try:
                r = subprocess.run([HOST_BIN, "libzync-lineage"], capture_output=True, text=True, timeout=30)
                for line in r.stdout.splitlines():
                    t = line.split()
                    if not t:
                        continue
                    if t[0] == "METHOD_ID" and len(t) > 1:
                        out["method_id"] = t[1]
                    elif t[0] == "LINEAGE" and len(t) > 1:
                        out["lineage"] = t[1]
                    elif t[0] == "HANDOVER" and len(t) > 1 and t[1] != "none":
                        kv = dict(x.split("=", 1) for x in t[1:] if "=" in x)
                        out["handovers"].append({"image": kv.get("image"), "first_height": int(kv.get("first_height", 0)),
                                                 "verifier": kv.get("verifier", "same")})
            except Exception:
                return out  # not cached: an unreadable host is retried, never taken for "no handover"
        _LINEAGE_CACHE["v"] = out
    return _LINEAGE_CACHE["v"]


def handover_era():
    """None (no handover configured), "pre" (this host is the predecessor) or "post" (this host pins the handover at
    LZ_HANDOVER_AT)."""
    if not LZ_HANDOVER_AT:
        return None
    forced = os.environ.get("LZ_HANDOVER_ERA")
    if forced in ("pre", "post"):
        return forced
    hs = host_lineage()["handovers"]
    return "post" if hs and hs[-1]["first_height"] == LZ_HANDOVER_AT else "pre"


def era_open(n):
    """Block n may be CLAIMED in this era."""
    e = handover_era()
    if e is None:
        return True
    return n < LZ_HANDOVER_AT if e == "pre" else n > LZ_HANDOVER_AT


def era_refusal(lo, hi):
    """Why a submitted [lo..hi] (not a spine) is outside this era, or None."""
    e = handover_era()
    H = LZ_HANDOVER_AT
    if e == "pre" and hi >= H:
        return (f"range [{lo}..{hi}] reaches block {H}, where this board hands over to a new image: the current image "
                f"proves only blocks below {H}")
    if e == "post" and lo <= H:
        return (f"range [{lo}..{hi}] starts at or below block {H}, the handover: blocks below it were proved by the "
                f"previous image, and block {H} itself arrives as the spine's handover step (hazync spine)")
    return None


def handover_meta():
    """/api/meta's handover field: {height, era, predecessor, done} or None."""
    e = handover_era()
    if e is None:
        return None
    hs = host_lineage()["handovers"]
    head = spine_head() or {}
    try:
        done = int(head.get("hi", 0)) >= LZ_HANDOVER_AT and e == "post"
    except (TypeError, ValueError):
        done = False
    return {"height": LZ_HANDOVER_AT, "era": e, "predecessor": hs[-1]["image"] if (hs and e == "post") else None,
            "done": done}


def _claim_by_nonce(c, pk, nonce, now):
    """The live claim this exact claim request already made, if any (#268) -- see claim()."""
    if not nonce or not pk:
        return None
    r = c.execute("SELECT id FROM ranges WHERE status='claimed' AND assignee=? AND claim_nonce=?"
                  " AND COALESCE(last_beat, claimed_at) > ? AND claimed_at > ?",
                  (pk, nonce, now - CLAIM_TTL, now - CLAIM_MAX)).fetchone()
    return r["id"] if r else None

def claim(body):
    """Hand out the earliest block that is neither proven nor already claimed.

    Width is ONE block. That matters: the objections that removed allocation in #37 were all
    objections to WIDE claims — "one bad block halts everyone" and "width is a reliability bet" were
    about a 67-minute commitment to a 1000-block range, where any failure discarded the lot. At width
    1 a claim is a few seconds of GPU time, so a failure costs a few seconds and the block simply
    reopens.

    No heartbeat. A claim expires CLAIM_TTL seconds after it is taken, whether the worker is alive or
    not, so a worker that dies mid-block leaves nothing to reap — the block reopens by itself. That
    removes the machinery (expiry sweeps, retry counters, orphan detection) without removing the
    ordering benefit that made claims worth having.

    A claim is ADVISORY-ON-TOP: `submit` accepts any height regardless of who claimed it. So a bug
    here can waste effort but can never lock a contributor out, which is the property free-running had
    and the one worth keeping.
    """
    pk = body.get("pubkey", "")
    handle = clean_handle(body.get("handle"), handle_cap(pk))
    # A claim writes the handle to `contributors`, so it takes the same handle rules as a submit.
    if handle_refused(handle, pk): return 400, {"error": "that handle is reserved — please pick another"}
    nonce = str(body.get("nonce") or "")[:64] or None
    # #310: a claim may be signed by its key over "claim:<nonce>:<ts>", the way a beat is. Only a signed claim speaks
    # for its key: the cap and the re-take wait below count signed and unsigned claims apart, so claims anyone can
    # send under a key without holding it cannot use up that key's signed slots or keep its own blocks from it. A
    # claim that carries a signature must verify; it is refused, never quietly treated as unsigned.
    signed = False
    if (body.get("sig") is not None or body.get("ts") is not None) and not _CONTROL_CLAIMS_UNSIGNED:
        try:
            ts = int(body.get("ts"))
        except (TypeError, ValueError):
            return 400, {"error": "a signed claim needs an integer ts (unix seconds)"}
        if not nonce:
            return 400, {"error": "a signed claim needs a nonce"}
        # the nonce is also the claim's id, which POST /api/release must name: the shape it accepts
        if not re.fullmatch(r"[0-9a-fA-F]{16,64}", nonce):
            return 400, {"error": "a signed claim's nonce must be 16 to 64 hex characters (it is the claim's id)"}
        if abs(time.time() - ts) > BEAT_SKEW:
            return 400, {"error": f"claim timestamp outside +/-{BEAT_SKEW}s — check your clock"}
        if not verify_sig(pk, str(body.get("sig") or ""), f"claim:{nonce}:{ts}".encode()):
            return 403, {"error": "the claim signature does not match that pubkey"}
        signed = True
    elif CLAIM_REQUIRE_SIG and not _CONTROL_CLAIMS_UNSIGNED:
        return 403, {"error": "this coordinator accepts only signed claims: update your worker"}
    now = time.time()
    _fr_taken, _fr_chain = _frontier_snapshot()   # read OUTSIDE the lock — see the note at its use below
    _blocker = _fr_chain[0] + 1
    with _lock:
        c = db()
        # #268: a claim whose RESPONSE was lost (client or proxy timeout, a dropped connection) is
        # retried by the worker, and before this each retry took the next free block, orphaning the
        # first for a full CLAIM_TTL -- 19 blocks under the frontier in the 2026-09-11 lock-up. The
        # worker sends one nonce per claim and reuses it on every retry of THAT claim, so a retry gets
        # the block it was already given. A later claim carries a fresh nonce and still cannot re-take
        # its own block, so the 39,318 rule below is untouched. No nonce: exactly the old behaviour.
        again = _claim_by_nonce(c, pk, nonce, now)
        if again:
            c.close()
            return 200, {"ok": True, "range": again, "ttl": CLAIM_TTL,
                         "note": "claimed for %d minutes; submissions are accepted for any height regardless"
                                 % int(CLAIM_TTL / 60)}
        # CLAIM_OPEN_MAX: a key already holding that many live claims gets no more until one is proven or
        # lapses. Counted with the liveness `held` uses, so a finished or released claim frees its slot and a
        # slow prover that beats keeps its blocks. A retry of a claim this key already made was answered
        # above, so a lost response is never refused.
        if CLAIM_OPEN_MAX > 0 and pk:
            open_n = c.execute("SELECT COUNT(*) FROM ranges WHERE assignee=? AND COALESCE(claim_signed, 0)=? AND "
                               + LIVE_CLAIM_SQL, (pk, int(signed)) + _live_claim_args(now)).fetchone()[0]
            if open_n >= CLAIM_OPEN_MAX:
                c.close()
                return 429, {"error": f"this key already holds {open_n} claimed blocks that are not finished "
                                      f"(at most {CLAIM_OPEN_MAX}): prove one, or let one lapse, before claiming "
                                      f"another",
                             "open_claims": open_n, "max": CLAIM_OPEN_MAX, "signed": signed}
        ip = str(body.get("_client_ip") or "")
        if CLAIM_NEW_IP_MAX > 0 and ip and ip not in RATE_EXEMPT:
            has_work = c.execute("SELECT COALESCE(blocks, 0) FROM contributors WHERE pubkey=?", (pk,)).fetchone()
            if not (has_work and has_work[0] > 0):
                new_n = c.execute("SELECT COUNT(*) FROM ranges r WHERE r.claim_ip=? AND " + LIVE_CLAIM_SQL.replace(
                                      "status", "r.status").replace("last_beat", "r.last_beat").replace(
                                      "claimed_at", "r.claimed_at")
                                  + " AND NOT EXISTS (SELECT 1 FROM contributors k WHERE k.pubkey=r.assignee"
                                    " AND COALESCE(k.blocks, 0) > 0)", (ip,) + _live_claim_args(now)).fetchone()[0]
                if new_n >= CLAIM_NEW_IP_MAX:
                    c.close()
                    return 429, {"error": f"keys with no proven block yet hold {new_n} claimed blocks from your address "
                                          f"(at most {CLAIM_NEW_IP_MAX}): once a key has a proven block it is limited "
                                          f"only by its own cap", "new_ip_claims": new_n, "max": CLAIM_NEW_IP_MAX}
        proven, held = coverage_and_held(c, now)
        # CLAIM_RETAKE_WAIT: the blocks this key's own never-beaten claims let lapse are held FOR THIS KEY, in both
        # the frontier re-offer and the scan below. Every other key is offered them as soon as the grace ends.
        if pk and CLAIM_RETAKE_WAIT > 0:
            held = held | {r["lo"] for r in c.execute(
                "SELECT lo FROM ranges WHERE assignee=? AND COALESCE(claim_signed, 0)=? AND status='claimed'"
                " AND last_beat IS NULL AND claimed_at > ?", (pk, int(signed), now - CLAIM_RETAKE_WAIT))}
        # A claim blocks EVERY worker for CLAIM_TTL, including the one that made it. That looks like a
        # bug — a worker locked out of retrying its own failed block — and on 2026-08-01 it was
        # "fixed" so a worker could re-pick its own claim. That was wrong, and reverted the same day.
        #
        # The block it was meant to unstick (39,318) does not fail fast: it HANGS the prover for over
        # an hour (its bundle is 1,098,218 bytes against ~4 KB for its neighbours — see the issue).
        # With self-reclaim allowed, the worker retried that same block forever and proved nothing
        # else. The hour-long lockout is not an oversight, it is the rate limit that keeps one bad
        # block from consuming a worker: the hole persists, but the fleet makes progress, which is the
        # trade #37 argued for in the first place.
        # A claim is held while the worker is ALIVE, not for a fixed wall-clock hour.
        #
        # Expiry used to be measured from when the claim was taken, with no heartbeat, on the
        # reasoning that at width 1 a claim is a few seconds of GPU. That holds for early blocks and
        # breaks for real ones: block 741,000 (670 inputs) is a MEASURED 3,275s = 55 min, which
        # finishes five minutes inside a 3600s expiry. Anything larger expired mid-prove, the
        # coordinator handed the same block to someone else, and two provers burned identical
        # GPU-hours — invisibly, because the loser's submission is discarded as "already proven".
        #
        # So: liveness from last_beat (refreshed by POST /api/beat while a prove is in flight), and
        # CLAIM_MAX as a hard ceiling so a wedged-but-beating worker cannot hold a block forever.
        # A worker that dies stops beating and the block reopens in CLAIM_TTL, exactly as before.
        # Workers that predate the beat send none, so COALESCE falls back to claimed_at and they keep
        # the old behaviour rather than breaking.
        _ceiling = provable_tip()          # what the bridge can serve, not a hardcoded chain height
        # #281: the block the CHAIN needs comes before the block the board merely lacks.
        #
        # `proven` above is COVERAGE, and coverage is a different question from "does the frontier
        # advance". A range can cover frontier+1 and still be unable to seam onto it: a bad-bounds
        # range (refused at submit since #283), or — still possible, and not fixable at submit — a
        # proof of the right HEIGHT against the wrong predecessor state. A fork, or a stale bundle
        # after a reorg. Width 1 makes that trivial to submit and nothing rejects it, because proving
        # out of order is the whole design and the coordinator cannot know which predecessor is real.
        #
        # Whenever that happens the scan below walks straight past the one block that would unstick
        # the board — it is "proven", after all — and the frontier stops for good while `proven` keeps
        # climbing. That is the 30,050 freeze, and it cost thirteen hours.
        #
        # If frontier+1 is COVERED and the frontier still has not moved past it, the cover cannot
        # seam: if it could, the frontier would already be beyond it. So hand that block out again.
        # `held` still applies, so this re-offers at most once per CLAIM_TTL — the same hour-long rate
        # limit that stops one bad block consuming a worker, and the reason this cannot become a
        # re-prove loop. A block proved twice costs one prove; a frontier frozen on a bad cover costs
        # everything above it.
        #
        # `_blocker` is read BEFORE the lock, deliberately: _frontier_chain scans every vrange on a
        # cache miss (41k rows on the live board) and holding the global write lock across that would
        # jam every claim, beat and submit — the #265 failure.
        #
        # ⛔ #339: that stale frontier is NOT harmless. `proven` is read under the lock, so a submit for
        # frontier+1 committing between the two reads makes the block look covered-but-unseamable. It was
        # re-offered, and the INSERT OR REPLACE below turned its VERIFIED row back into a claim, losing
        # receipt_sha and verified_at: nine rows on the live board, 2026-09-13/14, each claimed within a
        # second of its proof landing. The overwrite itself has to stay (submit() refuses a verified row, so
        # a #281 re-proof could never land), so the judgement is what changes: re-offer only a cover the
        # frontier snapshot had already seen. A real #281 blocker waits FRONTIER_SETTLE longer, no more.
        if (_blocker < _ceiling and _blocker in proven and _blocker not in held and era_open(_blocker)
                and witness_available(_blocker) and _cover_settled(c, _blocker, _fr_taken)):
            h = _blocker
        else:
            h = 1
            # handover: in N's era blocks up to H are not N's to prove, so the scan starts above H
            if handover_era() == "post":
                h = LZ_HANDOVER_AT + 1
            # D1 (REORG.md §19): TIP_CLAIM_FIRST=1 hands out the tip run's blocks (from TIP_FROM) before the backfill's
            h = _claim_scan(h, _ceiling, proven, held, tip_first=TIP_CLAIM_FIRST and tip_capable(c, pk, body))
            if h is None:
                c.close()
                return 409, {"error": "nothing available to claim"}
        # An UPSERT, not INSERT OR REPLACE (beta.1 review, 02.12.2026): REPLACE deleted the row, so every claim set
        # attempts and env_failures back to 0 and failures never added up across claims: a block that always fails at
        # submit was claimed, failed and re-claimed for ever, never reaching MAX_ATTEMPTS. The failure-tracking columns
        # now survive a claim (hazync-unpark.py resets them); every other column is reset exactly as REPLACE did,
        # including a VERIFIED row's receipt_sha / verified_at (#339: a #281 re-offer must be able to land).
        c.execute("INSERT INTO ranges(id,lo,hi,status,assignee,handle,claimed_at,claim_nonce,claim_signed,claim_ip) "
                  "VALUES(?,?,?,'claimed',?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET lo=excluded.lo, hi=excluded.hi, "
                  "status='claimed', assignee=excluded.assignee, handle=excluded.handle, claimed_at=excluded.claimed_at, "
                  "claim_nonce=excluded.claim_nonce, claim_signed=excluded.claim_signed, claim_ip=excluded.claim_ip, "
                  "receipt_sha=NULL, verified_at=NULL, last_beat=NULL",
                  (str(h), h, h, pk, handle, now, nonce, int(signed), ip or None))
        # A contributor may claim long before they ever submit — and if their worker cannot finish,
        # they never submit at all. That is the case this whole thing exists to diagnose, so the
        # version is recorded HERE as well, on a row that may not exist until their first proof.
        c.execute("INSERT OR IGNORE INTO contributors(pubkey,handle,first_seen) VALUES(?,?,?)",
                  (pk, handle, now))
        note_client_version(c, pk, body)
        c.commit()
        c.close()
    return 200, {"ok": True, "range": str(h), "ttl": CLAIM_TTL,
                 "note": "claimed for %d minutes; submissions are accepted for any height regardless"
                         % int(CLAIM_TTL / 60)}


# TIP_CLAIM_FIRST hands tip blocks first only to a worker that can prove one in reasonable time (review round 2, NEW):
# a mainnet tip block on a 4 GB card would hold the block for hours or fail. The board knows nothing about a card, so
# the worker says it (`"tip": true` in its claim, HAZYNC_TIP=1: the operator's statement for that box), or it has EARNED
# it: one of its single tip blocks (>= TIP_FROM) verified within TIP_CLAIM_EARNED_S of its claim. Everyone else gets
# the backfill first, and tip blocks only once nothing below X is open, as without TIP_CLAIM_FIRST.
TIP_CLAIM_EARNED_S = float(os.environ.get("TIP_CLAIM_EARNED_S", "3600"))


def tip_capable(c, pk, body):
    """Does this claim get tip blocks first? (TIP_CLAIM_FIRST)"""
    if (body or {}).get("tip") is True:
        return True
    if not pk or not TIP_FROM:
        return False
    return c.execute("SELECT 1 FROM vranges v JOIN ranges r ON r.id = v.id WHERE v.pubkey=? AND v.lo = v.hi AND v.lo >= ? "
                     "AND r.claimed_at IS NOT NULL AND r.verified_at IS NOT NULL AND r.assignee=? "
                     "AND r.verified_at - r.claimed_at <= ? LIMIT 1", (pk, TIP_FROM, pk, TIP_CLAIM_EARNED_S)).fetchone() is not None


def _claim_scan(start, ceiling, proven, held, tip_first=None):
    """The first block claim() may hand out at or above `start` and below `ceiling`, or None: open (not proven, not
    held), in the open era, with a witness. The gap no run serves (_skip_gap) is jumped. With a tip run and
    TIP_CLAIM_FIRST=1, the tip run's blocks [TIP_FROM, ceiling) are scanned before [start, TIP_FROM)."""
    board = _board_servable_high()
    def scan(h, top):
        while h < top:
            g = _skip_gap(h, board)
            if g != h:
                h = g
                continue
            if h not in proven and h not in held and era_open(h) and witness_available(h):
                return h
            h += 1
        return None
    if TIP_FROM and (TIP_CLAIM_FIRST if tip_first is None else tip_first) and start < TIP_FROM:
        got = scan(TIP_FROM, ceiling)
        return got if got is not None else scan(start, min(ceiling, TIP_FROM))
    return scan(start, ceiling)


def beat(body):
    """Refresh a claim the caller already holds, so a long prove is not stolen out from under it.

    Deliberately the smallest thing that solves the problem: it moves one timestamp. None of the
    machinery #37 removed comes back — no expiry sweep, no retry counters, no orphan detection. A
    worker that stops beating simply stops holding the claim, which is the pre-existing behaviour.

    Only the assignee may beat their own claim, and it cannot resurrect an expired or verified one:
    a block that already reopened has been handed on, and quietly taking it back would produce the
    duplicate work this exists to prevent.
    """
    rid, pk = body.get("range"), body.get("pubkey", "")
    if not rid or not pk:
        return 400, {"error": "range and pubkey required"}
    if not parse_any_range(rid):
        return 400, {"error": "invalid range id"}

    # A beat used to be authenticated by ASSIGNEE MATCH alone, and pubkeys are public on the board — so
    # anyone could renew anyone else's claim and hold a block out of the reopen pool (audit #5, L-2).
    # A SIGNATURE IS NOW REQUIRED.
    #
    # Landed as a hard requirement rather than phased in, because this ships with a guest re-baseline:
    # every proof made against the old id is invalid, so every worker must take the new release anyway.
    # A protocol break costs nothing at exactly this moment, and phasing would have left the hole open
    # for a full release cycle for no benefit — an attacker just omits the field.
    #
    # The signed message is "<rid>:<ts>", not "<rid>". Signing the id alone leaves a captured beat
    # replayable forever: an attacker who saw one legitimate beat could keep the claim alive after the
    # holder ABANDONED it, which is the griefing case this is meant to stop. Binding a timestamp
    # collapses that to BEAT_SKEW seconds. CLAIM_MAX remains the outer bound in every case.
    sig, ts = body.get("sig", ""), body.get("ts")
    if not sig:
        return 401, {"error": "beat must be signed: sig over '<range>:<ts>' (ed25519)"}
    if not is_hex(pk, 32) or not is_hex(sig, 64):
        return 400, {"error": "pubkey must be 32-byte hex and sig 64-byte hex (ed25519)"}
    # ts is INTEGER unix seconds, and that is part of the protocol rather than a preference.
    #
    # The signed message is built by formatting ts, so client and server must render the SAME
    # characters or the signature cannot verify. An earlier revision accepted any number and used
    # float(), which silently coupled the wire format to Python's float repr: the reference worker
    # signs f"{time.time()}" and it agreed with itself, so it passed. Any other client sending the
    # obvious thing — a whole-number JSON timestamp, as JWT iat/exp do — signs "<rid>:1754305000",
    # the server rebuilds "<rid>:1754305000.0", and the beat is rejected 403 "signature does not
    # verify for that pubkey": an error blaming the KEY for what is a number-formatting mismatch,
    # on a public multi-operator board where third-party workers are the point. Found by testing a
    # non-Python client's encoding against a live coordinator, not by reading this back.
    #
    # Integer seconds removes the ambiguity outright, and BEAT_SKEW is 120s so sub-second precision
    # buys nothing. A non-integer is now a CLEAR 400 naming the canonical form, instead of a 403
    # pointing at the wrong thing.
    if isinstance(ts, bool) or not isinstance(ts, (int, float)):
        return 400, {"error": "ts required (unix seconds), and must be a number"}
    if float(ts) != int(ts):
        return 400, {"error": "ts must be INTEGER unix seconds — the signed message is '<range>:<ts>' "
                              "with ts rendered as a whole number"}
    ts = int(ts)
    # Reject a beat from outside the window in BOTH directions. A far-future ts would otherwise be a
    # signature that stays valid indefinitely — the replay hole reintroduced by the caller's clock.
    if abs(time.time() - ts) > BEAT_SKEW:
        return 400, {"error": f"beat timestamp outside +/-{BEAT_SKEW}s — check your clock"}
    if not verify_sig(pk, sig, f"{rid}:{ts}".encode()):
        return 403, {"error": "beat signature does not verify for that pubkey"}
    now = time.time()
    with _lock:
        c = db()
        r = c.execute("SELECT status, assignee, claimed_at FROM ranges WHERE id=?", (rid,)).fetchone()
        if not r or r["status"] != "claimed" or (r["assignee"] or "") != pk:
            c.close()
            return 409, {"error": "not your claim (or it has expired and been handed on)"}
        if (r["claimed_at"] or now) < now - CLAIM_MAX:
            c.close()
            return 409, {"error": "claim held past CLAIM_MAX — release it and re-claim"}
        c.execute("UPDATE ranges SET last_beat=? WHERE id=?", (now, rid))
        c.commit()
        c.close()
    return 200, {"ok": True, "held_for": CLAIM_TTL}


# ---- claim release (#725) ------------------------------------------------------------------------
# A worker that stops (the Windows app closed, a proving window over, run-workers.sh --stop) used to
# leave its claim to lapse: up to CLAIM_TTL with no beat, CLAIM_GRACE if it had never beaten. On
# 14.11.2026 block 1807 sat that way, held by a stopped Windows app. POST /api/release hands the block
# back at once.
#
#   body: {range, claim, pubkey, nonce, ts, sig}
#   sig = ed25519 by pubkey over "release:<range>:<claim>:<nonce>:<ts>"
#
# A release gives back ONE claim: the key's LIVE claim on the block, and only if it is the claim the
# release names. `claim` is the nonce that claim was made with (POST /api/claim's `nonce`, kept on the
# row as claim_nonce; a signed claim's nonce is 16 to 64 hex characters). Naming the block alone was
# not enough: a release in flight for an OLD claim could free a block the same key had just claimed
# AGAIN (the worker's own SIGTERM release, a fresh claim of the same block, then the Windows app's
# `hazync-worker release` for the first claim, with a new release nonce; or a claim that lapsed and
# was re-taken before a slow release landed). Such a release is refused with 409 "not this claim".
# A lapsed, verified, parked or someone else's claim, and a claim made with no releasable id (an
# unsigned claim), are refused too, each left exactly as it is. ts is integer seconds within
# BEAT_SKEW, as for a beat.
#
# The release nonce makes a retry safe: the same signed release sent again (a lost response, or a
# replay by someone who saw it) gets the first answer back and changes nothing. Nonces are remembered
# in memory for 2 x BEAT_SKEW, after which the timestamp alone refuses the message. A restart forgets
# them, which costs nothing now: a replayed release still names its own claim, never a later one.
#
# The released row goes back to status 'open', as if never claimed: it is no longer listed among the
# board's claims, claim() offers it to anyone (its releaser included) straight away, and it stops
# counting against the releaser's CLAIM_OPEN_MAX. Each release prints one journal line.
#
# ⚠ DEPLOY ORDER: the coordinator before the worker and the app. A worker that names its claim is
# refused by a coordinator that predates this (its signature covers a different message), and the
# claim then lapses by itself; a coordinator that requires the claim refuses a worker that sends none.
_release_seen = {}                # nonce -> (pubkey, range, code, body, at, claim)
# Set only by test_claim_release.py --control: any signed release frees any claim, whoever holds it.
_CONTROL_RELEASE_UNCHECKED = False
# Set only by test_release_by_claim.py --control: a release frees the key's claim whichever claim it names.
_CONTROL_RELEASE_ANY_CLAIM = False
_release_lock = threading.Lock()


def release(body):
    """Give a claimed block back before its claim lapses (#725). See the block comment above."""
    rid, pk = str(body.get("range") or ""), str(body.get("pubkey") or "")
    sig, nonce, ts = str(body.get("sig") or ""), str(body.get("nonce") or ""), body.get("ts")
    claim_id = str(body.get("claim") or "")
    if not rid or not pk:
        return 400, {"error": "range and pubkey required"}
    if not is_hex(pk, 32) or not is_hex(sig, 64):
        return 400, {"error": "a release must be signed: pubkey 32-byte hex, sig 64-byte hex (ed25519) over "
                              "'release:<range>:<claim>:<nonce>:<ts>'"}
    if not re.fullmatch(r"[0-9a-fA-F]{16,64}", claim_id):
        return 400, {"error": "a release must name the claim it gives back: `claim` = the nonce that claim was made "
                              "with (16 to 64 hex characters; `hazync run` prints it on its 'claimed block' line)"}
    if not re.fullmatch(r"[0-9a-fA-F]{16,64}", nonce):
        return 400, {"error": "a release needs a nonce of 16 to 64 hex characters"}
    if isinstance(ts, bool) or not isinstance(ts, int):
        return 400, {"error": "ts must be INTEGER unix seconds (the signed message renders it as a whole number)"}
    now = time.time()                 # one clock for the skew check and the nonce memory, so they cannot disagree
    if abs(now - ts) > BEAT_SKEW:
        return 400, {"error": f"release timestamp outside +/-{BEAT_SKEW}s — check your clock"}
    if not verify_sig(pk, sig, f"release:{rid}:{claim_id}:{nonce}:{ts}".encode()) and not _CONTROL_RELEASE_UNCHECKED:
        return 403, {"error": "the release signature does not verify for that pubkey"}
    with _release_lock:
        for k in [k for k, v in _release_seen.items() if v[4] < now - 2 * BEAT_SKEW]:
            del _release_seen[k]
        seen = _release_seen.get(nonce)
        if seen:
            if seen[0] == pk and seen[1] == rid and seen[5] == claim_id:
                return seen[2], dict(seen[3], repeat=True)
            return 409, {"error": "that nonce was already used: sign each release with a fresh one"}
        # Still under _release_lock (always taken before _lock, and only here), so two copies of one release
        # arriving together cannot both reach the table: the second waits and gets the first one's answer.
        code, out = _release_row(rid, pk, claim_id, now)
        _release_seen[nonce] = (pk, rid, code, out, now, claim_id)
    return code, out


def _release_row(rid, pk, claim_id, now):
    """The table half of release(): (code, body). Caller holds _release_lock."""
    with _lock:
        c = db()
        try:
            r = c.execute("SELECT status, assignee, handle, claimed_at, claim_nonce FROM ranges WHERE id=?",
                          (rid,)).fetchone()
            live = r is not None and c.execute("SELECT 1 FROM ranges WHERE id=? AND " + LIVE_CLAIM_SQL,
                                               (rid,) + _live_claim_args(now)).fetchone() is not None
            if r is None:
                code, out = 404, {"error": f"no claim on {rid} to release"}
            elif r["status"] == "verified":
                code, out = 409, {"error": f"{rid} is already proven: there is no claim left to release",
                                  "status": "verified"}
            elif r["status"] != "claimed" or ((r["assignee"] or "") != pk and not _CONTROL_RELEASE_UNCHECKED):
                code, out = 409, {"error": f"not your claim: {rid} is not held by this key", "status": r["status"]}
            elif not live:
                code, out = 409, {"error": f"your claim on {rid} has already lapsed: the block is open to any "
                                           f"prover", "status": "lapsed"}
            elif not re.fullmatch(r"[0-9a-fA-F]{16,64}", r["claim_nonce"] or "") and not _CONTROL_RELEASE_ANY_CLAIM:
                # an unsigned claim (any nonce, or none): it has no id a release can name, so it lapses by itself
                code, out = 409, {"error": f"your claim on {rid} was made without a claim id a release can name "
                                           f"(an unsigned claim): it cannot be released, and lapses by itself",
                                  "status": "unreleasable"}
            elif r["claim_nonce"].lower() != claim_id.lower() and not _CONTROL_RELEASE_ANY_CLAIM:
                # This key holds the block, but under a claim made after the one this release names (a re-claim):
                # that claim is not the release's to give back, and it is left exactly as it is.
                code, out = 409, {"error": f"not this claim: this key holds {rid} under a later claim than the one "
                                           f"this release names, and that claim stays", "status": "reclaimed"}
            else:
                c.execute("UPDATE ranges SET status='open', last_beat=NULL, claim_nonce=NULL "
                          "WHERE id=? AND status='claimed'", (rid,))
                c.commit()
                held = int(now - (r["claimed_at"] or now))
                print(f"[release] block {rid} released by {r['handle'] or pk[:12]} after {held}s", flush=True)
                code, out = 200, {"ok": True, "released": rid,
                                  "note": f"{rid} is open to any prover again"}
        finally:
            c.close()
    return code, out

# ---- heartbeat rejection log ---------------------------------------------------------------------
# The first third-party contributor (bip-448, 2026-09-11) sent 404 beats over ten hours and every one
# was rejected 409 -- and nothing on this side recorded why. log_message() above silences the access
# log, beat() never sees the client address, and the 409 text cannot say whether the range does not
# exist, was never theirs, has been verified, or was theirs and expired. Diagnosing it took nginx logs
# on another box and guesswork about the one question that mattered: WHICH claim did the worker think
# it held? So every rejected beat is logged with the caller, the reason, and -- for a 409 -- what the
# database actually holds for that range. The API response is unchanged.
#
# Identical rejections (same ip, pubkey, range, code, reason) are logged once per BEAT_LOG_WINDOW
# seconds with a count of the ones suppressed in between: a stuck worker beating every 90 s must not
# bury the journal, and neither can someone replaying bad beats inside the rate limit.
BEAT_LOG_WINDOW = int(os.environ.get("BEAT_LOG_WINDOW", "600"))
_beat_log_seen = {}                 # key -> [last_logged_ts, suppressed_since]
_beat_log_lock = threading.Lock()

def _beat_range_state(rid, pk):
    """What the DB holds for a beaten range, relative to the caller: the fact a 409 cannot carry."""
    try:
        c = db()
        r = c.execute("SELECT status, assignee, claimed_at, last_beat FROM ranges WHERE id=?",
                      (rid,)).fetchone()
        who = c.execute("SELECT handle FROM contributors WHERE pubkey=?", (pk,)).fetchone()
        c.close()
    except Exception as e:                       # a logging aid must never break the request
        return f"state=<db error: {e}>"
    tag = f"handle={who['handle']!r} " if who else "handle=<not a contributor> "
    if not r:
        return tag + "state=no-such-range"
    now = time.time()
    a = r["assignee"] or ""
    holder = "caller" if a == pk else (a[:16] or "none")
    age = lambda t: f"{now - t:.0f}s ago" if t else "never"
    return (tag + f"state={r['status']} assignee={holder} claimed={age(r['claimed_at'])} "
            f"last_beat={age(r['last_beat'])}")

def log_beat_rejection(ip, body, code, obj):
    if not isinstance(body, dict):
        body = {}
    rid = str(body.get("range", ""))[:48]
    pk = str(body.get("pubkey", ""))[:64]
    reason = str((obj or {}).get("error", ""))[:120]
    key = (ip, pk, rid, code, reason)
    now = time.time()
    with _beat_log_lock:
        e = _beat_log_seen.get(key)
        if e and now - e[0] < BEAT_LOG_WINDOW:
            e[1] += 1
            return False
        suppressed = e[1] if e else 0
        _beat_log_seen[key] = [now, 0]
        if len(_beat_log_seen) > 10000:          # bound memory against key churn
            for k in [k for k, v in _beat_log_seen.items() if now - v[0] >= BEAT_LOG_WINDOW]:
                del _beat_log_seen[k]
    state = _beat_range_state(rid, pk) if code == 409 else ""
    more = f" (+{suppressed} identical since the last line)" if suppressed else ""
    print(f"[beat-rejected] {code} ip={ip} pubkey={pk[:16]} range={rid!r} ts={body.get('ts')!r} "
          f"reason={reason!r} {state}{more}".rstrip(), flush=True)
    return True

def witness_available(blk):
    """True if a witness for `blk` can be served. Free-running proving needs arbitrary heights, and
    the bridge already provides them — the lookup is a direct file path with no frontier window."""
    for f in _bridge_files(blk) \
             + [os.path.join(WITNESS, f"block_{blk}.json")]:
        if os.path.exists(f):
            return True
    return False


def _overlapping_vrange(c, lo, hi):
    """The lowest verified range sharing at least one block with [lo..hi], or None."""
    return c.execute("SELECT id,lo,hi FROM vranges WHERE lo <= ? AND hi >= ? ORDER BY lo LIMIT 1",
                     (hi, lo)).fetchone()


def _tiled_by_verified(c, lo, hi):
    """True if verified ranges lying INSIDE [lo..hi] tile it exactly, leaving no gap (H9 contiguity).

    This is the "genuine fold" test. A fold re-expresses work the board has already verified, so its
    span is always tiled by its own children. A leaf proof of fresh territory is not tiled at all, and
    does not need to be. The shape that is NEITHER — a wide range starting INSIDE existing coverage
    but not backed by it — is the one that can never seam, and this is what separates it from the
    other two.

    Height contiguity only. The full boundary seam (in_bhash/out_bhash) is enforced where it actually
    decides something, in `_frontier_chain`; requiring it here would reject a legitimate re-fold for
    no gain, since the receipt itself has already been STARK-verified for exactly this [lo..hi].
    """
    rows = [dict(r) for r in c.execute(
        "SELECT lo,hi FROM vranges WHERE lo >= ? AND hi <= ? ORDER BY lo", (lo, hi)).fetchall()]
    reach = lo - 1
    while reach < hi:
        nxt = max((r["hi"] for r in rows if r["lo"] <= reach + 1 and r["hi"] > reach), default=None)
        if nxt is None:
            return False
        reach = nxt
    return True


def already_proven_body(r):
    """The 409 for a range that already has its own proof: who proved it, and where to check it.

    Keeps the words "already proven" -- the worker matches them to treat a lost race as success."""
    rid, lo, hi = r["id"], r["lo"], r["hi"]
    c = db()
    try:
        v = c.execute("SELECT handle, pubkey FROM vranges WHERE id=?", (rid,)).fetchone()
    finally:
        c.close()
    who = None
    if v:
        who = "[removed]" if (v["pubkey"] or "").lower() in blocked_pubkeys() else v["handle"]
    what = f"block {lo}" if lo == hi else f"[{lo}..{hi}]"
    by = f", by {who}" if who else ""
    return {"error": f"already proven: {what} has its own proof{by}. Proving it again adds nothing -- anyone "
                     f"can check that proof in seconds: download /api/proof/{rid} and verify it. "
                     f"`hazync run` with no argument picks a block nobody has proven.",
            "already_proven": True, "proof": f"/api/proof/{rid}", "by": who}

def submit(body):
    rid, pk = body.get("range"), body.get("pubkey", "")
    sig, receipt_b64 = body.get("sig", ""), body.get("receipt", "")
    handle = clean_handle(body.get("handle"), handle_cap(pk))
    if not (rid and pk and receipt_b64): return 400, {"error": "range, pubkey, receipt required"}
    if handle_refused(handle, pk): return 400, {"error": "that handle is reserved — please pick another"}
    if not parse_any_range(rid): return 400, {"error": "invalid range id"}
    _genesis = genesis_refusal(*parse_any_range(rid))    # before any row, signature or verification
    if _genesis: return _genesis
    _spelling = range_id_refusal(rid, *parse_any_range(rid))   # likewise: one id per range
    if _spelling: return _spelling
    _era = era_refusal(*parse_any_range(rid))                 # handover: outside this image's blocks (docs/HANDOVER.md)
    if _era: return 409, {"error": _era}
    # #281: refuse a wide range that starts INSIDE existing coverage without being backed by it.
    #
    # `_frontier_chain` needs `prev.hi + 1 == lo` EXACTLY (H9), so such a range can never join the
    # genesis chain. Accepting it is worse than useless: the blocks it covers then look proven to
    # `claim()`, which is coverage-based, so the gap is never handed out again and the frontier stops
    # permanently. That is how [30000..30050] followed by [30050..30100] — inclusive bounds, one block
    # of overlap — froze the board at 30,050 for thirteen hours on 2026-09-11, while `proven` kept
    # climbing and `stalled_for` reported 0 because a VERIFIED row sat over the blocker.
    #
    # #281, the structural half: A WIDE RANGE MUST BE A FOLD. Only a single block may introduce new
    # coverage; anything wider has to be backed by ranges already verified, tiling it exactly.
    #
    # #283 allowed a second shape -- a wide range over fresh territory -- and that is what made bad
    # bounds expressible at all. It cannot produce the 30,050 freeze on its own (a fresh range above
    # the frontier leaves an ordinary hole, which claim() hands out), but it lets `proven` count blocks
    # no single proof ever covered, so coverage and per-block work drift apart and every consumer of
    # coverage has to be defensive about it. With this rule they do not: covered == proved, one block
    # at a time, and the fold tree only ever re-expresses what is already there.
    #
    # The worker submits its blocks as it proves them (`submit_leaves`), so a wide `hazync run lo-hi`
    # still works end to end -- the leaves land first and the fold that follows is backed by them.
    #
    # ⚠ A worker OLDER than this sends the wide range alone and will be refused. That is a protocol
    # break, taken deliberately and with a message that says exactly what to do, rather than leaving a
    # shape whose only legitimate use is one the current client no longer needs.
    #
    # No genesis-seed exemption: `[0..hi]` used to skip this rule outright (`_lo > 0`), which let it add
    # `hi` blocks of coverage with no per-block receipt beneath it -- the one G1 hole #281 left. Block 0
    # is now refused above (genesis_refusal), before this rule is ever reached.
    _lo, _hi = parse_any_range(rid)
    if _hi > _lo:                      # width 1 introduces coverage; wider must be a fold
        with _lock:
            c = db()
            _backed = _tiled_by_verified(c, _lo, _hi)
            _clash = None if _backed else _overlapping_vrange(c, _lo, _hi)
            c.close()
        if not _backed:
            _msg = (f"range [{_lo}..{_hi}] is {_hi - _lo + 1} blocks wide but the board does not hold "
                    f"proofs for all of them, so this is not a fold. Submit each block on its own "
                    f"first, then the range that folds them -- `hazync run {_lo}-{_hi}` does that for "
                    f"you from v0.21.4. Only a single block may cover ground nothing has covered yet.")
            if _clash and _clash["lo"] <= _lo <= _clash["hi"]:
                _msg += (f" Note [{_clash['lo']}..{_clash['hi']}] is already verified: start at "
                         f"{_clash['hi'] + 1}, not {_lo} — range bounds are INCLUSIVE.")
            return 409, {"error": _msg}
    if HAVE_ED and not is_hex(pk, 32): return 400, {"error": "pubkey must be 32-byte hex (ed25519)"}
    if HAVE_ED and not is_hex(sig, 64): return 400, {"error": "sig must be 64-byte hex (ed25519)"}
    if len(receipt_b64) > MAX_BODY: return 413, {"error": "receipt too large"}
    try: receipt = base64.b64decode(receipt_b64)
    except Exception: return 400, {"error": "receipt must be base64"}
    sha = hashlib.sha256(receipt).hexdigest()
    # 1. cheap pre-check under the lock, then RELEASE it — the STARK verification below can take up to
    #    120s, and holding the global write lock across it would stall every claim/heartbeat/submit and
    #    reap honest provers as stale. Verify lock-free; re-acquire only to commit.
    with _lock:
        c = db()
        r = c.execute("SELECT * FROM ranges WHERE id=?", (rid,)).fetchone()
        c.close()
    if not r:
        # FREE-RUNNING: a submission does not require a prior claim. There is no allocation any more, so
        # the row is created on demand from the (already validated) range id. The receipt still has to
        # prove exactly this [lo..hi] — verify_receipt checks that — so an invented id buys nothing
        # beyond a row that then fails verification.
        lo, hi = parse_any_range(rid)
        with _lock:
            c = db()
            c.execute("INSERT OR IGNORE INTO ranges(id,lo,hi,status) VALUES(?,?,?,'open')", (rid, lo, hi))
            c.commit()
            r = c.execute("SELECT * FROM ranges WHERE id=?", (rid,)).fetchone()
            c.close()
    if r["status"] == "verified": return 409, already_proven_body(r)
    # A held block is proven only by its sponsorship's registered key (_hold_refusal). Checked here, before
    # the expensive verification, and again when committing, in case a hold started in between.
    with _lock:
        c = db()
        _held = _hold_refusal(c, int(r["lo"]), int(r["hi"]), pk)
        c.close()
    if _held:
        return 403, _hold_message(_held)
    with _lock:
        c = db()
        _known = known_receipt(c, sha)
        c.close()
    if _known:
        return 409, {"error": f"this receipt is already the verified proof of {_known}: a replay is not a new proof"}
    # 2. expensive verification OUTSIDE the lock (concurrent submits for different ranges run in parallel),
    #    but bounded by _verify_sem so a burst can't spawn unlimited STARK verifications and OOM the box.
    # Before verifying (review of D1, MEDIUM 2 and LOW-MEDIUM 7): a range above a run's reorg fence is not taken (its
    # states are the orphaned branch's until a person rewinds), and one whose boundary state is missing, empty or torn
    # right now is asked again later; neither is counted against the block.
    if LIBZYNC:
        _f = reorg_fence(_hi)
        if _f is not None:
            return 409, {"error": f"reorged: the prep run holding block {_hi} stopped for a chain reorganisation at block "
                                  f"{_f}; nothing above it is verified until it is rewound", "reorged": True, "range": rid}
        _miss = lz_states_unreadable(max(_lo, 1), _hi)
        if _miss is not None:
            return 503, {"error": f"the board's state at block {_miss} cannot be read right now (prep is writing it, or "
                                  f"moving it for a reorg): submit again in a minute; nothing was counted", "range": rid,
                         "retry": True}
    _ep0 = reorg_epoch()                      # REORG §4: a rewind applied while this verifies is caught at commit
    with _verify_sem:
        sig_ok = verify_sig(pk, sig, receipt)
        rcpt_ok, note, meta = verify_receipt(receipt, r) if sig_ok else (False, "signature invalid", None)
    ok = sig_ok and rcpt_ok
    # 3. commit under the lock, re-checking status so a racing submit for the same range can't double-credit
    with _lock:
        c = db()
        r2 = c.execute("SELECT status FROM ranges WHERE id=?", (rid,)).fetchone()
        if r2 and r2["status"] == "verified":
            c.close()
            return 409, {"error": "already proven"}   # another submit won the race while we were verifying
        _held = _hold_refusal(c, int(r["lo"]), int(r["hi"]), pk)
        if _held:
            c.close()
            return 403, _hold_message(_held)
        # REORG §4: the verification ran outside the lock, against prep's files as they were then. A proof of the
        # orphaned branch is refused here (409 `reorged`), and a failed verification that a recent reorg explains is
        # answered the same way and not counted against the new chain's block (it would park it).
        _why = None
        if ok:
            _why = reorg_refusal(c, int(meta.get("lo", r["lo"])), int(meta.get("hi", r["hi"])), meta, _ep0)
        elif sig_ok and reorg_failure_excused(c, int(r["lo"]), int(r["hi"]), note):
            _why = f"reorged: this proof is of a block a chain reorganisation orphaned ({note[:200]})"
        if _why:
            c.execute("INSERT INTO submissions(range_id,pubkey,handle,receipt_sha,sig,verified,note,ts)"
                      " VALUES(?,?,?,?,?,0,?,?)", (rid, pk, handle, sha, sig, _why, time.time()))
            c.commit(); c.close()
            return 409, {"error": _why, "reorged": True, "range": rid}
        c.execute("INSERT INTO submissions(range_id,pubkey,handle,receipt_sha,sig,verified,note,ts)"
                  " VALUES(?,?,?,?,?,?,?,?)", (rid, pk, handle, sha, sig, int(ok), note, time.time()))
        if ok:
            c.execute("UPDATE ranges SET status='verified', receipt_sha=?, verified_at=? WHERE id=?",
                      (sha, time.time(), rid))
            # Record the PROVEN [lo..hi] (from the receipt), not the claimed range: for the genesis seed
            # the claim is [0..999] but the receipt proves [1..999], and the frontier chain needs lo==1.
            v_lo, v_hi = int(meta.get("lo", r["lo"])), int(meta.get("hi", r["hi"]))
            c.execute("INSERT OR REPLACE INTO vranges(id,lo,hi,in_tip,out_tip,pubkey,handle,ts,out_leaves,range_work,"
                      "in_bhash,out_bhash,image)"
                      " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (rid, v_lo, v_hi, meta["in_tip"], meta["out_tip"], pk, handle, time.time(),
                       meta.get("out_leaves", 0), str(meta.get("range_work", "0")),
                       str(meta.get("in_bhash", "")), str(meta.get("out_bhash", "")), meta.get("image")))
            c.execute("INSERT OR IGNORE INTO contributors(pubkey,handle,first_seen) VALUES(?,?,?)",
                      (pk, handle, time.time()))
            c.execute("UPDATE contributors SET blocks=blocks+?, handle=? WHERE pubkey=?",
                      (v_hi-v_lo+1, handle, pk))
            note_client_version(c, pk, body)
            try:                                          # keep the receipt so anyone can re-verify it
                os.makedirs(PROOFS_DIR, exist_ok=True)
                with open(os.path.join(PROOFS_DIR, f"proof_{rid}.bin"), "wb") as pf:
                    pf.write(receipt)
            except Exception:
                pass
            _sponsor_mark_proven(c, v_lo, v_hi)           # a sponsorship now fully covered ends its hold
        else:
            # ⛔ hazync#460: RECORD THE FAILURE, AND PARK IF THE BLOCK IS THE SUSPECT. Until #470
            # nothing recorded it; until now nothing parked. Measured on the live board 2026-09-22:
            # 0 failed ranges and attempts=0 across 123,331 proven blocks, with a whole scheme
            # (MAX_ATTEMPTS, MAX_ENV_FAILURES, is_env_failure, four columns) sitting inert.
            # The environmental/block distinction and why parking waited for an un-park route are
            # documented on `record_submission_failure`; the operator side is in RUNBOOK.md.
            #
            # Only a failure that says something about the BLOCK counts: a signature that verifies, from the key
            # holding a live claim on it (or with no live claim at all). Fable review 11-12: three junk POSTs with
            # random signatures counted as three failures and parked a block another worker was proving, which
            # took its claim away mid-prove and handed the block to someone else.
            _other = c.execute(f"SELECT 1 FROM ranges WHERE id=? AND {LIVE_CLAIM_SQL} AND COALESCE(assignee,'') != ?",
                               (rid, *_live_claim_args(time.time()), pk)).fetchone()
            if sig_ok and not _other:
                record_submission_failure(c, rid, note)
        c.commit(); c.close()
        _frontier_invalidate()        # #265: a new verified range can move the frontier
        if ok:
            release_fold_claim(rid)   # #333: a verified fold ends its claim now, not when the minute is up
    # `"ok": true` means the receipt verified and was accepted for THIS range — it does NOT mean the
    # range is genesis-anchored, and a client that reads it as "this proves the chain from genesis"
    # is wrong for every mid-chain receipt (which is most of them). Report the distinction instead of
    # leaving it to be inferred (#59). Fields are additive; older clients ignore them.
    resp = {"ok": ok, "range": rid, "receipt_sha": sha,
            "signature": "valid" if sig_ok else "invalid", "note": note}
    if ok and meta:
        resp.update({"anchored": bool(meta.get("anchored", False)),
                     "lo": int(meta.get("lo", r["lo"])), "hi": int(meta.get("hi", r["hi"])),
                     "in_bhash": str(meta.get("in_bhash", "")),
                     "out_bhash": str(meta.get("out_bhash", ""))})
    return (200 if ok else 422), resp

class H(BaseHTTPRequestHandler):
    def _send(self, code, obj=None, ctype="application/json", raw=None, headers=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        for k, v in (headers or {}).items(): self.send_header(k, v)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.end_headers()
        if raw is not None: self.wfile.write(raw)
        elif obj is not None: self.wfile.write(json.dumps(obj).encode())
    def do_OPTIONS(self): self._send(204)
    def log_message(self, *a): pass
    def _client_ip(self):
        # Trust X-Forwarded-For ONLY when the direct peer is a configured reverse proxy; otherwise a
        # client could forge it to bypass the rate limit and bloat the rate map. Falls back to the peer.
        peer = self.client_address[0]
        xff = self.headers.get("X-Forwarded-For")
        if xff and peer in TRUSTED_PROXIES:
            return xff.split(",")[0].strip() or peer
        return peer
    def _body(self):
        try: n = int(self.headers.get("Content-Length", 0))
        except Exception: n = 0
        if n > MAX_BODY: self.rfile.read(min(n, MAX_BODY)); return None   # oversized — signal 413
        try: return json.loads(self.rfile.read(n) or b"{}")
        except Exception: return {}
    def do_GET(self):
        p = urlparse(self.path).path
        # The sponsor bot's API (#351): signed and loopback only, so it is not counted against a rate limit meant
        # for the public; the bot polls it every tick.
        if p.startswith("/api/bot/"):
            return self._bot_request("GET", p)
        # Read rate limit on the API (defence-in-depth with the nginx limit_req; the box may also be hit
        # directly). Static assets are cheap and left unlimited.
        if p.startswith("/api/") and not rate_ok(self._client_ip(), "r", RATE_MAX_GET):
            return self._send(429, {"error": "rate limit — slow down"})
        if p == "/api/state":
            # ⛔⛔ SLIM IS THE DEFAULT NOW (hazync#543). Keeping vranges "so existing clients are
            # unaffected" stopped being kind once the list outgrew what anyone could fetch:
            #
            #     /api/state?slim=1     9,859 B   0.16 s   200
            #     /api/state           19.8 MB   33.3 s -> 504 at the edge, measured 2026-09-28
            #
            # A client that cannot complete a request is not being protected by the default. Every
            # one of them was already broken, including the four README badges, which rendered
            # `inaccessible` on the repository front page. vranges has had its own endpoint with its
            # own cache and ETag since #35, and it is ~99.95% of this payload.
            #
            # ⚠ ?full=1 still serves it, so anything that genuinely wants the whole thing in one
            # response can ask -- and now has to ask, which is the point.
            q = parse_qs(urlparse(self.path).query)
            full = q.get("full", ["0"])[0] not in ("0", "", "false")
            return self._send(200, raw=state_cached(slim=not full), ctype="application/json")
        if p == "/api/vranges":
            raw, etag = vranges_cached()
            if _etag_matches(self.headers.get("If-None-Match"), etag):
                return self._send(304, raw=b"", headers={"ETag": etag, "Cache-Control": "no-cache"})
            return self._send(200, raw=raw, ctype="application/json",
                              headers={"ETag": etag, "Cache-Control": "no-cache"})
        if p == "/api/blockstatus":                        # every block's state as runs, for the block map
            who = parse_qs(urlparse(self.path).query).get("prover", [None])[0]
            if who is not None and who not in known_handles_cached():
                return self._send(404, {"error": "no prover by that name"})
            raw, etag = block_status_cached(who)
            if _etag_matches(self.headers.get("If-None-Match"), etag):
                return self._send(304, raw=b"", headers={"ETag": etag, "Cache-Control": "no-cache"})
            return self._send(200, raw=raw, ctype="application/json",
                              headers={"ETag": etag, "Cache-Control": "no-cache"})
        if p.startswith("/api/block/"):                    # everything about one block
            seg = p.rsplit("/", 1)[-1]
            if not re.fullmatch(r"[0-9]{1,9}", seg):
                return self._send(400, {"error": "a block height, for example /api/block/170"})
            code, obj = block_detail(int(seg))
            return self._send(code, obj)
        if p == "/api/sponsor":                            # is sponsorship open; see docs/COORDINATOR.md
            return self._send(200, sponsor_info())
        if p == "/api/sponsor/quote":                      # the minimum for a span
            q = parse_qs(urlparse(self.path).query)
            code, obj = sponsor_quote(q.get("lo", [None])[0], q.get("hi", [None])[0])
            return self._send(code, obj)
        if p.startswith("/api/sponsor/status/"):           # one sponsorship, by its private link
            code, obj = sponsor_status(p[len("/api/sponsor/status/"):])
            return self._send(code, obj)
        if p == "/api/sponsors":                           # the public table of paid sponsorships
            return self._send(200, sponsors_public())
        if p == "/api/donations":                          # the public donations record (hazync-web#41)
            return self._send(200, donations_public())
        if p == "/api/provers":                            # EVERY prover; /api/state ships eight
            return self._send(200, provers_public())
        if p == "/api/pick": code, obj = pick(None); return self._send(code, obj)
        if p == "/api/meta":                               # pre-flight: expected guest id + frontier
            return self._send(200, {"method_id": expected_method_id(), "frontier": frontier_hi(),
                                    "libzync": LIBZYNC, "handover": handover_meta(),
                                    "reproduce": "reproduce/METHOD_ID",
                                    "source_sha256": source_sha256(),
                                    # REORG §7: the newest chain reorganisation the board rewound for (None: never)
                                    "reorg": reorg_meta(), "reorg_alert": _reorg_alert["v"],
                                    # D1 (REORG.md §19): the tip run above HAZYNC_LZ_TIP_FROM (None: one run)
                                    "tip_run": tip_run_meta()})
        if p == "/api/spinelease":                         # who holds the anchor lease, if anyone
            return self._send(200, spine_lease_view())
        if p == "/api/foldable":                           # adjacent pairs whose fold does not exist yet
            try: n = max(1, min(32, int(parse_qs(urlparse(self.path).query).get("limit", [str(FOLDABLE_DEFAULT)])[0])))
            except Exception: n = FOLDABLE_DEFAULT
            pairs = foldable(n)
            return self._send(200, {"pairs": pairs, "count": len(pairs)})
        if p == "/api/spine":                              # the headline artifact: genesis -> N in one receipt
            head = spine_head()
            if not head:
                return self._send(404, {"error": "no spine yet — nothing has been folded from genesis",
                                        "hint": "extend one with `host extend-spine` and POST it here"})
            return self._send(200, head)
        if p == "/api/spine/segments":                     # who absorbed each block into the spine (#244)
            return self._send(200, raw=_single_flight(
                "spine:segments", VRANGES_TTL,
                lambda: (lambda sg: json.dumps(
                    {"segments": sg[0], "first_advance_hi": sg[1],
                     "hi": (spine_head() or {}).get("hi")}).encode())(spine_segments())),
                ctype="application/json")
        if p == "/api/spine/proof":                        # the receipt itself; check it with `hazync-verify`
            f = os.path.join(SPINE_DIR, "spine.bin")
            if os.path.exists(f):
                # Served name, not the name at rest (#278). On disk this stays spine.bin: check-retention.py
                # parses the stored prefix/suffix, and a user never sees the on-disk name anyway.
                head = spine_head()
                hi = head.get("hi") if head else None
                name = f"hazync-spine-1-{int(hi)}.hzk" if isinstance(hi, int) else "hazync-spine.hzk"
                return self._send(200, raw=open(f, "rb").read(), ctype="application/octet-stream",
                                  headers={"Content-Disposition": f'attachment; filename="{name}"'})
            return self._send(404, {"error": "no spine yet"})
        if p == "/api/zync/proof":                         # the receipt the facts are at (untrusted: the page verifies it)
            if ZYNC_PROOF and os.path.exists(ZYNC_PROOF):
                return self._send(200, raw=open(ZYNC_PROOF, "rb").read(), ctype="application/octet-stream",
                                  headers={"Content-Disposition": 'attachment; filename="hazync-zapp.hzk"'})
            return self._send(404, {"error": "no zyncAPP proof on this coordinator"})
        if p.startswith("/api/zapp/deposit/"):            # deposit bundles, relayed (untrusted: the page checks them)
            code, body = zapp_relay(ZAPP_DEPOSIT, _DEPOSIT_PATH, p[len("/api/zapp/deposit"):], "deposit", 4 * 1024 * 1024)
            return self._send(code, raw=body) if code == 200 else self._send(code, {"error": body})
        if p.startswith("/api/x/"):                        # the explorer data service, relayed (block contents and board activity)
            code, body = explorer_relay(p[len("/api/x"):], urlparse(self.path).query)
            return self._send(code, raw=body) if code == 200 else self._send(code, {"error": body})
        if p.startswith("/api/zapp/live/") or p == "/api/zapp/live":   # coin liveness, relayed (untrusted: the page checks it)
            code, body = live_relay(p[len("/api/zapp/live"):] or "/")
            return self._send(code, raw=body) if code == 200 else self._send(code, {"error": body})
        if p.startswith("/api/zync/"):                     # zyncAPP facts, relayed from a local zync-serve (untrusted)
            _at = parse_qs(urlparse(self.path).query).get("at")
            code, body = zync_relay(p[len("/api/zync"):], _at[0] if _at else None)
            return self._send(code, raw=body) if code == 200 else self._send(code, {"error": body})
        m = re.fullmatch(r"/api/reorg/([0-9]{1,9})", p)
        if m:                                              # one reorg in full (REORG §7)
            return self._send(*reorg_detail(int(m.group(1))))
        m = re.fullmatch(r"/api/proof/orphaned/([0-9]{1,9})/([^/]+)", p)
        if m:                                              # a proof a reorg orphaned (REORG §7): kept, still verifiable
            rng = parse_any_range(m.group(2))
            f = os.path.join(PROOFS_DIR, "orphaned", str(int(m.group(1))), f"proof_{m.group(2)}.bin") if rng else None
            if f and os.path.exists(f):
                lo, hi = rng
                name = f"hazync-orphaned-{int(m.group(1))}-{lo}.hzk" if lo == hi else f"hazync-orphaned-{int(m.group(1))}-{lo}-{hi}.hzk"
                return self._send(200, raw=open(f, "rb").read(), ctype="application/octet-stream",
                                  headers={"Content-Disposition": f'attachment; filename="{name}"'})
            return self._send(404, {"error": "orphaned proof not available"})
        if p.startswith("/api/proof/"):                    # download a verified proof receipt (re-verify with `host verify-any`)
            rid = p.rsplit("/", 1)[-1]
            rng = parse_any_range(rid)
            if rng:
                f = os.path.join(PROOFS_DIR, f"proof_{rid}.bin")
                if os.path.exists(f):
                    # `curl -O` otherwise names the file after the URL path -- i.e. "1", no extension at
                    # all. The name is built from the PARSED (lo, hi), never from the raw path segment:
                    # a header is not a path, and parse_any_range's shape check is not a header-injection
                    # check. Ints cannot carry CR/LF (#278).
                    lo, hi = rng
                    name = f"hazync-{lo}.hzk" if lo == hi else f"hazync-{lo}-{hi}.hzk"
                    return self._send(200, raw=open(f, "rb").read(), ctype="application/octet-stream",
                                      headers={"Content-Disposition": f'attachment; filename="{name}"'})
            if rng == (0, 0):
                return self._send(404, {"error": GENESIS_MESSAGE, "genesis": True})
            return self._send(404, {"error": "proof not available"})
        if p == "/api/witnesses":
            # Bulk bundle sync (#69). Seeding a new coordinator from a peer is ~220,000 bundles; with
            # only /api/witness/<n> that is 220,000 requests, which is why nobody has done it.
            #
            # STREAMED, never buffered. One RANGE_SIZE chunk is a few hundred MB and the whole set is
            # ~73 GB — building an archive in memory would OOM the coordinator on the first request.
            # `tarfile` in "w|" mode writes straight to the socket and never seeks.
            #
            # TAR SPECIFICALLY, and not for convenience. This server speaks HTTP/1.0, so a response
            # with no Content-Length ends at connection close — which makes a TRUNCATED transfer look
            # exactly like a complete one. A tar ends with two zero blocks, so a client that parses the
            # archive to completion has proof it received all of it. A bare concatenation would not.
            q = parse_qs(urlparse(self.path).query)
            def _int(name, default=None):
                v = q.get(name, [None])[0]
                if v is None: return default
                return int(v) if v.lstrip("-").isdigit() else None
            heights, missing, err = bulk_plan(_int("from"), _int("count", BULK_MAX))
            if err:
                return self._send(400, {"error": err})
            manifest = json.dumps({
                "from": _int("from"), "count": _int("count", BULK_MAX),
                "served": heights, "missing": missing,
                # A client compares this against what it extracted. `missing` is reported rather than
                # skipped silently: a gap in the bridge's output and the end of the chain are different
                # facts, and a syncing peer must not read one as the other.
                "note": "verify the archive parses to its end-of-archive marker; a truncated stream is "
                        "otherwise indistinguishable from a complete one over HTTP/1.0",
            }, indent=1).encode()

            self.send_response(200)
            self.send_header("Content-Type", "application/x-tar")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            try:
                with tarfile.open(fileobj=self.wfile, mode="w|") as tf:
                    ti = tarfile.TarInfo("MANIFEST.json"); ti.size = len(manifest); ti.mtime = 0
                    tf.addfile(ti, io.BytesIO(manifest))
                    for h in heights:
                        f = bundle_path(h)
                        if not f:            # raced with a bridge rotation between plan and send
                            continue
                        ti = tarfile.TarInfo(os.path.basename(f))
                        ti.size = os.path.getsize(f); ti.mtime = 0
                        with open(f, "rb") as fh:
                            tf.addfile(ti, fh)
            except (BrokenPipeError, ConnectionResetError):
                # The client walked away mid-chunk. Normal for a resumable sync; not an error here, and
                # letting it propagate would spam the log with tracebacks for ordinary behaviour.
                pass
            return
        if p.startswith("/api/witness/"):
            seg = p.rsplit("/", 1)[-1]
            blk = int(seg) if seg.isdigit() else (parse_range(seg) or [None])[0]  # block number or range id
            if blk is not None:
                f = bundle_path(blk)
                if f:
                    return self._send(200, raw=open(f, "rb").read())
            return self._send(404, {"error": "witness not available"})
        # static frontend
        rel = "index.html" if p in ("/", "") else p.lstrip("/")
        webroot = os.path.abspath(WEB)
        fp = os.path.abspath(os.path.join(WEB, rel))
        # Contain to WEB with a separator boundary — a bare startswith(webroot) would also accept a
        # sibling like <web>XYZ/secret whose path merely shares the "web" prefix.
        if (fp == webroot or fp.startswith(webroot + os.sep)) and os.path.isfile(fp):
            ct = "text/html" if fp.endswith(".html") else "text/plain"
            return self._send(200, raw=open(fp, "rb").read(), ctype=ct)
        return self._send(404, {"error": "not found"})
    def _bot_request(self, method, p):
        raw = b""
        if method == "POST":
            try:
                n = int(self.headers.get("Content-Length", 0))
            except Exception:
                n = 0
            if n > MAX_BODY:
                return self._send(413, {"error": "request body too large"})
            raw = self.rfile.read(n) if n > 0 else b""
        refused = bot_auth_refusal(self.client_address[0], self.headers, method, self.path, raw)
        if refused:
            return self._send(*refused)
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            return self._send(400, {"error": "the body is not JSON"})
        m = re.fullmatch(r"/api/bot/sponsorship/([0-9]{1,12})", p)
        if method == "GET" and p == "/api/bot/queue":
            return self._send(*bot_queue())
        if method == "GET" and p == "/api/bot/blocks":
            return self._send(*bot_blocks(urlparse(self.path).query))
        if method == "GET" and m:
            return self._send(*bot_sponsorship(int(m.group(1))))
        if method == "POST" and p == "/api/bot/key":
            return self._send(*bot_register_key(body))
        if method == "POST" and p == "/api/bot/proving":
            return self._send(*bot_proving(body))
        if method == "POST" and p == "/api/bot/reconcile":
            return self._send(*bot_reconcile())
        return self._send(404, {"error": "not found"})
    def do_POST(self):
        p = urlparse(self.path).path
        if p.startswith("/api/bot/"):
            return self._bot_request("POST", p)
        # Allocation endpoints are GONE (#37): no claim, no heartbeat, no release. Proving is
        # unallocated, so there is nothing to lease, keep alive, or hand back.
        if p not in ("/api/submit", "/api/claim", "/api/spine", "/api/beat", "/api/rotate", "/api/sponsor", "/api/foldclaim",
                     "/api/release", "/api/spinelease"):
            return self._send(404, {"error": "not found"})
        if not rate_ok(self._client_ip()):
            return self._send(429, {"error": "rate limit — slow down"})
        body = self._body()
        if body is None:
            return self._send(413, {"error": "request body too large"})
        # #293: the client's release rides in on the User-Agent. Injected into the body rather than
        # threaded through five signatures — the body is already where the caller's identity lives,
        # and a client that sends nothing simply has no key here.
        ua = self.headers.get("User-Agent") or ""
        if isinstance(body, dict) and ua.startswith("hazync-worker/"):
            body["_client_version"] = ua[len("hazync-worker/"):][:32]
        if isinstance(body, dict):
            # set here, always, for every POST: a client cannot choose it. Before 15.11.2026 only /api/sponsor got it,
            # so claim()'s CLAIM_NEW_IP_MAX read a value the CLIENT sent (real workers send none: the cap never applied).
            body["_client_ip"] = self._client_ip()
        fn = {"/api/submit": submit, "/api/claim": claim, "/api/spine": submit_spine,
              "/api/beat": beat, "/api/rotate": rotate, "/api/sponsor": sponsor_request,
              "/api/foldclaim": fold_claim, "/api/release": release, "/api/spinelease": spine_lease}[p]
        code, obj = fn(body)
        if p == "/api/beat" and code != 200:
            try:
                log_beat_rejection(self._client_ip(), body, code, obj)
            except Exception:
                pass                             # never let the log line cost the caller a response
        return self._send(code, obj)

def install_stack_dump():
    """`kill -USR1 <pid>` writes every thread's stack to stderr (the journal) and keeps serving.

    #265 recurred on 2026-09-11 17:41 UTC: the listener stopped accepting (the kernel logged SYN
    cookies on 8899) for 11 minutes, with nothing in the journal, and the restart that cleared it
    also destroyed the only evidence of why. This box has no pip, so py-spy is not an option. Take
    the dump BEFORE restarting a wedged coordinator:
        kill -USR1 $(systemctl show -p MainPID --value hazync-coordinator)
        journalctl -u hazync-coordinator --since -2min
    """
    import faulthandler, signal
    faulthandler.register(signal.SIGUSR1, all_threads=True)

def reorg_to_cmd(argv):
    """`server.py --reorg-to F [--yes]` (REORG.md §11 runbook step 4): rewind the ledger to F by hand, at any depth (it
    only touches rows and files). Without --yes it only says what would move. With --yes it refuses while this
    coordinator is serving (its port in use): its in-memory claims and caches would answer for rows that moved.

    Run it with the unit's own environment, as its user (review of P4, L1): COORD_DB must be set (the default path,
    relative to the working directory, is refused), the port checked is the unit's, and root is refused (files it
    writes would not be the service's) unless --allow-root. REORG.md §11 step 4 gives the command."""
    try:
        fork = int(argv[argv.index("--reorg-to") + 1])
    except (IndexError, ValueError):
        raise SystemExit("usage: server.py --reorg-to <fork height> [--yes] [--allow-root]")
    if fork < 0:
        raise SystemExit("the fork height must be >= 0")
    if not os.environ.get("COORD_DB"):
        raise SystemExit("COORD_DB is not set: run with the coordinator unit's environment (REORG.md §11 step 4)")
    if hasattr(os, "geteuid") and os.geteuid() == 0 and "--allow-root" not in argv:
        raise SystemExit("refusing to run as root: run as the service's user (sudo -u hazync ...), or --allow-root")
    if not os.path.exists(DB):
        raise SystemExit(f"{DB}: no such database")
    # the dry run reads only (no init_db: it would migrate the schema)
    c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    try:
        v = c.execute("SELECT COUNT(*), MAX(hi) FROM vranges WHERE hi > ?", (fork,)).fetchone()
        r = c.execute("SELECT COUNT(*) FROM ranges WHERE hi > ?", (fork,)).fetchone()[0]
        sp = c.execute("SELECT COUNT(*) FROM sponsorships WHERE status='proven' AND hi > ?", (fork,)).fetchone()[0]
    finally:
        c.close()
    head = spine_head()
    keep = [h for h in spine_heads() if h <= fork]
    print(f"rewind to block {fork}: {v[0]} verified range(s) above it (up to {v[1]}), {r} range row(s), {sp} proven "
          f"sponsorship(s) reopened; spine {_spine_hi(head)} -> "
          f"{_spine_hi(head) if _spine_hi(head) <= fork else (keep[-1] if keep else 'none (no kept head at or below the fork)')}")
    if "--yes" not in argv:
        print("dry run: nothing changed. Add --yes to rewind.")
        return 0
    init_db()
    import socket
    s = socket.socket(socket.AF_INET6 if ":" in BIND else socket.AF_INET)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)   # as the server binds: TIME_WAIT is not "serving"
    try:
        s.bind((BIND, PORT))
    except OSError:
        raise SystemExit(f"{BIND}:{PORT} is in use: stop the coordinator first (systemctl stop hazync-lz-coordinator)")
    finally:
        s.close()
    print(json.dumps(reorg_rewind(fork, "manual")))
    return 0


def reorg_ack_cmd(argv):
    """`server.py --reorg-ack [--yes]` (round 4, L4): clear a latched reorg alert by hand, once a person has looked:
    e.g. prep restarted from genesis under a fresh LZ_ROOT (REORG.md §11 step 4), whose states above its position are
    simply not there yet, so the backstop sees the board's rows as off prep's chain until it catches up. Without --yes it
    only shows the alert. Run as for --reorg-to (the unit's environment, its user); the coordinator may be running."""
    if not os.environ.get("COORD_DB"):
        raise SystemExit("COORD_DB is not set: run with the coordinator unit's environment (REORG.md §11)")
    if hasattr(os, "geteuid") and os.geteuid() == 0 and "--allow-root" not in argv:
        raise SystemExit("refusing to run as root: run as the service's user (sudo -u hazync ...), or --allow-root")
    if not os.path.exists(DB):
        raise SystemExit(f"{DB}: no such database")          # never create a stray one (round 5, LOW 3)
    c = sqlite3.connect(DB, timeout=DB_BUSY_TIMEOUT)
    try:
        r = c.execute("SELECT v FROM meta WHERE k='reorg_alert'").fetchone()
        if not r or not r[0]:
            print("no reorg alert is latched"); return 0
        print(f"latched: {r[0]}")
        if "--yes" not in argv:
            print("dry run: nothing changed. Add --yes to clear it (the backstop raises it again if the rows still mismatch).")
            return 0
        c.execute("DELETE FROM meta WHERE k='reorg_alert'")
        c.execute("INSERT OR REPLACE INTO meta(k,v) VALUES('reorg_alert_acked',?)", (json.dumps({"at": time.time(), "was": r[0]}),))
        c.commit()
        print("cleared")
        return 0
    finally:
        c.close()


if __name__ == "__main__":
    if "--reorg-to" in sys.argv:
        sys.exit(reorg_to_cmd(sys.argv))
    if "--reorg-ack" in sys.argv:
        sys.exit(reorg_ack_cmd(sys.argv))
    install_stack_dump()
    print(f"[hazync-coordinator] open-file limit {raise_open_file_limit()}", flush=True)
    init_db()
    # REORG §4-§5 (P4): prep's reorg records are applied BEFORE the port is bound, so nothing is served from rows a
    # rewind has orphaned; a failure here stops the start (systemd retries) rather than serving them
    spine_seed_heads()
    if LIBZYNC:
        # peer sync adopts other boards' verified ranges, which a rewind here does not touch on THEIR side: the two do
        # not go together until that is designed (review of P4, L6)
        if PEERS and REORG_DIR:
            print("[hazync-coordinator] PEER_COORDINATORS is set on a libzync coordinator that follows prep's reorgs "
                  "(REORG.md §17): peer sync could adopt rows of an orphaned branch back; unset one", flush=True)
            sys.exit(3)
        sweep_views()
        _tp = _tip_config_problem()
        if _tp:
            print(f"[hazync-coordinator] the tip run (REORG.md §19): {_tp}", flush=True)
            sys.exit(3)
        # the handover height hazync-lz-check-reorg compares the tip run's settings with (round 3, LOW 6: said when lost)
        try:
            _c = db(); _c.execute("INSERT OR REPLACE INTO meta(k,v) VALUES('tip_from',?)", (str(TIP_FROM),)); _c.commit(); _c.close()
        except sqlite3.Error as e:
            print(f"[hazync-coordinator] could not record tip_from in meta ({e}): hazync-lz-check-reorg will say its X "
                  f"checks did not run", flush=True)
        if TIP_FROM:
            print(f"  tip run    blocks from {TIP_FROM}: bundles {TIP_BRIDGE_DIR}, states {TIP_STATE_DIR}, records "
                  f"{TIP_REORG_DIR}, acks {TIP_REORG_ACK_DIR}{'; claimed first' if TIP_CLAIM_FIRST else ''}", flush=True)
        try:
            _applied = reorg_poll(startup=True)
        except RuntimeError as e:
            # exit 3: in the unit's RestartPreventExitStatus, so it FAILS (and alerts) instead of restarting for ever
            print(f"[reorg] {e}", flush=True)
            sys.exit(3)
        if _applied:
            print(f"[reorg] applied at start-up: epoch(s) {_applied}", flush=True)
        threading.Thread(target=reorg_loop, daemon=True, name="reorg").start()
        print(f"  reorgs     records {REORG_DIR or '(none: HAZYNC_LZ_STATE_DIR unset)'}, acks {REORG_ACK_DIR or '-'}", flush=True)
    # Fail closed at startup: never serve on a public interface while the STARK check or signatures are
    # in a permissive/dev mode — a misconfigured redeploy would otherwise credit the public board for
    # unverified or unsigned receipts. Loopback (behind a trusted proxy) is always allowed.
    insecure = []
    if VERIFY != "real": insecure.append(f"VERIFY_MODE={VERIFY}")
    if os.environ.get("COORD_ALLOW_MOCK"): insecure.append("COORD_ALLOW_MOCK set")
    if not HAVE_ED: insecure.append("no ed25519 signature lib")
    if os.environ.get("COORD_ALLOW_UNSIGNED"): insecure.append("COORD_ALLOW_UNSIGNED set")
    public = BIND not in ("127.0.0.1", "::1", "localhost")
    if public and insecure and not os.environ.get("COORD_ALLOW_PUBLIC_INSECURE"):
        raise SystemExit(f"[hazync-coordinator] refusing to bind public interface {BIND}:{PORT} in an "
                         f"insecure mode ({', '.join(insecure)}). Fix the config, bind 127.0.0.1 behind a "
                         f"proxy, or set COORD_ALLOW_PUBLIC_INSECURE=1 to override (not for production).")
    print(f"[hazync-coordinator] :{PORT}  db={DB}  verify={VERIFY}  sigs={'ed25519' if HAVE_ED else 'dev'}")
    print(f"  dashboard  http://localhost:{PORT}/")
    print(f"  api        GET /api/state · POST /api/claim · POST /api/submit · GET /api/witness/<h> · GET /api/witnesses?from=&count=")

    # hazync#69 — actually RUN the peer sync.
    #
    # `sync_from_peers` has existed, been hardened (audit #3 F-4) and been tested for some time while
    # nothing ever called it: its own comment says "code that is not wired up yet and will be". A
    # federation feature that is never invoked federates nothing, and the tests passed throughout
    # because they call the function directly — which is exactly the shape of a check that cannot fail.
    #
    # Starts ONLY when peers are configured, so a solo coordinator is byte-for-byte unaffected: no
    # thread, no timer, no network. The loop can never kill the server — a peer being down, slow or
    # hostile must not take the board offline, and `sync_from_peers` already declines to raise.
    if PEERS:
        PEER_SYNC_INTERVAL = int(os.environ.get("PEER_SYNC_INTERVAL", "300"))

        def _peer_sync_loop():
            while True:
                try:
                    r = sync_from_peers()
                    if r.get("adopted") or r.get("rejected"):
                        print(f"[peer-sync] adopted={r['adopted']} rejected={r['rejected']} "
                              f"peers={r['peers']}", flush=True)
                except Exception as e:                      # noqa: BLE001 — never let this thread die
                    print(f"[peer-sync] pass failed, will retry: {e}", flush=True)
                time.sleep(PEER_SYNC_INTERVAL)

        threading.Thread(target=_peer_sync_loop, daemon=True, name="peer-sync").start()
        print(f"  peer-sync  every {PEER_SYNC_INTERVAL}s from {len(PEERS)} peer(s): {', '.join(PEERS)}")

    if payments_enabled():
        def _sponsor_poll_loop():
            while True:
                try:
                    sponsor_payments_poll()
                except Exception as e:                      # noqa: BLE001 -- never let this thread die
                    print(f"[sponsor] poll pass failed, will retry: {e}", flush=True)
                time.sleep(SPONSOR_POLL_S)

        threading.Thread(target=_sponsor_poll_loop, daemon=True, name="sponsor-poll").start()
        print(f"  payments   BTCPay {BTCPAY_URL}, store {BTCPAY_STORE_ID}, polled every {SPONSOR_POLL_S}s")
    elif BTCPAY_URL or BTCPAY_STORE_ID or BTCPAY_API_KEY_FILE:
        print("  payments   NOT connected: BTCPAY_URL, BTCPAY_STORE_ID and a readable BTCPAY_API_KEY_FILE are all needed")

    ThreadingHTTPServer((BIND, PORT), H).serve_forever()
