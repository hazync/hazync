#!/usr/bin/env python3
"""Hazync for Windows — a window that runs the prover, for people who do not use a terminal.

    python hazync_gui.py

⛔ THE LOGIC IS NOT IN HERE. Anything that can be WRONG lives in a tested module:

    supervisor.py   is this binary canonical, what does this exit code mean, what env does a
                    worker need                                  -> test_supervisor.py (+control)
    hazync_api.py   the coordinator's endpoints, and the block map's geometry
                                                                  -> test_api.py (+control, +live)
    brand.py        the real palette and logo, from hazync.org    -> brand.py self-test

This file is layout, threads, and putting pixels on screen. A supervisor whose only entry point is
a window cannot be tested on a build box.

⚠ WHAT IT REPLACES. A Linux contributor runs the `host` binary, the `hazync-worker` CLI and
`run-workers.sh` — a supervisor loop. This replaces the THIRD. The host and the worker are used
exactly as they ship.

⛔ READ tools/win-gui/README.md FIRST for what is proven and what is not. In short, as of
2026-10-05: this window runs on Windows and has driven a complete prove through it (block 170,
2,220.7 s, receipt VERIFIED). Native Windows CUDA proving has still never completed — but that is a
CARD-SUPPORT question, not a Windows one: sppark keeps only GPUs at compute capability 7.0 or newer,
and the card it was tested on is 6.1.
"""

import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import winconsole as _wc  # noqa: E402
_wc.fix()   # ⛔ BEFORE anything prints: a ✅ on a cp1252 console raises, not degrades

import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import activity  # noqa: E402
import appupdate  # noqa: E402
import brand  # noqa: E402
import cards  # noqa: E402
import firstrun  # noqa: E402
import gpuprep  # noqa: E402
import hazync_api as api  # noqa: E402
import nethttp  # noqa: E402
import provewindow as schedule  # noqa: E402  (not "schedule": a PyPI package of that name exists)
import stats  # noqa: E402
import supervisor  # noqa: E402
import theme  # noqa: E402
import winpower  # noqa: E402

POLL_MS = 150
# a worker log past this size is moved to <log>.1 when the worker next starts (one old log kept; beta.1 review, 02.12.2026)
WORKER_LOG_ROTATE_BYTES = 64 * 1024 * 1024

# The segment-size list. ⛔ ONLY 21 AND 22 ARE MEASURED: one prove at 21 peaked near 22 GB, one at 22
# near 40.6 GB (prover/host/src/main.rs). Below 21 each step roughly halves it -- an estimate, so "about".
# 22's SPEED was never measured; it is there for big cards, not recommended.
SEG_CHOICES = [
    ("", "Automatic (recommended)"),
    ("22", "22 — about 41 GB; 48 GB cards and up (speed not measured)"),
    ("21", "21 — about 22 GB; 24 GB cards and up"),
    ("20", "20 — about 11 GB; 12–16 GB cards"),
    ("19", "19 — about 6 GB; 8 GB cards"),
    ("18", "18 — about 3 GB; 4–6 GB cards (proved on a 4 GB GTX 1050 Ti)"),
    ("17", "17 — about 1.5 GB; smaller cards"),
]
REFRESH_S = 60          # the website refreshes the map every minute; match it rather than hammer
SCHEDULE_TICK_MS = 15000   # how often the proving window is looked at (#725); wall clock each time, so a sleep or a
                           # clock change is caught on the next tick
SCHEDULE_DEFAULT = {"on": False, "start": "23:00", "end": "07:00", "days": list(range(7)),
                    "keep_awake": True, "wake": False}


class Worker:
    def __init__(self, index, popen, log_path, job, card=None, label="", base=None, extra=()):
        self.index, self.popen, self.log_path, self.job = index, popen, log_path, job
        self.base, self.extra = base, tuple(extra)   # what it was started with, to start it again (_reap)
        self.transients = 0                          # unexplained exits in a row (_reap retries a few)
        # The graphics card this worker was given, and what to call it on screen. Both empty on a
        # machine with one card, where nothing is pinned and nothing needs telling apart.
        self.card, self.label = card, label
        self.started = time.time()
        self.stopping = False
        self.activity = activity.Activity(job)
        self.heard = time.time()         # when the prover last printed anything at all
        self.env = None                  # the environment it runs in: a release after a stop needs the same key


def window_icon_path():
    """The logo file for the window's title bar and taskbar button, or None.

    ⛔ The exe's embedded icon (hazync-gui.spec icon=) is what Explorer and the shortcuts show; a Tk window ignores it and
    draws Tk's feather until it is handed an .ico (beta.2: the window corner showed the feather). Frozen, the spec ships
    hazync.ico beside the bundled modules (sys._MEIPASS); from source it sits next to this file."""
    for base in (getattr(sys, "_MEIPASS", None), os.path.dirname(os.path.abspath(__file__))):
        if base:
            p = os.path.join(base, "hazync.ico")
            if os.path.isfile(p):
                return p
    return None


def apply_window_icon(win, is_windows):
    """The logo in the title bar, on the taskbar button and on every dialog (default= covers later windows too).
    Windows only: Tk reads .ico there; elsewhere it would need a PhotoImage, and the app is a Windows app. Returns the
    path used, or None. A missing or unreadable icon never stops the window opening."""
    ico = window_icon_path()
    if not (ico and is_windows):
        return None
    try:
        win.iconbitmap(default=ico)
    except tk.TclError:
        return None
    return ico


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Hazync")
        apply_window_icon(self, supervisor.IS_WINDOWS)
        self.geometry("1040x740")
        self.minsize(900, 620)
        # ⛔ SETTINGS MUST SURVIVE A RESTART. Re-typing four paths every launch is its own reason to
        # give up, and the first version of this window saved nothing at all.
        self.cfg = firstrun.load_config()
        self._respawns = {}          # starts scheduled by _again, cancelled by _stop
        self.dark = tk.BooleanVar(value=bool(self.cfg.get("dark")))
        self.p = brand.palette(self.dark.get())
        self.q = queue.Queue()
        # ⛔ Results from worker threads come back HERE and are applied by _drain on the main
        # thread. Calling self.after() from a thread is itself a Tk call — the same class of
        # bug as reading a StringVar there, and it is why the first version loaded no data.
        self.results = queue.Queue()
        # The last failure per setup step, so a card can say why its own button did nothing. Without
        # it the reason goes only to the log pane, which _tab_run builds on a DIFFERENT TAB.
        self.fix_errors = {}
        self.workers = []
        # ⭐ PER-CARD STATUS for the session: the cards Start gave a worker (cards.session_labels) and, for a card with
        # no worker running right now, why not (cards.status_lines). Empty on a one-card machine.
        self._session_cards = []
        self._card_notes = {}
        self.runs, self.meta, self.prog = [], {}, {}
        self.claims = []                 # (lo, hi) a prover is holding right now, for the map
        self._explained = set()          # each known failure explained once, not every line
        self._auto_diag_done = False     # the cheap checks run once per launch, not on every rescan
        self._auto_fix_done = False      # ...and so does fetching what setup can fetch by itself
        self._setup_ok = False           # until the first scan says otherwise
        self._steps = []
        self._problem = ""               # the last thing that stopped work, in plain words
        # The one-click fix offered for THAT problem (supervisor.stale_prover_advice): shown only while _problem is still
        # the text it was offered for, so any later problem (set in many places) hides a fix that no longer applies.
        self._problem_fix = None
        # Keeping the installed app current (appupdate): this app's version ("" from source), the newer release found
        # (if any), and whether the after-an-upgrade prover check is still running (diagnostics wait for it).
        self._app_version = appupdate.app_version()
        self._update_tag = ""
        self._update_busy = False
        self._upgrade_pending = bool(self._app_version) and self._app_version != (self.cfg.get("app_version_seen") or "")
        self._events = []                # (clock time, sentence, tag) for the Home feed
        self._landed = {j: 0 for j in activity.JOBS}     # what has landed since the window opened
        self._diag_running = None
        # #725: proving on a schedule. `_armed` is "Start was pressed with the schedule on": work starts when the
        # window opens and drains when it closes, until Stop. `_skip_until` is the end of a window in which no
        # block could finish in time, so it is not asked again every tick.
        self.sched = dict(SCHEDULE_DEFAULT, **(self.cfg.get("schedule") or {}))
        self.block_times = {k: list(v) for k, v in (self.cfg.get("block_times") or {}).items()}
        self._armed = False
        self._skip_until = None
        self._awake = False
        self._drain_said = False
        # The live resource panel on Home (stats.py): its five-minute history and each prover's per-block GPU memory
        # peak live HERE, not on the widgets, so a dark/light rebuild keeps them. Sampled on a background thread
        # only while something is running (_stats_want); results come back through self.results like every other.
        self._stats_hist = stats.History()
        self._peaks = stats.BlockPeaks()
        self._stats_last = None
        self._stats_want = threading.Event()
        self._stats_thread = None
        self._stats_said = False         # "GPU stats unavailable" goes in the log once, not every poll
        self._build()
        self.after(1000, self._home_tick)
        self.after(SCHEDULE_TICK_MS, self._schedule_tick)
        self.after(POLL_MS, self._drain)
        self.after(400, self.refresh)
        self.after(700, self.rescan)
        self.after(1500, self._after_upgrade_check)
        self.after(5000, self._update_tick)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ── chrome ──────────────────────────────────────────────────────────────────────────────────
    def _build(self):
        # ⛔ THEME ttk FIRST, BEFORE ANY WIDGET EXISTS. 24 ttk widgets here render in the OS theme
        # unless styled, which is why dark mode looked like grey Windows chrome on a near-black
        # page: brand.palette() only ever reached the hand-coloured tk widgets.
        p = self.p = theme.apply(self, self.dark.get())
        self.configure(bg=p["fog"])

        head = tk.Frame(self, bg=p["fog"])
        head.pack(fill="x", padx=20, pady=(16, 6))
        logo = tk.Canvas(head, width=44, height=44, bg=p["fog"], highlightthickness=0)
        logo.pack(side="left")
        brand.draw_logo(logo, 2, 2, 40, dark=self.dark.get())
        tk.Label(head, text="Hazync", bg=p["fog"], fg=p["ink"],
                 font=("Segoe UI", 20, "bold")).pack(side="left", padx=(12, 0))
        tk.Label(head, text="prove Bitcoin's history, one block at a time",
                 bg=p["fog"], fg=p["slate"], font=("Segoe UI", 10)).pack(side="left", padx=10)
        ttk.Checkbutton(head, text="dark", variable=self.dark,
                        command=self._retheme).pack(side="right")
        # Who the board credits, where a person can always see it: work under the wrong name is
        # public and permanent, and it has already happened once on a real run.
        self.v_who = tk.StringVar(value=getattr(self, "_who", ""))
        tk.Label(head, textvariable=self.v_who, bg=p["fog"], fg=p["slate"],
                 font=("Segoe UI", 10)).pack(side="right", padx=14)

        # ⚠ THE STATUS LINE IS PACKED BEFORE THE NOTEBOOK. Packed after it, the notebook's
        # expand=True took every pixel and the line was squeezed off the bottom of the window.
        self.status = tk.Label(self, text="starting…", anchor="w", bg=p["mist"], fg=p["slate"],
                               padx=12, pady=3)
        self.status.pack(fill="x", side="bottom")

        # Shared by Home and the Advanced pages, so it has to exist before either is built.
        self.mode = tk.StringVar(value=self.cfg.get("mode") or "auto")
        # Fold beside proving (11-13): a fold is a small proof that joins two proven neighbours so the chain proof can
        # take them in one step. The worker's GPU lock (hazync gpu_lock) makes the prover and the folder on one card
        # take turns, so ticking it costs little proving time and helps the spine catch up with the proven blocks.
        self.also_fold = tk.BooleanVar(value=bool(self.cfg.get("also_fold")))

        # ⭐ THREE PLACES, NOT FIVE. Home is the whole program for most people: one choice, one
        # button, and what is happening. The board is for looking. Everything a newcomer should
        # never need — paths, builds, segment sizes, the raw log — is behind Advanced.
        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=14, pady=6)
        self._tab_home()
        self._tab_board()
        advf = tk.Frame(self.nb, bg=p["fog"])
        self.nb.add(advf, text="  Advanced  ")
        self.adv = ttk.Notebook(advf)
        self.adv.pack(fill="both", expand=True, padx=6, pady=(8, 6))
        self._tab_setup()
        self._tab_run()
        self._tab_settings()
        self._tab_log()
        self._tab_schedule()
        self.mode.trace_add("write", lambda *_: self._paint_tiles())
        self._paint_tiles()
        self._sync_buttons()
        self._home_refresh()

    def _retheme(self):
        # ⚠ A full re-theme of a live widget tree is fiddly and easy to get half-right. Rebuilding
        # is honest and instant at this size; a half-themed window looks broken.
        # ⚠ Keep what was chosen: _build re-creates every Tk variable from self.cfg.
        try:
            self.cfg = self._snapshot()
        except Exception:      # noqa: BLE001 - mid-build, there is nothing to keep yet
            pass
        for w in self.winfo_children():
            w.destroy()
        self._build()          # re-themes ttk as well as rebuilding the tk widgets
        self._render_home_setup()
        self.refresh()

    def _card(self, parent, title):
        p = self.p
        f = tk.Frame(parent, bg=p["mist"], highlightbackground=p["haze"], highlightthickness=1)
        tk.Label(f, text=title, bg=p["mist"], fg=p["slate"],
                 font=("Segoe UI", 9)).pack(anchor="w", padx=12, pady=(8, 0))
        return f

    def _big(self, parent, var):
        return tk.Label(parent, textvariable=var, bg=self.p["mist"], fg=self.p["ink"],
                        font=("Segoe UI", 22, "bold"))

    # ── home ────────────────────────────────────────────────────────────────────────────────────
    # ⭐ THE WHOLE PROGRAM, FOR MOST PEOPLE. One choice (what to do), one button (Start), and a
    # plain account of what is happening. Nothing on this page names a file, a flag or a build.
    #
    # ⛔ AND IT IS NEVER SILENT. A prove runs for minutes on a GPU and most of an hour on a CPU; a
    # window that only says "running" for that long reads as broken, and was reported as exactly
    # that from a real machine. So this page always shows which block, which piece of how many,
    # how long it has been running, and how long since the prover last said anything at all.
    PLAIN_STEPS = {
        "crypto": ("Signing tools", "Installing the signing tools…"),
        "worker": ("The Hazync client", "Downloading the Hazync client…"),
        "host": ("The prover program", ""),
        "identity": ("Your name on the board", ""),
    }
    START_TEXT = {"auto": "Start proving", "range": "Start proving",
                  "fold": "Start folding", "spine": "Start anchoring"}
    MODE_JOB = {"auto": "run", "range": "run", "fold": "fold", "spine": "spine"}

    def _tab_home(self):
        p = self.p
        t = tk.Frame(self.nb, bg=p["fog"])
        self.nb.add(t, text="  Home  ")
        self._home = t

        hero = tk.Frame(t, bg=p["mist"], highlightbackground=p["haze"], highlightthickness=1)
        hero.pack(fill="x", padx=10, pady=(12, 8))
        self._hero = hero
        self.v_head = tk.StringVar(value="Getting ready…")
        self.v_sub = tk.StringVar(value="Looking at this machine.")
        self.v_meta = tk.StringVar(value="")
        tk.Label(hero, textvariable=self.v_head, bg=p["mist"], fg=p["ink"], anchor="w",
                 justify="left", wraplength=940, font=("Segoe UI", 20, "bold")
                 ).pack(fill="x", padx=24, pady=(20, 2))
        tk.Label(hero, textvariable=self.v_sub, bg=p["mist"], fg=p["slate"], anchor="w",
                 justify="left", wraplength=940, font=("Segoe UI", 11)
                 ).pack(fill="x", padx=24)
        self.bar = ttk.Progressbar(hero, mode="determinate", maximum=1000)
        self.bar.pack(fill="x", padx=24, pady=(16, 6))
        self._bar_busy = False
        tk.Label(hero, textvariable=self.v_meta, bg=p["mist"], fg=p["slate"], anchor="w",
                 font=("Segoe UI", 9)).pack(fill="x", padx=24)
        row = tk.Frame(hero, bg=p["mist"])
        row.pack(anchor="w", padx=24, pady=(14, 20))
        self.start_btn = ttk.Button(row, text="Start proving", style="Hero.TButton",
                                    command=self._start, state="disabled")
        self.start_btn.pack(side="left")
        # ⭐ ONE BUTTON AT A TIME. Stop takes Start's place while work runs, so the page never shows
        # a greyed-out button next to a live one and leaves a person to work out which is which.
        self.stop_btn = ttk.Button(row, text="Stop", style="Hero.TButton", command=self._stop,
                                   state="disabled")
        # The fix for the problem on the card, when there is one to offer (_problem_fix); off screen otherwise.
        self.fix_btn = ttk.Button(row, text="", style="Accent.TButton", command=self._apply_fix)

        # ⭐ WHAT THE MACHINE IS DOING (owner, on a 4 GB GTX 1050 Ti: "would be good to see gpu memory and cpu
        # memory or stats during proving as a visual"). On screen only while something runs; see _stats_tick.
        self.stats_box = self._card(t, "THIS MACHINE")
        sb_row = tk.Frame(self.stats_box, bg=p["mist"])
        sb_row.pack(fill="x", padx=12, pady=(4, 8))
        # ⭐ TWO COLUMNS THAT SHARE ONE HEIGHT (owner on beta.2: the chart "is not central in height and is tucked to
        # the right and looks like an afterthought"). The readings take the width their text needs (_stats_render sets
        # it); the chart fills the rest, starts where the readings start and ends where they end. It was a fixed
        # 240 px pinned to the far edge, with an empty stretch of the readings' canvas between them.
        sb_row.columnconfigure(1, weight=1)
        self.stats_rows = tk.Canvas(sb_row, width=420, height=66, bg=p["mist"], highlightthickness=0)
        self.stats_rows.grid(row=0, column=0, sticky="nw")
        self.stats_chart = tk.Canvas(sb_row, width=self.CHART_W, height=66, bg=p["mist"], highlightthickness=0)
        self.stats_chart.grid(row=0, column=1, sticky="nsew", padx=(18, 0))
        self.stats_chart.bind("<Configure>", lambda _e: self._stats_render())

        # "Hazync vX is available": only on screen when a newer release was found (_update_tick).
        self.update_bar = tk.Frame(t, bg=p["mist"], highlightbackground=p["lamp"], highlightthickness=1)
        self.v_update = tk.StringVar(value="")
        tk.Label(self.update_bar, textvariable=self.v_update, bg=p["mist"], fg=p["ink"], anchor="w",
                 font=("Segoe UI", 11)).pack(side="left", fill="x", expand=True, padx=14, pady=8)
        self.update_btn = ttk.Button(self.update_bar, text="Update", style="Accent.TButton", command=self._update_now)
        self.update_btn.pack(side="right", padx=14, pady=8)

        # Only on screen while something is still needed; see _render_home_setup.
        self.home_setup = tk.Frame(t, bg=p["fog"])

        pick = tk.Frame(t, bg=p["fog"])
        pick.pack(fill="x", padx=4, pady=(4, 0))
        self._pick = pick
        tk.Label(pick, text="WHAT WOULD YOU LIKE TO DO?", bg=p["fog"], fg=p["slate"],
                 font=("Segoe UI", 9)).grid(row=0, column=0, columnspan=3, sticky="w", padx=8,
                                            pady=(4, 4))
        self._tiles = {}
        for col, val in enumerate(("auto", "fold", "spine")):
            job = self.MODE_JOB[val]
            f = tk.Frame(pick, bg=p["mist"], highlightbackground=p["haze"], highlightthickness=1,
                         cursor="hand2")
            f.grid(row=1, column=col, sticky="nsew", padx=6, pady=2)
            pick.columnconfigure(col, weight=1, uniform="tiles")
            title = tk.Label(f, text=activity.JOB_NAMES[job], bg=p["mist"], fg=p["ink"],
                             anchor="w", font=("Segoe UI", 13, "bold"), cursor="hand2")
            title.pack(fill="x", padx=14, pady=(12, 2))
            blurb = tk.Label(f, text=activity.JOB_BLURBS[job], bg=p["mist"], fg=p["slate"],
                             anchor="w", justify="left", wraplength=280, font=("Segoe UI", 9),
                             cursor="hand2")
            blurb.pack(fill="x", padx=14, pady=(0, 12))
            for w in (f, title, blurb):
                w.bind("<Button-1>", lambda _e, v=val: self._choose(v))
            self._tiles[val] = (f, title)
        self.v_pick_note = tk.StringVar(value="")
        tk.Label(pick, textvariable=self.v_pick_note, bg=p["fog"], fg=p["slate"],
                 font=("Segoe UI", 9)).grid(row=2, column=0, columnspan=3, sticky="w", padx=8)
        ttk.Checkbutton(pick, variable=self.also_fold, command=self._persist,
                        text="Also fold while proving: small joins that help the chain proof catch up, on the same "
                             "graphics card, taking turns with the proving").grid(
            row=3, column=0, columnspan=3, sticky="w", padx=8, pady=(4, 0))

        feedf = self._card(t, "WHAT HAS HAPPENED")
        feedf.pack(fill="both", expand=True, padx=10, pady=(8, 10))
        ttk.Button(feedf, text="Show the technical log", style="Quiet.TButton",
                   command=lambda: self._open_advanced(self.LOG_TAB)).place(relx=1.0, x=-10, y=6, anchor="ne")
        self.feed = tk.Text(feedf, wrap="word", height=6, bg=p["mist"], fg=p["ink"],
                            relief="flat", font=("Segoe UI", 10), padx=4, pady=2,
                            highlightthickness=0, cursor="arrow")
        self.feed.pack(fill="both", expand=True, padx=10, pady=(8, 10))
        self.feed.tag_configure("when", foreground=p["slate"])
        self.feed.tag_configure("good", foreground=p["good"])
        self.feed.tag_configure("bad", foreground=p["bad"])
        self.feed.tag_configure("sys", foreground=p["ink"])
        self.feed.configure(state="disabled")
        self._render_feed()

    def _open_advanced(self, index):
        self.nb.select(2)
        self.adv.select(index)

    def _choose(self, val):
        # ⚠ Not while work is running: the choice on screen would then describe a job that is not
        # the one in progress.
        if self.workers:
            self.v_pick_note.set("Stop first to switch to something else.")
            return
        self.mode.set(val)
        self._persist()

    def _paint_tiles(self):
        if not getattr(self, "_tiles", None):
            return
        p, mode = self.p, self.mode.get()
        for val, (frame, title) in self._tiles.items():
            on = val == mode
            frame.configure(highlightbackground=p["lamp"] if on else p["haze"],
                            highlightthickness=2 if on else 1)
            title.configure(fg=p["lamp_text"] if on else p["ink"])
        self.v_pick_note.set("A specific range is chosen under Advanced." if mode == "range" else "")
        self._sync_buttons()

    def _sync_buttons(self):
        """Start and Stop say what they will do, and only one of them is ever live."""
        if not hasattr(self, "start_btn"):
            return
        starting = bool(getattr(self, "_starting", False))
        # review L4: while Start's checks run, Stop is shown and cancels them
        running = bool(self.workers) or bool(self._respawns) or self._armed or starting
        self.start_btn.configure(text=self.START_TEXT.get(self.mode.get(), "Start"),
                                 state="normal" if (self._setup_ok and not running) else "disabled")
        self.stop_btn.configure(state="normal" if running else "disabled")
        if running and not self.stop_btn.winfo_manager():
            self.start_btn.pack_forget()
            self.stop_btn.pack(side="left")
        elif not running and not self.start_btn.winfo_manager():
            self.stop_btn.pack_forget()
            self.start_btn.pack(side="left")

    def _feed(self, text, tag="sys"):
        """One plain sentence about something that HAPPENED, newest first."""
        self._events.append((time.strftime("%H:%M"), text, tag))
        del self._events[:-200]
        self._render_feed()

    def _render_feed(self):
        if not hasattr(self, "feed"):
            return
        f = self.feed
        f.configure(state="normal")
        f.delete("1.0", "end")
        if not self._events:
            f.insert("end", "Nothing yet. What this machine does will be listed here as it happens.",
                     "when")
        for when, text, tag in reversed(self._events[-60:]):
            f.insert("end", f"{when}   ", "when")
            f.insert("end", text + "\n", tag)
        f.configure(state="disabled")

    def _set_bar(self, fraction, busy):
        """A real fraction fills the bar; work with no measurable length gets a moving one."""
        if fraction is not None:
            if self._bar_busy:
                self.bar.stop()
                self._bar_busy = False
            self.bar.configure(mode="determinate")
            self.bar["value"] = int(max(0.0, min(1.0, fraction)) * 1000)
        elif busy:
            if not self._bar_busy:
                self.bar.configure(mode="indeterminate")
                self.bar.start(40)
                self._bar_busy = True
        else:
            if self._bar_busy:
                self.bar.stop()
                self._bar_busy = False
            self.bar.configure(mode="determinate")
            self.bar["value"] = 0

    def _session_line(self):
        parts = [activity.tally(j, n) for j, n in self._landed.items() if n]
        return " · ".join(parts)

    def _home_refresh(self):
        """Say what is true right now. Called on every worker line and once a second."""
        if not hasattr(self, "v_head"):
            return
        self._sync_fix()
        now = time.time()
        if self.workers:
            # the prover leads Home when a folder runs beside it (also_fold), whatever order restarts left them in
            lead = next((w for w in self.workers if w.job == "run"), self.workers[0])
            a = lead.activity
            stopping = any(w.stopping for w in self.workers)
            if stopping:
                self.v_head.set("Stopping…")
                self.v_sub.set("Letting the prover finish cleanly.")
                self._set_bar(a.fraction, busy=not a.waiting)
            elif len(self._session_cards) > 1:
                # ⭐ SEVERAL CARDS, SO ONE LINE EACH. Showing only the first worker would leave a
                # person watching one card and wondering whether the other was doing anything —
                # which is the question this page exists to answer. ⚠ Every card of the session,
                # including one whose worker stopped or is between blocks (cards.session_labels).
                order, live = self._session_cards, self._card_live()
                dead = cards.stopped(order, self._card_notes, live)
                n = len(order) - len(dead)
                verb = {"run": "Proving", "fold": "Folding", "spine": "Anchoring"}[a.job]
                self.v_head.set(f"{verb} on {n} graphics card{'' if n == 1 else 's'}"
                                + (f"  ·  {len(dead)} stopped" if dead else ""))
                self.v_sub.set("\n".join(cards.status_lines(order, live, self._card_notes)))
                # ⚠ The bar is the cards' real positions averaged, and stays a moving bar when
                # none of them has a measurable one. It is never a number made up to fill it.
                fr = [w.activity.fraction for w in self.workers if w.activity.fraction is not None]
                self._set_bar(sum(fr) / len(fr) if fr else None,
                              busy=not all(w.activity.waiting for w in self.workers))
            else:
                self.v_head.set(a.headline)
                self.v_sub.set(a.detail)
                self._set_bar(a.fraction, busy=not a.waiting)
                # a specific range: say how far through it, and let the bar run over the whole range, not reset each
                # block (Xesktop 11-13: on 1,342-2,000 the per-block bar filled and emptied every 32 s and read as
                # stalling)
                rp = a.range_progress
                if rp:
                    done, total = rp
                    self.v_head.set(f"{a.headline}  ·  {done:,} of {total:,} done in {activity.pretty(f'{a.span[0]}-{a.span[1]}')}")
                    self._set_bar(min(1.0, (done + (a.fraction or 0)) / total), busy=not a.waiting)
                # a card newer than the prover's GPU code: say why nothing moves yet (gpuprep)
                if getattr(self, "_gpu_prep", None) and a.job == "run" and not a.pieces and a.block:
                    self.v_head.set(f"{gpuprep.HEADLINE}  ·  {a.headline}")
                    self.v_sub.set(gpuprep.DETAIL)
            bits = [f"Running for {activity.clock(now - min(w.started for w in self.workers))}",
                    f"last heard from the prover {activity.clock(now - max(w.heard for w in self.workers))} ago"]
            if len(self.workers) > 1:
                bits.append(self._crew())
            if self._session_line():
                bits.append(self._session_line() + " this session")
            self.v_meta.set(" · ".join(bits))
            return
        self.v_meta.set((self._session_line() + " this session") if self._session_line() else "")
        if self._armed and not self._respawns:
            self.v_head.set("Waiting for the proving window")
            self.v_sub.set(self._waiting_sentence(now))
            self._set_bar(None, busy=False)
        elif self._respawns:
            # between two blocks (or two folds): the next start is scheduled, so this is not "ready when you are"
            self.v_head.set("Taking the next one…")
            self.v_sub.set("The last one finished; the next starts in a moment. Stop ends the session.")
            self._set_bar(None, busy=True)
            if len(self._session_cards) > 1:
                self.v_sub.set("\n".join(cards.status_lines(self._session_cards, {}, self._card_notes)))
        elif self._diag_running:
            name, t0 = self._diag_running
            title = next((t for n, t, *_ in supervisor.DIAGNOSTICS if n == name), name)
            self.v_head.set("Checking this machine…")
            self.v_sub.set(f"{title}  ·  {activity.clock(now - t0)}")
            self._set_bar(None, busy=True)
        elif getattr(self, "_starting", False):
            # review L8: its own state, not _fixing (which the setup steps own and clear)
            self.v_head.set("Checking before starting…")
            self.v_sub.set("The prover, this PC's graphics cards and the board — a few seconds.")
            self._set_bar(None, busy=True)
        elif getattr(self, "_fixing", None):
            self.v_head.set("Getting ready…")
            self.v_sub.set(self._fixing)
            self._set_bar(None, busy=True)
        elif self._problem:
            fix = self._current_fix()
            self.v_head.set((fix or {}).get("head") or "Stopped — this needs a look")
            # review L6: with several cards, keep a line per card under the reason, so which card stopped and why
            # does not vanish when the last one stops
            self.v_sub.set(self._problem + ("\n" + "\n".join(cards.status_lines(self._session_cards, {}, self._card_notes))
                                            if len(self._session_cards) > 1 else ""))
            self._set_bar(None, busy=False)
        elif not self._steps:
            self.v_head.set("Getting ready…")
            self.v_sub.set("Looking at this machine.")
            self._set_bar(None, busy=True)
        elif not self._setup_ok:
            left = [s for s in self._steps if not s.done]
            self.v_head.set("Almost ready")
            self.v_sub.set(f"{len(left)} thing{'' if len(left) == 1 else 's'} left before you can "
                           f"start — see below.")
            self._set_bar(None, busy=False)
        else:
            job = self.MODE_JOB.get(self.mode.get(), "run")
            self.v_head.set("Ready when you are")
            self.v_sub.set(activity.JOB_BLURBS[job])
            self._set_bar(None, busy=False)

    def _home_tick(self):
        self._home_refresh()
        # ⚠ guarded (review L3): one Tcl error in the panel must not end this once-a-second chain, which keeps Home
        # itself current. Said once in the log, not every second.
        try:
            self._stats_tick()
        except Exception as e:     # noqa: BLE001
            if not getattr(self, "_stats_tick_said", False):
                self._stats_tick_said = True
                self._say(f"[stats] the resource panel failed to update: {e} — proving is not affected")
        self.after(1000, self._home_tick)

    # ── the live resource panel (stats.py) ──────────────────────────────────────────────────────────────────────────
    CHART_W = 240          # the chart's least width; it grows into whatever the readings leave
    ROWS_MIN_W = 380       # the readings' least width, so the chart does not jump about as their text changes
    ROW_H = 22

    def _stats_tick(self):
        """Show the panel and sample while something runs; hide it and stop sampling when nothing does."""
        if not hasattr(self, "stats_box"):
            return
        # ⚠ and between two blocks: the worker exits after each one and the next starts AGAIN_MS later (_respawns),
        # so hiding on "no workers" alone would make the panel blink out and back once per block
        if self.workers or self._respawns:
            if not self.stats_box.winfo_manager():
                self.stats_box.pack(fill="x", padx=10, pady=(0, 6), before=self._pick)
                self._stats_render()
            self._stats_want.set()
            if self._stats_thread is None:
                self._stats_thread = threading.Thread(target=self._stats_loop, daemon=True)
                self._stats_thread.start()
        else:
            self._stats_want.clear()
            if self.stats_box.winfo_manager():
                self.stats_box.pack_forget()

    def _stats_loop(self):
        """Background thread: one sample every stats.POLL_S while wanted. Touches no widget (Tk is main-thread only).

        ⚠ nvidia-smi runs through supervisor._run: it never raises, has a timeout, and (winquiet) opens no console
        window. A slow one only delays the next sample; it cannot block the window or the prover.
        """
        sampler = stats.Sampler(supervisor._run, supervisor.nvidia_smi)
        while True:
            self._stats_want.wait()
            t0 = time.time()
            try:
                s = sampler.sample()
            except Exception:          # noqa: BLE001 - a panel must never break proving
                s = None
            if s is not None:
                self.results.put((self._stats_apply, s))
            time.sleep(max(0.2, stats.POLL_S - (time.time() - t0)))

    def _stats_key(self, w):
        return (w.job, w.index)

    def _stats_gpu(self):
        """Is there a card to measure? On a machine without one (the CPU build), no block gets a "peak GPU memory"
        note at all, rather than "not sampled" on every line. Read from the reader thread too: a plain attribute."""
        return (self._stats_last or {}).get("gpu_state") == stats.GPU_OK

    def _stats_apply(self, s):
        """One sample, on the main thread: feed each prover's block peak, the history, and the panel."""
        self._stats_last = s
        gpus = s.get("gpus") or []
        for w in self.workers:
            if w.job == "run":
                g = stats.gpu_for(w.card, gpus)
                if g:
                    self._peaks.observe(self._stats_key(w), g["used_mb"], g["total_mb"])
        shown = stats.shown_gpus(gpus, [w.card for w in self.workers if w.card])
        fr = [f for f in (stats.frac(g["used_mb"], g["total_mb"]) for g in shown) if f is not None]
        self._stats_hist.add(max(fr) if fr else None, s.get("cpu"))
        if s.get("gpu_state") == stats.GPU_UNAVAILABLE and not self._stats_said:
            self._stats_said = True
            why = " ".join((s.get("gpu_why") or "").split())        # one log line, whatever nvidia-smi printed
            self._say(f"[stats] {stats.UNAVAILABLE_TEXT}" + (f" ({why})" if why else "")
                      + " — proving is not affected; the panel shows processor and memory only")
        self._stats_render()

    def _gpu_name(self, g, n_shown):
        found = getattr(self, "_found_cards", None) or getattr(self, "_last_cards", None) or []
        names = cards.labels(found) if found else {}
        for c in found:
            if c.get("uuid") == g["uuid"]:
                return names.get(c["index"], f"GPU {g['index']}")
        return "Graphics card" if n_shown == 1 else f"GPU {g['index']}"

    def _stats_bar(self, cv, x, y, w, fraction):
        p = self.p
        cv.create_rectangle(x, y, x + w, y + 9, fill=p["haze"], outline="")
        if fraction is not None:
            cv.create_rectangle(x, y, x + max(1, int(w * fraction)), y + 9, outline="",
                                fill=p["bad"] if fraction >= 0.95 else p["lamp"])

    def _stats_render(self):
        if not hasattr(self, "stats_rows") or not self.stats_box.winfo_manager():
            return
        p, cv, s = self.p, self.stats_rows, self._stats_last
        cv.delete("all")
        rows = []                                       # (label, fraction or None, text); False = no bar at all
        if s is None:
            rows.append(("Graphics card", False, "reading…"))
        elif s.get("gpu_state") == stats.GPU_OK and s.get("gpus"):
            pinned = [w.card for w in self.workers if w.card]
            shown = stats.shown_gpus(s["gpus"], pinned)
            for g in shown:
                text = stats.gpu_line(g)
                # this block's peak, for the provers on this card (reset when a block starts: BlockPeaks.start)
                peaks = [self._peaks.peak(self._stats_key(w))[0] for w in self.workers
                         if w.job == "run" and stats.gpu_for(w.card, s["gpus"]) is g]
                peaks = [x for x in peaks if x is not None]
                if peaks:
                    text += f" · peak this block {stats.gb(max(peaks))} GB"
                rows.append((self._gpu_name(g, len(shown)), stats.frac(g["used_mb"], g["total_mb"]), text))
        else:
            rows.append(("Graphics card", False, stats.NO_GPU_TEXT if s.get("gpu_state") == stats.GPU_NONE
                         else stats.UNAVAILABLE_TEXT))
        if s is not None:
            used, total = s.get("ram_used_mb"), s.get("ram_total_mb")
            rows.append(("Memory", stats.frac(used, total),
                         f"{stats.gb(used)} / {stats.gb(total)} GB" if used is not None and total else "unavailable"))
            cpu = s.get("cpu")
            rows.append(("Processor", None if cpu is None else cpu / 100.0,
                         "measuring…" if cpu is None else f"{cpu:.0f}%"))
        # what this window has finished since it opened (hazync#879: under the progress bar alone it was missed)
        rows.append(("This session", False, activity.session_counts(self._landed)))
        cv.configure(height=len(rows) * self.ROW_H + 4)
        bar_w = 140
        # the bars start after the WIDEST label, so a long card name ("RTX PRO 6000 Blackwell Server Edition") is
        # never drawn under its own bar (Xesktop, 20.12.2026); 120 stays the floor so short names keep the old layout
        widest = 0
        for i, (label, _f, _t) in enumerate(rows):
            item = cv.create_text(0, 4 + i * self.ROW_H + 5, text=label, anchor="w", fill=p["slate"],
                                  font=("Segoe UI", 9))
            b = cv.bbox(item)
            widest = max(widest, (b[2] - b[0]) if b else 0)
        bar_x = max(120, widest + 12)
        for i, (label, fraction, text) in enumerate(rows):
            y = 4 + i * self.ROW_H
            if fraction is not False:
                self._stats_bar(cv, bar_x, y + 1, bar_w, fraction)
            cv.create_text(bar_x + bar_w + 10, y + 5, text=text, anchor="w", fill=p["ink"], font=("Segoe UI", 9))
        box = cv.bbox("all")
        want = max(self.ROWS_MIN_W, (box[2] if box else 0) + 4)
        if int(cv.cget("width")) != want:       # only on a change: configure re-fires <Configure> on the chart
            cv.configure(width=want)
        self._stats_chart_render(len(rows) * self.ROW_H + 4)

    def _stats_chart_render(self, height):
        """The last five minutes: GPU memory (fullest card shown) and CPU, both as a share of the whole."""
        p, cv, h = self.p, self.stats_chart, self._stats_hist
        cv.delete("all")
        cv.configure(height=height)
        # the width the layout gave it (grid sticky), never less than CHART_W; before the first layout winfo says 1
        top, w = 14, max(self.CHART_W, cv.winfo_width())
        ch = height - top
        cv.create_rectangle(0, top, w - 1, height - 1, outline=p["haze"])
        any_gpu = any(v is not None for v in h.gpu)
        for vals, colour in ((h.cpu, p["slate"]), (h.gpu, p["lamp"])):
            for seg in stats.spark(vals, w, ch):
                cv.create_line(*[v + (top if i % 2 else 0) for i, v in enumerate(seg)], fill=colour, width=2)
        x = 0
        if any_gpu:
            item = cv.create_text(x, 6, text="GPU memory", anchor="w", fill=p["lamp_text"], font=("Segoe UI", 8))
            x = cv.bbox(item)[2] + 10
        cv.create_text(x, 6, text="CPU", anchor="w", fill=p["slate"], font=("Segoe UI", 8))
        cv.create_text(w - 1, 6, text="last 5 min", anchor="e", fill=p["slate"], font=("Segoe UI", 8))

    def _render_home_setup(self):
        """What is still needed before Start can work, with the button that deals with each."""
        if not hasattr(self, "home_setup"):
            return
        p, box = self.p, self.home_setup
        for w in box.winfo_children():
            w.destroy()
        todo = [s for s in self._steps if not s.done]
        if self._setup_ok or not todo:
            box.pack_forget()
            return
        box.pack(fill="x", padx=10, pady=(0, 6), after=self._hero)
        card = tk.Frame(box, bg=p["mist"], highlightbackground=p["lamp"], highlightthickness=1)
        card.pack(fill="x")
        done = [self.PLAIN_STEPS.get(s.key, (s.title,))[0] for s in self._steps if s.done]
        tk.Label(card, text="BEFORE YOU CAN START" + (f"      ✓ {' · ✓ '.join(done)}" if done else ""),
                 bg=p["mist"], fg=p["slate"], font=("Segoe UI", 9)
                 ).pack(anchor="w", padx=14, pady=(10, 4))
        worker_ok = any(s.key == "worker" and s.done for s in self._steps)
        for s in todo:
            name = self.PLAIN_STEPS.get(s.key, (s.title, ""))[0]
            row = tk.Frame(card, bg=p["mist"])
            row.pack(fill="x", padx=14, pady=(2, 8))
            left = tk.Frame(row, bg=p["mist"])
            left.pack(side="left", fill="x", expand=True)
            tk.Label(left, text=name, bg=p["mist"], fg=p["ink"], anchor="w",
                     font=("Segoe UI", 11, "bold")).pack(anchor="w")
            err = self.fix_errors.get(s.key)
            if s.key == "host":
                say = ("This is the program that does the proving. It is not included yet, so it "
                       "has to be picked by hand: choose the host.exe you downloaded.")
            elif s.key == "identity":
                say = ("Every block you prove is credited to this name, publicly and permanently."
                       if worker_ok else "This can be set once the Hazync client has arrived.")
            else:
                say = "Fetching this for you." if not err else "This could not be fetched."
            tk.Label(left, text=say, bg=p["mist"], fg=p["slate"], anchor="w", justify="left",
                     wraplength=620, font=("Segoe UI", 9)).pack(anchor="w")
            if err:
                tk.Label(left, text=err, bg=p["mist"], fg=p["bad"], anchor="w", justify="left",
                         wraplength=620, font=("Segoe UI", 9)).pack(anchor="w")
            if s.key == "host":
                ttk.Button(row, text="Choose it…", style="Accent.TButton",
                           command=self._choose_host).pack(side="right")
                found = firstrun.find_hosts()
                if found:
                    ttk.Button(row, text=f"Use the one in {Path(found[0]['path']).parent.name}",
                               command=lambda pth=found[0]["path"]: self._use_host(pth)
                               ).pack(side="right", padx=8)
            elif s.key == "identity" and worker_ok:
                ttk.Button(row, text="Use this name", style="Accent.TButton",
                           command=self._set_handle).pack(side="right")
                ttk.Entry(row, textvariable=self.handle_var, width=22).pack(side="right", padx=8)
            elif s.fix and err:
                ttk.Button(row, text="Try again",
                           command=lambda st=s: self._run_fix(st)).pack(side="right")

    # ── advanced: setup ─────────────────────────────────────────────────────────────────────────
    def _tab_setup(self):
        p = self.p
        t = tk.Frame(self.adv, bg=p["fog"])
        self.adv.add(t, text="  Setup  ")

        tk.Label(t, text="Four things, then you can prove.", bg=p["fog"], fg=p["ink"],
                 font=("Segoe UI", 12, "bold")).pack(anchor="w", padx=14, pady=(12, 2))
        tk.Label(t, bg=p["fog"], fg=p["slate"], font=("Segoe UI", 9), justify="left",
                 wraplength=940,
                 text=("Anything with a button, this program will do for you. The prover binary is "
                       "the one download it cannot fetch yet — it is not published as a release "
                       "asset, and GitHub will not serve a build artefact without a login.")
                 ).pack(anchor="w", padx=14, pady=(0, 8))

        self.steps_frame = tk.Frame(t, bg=p["fog"])
        self.steps_frame.pack(fill="x", padx=10)

        row = tk.Frame(t, bg=p["fog"])
        row.pack(fill="x", padx=14, pady=10)
        ttk.Button(row, text="Check again", command=self.rescan).pack(side="left")
        self.v_setup = tk.StringVar(value="checking…")
        tk.Label(row, textvariable=self.v_setup, bg=p["fog"], fg=p["lamp_text"],
                 font=("Segoe UI", 10, "bold")).pack(side="left", padx=12)

        namef = self._card(t, "WHAT SHOULD THE BOARD CALL YOU?")
        namef.pack(fill="x", padx=10, pady=8)
        tk.Label(namef, bg=p["mist"], fg=p["ink"], font=("Segoe UI", 9), justify="left",
                 wraplength=920,
                 text=("Every block you prove is credited to this name, publicly and permanently. "
                       "Without one, the credit goes to a machine-generated label like "
                       "ghost:a1b2c3. The key that signs it lives in your identity folder — back "
                       "that file up, because losing it means losing the credit.")
                 ).pack(anchor="w", padx=12, pady=(2, 6))
        nrow = tk.Frame(namef, bg=p["mist"])
        nrow.pack(anchor="w", padx=12, pady=(0, 10))
        self.handle_var = tk.StringVar(value="")
        ttk.Entry(nrow, textvariable=self.handle_var, width=26).pack(side="left")
        ttk.Button(nrow, text="Use this name", command=self._set_handle).pack(side="left", padx=8)
        self.v_handle = tk.StringVar(value="")
        tk.Label(nrow, textvariable=self.v_handle, bg=p["mist"], fg=p["slate"],
                 font=("Segoe UI", 9)).pack(side="left", padx=8)

    def _render_steps(self, steps):
        p = self.p
        for w in self.steps_frame.winfo_children():
            w.destroy()
        for s in steps:
            card = tk.Frame(self.steps_frame, bg=p["mist"], highlightbackground=p["haze"],
                            highlightthickness=1)
            card.pack(fill="x", pady=3)
            left = tk.Frame(card, bg=p["mist"])
            left.pack(side="left", fill="x", expand=True, padx=12, pady=8)
            tk.Label(left, text=("✓  " if s.done else "•  ") + s.title, bg=p["mist"],
                     fg=p["good"] if s.done else p["ink"],
                     font=("Segoe UI", 10, "bold")).pack(anchor="w")
            tk.Label(left, text=s.detail, bg=p["mist"], fg=p["slate"], font=("Segoe UI", 9),
                     justify="left", wraplength=760).pack(anchor="w")
            if s.manual:
                tk.Label(left, text=s.manual, bg=p["mist"], fg=p["lamp_text"],
                         font=("Segoe UI", 8), justify="left",
                         wraplength=760).pack(anchor="w", pady=(2, 0))
            # ⛔⛔ THE REASON A FIX FAILED MUST APPEAR ON THIS CARD. It used to go only to _say(),
            # which writes to the log pane built in _tab_run -- a DIFFERENT TAB. So pressing
            # "Download it" and having it fail reset this row to "not downloaded yet" with the
            # explanation written somewhere the person was not looking. Reported from a real machine
            # as "it wont download the client", with no error visible anywhere on the screen.
            #
            # ⚠ Every fetch_worker failure path already returns a precise, different sentence --
            # "could not download <url>" vs "saved to <path> but it does not run" -- and all of that
            # care was wasted by showing none of it here.
            err = self.fix_errors.get(s.key)
            if err and not s.done:
                tk.Label(left, text=f"⛔  {err}", bg=p["mist"], fg=p["bad"],
                         font=("Segoe UI", 8), justify="left",
                         wraplength=760).pack(anchor="w", pady=(4, 0))
            if not s.done and s.fix:
                ttk.Button(card, text=s.fix_label or "Fix",
                           command=lambda st=s: self._run_fix(st)).pack(side="right", padx=12)
            if s.key == "host" and not s.done:
                ttk.Button(card, text="Choose host.exe…",
                           command=self._choose_host).pack(side="right", padx=4)
                found = firstrun.find_hosts()
                if found:
                    ttk.Button(card, text=f"Use the one in {Path(found[0]['path']).parent.name}",
                               command=lambda pth=found[0]["path"]: self._use_host(pth)
                               ).pack(side="right", padx=4)

    def rescan(self):
        self.v_setup.set("checking…")
        cfg = self._snapshot()
        threading.Thread(target=self._rescan_thread, args=(cfg,), daemon=True).start()

    def _rescan_thread(self, cfg):
        # ⭐ FIND THE BINARIES BEFORE JUDGING THE SETUP. Pointing a program at a file it could have
        # found itself is the setup step that makes someone give up before they start — and
        # classify_host can tell a CPU build from a CUDA one by its import table, so both slots can
        # be filled without asking. ⚠ Only ever fills what is EMPTY; a deliberate choice stands.
        if not (cfg.get("host") and cfg.get("host_cpu") and cfg.get("host_cuda")):
            try:
                adopted = firstrun.adopt_hosts(cfg)
                if adopted != cfg:
                    cfg = adopted
                    self.results.put((self._apply_adopted, adopted))
            except Exception as e:      # noqa: BLE001 - discovery must never stop the window
                self.results.put((self._say, f"[setup] could not scan for a prover: {e}"))
        steps = firstrun.setup_steps(cfg)
        self.results.put((self._apply_steps, steps))

    def _apply_adopted(self, cfg):
        """Put discovered paths into the fields, on the main thread."""
        for key, var in (("host", self.host_var), ("host_cpu", self.host_cpu_var),
                         ("host_cuda", self.host_cuda_var)):
            if cfg.get(key) and not var.get().strip():
                var.set(cfg[key])
                self._say(f"[setup] found a prover: {cfg[key]}", "sys")
        if cfg.get("build_kind") and not self.build_kind.get():
            self.build_kind.set(cfg["build_kind"])
        self._persist()

    def _apply_steps(self, steps):
        self._render_steps(steps)
        self.v_setup.set(firstrun.summarise(steps))
        for s in steps:
            if s.key == "identity":
                self.v_handle.set(s.detail[:48])
        ok = firstrun.ready(steps)
        self._steps, self._setup_ok = steps, ok
        for s in steps:
            if s.key == "identity" and s.done:
                self._who = "proving as " + s.detail.split("  (key")[0]
                self.v_who.set(self._who)
        self._render_home_setup()
        self._sync_buttons()
        self._home_refresh()
        # ⭐ WHAT THE PROGRAM CAN FETCH, IT FETCHES. One at a time, each tried once per launch: a
        # download that fails says so on its own row with a "Try again", and is not retried in a
        # loop behind the person's back.
        if not ok:
            tried = self.__dict__.setdefault("_auto_fix_tried", set())
            nxt = next((s for s in steps if not s.done and s.fix and s.key not in tried), None)
            if nxt and not getattr(self, "_fixing", None):
                tried.add(nxt.key)
                self._run_fix(nxt)
        # ⚠ Only once setup is READY. Running them against a half-configured machine produces
        # failures that are about the setup, not the machine, and that is the Setup tab's job to say.
        if ok:
            self._auto_diagnostics()

    def _run_fix(self, step):
        self.v_setup.set(f"{step.fix_label or 'fixing'}…")
        self._fixing = self.PLAIN_STEPS.get(step.key, ("", ""))[1] or f"{step.fix_label or 'Fixing'}…"
        self._feed(self._fixing)
        self._home_refresh()

        def go():
            try:
                ok, detail = step.fix()
            except Exception as e:
                ok, detail = False, f"{type(e).__name__}: {e}"
            self.results.put((self._after_fix, (step.key, ok, detail)))
        threading.Thread(target=go, daemon=True).start()

    def _after_fix(self, args):
        key, ok, detail = args
        self._fixing = None
        name = self.PLAIN_STEPS.get(key, (key,))[0]
        self._feed(f"{name}: ready" if ok else f"{name}: could not be fetched — {detail}",
                   "good" if ok else "bad")
        self._say(f"[setup] {key}: {'done' if ok else 'failed'} — {detail}",
                  "proved" if ok else "cuda-error")
        # ⛔ KEEP IT. rescan() rebuilds every card from firstrun.setup_steps(), whose detail for a
        # missing worker is the generic "not downloaded yet" -- so without this the reason the fix
        # just failed is overwritten a few milliseconds after it is produced.
        if ok:
            self.fix_errors.pop(key, None)
        else:
            self.fix_errors[key] = detail
        if ok and key == "worker":
            self.worker_var.set(detail)
        self._persist()
        self.rescan()

    def _choose_host(self):
        p = filedialog.askopenfilename(title="Select host.exe",
                                       filetypes=[("Windows executable", "*.exe"), ("All", "*.*")])
        if p:
            self._use_host(p)

    def _use_host(self, path):
        self.host_var.set(path)
        info = supervisor.classify_prover(path)
        self._say(f"[setup] host: {supervisor.host_kind_sentence(info)}",
                  "proved" if info.get("startable") else "oom")
        self._persist()
        self.rescan()

    def _set_handle(self):
        name = self.handle_var.get().strip()
        if not name:
            messagebox.showinfo("A name", "Type the name you want the board to credit.")
            return
        cfg = self._snapshot()
        self.v_handle.set("setting…")

        def go():
            ok, detail = firstrun.set_handle(cfg["worker"], name, cfg["host"], cfg["identity"],
                                            cfg["coord"])
            self.results.put((self._after_handle, (ok, detail)))
        threading.Thread(target=go, daemon=True).start()

    def _after_handle(self, args):
        ok, detail = args
        self.v_handle.set(detail[:60])
        if ok:
            self.fix_errors.pop("identity", None)
            self._feed(f"Your name on the board is set: {self.handle_var.get().strip()}", "good")
        else:
            self.fix_errors["identity"] = detail
        self._say(f"[setup] name: {detail}", "proved" if ok else "cuda-error")
        self.rescan()

    # ── config ──────────────────────────────────────────────────────────────────────────────────
    def _snapshot(self):
        """Every setting, read on the MAIN thread — Tk variables may not be touched elsewhere."""
        return {"host": self.host_var.get().strip(), "worker": self.worker_var.get().strip(),
                "identity": self.ident_var.get().strip(), "coord": self.coord_var.get().strip(),
                "workers": int(self.nworkers.get()), "seg_po2": self.po2.get().strip(),
                "dark": bool(self.dark.get()), "mode": self.mode.get(),
                "host_cpu": self.host_cpu_var.get().strip(),
                "host_cuda": self.host_cuda_var.get().strip(),
                "build_kind": self.build_kind.get(),
                "force_gpu": bool(self.force_gpu.get()),
                "cards_off": sorted(self.cards_off),
                "also_fold": bool(self.also_fold.get()),
                "gpu_prepared": sorted(set(self.cfg.get("gpu_prepared") or [])),
                "schedule": dict(self.sched),
                "block_times": {k: list(v) for k, v in self.block_times.items()},
                # the app version whose after-an-upgrade prover check has run (_after_upgrade_check)
                "app_version_seen": self.cfg.get("app_version_seen") or ""}

    def _persist(self):
        self.cfg = self._snapshot()
        ok, detail = firstrun.save_config(self.cfg)
        if not ok:
            self._say(f"[setup] {detail}", "oom")

    # ── tab: dashboard ──────────────────────────────────────────────────────────────────────────
    def _tab_board(self):
        """How far the whole project has got: the numbers, and the website's map of every block."""
        p = self.p
        t = tk.Frame(self.nb, bg=p["fog"])
        self.nb.add(t, text="  The board  ")
        self._tab_dash(t)
        self._tab_map(t)

    def _tab_dash(self, t):
        p = self.p

        self.v_proven = tk.StringVar(value="—")
        self.v_folded = tk.StringVar(value="—")
        self.v_anchored = tk.StringVar(value="—")
        self.v_pct = tk.StringVar(value="—")
        grid = tk.Frame(t, bg=p["fog"])
        grid.pack(fill="x", padx=4, pady=10)
        for col, (title, var, note) in enumerate([
                ("PROVEN", self.v_proven, "blocks with a verified proof"),
                ("FOLDED", self.v_folded, "proofs combined into ranges"),
                ("ANCHORED", self.v_anchored, "one receipt back to genesis"),
                ("OF THE CHAIN", self.v_pct, "share of all blocks mined")]):
            c = self._card(grid, title)
            c.grid(row=0, column=col, sticky="nsew", padx=6)
            self._big(c, var).pack(anchor="w", padx=12)
            tk.Label(c, text=note, bg=p["mist"], fg=p["slate"],
                     font=("Segoe UI", 8), wraplength=190,
                     justify="left").pack(anchor="w", padx=12, pady=(0, 10))
            grid.columnconfigure(col, weight=1)

        mid = tk.Frame(t, bg=p["fog"])
        mid.pack(fill="x", padx=4, pady=4)
        self.v_next = tk.StringVar(value="—")
        self.v_folds = tk.StringVar(value="—")
        self.v_contrib = tk.StringVar(value="—")
        for col, (title, var, note) in enumerate([
                ("NEXT BLOCK TO PROVE", self.v_next, "the next one waiting for a prover"),
                ("WAITING TO BE COMBINED", self.v_folds, "pairs of finished proofs"),
                ("PEOPLE PROVING", self.v_contrib, "everyone who has landed a block")]):
            c = self._card(mid, title)
            c.grid(row=0, column=col, sticky="nsew", padx=6)
            tk.Label(c, textvariable=var, bg=p["mist"], fg=p["lamp_text"],
                     font=("Segoe UI", 15, "bold")).pack(anchor="w", padx=12)
            tk.Label(c, text=note, bg=p["mist"], fg=p["slate"],
                     font=("Segoe UI", 8)).pack(anchor="w", padx=12, pady=(0, 10))
            mid.columnconfigure(col, weight=1)

    # ── the block map: the website's, not a copy ────────────────────────────────────────────────
    # ⛔ 11-13 (owner): the window drew its own condensed map (one square per range of blocks, scaled to fit), and it
    # read as a worse copy of hazync.org's. The site's map is the one people know: every block, zoom, search, a
    # square's proofs. So the window opens that, and for its user, the map filtered to their own blocks
    # (/block-map/?prover=<name>, web #53).
    MAP_URL = "https://hazync.org/block-map/"

    def _tab_map(self, t):
        p = self.p
        box = self._card(t, "THE BLOCK MAP")
        box.pack(fill="x", padx=10, pady=(4, 10))
        tk.Label(box, text="Every block of Bitcoin's history, one square each, and how far each has got. "
                           "It opens on hazync.org in your browser.",
                 bg=p["mist"], fg=p["slate"], font=("Segoe UI", 9), wraplength=700,
                 justify="left").pack(anchor="w", padx=12, pady=(0, 8))
        row = tk.Frame(box, bg=p["mist"])
        row.pack(anchor="w", padx=12, pady=(0, 12))
        ttk.Button(row, text="Open the block map", command=self._open_map).pack(side="left")
        ttk.Button(row, text="Show my blocks on the map", style="Quiet.TButton",
                   command=lambda: self._open_map(mine=True)).pack(side="left", padx=8)

    def _my_handle(self):
        """The name this key proves under, from the setup check (None when not named yet)."""
        for s in getattr(self, "_steps", None) or []:
            if getattr(s, "key", None) == "identity" and s.done:
                return s.detail.split("  (key")[0].strip() or None
        return None

    def map_link(self, mine=False):
        if not mine:
            return self.MAP_URL
        name = self._my_handle()
        if not name:
            return None
        from urllib.parse import quote
        return f"{self.MAP_URL}?prover={quote(name)}"

    def _open_map(self, mine=False):
        url = self.map_link(mine)
        if url is None:
            messagebox.showinfo("No name yet", "Your blocks are found by the name you prove under, and none is set "
                                               "yet. Press Start and it asks for one.")
            return
        import webbrowser
        webbrowser.open(url)

    # ── tab: run ────────────────────────────────────────────────────────────────────────────────
    def _tab_run(self):
        p = self.p
        t = tk.Frame(self.adv, bg=p["fog"])
        self.adv.add(t, text="  Options  ")

        box = self._card(t, "WHAT TO WORK ON")
        box.pack(fill="x", padx=10, pady=10)
        # ⛔ NO "pick any open block" OPTION, DELIBERATELY. The coordinator owns allocation: it hands
        # out work and tracks claims, and /api/blockstatus deliberately excludes claims because
        # "they change by the second". Letting a user choose an arbitrary open block would hand out
        # work someone else already holds.
        for val, label, note in [
            ("auto", "Prove — the coordinator chooses the block  (recommended)",
             "asks for the next block that needs proving, proves it, and sends the proof in"),
            ("range", "Prove a specific range",
             "only if you were asked to — the coordinator still has to agree you may take it"),
            ("spine", "Anchor — join finished proofs onto the chain",
             "the one job that must be done in order, one step at a time; light work"),
            ("fold", "Fold — combine finished proofs",
             "two adjacent proofs become one; this is what anchoring is fed by"),
        ]:
            ttk.Radiobutton(box, text=label, value=val, variable=self.mode).pack(anchor="w", padx=14)
            tk.Label(box, text=note, bg=p["mist"], fg=p["slate"],
                     font=("Segoe UI", 8)).pack(anchor="w", padx=36, pady=(0, 6))
        rowr = tk.Frame(box, bg=p["mist"])
        rowr.pack(anchor="w", padx=36, pady=(0, 10))
        tk.Label(rowr, text="range", bg=p["mist"], fg=p["slate"]).pack(side="left")
        self.range_var = tk.StringVar(value="")
        ttk.Entry(rowr, textvariable=self.range_var, width=18).pack(side="left", padx=6)
        tk.Label(rowr, text="e.g. 142141 or 142141-142150", bg=p["mist"], fg=p["slate"],
                 font=("Segoe UI", 8)).pack(side="left")

        ctrl = self._card(t, "HOW")
        ctrl.pack(fill="x", padx=10, pady=4)
        row = tk.Frame(ctrl, bg=p["mist"])
        row.pack(anchor="w", padx=14, pady=10)
        tk.Label(row, text="workers", bg=p["mist"], fg=p["ink"]).pack(side="left")
        self.nworkers = tk.IntVar(value=int(self.cfg.get("workers") or 1))
        ttk.Spinbox(row, from_=1, to=8, width=4, textvariable=self.nworkers).pack(side="left", padx=6)
        tk.Label(row, text="segment size (HAZYNC_SEG_PO2)", bg=p["mist"], fg=p["ink"]
                 ).pack(side="left", padx=(16, 4))
        # ⭐ A LIST, NOT A TEXT BOX (owner, 11-13). self.po2 stays the stored value ("" = automatic,
        # else the number); the list shows words and writes the number underneath. A value the list
        # doesn't name (an old hand-typed one) is shown as it is, not lost.
        self.po2 = tk.StringVar(value=str(self.cfg.get("seg_po2") or "").strip())
        self.po2_label = tk.StringVar()
        pick = ttk.Combobox(row, textvariable=self.po2_label, state="readonly", width=52,
                            values=[lab for _, lab in SEG_CHOICES])
        pick.pack(side="left")

        def chosen(_e=None):
            self.po2.set(dict((lab, v) for v, lab in SEG_CHOICES).get(self.po2_label.get(), ""))
            self._persist()

        def shown(*_):
            v = self.po2.get().strip()
            self.po2_label.set(dict(SEG_CHOICES).get(v, f"{v} (set by hand)"))
        pick.bind("<<ComboboxSelected>>", chosen)
        self.po2.trace_add("write", shown)
        shown()
        tk.Label(row, text="lower uses less graphics memory", bg=p["mist"],
                 fg=p["slate"], font=("Segoe UI", 8)).pack(side="left", padx=6)
        # ⭐ WHICH CARDS TO USE, one tick box each; see _show_cards. Empty, and so invisible, on a
        # machine with fewer than two cards that can prove.
        self.cards_off = set(self.cfg.get("cards_off") or [])
        self._card_vars = {}
        self.cards_box = tk.Frame(ctrl, bg=p["mist"])
        self.cards_box.pack(anchor="w", fill="x", padx=14, pady=(0, 6))
        self._load_cards()
        tk.Label(ctrl, text="Start and Stop are on the Home page.", bg=p["mist"], fg=p["slate"],
                 font=("Segoe UI", 8)).pack(anchor="w", padx=14, pady=(0, 8))

        diag = self._card(t, "TEST THIS MACHINE  (no claims are made, nothing is submitted)")
        diag.pack(fill="x", padx=10, pady=4)
        tk.Label(diag, bg=p["mist"], fg=p["slate"], font=("Segoe UI", 8), justify="left",
                 wraplength=920,
                 text=("Run these before proving for real. They use only the block-170 fixtures "
                       "built into the prover — no network, no coordinator, and no block is "
                       "claimed, so nothing here can hold anyone else up.")
                 ).pack(anchor="w", padx=12, pady=(2, 6))
        # ⭐ ONE ROW PER CHECK, EACH WITH ITS OWN RESULT. A single shared status line showed only
        # whichever check ran last, so three results collapsed into one and the earlier two looked
        # as though they had never been run.
        self.diag_btns, self.diag_vars = {}, {}
        for name, title, note, _timeout, auto in supervisor.DIAGNOSTICS:
            drow = tk.Frame(diag, bg=p["mist"])
            drow.pack(fill="x", anchor="w", padx=12, pady=(0, 4))
            btn = ttk.Button(drow, text=title, width=24,
                             command=lambda n=name: self._diagnose(n))
            btn.pack(side="left", padx=(0, 10))
            self.diag_btns[name] = btn
            var = tk.StringVar(value="runs automatically" if auto else "not run — press when ready")
            self.diag_vars[name] = var
            tk.Label(drow, textvariable=var, bg=p["mist"], fg=p["slate"],
                     font=("Segoe UI", 9), justify="left", wraplength=700, anchor="w"
                     ).pack(side="left", fill="x", expand=True)
        self.v_diag = tk.StringVar(value="")
        tk.Label(diag, textvariable=self.v_diag, bg=p["mist"], fg=p["ink"],
                 font=("Segoe UI", 9), justify="left", wraplength=920
                 ).pack(anchor="w", padx=12, pady=(4, 10))


    def _import_key(self):
        """Bring an existing signing key onto this machine."""
        path = filedialog.askopenfilename(
            title="Select key.hex from the machine that already has your identity",
            filetypes=[("Signing key", "*.hex"), ("All files", "*.*")])
        if not path:
            return
        ok, msg = firstrun.import_identity(path, self.ident_var.get() or None)
        self.v_key.set(("\u2713 " if ok else "\u26d4 ") + msg)
        self._say(f"[identity] {'imported' if ok else 'refused'} — {msg}",
                  "proved" if ok else "cuda-error")
        if ok:
            self.rescan()

    def _backup_key(self):
        """⚠ Copy the signing key somewhere safe. Losing it means losing every block's credit."""
        path = filedialog.asksaveasfilename(
            title="Save a copy of your signing key", initialfile="hazync-key.hex",
            defaultextension=".hex", filetypes=[("Signing key", "*.hex")])
        if not path:
            return
        ok, msg = firstrun.backup_identity(path, self.ident_var.get() or None)
        self.v_key.set(("\u2713 " if ok else "\u26d4 ") + msg)

    def _update_app(self):
        """Pull the newest version of this program, from inside it."""
        self.v_update.set("checking\u2026")

        def go():
            ok, msg = firstrun.app_update()
            self.results.put((self._after_update, (ok, msg)))
        threading.Thread(target=go, daemon=True).start()

    def _after_update(self, args):
        ok, msg = args
        self.v_update.set(("\u2713 " if ok else "\u26d4 ") + msg)
        self._say(f"[update] {msg}", "proved" if ok else "cuda-error")

    def _apply_recommended(self):
        """Set this machine up from what the card actually is.

        ⛔ THE POINT IS THAT NOBODY SHOULD HAVE TO KNOW ANY OF THIS. Which of two host binaries,
        whether this GPU is eligible at all, and what segment size fits its VRAM are answerable
        from nvidia-smi in under a second — and every one of them was previously learned by hitting
        it as a failure.
        """
        # ⛔ IT DOES THE LOOKING TOO. Driven headlessly 2026-10-05, this ran before the background
        # scan had finished and answered "choose the CPU build above and it will be used" — a
        # button called "Work it out for me" telling someone to work it out themselves. Reading
        # nvidia-smi and scanning for binaries are both I/O, so both happen off the main thread.
        self.v_build.set("looking at this machine\u2026")
        cfg = self._snapshot()

        def go():
            rec = supervisor.recommend()
            found = {}
            try:
                found = firstrun.adopt_hosts(cfg)
            except Exception as e:      # noqa: BLE001 - a failed scan must not lose the advice
                found = {"_error": str(e)}
            self.results.put((self._after_recommend, (rec, found)))
        threading.Thread(target=go, daemon=True).start()

    def _after_recommend(self, args):
        rec, found = args
        want = rec["build"]
        for key, var in (("host_cpu", self.host_cpu_var), ("host_cuda", self.host_cuda_var)):
            if found.get(key) and not var.get().strip():
                var.set(found[key])
        self._say(f"[setup] recommended: the {want.upper()} build — {rec['why']}", "sys")
        if rec.get("seg_po2"):
            self.po2.set(str(rec["seg_po2"]))
        have = (self.host_cpu_var if want == "cpu" else self.host_cuda_var).get().strip()
        if have:
            self.build_kind.set(want)
            self._use_build()
            self.v_build.set(rec["why"])
        else:
            # ⚠ Only now is "I could not find one" true, and it says what to get rather than just
            # which box to fill in.
            which = "hazync-host-windows-x86_64-" + ("cpu" if want == "cpu" else "cuda")
            self.v_build.set(rec["why"] + f"  \u2014 no {want.upper()} build found on this machine. "
                                          f"Download the `{which}` artifact and press Browse.")

    def _pick_build(self, kind):
        """Choose a prover for one slot, and CHECK it is the build that slot is for.

        ⛔ The two binaries are both called host.exe and both ~251 MB on this project, so a person
        cannot tell them apart in a file dialog — measured: two sat side by side differing by 1,024
        bytes. classify_host reads the import table, so it can say which is which; silently
        accepting a CUDA build as "the CPU one" would send someone back to the abort they were
        trying to escape.
        """
        path = filedialog.askopenfilename(title=f"Select the {kind.upper()} host.exe",
                                          filetypes=[("host.exe", "host*.exe"), ("All", "*.*")])
        if not path:
            return
        info = supervisor.classify_prover(path)
        got = info.get("kind", "unknown")
        (self.host_cpu_var if kind == "cpu" else self.host_cuda_var).set(path)
        if got != kind and got != "unknown":
            self.v_build.set(f"⚠ that looks like the {got.upper()} build, not {kind.upper()} — "
                             f"{supervisor.host_kind_sentence(info)}")
        else:
            self.v_build.set(supervisor.host_kind_sentence(info))
        self.build_kind.set(kind)
        self._use_build()

    def _use_build(self):
        """Make the selected slot the active prover."""
        kind = self.build_kind.get()
        path = (self.host_cpu_var if kind == "cpu" else self.host_cuda_var).get().strip()
        if not path:
            self.v_build.set(f"no {kind.upper()} build chosen yet — press Browse")
            return
        # ⚠ REFRESH THE LINE, DO NOT LEAVE THE LAST ONE. Selecting a slot before filling it set
        # "no CUDA build chosen yet" and nothing ever cleared it, so a correctly configured row sat
        # under a message saying it was not configured — seen on a real machine.
        info = supervisor.classify_prover(path)
        self.v_build.set(supervisor.host_kind_sentence(info))
        self.host_var.set(path)
        # ⚠ Changing the prover invalidates every check that was about the PREVIOUS binary, so they
        # are run again rather than left on screen describing a file that is no longer in use.
        self._auto_diag_done = False
        for k, var in getattr(self, "diag_vars", {}).items():
            var.set("not run for this prover yet")
        self._say(f"[setup] prover: using the {kind.upper()} build — {path}", "sys")
        self._persist()
        self.rescan()

    # ── diagnostics ─────────────────────────────────────────────────────────────────────────────
    def _diagnose(self, name, auto=False, then=None):
        """Run one diagnostic. `auto` = started by the program, so never interrupt with a dialog."""
        host = self.host_var.get().strip()
        po2 = self.po2.get().strip()
        if not host:
            # ⛔ A messagebox from the startup path would be a modal nobody asked for, on a window
            # that has only just opened, about a step the Setup tab is already reporting.
            if not auto:
                messagebox.showinfo("No prover", "Choose the prover program on the Home page first.")
            return
        title = next((t for n, t, *_ in supervisor.DIAGNOSTICS if n == name), name)
        timeout = next((d[3] for d in supervisor.DIAGNOSTICS if d[0] == name), 600)
        for b_ in self.diag_btns.values():
            b_.configure(state="disabled")
        self._diag_running = (name, time.time())
        self.diag_vars[name].set("running…")
        self.v_diag.set(f"{title}  — running…")
        self._say(f"[test] {name}: started", "sys")
        self._home_refresh()
        self._tick_diag()

        coord = self.coord_var.get().strip() or api.DEFAULT_COORD   # read here: a Tk variable is not read off-thread
        worker, ident, coord_set = self.worker_var.get().strip(), self.ident_var.get() or None, self.coord_var.get().strip()

        def go():
            # every check runs the host the way a worker does: with hzengine.exe and its keys (engine_env). A bare
            # os.environ made `method-id` fail on every engine install ("set HAZYNC_ENGINE=..."), v1.0.1 on Xesktop.
            env = supervisor.engine_env(host)
            if name == "selftest":
                # the client's own selftest: the same environment a worker runs with (host, identity, board)
                env = supervisor.worker_env(host, worker, ident, None, coord_url=coord_set or None)
            if po2:
                env["HAZYNC_SEG_PO2"] = po2
            # ⚠ The prover forces RISC0_PROVER=local when unset; leave it alone rather than
            # second-guessing which backend it should pick.
            # ⛔ STREAMED. _run hands everything back only when the process EXITS, which for a
            # 2,875 s prove is forty minutes of a window saying "running…" and nothing else —
            # reported from a real machine as "there isn't any form of progress being shown".
            rc, out = supervisor.run_stream(
                supervisor.diagnostic_command(host, name, worker, sys.executable),
                env=env, timeout=timeout,
                on_line=lambda l: self.results.put((self._diag_line, l)))
            # method-id is judged against the board's image when the board answers (supervisor.board_method_id)
            board = (supervisor.board_image(coord) if name == "method-id" else (None, ""))
            # a wrong image: say which prover, which image, and the fix that works (stale_prover_advice; it runs the
            # installed prover, so here, off the Tk thread)
            advice = None
            if name == "method-id":
                m = supervisor.HEX64.search(out or "")
                if m:
                    kind = "cpu" if supervisor.classify_prover(host).get("kind") == "cpu" else "cuda"
                    advice = supervisor.stale_prover_advice(host, m.group(0), board[0], kind=kind)
            self.results.put((self._after_diag, (name, title, rc, out, then, board, advice)))
        threading.Thread(target=go, daemon=True).start()

    def _diag_line(self, line):
        """One line of live output from a running check."""
        self._say(f"    {line[:200]}", supervisor.interesting_line(line) or "sys")

    def _tick_diag(self):
        """Keep an elapsed count on the running row.

        ⚠ A long job that prints nothing for minutes is indistinguishable from a hung one, and the
        honest reading of a frozen window is "it broke". The clock moving is the cheapest possible
        proof that it has not.
        """
        if not getattr(self, "_diag_running", None):
            return
        name, t0 = self._diag_running
        secs = int(time.time() - t0)
        self.diag_vars[name].set(f"running… {secs // 60}m {secs % 60:02d}s")
        self.after(1000, self._tick_diag)

    def _after_diag(self, args):
        name, title, rc, out, then, board, advice = args
        elapsed = int(time.time() - self._diag_running[1]) if getattr(self, "_diag_running", None) else 0
        self._diag_running = None
        ok, verdict = supervisor.diagnostic_verdict(name, rc, out, board_id=board[0], board_why=board[1],
                                                    canonical=supervisor.canonical_image(self.host_var.get().strip()))
        verdict = f"{verdict}  ({elapsed // 60}m {elapsed % 60:02d}s)" if elapsed else verdict
        self.diag_vars[name].set(f"{'PASSED' if ok else 'FAILED'}: {verdict}")
        self.v_diag.set(f"{title}  —  {'PASSED' if ok else 'FAILED'}: {verdict}")
        self._say(f"[test] {name}: {'passed' if ok else 'FAILED'} — {verdict}",
                  "proved" if ok else "cuda-error")
        self._feed(f"Check {'passed' if ok else 'FAILED'}: {title}"
                   + ("" if ok else f" — {verdict}"), "good" if ok else "bad")
        # the worker is checked with it (a file read, no process): an old one cannot read the board's input files
        wadv = supervisor.stale_worker_advice(self.worker_var.get().strip()) if name == "method-id" else None
        if wadv:
            self._feed(f"Check FAILED: is the Hazync client current? - {wadv['text']}", "bad")
        if not ok or wadv:
            if wadv and (ok or advice):
                advice = supervisor.merge_advice(advice, wadv)     # one card, one fix for both
                self._problem = advice["text"]
            elif wadv:
                # the prover failed in a way with no advice (it would not run, ...): say both, offer the worker's fix
                self._problem = (supervisor.explain(out) or f"{title} — {verdict}") + " " + wadv["text"]
                advice = wadv
            else:
                self._problem = (advice["text"] if advice else None) or supervisor.explain(out) or f"{title} — {verdict}"
            if advice:
                self._set_fix(advice)
        self._home_refresh()
        # ⚠ The output was already streamed into the log line by line, so repeating the tail here
        # would print everything twice. Only the explanation is added below.
        if not ok:
            why = advice["text"] if advice else supervisor.explain(out)
            if why:
                self._say(f"  ⇒ {why}", "oom")
        for b_ in self.diag_btns.values():
            b_.configure(state="normal")
        # ⚠ The chain is advanced from HERE, on the main thread, not from the worker thread that ran
        # the check — self.after() and every widget call are Tk calls, and Tk is main-thread only.
        if then:
            then()

    # ⭐ THE CHEAP CHECKS RUN THEMSELVES. Pressing two buttons in a fixed order before every session
    # is work the program can do, and a person who does not press them gets no answer at all rather
    # than a wrong one. Only the ones flagged auto= in supervisor.DIAGNOSTICS run here: the third
    # takes 2,875 s on four CPU cores, and starting that uninvited would pin the machine for the
    # better part of an hour.
    def _auto_diagnostics(self):
        # after an upgrade, the remembered prover may be about to be replaced (_after_upgrade_check): check that one
        if self._auto_diag_done or not self.host_var.get().strip() or self._upgrade_pending:
            return
        self._auto_diag_done = True
        queue_ = list(supervisor.AUTO_DIAGNOSTICS)

        def step():
            if not queue_:
                return
            nxt = queue_.pop(0)
            # ⚠ Sequential, not parallel: both drive the same binary and the same GPU, and two at
            # once would make a timing-sensitive check answer about a machine under load.
            self._diagnose(nxt, auto=True, then=step)
        step()


    # ── tab: the technical log ──────────────────────────────────────────────────────────────────
    # ⛔ ITS OWN TAB (Xesktop, 11-13: "nothing shows on technical log, it's blank"). It was the last
    # card on "Options and log", a tab that needs ~1,124 px; on an ordinary window the log was pushed
    # below the bottom edge and never drawn, though every line was in it. A tab of its own always
    # has the whole window. test_log_visible.py checks it is drawn and tall.
    LOG_TAB = 3

    def _tab_log(self):
        p = self.p
        t = tk.Frame(self.adv, bg=p["fog"])
        self.adv.add(t, text="  Technical log  ")
        logf = self._card(t, "THE TECHNICAL LOG")
        logf.pack(fill="both", expand=True, padx=10, pady=10)
        self.log = tk.Text(logf, wrap="word", bg=p["fog"], fg=p["ink"],
                           insertbackground=p["ink"], relief="flat")
        self.log.pack(side="left", fill="both", expand=True, padx=(10, 0), pady=8)
        sb = ttk.Scrollbar(logf, command=self.log.yview)
        sb.pack(side="right", fill="y", pady=8)
        self.log.configure(yscrollcommand=sb.set, state="disabled")
        for tag, key in (("cuda-error", "bad"), ("abort", "bad"), ("oom", "lamp_text"),
                         ("proved", "good"), ("accepted", "good"), ("claimed", "lamp_text"),
                         ("sys", "slate"), ("when", "slate")):
            self.log.tag_configure(tag, foreground=p[key])

    # ── tab: settings ───────────────────────────────────────────────────────────────────────────
    def _tab_settings(self):
        p = self.p
        t = tk.Frame(self.adv, bg=p["fog"])
        self.adv.add(t, text="  Settings  ")

        paths = self._card(t, "WHERE THINGS ARE")
        paths.pack(fill="x", padx=10, pady=10)
        # ⚠ Saved values first, then a guess — so a path chosen once is never asked for again.
        c = self.cfg
        self.host_var = tk.StringVar(value=c.get("host") or self._guess("host.exe"))
        # ⭐ TWO PROVERS, REMEMBERED SEPARATELY. A machine that can run CUDA at all still needs the
        # CPU build when the GPU is below sppark's floor (hazync#631), so switching between them is
        # a normal thing to do — not a reason to go and find a path again. Re-typing one is how a
        # person ends up proving with whichever binary happened to be in the box.
        self.host_cpu_var = tk.StringVar(value=c.get("host_cpu") or "")
        self.host_cuda_var = tk.StringVar(value=c.get("host_cuda") or "")
        self.worker_var = tk.StringVar(value=c.get("worker") or self._guess("hazync-worker"))
        self.ident_var = tk.StringVar(value=c.get("identity") or str(firstrun.hazync_home()))
        self.coord_var = tk.StringVar(value=c.get("coord") or api.DEFAULT_COORD)
        inner = tk.Frame(paths, bg=p["mist"])
        inner.pack(fill="x", padx=12, pady=8)
        for r, (label, var, kind) in enumerate([
                ("host.exe (the prover)", self.host_var, "file"),
                ("hazync-worker (the client)", self.worker_var, "file"),
                ("identity folder (your key)", self.ident_var, "dir"),
                ("coordinator", self.coord_var, None)]):
            tk.Label(inner, text=label, bg=p["mist"], fg=p["ink"], width=26,
                     anchor="w").grid(row=r, column=0, sticky="w", pady=3)
            ttk.Entry(inner, textvariable=var, width=74).grid(row=r, column=1, sticky="we", pady=3)
            if kind:
                ttk.Button(inner, text="Browse…",
                           command=lambda v=var, d=(kind == "dir"): self._browse(v, d)
                           ).grid(row=r, column=2, padx=6)
        inner.columnconfigure(1, weight=1)

        build = self._card(t, "WHICH PROVER TO USE")
        build.pack(fill="x", padx=10, pady=4)
        tk.Label(build, justify="left", wraplength=920, bg=p["mist"], fg=p["ink"],
                 font=("Segoe UI", 9),
                 text=("Keep both and switch. The GPU build only works on a card sppark will "
                       "accept — compute capability 7.0 or newer; an older card is rejected with "
                       "\u201cno CUDA-capable device is detected\u201d however much VRAM it has. "
                       "The CPU build works anywhere and is slow.")
                 ).pack(anchor="w", padx=12, pady=(2, 6))
        bi = tk.Frame(build, bg=p["mist"])
        bi.pack(fill="x", padx=12, pady=(0, 10))
        self.build_kind = tk.StringVar(value=c.get("build_kind") or "")
        for r, (kind, label, var) in enumerate([
                ("cpu", "CPU build  (always works)", self.host_cpu_var),
                ("cuda", "GPU build  (CUDA)", self.host_cuda_var)]):
            ttk.Radiobutton(bi, text=label, value=kind, variable=self.build_kind,
                            command=self._use_build).grid(row=r, column=0, sticky="w", pady=3)
            ttk.Entry(bi, textvariable=var, width=62).grid(row=r, column=1, sticky="we", padx=8)
            ttk.Button(bi, text="Browse\u2026",
                       command=lambda k=kind: self._pick_build(k)).grid(row=r, column=2)
        # ⚠ OPT-IN, AND HONEST ABOUT WHAT IT IS. sppark refuses cards below compute 7.0 outright,
        # so an older card never gets as far as trying. We have ONE measurement of lowering that
        # floor -- a GTX 1050 Ti, which is then accepted and still cannot be driven (hazync#631) --
        # and nothing at all about other older cards. Without this nobody can find out whether
        # theirs works, because the env var is invisible to anyone who has not read sppark.
        # ⛔ Not automatic: for a Pascal card this REPLACES a clean "too old, use the CPU build"
        # with a deeper and more confusing failure, so it has to be a choice someone makes.
        self.force_gpu = tk.BooleanVar(value=bool(c.get("force_gpu")))
        # ⚠ Ticking this changes which cards can be chosen, so the list under Options is redrawn:
        # an old card that is about to be given a worker must be one a person can untick.
        ttk.Checkbutton(bi, variable=self.force_gpu,
                        command=lambda: self._show_cards(getattr(self, "_found_cards", [])),
                        text="Try my GPU even if it is below the supported floor "
                             "\u2014 proved on one GTX 1050 Ti; other older cards unproven (hazync#727)"
                        ).grid(row=2, column=0, columnspan=3, sticky="w", pady=(6, 0))
        bi.columnconfigure(1, weight=1)
        ttk.Button(build, text="Work it out for me", style="Accent.TButton",
                   command=self._apply_recommended).pack(anchor="w", padx=12, pady=(6, 2))
        self.v_build = tk.StringVar(value="")
        tk.Label(build, textvariable=self.v_build, bg=p["mist"], fg=p["slate"],
                 font=("Segoe UI", 9), justify="left", wraplength=920
                 ).pack(anchor="w", padx=12, pady=(0, 8))

        ident = self._card(t, "YOUR IDENTITY")
        ident.pack(fill="x", padx=10, pady=4)
        tk.Label(ident, justify="left", wraplength=920, bg=p["mist"], fg=p["ink"],
                 font=("Segoe UI", 9),
                 text=("Every block you prove is signed with a key in the identity folder, and the "
                       "board credits that key's handle. Keep it — losing it means losing the "
                       "credit for everything you have proved. `hazync-worker rotate` moves your "
                       "proved blocks to a new key if you need to replace it.")
                 ).pack(anchor="w", padx=12, pady=(4, 6))
        idrow = tk.Frame(ident, bg=p["mist"])
        idrow.pack(anchor="w", padx=12, pady=(0, 10))
        ttk.Button(idrow, text="Show my identity", style="Quiet.TButton",
                   command=self._show_identity).pack(side="left")
        ttk.Button(idrow, text="Import a key\u2026", style="Quiet.TButton",
                   command=self._import_key).pack(side="left", padx=(8, 0))
        ttk.Button(idrow, text="Back it up\u2026", style="Quiet.TButton",
                   command=self._backup_key).pack(side="left", padx=(8, 0))
        self.v_key = tk.StringVar(value="")
        tk.Label(ident, textvariable=self.v_key, bg=p["mist"], fg=p["slate"],
                 font=("Segoe UI", 9), justify="left", wraplength=900
                 ).pack(anchor="w", padx=12, pady=(0, 6))
        self.v_ident = tk.StringVar(value="not checked")
        tk.Label(idrow, textvariable=self.v_ident, bg=p["mist"], fg=p["lamp_text"],
                 font=("Consolas", 9)).pack(side="left", padx=10)

        upd = self._card(t, "THIS PROGRAM")
        upd.pack(fill="x", padx=10, pady=4)
        urow = tk.Frame(upd, bg=p["mist"])
        urow.pack(anchor="w", padx=12, pady=(4, 2))
        ttk.Button(urow, text="Update Hazync", style="Quiet.TButton",
                   command=self._update_app).pack(side="left", padx=(0, 10))
        self.v_update = tk.StringVar(value="")
        tk.Label(urow, textvariable=self.v_update, bg=p["mist"], fg=p["slate"],
                 font=("Segoe UI", 9), justify="left", wraplength=780).pack(side="left")
        tk.Label(upd, bg=p["mist"], fg=p["slate"], font=("Segoe UI", 9), justify="left",
                 wraplength=900,
                 text=("Pulls the newest version from GitHub. Close and reopen afterwards \u2014 a "
                       "running program keeps the code it started with.")
                 ).pack(anchor="w", padx=12, pady=(0, 8))

        chk = self._card(t, "CHECKS")
        chk.pack(fill="both", expand=True, padx=10, pady=8)
        crow = tk.Frame(chk, bg=p["mist"])
        crow.pack(anchor="w", padx=12, pady=8)
        ttk.Button(crow, text="Run checks", command=self._run_checks).pack(side="left")
        self.verdict = tk.Label(crow, text="not checked yet", bg=p["mist"], fg=p["ink"],
                                font=("Segoe UI", 10, "bold"))
        self.verdict.pack(side="left", padx=12)
        self.checks_box = tk.Text(chk, height=9, wrap="word", bg=p["fog"], fg=p["ink"],
                                  relief="flat")
        self.checks_box.pack(fill="both", expand=True, padx=12, pady=(0, 10))
        self.checks_box.configure(state="disabled")

    def _guess(self, name):
        here = Path(__file__).resolve().parent
        for base in (here, Path.cwd(), Path.home() / "Downloads", Path.home()):
            for sub in ("", "hazync-host-windows-x86_64-cuda", "hazync-host-windows-x86_64-cpu"):
                cand = base / sub / name if sub else base / name
                if cand.is_file():
                    return str(cand)
        return ""

    def _browse(self, var, want_dir):
        p = filedialog.askdirectory() if want_dir else filedialog.askopenfilename()
        if p:
            var.set(p)

    # ── data ────────────────────────────────────────────────────────────────────────────────────
    def refresh(self):
        # ⛔⛔ READ EVERY Tk VARIABLE HERE, ON THE MAIN THREAD. `StringVar.get()` from a worker
        # thread raises "RuntimeError: main thread is not in main loop" — intermittently, because
        # it depends on what the interpreter is doing when the thread happens to run. Caught by
        # actually running the window, not by reading the code.
        self.status.configure(text="refreshing from the coordinator…")
        coord = self.coord_var.get().strip() or api.DEFAULT_COORD
        threading.Thread(target=self._refresh_thread, args=(coord,), daemon=True).start()

    def _refresh_thread(self, coord):
        out = {}
        try:
            out["prog"], out["claims"] = api.board(coord)
            out["meta"], out["runs"] = api.block_status(coord)
        except api.ApiError as e:
            out["err"] = str(e)
        except Exception as e:            # ⚠ anything else, or the thread dies with no trace at all
            out["err"] = f"{type(e).__name__}: {e}"
        # ⛔ THE BOARD IS SHOWN NOW, NOT AFTER THE EXTRAS. The two calls below are decoration — one
        # number each — and /api/pick was measured at 0.4 to 7.1 s on the coordinator itself
        # (2026-10-09). Waiting for them held the totals and the whole block map, which had arrived
        # in half a second, behind "refreshing…" for as long as the slowest took.
        self.results.put((self._apply, out))
        if "err" in out:
            return
        extra = {}
        for key, path in (("pick", "/api/pick"), ("fold", "/api/foldable?limit=1")):
            try:
                extra[key] = api.fetch(path, coord)
            except Exception:             # noqa: BLE001 - a missing extra is a dash, not an error
                extra[key] = None
        self.results.put((self._apply_extras, extra))

    def _apply(self, out):
        # ⚠ Scheduled FIRST, on both paths. It used to sit after the early return, so one failed
        # refresh — a laptop waking from sleep is enough — meant the board never refreshed again.
        self.after(REFRESH_S * 1000, self.refresh)
        if "err" in out:
            self.status.configure(text=f"could not reach the coordinator — {out['err']}")
            return
        self.prog, self.meta, self.runs = out["prog"], out["meta"], out["runs"]
        self.claims = out.get("claims") or []
        p = self.prog
        self.v_proven.set(f"{(p.get('proven') or 0):,}")
        self.v_folded.set(f"{(p.get('folded') or 0):,}")
        self.v_anchored.set(f"{(p.get('spine_hi') or 0):,}")
        self.v_pct.set(f"{p.get('pct', 0)}%")
        self.v_contrib.set(str(p.get("contributors", "—")))
        self.status.configure(text=api.summarise_progress(p))

    def _apply_extras(self, extra):
        pick = extra.get("pick") or {}
        self.v_next.set(activity.pretty(pick.get("range", "—")) if pick else "—")
        fold = extra.get("fold") or {}
        self.v_folds.set(f"{fold.get('count', '—')}+" if fold else "—")

    def _show_identity(self):
        # ⚠ Same rule: snapshot the Tk variables on this thread first.
        host, worker = self.host_var.get(), self.worker_var.get()
        ident, coord = self.ident_var.get() or None, self.coord_var.get().strip() or None

        def go():
            env = supervisor.worker_env(host, worker, ident, None, coord_url=coord)
            rc, out = supervisor._run(
                supervisor.worker_command(sys.executable, worker, "id"),
                env=env, timeout=60)
            txt = (out or "").strip().splitlines()
            msg = txt[-1][:90] if rc == 0 and txt else f"could not read it (exit {rc})"
            self.results.put((self.v_ident.set, msg))
        threading.Thread(target=go, daemon=True).start()

    # ── checks ──────────────────────────────────────────────────────────────────────────────────
    def _run_checks(self):
        self.verdict.configure(text="checking…")
        host, worker = self.host_var.get(), self.worker_var.get()
        ident = self.ident_var.get() or None
        coord = self.coord_var.get().strip() or api.DEFAULT_COORD
        threading.Thread(target=self._checks_thread, args=(host, worker, ident, coord),
                         daemon=True).start()

    def _checks_thread(self, host, worker, ident, coord=None):
        checks, fatal = supervisor.preflight(host, worker, identity_dir=ident, coord=coord)
        lines = [f"{'ok  ' if c.ok else 'FAIL'}  {c.name}: {c.detail}" for c in checks]
        self.results.put((lambda a: self._show_checks(*a),
                          (lines, supervisor.summarise(checks), bool(fatal))))

    def _show_checks(self, lines, verdict, fatal):
        self.checks_box.configure(state="normal")
        self.checks_box.delete("1.0", "end")
        self.checks_box.insert("end", "\n".join(lines))
        self.checks_box.configure(state="disabled")
        self.verdict.configure(text=verdict, fg=self.p["bad"] if fatal else self.p["good"])
        self._sync_buttons()
        if fatal:
            self.start_btn.configure(state="disabled")

    # ── output ──────────────────────────────────────────────────────────────────────────────────
    def _say(self, text, tag="sys"):
        self.q.put((tag, text))

    def _drain(self):
        wrote = False
        try:
            while True:
                tag, text = self.q.get_nowait()
                self.log.configure(state="normal")
                # ⭐ Every line timestamped (owner, 11-13: "the technical log isn't timestamped"). Stamped as it is
                # shown; the queue is drained every POLL_MS, so that is when it happened, to the second.
                self.log.insert("end", time.strftime("%H:%M:%S  "), "when")
                self.log.insert("end", text.rstrip() + "\n", tag)
                self.log.configure(state="disabled")
                wrote = True
        except queue.Empty:
            pass
        if wrote:
            self.log.see("end")
        try:
            while True:
                fn, arg = self.results.get_nowait()
                try:
                    fn(arg)
                except Exception as e:                 # a bad result must not stop the window
                    import traceback
                    self._say(f"could not apply a background result: {type(e).__name__}: {e}\n"
                              + traceback.format_exc(limit=4))
                    # ⛔ a start whose result could not be applied must END, visibly: swallowed here, v1.0.1 sat on
                    # "Checking before starting..." forever with nothing on the card (Xesktop, 19.12.2026)
                    if fn == self._start_checked:
                        self._starting = False
                        self._problem = f"Could not start: {type(e).__name__}: {e}"
                        try:
                            self._sync_buttons()
                            self._home_refresh()
                        except Exception:              # noqa: BLE001 - the log line above already says why
                            pass
        except queue.Empty:
            pass
        self._reap()
        self.after(POLL_MS, self._drain)

    # ── workers ─────────────────────────────────────────────────────────────────────────────────
    def _ask_name_first(self):
        """True when work may start credited to a chosen name. With no name set, ask for one now.

        ⛔ The installer (11-13) made this necessary: it supplies the prover and the client, so setup is complete on
        first launch and the card that held the name field never showed. A stranger's first run on Xesktop proved
        block 1,339 as 'ghost:a3cb01', credited publicly to a machine-made name. So Start asks, sets it (a second or
        two: the worker writes it), and only then starts. Cancel starts nothing."""
        ident = [s for s in (getattr(self, "_steps", None) or []) if getattr(s, "key", None) == "identity"]
        if not ident or ident[0].done:   # named, or not known yet: nothing to ask
            return True
        name = simpledialog.askstring(
            "Your name on the board",
            "The board credits every block you prove to a name. Which name?\n"
            "(Shown publicly. Letters, digits, - and _.)", parent=self)
        name = (name or "").strip()
        if not name:
            return False
        cfg = self._snapshot()
        ok, detail = firstrun.set_handle(cfg["worker"], name, cfg["host"], cfg["identity"], cfg["coord"])
        self.handle_var.set(name)
        self._after_handle((ok, detail))
        if not ok:
            messagebox.showerror("That name did not take", detail)
            return False
        ident[0].done = True
        self._who = f"proving as {name}"
        self.v_who.set(self._who)
        return True

    def _start(self, host=None, scheduled=False):
        """Start. `host`: a prover for THIS session only (the CPU fallback), leaving the saved choice alone.
        `scheduled`: the proving window just opened (#725) — the same checks, off this thread, but no dialogs: nobody
        is at the PC, so a problem switches the schedule off and says why in the feed (review of 59575b40, M2)."""
        if getattr(self, "_closing", False) or getattr(self, "_starting", False):
            return
        if not scheduled and not self._ask_name_first():
            return
        if not scheduled and self.mode.get() == "range" and not self.range_var.get().strip():
            messagebox.showerror("No range", "Enter a range, or let the coordinator choose.")
            return
        # ⛔ OFF THE WINDOW'S THREAD (review of c881d582, M2). The checks run the prover (`method-id`, up to 120 s),
        # nvidia-smi (30 s) and ask the board (supervisor.BOARD_DEADLINE_S); on the Tk thread a slow one froze the
        # window, which reads as "it crashed". The answer comes back through self.results to _start_checked.
        self._starting = True
        self._sync_buttons()
        self._home_refresh()
        host = host or self.host_var.get()
        worker = self.worker_var.get()
        ident = self.ident_var.get() or None
        coord = self.coord_var.get().strip() or api.DEFAULT_COORD
        self._start_host = host
        token = self._start_token = object()

        def go():
            out = {"host": host, "token": token, "scheduled": scheduled}
            try:
                out["info"] = supervisor.classify_prover(host)
                # ⚠ "not known to be the CPU build", so a prover this cannot classify is still given cards.
                out["cuda"] = out["info"].get("kind") != "cpu"
                # cards are asked about whenever the prover may need one, and when it is MISSING (L7: which prover to
                # offer in its place depends on them)
                out["found"] = supervisor.gpu_cards() if (out["cuda"] or not Path(host).is_file()) else []
                out["checks"], out["fatal"] = supervisor.preflight(host, worker, identity_dir=ident, coord=coord)
                # a prover making the wrong image: what to say and offer (stale_prover_advice), worked out here, off
                # the Tk thread, because it runs the provers and asks the board
                names = {c.name for c in out["fatal"]}
                p_adv = None
                if "host binary" in names and Path(host).is_file():
                    got = supervisor.prover_image(host)
                    if got:
                        kind = "cpu" if out["info"].get("kind") == "cpu" else "cuda"
                        p_adv = supervisor.stale_prover_advice(host, got, supervisor.board_image(coord)[0], kind=kind)
                w_adv = supervisor.stale_worker_advice(worker) if "worker version" in names else None
                if out["fatal"] and out["fatal"][0].name in ("host binary", "worker version"):
                    out["advice"] = supervisor.merge_advice(p_adv, w_adv)
            except Exception as e:     # noqa: BLE001 - a crash here must still give Start back
                out["error"] = f"{type(e).__name__}: {e}"
            self.results.put((self._start_checked, out))
        threading.Thread(target=go, daemon=True).start()

    def _cpu_host(self):
        """The CPU prover's path, when one is known and on disk (the installer ships it from v0.26.1), else ""."""
        for p in (self.host_cpu_var.get().strip(), supervisor.installed_provers().get("cpu", "")):
            if p and Path(p).is_file():
                return p
        return ""

    def _switch_to(self, kind, path):
        """Make `path` the saved prover of `kind` (a repair the person agreed to)."""
        (self.host_cpu_var if kind == "cpu" else self.host_cuda_var).set(path)
        self.build_kind.set(kind)
        self._use_build()

    # ── the fix offered on the Home card (a wrong-image prover: supervisor.stale_prover_advice) ──────────────────
    FIX_LABELS = {"switch": "Use the prover installed with Hazync", "update": "Update Hazync"}

    def _set_fix(self, advice):
        """Offer `advice`'s action for the problem now on the card (self._problem must already be its text)."""
        self._problem_fix = dict(advice, problem=self._problem) if advice and advice.get("action") else None

    def _current_fix(self):
        """The fix offered for the problem on the card, or None once that problem is gone or replaced."""
        f = self._problem_fix
        return f if f and self._problem and f.get("problem") == self._problem else None

    def _sync_fix(self):
        if not hasattr(self, "fix_btn"):
            return
        busy = bool(self.workers) or bool(self._respawns) or self._armed or bool(getattr(self, "_starting", False))
        fix = None if busy else self._current_fix()
        if fix:
            label = self._fix_label(fix)
            self.fix_btn.configure(text=label, state="disabled" if self._update_busy else "normal")
            if not self.fix_btn.winfo_manager():
                self.fix_btn.pack(side="left", padx=(10, 0))
        elif self.fix_btn.winfo_manager():
            self.fix_btn.pack_forget()

    def _fix_label(self, fix):
        if fix["action"] == "switch":
            if fix.get("path") and fix.get("worker"):
                return "Use the prover and client installed with Hazync"
            return "Use the client installed with Hazync" if fix.get("worker") else self.FIX_LABELS["switch"]
        return self.FIX_LABELS["update"] if self._update_tag else "Install the latest Hazync"

    def _do_switch(self, fix):
        """Use the installed prover and/or worker that `fix` names, and check again (the same switch as Start's)."""
        if fix.get("worker"):
            self.worker_var.set(fix["worker"])
            self._feed(f"Now using the Hazync client installed with Hazync: {fix['worker']}", "good")
        if fix.get("path"):
            self._feed(f"Now using the prover installed with Hazync: {fix['path']}", "good")
            self._switch_to(fix["kind"], fix["path"])     # persists, re-runs the startup checks on it (_use_build)
        else:
            self._auto_diag_done = False
            self._persist()
            self.rescan()

    def _apply_fix(self):
        fix = self._current_fix()
        if not fix:
            return
        if fix["action"] == "switch":
            self._problem, self._problem_fix = "", None
            self._do_switch(fix)
            self._home_refresh()
        elif fix["action"] == "update":
            self._update_now()

    # ── keeping the installed app current (appupdate) ─────────────────────────────────────────────────────────────
    # ⭐ ASKED, NEVER SILENT. The app looks for a newer release at startup and every few hours and says so on Home;
    # nothing is downloaded or installed until the person presses Update. A copy run from source has no version and
    # updates with "Pull the newest version" instead.
    def _update_tick(self):
        if getattr(self, "_closing", False) or not self._app_version:
            return
        self.after(appupdate.CHECK_EVERY_S * 1000, self._update_tick)

        def go():
            try:
                tag = appupdate.latest_tag(nethttp.get_json)
            except Exception as e:     # noqa: BLE001 - offline is normal; say it in the log only
                self._say(f"[update] could not ask GitHub for the latest release: {e}", "sys")
                return
            self.results.put((self._update_found, tag))
        threading.Thread(target=go, daemon=True).start()

    def _update_found(self, tag):
        if not appupdate.is_newer(tag, self._app_version):
            self._say(f"[update] this is the latest Hazync ({self._app_version}; latest release {tag})", "sys")
            return
        if tag != self._update_tag:
            self._update_tag = tag
            self._feed(f"Hazync {tag} is available (this is v{self._app_version}). Press Update on Home to install it.")
        self._render_update_bar()
        self._home_refresh()

    def _render_update_bar(self):
        if not hasattr(self, "update_bar"):
            return
        if self._update_tag:
            self.v_update.set(f"Hazync {self._update_tag} is available (this is v{self._app_version}).")
            self.update_btn.configure(state="disabled" if self._update_busy else "normal",
                                      text="Downloading..." if self._update_busy else "Update")
            if not self.update_bar.winfo_manager():
                self.update_bar.pack(fill="x", padx=10, pady=(0, 6), after=self._hero)
        elif self.update_bar.winfo_manager():
            self.update_bar.pack_forget()

    def _update_now(self):
        """Download the latest installer, verify it (appupdate.download_verified), run it and close. Asked first."""
        if self._update_busy:
            return
        if not self._app_version:
            messagebox.showinfo("Update Hazync",
                                "This copy of Hazync runs from source. Update it with \"Pull the newest version\" "
                                "under Advanced, or install Hazync from https://github.com/hazync/hazync/releases/latest")
            return
        if self.workers or self._respawns or self._armed or getattr(self, "_starting", False):
            messagebox.showinfo("Update Hazync", "Press Stop first: Hazync closes while the installer runs.")
            return
        tag = self._update_tag
        if not messagebox.askyesno(
                "Update Hazync",
                f"Download Hazync {tag or '(the latest release)'}, check it is the release signed by the Hazync "
                "maintainer key, and install it?\n\nHazync closes while the installer runs; the installer offers "
                "to open it again at the end. Your name on the board and your settings are kept."):
            return
        self._update_busy = True
        self._render_update_bar()
        self._home_refresh()
        self._feed(f"Downloading Hazync {tag or '(latest)'} and checking its signature...")
        current = self._app_version

        def go():
            t = tag
            try:
                t = t or appupdate.latest_tag(nethttp.get_json)
                # refused unless strictly newer than this app (review M1), so "latest" can never downgrade it
                ok, detail, sha = appupdate.download_verified(t, current, nethttp.get)
            except Exception as e:     # noqa: BLE001
                ok, detail, sha = False, f"{type(e).__name__}: {e}", ""
            self.results.put((self._update_downloaded, (ok, detail, t, sha)))
        threading.Thread(target=go, daemon=True).start()

    def _update_downloaded(self, args):
        ok, detail, tag, sha = args
        self._update_busy = False
        self._render_update_bar()
        self._home_refresh()
        if not ok:
            self._feed(f"The update was not installed: {detail}", "bad")
            self._say(f"[update] NOT installed: {detail}", "cuda-error")
            messagebox.showerror("Update Hazync", f"The update was not installed:\n\n{detail}")
            return
        # review L7: work may have started while it downloaded (a proving window opening); never close on top of it
        if self.workers or self._respawns or self._armed or getattr(self, "_starting", False):
            self._feed(f"Hazync {tag} is downloaded and verified, but work started meanwhile: press Stop, then Update.")
            messagebox.showinfo("Update Hazync", "Work started while the update downloaded. Press Stop, then Update.")
            return
        self._say(f"[update] {tag}: signature and sha256 verified; running {detail}", "sys")
        try:
            appupdate.launch_installer(detail, sha)
        except OSError as e:
            messagebox.showerror("Update Hazync", f"Verified, but the installer could not be started:\n{detail}\n\n{e}")
            return
        self._feed(f"Installing Hazync {tag}: closing so its files can be replaced.", "good")
        self._on_close()

    # ── after an upgrade: a remembered prover must not outlive it ─────────────────────────────────────────────────
    # ⛔ (11-18, v0.26.1) the prover path is remembered across upgrades and an upgrade replaces only prover\ and
    # prover-cpu\ beside the app, so a machine kept proving with an OLD host.exe (image 37987b85) after installing the
    # new release. On the first start of a new app version, a remembered prover that is not the installed one, does not
    # make the board's image, while the installed one does, is replaced -- automatically, because the person has just
    # chosen to install this version, and said in the feed. On any other start it is only OFFERED (one click on the
    # card, _apply_fix): a person who picked a prover by hand keeps it until they agree.
    def _after_upgrade_check(self):
        if not self._upgrade_pending:
            return
        remembered = {"cuda": self.host_cuda_var.get().strip(), "cpu": self.host_cpu_var.get().strip()}
        kind = self.build_kind.get() or "cuda"
        if not remembered.get(kind) and self.host_var.get().strip():
            remembered[kind] = self.host_var.get().strip()     # a config from before the two prover slots
        coord = self.coord_var.get().strip() or api.DEFAULT_COORD
        rem_worker = self.worker_var.get().strip()

        def go():
            try:
                new_worker = appupdate.worker_reset(rem_worker, supervisor.installed_worker(), supervisor.worker_facts)
            except Exception:          # noqa: BLE001
                new_worker = ""
            try:
                installed = supervisor.installed_provers()
                board_id, why = supervisor.board_image(coord) if installed else (None, "")
                ref = board_id or supervisor.CANONICAL_METHOD_ID
                resets = appupdate.upgrade_resets(remembered, installed, supervisor.prover_image, ref)
            except Exception as e:     # noqa: BLE001 - the check must never keep the diagnostics waiting
                resets, why = {}, f"{type(e).__name__}: {e}"
            self.results.put((self._upgrade_checked, (remembered, resets, why, rem_worker, new_worker)))
        threading.Thread(target=go, daemon=True).start()

    def _upgrade_checked(self, args):
        remembered, resets, why, rem_worker, new_worker = args
        self._upgrade_pending = False
        if new_worker:
            self.worker_var.set(new_worker)
            self._feed(f"Hazync is now v{self._app_version}: the Hazync client it remembered ({rem_worker}) is an old "
                       f"copy, so it now uses the one installed with it: {new_worker}", "good")
        self.cfg["app_version_seen"] = self._app_version
        if why:
            self._say(f"[update] after the upgrade, the board's image could not be read ({why}); "
                      "checked against the image this app was built for", "sys")
        for kind, path in resets.items():
            (self.host_cpu_var if kind == "cpu" else self.host_cuda_var).set(path)
            self._feed(f"Hazync is now v{self._app_version}: the {kind.upper()} prover it remembered "
                       f"({remembered.get(kind)}) makes an old image, so it now uses the one installed with it: {path}",
                       "good")
        self._persist()
        if resets:
            self._use_build()      # the active slot from the reset paths; re-runs the startup checks via rescan
        elif new_worker:
            self.rescan()          # the setup scan reads the worker; diagnostics follow once it is ready
        elif self._setup_ok:
            self._auto_diagnostics()

    def _offer_cpu(self, why, no_driver=False):
        """Offer the processor for this session, in plain words (review of a04038ce, M2). True if accepted and
        started. ⚠ NOT saved: a person who installs the driver tomorrow gets the graphics card back without
        having to find a setting; Advanced → Options makes the CPU build permanent for those who want it."""
        if getattr(self, "_closing", False):
            return False        # review L3: scheduled with after(0); the window may be closing by then
        cpu = self._cpu_host()
        if no_driver:
            head = ("No NVIDIA graphics driver was found on this PC.\n\n"
                    "To prove on your graphics card (much faster), install the NVIDIA driver from nvidia.com "
                    "and press Start again.")
        else:
            head = f"Your graphics card cannot run the prover: {why}."
        if not cpu:
            messagebox.showerror("Cannot start", head + "\n\nThis copy of Hazync has no processor (CPU) prover. "
                                 "Install the latest Hazync, which carries one: slower, but it works on any PC.")
            return False
        if not messagebox.askyesno("Prove on the processor?",
                                   head + "\n\nOr prove on the processor now. " + supervisor.CPU_SENTENCE
                                   + "\n\nProve on the processor now?"):
            return False
        self._feed("Proving on the processor for this session (the graphics card could not be used: "
                   + (why or "no NVIDIA driver") + "). To always use it: Advanced → Options → CPU build.")
        self._start(host=cpu)
        return True

    def _start_checked(self, out):
        """Start, on the window's thread, once _start's checks are back."""
        if out.get("token") in getattr(self, "_cancelled_starts", set()):
            self._cancelled_starts.discard(out["token"])
            return      # Stop was pressed while these checks ran (review L4)
        if out.get("token") is not getattr(self, "_start_token", None):
            return      # a later Start's checks are the ones that count
        self._starting = False
        scheduled = out.get("scheduled", False)
        self._sync_buttons()
        self._home_refresh()
        if getattr(self, "_closing", False):
            return      # review L9: the window is closing; nothing starts behind it
        if out.get("error"):
            if scheduled:
                self._disarm("The schedule is off: the checks before proving failed: " + out["error"])
                return
            messagebox.showerror("Cannot start", "The checks before starting failed: " + out["error"])
            return
        host = out["host"]
        info, cuda, found = out["info"], out["cuda"], out["found"]
        if found:
            self._last_cards = list(found)      # what this PC had the last time anyone could ask (_launch)
        if scheduled:
            # nobody at the PC: a problem switches the schedule off and is said in the feed, never a dialog
            loadable = not info.get("needs_driver") or info.get("driver_present", True)
            why = cards.cuda_unusable(found, self._card_floor(found), loadable) if cuda else None
            problem = ("the prover is no longer there: " + host if not Path(host).is_file() else
                       "the graphics card cannot run the prover: " + why if why else
                       out["fatal"][0].detail if out["fatal"] else "")
            if problem:
                self._disarm("The schedule is off: " + problem)
                return
            self._run_kind = info.get("kind")
            self._launch(info, cuda, found)
            return
        # ⛔ THE REMEMBERED PROVER IS GONE (review L7): a deleted download folder, an uninstalled copy. Offer the one
        # that fits this machine instead of failing on "no such file".
        if not Path(host).is_file():
            inst = supervisor.installed_provers()
            gpu_ok = bool(cards.usable(found, self._card_floor(found)))
            alt = (inst.get("cuda") if gpu_ok else "") or self._cpu_host() or inst.get("cuda", "")
            if alt and messagebox.askyesno("The prover has moved",
                                           f"The prover Hazync was set to use is no longer there:\n{host}\n\n"
                                           f"Use this one instead?\n{alt}"):
                self._switch_to("cuda" if alt == inst.get("cuda") else "cpu", alt)
                self._start()
                return
        # ⛔ A CUDA BUILD WITH NO CARD IT CAN USE (review M1; owner 16.11: ship the CPU prover). Said BEFORE anything is
        # claimed, and the processor is offered when there is a CPU prover.
        # ⚠ the driver matters only to a build KNOWN to need it (it imports nvcuda.dll); an unclassified one may try
        loadable = not info.get("needs_driver") or info.get("driver_present", True)
        why = cards.cuda_unusable(found, self._card_floor(found), loadable) if cuda and Path(host).is_file() else None
        if why:
            self._offer_cpu(why, no_driver=not loadable)
            return
        checks, fatal = out["checks"], out["fatal"]
        if fatal:
            # ⚠ (review M4) a remembered prover that the board rejects, with a different one installed beside the app:
            # offer the installed one, or "install the latest Hazync" loops on the old path.
            advice = out.get("advice")
            if advice and advice.get("action") == "switch":
                # the same switch as before, now naming the image each makes; declined, the card keeps the offer
                if messagebox.askyesno("Use the installed copy?",
                                       advice["text"] + f"\n\n{self._fix_label(advice)} now?"):
                    self._do_switch(advice)
                    self._start()
                else:
                    self._problem = advice["text"]
                    self._set_fix(advice)
                    self._home_refresh()
                return
            if advice and advice.get("action") == "update":
                # not an error on this PC: the card says so, with the Update button (no dialog to dismiss)
                self._problem = advice["text"]
                self._set_fix(advice)
                self._feed(advice["head"] + ": " + advice["text"], "bad")
                self._home_refresh()
                return
            if fatal[0].name == "host binary":
                kind = "cpu" if info.get("kind") == "cpu" else "cuda"
                inst = supervisor.installed_provers().get(kind, "")
                if inst and Path(host).is_file() and Path(inst).resolve() != Path(host).resolve():
                    if messagebox.askyesno("Use the installed prover?",
                                           f"{fatal[0].detail}\n\nUse the prover installed with Hazync instead?\n{inst}"):
                        self._switch_to(kind, inst)
                        self._start()
                    return
            messagebox.showerror("Cannot start", fatal[0].detail)
            self._show_checks([f"{'ok  ' if c.ok else 'FAIL'}  {c.name}: {c.detail}" for c in checks],
                              supervisor.summarise(checks), True)
            self._open_advanced(2)
            return
        for c in checks:
            if c.name == "board" and not c.ok:
                self._feed("Board check: " + c.detail)
        self._run_host = host
        self._run_kind = info.get("kind")
        self._cpu_offered = False
        self._arm_or_launch(info, cuda, found)

    def _arm_or_launch(self, info, cuda, found):
        """After Start's checks: arm the proving window (#725) and wait for it, or start now."""
        self._problem = ""
        if self.mode.get() == "range" and not self.range_var.get().strip():
            messagebox.showerror("No range", "Enter a range, or let the coordinator choose.")
            return
        if self.sched.get("on"):
            window = self._window()
            if window is None:
                messagebox.showerror("Proving window", "The proving window under Advanced → Schedule is not "
                                     "valid. Fix it there, or switch the schedule off.")
                return
            self._armed = True
            self._skip_until = None
            self._feed(f"Proving on a schedule: {window.describe()}")
            if not window.is_open(time.time()):
                self._feed(self._waiting_sentence(time.time()))
                self._sync_buttons()
                self._home_refresh()
                self._apply_awake()
                return
        self._launch(info, cuda, found)

    def _launch(self, info=None, cuda=None, found=None):
        """Start the workers for the chosen job (the body of Start; the schedule calls it when a window opens).

        Start passes what its checks found; the schedule, opening a window later, asks again here for the prover
        THIS session runs (`_run_host`: the processor when Start fell back to it), so the cards are current."""
        if info is None:
            info = supervisor.classify_prover(getattr(self, "_run_host", "") or self.host_var.get())
            # ⚠ "not known to be the CPU build", so a prover this cannot classify is still given cards.
            cuda = info.get("kind") != "cpu"
            found = supervisor.gpu_cards() if cuda else []
        last = getattr(self, "_last_cards", [])
        if cuda and not found and len(cards.usable(last, self._card_floor(last))) >= 2:
            # ⚠ review M2: nvidia-smi did not answer this time on a PC known to have several cards. One unpinned worker
            # would ignore the cards switched off and leave the rest idle, so ask again instead.
            self._feed("Could not ask which graphics cards this PC has (nvidia-smi did not answer): "
                       + ("trying again in a moment" if self._armed else "press Start again"), "bad")
            self._sync_buttons()
            self._home_refresh()
            return
        mode = self.mode.get()
        extra = ()
        job = "run"
        if mode == "fold":
            job = "fold"
        elif mode == "spine":
            # ⛔⛔ THE JOB THE BOARD WAS MISSING. Measured 2026-10-06: the spine had not advanced
            # for 20.4 h with proof 136,432 waiting and 7,746 blocks of proven work above it,
            # because nobody was running this — the window offered prove, a range and fold, and
            # not the one serial job that anchors any of it.
            job = "spine"
        elif mode == "range":
            rng = self.range_var.get().strip()
            if not rng:
                messagebox.showerror("No range", "Enter a range, or let the coordinator choose.")
                return
            extra = (rng,)
        base = Path(self.ident_var.get() or Path.home() / ".hazync") / "gui-workers"
        base.mkdir(parents=True, exist_ok=True)
        # ⭐ ONE WORKER PER CARD on a machine with several; see cards.py. On a machine with one
        # usable card every entry is None and this is exactly the loop it always was.
        floor = self._card_floor(found)
        plan = cards.plan(found, job, self.nworkers.get(), cuda_build=cuda,
                          skip=self.cards_off, floor=floor)
        names = cards.labels(cards.usable(found, floor))
        if self._armed and job == "run" and not extra:
            # #725: a card that could not finish a block before the window closes takes none
            keep = []
            for card in plan:
                ok, why = self._may_take_block(card)
                if ok:
                    keep.append(card)
                else:
                    self._feed(f"Not taking a block{' on ' + names.get(card['index'], '') if card else ''}: {why}")
            if not keep:
                self._skip_rest_of_window()
                self._sync_buttons()
                self._home_refresh()
                return
            plan = keep
        self._session_cards = cards.session_labels(plan, names)
        self._card_notes = {}
        for i, card in enumerate(plan, 1):
            self._spawn(i, base, job, extra, card=card,
                        label=names.get(card["index"], "") if card else "")
        if job == "run" and self.also_fold.get():
            # one folder beside each prover, on the same card (the GPU lock makes them take turns)
            for i, card in enumerate(plan, 1):
                self._spawn(100 + i, base, "fold", (), card=card,
                            label=names.get(card["index"], "") if card else "")
        self._gpu_prep = gpuprep.to_prepare([c for c in plan if c], cuda, self.cfg.get("gpu_prepared"))
        on = sorted({w.label for w in self.workers if w.label})
        self._feed(f"Started — {activity.JOB_NAMES[job].lower()}"
                   + (f" on {len(on)} graphics cards: {', '.join(on)}" if len(on) > 1 else
                      f", {self._crew()}" if len(self.workers) > 1 else ""))
        self._on_cpu = not cuda
        if not cuda:
            # ⭐ HONEST ABOUT SPEED (owner, 16.11): the CPU prover works anywhere, and it is slow; say how slow, measured
            self._feed("On the processor (CPU): " + supervisor.CPU_SENTENCE)
        if any(plan):
            every = cards.labels(found)
            idle = [c for c in found if c["cc_major"] < floor]
            off = [c for c in cards.usable(found, floor)
                   if c["index"] not in {x["index"] for x in plan if x}]
            if idle:
                self._feed("Not used: " + ", ".join(every[c["index"]] for c in idle)
                           + " — too old for the prover")
            if off and job != "spine":
                self._feed("Left alone, as you chose: " + ", ".join(every[c["index"]] for c in off))
        self._sync_buttons()
        self._home_refresh()
        self.status.configure(text=f"{len(self.workers)} worker(s) running — {job}")

    def _card_floor(self, found):
        """The oldest card generation that gets a worker. ⚠ ONE answer, used by BOTH the list of
        tick boxes and Start — when they disagreed, "try my old card anyway" gave an old card a
        worker while its box stayed greyed out, so it could be started but not switched off."""
        if self.force_gpu.get() and found:
            # ⚠ never below cards.OPT_IN_FLOOR: a card with no GPU code in the build must not get a worker
            return max(cards.OPT_IN_FLOOR, min(cards.FLOOR, min(c["cc_major"] for c in found)))
        return cards.FLOOR

    def _load_cards(self):
        """Ask which cards this machine has, off the main thread, and list them under Options."""
        def go():
            try:
                found = supervisor.gpu_cards()
            except Exception:      # noqa: BLE001 - not being able to ask must not stop the window
                found = []
            self.results.put((self._show_cards, found))
        threading.Thread(target=go, daemon=True).start()

    def _show_cards(self, found):
        """One tick box per graphics card, so a person chooses which ones this may use.

        ⚠ ALL TICKED UNLESS SOMEBODY UNTICKS ONE. A card left idle by default is the thing nobody
        would choose; a card kept free for a game is, and this is where they say so.
        ⚠ Nothing is shown on a machine with fewer than two cards that can prove: there is no
        choice to make, and a tick box that changes nothing is a question with no answer.
        """
        box, p = self.cards_box, self.p
        for child in box.winfo_children():
            child.destroy()
        self._card_vars = {}
        self._found_cards = list(found or [])
        if found:
            self._last_cards = list(found)
        floor = self._card_floor(found)
        ok = cards.usable(found, floor)
        if len(ok) < 2:
            return
        names = cards.labels(found)
        tk.Label(box, text="graphics cards to use — each one ticked gets a worker of its own",
                 bg=p["mist"], fg=p["ink"]).pack(anchor="w")
        # ⚠ A saved choice that would switch off EVERY card is not honoured (see cards.chosen), so
        # the boxes must not show it either: the page would say "none" while Start used them all.
        live = {cards.key(c) for c in cards.chosen(found, self.cards_off, floor)}
        for c in found:
            k = cards.key(c)
            text = f"{names[c['index']]}  ·  {c['vram_mb'] / 1024:.0f} GB"
            if c in ok and c["cc_major"] < cards.FLOOR:
                text += "  —  older than the prover supports; being tried because you asked"
            if c not in ok:
                ttk.Checkbutton(box, text=text + "  —  too old for the prover", state="disabled"
                                ).pack(anchor="w", padx=14)
                continue
            var = tk.BooleanVar(value=k in live)
            self._card_vars[k] = var
            ttk.Checkbutton(box, text=text, variable=var,
                            command=lambda k=k: self._toggle_card(k)).pack(anchor="w", padx=14)
        self.v_cards_note = tk.StringVar(value="")
        tk.Label(box, textvariable=self.v_cards_note, bg=p["mist"], fg=p["slate"],
                 font=("Segoe UI", 8)).pack(anchor="w", padx=14)

    def _toggle_card(self, k):
        # ⛔ THE LAST CARD CANNOT BE UNTICKED. No cards chosen would leave Start with nothing to
        # start, and it would say so only after being pressed.
        if not any(v.get() for v in self._card_vars.values()):
            self._card_vars[k].set(True)
            self.v_cards_note.set("At least one card has to stay ticked.")
            return
        self.v_cards_note.set("Takes effect the next time you press Start." if self.workers else "")
        self.cards_off = {key for key, v in self._card_vars.items() if not v.get()}
        self._persist()

    def _spawn(self, i, base, job, extra, card=None, label=""):
        bundle = base / f"bundles_{i}"
        bundle.mkdir(parents=True, exist_ok=True)
        log_path = base / f"worker_{i}.log"
        # ⚠ Only when the box is ticked AND the card is actually below the floor: setting it on a
        # modern card would change nothing and make the log claim something untrue about the run.
        floor = None
        if self.force_gpu.get():
            # ⚠ The card THIS worker was given when it was given one: the floor is lowered for the
            # card that needs it, not for a modern card that happens to sit beside an old one.
            g = card or supervisor.gpu_facts()
            # ⛔ never below cards.OPT_IN_FLOOR (review M1): the builds have no GPU code under sm_61 and sppark refuses a
            # lower floor (#727), so setting it would only turn a clear refusal into a GPU failure
            if g and cards.OPT_IN_FLOOR <= g["cc_major"] < cards.FLOOR:
                floor = g["cc_major"]
                self._say(f"[setup] trying your {g['name']} anyway — HAZYNC_SPPARK_MIN_MAJOR="
                          f"{floor} lowers sppark's floor. Proved on one GTX 1050 Ti; other older "
                          f"cards are unproven. If it fails, the CPU build works.", "sys")
            elif g and g["cc_major"] < cards.OPT_IN_FLOOR:
                # ⚠ No build carries code below sm_61, and sppark refuses a floor under 6. (Start refuses such a card
                # before it gets here, cards.cuda_unusable; this says why if it ever does.)
                self._say(f"[setup] your {g['name']} is compute {g['cc_major']}.{g['cc_minor']}: "
                          f"this build has no GPU code for it, so the opt-in cannot help. Use the "
                          f"CPU build.", "sys")
        env = supervisor.worker_env(getattr(self, "_run_host", "") or self.host_var.get(), self.worker_var.get(),
                                    self.ident_var.get() or None, bundle,
                                    coord_url=self.coord_var.get().strip() or None,
                                    seg_po2=cards.seg_po2_for(card, self.po2.get(),
                                                              supervisor._SEG_PO2_FOR_VRAM),
                                    spark_min_major=floor, card=card)
        cmd = supervisor.worker_command(sys.executable, self.worker_var.get(), job, extra)
        kwargs = {}
        if supervisor.IS_WINDOWS:
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        p = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, encoding="utf-8", bufsize=1, errors="replace", **kwargs)
        # ⛔ encoding="utf-8": the worker is told PYTHONIOENCODING=utf-8, and text=True alone decodes with the LOCALE's
        # (cp1252 on Windows), so its "✓" arrived as "âœ“" (Xesktop, 11-13). test_log_visible.py checks a ✓ survives.
        w = Worker(i, p, log_path, job, card=card, label=label, base=base, extra=extra)
        self._peaks.drop(self._stats_key(w))         # (job, index) keys are reused: start from no block at all
        w.env = env
        if job == "run" and extra:
            w.activity.set_range(extra[0])
        self.workers.append(w)
        self._say(f"[{job} {i}] started (pid {p.pid}) — log {log_path}"
                  + (f" — on {label} (card {card['index']}, segment size "
                     f"{env.get('HAZYNC_SEG_PO2', 'default')})" if card else ""))
        w.drained = False
        threading.Thread(target=self._pump, args=(w,), daemon=True).start()

    def _card_live(self):
        """{card label: one line per running worker on it}, for cards.status_lines."""
        live = {}
        for w in self.workers:
            if w.label:
                live.setdefault(w.label, []).append(
                    w.activity.headline + (f"  ·  {w.activity.detail}" if w.activity.detail else ""))
        return live

    def _note_card(self, w, text):
        """Why this worker's card has no running worker now, for Home's per-card lines."""
        if w.label and w.label in self._session_cards:
            # ⚠ a "stopped" note is not overwritten by the other worker on that card going idle
            if not (self._card_notes.get(w.label) or "").startswith(cards.STOPPED) or text.startswith(cards.STOPPED):
                self._card_notes[w.label] = text

    def _crew(self):
        """What is running, in words. ⚠ Not "2 at once" when one of the two is the folder (Xesktop, 11-13): that read
        as two blocks being proved. "1 proving, 1 folding"; only provers: "3 at once"."""
        folds = sum(1 for w in self.workers if w.job == "fold")
        if not folds:
            return f"{len(self.workers)} at once"
        return f"{len(self.workers) - folds} proving, {folds} folding"

    def _pump(self, w):
        """The ONLY reader of a worker's stdout pipe: it must keep reading until the worker's output ends, whatever goes
        wrong around it (beta.1 review, 02.12.2026). It used to end on any exception, a failed log write included (a
        full disk): nobody read the pipe after that, the worker blocked on its next line with its block claimed, and the
        window showed it running. Now a log that cannot be written stops being SAVED (said once) and a line that cannot
        be handled is skipped (said once); the reading goes on. The log is rotated once it passes
        WORKER_LOG_ROTATE_BYTES, so it no longer grows across every session."""
        fh = None
        try:
            try:
                if os.path.getsize(w.log_path) > WORKER_LOG_ROTATE_BYTES:
                    os.replace(w.log_path, str(w.log_path) + ".1")
            except OSError:
                pass                    # no log yet, or it cannot be rotated: appended to as before
            fh = open(w.log_path, "a", encoding="utf-8", errors="replace")
        except OSError as e:
            self.q.put(("sys", f"[{w.job} {w.index}] its log cannot be written ({e}): output shown, not saved"))
        said = False
        try:
            for line in w.popen.stdout:
                if fh is not None:
                    try:
                        fh.write(line)
                        fh.flush()
                    except OSError as e:
                        self.q.put(("sys", f"[{w.job} {w.index}] its log could not be written ({e}): still reading its "
                                           "output, no longer saving it"))
                        try:
                            fh.close()
                        except OSError:
                            pass
                        fh = None
                try:
                        # ⚠ Handed to the main thread: reading it updates the Home page, and every
                        # widget call is a Tk call.
                        self.results.put((self._on_worker_line, (w, line)))
                        kind = supervisor.interesting_line(line)
                        # ⚠ Remembered on the WORKER, not globally: with several workers running, one
                        # card's hard failure must not make another worker's ordinary exit look like a
                        # GPU fault. _explained below is deliberately global (say it once), but this
                        # decides whether to invite a retry, so it has to be per worker.
                        if kind == "cuda-error":
                            w.saw_cuda_error = True
                        if "no cuda-capable device" in line.lower():
                            w.no_device = True      # see _reap: a UUID pin the driver did not resolve
                        peak = ""
                        if w.job == "run":
                            # ⭐ each block's peak GPU memory (stats.BlockPeaks): reset as a block is claimed, and written
                            # on the line where it finishes or first fails, so an out-of-memory case is measured data.
                            # ⚠ The bookkeeping always runs; only showing the text waits for a card to have been read.
                            peak = self._peaks.on_line(self._stats_key(w), kind, (w.env or {}).get("HAZYNC_SEG_PO2"),
                                                       show=self._stats_gpu())
                        if kind:
                            self.q.put((kind, f"[{w.job} {w.index}] {line.rstrip()}{peak}"))
                            # ⭐ A known failure gets its plain-language meaning right underneath,
                            # once — every one of these cost real time to diagnose the first time.
                            if kind in ("cuda-error", "abort", "oom") and kind not in self._explained:
                                why = supervisor.explain(line)
                                if why:
                                    self._explained.add(kind)
                                    self.q.put(("sys", f"  ⇒ {why}"))
                except Exception as e:  # noqa: BLE001  one line's handling never stops the reading
                    if not said:
                        said = True
                        self.q.put(("sys", f"[{w.job} {w.index}] a line of its output could not be handled ({e}); "
                                           "still reading"))
        except Exception as e:
            self.q.put(("sys", f"[{w.job} {w.index}] stopped reading output: {e}"))
        finally:
            if fh is not None:
                try:
                    fh.close()
                except OSError:
                    pass
            # review of 59575b40, L2: results are FIFO, so when this arrives every line before it has been applied —
            # including "claimed block N", which decides whether a stopped worker's block is handed back
            self.results.put((self._pump_done, w))

    def _pump_done(self, w):
        w.drained = True

    def _on_worker_line(self, arg):
        """One line from a prover, on the main thread: keep the Home page current."""
        w, line = arg
        w.heard = time.time()
        before = w.activity.done
        event = w.activity.feed(line, now=w.heard)
        if w.activity.last_block_s:
            # #725: this card's time per block, claim to board, for "can a block finish before the window ends"
            k = self._card_key(w.card)
            self.block_times[k] = schedule.remember(self.block_times.get(k), w.activity.last_block_s)
            w.activity.last_block_s = None
            self._persist()
        if getattr(self, "_gpu_prep", None) and w.activity.pieces:
            self.cfg["gpu_prepared"] = sorted(set(self.cfg.get("gpu_prepared") or [])
                                              | {gpuprep.card_key(c) for c in self._gpu_prep})
            self._gpu_prep = []
            self._persist()
            self._feed("The graphics card is ready: its GPU code is compiled and kept for next time", "good")
        landed = w.activity.done - before
        if landed > 0:
            self._landed[w.activity.job] += landed
        if event:
            # ⚠ Named only when there is more than one card to tell apart.
            several = len({x.label for x in self.workers if x.label}) > 1
            self._feed(f"{w.label}: {event}" if (w.label and several) else event,
                       "good" if landed > 0 else "sys")
        kind = supervisor.interesting_line(line)
        if kind in ("cuda-error", "abort", "oom"):
            # ⭐ The plain-language meaning, not the raw line: "Rust cannot catch foreign
            # exceptions" tells a newcomer nothing, and each of these cost real time to learn.
            why = supervisor.explain(line) or line.strip()[:240]
            if why != self._problem:
                self._problem = why
                self._feed(why, "bad")
        self._home_refresh()

    # an exited worker is reaped once its output is all applied (_pump_done), or this long after it exited if a child
    # still holds its stdout open (a prover that outlived it) — never left unreaped
    DRAIN_WAIT_S = 5

    def _reap(self):
        gpu_failed = False
        for w in list(self.workers):
            rc = w.popen.poll()
            if rc is None:
                continue
            if not getattr(w, "drained", True):
                w.exited_at = getattr(w, "exited_at", None) or time.time()
                if time.time() - w.exited_at < self.DRAIN_WAIT_S:
                    continue
            self.workers.remove(w)
            if w.stopping:
                self._peaks.drop(self._stats_key(w))     # a block stopped mid-way is not the next one's peak
                self._say(f"[{w.job} {w.index}] stopped")
                self._feed("Stopped")
                if w.activity.holding:
                    self._release(w)
                continue
            kind, msg = supervisor.classify_exit(rc, saw_cuda_error=getattr(w, "saw_cuda_error", False))
            if (kind == "gpu" and getattr(w, "no_device", False) and w.card and not w.card.get("by_index")
                    and cards.pin_env(w.card).get("CUDA_VISIBLE_DEVICES", "").startswith("GPU-")):
                # ⚠ review of a04038ce, L4: pinned by UUID and the prover saw NO card. A driver that does not take
                # UUIDs in CUDA_VISIBLE_DEVICES looks exactly like this; once, the same card by its number.
                self._say(f"[{w.job} {w.index}] saw no card when pinned by UUID; once more, pinned by its number", "sys")
                self._feed(f"{w.label or 'The graphics card'}: trying again, choosing the card by its number")
                self._spawn(w.index, w.base, w.job, w.extra, card=dict(w.card, by_index=True), label=w.label)
                continue
            if kind == "gpu":
                gpu_failed = True
            # ⛔ THE DEFAULT WAS "oom", so any exit this code did not recognise was presented as the
            # GPU running out of memory — a specific, actionable and usually wrong claim, the same
            # mistake as the log matcher that read the worker's own advice as evidence. When the
            # window does not know what happened it must not invent a cause.
            tag = {"config": "cuda-error", "gpu": "cuda-error",
                   "idle": "sys", "done": "proved"}.get(kind, "sys")
            peak = (self._peaks.on_exit(self._stats_key(w), kind, (w.env or {}).get("HAZYNC_SEG_PO2"),
                                        show=self._stats_gpu()) if w.job == "run" else "")
            self._say(f"[{w.job} {w.index}] {msg}{peak}", tag)
            several = len(self._session_cards) > 1 and w.label
            self._feed(f"{w.label}: {msg}" if several else msg, {"cuda-error": "bad", "proved": "good"}.get(tag, "sys"))
            if kind in ("config", "gpu"):
                # only THIS card stops; the others keep going, and Home keeps a line saying so
                self._note_card(w, f"{cards.STOPPED} — {msg}")
                # ⚠ and whatever else runs on THAT card (the folder beside a prover, review): a card that cannot prove,
                # or a prover the board rejects, makes its folder's work just as useless
                for o in self.workers:
                    if o is not w and not o.stopping and self._same_card(o.card, w.card):
                        o.stopping = True
                        self._say(f"[{o.job} {o.index}] stopped too: it shares the card that just stopped", "sys")
                        self._kill(o)
            if kind in ("config", "gpu") and not self._problem:
                self._problem = msg
            if kind in ("config", "gpu"):
                self._say("⛔ not restarting — and do not just press Start again: a box that cannot "
                          "prove claims blocks and abandons them, which holds up everyone else.",
                          "cuda-error")
                # #725: nor may the schedule start it again when the next tick or window comes round.
                # ⚠ review of 59575b40, M3: only once NOTHING else runs. Other cards still proving keep the window's
                # gate (no new block past its end) and keep-awake; disarming under them let them prove past the
                # window for ever and let the PC sleep mid-block. The stopped card is not started again either way.
                if not any(not o.stopping for o in self.workers):
                    self._disarm("The schedule is off until this is looked at")
            else:
                self._again(w, kind)
        # ⛔ str(), because ttk returns a Tcl_Obj that never compares equal to a string. Without it
        # this condition silently never fires and Start never comes back. tk returns a plain str,
        # which is why the mistake is invisible in a quick test.
        if (gpu_failed and not self.workers and not self._respawns and not getattr(self, "_cpu_offered", False)
                and getattr(self, "_run_kind", "") != "cpu"
                and self._cpu_host()):
            # review L6: the graphics card failed WHILE proving and nothing else runs: offer the processor, as Start does
            self._cpu_offered = True
            self.after(0, lambda: self._offer_cpu("it reported an error while proving (Advanced → log has its words)"))
        if not self.workers and str(self.stop_btn["state"]) == "normal":
            self._sync_buttons()
            self._home_refresh()
            self.status.configure(text=api.summarise_progress(self.prog) if self.prog else "idle")

    # ⛔ ONE BLOCK, THEN NOTHING (Xesktop, 11-13). The worker's `run` proves one block and exits; on Linux
    # run-workers.sh loops it, and the window did not, so Start proved block 1,339 and the session ended "finished
    # cleanly". Now a worker that finished, or found nothing free, is started again on the same card until Stop:
    # straight away after a block, after a minute when the board had nothing; an unexplained exit is retried three
    # times in a row, then left stopped. A config or GPU error never restarts (above).
    AGAIN_MS = {"done": 2000, "idle": 60000, "transient": 60000}
    TRANSIENT_RETRIES = 3

    def _again(self, w, kind):
        if kind not in self.AGAIN_MS:
            return
        if self._armed and kind in ("done", "idle", "transient") and not w.extra:
            # #725: drain, don't kill. Past the window's end a worker that finished is not started again; inside
            # it, a prover is started again only if a block can finish before the window closes.
            window = self._window()
            if window is None or not window.is_open(time.time()):
                self._feed("The proving window has closed: no more blocks until it opens again")
                return
            if w.job == "run":
                ok, why = self._may_take_block(w.card)
                if not ok:
                    self._feed(f"Not taking another block: {why}")
                    self._skip_rest_of_window()
                    return
        if w.extra and kind in ("done", "idle"):
            # a specific range: finished means finished. Starting it again would find every block proven and exit,
            # every two seconds, for ever.
            self._feed(f"Range {activity.pretty(w.extra[0])} finished", "good")
            self._note_card(w, "range finished")
            self._disarm("The schedule is off: the range is finished")
            return
        if kind == "done" and w.activity.waiting:
            # it exited cleanly with nothing to do ("nothing to fold", no block free): ask again in a minute, not
            # in two seconds
            kind = "idle"
        n = w.transients + 1 if kind == "transient" else 0
        if n > self.TRANSIENT_RETRIES:
            self._feed(f"Stopped after {self.TRANSIENT_RETRIES} unexplained exits in a row — see Advanced → log", "bad")
            self._note_card(w, f"{cards.STOPPED} after {self.TRANSIENT_RETRIES} unexplained exits in a row")
            if not self._problem:
                # review L6: when this was the last thing running, Home must say why it stopped, not "ready"
                self._problem = (f"Stopped after {self.TRANSIENT_RETRIES} unexplained exits in a row. "
                                 "Advanced → log has the worker's own words.")
            if self._armed:
                self._skip_rest_of_window()     # not again every tick: the next window tries afresh
            return
        key = object()
        self._respawns[key] = self.after(self.AGAIN_MS[kind], lambda: self._respawn(key, w, n))
        said = {"run": ("Taking the next block", "Asking for a block again in a minute"),
                "fold": ("Folding the next pair", "Nothing to fold yet: looking again in a minute"),
                "spine": ("Extending the chain proof again", "Nothing to anchor yet: looking again in a minute")}
        done_msg, idle_msg = said.get(w.job, said["run"])
        self._note_card(w, {"done": done_msg + " in a moment", "idle": idle_msg[0].lower() + idle_msg[1:],
                            "transient": f"trying again in a minute ({n} of {self.TRANSIENT_RETRIES})"}[kind])
        self._feed({"done": done_msg, "idle": idle_msg,
                    "transient": f"Trying again in a minute ({n} of {self.TRANSIENT_RETRIES})"}[kind])

    def _respawn(self, key, w, n):
        if self._respawns.pop(key, None) is None:
            return                      # Stop cancelled it
        if self._armed and not w.extra:
            window = self._window()
            if window is None or not window.is_open(time.time()):
                self._sync_buttons()
                self._home_refresh()
                return                  # the window closed while it waited: drain, take nothing new
        self._spawn(w.index, w.base, w.job, w.extra, card=w.card, label=w.label)
        if not (self._card_notes.get(w.label) or "").startswith(cards.STOPPED):
            self._card_notes.pop(w.label, None)
        self.workers[-1].transients = n
        self._sync_buttons()
        self._home_refresh()

    @staticmethod
    def _same_card(a, b):
        if a is None or b is None:
            return a is None and b is None
        return cards.key(a) == cards.key(b)

    def _kill(self, w):
        """Stop one worker and everything it started, OFF the window's thread (review of a04038ce, L5), and report
        whatever survived by PID and name (M3). `self._kills` counts stops still in flight, for closing."""
        self._kills = getattr(self, "_kills", 0) + 1

        def go():
            try:
                survivors, err = supervisor.stop_tree(w.popen)
            except Exception as e:     # noqa: BLE001
                survivors, err = [], str(e)
            self.results.put((self._after_kill, (w, survivors, err)))
        threading.Thread(target=go, daemon=True).start()

    def _after_kill(self, args):
        w, survivors, err = args
        self._kills = max(0, getattr(self, "_kills", 1) - 1)
        if err:
            self._say(f"[{w.job} {w.index}] stopping it reported a problem: {err}", "cuda-error")
        if survivors:
            names = ", ".join(f"{n} (PID {p})" for p, n in survivors)
            self._survivors = getattr(self, "_survivors", []) + survivors
            self._say(f"[{w.job} {w.index}] still running after Stop: {names}", "cuda-error")
            self._feed(f"Still running after Stop: {names}. End it in Task Manager if it does not go.", "bad")

    # ── the proving window (#725) ───────────────────────────────────────────────────────────────
    def _window(self):
        """The saved proving window, or None when it is not valid."""
        try:
            return schedule.Window.from_config(self.sched)
        except (ValueError, TypeError):
            return None

    def _disarm(self, why):
        if self._armed:
            self._armed = False
            self._skip_until = None
            self._feed(why, "bad")
            self._apply_awake()
            self._sync_buttons()

    def _skip_rest_of_window(self):
        """Take no more blocks until this window ends (always a moment in the future, so a tick cannot undo it)."""
        now = time.time()
        window = self._window()
        end = window.ends_at(now) if window else None
        self._skip_until = max(end or 0, now + 60)

    def _card_key(self, card):
        return cards.key(card) if card else "this-pc"

    def _may_take_block(self, card):
        window = self._window()
        if window is None:
            return False, "the proving window is not valid"
        return schedule.may_take_block(window, time.time(), self.block_times.get(self._card_key(card)))

    def _waiting_sentence(self, now):
        window = self._window()
        if window is None:
            return "The proving window is not valid: fix it under Advanced → Schedule."
        nxt = window.next_start(now)
        when = (f"It opens at {window.start:%H:%M}, in {schedule.clock(nxt - now)}." if nxt else
                "It does not open in the next week.")
        if self._skip_until and now < self._skip_until:
            when = (f"There is not enough of this window left to finish a block, so I am waiting for the next one. "
                    + when)
        wake = (" The PC may sleep until then: I have set a wake timer for the start of the window."
                if self.sched.get("wake") else " Leave the PC on, or set a wake timer under Advanced → Schedule.")
        return f"{when} Leave this app open (it can be minimised).{wake} Stop switches the schedule off."

    def _schedule_tick(self):
        try:
            self._schedule_step(time.time())
        except Exception as e:                        # noqa: BLE001 - the schedule must never stop the window
            self._say(f"[schedule] {e}")
        self.after(SCHEDULE_TICK_MS, self._schedule_tick)

    def _schedule_step(self, now):
        """One look at the window, on the main thread. Wall clock every time, so sleep and clock changes are caught."""
        if getattr(self, "_closing", False):
            return
        window = self._window() if self._armed else None
        if window is not None:
            if window.is_open(now):
                if self._skip_until and now >= self._skip_until:
                    self._skip_until = None           # a new window: ask again
                if (not self.workers and not self._respawns and not self._skip_until and self._setup_ok
                        and not getattr(self, "_starting", False)):
                    if self.mode.get() == "range" and not self.range_var.get().strip():
                        self._disarm("The schedule is off: no range is entered")   # never a dialog per tick
                    else:
                        self._feed("The proving window is open")
                        # ⛔ review of 59575b40, M2: the same off-thread checks as Start (classify, nvidia-smi, the
                        # board, the card verdict), on the prover THIS session runs, not _launch on the Tk thread
                        self._start(host=getattr(self, "_run_host", "") or None, scheduled=True)
            else:
                self._skip_until = None
                if self._respawns:
                    for h in self._respawns.values():
                        self.after_cancel(h)
                    self._respawns.clear()
                    self._feed("The proving window has closed: no more blocks until it opens again")
                for w in self.workers:
                    # an anchor job runs for hours and holds no claim: it stops with the window
                    if w.job == "spine" and not w.stopping:
                        w.stopping = True
                        self._kill(w)                 # off the window's thread, survivors named (stop_tree)
                if self.workers and not self._drain_said:
                    self._drain_said = True
                    self._feed("The proving window has closed: finishing the block in hand, then stopping")
            if window.is_open(now):
                self._drain_said = False
        self._apply_awake()
        self._sync_buttons()
        self._home_refresh()

    def _apply_awake(self):
        """Keep the PC from sleeping while it proves on the schedule, and only then. This includes the block in
        hand when the window closes, which is still finishing: a PC that sleeps mid-proof loses the claim."""
        # ⚠ The gaps between blocks count (a restart waits 2 s, or 60 s on an idle board): dropping the request there
        # lets a PC whose idle timer ran out long ago sleep at once, for the rest of the night.
        want = bool(self._armed and self.sched.get("keep_awake") and (self.workers or self._respawns))
        if want == self._awake:
            return
        applied = winpower.keep_awake(want)
        self._awake = want
        if supervisor.IS_WINDOWS:
            self._feed("Keeping the PC awake while it proves" if want and applied else
                       "The PC may sleep again" if not want else
                       "Windows would not let me keep the PC awake: it may sleep in the middle of a block",
                       "sys" if applied or not want else "bad")

    def _release_args(self, w):
        return (supervisor.release_command(sys.executable, self.worker_var.get(), w.activity.holding,
                                           w.activity.holding_claim),
                w.env, w.activity.holding)

    _NO_CLAIM_ID = ("this worker did not say which claim it held, so it is not handed back; it reopens by itself "
                    "within the hour (update Hazync to fix this)")

    def _release(self, w):
        """Hand the block a stopped worker held back to the board, off the main thread (#725)."""
        cmd, env, block = self._release_args(w)
        w.activity.holding = w.activity.holding_claim = None
        if cmd is None:
            self._say(f"[release {block}] {self._NO_CLAIM_ID}")
            self._feed(f"Block {activity.pretty(block)}: {self._NO_CLAIM_ID}", "sys")
            return
        # ⚠ review of 59575b40, L1: the board releases by key and block, not by claim, so a release sent after a worker
        # of this same key has taken the block again (Start pressed straight after Stop: the board hands a key its own
        # claim back) would free THAT live claim. Never release a block another of our workers holds now.
        if any(o is not w and str(o.activity.holding) == str(block) for o in self.workers):
            self._say(f"[release {block}] not sent: another worker here holds that block again")
            return
        self._releases = getattr(self, "_releases", 0) + 1      # closing waits for these (_close_poll)
        # review of 59575b40, M1: each release in flight gets its OWN time (the worker's release call allows 90 s),
        # counted from when it was sent, not from the moment the window began closing
        self._releasing = dict(getattr(self, "_releasing", {}), **{str(block): time.time() + self.RELEASE_WAIT_S})

        def go():
            rc, out = supervisor._run(cmd, env=env, timeout=90)
            self.results.put((self._after_release, (block, rc, out)))
        threading.Thread(target=go, daemon=True).start()

    def _after_release(self, args):
        self._releases = max(0, getattr(self, "_releases", 1) - 1)
        block, rc, out = args
        getattr(self, "_releasing", {}).pop(str(block), None)
        ok, msg = supervisor.release_verdict(rc, out)
        self._say(f"[release {block}] {msg}")
        # #753: "not this claim" (status reclaimed) and an unsigned claim nobody can name (status unreleasable, "cannot
        # be released") are as silent as "not your claim": nothing went wrong, and the block reopens or stays as it is
        if not ok and any(k in msg for k in ("not your claim", "not this claim", "cannot be released",
                                             "unreleasable", "reclaimed")):
            # the worker handed it back itself on SIGTERM (Linux) before the app got to it, or the key has claimed the
            # block again since and that later claim is not this release's to free: nothing to say
            return
        self._feed(f"Handed block {activity.pretty(block)} back to the board" if ok else
                   f"Block {activity.pretty(block)}: {msg}", "good" if ok else "sys")

    def _tab_schedule(self):
        p = self.p
        t = tk.Frame(self.adv, bg=p["fog"])
        self.adv.add(t, text="  Schedule  ")
        box = self._card(t, "PROVE ON A SCHEDULE")
        box.pack(fill="x", padx=10, pady=10)
        tk.Label(box, justify="left", wraplength=920, bg=p["mist"], fg=p["ink"], font=("Segoe UI", 9),
                 text=("If you only want me to prove while you are not using this PC, overnight for example, set a "
                       "window here and press Start as usual. I wait for the window to open, prove until it "
                       "closes, and then stop taking blocks. The block I am working on when it closes is finished, "
                       "not thrown away, and I do not start a block that this card cannot finish before the "
                       "window ends: I judge that from how long its last few blocks took. Times are this PC's "
                       "local time, so the window moves with the clocks.")
                 ).pack(anchor="w", padx=12, pady=(4, 8))
        g = tk.Frame(box, bg=p["mist"])
        g.pack(fill="x", padx=12)
        self.v_sched_on = tk.BooleanVar(value=bool(self.sched.get("on")))
        ttk.Checkbutton(g, variable=self.v_sched_on, text="Prove only inside this window").grid(
            row=0, column=0, columnspan=4, sticky="w", pady=(0, 6))
        self.v_sched_start = tk.StringVar(value=self.sched.get("start") or "23:00")
        self.v_sched_end = tk.StringVar(value=self.sched.get("end") or "07:00")
        tk.Label(g, text="from", bg=p["mist"], fg=p["ink"]).grid(row=1, column=0, sticky="w")
        ttk.Entry(g, textvariable=self.v_sched_start, width=7).grid(row=1, column=1, sticky="w", padx=6)
        tk.Label(g, text="to", bg=p["mist"], fg=p["ink"]).grid(row=1, column=2, sticky="w")
        ttk.Entry(g, textvariable=self.v_sched_end, width=7).grid(row=1, column=3, sticky="w", padx=6)
        tk.Label(g, text="24-hour clock; a window that ends earlier than it starts runs past midnight",
                 bg=p["mist"], fg=p["slate"], font=("Segoe UI", 8)).grid(row=1, column=4, sticky="w", padx=8)
        dayrow = tk.Frame(box, bg=p["mist"])
        dayrow.pack(anchor="w", padx=12, pady=(8, 2))
        tk.Label(dayrow, text="starting on", bg=p["mist"], fg=p["ink"]).pack(side="left", padx=(0, 6))
        have = set(self.sched.get("days") or range(7))
        self.v_sched_days = []
        for d, name in enumerate(schedule.DAYS):
            v = tk.BooleanVar(value=d in have)
            self.v_sched_days.append(v)
            ttk.Checkbutton(dayrow, variable=v, text=name).pack(side="left", padx=2)
        self.v_sched_awake = tk.BooleanVar(value=bool(self.sched.get("keep_awake", True)))
        ttk.Checkbutton(box, variable=self.v_sched_awake,
                        text="Keep the PC awake while I prove inside the window (the screen can still turn off)"
                        ).pack(anchor="w", padx=12, pady=(10, 2))
        self.v_sched_wake = tk.BooleanVar(value=bool(self.sched.get("wake")))
        ttk.Checkbutton(box, variable=self.v_sched_wake,
                        text="Wake the PC from sleep when the window opens (off unless you tick it)"
                        ).pack(anchor="w", padx=12, pady=(2, 2))
        tk.Label(box, justify="left", wraplength=900, bg=p["mist"], fg=p["slate"], font=("Segoe UI", 9),
                 text=("This adds a task to Windows Task Scheduler, called “Hazync\\Wake for proving”, "
                       "that wakes the PC at the window's start. It runs nothing itself: this app has to be left "
                       "open (minimised is fine). It cannot wake a PC that is shut down or hibernating, and it "
                       "does nothing if wake timers are switched off in the power plan; I check that when you "
                       "save. Unticking this removes the task.")
                 ).pack(anchor="w", padx=32, pady=(0, 8))
        row = tk.Frame(box, bg=p["mist"])
        row.pack(anchor="w", padx=12, pady=(2, 12))
        ttk.Button(row, text="Save", style="Accent.TButton", command=self._save_schedule).pack(side="left")
        self.v_sched_note = tk.StringVar(value=self._schedule_summary())
        tk.Label(row, textvariable=self.v_sched_note, bg=p["mist"], fg=p["slate"], justify="left",
                 wraplength=780, font=("Segoe UI", 9)).pack(side="left", padx=10)

    def _schedule_summary(self):
        if not self.sched.get("on"):
            return "No schedule: Start proves straight away, until you press Stop."
        w = self._window()
        return f"Proving {w.describe()}." if w else "The saved window is not valid."

    def _save_schedule(self):
        cand = {"on": bool(self.v_sched_on.get()), "start": self.v_sched_start.get().strip(),
                "end": self.v_sched_end.get().strip(),
                "days": [d for d, v in enumerate(self.v_sched_days) if v.get()],
                "keep_awake": bool(self.v_sched_awake.get()), "wake": bool(self.v_sched_wake.get())}
        try:
            window = schedule.Window.from_config(cand)
        except ValueError as e:
            self.v_sched_note.set(f"Not saved: {e}.")
            return
        self.sched = cand
        self._persist()
        note = self._schedule_summary()
        if self.workers or self._armed:
            note += " This applies from now on; press Stop and Start if you want it to take over at once."
        self.v_sched_note.set(note)
        want_wake = cand["on"] and cand["wake"]

        def go():
            if want_wake:
                ok, msg = winpower.set_wake_task(window)
                warn = winpower.wake_timer_warning(winpower.query_wake_timers()) if ok else ""
            else:
                ok, msg = winpower.clear_wake_task()
                warn = ""
            self.results.put((self._after_wake, (ok, msg, warn)))
        threading.Thread(target=go, daemon=True).start()

    def _after_wake(self, args):
        ok, msg, warn = args
        if not supervisor.IS_WINDOWS:
            return
        self.v_sched_note.set(self.v_sched_note.get() + f" Wake timer: {msg}." + (f" {warn}" if warn else ""))
        self._say(f"[schedule] wake timer: {msg}" + (f" — {warn}" if warn else ""))

    def _stop(self):
        if getattr(self, "_starting", False):
            self._cancelled_starts = getattr(self, "_cancelled_starts", set()) | {self._start_token}
            self._starting = False
            self._feed("Start cancelled")
        if self._armed:
            self._armed = False
            self._feed("Schedule off until you press Start again")
        pending = self._respawns
        for h in pending.values():
            self.after_cancel(h)
        pending.clear()
        if not self.workers:
            self._feed("Stopped")
            self._sync_buttons()
            self._home_refresh()
        for w in self.workers:
            if not w.stopping:
                w.stopping = True
                self._kill(w)
        if self.workers:
            self._feed("Stopping — letting the prover finish cleanly")
            self._home_refresh()
        self.status.configure(text="stopping…")
        self._apply_awake()

    CLOSE_WAIT_S = 20       # for the workers to stop (stop_tree: list the tree, taskkill, wait)
    RELEASE_WAIT_S = 95     # for each block hand-back, from when it is sent (the release call's own timeout is 90 s)

    def _on_close(self):
        if getattr(self, "_closing", False):
            return      # review L5: a second click on X while closing does nothing
        if self.workers and not messagebox.askokcancel(
                "Quit", f"{len(self.workers)} worker(s) are still running. Stop them and quit?"):
            return
        self._closing = True
        self._persist()
        self._stop()
        # ⛔ DO NOT CLOSE ON TOP OF A RUNNING PROVER: wait (polling, so the window keeps painting) until every stop has
        # come back, a bounded time, then name whatever is still alive rather than leave it holding the card.
        # #725: and until each claimed block is handed back. _reap releases a stopped worker's block as it reaps it
        # (on Windows taskkill ends the worker unseen, so the app releases for it), off this thread; we wait for those.
        self._close_until = time.time() + self.CLOSE_WAIT_S
        self.after(100, self._close_poll)

    def _close_poll(self):
        # ⚠ self.workers, not "still running": an exited worker not yet REAPED has not had its block released yet
        busy = getattr(self, "_kills", 0) > 0 or bool(self.workers) or getattr(self, "_releases", 0) > 0
        # the stop budget, extended while a hand-back is in flight (each release has its own, bounded, RELEASE_WAIT_S)
        until = max([self._close_until] + list(getattr(self, "_releasing", {}).values()))
        if not busy or time.time() >= until:
            self.status.configure(text="closing…")
        else:
            self.status.configure(text="handing claimed blocks back and stopping…")
        if busy and time.time() < until:
            self.after(200, self._close_poll)
            return
        left = list(getattr(self, "_survivors", []))
        left += [(w.popen.pid, f"{w.job} worker") for w in self.workers if w.popen.poll() is None]
        # review M1: name every block not handed back — its release still running, or its worker never reaped
        unreleased = sorted(set(getattr(self, "_releasing", {}))
                            | {str(w.activity.holding) for w in self.workers if w.activity.holding})
        msg = []
        if left:
            msg.append("These did not stop: " + ", ".join(f"{n} (PID {p})" for p, n in left)
                       + ". End them in Task Manager.")
        if unreleased:
            msg.append("Not handed back to the board yet: block " + ", ".join(activity.pretty(str(b)) for b in unreleased)
                       + ". The board gives a block nobody is proving to someone else within the hour.")
        if msg:
            messagebox.showwarning("Still running", "\n\n".join(msg))
        winpower.keep_awake(False)
        self.destroy()


def main():
    # every console program the app starts (the worker, nvidia-smi, taskkill) runs without a window (winquiet)
    import winquiet
    winquiet.hide_child_consoles()
    if not supervisor.IS_WINDOWS:
        print("note: not on Windows — the fcntl shim stays OFF and the real module is used.")
    else:
        # ⛔ held for as long as the window is open: Setup (installer/hazync.iss AppMutex) refuses to replace or delete
        # files while it exists, so an upgrade never pulls a prover out from under a running worker (review L12)
        try:
            import ctypes
            _app_mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "HazyncAppRunning")  # noqa: F841
        except Exception:      # noqa: BLE001 - without it Setup's Restart Manager still closes the app
            pass
    App().mainloop()
    return 0


if __name__ == "__main__":
    # the installed Hazync.exe started as an interpreter (the worker, a setup check): run that, not the window
    import frozenpy
    _rc = frozenpy.run_as_python()
    if _rc is not None:
        sys.exit(_rc)
    sys.exit(main())
