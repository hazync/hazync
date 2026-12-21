#!/usr/bin/env python3
"""The window actually BUILDS, and the controls people need are in it.

⛔⛔ WHY THIS EXISTS. hazync_gui.py is ~1,200 lines of widget construction and NOTHING tested that it
runs. theme.py has a render self-test; the window itself had none. So a typo in `_build`, a renamed
palette key, or a widget added to the wrong parent is caught only when a person launches it -- on
Windows, which is the one platform CI cannot run the real thing on. Every Windows-only bug this
project has hit was invisible on Linux until somebody opened the app.

⚠ This does not prove the layout LOOKS right; nothing here can. It proves the window constructs
without raising and that the controls a contributor must be able to find are present and reachable,
which is the part that fails silently and turns into "it does not open".

    test_gui_builds.py          # build the window headlessly and inspect it

⚠ SKIPS, not fails, without a display: the same contract theme.py uses, so a box with no X server
reports honestly instead of going red for a reason that has nothing to do with the code.
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

fails = []


def check(ok, what):
    print(("  ok   " if ok else "  FAIL ") + what)
    if not ok:
        fails.append(what)


def walk(w, out=None):
    """Every widget under w, depth first."""
    out = [] if out is None else out
    for child in w.winfo_children():
        out.append(child)
        walk(child, out)
    return out


def texts(widgets):
    """The visible text of everything that has any — buttons, labels, radios, tabs."""
    seen = []
    for x in widgets:
        for key in ("text",):
            try:
                v = x.cget(key)
            except Exception:          # noqa: BLE001 - not every widget has every option
                continue
            if v:
                seen.append(str(v))
    return seen


def main():
    # ⚠ POINT THE APP AT A TEMP HOME FIRST. Otherwise this reads, and could write, the real
    # ~/.hazync of whoever runs it -- including on a contributor's own machine.
    tmp = tempfile.mkdtemp()
    os.environ["HAZYNC_HOME"] = tmp

    try:
        import tkinter  # noqa: F401
    except Exception as e:             # noqa: BLE001
        print(f"  SKIP no tkinter: {e}")
        return 0
    try:
        import hazync_gui
    except Exception as e:             # noqa: BLE001
        print(f"  FAIL the module does not even import: {type(e).__name__}: {e}")
        return 1

    # the logo on the WINDOW (beta.2 showed Tk's feather in the title bar): the .ico is found, the frozen build ships it,
    # the window is handed it on Windows, and Setup tells Explorer to refresh the shortcuts' cached icon
    ico = hazync_gui.window_icon_path()
    check(bool(ico) and os.path.basename(ico) == "hazync.ico", "the window icon file is found (hazync.ico)")
    spec = open(os.path.join(HERE, "hazync-gui.spec"), encoding="utf-8").read()
    check('("hazync.ico", ".")' in spec, "the frozen build ships hazync.ico as a data file (spec datas)")
    iss = open(os.path.join(HERE, "installer", "hazync.iss"), encoding="utf-8").read()
    check("\nChangesAssociations=yes" in iss, "Setup refreshes Explorer's icons when it ends (ChangesAssociations=yes)")

    class _Win:
        def __init__(self, fail=False):
            self.calls, self.fail = [], fail

        def iconbitmap(self, **kw):
            self.calls.append(kw)
            if self.fail:
                raise hazync_gui.tk.TclError("bad icon")
    w = _Win()
    check(hazync_gui.apply_window_icon(w, True) == ico and w.calls == [{"default": ico}],
          "on Windows the window is given the logo for itself and every later dialog (iconbitmap default=)")
    w = _Win()
    check(hazync_gui.apply_window_icon(w, False) is None and w.calls == [], "off Windows nothing is set")
    check(hazync_gui.apply_window_icon(_Win(fail=True), True) is None, "an unreadable icon does not stop the window")

    try:
        app = hazync_gui.App()
    except Exception as e:             # noqa: BLE001
        msg = str(e).lower()
        if "display" in msg or "no display name" in msg:
            print(f"  SKIP no display: {e}")
            return 0
        # ⛔ THIS IS THE FAILURE THIS FILE EXISTS FOR. A window that raises while building is a
        # window nobody can open, and the traceback is the whole point -- print it, do not
        # summarise it into "could not start".
        import traceback
        print("  FAIL the window raised while building:")
        traceback.print_exc()
        return 1

    try:
        app.withdraw()                 # built, never shown
        widgets = walk(app)
        label = texts(widgets)
        blob = " | ".join(label)
        check(len(widgets) > 50, f"the window built {len(widgets)} widgets")

        # ⚠ Tabs come off the notebook, not from cget("text").
        tabs = []
        for x in widgets:
            if x.winfo_class() == "TNotebook":
                tabs += [x.tab(i, "text") for i in range(len(x.tabs()))]
        # ⚠ Substring, not equality: the tab labels carry padding spaces ("  Setup  ") for the
        # look of them, and an exact match reported all five missing on a window that plainly has
        # them. A test that fails on cosmetics teaches people to ignore it.
        # ⭐ THREE PLACES, and the developer pages are INSIDE the third. If Setup or Settings ever
        # climbs back to the top level, the window is a developer tool again.
        top = [app.nb.tab(i, "text") for i in range(len(app.nb.tabs()))]
        check(len(top) == 3, f"three top-level places, not five (got {[t.strip() for t in top]})")
        for want in ("Home", "The board", "Advanced"):
            check(any(want in t for t in top), f"the {want} page exists")
        check("Home" in top[0], "Home is the page the window opens on")
        for want in ("Setup", "Options", "Settings", "Technical log"):
            check(any(want in t for t in tabs) and not any(want in t for t in top),
                  f"{want} is under Advanced, not at the top")

        # ⭐ HOME IS ONE CHOICE AND ONE BUTTON. Everything on it is read off the Home frame alone,
        # so a control that only exists on another page cannot satisfy these.
        home = texts(walk(app._home))
        hblob = " | ".join(home)
        for want in ("Prove", "Fold", "Anchor"):
            check(want in home, f"Home offers {want} as a choice")
        check(any(t.startswith("Start") for t in home) and "Stop" in home,
              "Home has Start and Stop")
        starts = [x for x in widgets if x.winfo_class() == "TButton"
                  and str(x.cget("text")).startswith("Start")]
        check(len(starts) == 1,
              "⛔ there is exactly ONE Start button in the whole window")
        check(hasattr(app, "bar") and hasattr(app, "feed"),
              "Home has a progress bar and a feed of what has happened")
        # ⛔ NO JARGON ON HOME. Each of these is a word a newcomer cannot be expected to know, and
        # each used to sit on a first-run screen.
        for word in ("METHOD_ID", "SEG_PO2", "sppark", "CUDA", "spine", "absorb", "coordinator",
                     "/api/", "hazync-worker"):
            check(word.lower() not in hblob.lower(), f"Home does not say {word!r}")

        # ⭐ THE CONTROLS A CONTRIBUTOR MUST BE ABLE TO FIND. If any of these silently stops being
        # built, the app still opens and simply cannot be used for that job.
        for want, why in [
            ("Start", "Start"),
            ("Stop", "Stop"),
            ("Anchor", "the one serial job nothing else can do"),
            ("Fold", "folding, the job that parallelises"),
            ("Prove a specific range", "a named range, for someone who was asked to"),
            ("CPU build", "the build that works on every machine"),
            ("GPU build", "the CUDA build"),
            ("below the supported floor", "the opt-in for an unsupported card"),
        ]:
            check(any(want in t for t in label), f"{why} is present ({want!r})")

        # ⚠ The identity import must exist, or work gets credited to the wrong handle — which has
        # already happened once on a real run.
        check("Import a key" in blob, "importing an identity is reachable from the window")

        # ⭐ THE LIVE RESOURCE PANEL (stats.py): off screen while nothing runs, and when given a sample it draws the
        # card, memory and processor rows -- the no-GPU path in words, not an empty bar.
        check(hasattr(app, "stats_box") and not app.stats_box.winfo_manager(),
              "the resource panel exists and is hidden while nothing runs")
        app.stats_box.pack(fill="x", before=app._pick)
        app._stats_apply({"gpu_state": "none", "gpus": [], "cpu": 12.0, "ram_used_mb": 6000, "ram_total_mb": 16000})
        drawn = [app.stats_rows.itemcget(i, "text") for i in app.stats_rows.find_all()
                 if app.stats_rows.type(i) == "text"]
        check("CPU build — no GPU" in drawn and "12%" in drawn and "5.9 / 15.6 GB" in drawn,
              f"the panel draws the no-GPU line, the processor and the memory ({drawn})")
        app._stats_apply({"gpu_state": "ok", "cpu": 50.0, "ram_used_mb": 6000, "ram_total_mb": 16000,
                          "gpus": [{"index": 0, "uuid": "GPU-x", "used_mb": 3482, "total_mb": 4096,
                                    "util": 97, "temp": 71}]})
        drawn = [app.stats_rows.itemcget(i, "text") for i in app.stats_rows.find_all()
                 if app.stats_rows.type(i) == "text"]
        check("3.4 / 4.0 GB · 97% busy · 71 °C" in drawn, f"...and a card's memory, load and temperature ({drawn})")
        check(len(app.stats_chart.find_all()) > 3, "...and the five-minute chart")
        check("This session" in drawn and "0 blocks proven · 0 folds done" in drawn,
              f"...and the session row, both counts from the start (hazync#879) ({drawn})")
        app._landed["run"] += 3; app._landed["fold"] += 1
        app._stats_render()
        drawn = [app.stats_rows.itemcget(i, "text") for i in app.stats_rows.find_all()
                 if app.stats_rows.type(i) == "text"]
        check("3 blocks proven · 1 fold done" in drawn, f"...which counts what lands ({drawn})")
        app.stats_box.pack_forget()

        # ⚠ review of e6ac8ef, L3: a panel that raises must not end Home's once-a-second refresh, nor fill the log
        def broken():
            raise RuntimeError("invalid command name .!canvas")
        real_tick = app._stats_tick
        app._stats_tick = broken
        before = len(app.tk.call("after", "info"))
        survived = True
        try:
            app._home_tick()
            app._home_tick()
        except Exception:                # noqa: BLE001
            survived = False
        app._stats_tick = real_tick
        said = []
        while not app.q.empty():
            said.append(app.q.get_nowait()[1])
        check(survived and len(app.tk.call("after", "info")) == before + 2,
              "a panel error does not stop Home's refresh: the next tick is still scheduled")
        check(sum("resource panel failed" in x for x in said) == 1, "...and it is said in the log once, not every second")
    finally:
        try:
            app.destroy()
        except Exception:              # noqa: BLE001
            pass

    print()
    if fails:
        print(f"FAIL {len(fails)}")
        return 1
    print("the window builds and every control a contributor needs is in it")
    return 0


if __name__ == "__main__":
    sys.exit(main())
