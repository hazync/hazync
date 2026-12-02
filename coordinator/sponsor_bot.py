#!/usr/bin/env python3
"""Sponsor proving bot: proves paid sponsorships on rented RunPod GPUs, and measures what that costs.

It runs on the coordinator box as its own user, with NO access to the coordinator's database (#351): everything
it needs from the board it asks the coordinator's signed, loopback-only bot API for (/api/bot/*), and the
coordinator checks every change it makes. The bot's own cost log is a database of its own. It:
  * works the sponsorships that HOLD their blocks (paid at least the minimum, status `paid` or
    `proving`), oldest payment first, and moves each from `paid` to `proving` when it starts on it;
  * rents one-GPU pods the way the board fleet does (hazync-board-fleet/fleet.sh), boots each against the
    signed release, and has it prove its assigned heights with the released worker's explicit mode,
    `hazync-worker run <n>`. It never uses /api/claim: claims are unsigned;
  * submits each sponsorship's blocks under its OWN key, with the handle "SPONSOR: <sponsor name>" (one
    more key, "SPONSOR: Hazync trial", for every trial). One key per sponsorship because the board adds
    up work by key and shows the handle a key last submitted with. Keys are registered in the
    coordinator's `sponsor_keys` table before a pod uses them; the coordinator refuses a handle starting
    "SPONSOR" from any other key;
  * marks a sponsorship `proven` once every block of its span is covered by verified proofs from anyone
    (the coordinator does the same at submit; this catches blocks that arrived another way);
  * logs every assigned block in `sponsor_work` and every pod in `sponsor_pods`, so `report` gives a
    MEASURED cost per block, with boot and idle time counted in the all-in figure.

Money is the dangerous part. Live mode refuses to start without --max-pods, --max-usd and
--max-usd-per-hour, and every pod is terminated on normal exit, on an exception, on SIGINT/SIGTERM, when
it stalls, when its boot fails and when there is nothing left for it. See docs/COORDINATOR.md.

  python3 sponsor_bot.py                    # plan: what it would do; touches nothing
  python3 sponsor_bot.py run --live --max-pods 2 --max-usd 20 --max-usd-per-hour 2
  python3 sponsor_bot.py trial --blocks 100000,150000-150004 --live --max-pods 1 --max-usd 5 --max-usd-per-hour 1
  python3 sponsor_bot.py report             # measured cost per block, by height band
  python3 sponsor_bot.py stop-all           # terminate every hz-sponsor-* pod
  python3 sponsor_bot.py bot-key            # create the bot's API key if needed; print its public half
  python3 sponsor_bot.py import-log <db>    # copy sponsor_work and sponsor_pods from a coordinator.db copy
"""
import argparse
import datetime
import hashlib
import http.client
import json
import math
import os
import re
import secrets
import shutil
import signal
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

def bot_db_path():
    """The bot's own database (the cost log): SPONSOR_BOT_DB, else bot.db in SPONSOR_BOT_HOME, else None."""
    if os.environ.get("SPONSOR_BOT_DB"):
        return os.environ["SPONSOR_BOT_DB"]
    home = os.environ.get("SPONSOR_BOT_HOME")
    return os.path.join(home, "bot.db") if home else None


# Which sponsorships hold their blocks (paid AT LEAST the minimum, `paid` or `proving`) is the coordinator's rule
# and is decided there: /api/bot/queue lists exactly those, so an `underpaid` row, or a `paid` row below its
# minimum, is never proven on the sponsorship budget.
POD_PREFIX = "hz-sponsor-"
# RunPod's API sits behind Cloudflare, which refuses Python's default "Python-urllib/3.x" User-Agent with
# HTTP 403 "error code: 1010" (measured 2026-09-14). Without this header the bot could not deploy, list or
# terminate a pod, and every refusal was logged as "no GPU capacity".
USER_AGENT = "hazync-sponsor-bot/1 (+https://github.com/hazync/hazync)"
# After this many refused deploy requests in a row the bot stops: an API it cannot talk to will not start
# answering by itself, and it could not terminate a pod either.
RUNPOD_REFUSALS_MAX = 3
IMAGE = "runpod/pytorch:2.4.0-py3.11-cuda12.4.1-devel-ubuntu22.04"
# 4090 community hosts often never expose public SSH; A40s always did (board fleet, 2026-09-11).
GPU_TYPES = ("NVIDIA GeForce RTX 4090", "NVIDIA A40")
TRIAL_MAX = 1000
# The board handle for a sponsorship's key. The coordinator cleans handles with server.clean_handle and lets
# a registered sponsor key's handle run to len(prefix) + SPONSOR_NAME_MAX, so a 40-character name is kept.
HANDLE_PREFIX = "SPONSOR: "
NAME_MAX = 40
HANDLE_CAP = len(HANDLE_PREFIX) + NAME_MAX
TRIAL_NAME = "Hazync trial"
# `report` bands: the sponsorship price ladder's height ranges, and everything above it.
BANDS = ((1, 200000), (200001, 400000), (400001, 600000), (600001, 800000), (800001, 1000000), (1000001, 10 ** 9))
# Where the coordinator serves a block from, in its order (server.bundle_path): the bridge's bundle, then the
# legacy witness, with the same variables and default as the coordinator. Set HAZYNC_BRIDGE_OUT for the bot as
# for the coordinator: without it only the legacy witnesses count, and no pod is rented for anything above them.
BRIDGE_DIR = os.environ.get("HAZYNC_BRIDGE_OUT", "")
# A libzync coordinator (HAZYNC_LIBZYNC=1, as server.py) serves prep's leaf_<n>.bin from that directory, not the
# original bridge's bundle_<n>.json: the bot must look for the same file, or it never rents a pod for anything.
LIBZYNC = os.environ.get("HAZYNC_LIBZYNC") == "1"
# The engine board (OpenVM, engine/BOARD_ENGINE.md; HAZYNC_SPONSOR_ENGINE=1, a libzync board too): pods prove with the
# release's hzengine (CUDA) driven by its CPU product host, under the core image's key files (hazync-keys-core.tar.gz),
# instead of the RISC Zero CUDA host. The board's /api/meta method_id is then the engine image id.
ENGINE = os.environ.get("HAZYNC_SPONSOR_ENGINE") == "1"
WITNESS = os.environ.get("WITNESS_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "witnesses"))

# test_sponsor_bot.py --control sets these to show its cleanup and landed-proof tests can fail. Never set them otherwise.
_CONTROL_SKIP_CLEANUP_ON_ERROR = False
_CONTROL_IGNORE_LANDED = False
_CONTROL_IGNORE_BUNDLES = False


# ---------- the coordinator's bot API ----------

class CoordError(RuntimeError):
    """The coordinator's bot API could not be reached, or refused a request.

    `transient` is True only for "no answer" (timeout, refused connection) and 5xx: a busy or restarting
    coordinator. A 4xx (key refused, bad request) or an unreadable body is an ANSWER and is never transient."""

    def __init__(self, msg, transient=False):
        super().__init__(msg)
        self.transient = transient


class TransientError(SystemExit):
    """A read-only step BEFORE anything was rented or started failed on a transient cause (timeout, refused
    connection, 5xx). main() ends such a run as "skipped, will retry" (TRANSIENT_EXIT) instead of latching, until
    the streak is long enough to mean "down", not "busy" (see transient_exit).

    ⛔ A SystemExit subclass on purpose: anything that does not handle it explicitly still exits 1 and LATCHES,
    which is the safe default. Raise it ONLY where provably nothing has been rented, started or spent."""


# 📏 11-16 05:46: the coordinator answered /api/meta late four times in ~30 s while the box was under memory
# pressure, and that one run latched the bot off ("nothing was started and nothing was spent"); 10-12 a GitHub 504
# did the same. A transient pre-rental failure now exits TRANSIENT_EXIT (SuccessExitStatus= in the unit: no latch,
# no page). The latch still fires once the streak is TRANSIENT_LATCH_RUNS runs in a row AND spans at least
# TRANSIENT_LATCH_S, so a coordinator or GitHub that is really down still pages within about half an hour.
TRANSIENT_EXIT = 75            # EX_TEMPFAIL
TRANSIENT_LATCH_RUNS = 6
TRANSIENT_LATCH_S = 25 * 60     # 6 runs on a 5-min timer span 5 gaps, ~26-28 min measured from first to last
TRANSIENT_STATE = "transient.json"


TRANSIENT_LATCH_HARD = 12      # this many in a row latch whatever the clock says
TRANSIENT_STALE_S = 15 * 60    # a streak whose last failure is older than this is over (a run in between was clean,
                               # or a human cleared .failed after a latch): start counting afresh


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def transient_exit(msg, home, now=None, state=TRANSIENT_STATE):
    """Record one transient pre-rental failure and return the exit code: TRANSIENT_EXIT (skip, retry next timer)
    or, once the streak is long enough, raise SystemExit(msg) so the run fails and the unit latches + alerts.

    The streak lives in $SPONSOR_BOT_HOME/transient.json ({first, runs, last, error}); it is removed by a clean run
    and when it latches, so after a human clears .failed the next blip starts a NEW streak instead of re-latching.
    Latches at TRANSIENT_LATCH_RUNS runs spanning TRANSIENT_LATCH_S, or at once if the clock went backwards inside
    the streak, or at TRANSIENT_LATCH_HARD runs regardless.
    ⛔ Fails CLOSED: no state directory, or a state file that cannot be written, latches as before."""
    now = time.time() if now is None else now
    if not home or not os.path.isdir(home):
        raise SystemExit(f"{msg} (no SPONSOR_BOT_HOME to count transient failures in, so this latches)")
    path = os.path.join(home, state)
    try:
        with open(path) as f:
            st = json.load(f)
    except (OSError, ValueError):
        st = {}
    if not isinstance(st, dict):
        st = {}
    first, last, runs = st.get("first"), st.get("last"), st.get("runs")
    if not (_num(first) and _num(last) and isinstance(runs, int) and not isinstance(runs, bool) and runs >= 0) \
            or (now >= last and now - last > TRANSIENT_STALE_S):
        first, last, runs = now, now, 0            # no streak, a malformed one, or a stale one: start afresh
    runs += 1
    span = now - first
    backwards = now < last or span < 0
    if runs >= TRANSIENT_LATCH_HARD or (runs >= TRANSIENT_LATCH_RUNS and (span >= TRANSIENT_LATCH_S or backwards)):
        transient_clear(home, state)
        raise SystemExit(f"{msg} — {runs} transient failures in a row over {span / 60:.0f} min"
                         f"{' (the clock went backwards)' if backwards else ''}: this is down, not busy. Latching. "
                         f"Nothing was started and nothing was spent")
    try:
        tmp = path + ".tmp"
        _write_private(tmp, json.dumps({"first": first, "runs": runs, "last": now, "error": str(msg)[:300]}))
        os.replace(tmp, path)
    except OSError as e:
        raise SystemExit(f"{msg} (could not record the transient streak: {e}, so this latches)")
    print(f"{msg}. Transient ({runs} in a row over {span / 60:.0f} min; latches at {TRANSIENT_LATCH_RUNS} runs over "
          f"{TRANSIENT_LATCH_S // 60} min): skipped, the next timer run retries.", flush=True)
    return TRANSIENT_EXIT


def acquire_run_lock(home):
    """An exclusive lock on `home`/run.lock for the life of this process. None without a home (nothing to share),
    False when another run holds it, else the open file (keep it referenced).
    ⛔ Fails CLOSED: a lock that cannot be opened stops the run (SystemExit, so the unit latches and pages). The start
    sweep releases every unconfirmed hz-sponsor-* pod it finds, which is only safe with exactly one bot per
    SPONSOR_BOT_HOME -- and one SPONSOR_BOT_HOME per RunPod key (two homes on one key would sweep each other)."""
    if not home:
        return None
    import fcntl
    try:
        f = open(os.path.join(home, "run.lock"), "a+")
    except OSError as e:
        raise SystemExit(f"sponsor_bot: cannot open the run lock in {home} ({e}): refusing to run unlocked")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return False
    return f


def transient_clear(home, state=TRANSIENT_STATE):
    """A run got past every pre-rental check (or the streak latched): the streak is over."""
    if home:
        try:
            os.remove(os.path.join(home, state))
        except OSError:
            pass


# ⛔ ONE DROUGHT RULE. A single miss, refusal or quota answer never latches on its own -- but a bot that has tried to
# deploy for CAPACITY_LATCH_S and landed NOTHING, whatever the reason (no capacity, a 429, a 5xx, every pod over the
# price ceiling, or a request RunPod cannot place -- which also answers 400, for ever), stops with "runpod" (exit 5):
# the unit latches and OnFailure= pages, the one alert path this unprivileged bot has. Six hours: an ordinary
# afternoon of "Low" stock never stops it; a broken request costs a paid sponsorship one working day, not a week.
# Judgement, not measurement: no drought has been timed end to end yet. The streak lives in
# SPONSOR_BOT_HOME/capacity.json, so it spans timer runs and one long run alike. A pod that LANDS (live, at a known
# price within the ceiling), any landed pod still working (a partial grant is not a drought), CAPACITY_STALE_S
# without an attempt (nothing was waiting), or the latch itself ends it. Only genuine refusals (401/402/403/422,
# Cloudflare) count toward RUNPOD_REFUSALS_MAX; no answer and 5xx count toward the drought only.
CAPACITY_LATCH_S = 6 * 3600
CAPACITY_STALE_S = 2 * 3600
CAPACITY_STATE = "capacity.json"


def capacity_note(home, now, mem=None):
    """Record one deploy attempt that landed nothing. True once the streak is CAPACITY_LATCH_S long. State in
    `home`/capacity.json (`mem` without a home). A missing, malformed or unwritable state file starts afresh and never
    latches by itself."""
    path = os.path.join(home, CAPACITY_STATE) if home else None
    st = {}
    try:
        if path:
            with open(path) as f:
                st = json.load(f)
        elif mem is not None:
            st = dict(mem)
        first, last = float(st["first"]), float(st["last"])
        if not (first <= last <= now and now - last <= CAPACITY_STALE_S):
            raise ValueError("stale")
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        first = now
    st = {"first": first, "last": now}
    if path:
        try:
            with open(path + ".tmp", "w") as f:
                json.dump(st, f)
            os.replace(path + ".tmp", path)
        except OSError:
            return False
    elif mem is not None:
        mem.clear()
        mem.update(st)
    return now - first >= CAPACITY_LATCH_S


def capacity_clear(home, mem=None):
    if mem is not None:
        mem.clear()
    if home:
        try:
            os.remove(os.path.join(home, CAPACITY_STATE))
        except OSError:
            pass


COORD_ERRORS_MAX = 10     # ticks in a row the coordinator may fail before the run stops (every pod terminated)


class Coord:
    """The coordinator's sponsor bot API (/api/bot/*, server.py), signed with the bot's ed25519 key.

    The signed message is server.bot_message, written out again here because the bot does not import the
    coordinator; test_sponsor_bot.py checks the two agree."""

    def __init__(self, url, key_hex, timeout=30):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        self.url, self.timeout = url.rstrip("/"), timeout
        self.sk = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(key_hex.strip()))

    @staticmethod
    def key_path():
        if os.environ.get("SPONSOR_BOT_KEY_FILE"):
            return os.environ["SPONSOR_BOT_KEY_FILE"]
        home = os.environ.get("SPONSOR_BOT_HOME")
        return os.path.join(home, "bot.key") if home else None

    @classmethod
    def from_env(cls):
        path = cls.key_path()
        if not path or not os.path.isfile(path):
            raise SystemExit("sponsor_bot: no bot API key (SPONSOR_BOT_KEY_FILE, or bot.key in SPONSOR_BOT_HOME); "
                             "create one with `sponsor_bot.py bot-key` and give its public half to the coordinator")
        with open(path) as f:
            return cls(os.environ.get("SPONSOR_BOT_COORD_URL", "http://127.0.0.1:8899"), f.read())

    @staticmethod
    def message(method, path, ts, nonce, raw):
        return (f"hazync-sponsor-bot-v1\n{method}\n{path}\n{ts}\n{nonce}\n"
                f"{hashlib.sha256(raw or b'').hexdigest()}").encode()

    def _call(self, method, path, body=None):
        raw = b"" if body is None else json.dumps(body).encode()
        ts, nonce = str(int(time.time())), secrets.token_hex(16)
        sig = self.sk.sign(self.message(method, path, ts, nonce, raw)).hex()
        req = urllib.request.Request(self.url + path, data=raw if method == "POST" else None, method=method,
                                     headers={"Content-Type": "application/json", "User-Agent": USER_AGENT,
                                              "X-Hazync-Bot-Ts": ts, "X-Hazync-Bot-Nonce": nonce, "X-Hazync-Bot-Sig": sig})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            try:
                detail = json.loads(e.read() or b"{}").get("error") or ""
            except ValueError:
                detail = ""
            raise CoordError(f"the coordinator answered {e.code} to {method} {path.split('?')[0]}: {detail}",
                             transient=e.code >= 500) from None
        except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
            raise CoordError(f"the coordinator could not be reached for {method} {path.split('?')[0]}: {e}",
                             transient=True) from None
        except ValueError as e:
            raise CoordError(f"the coordinator sent an unreadable answer to {method} {path.split('?')[0]}: {e}") from None

    def queue(self):
        return self._call("GET", "/api/bot/queue")["sponsorships"]

    def blocks(self, heights):
        """{height: {"covered", "proofs": [{"pubkey", "ts"}], "claimed", "held"}}"""
        hs, out = sorted({int(h) for h in heights}), {}
        for i in range(0, len(hs), 1000):
            got = self._call("GET", "/api/bot/blocks?h=" + ",".join(str(h) for h in hs[i:i + 1000]))["blocks"]
            out.update({int(k): v for k, v in got.items()})
        return out

    def sponsorship(self, sid):
        return self._call("GET", f"/api/bot/sponsorship/{int(sid)}")

    def register_key(self, pubkey, sid, handle):
        return self._call("POST", "/api/bot/key", {"pubkey": pubkey, "sponsorship_id": sid, "handle": handle})

    def proving(self, sid):
        return self._call("POST", "/api/bot/proving", {"sponsorship_id": int(sid)})

    def reconcile(self):
        return self._call("POST", "/api/bot/reconcile", {})["proven"]


def bot_key(path):
    """Create the bot's API key at `path` if it is missing (mode 600); return its public half in hex."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization as ser
    if not os.path.isfile(path):
        os.makedirs(os.path.dirname(path) or ".", mode=0o700, exist_ok=True)
        sk = Ed25519PrivateKey.generate()
        _write_private(path, sk.private_bytes(ser.Encoding.Raw, ser.PrivateFormat.Raw, ser.NoEncryption()).hex())
    with open(path) as f:
        sk = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(f.read().strip()))
    return sk.public_key().public_bytes(ser.Encoding.Raw, ser.PublicFormat.Raw).hex()


# ---------- the bot's own database: the cost log ----------

def connect(db_path=None, readonly=False):
    path = db_path or bot_db_path()
    if not path:
        raise SystemExit("sponsor_bot: set SPONSOR_BOT_DB, or SPONSOR_BOT_HOME (the cost log is bot.db there)")
    c = (sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30) if readonly
         else sqlite3.connect(path, timeout=30))
    c.row_factory = sqlite3.Row
    return c


def ensure_tables(c):
    c.executescript("""
      CREATE TABLE IF NOT EXISTS sponsor_work(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sponsorship_id INTEGER,                 -- NULL for a trial block
        height INTEGER NOT NULL, pod_id TEXT, gpu_type TEXT, cost_per_hr REAL,
        assigned_at REAL, proven_at REAL, seconds REAL, usd_estimate REAL,
        outcome TEXT,                           -- NULL while in flight; proven | stalled | failed | cancelled
        pubkey TEXT);                           -- the identity the block was proved under
      CREATE INDEX IF NOT EXISTS sponsor_work_height ON sponsor_work(height);
      CREATE TABLE IF NOT EXISTS sponsor_pods(
        pod_id TEXT PRIMARY KEY, name TEXT, gpu_type TEXT, cost_per_hr REAL,
        created_at REAL, terminated_at REAL, usd_estimate REAL, note TEXT);
      CREATE TABLE IF NOT EXISTS regen_queue(
        height INTEGER PRIMARY KEY,             -- one row per height; re-queueing is a no-op
        sponsorship_id INTEGER,                 -- the paid sponsorship that wants it
        queued_at REAL NOT NULL,
        started_at REAL, finished_at REAL,      -- started and not finished == in flight, at most one
        pid INTEGER,                            -- the replay's pid, so a killed bot's row can be reaped
        rung INTEGER,                           -- the archived checkpoint it seeded from
        outcome TEXT,                           -- NULL while queued or running; done | refused | failed
        detail TEXT);
      CREATE INDEX IF NOT EXISTS regen_queue_outcome ON regen_queue(outcome);
    """)
    if "pubkey" not in {r[1] for r in c.execute("PRAGMA table_info(sponsor_work)")}:
        c.execute("ALTER TABLE sponsor_work ADD COLUMN pubkey TEXT")
    c.commit()


def import_log(src, c):
    """Copy sponsor_work and sponsor_pods from a copy of the coordinator's database, where the bot kept its log
    before #351, into the bot's own. Rows already present (by id and pod id) are left alone. Returns (work, pods)."""
    ensure_tables(c)
    s = sqlite3.connect(f"file:{src}?mode=ro", uri=True, timeout=30)
    s.row_factory = sqlite3.Row
    try:
        cols = {r[1] for r in s.execute("PRAGMA table_info(sponsor_work)")}
        wcols = [k for k in ("id", "sponsorship_id", "height", "pod_id", "gpu_type", "cost_per_hr", "assigned_at",
                             "proven_at", "seconds", "usd_estimate", "outcome", "pubkey") if k in cols]
        pcols = ["pod_id", "name", "gpu_type", "cost_per_hr", "created_at", "terminated_at", "usd_estimate", "note"]
        w = p = 0
        if wcols:
            for r in s.execute(f"SELECT {','.join(wcols)} FROM sponsor_work"):
                w += c.execute(f"INSERT OR IGNORE INTO sponsor_work({','.join(wcols)}) VALUES({','.join('?' * len(wcols))})",
                               tuple(r)).rowcount
        if s.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sponsor_pods'").fetchone():
            for r in s.execute(f"SELECT {','.join(pcols)} FROM sponsor_pods"):
                p += c.execute(f"INSERT OR IGNORE INTO sponsor_pods({','.join(pcols)}) VALUES({','.join('?' * len(pcols))})",
                               tuple(r)).rowcount
        c.commit()
    finally:
        s.close()
    return w, p


# ---------- identities ----------

def board_handle(name):
    """"SPONSOR: <name>" exactly as the board will show it: server.clean_handle's rule (printable only,
    no < > & " ', trimmed), capped at HANDLE_CAP."""
    h = "".join(ch for ch in HANDLE_PREFIX + str(name or "") if ch.isprintable() and ch not in "<>&\"'").strip()
    return h[:HANDLE_CAP]


def _write_private(path, text):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.chmod(path, 0o600)


def identity(home, sponsorship_id, name):
    """The key a sponsorship's blocks are proved under, in $home/identities/<id | trial>/ as the worker
    expects (key.hex, the raw ed25519 seed in hex, and handle). Created once and reused."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization as ser
    tag = "trial" if sponsorship_id is None else str(int(sponsorship_id))
    d = os.path.join(home, "identities", tag)
    os.makedirs(d, mode=0o700, exist_ok=True)
    kp = os.path.join(d, "key.hex")
    if not os.path.isfile(kp):
        sk = Ed25519PrivateKey.generate()
        _write_private(kp, sk.private_bytes(ser.Encoding.Raw, ser.PrivateFormat.Raw, ser.NoEncryption()).hex())
    with open(kp) as f:
        sk = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(f.read().strip()))
    pub = sk.public_key().public_bytes(ser.Encoding.Raw, ser.PublicFormat.Raw).hex()
    hp = os.path.join(d, "handle")
    if sponsorship_id is not None and name is None and os.path.isfile(hp):
        with open(hp) as f:                      # a lookup: keep the handle the key was made with
            handle = f.read().strip()
    else:
        handle = board_handle(TRIAL_NAME if sponsorship_id is None else name)
        if not os.path.isfile(hp) or open(hp).read().strip() != handle:
            _write_private(hp, handle + "\n")
    return {"tag": tag, "home": d, "pubkey": pub, "handle": handle}


def register_key(coord, ident, sponsorship_id):
    """Register a key with the coordinator (sponsor_keys), so it may use a "SPONSOR" handle. Idempotent. The
    coordinator checks the handle against the sponsorship's name and that the sponsorship holds."""
    coord.register_key(ident["pubkey"], sponsorship_id, ident["handle"])


def queue(coord):
    """Sponsorships that hold their blocks, oldest payment first, as the coordinator decides."""
    return coord.queue()


def plan(rows):
    return [f"sponsorship #{r['id']}: would prove blocks {r['lo']} to {r['hi']} "
            f"({r['hi'] - r['lo'] + 1} blocks) for {r['name']}" for r in rows]


def has_bundle(h):
    """True when the coordinator can serve block h to a worker, so a pod can prove it."""
    if _CONTROL_IGNORE_BUNDLES:
        return True
    name = f"leaf_{int(h)}.bin" if LIBZYNC else f"bundle_{int(h)}.json"
    files = ([os.path.join(BRIDGE_DIR, name)] if BRIDGE_DIR else []) \
        + [os.path.join(WITNESS, f"block_{int(h)}.json")]
    return any(os.path.exists(f) for f in files)


# Measured on the live coordinator's own bridge journal, 2026-09-18: 230,000 -> 742,257 is 508,000 blocks
# in 41.4 h of walking. There is no single rate for the chain — 0.019 s/block below 100,000 against 0.596
# near the tip, because the cost follows the UTXO set — so this is the average across the gap, which is
# the span these replays actually walk.
REGEN_S_PER_BLOCK = 0.294
# A replay longer than this is REPORTED, never suggested: it is a decision, not a chore.
REGEN_WALK_WARN = 50000
CKPT_ARCHIVE = os.environ.get("HAZYNC_CKPT_ARCHIVE", "/srv/bulk/hazync/checkpoints")

# test_regen_advice.py --control sets this, to show the "no checkpoint below it" refusal can fail.
_CONTROL_IGNORE_MISSING_RUNG = False


def regen_advice(plan, waiting, s_per_block=REGEN_S_PER_BLOCK, warn_blocks=REGEN_WALK_WARN):
    """One line on whether held blocks with no bundle can be regenerated, and what that would cost.

    Pure. `plan` is what regen_bundles.plan() returned, so the "strictly below" rule lives in ONE place
    rather than being restated here where the two could drift apart.
    """
    if not plan:
        return None
    if plan["missing"] and not _CONTROL_IGNORE_MISSING_RUNG:
        return (f"{waiting} held block(s) have no bundle and CANNOT be regenerated: no archived checkpoint "
                f"below height {min(plan['missing'])}. A replay without one starts at GENESIS (~6 days) "
                f"while looking exactly like a working job.")
    span = plan["hi"] - plan["rung"]
    hours = span * s_per_block / 3600.0
    if span > warn_blocks:
        return (f"{waiting} held block(s) have no bundle. Regeneration is possible but expensive: the "
                f"nearest checkpoint below them is {plan['rung']:,}, so the replay walks {span:,} blocks "
                f"(~{hours:.1f} h at the measured {s_per_block} s/block) to produce {waiting}. NOT started "
                f"— hazync#379 puts checkpoints inside the gap, cutting this to ~{warn_blocks:,} blocks.")
    return (f"{waiting} held block(s) have no bundle; regenerate from checkpoint {plan['rung']:,} with a "
            f"{span:,}-block replay (~{hours:.1f} h): "
            f"coordinator/deploy/regen_bundles.py --heights <heights> --apply")


def regen_note(heights):
    """regen_advice() for these heights against the archived checkpoints, or None.

    ⛔ NEVER RAISES. This runs at startup, before a single pod is rented; an exception here would stop
    every sponsorship over what is only a reporting improvement. Any failure falls back to the caller's
    plain message.

    ⛔ The import is lazy on purpose: regen_bundles imports THIS module inside its own main() for
    --from-waiting, so importing it at module level here would be a cycle.
    """
    try:
        import sys
        d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "deploy")
        if d not in sys.path:
            sys.path.insert(0, d)
        import regen_bundles
        return regen_advice(regen_bundles.plan(heights, regen_bundles.archived_rungs(CKPT_ARCHIVE)),
                            len(heights))
    except Exception:
        return None


# ---------- the regeneration queue (hazync#347) ----------
#
# regen_advice() above REPORTS. This QUEUES and RUNS, one replay at a time, because the operator's ruling is
# that coordinator CPU may be spent on a block SOMEONE HAS PAID FOR: "if the compute falls onto our
# coordinator then no i dont want it at all" / "yes its fine for sponsor bot as they are paying". Payment is
# the rate limiter, so only held (paid) sponsorships reach this queue — never a public request.
#
# ⛔ ONE AT A TIME IS THE SAFETY PROPERTY, NOT TIDINESS. A replay is ~10 GB of accumulator against a 62.8 GiB
# box that also serves the board. Two at once is two bridges on one machine, which is exactly the shape that
# OOM-killed the live bridge 23 times overnight on 2026-09-18. regen_bundles.py has no lock of its own.

REGEN_BIN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "deploy", "regen_bundles.py")
BRIDGE_BINARY = "hazync-host-bridge"

# test_regen_queue.py --control sets these, to show the one-at-a-time and bridge guards can fail.
_CONTROL_IGNORE_ONE_AT_A_TIME = False
_CONTROL_IGNORE_BRIDGE_BUSY = False


def bridge_running(proc="/proc"):
    """PIDs of any bridge already walking on this box, excluding this process. Empty when none.

    ⛔ READ /proc, NEVER `pgrep -f hazync-host-bridge`. pgrep's own command line contains the pattern, and
    so does this module (REGEN_BIN is logged, and the replay's argv names the binary), so a name match
    reports a bridge that is only the bot talking about one. Matching basename(argv[0]) exactly means the
    process must BE the bridge, not mention it. A clean box reporting a phantom process has cost hours
    three separate times.
    """
    me, out = os.getpid(), []
    try:
        names = os.listdir(proc)
    except OSError:
        return []
    for name in names:
        if not name.isdigit() or int(name) == me:
            continue
        try:
            with open(os.path.join(proc, name, "cmdline"), "rb") as f:
                argv0 = f.read().split(b"\0")[0]
        except OSError:
            continue                      # the process exited between listdir and open: not a bridge
        if argv0 and os.path.basename(argv0.decode("utf-8", "replace")) == BRIDGE_BINARY:
            out.append(int(name))
    return sorted(out)


def regen_enqueue(c, pairs, now):
    """Queue (sponsorship_id, height) pairs for regeneration. Already-queued heights are left alone. Count added."""
    n = 0
    for sid, h in pairs:
        n += c.execute("INSERT OR IGNORE INTO regen_queue(height, sponsorship_id, queued_at) VALUES(?,?,?)",
                       (int(h), sid, now)).rowcount
    c.commit()
    return n


def regen_inflight(c):
    """The row whose replay was started and has not finished, or None. At most one by construction."""
    return c.execute("SELECT * FROM regen_queue WHERE started_at IS NOT NULL AND finished_at IS NULL "
                     "ORDER BY started_at LIMIT 1").fetchone()


def regen_next(c):
    """The oldest queued height not yet attempted, or None."""
    return c.execute("SELECT * FROM regen_queue WHERE started_at IS NULL AND outcome IS NULL "
                     "ORDER BY queued_at, height LIMIT 1").fetchone()


def regen_reap(c, now, alive=None):
    """Fail any row left in flight by a bot that stopped mid-replay. Returns the heights reaped.

    ⛔ Without this a killed bot leaves a row started-but-never-finished, and the one-at-a-time guard then
    refuses every future replay for ever — a queue that silently stops working and reports nothing.
    """
    alive = bridge_running() if alive is None else alive
    reaped = []
    for r in c.execute("SELECT height, pid FROM regen_queue WHERE started_at IS NOT NULL "
                       "AND finished_at IS NULL").fetchall():
        if r["pid"] and r["pid"] in alive:
            continue                       # still walking: leave it alone
        c.execute("UPDATE regen_queue SET finished_at=?, outcome='failed', "
                  "detail='the bot stopped while this replay was running' WHERE height=?", (now, r["height"]))
        reaped.append(r["height"])
    if reaped:
        c.commit()
    return reaped


def regen_start(c, height, pid, rung, now):
    c.execute("UPDATE regen_queue SET started_at=?, pid=?, rung=? WHERE height=?", (now, pid, rung, height))
    c.commit()


def regen_finish(c, height, rc, detail, now):
    """Map regen_bundles.main()'s exit codes onto an outcome. They are pinned by its own docstring:
    0 ran, 1 something is wrong, 2 could not check (no rung below, no bridge, no space)."""
    outcome = {0: "done", 2: "refused"}.get(rc, "failed")
    c.execute("UPDATE regen_queue SET finished_at=?, outcome=?, detail=? WHERE height=?",
              (now, outcome, (detail or "")[:500], height))
    c.commit()
    return outcome


def covered(coord, heights):
    """The heights among `heights` covered by verified proofs, whoever made them."""
    return {h for h, f in coord.blocks(heights).items() if f["covered"]} if heights else set()


def reconcile(coord):
    """Ask the coordinator to move every held sponsorship whose whole span is covered to `proven`. Their ids."""
    return coord.reconcile()


def reconcile_work(c, coord):
    """Correct work rows logged `cancelled`, `failed` or `stalled` whose block was in fact proven under the row's
    own key while its pod was still alive. A proof can land after the bot's last look and before it stops the
    pod: trial 2's pod proved blocks 90000 and 90001 in the minute before the bot stopped on an error, and both
    were logged `cancelled`. A proof that lands after the pod was stopped is left alone, since it cannot be told
    apart from another pod's work. Seconds run from that pod's previous proof, or from the assignment, to this
    proof's own timestamp. Returns the number of rows corrected."""
    if _CONTROL_IGNORE_LANDED:
        return 0
    try:
        work = c.execute(
            "SELECT w.id, w.height, w.pod_id, w.cost_per_hr, w.assigned_at, w.outcome, w.pubkey, p.terminated_at"
            " FROM sponsor_work w JOIN sponsor_pods p ON p.pod_id = w.pod_id"
            " WHERE p.terminated_at IS NOT NULL AND w.pubkey IS NOT NULL").fetchall()
    except sqlite3.OperationalError:
        return 0
    # Only pods with a row that could need correcting; every row of such a pod still counts for its timeline.
    pods = {w["pod_id"] for w in work if w["outcome"] in ("cancelled", "failed", "stalled")}
    work = [w for w in work if w["pod_id"] in pods]
    if not work:
        return 0
    facts = coord.blocks({w["height"] for w in work})
    rows = sorted(({"id": w["id"], "height": w["height"], "pod_id": w["pod_id"], "cost_per_hr": w["cost_per_hr"],
                    "assigned_at": w["assigned_at"], "outcome": w["outcome"], "ts": pr["ts"]}
                   for w in work for pr in facts[w["height"]]["proofs"]
                   if pr["pubkey"] == w["pubkey"] and pr["ts"] is not None
                   and w["assigned_at"] <= pr["ts"] <= w["terminated_at"]),
                  key=lambda r: (r["pod_id"], r["ts"]))
    fixed, last, seen = 0, {}, set()
    for r in rows:
        if r["id"] in seen:
            continue
        seen.add(r["id"])
        start = max(r["assigned_at"], last.get(r["pod_id"], r["assigned_at"]))
        last[r["pod_id"]] = r["ts"]
        if r["outcome"] not in ("cancelled", "failed", "stalled"):
            continue
        if c.execute("SELECT 1 FROM sponsor_work WHERE height=? AND outcome='proven' LIMIT 1", (r["height"],)).fetchone():
            continue
        secs = max(0.0, r["ts"] - start)
        cur = c.execute("UPDATE sponsor_work SET outcome='proven', proven_at=?, seconds=?, usd_estimate=?"
                        " WHERE id=? AND outcome=?",
                        (r["ts"], secs, secs * (r["cost_per_hr"] or 0.0) / 3600.0, r["id"], r["outcome"]))
        fixed += cur.rowcount
    c.commit()
    return fixed


def pending_work(coord, busy=(), trial=None, need_bundle=True):
    """[(sponsorship id, or None for a trial, height)] still to prove, in the order to prove them:
    held sponsorships oldest payment first, heights in order, skipping covered and busy heights, and heights
    with no bundle yet (unless need_bundle is False): no pod can prove those, so renting one would only spend."""
    busy = set(busy)
    ok = has_bundle if need_bundle else (lambda h: True)
    if trial is not None:
        cov = covered(coord, trial)
        return [(None, h) for h in trial if h not in busy and h not in cov and ok(h)]
    out, seen = [], set()
    for r in coord.queue():
        for h in r["todo"]:                     # the coordinator's uncovered heights, in order
            if h not in busy and h not in seen and ok(h):
                seen.add(h)
                out.append((r["id"], h))
    return out


def parse_blocks(spec):
    """'100000,150000-150004' -> [100000, 150000, ..., 150004]; at most TRIAL_MAX blocks."""
    heights = []
    for part in str(spec or "").split(","):
        part = part.strip()
        if not part:
            continue
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        if not m:
            raise ValueError(f"not a block or a range of blocks: {part!r}")
        lo, hi = int(m.group(1)), int(m.group(2) or m.group(1))
        if lo < 1 or hi < lo:
            raise ValueError(f"write a range lowest first, from block 1: {part!r}")
        if hi - lo + 1 > TRIAL_MAX:
            raise ValueError(f"a trial proves at most {TRIAL_MAX} blocks: {part!r}")
        heights.extend(range(lo, hi + 1))
    seen = set()
    out = [h for h in heights if not (h in seen or seen.add(h))]
    if not out:
        raise ValueError("no blocks given")
    if len(out) > TRIAL_MAX:
        raise ValueError(f"a trial proves at most {TRIAL_MAX} blocks ({len(out)} given)")
    return out


def trial_refusals(coord, heights):
    """Why each trial block may not be proven by the bot: already proven, no bundle yet, claimed right now, or held."""
    facts = coord.blocks(heights) if heights else {}
    out = []
    for h in heights:
        f = facts[h]
        if f["covered"]:
            out.append(f"block {h} is already proven")
        elif not has_bundle(h):
            out.append(f"block {h} has no bundle yet, so no pod can prove it")
        elif f["claimed"]:
            out.append(f"block {h} is claimed by a prover right now")
        elif f["held"] is not None:
            out.append(f"block {h} is held for sponsorship #{f['held']}")
    return out


# ---------- RunPod ----------
#
# ⛔ REST API v2, NOT GraphQL. RunPod deprecated api.runpod.io/graphql (retiring "early 2027"); every call here
# is the documented v2 equivalent (docs.runpod.io/api-reference-v2, schema at api.runpod.io/v2/openapi.json):
#
#     podFindAndDeployOnDemand      POST   /v2/pods             {name, image, cloud, gpu{id,count}, disk, ports[], env{}}
#     myself { pods }               GET    /v2/pods             cursor-paginated; `cost` is the old costPerHr
#     pod(input:{podId})            GET    /v2/pods/{id}        the LIVE port mapping (see ports_of)
#     podTerminate                  DELETE /v2/pods/{id}        204; 404 once it is gone
#     gpuTypes / lowestPrice        GET    /v2/catalog/gpus     ?include=AVAILABILITY&product=POD&cloud=SECURE&count=1
#
# ⚠ What changed underneath, and what the client does about it:
#   * A capacity miss is HTTP 400 with only a human `detail` (no machine-readable code). GraphQL answered it
#     with `data: {podFindAndDeployOnDemand: null}`. Both are "RunPod answered, this type had no capacity".
#   * A refusal (401 key, 402 balance, 403 Cloudflare or pool access, 422 contract) is never reported as "no GPU
#     capacity": it counts toward RUNPOD_REFUSALS_MAX. A 429, a 5xx or no answer is neither -- it counts toward
#     the drought rule only (CAPACITY_*).
#   * `cloud` takes only SECURE or COMMUNITY (`ALL` is gone). We always send SECURE (test_pod_cloud_type.py).
#   * There is no `isIpPublic` on a port. A mapping is public when it has a `public` port and its `ip` is a
#     GLOBAL address. ⛔ Not "not private": RunPod's internal addresses are 100.65.x.x, carrier-grade NAT
#     space (100.64.0.0/10), which Python does not call private -- exactly the entries GraphQL flagged
#     isIpPublic:false (~/libzync-gpu/live/fleet.txt recorded them). `is_global` excludes both.
#   * GET /v2/pods may leave out the live mapping (RunPod documents `ssh.direct` as null in the listing and
#     says to fetch the pod by id for it), so a caller that needs SSH asks ports_of(pod_id) for the pods it is
#     waiting on, never every pod on every look.
REST_URL = "https://api.runpod.io/v2"
POD_CLOUD = "SECURE"
# 400 is RunPod's "this GPU could not be placed" -- and ALSO a deterministic rule breach (RunPod's create docs: if
# EVERY candidate answers 400, suspect the request). ⛔ A 400 is a CAPACITY MISS here, always: the catalogue's
# "LOW" is the standing state of the cards we rent (docs/OPERATIONS.md: 45 requested, 17 granted, every type
# "Low"), so "the catalogue shows stock" cannot tell a rule breach from a drought. A request RunPod can never place
# is caught by TIME instead: the drought rule (CAPACITY_* below).
NO_CAPACITY_STATUS = 400
# Statuses that say nothing about ONE type: the key (401), the balance (402), the request contract (422). Each is
# a refusal however the other types answered -- trying the next type cannot fix it, and a 400 on that next type
# must not hide it.
REQUEST_REFUSALS = (401, 402, 422)
# The per-user quota answered 429 through every retry: neither a refusal nor a capacity miss. The bot backs off.
RATE_LIMITED = 429
# RunPod's v2 quota is per user and shared by EVERY process on the key: 180/min, 7,200/hour (= 120/min
# sustained) and 86,400/day (RateLimit-Policy, read 2026-11-18). Retry-After can be up to 3,600 s when the hour
# window is spent. A 429 was never processed, so even a create is safe to retry once the window says so; this
# client waits at most RATE_LIMIT_WAIT_MAX_S per retry and then hands the caller `retry_after`.
RATE_LIMIT_RETRIES = 2
RATE_LIMIT_WAIT_MAX_S = 60.0
# Poll budgets that stay well under the SUSTAINED rate: a 5-min bot tick and one GET per waiting pod.


class RunPodError(RuntimeError):
    """RunPod refused a request, or did not answer. `status` is the HTTP status (None: no answer at all);
    `detail` is RunPod's problem+json detail; `problem` is False for a body that was not RunPod's own (a
    Cloudflare `error code: 1010` page, which refuses EVERY request, whatever the type)."""

    def __init__(self, msg, status=None, detail="", problem=False, retry_after=None):
        super().__init__(msg)
        self.status, self.detail, self.problem, self.retry_after = status, detail, problem, retry_after


def _public_ip(ip):
    import ipaddress
    try:
        return ipaddress.ip_address(str(ip)).is_global       # ⛔ not `not is_private`: 100.65.x.x is RunPod-internal
    except ValueError:
        return False


def pod_ports(pod):
    """{private port: (public ip, public port)} from a v2 pod object: the mapping GraphQL flagged isIpPublic.
    Only GLOBAL addresses qualify, so an internal entry can never win whatever its order; among several global
    entries for one port the FIRST is kept (deterministic, and the same rule the shell scripts use)."""
    out = {}
    for x in (((pod or {}).get("runtime") or {}).get("ports")) or []:
        try:
            priv, pub, ip = int(x.get("private")), x.get("public"), x.get("ip")
        except (TypeError, ValueError):
            continue
        if pub is None or not ip or not _public_ip(ip):
            continue
        out.setdefault(priv, (ip, int(pub)))
    # `ssh.direct` is RunPod's own reading of the 22/tcp mapping; use it when the runtime list has none.
    direct = ((pod or {}).get("ssh") or {}).get("direct") or {}
    if 22 not in out and direct.get("host") and direct.get("port") and _public_ip(direct["host"]):
        out[22] = (direct["host"], int(direct["port"]))
    return out


class RunPod:
    """The RunPod calls the board fleet uses -- deploy, list, terminate, the GPU catalogue -- on REST API v2."""

    def __init__(self, key, url=REST_URL, timeout=60, sleep=time.sleep):
        self.key, self.url, self.timeout, self._sleep = key, url.rstrip("/"), timeout, sleep
        self.last_misses = []                # [(type, 400 detail)] from the last deploy

    @staticmethod
    def key_path():
        """RUNPOD_API_KEY_FILE, else runpod.key in SPONSOR_BOT_HOME. Never the home directory: on the
        coordinator box the bot runs as `hazync`, which has none."""
        path = os.environ.get("RUNPOD_API_KEY_FILE")
        if not path and os.environ.get("SPONSOR_BOT_HOME"):
            path = os.path.join(os.environ["SPONSOR_BOT_HOME"], "runpod.key")
        if not path:
            raise SystemExit("sponsor_bot: set RUNPOD_API_KEY_FILE, or SPONSOR_BOT_HOME with runpod.key in it")
        return path

    @classmethod
    def from_env(cls):
        path = cls.key_path()
        if not os.path.isfile(path):
            raise SystemExit(f"sponsor_bot: no RunPod API key file at {path} (set RUNPOD_API_KEY_FILE)")
        with open(path) as f:
            key = f.read().strip()
        if not key:
            raise SystemExit(f"sponsor_bot: the RunPod API key file {path} is empty")
        return cls(key)

    def _req(self, method, path, body=None, query=None):
        """One v2 call. The parsed JSON body, or None for an empty one (204). RunPodError otherwise."""
        url = self.url + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        headers = {"Authorization": f"Bearer {self.key}", "Accept": "application/json"}
        if USER_AGENT:
            headers["User-Agent"] = USER_AGENT
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode()
        for attempt in range(RATE_LIMIT_RETRIES + 1):
            req = urllib.request.Request(url, data=data, headers=headers, method=method)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    raw = r.read()
                return json.loads(raw) if raw.strip() else None
            except urllib.error.HTTPError as e:
                try:
                    text = e.read()[:400].decode(errors="replace").strip()
                except Exception:
                    text = ""
                retry_after = None
                if e.code == 429:
                    try:
                        retry_after = float(e.headers.get("Retry-After") or 5)
                    except (TypeError, ValueError):
                        retry_after = 5.0
                if e.code == 429 and attempt < RATE_LIMIT_RETRIES:
                    self._sleep(min(max(retry_after, 1.0), RATE_LIMIT_WAIT_MAX_S))
                    continue
                # RunPod answers application/problem+json {title, status, detail, errors[]}: say the detail.
                problem = False
                try:
                    prob = json.loads(text)
                    problem = isinstance(prob, dict)
                    text = "; ".join([str(prob.get("detail") or prob.get("title") or "")]
                                     + [str(x) for x in (prob.get("errors") or [])][:3]).strip("; ")
                except Exception:
                    pass
                raise RunPodError(f"HTTP {e.code} {e.reason}: {text[:200]}", status=e.code, detail=text[:200],
                                  problem=problem, retry_after=retry_after) from e
            except Exception as e:
                raise RunPodError(f"{type(e).__name__}: {e}") from e

    # -- pods --

    def create_pod(self, name, gpu_type, ssh_pubkey, ports=("22/tcp",), disk_gb=40, gpu_count=1):
        """POST /v2/pods: one on-demand pod with `gpu_count` GPUs of exactly this type. The v2 pod object (201)."""
        # ⛔ SECURE CLOUD, NOT COMMUNITY. Community hosts mostly never start -- RunPod accepts the deploy and
        # never publishes a port, so the caller waits out its full SSH timeout having paid for a pod that never
        # existed. Measured 2026-09-20 in tip_smoke.deploy_listening, where the split is by PRICE:
        #     $0.34/hr   1 of 6 started   (17%)
        #     $0.74/hr  14 of 14 started  (100%)
        # Every Python deploy path comes through here; test_pod_cloud_type.py checks every deploy path in the repo.
        body = {"name": name, "cloud": "SECURE", "gpu": {"id": gpu_type, "count": int(gpu_count)},
                "image": IMAGE, "disk": int(disk_gb), "ports": list(ports),
                "env": {"PUBLIC_KEY": ssh_pubkey}}
        return self._req("POST", "/pods", body)

    def _deploy_first(self, name, ssh_pubkey, gpu_types, ports, disk_gb=40, gpu_count=1):
        """Walk gpu_types in order: (v2 pod, type) for the first RunPod placed. None when RunPod answered and no
        type had capacity. RunPodError when RunPod refused the request: that is not a capacity miss, and
        treating it as one hid a Cloudflare 403 behind "no GPU capacity" on the first trial.

        * 401/402/422, or a 403 that is not RunPod's own answer (Cloudflare): raised at once -- no other type
          can fix the key, the balance, the request or the client.
        * 400: a capacity miss, on every type (see NO_CAPACITY_STATUS); `self.last_misses` [(type, detail)] keeps
          RunPod's words for the caller's log.
        * NO ANSWER, 5xx, or RunPod's own 403 ("no access to this pool"): that type is skipped; raised only if no
          type answered at all. ⚠ With no answer the pod may exist anyway -- nothing here looks for it. Every pod a
          run creates carries that run's unique name prefix, and the run's own sweep (by LISTING that prefix)
          releases whatever it does not track, however late the pod appears."""
        refused = None
        answered = False
        misses = []
        self.last_misses = misses
        for gt in gpu_types:
            try:
                p = self.create_pod(name, gt, ssh_pubkey, ports=ports, disk_gb=disk_gb, gpu_count=gpu_count)
                answered = True
            except RunPodError as e:
                if e.status in REQUEST_REFUSALS or (e.status == 403 and not e.problem):
                    raise
                if e.status == NO_CAPACITY_STATUS:
                    answered, p = True, None
                    misses.append((gt, e.detail))
                else:
                    refused, p = e, None
            if p and p.get("id"):
                return p, gt
        if refused is not None and not answered:
            raise refused
        return None

    def deploy(self, name, ssh_pubkey, gpu_types=GPU_TYPES, gpu_count=1, disk_gb=40):
        """One on-demand pod of `gpu_count` GPUs (1 for the bot), trying each GPU type in turn. None when RunPod
        answered and no type had capacity. RunPodError when RunPod refused the request for every type."""
        got = self._deploy_first(name, ssh_pubkey, gpu_types, ("22/tcp",), disk_gb=disk_gb, gpu_count=gpu_count)
        if not got:
            return None
        p, gt = got
        return {"id": p["id"], "name": name, "gpu_type": gt, "cost_per_hr": float(p.get("cost") or 0)}

    @staticmethod
    def _row(p):
        ports = pod_ports(p)
        return {"id": p["id"], "name": p.get("name") or "", "cost_per_hr": float(p.get("cost") or 0),
                "ssh": ports.get(22), "status": p.get("status"),
                "gpu_type": (p.get("gpu") or {}).get("id"), "dc": p.get("dataCenterId"),
                "uptime_s": (p.get("runtime") or {}).get("uptime")}

    def pods(self):
        """Every pod on the account (all pages). `ssh` is None where the listing carries no live mapping."""
        out, cursor = [], None
        for _ in range(1000):                        # a cursor that never ends must not hang the caller
            q = {"limit": 1000}
            if cursor:
                q["cursor"] = cursor
            d = self._req("GET", "/pods", query=q)
            # ⛔ A 200 that is not a listing is NOT "no pods": every caller that confirms a termination by absence
            # would read it as "gone" while the pod bills.
            if not isinstance(d, dict) or not isinstance(d.get("pods"), list) \
                    or not isinstance(d.get("pagination"), dict):
                raise RunPodError(f"GET /v2/pods answered without a listing: {str(d)[:120]}")
            out += [self._row(p) for p in d["pods"] if p.get("id")]
            pg = d["pagination"]
            cursor = pg.get("nextCursor")
            if not pg.get("hasNextPage") or not cursor:
                return out
        raise RunPodError("GET /v2/pods: pagination did not end")

    def pod_raw(self, pod_id):
        """GET /v2/pods/{id}: the v2 pod object, or None when RunPod no longer has it."""
        try:
            return self._req("GET", "/pods/" + urllib.parse.quote(str(pod_id), safe=""))
        except RunPodError as e:
            if e.status == 404:
                return None
            raise

    def pod(self, pod_id):
        p = self.pod_raw(pod_id)
        return self._row(p) if p and p.get("id") else None

    def ports_of(self, pod_id):
        """{privatePort: (ip, publicPort)} for one pod, or {} while it is still starting (or gone)."""
        return pod_ports(self.pod_raw(pod_id))

    def ssh_of(self, pod_id):
        """(ip, port) of the pod's public SSH, or None while it has none."""
        return self.ports_of(pod_id).get(22)

    def terminate(self, pod_id):
        """DELETE /v2/pods/{id}. A pod RunPod no longer has (404) is already what we asked for."""
        try:
            self._req("DELETE", "/pods/" + urllib.parse.quote(str(pod_id), safe=""))
        except RunPodError as e:
            if e.status != 404:
                raise

    # -- the GPU catalogue --

    def gpu_catalog(self, stock=False):
        """GET /v2/catalog/gpus: [{id, name, memory, secure, community, price{secure,community}, ...}].
        With stock=True each type also carries `availability` (NONE/LOW/MEDIUM/HIGH) for ONE GPU on a SECURE
        pod -- what GraphQL's lowestPrice stockStatus answered for gpuCount 1 on the secure cloud."""
        q = {"include": "AVAILABILITY", "product": "POD", "cloud": POD_CLOUD, "count": 1} if stock else None
        return list((self._req("GET", "/catalog/gpus", query=q) or {}).get("gpus") or [])

    def gpu_type_ids(self):
        """Every GPU type id RunPod lists. ⛔ Check a requested type against this BEFORE renting. GraphQL
        accepted an unknown gpuTypeId and matched nothing; v2's create may well answer it with the same 400 as
        a capacity miss (400 is documented for both), so without this a typo reads as "no capacity"."""
        return {g["id"] for g in self.gpu_catalog() if g.get("id")}


# ⛔ A pod that is not confirmed gone keeps BILLING. The budget is WALL CLOCK -- every wait counts, including the
# client's own 429 retries inside each call (the first version counted only its own sleeps, so "15 min" was ~88).
# A 429 (the shared quota) is never an answer about a pod: it does not use up a try, it is waited out within the
# budget, honouring Retry-After. The budget must fit the unit's TimeoutStopSec (deploy/hazync-sponsor-bot.service)
# together with everything else terminate_all does, or systemd SIGKILLs the cleanup with pods billing.
TERMINATE_BUDGET_S = 6 * 60
TERMINATE_429_WAIT_S = 30.0
UNCONFIRMED_WARN_S = 3600        # a pod still unconfirmed is reported loudly once per this many seconds
_ACCEPT_UNACKED_ABSENCE = False   # test_runpod_v2.py --control only


def _wait_hint(e):
    """Seconds a failed call asks us to wait: Retry-After on a 429, else 0."""
    if getattr(e, "status", None) != RATE_LIMITED:
        return 0.0
    ra = getattr(e, "retry_after", None)
    return float(ra) if ra else TERMINATE_429_WAIT_S


def terminate_many(api, pod_ids, sleep=time.sleep, tries=6, wait_s=5.0, budget_s=None, clock=time.monotonic):
    """Send EVERY DELETE first, then confirm by listing, until no id is listed (a TERMINATED pod counts as gone),
    `tries` answered rounds are spent, or `budget_s` of wall clock is. Returns (confirmed ids, unconfirmed ids).
    One pod's slow confirmation never holds up the DELETE of the next, so N pods cost one wait, not N."""
    budget_s = TERMINATE_BUDGET_S if budget_s is None else budget_s
    end = clock() + budget_s
    pending = list(dict.fromkeys(str(i) for i in pod_ids))
    done, used, acked = [], 0, set()
    while pending:
        hint = 0.0
        for pid in pending:
            if used and clock() >= end:
                break                  # past the budget: no new call can start (each one can take minutes)
            try:
                api.terminate(pid)     # returns on 204, and on 404 (already gone): an ANSWERED delete
                acked.add(pid)
            except Exception as e:
                hint = max(hint, _wait_hint(e))
        try:
            rows = api.pods()
            listed = {str(p["id"]) for p in rows if (p.get("status") or "") != "TERMINATED"}
            # ⛔ ABSENCE IS ONLY BELIEVED AFTER AN ANSWERED DELETE. A listing can lag; a pod whose DELETE errored and
            # that one listing happens to omit is NOT gone -- the next round deletes it again.
            gone = [i for i in pending if i not in listed and (i in acked or _ACCEPT_UNACKED_ABSENCE)]
            done += gone
            pending = [i for i in pending if i not in gone]
        except Exception as e:
            hint = max(hint, _wait_hint(e))
            if not hint:
                used += 1              # an unreadable listing is an answered round, not a quota wait
        else:
            if not hint:
                used += 1
        if not pending or used >= tries:
            break
        left = end - clock()
        if left <= 0:
            break
        sleep(min(max(wait_s, hint), left))
    return done, pending


def release_until_clean(api, ids, match=None, skip=None, sleep=time.sleep, clock=time.monotonic, budget_s=None,
                        wait_s=5.0, gap_s=5.0, on_done=None):
    """THE one way a run releases its pods. DELETE every known id at once (before any listing), then LIST: every
    listed pod whose name `match`es (the run's prefix) -- a lost create, however late it appears -- joins, and is
    released too; repeat until TWO listings `gap_s` apart show nothing of ours. All of it inside ONE wall-clock
    budget. `skip(id)` keeps a pod out (kept, protected). `on_done(ids)` is called as soon as ids are confirmed gone
    (so a caller can stop their spend clock without waiting for the second listing).
    Returns (confirmed ids, still-listed ids, clean): clean is False when two clean listings were never seen."""
    budget_s = TERMINATE_BUDGET_S if budget_s is None else budget_s
    end = clock() + budget_s
    skip = skip or (lambda i: False)
    want = [str(i) for i in dict.fromkeys(ids) if not skip(str(i))]
    done, left, clean, tried_ids = [], [], 0, set()
    while True:
        todo = [i for i in want if i not in done]
        tried_ids |= set(todo)
        if todo:
            d_, left = terminate_many(api, todo, sleep, wait_s=wait_s, budget_s=max(0.0, end - clock()), clock=clock)
            done += d_
            if on_done and d_:
                on_done(d_)
        if clock() >= end:
            break
        try:
            listed = {str(x["id"]): x for x in api.pods() if (x.get("status") or "") != "TERMINATED"}
        except Exception:
            listed = None
        if listed is not None:
            ours = [i for i, x in listed.items() if not skip(i) and (i in want or (match and match(x.get("name") or "")))]
            done = [i for i in done if i not in ours]              # still listed: not gone after all
            new = [i for i in ours if i not in want]
            want += new
            left = ours
            if not ours:
                clean += 1
                if clean >= 2:
                    return done, [], True
            else:
                clean = 0
        else:
            clean = 0
        if clock() + gap_s >= end:
            break
        sleep(gap_s)
    tried = set(done) | set(tried_ids)
    extra = [i for i in left if i not in tried]
    if extra:                       # strays NEVER yet DELETEd (found on the last listing) get one pass: one DELETE each
        d_, _ = terminate_many(api, extra, sleep, tries=1, wait_s=0, budget_s=0, clock=clock)
        done += d_
        left = [i for i in left if i not in d_]
        if on_done and d_:
            on_done(d_)
    return done, left, False


def terminate_confirmed(api, pod_id, sleep=time.sleep, tries=6, wait_s=5.0, budget_s=None, clock=time.monotonic):
    """terminate until RunPod no longer lists the pod. False if it still does when the tries or the budget end."""
    _, left = terminate_many(api, [pod_id], sleep, tries, wait_s, budget_s, clock)
    return not left



def stop_all(api, prefix=POD_PREFIX, sleep=time.sleep, wait_s=5.0):
    """Terminate every pod whose name starts with `prefix`. Returns (terminated ids, unconfirmed ids)."""
    ids = [p["id"] for p in api.pods() if p["name"].startswith(prefix)]
    return terminate_many(api, ids, sleep, wait_s=wait_s) if ids else ([], [])


# ---------- a pod over SSH ----------

BOOT_SH = r"""#!/bin/bash
# Written by sponsor_bot.py: the same steps as hazync-board-fleet/fleet.sh.
W=/workspace; mkdir -p $W /root/.hazync; cd $W || exit 1
nvidia-smi --query-gpu=name --format=csv,noheader | grep -q GeForce && for d in /usr/local/cuda*/compat; do [ -d "$d" ] && mv "$d" "${d}.disabled"; done
ldconfig 2>/dev/null
python3 -c "import cryptography" 2>/dev/null || pip install -q cryptography >/dev/null 2>&1
# Review R3-6 #1 (28.11.2026): every file is checked against want.txt (the lines of the release manifest whose
# signature sponsor_bot verified locally) BEFORE anything downloaded is executed. A file that does not match is
# fetched again (up to 3 times); still wrong, the boot stops here, non-zero, and nothing downloaded has run.
fetch_verified() {
  local f=$1 w _
  w=$(awk -v f="$f" '{n=$2; sub(/^\*/, "", n)} n == f {print $1; exit}' want.txt)
  [ ${#w} = 64 ] || { echo "SHA_BAD $f is not in want.txt"; exit 3; }
  for _ in 1 2 3; do
    [ -s "$f" ] && [ "$(sha256sum "$f" | cut -c1-64)" = "$w" ] && return 0
    rm -f "$f" "$f.tmp"
    curl -fsSL -o "$f.tmp" "https://github.com/hazync/hazync/releases/download/@REL@/$f" && mv "$f.tmp" "$f"
  done
  [ -s "$f" ] && [ "$(sha256sum "$f" | cut -c1-64)" = "$w" ] && return 0
  echo "SHA_BAD $f"; exit 3
}
for f in @FILES@; do fetch_verified "$f"; done
echo SHA_OK
chmod +x hazync-worker hazync-run-workers.sh hazync-host-x86_64-linux-gnu-cuda
ln -sf hazync-host-x86_64-linux-gnu-cuda hazync-host-cuda
# #261: a card can pass boot with no usable CUDA device. A real, tiny GPU prove must succeed first.
@SMOKE@
echo "MID=$(./hazync-host-cuda method-id 2>&1 | grep -oE '[0-9a-f]{64}' | head -1)"
"""


# The engine pod (ENGINE). The release's hzengine links the CUDA 12.9 runtime STATICALLY (reproduce/hzengine-release.sh;
# engine/BOARD_ENGINE.md): it NEEDS only the driver's libcuda.so.1 plus libstdc++/libgcc_s/libc, and the real-pod boot of
# 02.12.2026 (engine/results/pod_boot_real, NVIDIA A40) showed exactly that in `ldd`, no libcudart. So the boot installs no
# CUDA runtime (it used to apt-get cuda-cudart-12-9, which hzengine never loaded) and engine.env adds no runtime
# directory to LD_LIBRARY_PATH.
# What the pod must supply is checked instead: `ldd` on hzengine resolves every library and finds the driver's
# libcuda.so.1, else CUDART_BAD and the boot stops before the smoke. CUDART_OK is printed by that check. The driver a
# static 12.9 runtime needs is the one a shared 12.9 runtime needs too (any 12.x driver, CUDA minor-version
# compatibility), so dropping the install loses no card or driver; the smoke below proves the card before anything is
# claimed. engine.env is what every later command on the pod sources (the smoke, the worker runs).
BOOT_SH_ENGINE = r"""#!/bin/bash
# Written by sponsor_bot.py (ENGINE): the release's CPU host + hzengine (CUDA) + the core image's key files.
W=/workspace; mkdir -p $W /root/.hazync; cd $W || exit 1
nvidia-smi --query-gpu=name --format=csv,noheader | grep -q GeForce && for d in /usr/local/cuda*/compat; do [ -d "$d" ] && mv "$d" "${d}.disabled"; done
ldconfig 2>/dev/null
python3 -c "import cryptography" 2>/dev/null || pip install -q cryptography >/dev/null 2>&1
# Review R3-6 #1 (28.11.2026): every file is checked against want.txt (the lines of the release manifest whose
# signature sponsor_bot verified locally) BEFORE anything downloaded is executed. A file that does not match is
# fetched again (up to 3 times); still wrong, the boot stops here, non-zero, and nothing downloaded has run.
fetch_verified() {
  local f=$1 w _
  w=$(awk -v f="$f" '{n=$2; sub(/^\*/, "", n)} n == f {print $1; exit}' want.txt)
  [ ${#w} = 64 ] || { echo "SHA_BAD $f is not in want.txt"; exit 3; }
  for _ in 1 2 3; do
    [ -s "$f" ] && [ "$(sha256sum "$f" | cut -c1-64)" = "$w" ] && return 0
    rm -f "$f" "$f.tmp"
    curl -fsSL -o "$f.tmp" "https://github.com/hazync/hazync/releases/download/@REL@/$f" && mv "$f.tmp" "$f"
  done
  [ -s "$f" ] && [ "$(sha256sum "$f" | cut -c1-64)" = "$w" ] && return 0
  echo "SHA_BAD $f"; exit 3
}
for f in @FILES@; do fetch_verified "$f"; done
echo SHA_OK
chmod +x hazync-worker hazync-run-workers.sh hazync-host-x86_64-linux-gnu hazync-engine-x86_64-linux-gnu-cuda
# the key file must be the one the controller pinned (review R3-6 #4: verify-any checks proofs under it)
rm -rf keys-core && mkdir keys-core && tar -xzf hazync-keys-core.tar.gz -C keys-core || { echo "KEYS_BAD the key tarball does not unpack"; exit 4; }
[ "$(sha256sum keys-core/vk.bin 2>/dev/null | cut -c1-64)" = "@VK_PIN@" ] || { echo "KEYS_BAD keys-core/vk.bin is not the pinned key"; exit 4; }
echo KEYS_OK
# hzengine carries its CUDA runtime (static): the pod supplies the driver. Every library it names must resolve, the
# driver's libcuda.so.1 among them (a GPU-less image or a missing driver mount fails here, not in the smoke).
L=$(ldd ./hazync-engine-x86_64-linux-gnu-cuda 2>&1) || { echo "CUDART_BAD ldd cannot read hzengine: $(head -1 <<<"$L" | cut -c1-120)"; exit 5; }
M=$(grep 'not found' <<<"$L" | head -1)
[ -z "$M" ] || { echo "CUDART_BAD hzengine: $(echo $M | cut -c1-120)"; exit 5; }
grep -q 'libcuda\.so\.1 => /' <<<"$L" || { echo "CUDART_BAD hzengine does not resolve the driver's libcuda.so.1"; exit 5; }
echo CUDART_OK
# HAZYNC_ENGINE_VK / _PIN: every verify-any on this pod (the smoke, tip_engine's per-block check) checks proofs under the
# pinned key (engine_backend.rs board_key); never an unpinned key directory (review R3-6 #4)
printf 'export HAZYNC_ENGINE=%s HAZYNC_ENGINE_KEYS=%s\nexport HAZYNC_ENGINE_VK=%s HAZYNC_ENGINE_VK_PIN=%s\n' "$W/hazync-engine-x86_64-linux-gnu-cuda" "$W/keys-core" "$W/keys-core/vk.bin" "@VK_PIN@" > engine.env
. ./engine.env
ln -sf hazync-host-x86_64-linux-gnu hazync-host
@SMOKE@
echo "MID=$(./hazync-host method-id 2>&1 | grep -oE '[0-9a-f]{64}' | head -1)"
"""

# The GPU smoke, per board. The original host proves block 170 from fixtures compiled into it (`prove-block`);
# a libzync host has no fixtures and no `prove-block`, so the bot ships block 1's leaf bundle (leaf_1.bin, kept
# by the board's pruner for exactly this) and the pod proves it as a worker would, then verifies the receipt
# against genesis. Only a RANGE-OK for block 1 is a pass: a receipt that does not verify is a card that does not prove.
SMOKE_CORE = ('timeout 300 ./hazync-host-cuda prove-block > gpu_smoke.log 2>&1 && grep -q VERIFIED gpu_smoke.log '
              '&& echo GPU_OK || echo "GPU_BAD $(tail -1 gpu_smoke.log | cut -c1-120)"')
SMOKE_LIBZYNC = ('mkdir -p smoke && cp leaf_1.bin smoke/ && (cd smoke && export HAZYNC_BRIDGE_OUT=$W/smoke '
                 '&& timeout 600 ../hazync-host-cuda prove-range-bridge 1 > ../gpu_smoke.log 2>&1 '
                 '&& ../hazync-host-cuda verify-any range_1.bin 1 >> ../gpu_smoke.log 2>&1) '
                 '&& grep -q "^RANGE-OK lo=1 hi=1 " gpu_smoke.log && echo GPU_OK '
                 '|| echo "GPU_BAD $(tail -1 gpu_smoke.log | cut -c1-120)"')


def release_files(engine=None):
    """The release assets a pod downloads (each must be in the signed manifest)."""
    if ENGINE if engine is None else engine:
        return ("hazync-worker", "hazync-run-workers.sh", "hazync-host-x86_64-linux-gnu",
                "hazync-engine-x86_64-linux-gnu-cuda", "hazync-keys-core.tar.gz")
    return ("hazync-worker", "hazync-run-workers.sh", "hazync-host-x86_64-linux-gnu-cuda")


def pod_host(engine=None):
    """The host binary on the pod, as the worker runs it."""
    return "/workspace/hazync-host" if (ENGINE if engine is None else engine) else "/workspace/hazync-host-cuda"


def boot_script(tag, libzync=None, engine=None, vk_pin=None):
    """The pod's boot script for release `tag`, with the GPU smoke for this board. An engine boot needs `vk_pin`, the
    SHA-256 of the core key file taken from the locally verified release (SshRunner.engine_key_pin): the pod refuses a
    key file that is not it, and every verify-any there runs under it."""
    lz = LIBZYNC if libzync is None else libzync
    if ENGINE if engine is None else engine:
        if not (isinstance(vk_pin, str) and re.fullmatch(r"[0-9a-f]{64}", vk_pin)):
            raise ValueError("an engine boot needs the core key's pin (64 hex digits) from the verified release")
        # the engine board is a libzync board: the smoke proves block 1's leaf bundle through the CPU host + hzengine
        smoke = SMOKE_LIBZYNC.replace("hazync-host-cuda", "hazync-host")
        return (BOOT_SH_ENGINE.replace("@REL@", tag).replace("@FILES@", " ".join(release_files(True)))
                .replace("@VK_PIN@", vk_pin).replace("@SMOKE@", smoke))
    return (BOOT_SH.replace("@REL@", tag).replace("@FILES@", " ".join(release_files(False)))
            .replace("@SMOKE@", SMOKE_LIBZYNC if lz else SMOKE_CORE))


BOOT_MARKERS = ("SHA_OK", "GPU_OK")
BOOT_MARKERS_ENGINE = ("SHA_OK", "KEYS_OK", "CUDART_OK", "GPU_OK")


def boot_accepted(out, method_id, engine=None):
    """Whether a boot's output passes: every marker and `MID=<the board's id>` as WHOLE LINES (review R3-6 #1: a substring
    test let any text containing the words pass). The guard that matters is the boot's own: nothing unverified runs."""
    lines = {line.strip() for line in (out or "").splitlines()}
    need = BOOT_MARKERS_ENGINE if (ENGINE if engine is None else engine) else BOOT_MARKERS
    return bool(method_id) and all(n in lines for n in need) and f"MID={method_id}" in lines


def boot_files(dir_, libzync=None):
    """What boot() copies to a pod before running boot.sh (a libzync board adds the smoke's leaf bundle)."""
    lz = LIBZYNC if libzync is None else libzync
    return [os.path.join(dir_, f) for f in ("boot.sh", "want.txt") + (("leaf_1.bin",) if lz else ())]


# ⛔⛔ TRANSIENT HTTP IS NOT A REASON TO PAGE A HUMAN, AND IT PAGED ONE. 2026-10-01 15:05:46, the bot
# died three seconds into prepare() on `HTTP Error 500` fetching
# releases/download/v0.22.1/SHA256SUMS.txt -- GitHub's release CDN having a bad spell, nothing to do
# with this project. The same assets fetched fine minutes later (721 bytes, though the first took
# 11.3 s, so the CDN was still unwell). It cost nothing, because prepare() runs before a cent is
# spent, and it still woke somebody up.
#
# ⛔ RETRY 5xx AND TRANSPORT ERRORS, NEVER 4xx. A 404 means the asset is NOT THERE, and this project
# has published an empty release before (hazync#909: release.sh waited 600 s, published nothing and
# called it verified). Retrying a 404 would turn "the release is broken" into "the bot is slow",
# which is the worse of the two failures by far.
#
# ⚠ BOUNDED, and bounded well under the timer. The sponsor-bot timer re-fires on
# OnUnitInactiveSec, so a retry budget must stay small enough that a run cannot overlap the next
# fire: 4 attempts at 2 s, 8 s, 20 s is ~30 s of waiting at worst.
HTTP_TRIES = 4
HTTP_BACKOFF = (2, 8, 20)


SIGNING_GRACE_S = 3600   # release.sh signs within minutes of publishing; an hour is generous, and past it a missing
                         # manifest means a broken release, which must fail loudly


def release_is_being_signed(published_at, now, grace=SIGNING_GRACE_S):
    """True when a release published at `published_at` (GitHub's ISO time) is young enough that a missing signed
    manifest means "still being signed". Unknown or unparseable times are NOT fresh: fail loudly as before."""
    try:
        t = datetime.datetime.fromisoformat(str(published_at).replace("Z", "+00:00")).timestamp()
    except (ValueError, TypeError):
        return False
    return 0 <= now - t < grace


def http_retry(fn, what):
    """Run `fn`, retrying transient HTTP and transport failures. 4xx is NOT transient."""
    last = None
    for attempt in range(HTTP_TRIES):
        try:
            return fn()
        except urllib.error.HTTPError as e:
            # ⛔ 4xx is an answer, not a hiccup. Fail now and say which code.
            if e.code < 500:
                raise
            last = e
        except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.HTTPException) as e:
            # ⛔ NOT bare OSError: a local ENOSPC/EACCES writing the download is our fault, not the network's, and
            # must latch rather than be retried and skipped as transient.
            last = e
        if attempt < HTTP_TRIES - 1:
            wait = HTTP_BACKOFF[min(attempt, len(HTTP_BACKOFF) - 1)]
            print(f"sponsor_bot: {what} failed ({type(last).__name__}: {last}); "
                  f"retry {attempt + 2}/{HTTP_TRIES} in {wait}s", flush=True)
            time.sleep(wait)
    raise TransientError(f"sponsor_bot: {what} failed {HTTP_TRIES} times, last was {last} — "
                     f"nothing was started and nothing was spent")


class SshRunner:
    """Boots a pod against the signed release and runs assigned heights on it with `hazync-worker run <n>`,
    each under its sponsorship's identity."""

    FILES = release_files(False)      # the RISC Zero board's; prepare() takes release_files() (ENGINE-aware)

    # Nothing here reads $HOME or ~/.ssh: on the coordinator box the bot runs as `hazync`, which has no home
    # directory. Keys, known_hosts, the gpg keyring and scratch files all live under SPONSOR_BOT_HOME, and
    # every ssh and scp call names its key, its known_hosts file and no config file.

    def __init__(self, ssh_key, bot_home, meta_url, release=None, workdir=None, gnupghome=None):
        self.key, self.home, self.meta_url, self.release = ssh_key, bot_home, meta_url, release
        self.known_hosts = os.path.join(bot_home, "known_hosts")
        self.gnupghome = gnupghome or os.path.join(bot_home, "gnupg")
        if workdir is None:
            os.makedirs(os.path.join(bot_home, "work"), mode=0o700, exist_ok=True)
            workdir = tempfile.mkdtemp(prefix="run-", dir=os.path.join(bot_home, "work"))
        self.dir = workdir
        self.method_id = None
        self.vk_pin = None                # the engine core key's pin (prepare(), from the verified release)
        self.ssh_pubkey = None

    @classmethod
    def from_env(cls):
        home = os.environ.get("SPONSOR_BOT_HOME")
        if not home or not os.path.isabs(home):
            raise SystemExit("sponsor_bot: set SPONSOR_BOT_HOME to an absolute path (identities, the SSH key, "
                             "known_hosts and the gpg keyring live there)")
        key = os.environ.get("SPONSOR_BOT_SSH_KEY") or os.path.join(home, "ssh", "id_ed25519")
        return cls(key, home, os.environ.get("SPONSOR_BOT_META_URL", "http://127.0.0.1:8899/api/meta"),
                   os.environ.get("SPONSOR_BOT_RELEASE") or None,
                   gnupghome=os.environ.get("SPONSOR_BOT_GNUPGHOME") or None)

    def prepare(self):
        """Everything checked locally before a cent is spent: identity, SSH key, program ID, signed manifest."""
        os.makedirs(os.path.join(self.home, "identities"), mode=0o700, exist_ok=True)
        if not os.path.isfile(self.key) or not os.path.isfile(self.key + ".pub"):
            raise SystemExit(f"sponsor_bot: the SSH key {self.key} or its .pub is missing")
        with open(self.key + ".pub") as f:
            self.ssh_pubkey = f.read().strip()
        def _meta():
            with urllib.request.urlopen(self.meta_url, timeout=30) as r:
                return str(json.load(r).get("method_id") or "")
        mid = http_retry(_meta, f"GET {self.meta_url}")
        if not re.fullmatch(r"[0-9a-f]{64}", mid):
            raise SystemExit(f"sponsor_bot: {self.meta_url} gave no program ID")
        self.method_id = mid
        tag = self.release
        if not tag:
            req = urllib.request.Request("https://api.github.com/repos/hazync/hazync/releases/latest",
                                         headers={"Accept": "application/vnd.github+json"})
            def _latest():
                with urllib.request.urlopen(req, timeout=30) as r:
                    j = json.load(r)
                    return j.get("tag_name", ""), j.get("published_at") or ""
            tag, published_at = http_retry(_latest, "GET the latest release tag")
        else:
            published_at = ""
        # a release tag, or a pre-release (v1.0.0-beta.N / -rc.N, scripts/release.sh): the real-pod boot test refused
        # v1.0.0-beta.1 here (engine/results/pod_boot_real, 02.12.2026), so the bot could not boot a beta's pods
        if not re.fullmatch(r"v\d+\.\d+\.\d+(-(beta|rc)\.\d+)?", tag or ""):
            raise SystemExit(f"sponsor_bot: could not resolve a release tag (got {tag!r})")
        self.release = tag
        base = f"https://github.com/hazync/hazync/releases/download/{tag}/"
        for f in ("SHA256SUMS.txt", "SHA256SUMS.txt.asc"):
            try:
                http_retry(lambda f=f: urllib.request.urlretrieve(base + f, os.path.join(self.dir, f)),
                           f"download {f}")
            except urllib.error.HTTPError as e:
                # ⛔ 11-14: release.sh PUBLISHES a release and SIGNS it minutes later (step 6). A run in that window
                # found v0.25.0 "latest" with no SHA256SUMS.txt yet, died on the 404 and latched itself off.
                # A FRESH release without its manifest is being signed: skip this run, start nothing, no latch.
                # An OLD one without it is broken and still fails loudly (a 404 stays an answer, not a hiccup).
                if e.code == 404 and release_is_being_signed(published_at, time.time()):
                    print(f"sponsor_bot: {tag} was published {published_at} and has no {f} yet: it is still being "
                          f"signed. Nothing was started; the next run checks again.", flush=True)
                    raise SystemExit(0)
                raise
        if not self.verify_manifest():
            raise SystemExit("sponsor_bot: the release manifest's signature is not good; nothing was started")
        if ENGINE and not LIBZYNC:
            raise SystemExit("sponsor_bot: HAZYNC_SPONSOR_ENGINE=1 needs HAZYNC_LIBZYNC=1 (the engine board serves leaf "
                             "bundles); nothing was started")
        files = release_files()
        with open(os.path.join(self.dir, "SHA256SUMS.txt")) as f:
            want = [line for line in f if line.split() and line.split()[-1] in files]
        if len(want) != len(files):
            raise SystemExit(f"sponsor_bot: the {tag} manifest does not list all of {', '.join(files)}")
        with open(os.path.join(self.dir, "want.txt"), "w") as f:
            f.write("".join(want))
        if LIBZYNC:
            # the libzync GPU smoke proves block 1 from its leaf bundle: refuse before a cent is spent if it is missing
            src = os.path.join(BRIDGE_DIR, "leaf_1.bin") if BRIDGE_DIR else ""
            if not (src and os.path.isfile(src)):
                raise SystemExit(f"sponsor_bot: no leaf_1.bin in HAZYNC_BRIDGE_OUT ({BRIDGE_DIR or 'unset'}) for the "
                                 "pods' GPU smoke; nothing was started")
            shutil.copyfile(src, os.path.join(self.dir, "leaf_1.bin"))
        self.vk_pin = self.engine_key_pin(tag) if ENGINE else None
        with open(os.path.join(self.dir, "boot.sh"), "w") as f:
            f.write(boot_script(tag, vk_pin=self.vk_pin))
        return self

    def manifest_sha(self, name):
        """The SHA-256 the locally VERIFIED manifest gives `name` (call after verify_manifest()), or None."""
        with open(os.path.join(self.dir, "SHA256SUMS.txt")) as f:
            for line in f:
                parts = line.split()
                if len(parts) == 2 and parts[1].lstrip("*") == name and re.fullmatch(r"[0-9a-f]{64}", parts[0]):
                    return parts[0]
        return None

    def engine_key_pin(self, tag, name="hazync-keys-core.tar.gz"):
        """The core key file's pin, from the release itself (review R3-6 #4): the key tarball is downloaded HERE, checked
        against the locally verified manifest, and its vk.bin (one regular member, by that exact name) hashed. An
        operator pin (SPONSOR_BOT_ENGINE_VK_PIN) must agree. Pods then refuse any other key file and verify under it."""
        import tarfile
        want = self.manifest_sha(name)
        if not want:
            raise SystemExit(f"sponsor_bot: the {tag} manifest does not list {name}; nothing was started")
        path = os.path.join(self.dir, name)
        url = f"https://github.com/hazync/hazync/releases/download/{tag}/{name}"
        http_retry(lambda: urllib.request.urlretrieve(url, path), f"download {name}")
        with open(path, "rb") as f:
            if hashlib.sha256(f.read()).hexdigest() != want:
                raise SystemExit(f"sponsor_bot: {name} does not match the signed manifest; nothing was started")
        with tarfile.open(path, "r:gz") as tf:
            vk = [m for m in tf.getmembers() if m.name == "vk.bin"]
            if len(vk) != 1 or not vk[0].isreg():
                raise SystemExit(f"sponsor_bot: {name} has no single regular vk.bin; nothing was started")
            pin = hashlib.sha256(tf.extractfile(vk[0]).read()).hexdigest()
        op = (os.environ.get("SPONSOR_BOT_ENGINE_VK_PIN") or "").strip().lower()
        if op and op != pin:
            raise SystemExit(f"sponsor_bot: the release's core key is {pin[:16]}..., SPONSOR_BOT_ENGINE_VK_PIN says "
                             f"{op[:16]}...; nothing was started")
        return pin

    def verify_manifest(self):
        """gpg --verify with the keyring in SPONSOR_BOT_HOME (GNUPGHOME), not the user's."""
        env = dict(os.environ, GNUPGHOME=self.gnupghome)
        v = subprocess.run(["gpg", "--batch", "--verify", "SHA256SUMS.txt.asc", "SHA256SUMS.txt"], cwd=self.dir,
                           capture_output=True, text=True, env=env)
        return "Good signature" in (v.stdout + v.stderr)

    def _opts(self):
        # Fresh pods reuse IPs and ports with new host keys, so host keys are not checked; they are still
        # recorded in SPONSOR_BOT_HOME rather than a home directory that does not exist.
        return ["-F", "/dev/null", "-i", self.key, "-o", "IdentitiesOnly=yes",
                "-o", f"UserKnownHostsFile={self.known_hosts}", "-o", "GlobalKnownHostsFile=/dev/null",
                "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=15", "-o", "BatchMode=yes"]

    # A timed-out ssh or scp is a FAILED STEP for that pod, never an exception: on the first trial an uncaught
    # TimeoutExpired from starting work stopped the whole bot.
    @staticmethod
    def _run(argv, timeout):
        try:
            return subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return subprocess.CompletedProcess(argv, 124, "", f"timed out after {timeout}s")

    def _ssh(self, pod, cmd, timeout=60):
        ip, port = pod.ssh
        return self._run(["ssh", "-n", *self._opts(), "-p", str(port), f"root@{ip}", cmd], timeout)

    def _scp(self, pod, paths, dest):
        ip, port = pod.ssh
        return self._run(["scp", "-q", *self._opts(), "-P", str(port), *paths, f"root@{ip}:{dest}"], 120)

    def boot(self, pod):
        detail = "not attempted"
        for _ in range(3):
            try:
                ok = (self._ssh(pod, "mkdir -p /workspace /root/.hazync-ids && chmod 700 /root/.hazync-ids").returncode == 0
                      and self._scp(pod, boot_files(self.dir), "/workspace/").returncode == 0)
                if not ok:
                    detail = "ssh or scp failed"
                else:
                    out = self._ssh(pod, "bash /workspace/boot.sh", 1200 if LIBZYNC else 900).stdout
                    if boot_accepted(out, self.method_id):
                        return True, " ".join(BOOT_MARKERS_ENGINE if ENGINE else BOOT_MARKERS) + " MID ok"
                    detail = " ".join(out.split())[-200:] or "boot printed nothing"
            except subprocess.TimeoutExpired:
                detail = "boot timed out"
            time.sleep(10)
        return False, detail

    def start(self, pod, work):
        """work: [{"height", "home", "pubkey", "handle", "tag"}]. Every identity the blocks need is copied to
        /root/.hazync-ids/<tag>/ and each block runs with HAZYNC_HOME pointing at its own. Bundles and
        witnesses are shared, not kept per identity."""
        copied = getattr(pod, "identities", None)
        if copied is None:
            copied = pod.identities = set()
        for w in {w["tag"]: w for w in work}.values():
            if w["tag"] in copied:
                continue
            dest = f"/root/.hazync-ids/{w['tag']}"
            if (self._ssh(pod, f"mkdir -p {dest} && chmod 700 {dest}").returncode != 0
                    or self._scp(pod, [os.path.join(w["home"], "key.hex"), os.path.join(w["home"], "handle")],
                                 dest + "/").returncode != 0
                    or self._ssh(pod, f"chmod 600 {dest}/key.hex").returncode != 0):
                raise StartFailed(f"could not copy identity {w['tag']} to {pod.name}")
            copied.add(w["tag"])
        lines = ["#!/bin/bash", "cd /workspace"] + ([". /workspace/engine.env"] if ENGINE else [])
        for w in work:
            lines.append(f"HAZYNC_HOME=/root/.hazync-ids/{w['tag']} BUNDLE_DIR=/workspace/bundles "
                         f"WITNESS_DIR=/workspace/witnesses HAZYNC_HOST={pod_host()} "
                         f"./hazync-worker run {int(w['height'])}; echo \"DONE {int(w['height'])} rc=$?\"")
        lines.append("echo ALLDONE")
        script = os.path.join(self.dir, f"run-{pod.id}.sh")
        with open(script, "w") as f:
            f.write("\n".join(lines) + "\n")
        if self._scp(pod, [script], "/workspace/sponsor-run.sh").returncode != 0:
            raise StartFailed(f"could not copy the work list to {pod.name}")
        r = self._ssh(pod, launch_command())
        if r.returncode != 0:
            raise StartFailed(f"could not start work on {pod.name}: {r.stderr.strip()[:200]}")

    def status(self, pod):
        try:
            r = self._ssh(pod, "tail -n 1 /workspace/sponsor-run.log 2>/dev/null", 30)
        except subprocess.TimeoutExpired:
            return "unreachable"
        if r.returncode != 0:
            return "unreachable"
        return "finished" if r.stdout.strip() == "ALLDONE" else "running"


def launch_command(workdir="/workspace"):
    """Start the work list detached, so the ssh that starts it returns at once.

    Only `setsid -f` goes to the background, with stdin, stdout and stderr all redirected. The first trial used
    `cd ... && : > log && setsid nohup bash run.sh >> log 2>&1 < /dev/null & disown`: `&` backgrounds the whole
    `&&` list in a subshell whose own stdout and stderr are still the ssh channel, so ssh waited for the proving
    run to end and the call timed out (reproduced with pipes: the old command held them open, this returns)."""
    return (f"cd {workdir} && : > sponsor-run.log && setsid -f bash {workdir}/sponsor-run.sh"
            f" >> {workdir}/sponsor-run.log 2>&1 < /dev/null; exit 0")


# ---------- the bot ----------

class BotRefused(RuntimeError):
    pass


class StartFailed(RuntimeError):
    """Work could not be started on ONE pod (an ssh or scp step failed or timed out). The bot terminates that
    pod and puts its blocks back in the queue; it is not a reason to stop the run."""


class Pod:
    def __init__(self, info, created):
        self.id, self.name = info["id"], info["name"]
        self.gpu_type = info.get("gpu_type") or ""
        self.cost_per_hr = float(info.get("cost_per_hr") or 0)
        self.created, self.terminated = created, None
        self.state = "waiting_ssh"           # waiting_ssh | booting | idle | working | terminated
        self.ssh = None
        self.boot_result = None
        self.assigned = []                   # [{"sid", "height", "row"}] not yet proven
        self.segment_start = self.last_progress = self.finished_since = None
        self.unconfirmed_since = None         # when RunPod first would not confirm its termination

    @property
    def live(self):
        return self.terminated is None

    def rate(self, ceiling):
        return self.cost_per_hr if self.cost_per_hr > 0 else ceiling     # an unknown price counts as the ceiling

    def spend(self, now, ceiling):
        end = self.terminated if self.terminated is not None else now
        return self.rate(ceiling) * max(0.0, end - self.created) / 3600.0


class Bot:
    def __init__(self, db_path, api, runner, *, max_pods, max_usd, max_usd_per_hour, pod_price_ceiling=1.0,
                 stall_s=45 * 60, ssh_timeout_s=15 * 60, boot_timeout_s=30 * 60, fail_grace_s=300,
                 blocks_per_pod=25, sleep_s=30, budget_lead_s=180, capacity_backoff_s=300, confirm_wait_s=5.0,
                 trial=None, identity_home=None, coord=None, clock=time.time, sleep=time.sleep, log=None):
        for flag, v in (("--max-pods", max_pods), ("--max-usd", max_usd), ("--max-usd-per-hour", max_usd_per_hour)):
            if v is None or v <= 0:
                raise BotRefused(f"live mode needs a positive {flag}")
        if pod_price_ceiling <= 0 or pod_price_ceiling > max_usd_per_hour:
            raise BotRefused("--pod-price-ceiling must be positive and no more than --max-usd-per-hour")
        self.db_path, self.api, self.runner, self.coord = db_path, api, runner, coord
        self.max_pods, self.max_usd, self.max_usd_per_hour = int(max_pods), float(max_usd), float(max_usd_per_hour)
        self.ceiling = float(pod_price_ceiling)
        self.stall_s, self.ssh_timeout_s, self.boot_timeout_s = stall_s, ssh_timeout_s, boot_timeout_s
        self.fail_grace_s, self.blocks_per_pod, self.sleep_s = fail_grace_s, max(1, int(blocks_per_pod)), sleep_s
        self.budget_lead_s, self.capacity_backoff_s, self.confirm_wait_s = budget_lead_s, capacity_backoff_s, confirm_wait_s
        self.trial = list(trial) if trial is not None else None
        self.identity_home = identity_home
        self._identities = {}
        self.clock, self.sleep = clock, sleep
        self.log = log or (lambda m: print(f"[{time.strftime('%H:%M:%S', time.gmtime())}Z] {m}", flush=True))
        self.pods = []
        self.stop_reason = None
        self.unconfirmed = []
        self.prefix = f"{POD_PREFIX}{int(time.time())}-"   # wall time, not self.clock: unique per run
        self._n = 0
        self._capacity_at = 0.0
        self._refusals = 0
        self._coord_errors = 0
        self._regen_proc = None            # the one in-flight replay, or None
        self._regen_height = None
        # ⛔ Its OWN counter, not self._n. _n is the pod sequence number and only moves when a pod is
        # deployed — and while the queue is waiting for a bridge, nothing is being rented. Keyed on _n the
        # "waiting" line would print every tick or, far worse, never, leaving the queue silently stalled
        # with nothing on the record to say why.
        self._regen_waits = 0
        self.state_home = None             # SPONSOR_BOT_HOME in main(): the capacity streak, the run lock
        self._capacity_mem = {}            # the streak when there is no state_home (tests)
        self._leftovers_done = False       # release_leftovers() ran (main() runs it first)

    # --- money ---
    def _live(self):
        return [p for p in self.pods if p.live]

    def hourly(self):
        return sum(p.rate(self.ceiling) for p in self._live())

    def spend(self, now=None):
        now = self.clock() if now is None else now
        return sum(p.spend(now, self.ceiling) for p in self.pods)

    def _over_budget(self, now):
        return self.spend(now) + self.hourly() * self.budget_lead_s / 3600.0 >= self.max_usd

    # --- the loop ---
    def release_leftovers(self):
        """⛔ FIRST, before any other check: release what an earlier run left billing (_sweep_leftovers). It needs only
        RunPod and the bot's own database, so a coordinator or GitHub that is down cannot keep it from running."""
        c = connect(self.db_path)
        ensure_tables(c)
        try:
            self._sweep_leftovers(c)
        except RunPodError as e:
            raise TransientError(f"sponsor_bot: could not check for an earlier run's pods before renting: {e}")
        finally:
            c.close()
        self._leftovers_done = True

    def run(self):
        if not self._leftovers_done:
            self.release_leftovers()
        if not self.identity_home:
            raise BotRefused("no identity home (SPONSOR_BOT_HOME): the bot keeps one key per sponsorship there")
        if self.coord is None:
            raise BotRefused("no coordinator API client: the bot reads and changes the board only through /api/bot/")
        # Before a cent is spent: the coordinator must have the bot API and accept this bot's key. A coordinator
        # without it would not keep held blocks for the bot or register its keys.
        try:
            self.coord.queue()
        except CoordError as e:
            if e.transient:
                raise TransientError(f"sponsor_bot: the coordinator's sponsor bot API did not answer before anything "
                                     f"was rented: {e}")
            raise BotRefused(f"the coordinator's sponsor bot API is not usable: {e}")
        c = connect(self.db_path)
        ensure_tables(c)
        try:
            fixed = reconcile_work(c, self.coord)
            if fixed:
                self.log(f"corrected {fixed} work row(s) whose block was proven before its pod was stopped")
            if self.trial is None:
                have = {h for _, h in pending_work(self.coord)}
                unbundled = [h for _, h in pending_work(self.coord, need_bundle=False) if h not in have]
                if unbundled:
                    # ⛔ "wait for the bridge" is a wait FOR EVER in the 418,269-967,499 gap: the live
                    # bridge runs HAZYNC_BRIDGE_EMIT_FROM=967500, so it walks those heights writing no
                    # bundle and will never come back for them. Say whether they can be made from an
                    # archived checkpoint instead, and what that costs.
                    self.log(regen_note(unbundled) or
                             f"{len(unbundled)} held block(s) have no bundle yet and wait for the bridge:"
                             " no pod is rented for them")
                    # ...and then QUEUE them. These are held sponsorships, so they are paid for; the drain
                    # below runs one replay at a time and refuses while any bridge is walking.
                    byh = {h: sid for sid, h in pending_work(self.coord, need_bundle=False)}
                    added = regen_enqueue(c, [(byh.get(h), h) for h in unbundled], now=self.clock())
                    if added:
                        self.log(f"queued {added} height(s) for regeneration, one replay at a time")
                reaped = regen_reap(c, self.clock())
                if reaped:
                    self.log(f"{len(reaped)} replay(s) were in flight when a previous bot stopped, "
                             f"marked failed so the queue is not blocked for ever: {reaped[:10]}")
            if self.trial is not None:
                bad = trial_refusals(self.coord, self.trial)
                if bad:
                    more = f" (and {len(bad) - 10} more)" if len(bad) > 10 else ""
                    raise BotRefused("; ".join(bad[:10]) + more)
        except CoordError as e:
            c.close()
            if e.transient:
                raise TransientError(f"sponsor_bot: the coordinator's sponsor bot API did not answer before "
                                     f"anything was rented: {e}")
            raise BotRefused(f"the coordinator's sponsor bot API failed before anything was rented: {e}")
        except BotRefused:
            c.close()
            raise
        failed = True
        try:
            while True:
                now = self.clock()
                # The coordinator going away for a moment (a restart) is not a reason to throw away every pod; one
                # that stays away is. Money is checked every look regardless, from the bot's own figures.
                # RunPod first: these need no coordinator, so a coordinator outage cannot stop pods being released.
                self._retry_unconfirmed(c)
                self._sweep_strays(c)
                try:
                    if self.trial is None:
                        for sid in reconcile(self.coord):
                            self.log(f"sponsorship #{sid} is proven")
                    self._observe(c, now)
                    coord_ok = True
                except CoordError as e:
                    coord_ok = False
                    self._coord_error(e)
                if self.stop_reason:            # anything this look decided (coordinator, a drought, ...) ends it now
                    break
                if self._over_budget(now):
                    self.stop_reason = "budget"
                    self.log(f"spend ${self.spend(now):.2f} has reached the ${self.max_usd:.2f} cap: stopping")
                    break
                if coord_ok:
                    try:
                        self._regen(c, now)
                        if self.stop_reason:
                            break
                        self._assign(c, now)
                        if self.stop_reason:
                            break
                        self._launch(c, now)
                        if self.stop_reason:
                            break
                        # ⛔ AN IN-FLIGHT REPLAY HOLDS THE LOOP OPEN. Without the last clause the bot sees no
                        # live pod and nothing provable (the block has no bundle yet — that is the whole
                        # point) and declares itself done, exiting and orphaning a ~2 h walk it started and
                        # paid for. The bundle would land with nobody left to prove it.
                        # A pod whose termination is unconfirmed does not hold the run open: terminate_all tries
                        # again with its whole budget, and the next run's start sweeps it before renting.
                        if (not [p for p in self._live() if p.state != "unconfirmed"]
                                and not pending_work(self.coord, (), self.trial)
                                and self._regen_proc is None and regen_inflight(c) is None):
                            # The last blocks can land after this pass's reconcile, just before their pod is stopped.
                            if self.trial is None:
                                for sid in reconcile(self.coord):
                                    self.log(f"sponsorship #{sid} is proven")
                            self.stop_reason = self.stop_reason or "done"
                            break
                        self._coord_errors = 0
                    except CoordError as e:
                        self._coord_error(e)
                        if self.stop_reason == "coordinator":
                            break
                self.sleep(self.sleep_s)
            failed = False
        finally:
            if not (failed and _CONTROL_SKIP_CLEANUP_ON_ERROR):
                saved = self._ignore_signals()
                try:
                    self.terminate_all(c, "the bot stopped on an error or a signal" if failed
                                       else f"the bot finished ({self.stop_reason})")
                finally:
                    self._restore_signals(saved)
            c.close()
        return self.stop_reason

    def _sweep_leftovers(self, c):
        """⛔ BEFORE RENTING: release what an earlier run left billing. Every pod this bot rents has a sponsor_pods row
        the moment it exists; a row with no terminated_at is a pod an earlier run never confirmed gone (its cleanup
        was SIGKILLed, or RunPod would not confirm). Those still listed are terminated now; a lost create answer is
        caught by the name prefix of earlier runs. Only one bot runs at a time (main() holds the run lock), so
        nothing here can belong to a live run. A pod that will not go refuses the run: renting more on top of pods
        we cannot stop is how a cap is spent twice. ⚠ After a LATCH no run starts, so this sweep waits for a human to
        clear the latch -- who should check RunPod for hz-sponsor-* pods first (`sponsor_bot.py stop-all`)."""
        rows = {r[0]: r[1] for r in c.execute("SELECT pod_id, name FROM sponsor_pods WHERE terminated_at IS NULL")}
        listed = {p["id"]: p for p in self.api.pods() if (p.get("status") or "") != "TERMINATED"}
        ids = [i for i in rows if i in listed]
        ids += [i for i, p in listed.items() if p["name"].startswith(POD_PREFIX) and not
                p["name"].startswith(self.prefix) and i not in ids]
        now = self.clock()
        gone_rows = []
        for i in [i for i in rows if i not in listed]:
            # ⛔ Not listed is not proof: the row closes only after a DELETE RunPod answered (204, or 404 = gone).
            try:
                self.api.terminate(i)
                gone_rows.append(i)
            except RunPodError as e:
                self.log(f"could not confirm {i} gone ({e}); its row stays open for the next start")
        for i in gone_rows:
            c.execute("UPDATE sponsor_pods SET terminated_at=?, note=COALESCE(note,'') || ' (gone at the next start;"
                      " billed until some time before this)' WHERE pod_id=?", (now, i))
        c.commit()
        if not ids:
            return
        self.log(f"an earlier run left {len(ids)} pod(s) on RunPod: {', '.join(ids)} -- terminating before renting")
        done, left = terminate_many(self.api, ids, self.sleep, wait_s=self.confirm_wait_s)
        for i in done:
            c.execute("UPDATE sponsor_pods SET terminated_at=?, note=COALESCE(note,'') || ' (released at the next start)',"
                      " usd_estimate=COALESCE(cost_per_hr, 0) * MAX(0, ? - created_at) / 3600.0 WHERE pod_id=?",
                      (now, now, i))
        c.commit()
        if left:
            self.unconfirmed += [i for i in left if i not in self.unconfirmed]
            raise BotRefused(f"pod(s) from an earlier run will not terminate: {', '.join(left)} -- "
                             f"terminate them by hand in RunPod; nothing was rented")

    def _landed(self, p):
        """A pod of this run that is live, not stuck in an unconfirmed termination, at a KNOWN price within the
        ceiling. A pod at cost 0 (price not known yet) or over the ceiling has not landed."""
        return p.live and p.state != "unconfirmed" and 0 < p.cost_per_hr <= self.ceiling

    def _drought(self, why):
        """A deploy attempt landed nothing (`why`). See CAPACITY_* for the rule. ⛔ While any pod of this run has
        LANDED there is no drought -- a partial grant (one card of four) is the bot working, and stopping "runpod"
        then would kill a pod mid-chunk -- so the streak is cleared instead."""
        if any(self._landed(p) for p in self.pods):
            capacity_clear(self.state_home, self._capacity_mem)
            return
        if capacity_note(self.state_home, self.clock(), None if self.state_home else self._capacity_mem):
            capacity_clear(self.state_home, self._capacity_mem)
            self.stop_reason = "runpod"
            self.log(f"⛔ no pod has landed for {CAPACITY_LATCH_S // 3600} h of deploy attempts (last: {why}): stopping. "
                     f"A drought this long is rare; a request RunPod cannot place looks exactly like this -- check "
                     f"the deploy request. Check RunPod for hz-sponsor-* pods (`sponsor_bot.py stop-all` releases them) before clearing the latch.")

    def _refused(self, why):
        """One refusal toward RUNPOD_REFUSALS_MAX: that many refusals without a pod landing in between stop the run."""
        self._refusals += 1
        if self._refusals >= RUNPOD_REFUSALS_MAX:
            self.stop_reason = "runpod"
            self.log(f"RunPod refused the deploy request {self._refusals} times without a pod landing ({why}): "
                     f"stopping. Check RunPod for hz-sponsor-* pods (`sponsor_bot.py stop-all` releases them) before "
                     f"clearing the latch.")
        else:
            self.log(f"RunPod refused the deploy request ({why}); trying again later")

    def _sweep_strays(self, c):
        """⛔ THE ONE RULE FOR LOST CREATES. Every pod this run creates is named self.prefix + n, so any pod on the
        account with this run's prefix that the bot does not track is one whose create answer was lost -- however
        late it appeared. One listing per look; each such pod is terminated at once. One that will not go is TRACKED
        from then on (state unconfirmed: it counts toward spend and --max-pods, and every look retries it). A listing
        that fails is simply tried again next look; terminate_all sweeps the prefix at the end, and the next run's
        start sweeps every older prefix (it latches if RunPod stays unlistable).
        The same listing gives each tracked pod whose price was not known at deploy its price (M3): one over the
        ceiling is terminated at once, without waiting for SSH."""
        tracked = {p.id: p for p in self.pods}
        try:
            rows = [x for x in self.api.pods() if x["name"].startswith(self.prefix)
                    and (x.get("status") or "") != "TERMINATED"]
        except RunPodError as e:
            self.log(f"could not list pods for this run's strays (next look tries again): {e}")
            return
        # ⛔ A pod we wrote off as terminated but RunPod still lists is BILLING: it is revived as unconfirmed (spend counts
        # again, every look retries it, its row is reopened for the next start).
        for x in rows:
            p = tracked.get(x["id"])
            if p is not None and not p.live:
                self.log(f"⛔ {p.name} was taken for terminated but RunPod still lists it: tracking it again")
                p.terminated, p.state = None, "unconfirmed"
                p.unconfirmed_since = p.unconfirmed_since or self.clock()
                if p.id not in self.unconfirmed:
                    self.unconfirmed.append(p.id)
                if c is not None:
                    c.execute("UPDATE sponsor_pods SET terminated_at=NULL, note=COALESCE(note,'') || ' (still listed: "
                              "revived)' WHERE pod_id=?", (p.id,))
                    c.commit()
        for x in rows:                      # prices learnt from the listing (after the revive above)
            p = tracked.get(x["id"])
            if p is not None and p.live and p.state != "unconfirmed" and p.cost_per_hr <= 0 and x.get("cost_per_hr"):
                self._price_ok(c, p, x)
        strays = [x for x in rows if x["id"] not in tracked]
        if not strays:
            return
        self.log(f"⛔ {len(strays)} pod(s) carry this run's prefix but are not tracked (a create whose answer was "
                 f"lost): terminating {', '.join(x['id'] for x in strays)}")
        _, left = terminate_many(self.api, [x["id"] for x in strays], self.sleep, tries=1, wait_s=0, budget_s=0)
        for x in strays:
            if x["id"] in left:
                p = Pod({"id": x["id"], "name": x["name"], "gpu_type": x.get("gpu_type") or "",
                         "cost_per_hr": x.get("cost_per_hr") or 0}, self.clock())
                p.state = "unconfirmed"
                p.unconfirmed_since = self.clock()
                self.pods.append(p)
                if x["id"] not in self.unconfirmed:
                    self.unconfirmed.append(x["id"])
                if c is not None:
                    c.execute("INSERT OR REPLACE INTO sponsor_pods(pod_id, name, gpu_type, cost_per_hr, created_at, note)"
                              " VALUES(?,?,?,?,?,?)", (p.id, p.name, p.gpu_type, p.cost_per_hr, p.created,
                                                       "a lost create, found by the prefix sweep; TERMINATION NOT CONFIRMED"))
                    c.commit()

    def _regen(self, c, now):
        """Advance the regeneration queue by AT MOST ONE replay. Never raises.

        ⛔ NEVER RAISES, for the same reason regen_note() does not: _assign and _launch run immediately
        after this in the same try, with pods live and money already spent. A queue problem must not stop a
        run that is proving blocks.

        ⛔ NON-BLOCKING. A replay is hours and the tick is seconds, so it is started with Popen and polled
        on later ticks — never waited on here.
        """
        try:
            if self._regen_proc is not None:
                rc = self._regen_proc.poll()
                if rc is None:
                    return                                     # still walking; look again next tick
                out = ""
                try:
                    out = (self._regen_proc.stdout.read() or "") if self._regen_proc.stdout else ""
                except Exception:
                    pass
                last = (out.strip().splitlines() or [""])[-1][:200]
                outcome = regen_finish(c, self._regen_height, rc, last, now)
                self.log(f"regeneration of block {self._regen_height} {outcome} (exit {rc}): {last}")
                self._regen_proc, self._regen_height = None, None
                return

            if regen_inflight(c) is not None and not _CONTROL_IGNORE_ONE_AT_A_TIME:
                return                                         # another row is mid-replay: one at a time

            row = regen_next(c)
            if row is None:
                return

            busy = bridge_running()
            if busy and not _CONTROL_IGNORE_BRIDGE_BUSY:
                # Not an error and not a refusal of the row — it stays queued and is tried again next tick.
                # Said on the first wait and then rarely, so a long wait is on the record without flooding it.
                if self._regen_waits % 20 == 0:
                    self.log(f"regeneration of block {row['height']} waits: a bridge is already walking "
                             f"(pid {busy[0]}). Two replays on one box is what OOM-killed the bridge.")
                self._regen_waits += 1
                return
            self._regen_waits = 0

            sys.path.insert(0, os.path.dirname(REGEN_BIN)) if os.path.dirname(REGEN_BIN) not in sys.path else None
            import regen_bundles
            p = regen_bundles.plan([row["height"]], regen_bundles.archived_rungs(CKPT_ARCHIVE))
            if not p or p["missing"]:
                regen_finish(c, row["height"], 2,
                             "no archived checkpoint below it; a replay would start at genesis", now)
                self.log(f"regeneration of block {row['height']} refused: no archived checkpoint below it "
                         f"— a replay without a seed starts at GENESIS (~6 days) looking like a working job.")
                return

            proc = subprocess.Popen([sys.executable, REGEN_BIN, "--heights", str(row["height"]), "--apply"],
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            regen_start(c, row["height"], proc.pid, p["rung"], now)
            self._regen_proc, self._regen_height = proc, row["height"]
            span = row["height"] - p["rung"]
            self.log(f"regenerating block {row['height']} from checkpoint {p['rung']:,} "
                     f"({span:,}-block replay, ~{span * REGEN_S_PER_BLOCK / 3600.0:.1f} h), pid {proc.pid}")
        except Exception as e:
            self.log(f"the regeneration queue could not be advanced this look ({e}); trying again")

    def _coord_error(self, e):
        self._coord_errors += 1
        if self._coord_errors >= COORD_ERRORS_MAX:
            self.stop_reason = "coordinator"
            self.log(f"the coordinator failed {self._coord_errors} looks in a row ({e}): stopping")
        else:
            self.log(f"the coordinator failed this look ({e}); trying again")

    def _observe(self, c, now):
        live = self._live()
        waiting = [p for p in live if p.state == "waiting_ssh"]
        if waiting:
            try:
                seen = {p["id"]: p for p in self.api.pods()}
            except Exception as e:
                self.log(f"could not list pods: {e}")
                seen = {}
            for p in waiting:
                info = seen.get(p.id)
                ssh = info.get("ssh") if info else None
                if info and not ssh:
                    # ⚠ RunPod v2's listing may carry no live port mapping; the pod's own record does.
                    # Asked only for the pods we are waiting on (at most --max-pods), never every pod.
                    try:
                        ssh = self.api.ssh_of(p.id)
                    except Exception as e:
                        self.log(f"could not read {p.name}'s ports: {e}")
                if ssh and not self._price_ok(c, p, info):
                    continue
                if ssh:
                    p.ssh, p.state = ssh, "booting"
                    threading.Thread(target=self._boot, args=(p,), daemon=True).start()
                elif now - p.created > self.ssh_timeout_s:
                    self._terminate(c, p, "no public SSH in time")
        for p in [p for p in live if p.live and p.state == "booting"]:
            if p.boot_result is not None:
                ok, detail = p.boot_result
                if ok:
                    p.state = "idle"
                    self.log(f"{p.name} is ready ({p.gpu_type}, ${p.rate(self.ceiling):.2f}/h)")
                else:
                    self._terminate(c, p, f"boot failed: {detail}")
            elif now - p.created > self.boot_timeout_s:
                self._terminate(c, p, "boot timed out")
        for p in [p for p in live if p.live and p.state == "working"]:
            self._progress(c, p, now)

    def _price_ok(self, c, p, info):
        """A pod whose price was unknown at deploy (cost 0, as v2 can answer while PROVISIONING) gets it read
        now, before it boots; one over the ceiling is terminated here. False when it was terminated. A price
        that is still unknown boots as before and keeps counting as the ceiling in the spend math (Pod.rate)."""
        if p.cost_per_hr > 0:
            return True
        cost = (info or {}).get("cost_per_hr") or 0
        if cost <= 0:
            try:
                cost = (self.api.pod(p.id) or {}).get("cost_per_hr") or 0
            except Exception as e:
                self.log(f"could not read {p.name}'s price: {e}")
        if cost <= 0:
            return True
        p.cost_per_hr = float(cost)
        if c is not None:
            c.execute("UPDATE sponsor_pods SET cost_per_hr=? WHERE pod_id=?", (p.cost_per_hr, p.id))
            c.commit()
        if p.cost_per_hr <= self.ceiling:
            capacity_clear(self.state_home, self._capacity_mem)     # the pod has landed at an acceptable price
        if p.cost_per_hr > self.ceiling:
            self._terminate(c, p, f"its price, ${p.cost_per_hr:.2f}/h, is over the ${self.ceiling:.2f}/h ceiling")
            # The same as a price over the ceiling at deploy: back off, and it counts toward the drought rule.
            self._capacity_at = self.clock() + self.capacity_backoff_s
            self._drought(f"{p.name} came back at ${p.cost_per_hr:.2f}/h, over the ${self.ceiling:.2f}/h ceiling")
            return False
        return True

    def _boot(self, pod):
        try:
            pod.boot_result = tuple(self.runner.boot(pod))
        except Exception as e:
            pod.boot_result = (False, f"{type(e).__name__}: {e}")

    def _progress(self, c, p, now):
        cov = covered(self.coord, [a["height"] for a in p.assigned])
        done = [a for a in p.assigned if a["height"] in cov]
        if done:
            self._record_proven(c, p, done, now)
        sids = {a["sid"] for a in p.assigned if a["sid"] is not None}
        if any(not self.coord.sponsorship(sid)["held"] for sid in sorted(sids)):
            self._terminate(c, p, "a sponsorship it was proving is no longer held")
            return
        if not p.assigned:
            p.state, p.finished_since = "idle", None
            return
        if now - p.last_progress > self.stall_s:
            self._terminate(c, p, f"stalled: no assigned block proven in {int((now - p.last_progress) / 60)} min",
                            outcome="stalled")
            return
        try:
            st = self.runner.status(p)
        except Exception:
            st = "unreachable"
        if st == "finished":
            p.finished_since = p.finished_since or now
            if now - p.finished_since > self.fail_grace_s:
                self._terminate(c, p, "its worker finished without proving every assigned block", outcome="failed")
        else:
            p.finished_since = None

    def _record_proven(self, c, p, done, now):
        # Blocks run one after another on a pod, and several can land between two looks: the time
        # since the last one landed is split evenly between them.
        each = max(0.0, now - p.segment_start) / len(done)
        for a in done:
            c.execute("UPDATE sponsor_work SET proven_at=?, seconds=?, usd_estimate=?, outcome='proven'"
                      " WHERE id=? AND outcome IS NULL", (now, each, each * p.rate(self.ceiling) / 3600.0, a["row"]))
        c.commit()
        p.assigned = [a for a in p.assigned if a not in done]
        p.segment_start = p.last_progress = now

    def _identity(self, sid):
        """The sponsorship's key, created on first use and registered with the coordinator before any pod gets it."""
        if sid not in self._identities:
            name = None if sid is None else self.coord.sponsorship(sid)["name"]
            ident = identity(self.identity_home, sid, name)
            register_key(self.coord, ident, sid)
            self._identities[sid] = ident
        return self._identities[sid]

    def _busy(self):
        return {a["height"] for p in self._live() for a in p.assigned}

    def _assign(self, c, now):
        for p in [p for p in self._live() if p.state == "idle"]:
            todo = pending_work(self.coord, self._busy(), self.trial)
            if not todo:
                self._terminate(c, p, "nothing left to prove")
                continue
            chunk = todo[:self.blocks_per_pod]
            # Everything the coordinator must agree to comes first -- keys registered, sponsorships `proving` --
            # so a refusal leaves nothing half-assigned in the log.
            idents = {sid: self._identity(sid) for sid in {sid for sid, _ in chunk}}
            for sid in sorted({sid for sid, _ in chunk if sid is not None}):
                self.coord.proving(sid)
            items, work = [], []
            for sid, h in chunk:
                ident = idents[sid]
                cur = c.execute("INSERT INTO sponsor_work(sponsorship_id, height, pod_id, gpu_type, cost_per_hr,"
                                " assigned_at, pubkey) VALUES(?,?,?,?,?,?,?)",
                                (sid, h, p.id, p.gpu_type, p.rate(self.ceiling), now, ident["pubkey"]))
                items.append({"sid": sid, "height": h, "row": cur.lastrowid})
                work.append({"height": h, **ident})
            c.commit()
            p.assigned, p.state = items, "working"
            p.segment_start = p.last_progress = now
            p.finished_since = None
            try:
                self.runner.start(p, work)
            except StartFailed as e:
                # This pod could not start its work: terminate it and let the blocks go back to the queue for
                # another pod. Anything else still stops the run, with every pod terminated.
                self._terminate(c, p, f"could not start work: {e}", outcome="failed")
                continue
            self.log(f"{p.name}: proving {len(chunk)} block(s) from {chunk[0][1]}")

    def _launch(self, c, now):
        waiting = [p for p in self._live() if p.state in ("waiting_ssh", "booting", "idle")]
        todo = pending_work(self.coord, self._busy(), self.trial)
        want = math.ceil(len(todo) / self.blocks_per_pod) - len(waiting)
        while want > 0 and now >= self._capacity_at:
            if len(self._live()) >= self.max_pods:
                break
            if self.hourly() + self.ceiling > self.max_usd_per_hour + 1e-9:
                break
            if self.spend(now) + (self.hourly() + self.ceiling) * self.budget_lead_s / 3600.0 >= self.max_usd:
                break
            self._n += 1
            try:
                info = self.api.deploy(f"{self.prefix}{self._n}", self.runner.ssh_pubkey)
            except RunPodError as e:
                self._capacity_at = now + self.capacity_backoff_s
                if e.status == RATE_LIMITED:
                    # The shared quota, not a refusal: it says nothing about the request, so it never counts
                    # toward the latch. Back off like a capacity miss.
                    self.log(f"RunPod's request quota is exhausted ({e}); not a refusal, trying again later")
                    self._drought(e)
                    break
                if e.status is None or e.status >= 500:
                    # No answer is not a refusal (a DNS blip, a RunPod outage): it counts toward the drought only.
                    self.log(f"RunPod did not answer the deploy request ({e}); trying again later")
                else:
                    self._refused(e)
                self._drought(e)
                break
            if not info:
                self._capacity_at = now + self.capacity_backoff_s
                misses = getattr(self.api, "last_misses", None) or []
                why = "; ".join(f"{gt}: {d}" for gt, d in misses if d)
                self.log("no GPU capacity on RunPod; trying again later" + (f" ({why})" if why else ""))
                self._drought(why or "no capacity")
                break
            self._refusals = 0
            p = Pod(info, self.clock())
            self.pods.append(p)
            c.execute("INSERT OR REPLACE INTO sponsor_pods(pod_id, name, gpu_type, cost_per_hr, created_at)"
                      " VALUES(?,?,?,?,?)", (p.id, p.name, p.gpu_type, p.cost_per_hr, p.created))
            c.commit()
            self.log(f"deployed {p.name} ({p.gpu_type}, ${p.cost_per_hr:.2f}/h)")
            if p.cost_per_hr > self.ceiling:
                self._terminate(c, p, f"its price, ${p.cost_per_hr:.2f}/h, is over the ${self.ceiling:.2f}/h ceiling")
                self._capacity_at = now + self.capacity_backoff_s
                self._drought(f"{p.name} came back at ${p.cost_per_hr:.2f}/h, over the ${self.ceiling:.2f}/h ceiling")
                break
            if self._landed(p):
                capacity_clear(self.state_home, self._capacity_mem)     # a pod landed at a known price
            # ⚠ A price of 0 is UNKNOWN, not free (v2 can answer a PROVISIONING pod with cost 0). The spend
            # math already counts it as the ceiling (Pod.rate); the ceiling check runs again once it is
            # known (_observe, when the pod has SSH), and a pod over the ceiling is terminated then.
            want -= 1

    # --- stopping pods ---
    def _terminate(self, c, p, note, outcome="cancelled"):
        if not p.live:
            return
        self._terminate_books(c, p, outcome)
        confirmed = terminate_confirmed(self.api, p.id, self.sleep, wait_s=self.confirm_wait_s)
        self._settle(c, p, confirmed, note)

    def _terminate_books(self, c, p, outcome="cancelled"):
        """The block bookkeeping of stopping a pod: what landed is proven, the rest gets `outcome`."""
        # A block can land after the last look: count it as proven, not as `outcome`. Asking the coordinator must
        # never stop a pod being terminated: if it cannot answer, the blocks are logged as `outcome` and
        # reconcile_work corrects them on a later run.
        landed = []
        if not _CONTROL_IGNORE_LANDED and p.assigned:
            try:
                cov = covered(self.coord, [a["height"] for a in p.assigned])
                landed = [a for a in p.assigned if a["height"] in cov]
            except CoordError as e:
                self.log(f"could not ask the coordinator which of {p.name}'s blocks landed ({e})")
        if landed:
            self._record_proven(c, p, landed, self.clock())
        if p.assigned:
            for a in p.assigned:
                c.execute("UPDATE sponsor_work SET outcome=? WHERE id=? AND outcome IS NULL", (outcome, a["row"]))
            c.commit()
            p.assigned = []

    def _settle(self, c, p, confirmed, note):
        """⛔ A pod RunPod still lists is NOT terminated: it stays live (its spend keeps counting, it holds its
        --max-pods slot so no replacement is rented on top of it) in state `unconfirmed`, which no work goes to,
        and each look tries again (_retry_unconfirmed). Its row keeps terminated_at NULL, so the next run's start
        sweeps it if this one never manages to."""
        if not confirmed:
            if p.id not in self.unconfirmed:
                self.unconfirmed.append(p.id)
            p.state = "unconfirmed"
            p.unconfirmed_since = p.unconfirmed_since or self.clock()
            c.execute("UPDATE sponsor_pods SET note=? WHERE pod_id=?", (note + " (TERMINATION NOT CONFIRMED)", p.id))
            c.commit()
            self.log(f"⛔ {p.name}: TERMINATION NOT CONFIRMED ({note}) -- still counted as live and billing")
            return
        if p.id in self.unconfirmed:
            self.unconfirmed.remove(p.id)
        p.unconfirmed_since, p._warned_hours = None, 0
        p.terminated, p.state = self.clock(), "terminated"
        c.execute("UPDATE sponsor_pods SET terminated_at=?, usd_estimate=?, note=? WHERE pod_id=?",
                  (p.terminated, p.spend(p.terminated, self.ceiling), note, p.id))
        c.commit()
        self.log(f"terminated {p.name}: {note}")

    def _retry_unconfirmed(self, c):
        stuck = [p for p in self._live() if p.state == "unconfirmed"]
        if not stuck:
            return
        # A pod RunPod will not let go of is retried every look, its spend counting toward --max-usd (the bound). It is
        # NOT a reason to stop: during a RunPod DELETE outage that would kill healthy pods' work and latch with nobody
        # retrying. It is said LOUDLY, once an hour per pod.
        for p in stuck:
            since = p.unconfirmed_since or self.clock()
            hours = int((self.clock() - since) // UNCONFIRMED_WARN_S)
            if hours >= 1 and hours > getattr(p, "_warned_hours", 0):
                p._warned_hours = hours
                self.log(f"⛔ {p.name} has not been confirmed terminated for {hours} h; still retrying every look and "
                         f"counting its spend. Check RunPod (`sponsor_bot.py stop-all` releases hz-sponsor-* pods).")
        done, _ = terminate_many(self.api, [p.id for p in stuck], self.sleep, tries=1, wait_s=0, budget_s=0)
        for p in stuck:
            if p.id in done:
                self._settle(c, p, True, "terminated (confirmed on a later look)")

    def terminate_all(self, c, reason):
        """Every live pod and every pod with this run's prefix (a lost create), released by release_until_clean inside
        TERMINATE_BUDGET_S: the DELETEs for the live pods go out before any listing or coordinator question, each pod
        is settled the moment RunPod confirms it (the spend clock stops then), and the prefix is listed until clean.
        What is still unconfirmed keeps its row open for the next run's start to sweep -- if the run did not latch:
        a LATCHED bot does not start again until a human clears it, and then sweeps."""
        live = self._live()
        by_id = {p.id: p for p in live}

        def settle(ids):            # the spend clock stops here; the coordinator bookkeeping waits for the end
            for i in ids:
                p = by_id.get(i)
                if p is not None and p.terminated is None:
                    self._settle(c, p, True, reason)

        try:
            done, left, clean = release_until_clean(
                self.api, list(by_id), match=lambda n: n.startswith(self.prefix), sleep=self.sleep,
                wait_s=self.confirm_wait_s, on_done=settle)
        except Exception as e:                                     # noqa: BLE001
            self.log(f"could not release this run's pods: {e}")
            done, left = [], list(by_id)
        for p in live:
            try:
                self._terminate_books(c, p)     # after the release: a slow coordinator cannot eat the release budget
            except Exception as e:              # noqa: BLE001 -- one pod's books must not stop the rest settling
                self.log(f"could not book {p.name}'s blocks: {e}")
            if p.terminated is None:
                self._settle(c, p, False, reason)
        for i in left:
            if i not in self.unconfirmed:
                self.unconfirmed.append(i)
        if self.unconfirmed:
            self.log("TERMINATION NOT CONFIRMED for pod(s) " + ", ".join(self.unconfirmed)
                     + ": terminate them by hand in RunPod, they may still be charging (`sponsor_bot.py stop-all` "
                       "releases every hz-sponsor-* pod). The next run's start tries again before renting -- but a "
                       "latched bot does not start until a human clears the latch.")

    @staticmethod
    def _ignore_signals():
        saved = {}
        try:
            for s in (signal.SIGINT, signal.SIGTERM):
                saved[s] = signal.signal(s, signal.SIG_IGN)
        except ValueError:          # not the main thread
            pass
        return saved

    @staticmethod
    def _restore_signals(saved):
        for s, h in saved.items():
            try:
                signal.signal(s, h)
            except ValueError:
                pass


def install_signal_handlers():
    """SIGINT and SIGTERM stop the loop through its `finally`, which terminates every pod."""
    def stop(signum, frame):
        raise SystemExit(128 + signum)
    for s in (signal.SIGINT, signal.SIGTERM):
        signal.signal(s, stop)


# ---------- measuring ----------

def report(c):
    """Cost per proven block by height band, from the bot's own log. MEASURED, as an estimate of the bill:
    each pod's costPerHr times its wall time, split between the blocks it proved."""
    try:
        rows = c.execute("SELECT height, seconds, usd_estimate FROM sponsor_work"
                         " WHERE outcome='proven' AND seconds IS NOT NULL").fetchall()
        pods = c.execute("SELECT COUNT(*) AS n, COALESCE(SUM(usd_estimate), 0) AS usd FROM sponsor_pods"
                         " WHERE terminated_at IS NOT NULL").fetchone()
        outcomes = {r[0]: r[1] for r in c.execute(
            "SELECT COALESCE(outcome, 'in flight'), COUNT(*) FROM sponsor_work GROUP BY 1")}
    except sqlite3.OperationalError:
        return {"bands": [], "pods": 0, "pod_usd": 0.0, "blocks_proven": 0, "all_in_usd_per_block": None, "outcomes": {}}
    bands = []
    for lo, hi in BANDS:
        rs = [r for r in rows if lo <= r["height"] <= hi]
        if not rs:
            continue
        secs = [r["seconds"] for r in rs]
        usd = [r["usd_estimate"] or 0.0 for r in rs]
        bands.append({"lo": lo, "hi": hi, "blocks": len(rs), "median_seconds": statistics.median(secs),
                      "max_seconds": max(secs), "median_usd": statistics.median(usd), "max_usd": max(usd)})
    n = len(rows)
    return {"bands": bands, "pods": pods["n"], "pod_usd": float(pods["usd"]), "blocks_proven": n,
            "all_in_usd_per_block": (float(pods["usd"]) / n) if n else None, "outcomes": outcomes}


def format_report(r):
    lines = ["MEASURED by the sponsor bot (each pod's costPerHr x its wall time; an estimate of the bill,",
             "not RunPod's invoice). Per block: the pod time between one block landing and the next."]
    if not r["bands"]:
        lines.append("  nothing proven yet: run `trial` first")
    for b in r["bands"]:
        top = "and above" if b["hi"] >= 10 ** 9 else f"to {b['hi']:,}"
        lines.append(f"  blocks {b['lo']:,} {top}: {b['blocks']} proven, median {b['median_seconds']:.0f} s"
                     f" (${b['median_usd']:.4f}), max {b['max_seconds']:.0f} s (${b['max_usd']:.4f})")
    if r["blocks_proven"]:
        lines.append(f"  all in: {r['pods']} pod(s), ${r['pod_usd']:.2f}, ${r['all_in_usd_per_block']:.4f} per proven"
                     " block (boot and idle time included)")
    if r["outcomes"]:
        lines.append("  outcomes: " + ", ".join(f"{k} {v}" for k, v in sorted(r["outcomes"].items())))
    return "\n".join(lines)


def plan_text(coord, db_path=None, trial=None):
    rows = queue(coord)
    lines = plan(rows)
    todo = pending_work(coord, (), trial)
    if trial is not None:
        bad = trial_refusals(coord, trial)
        lines.append(f"trial: {len(trial)} block(s), {len(bad)} refused" + ("" if not bad else ": " + "; ".join(bad[:5])))
    elif not rows:
        lines.append("no held sponsorships in the queue")
    lines.append(f"{len(todo)} block(s) still to prove")
    waiting = len(pending_work(coord, (), trial, need_bundle=False)) - len(todo)
    if waiting:
        lines.append(f"{waiting} more block(s) wait for bundles: no pod can prove them until the bridge builds them")
    path = db_path or bot_db_path()
    if not path or not os.path.exists(path):
        if todo:
            lines.append("projected cost: NOT MEASURED (no cost log yet; run `trial` first)")
        return lines
    c = connect(path, readonly=True)
    try:
        bands = report(c)["bands"]
        if todo and bands:
            est = 0.0
            for _, h in todo:
                b = next((b for b in bands if b["lo"] <= h <= b["hi"]), None)
                est += b["median_usd"] if b else 0.0
            unmeasured = sum(1 for _, h in todo if not any(b["lo"] <= h <= b["hi"] for b in bands))
            lines.append(f"projected GPU cost at the measured medians: ${est:.2f}"
                         + (f"; {unmeasured} block(s) in bands NOT MEASURED yet" if unmeasured else ""))
        elif todo:
            lines.append("projected cost: NOT MEASURED (run `trial` first)")
    finally:
        c.close()
    return lines


# ---------- the command line ----------

def connect_path():
    path = bot_db_path()
    if not path:
        raise SystemExit("sponsor_bot: set SPONSOR_BOT_DB, or SPONSOR_BOT_HOME (the cost log is bot.db there)")
    return path


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["--live"]:
        raise SystemExit("sponsor_bot: use `run --live` with --max-pods, --max-usd and --max-usd-per-hour")
    ap = argparse.ArgumentParser(prog="sponsor_bot.py", description="Proves paid sponsorships on RunPod GPUs.")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("plan", help="what it would do (default); touches nothing")

    def live_opts(p):
        p.add_argument("--live", action="store_true", help="actually rent GPUs")
        p.add_argument("--max-pods", type=int)
        p.add_argument("--max-usd", type=float, help="total spend cap for this run")
        p.add_argument("--max-usd-per-hour", type=float, help="cap on the hourly rate of all live pods")
        p.add_argument("--pod-price-ceiling", type=float, default=1.0, help="$/h; a dearer pod is terminated at once")
        p.add_argument("--stall-min", type=float, default=45.0)
        p.add_argument("--blocks-per-pod", type=int, default=25)
        p.add_argument("--tick", type=float, default=30.0)
    live_opts(sub.add_parser("run", help="prove held sponsorships"))
    t = sub.add_parser("trial", help="prove chosen blocks without a sponsorship, to measure cost")
    t.add_argument("--blocks", required=True)
    live_opts(t)
    sub.add_parser("report", help="measured cost per block")
    sub.add_parser("stop-all", help="terminate every hz-sponsor-* pod")
    sub.add_parser("bot-key", help="create the bot's API key if needed and print its public half")
    il = sub.add_parser("import-log", help="copy the cost log from a copy of the coordinator's database")
    il.add_argument("source")
    a = ap.parse_args(argv)
    cmd = a.cmd or "plan"

    if cmd == "bot-key":
        path = Coord.key_path()
        if not path:
            raise SystemExit("sponsor_bot: set SPONSOR_BOT_KEY_FILE or SPONSOR_BOT_HOME")
        print(bot_key(path))
        return 0
    if cmd == "import-log":
        c = connect()
        try:
            w, p = import_log(a.source, c)
        finally:
            c.close()
        print(f"imported {w} work row(s) and {p} pod(s)")
        return 0
    if cmd == "plan":
        try:
            print("\n".join(plan_text(Coord.from_env())))
        except CoordError as e:
            raise SystemExit(f"sponsor_bot: {e}")
        return 0
    if cmd == "report":
        c = connect()
        try:
            ensure_tables(c)
            # The report is the bot's own figures; checking them against the coordinator is a bonus, not a need.
            try:
                fixed = reconcile_work(c, Coord.from_env())
            except (CoordError, SystemExit) as e:
                fixed = 0
                print(f"could not check the log against the coordinator, so nothing was corrected: {e}")
            if fixed:
                print(f"corrected {fixed} work row(s) whose block was proven before its pod was stopped")
            print(format_report(report(c)))
        finally:
            c.close()
        return 0
    if cmd == "stop-all":
        done, unconfirmed = stop_all(RunPod.from_env())
        print(f"terminated {len(done)} pod(s)" + (f": {', '.join(done)}" if done else ""))
        if unconfirmed:
            print("NOT CONFIRMED, terminate by hand: " + ", ".join(unconfirmed))
            return 4
        return 0

    trial = None
    if cmd == "trial":
        try:
            trial = parse_blocks(a.blocks)
        except ValueError as e:
            raise SystemExit(f"sponsor_bot: {e}")
    coord = Coord.from_env()
    if not a.live:
        try:
            print("\n".join(plan_text(coord, None, trial)))
        except CoordError as e:
            raise SystemExit(f"sponsor_bot: {e}")
        print("sponsor_bot: dry run; add --live with --max-pods, --max-usd and --max-usd-per-hour to rent GPUs",
              file=sys.stderr)
        return 2
    missing = [f for f, v in (("--max-pods", a.max_pods), ("--max-usd", a.max_usd),
                              ("--max-usd-per-hour", a.max_usd_per_hour)) if v is None]
    if missing:
        raise SystemExit("sponsor_bot: live mode refuses to start without " + ", ".join(missing))
    try:
        bot = Bot(connect_path(), None, None, coord=coord, max_pods=a.max_pods, max_usd=a.max_usd, max_usd_per_hour=a.max_usd_per_hour,
                  pod_price_ceiling=a.pod_price_ceiling, stall_s=a.stall_min * 60, blocks_per_pod=a.blocks_per_pod,
                  sleep_s=a.tick, trial=trial)
    except BotRefused as e:
        raise SystemExit(f"sponsor_bot: {e}")
    home = os.environ.get("SPONSOR_BOT_HOME")
    state = TRANSIENT_STATE if trial is None else "transient-trial.json"   # a manual trial never feeds the timer's streak
    bot.state_home = home
    # ⛔ ONE BOT AT A TIME. The start sweep releases every unconfirmed hz-sponsor-* pod it finds; a second bot (a
    # manual `trial` while the timer runs) would have its pods swept. The lock is held until the process exits.
    lock = acquire_run_lock(home)
    if lock is None:
        # ⛔ Before anything touches RunPod: the start sweep releases every unconfirmed hz-sponsor-* pod on the key,
        # which is only safe under the run lock -- and there is no lock without SPONSOR_BOT_HOME.
        raise SystemExit("sponsor_bot: --live needs SPONSOR_BOT_HOME (the run lock that makes the start sweep safe)")
    if lock is False:
        print("sponsor_bot: another sponsor bot run holds the lock; skipped (nothing rented)", flush=True)
        return TRANSIENT_EXIT
    try:
        bot.api = RunPod.from_env()
        bot.release_leftovers()                 # first: needs only RunPod and the bot's own database
        bot.runner = SshRunner.from_env().prepare()
        bot.identity_home = bot.runner.home
        install_signal_handlers()
        reason = bot.run()
    except TransientError as e:
        # ⛔ STRUCTURAL, not by convention: 75 ("skipped, nothing spent") only when this run provably rented nothing.
        # Should a TransientError ever escape from after a deploy, it latches like any other failure.
        if bot._n or bot.pods or bot.unconfirmed:
            raise SystemExit(f"{e.code} — but this run had rented {bot._n} pod(s), so it is NOT transient: latching")
        return transient_exit(str(e.code), home, state=state)
    except BotRefused as e:
        raise SystemExit(f"sponsor_bot: {e}")
    transient_clear(home, state)
    c = connect(bot.db_path, readonly=True)
    try:
        print(format_report(report(c)))
    finally:
        c.close()
    if bot.unconfirmed:
        return 4
    if reason == "runpod":
        return 5
    if reason == "coordinator":
        return 6
    return 3 if reason == "budget" else 0


if __name__ == "__main__":
    sys.exit(main())
