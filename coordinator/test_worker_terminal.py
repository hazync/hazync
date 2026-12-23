#!/usr/bin/env python3
"""The worker's terminal face (header, board status, menu, settings, help) shows ONLY to a person at a terminal.

Pods, run-workers.sh, pipes and scripts must get exactly the plain output they always did: a header in a pod's log or
a menu waiting on input in a launcher would break them. So this runs the real script both ways: through a pipe
(must be plain) and in a pseudo-terminal (must show the menu, and the menu must work). No network: COORD_URL points at
a closed local port, so the status line says the board did not answer.

    python3 test_worker_terminal.py            # plain when piped; the menu, settings and help in a terminal
    python3 test_worker_terminal.py --control  # a copy that thinks every output is a terminal MUST fail
"""
import os
import pty
import re
import select
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "hazync")
CONTROL = "--control" in sys.argv
fails = []
ANSI = re.compile(r"\x1b\[[0-9;]*m")


def check(ok, what):
    print(("  ok   " if ok else "  FAIL ") + what)
    if not ok:
        fails.append(what)


work = tempfile.mkdtemp(prefix="hz-term-")
script = SRC
if CONTROL:
    # the face shown whatever the output is: the pipe checks below must catch it
    script = os.path.join(work, "hazync")
    src = open(SRC).read()
    src = src.replace("def _interactive():\n", "def _interactive():\n    return True\n", 1)
    open(script, "w").write(src)


def env(home, **kw):
    e = dict(os.environ, HAZYNC_HOME=home, COORD_URL="http://127.0.0.1:9", TERM="xterm-256color",
             COLORTERM="truecolor", HAZYNC_HOST="/nonexistent")
    e.pop("HAZYNC_PLAIN", None)
    e.pop("NO_COLOR", None)
    e.pop("HAZYNC_NTFY", None)
    e.update(kw)
    return e


def piped(home, args, **kw):
    return subprocess.run([sys.executable, script] + args, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                          env=env(home, **kw), timeout=60)


def in_terminal(home, keys, **kw):
    """Run the script with a pseudo-terminal as stdin and stdout, typing `keys` one line at a time as it asks."""
    pid, fd = pty.fork()
    if pid == 0:
        os.execve(sys.executable, [sys.executable, script], env(home, **kw))
    out, lines, deadline = b"", list(keys), time.time() + 60
    while time.time() < deadline:
        r, _, _ = select.select([fd], [], [], 0.5)
        if r:
            try:
                chunk = os.read(fd, 65536)
            except OSError:
                break
            if not chunk:
                break
            out += chunk
            # answer each prompt as it appears
            tail = ANSI.sub("", out[-300:].decode("utf-8", "replace"))
            if lines and re.search(r"(choose: |keeps it\): |press Enter for the menu)\s*$", tail):
                os.write(fd, (lines.pop(0) + "\n").encode())
        else:
            try:
                done, _ = os.waitpid(pid, os.WNOHANG)
            except ChildProcessError:
                break
            if done:
                break
    try:
        os.kill(pid, 9)
    except ProcessLookupError:
        pass
    try:
        os.waitpid(pid, 0)
    except ChildProcessError:
        pass
    return out.decode("utf-8", "replace")


try:
    home = os.path.join(work, "home")
    os.makedirs(home)

    # 1. piped, no command: exactly the help text, as before, no colour, exit 1
    p = piped(home, [])
    check(p.returncode == 1 and "Proof Party contributor CLI" in p.stdout and "choose:" not in p.stdout,
          "piped with no command: the plain help, exit 1 (rc %d)" % p.returncode)
    check(not ANSI.search(p.stdout + p.stderr) and "HAZYNC  prover" not in p.stdout, "piped: no header and no colour codes")

    # 2. piped `run` (a pod's log): no header before its own output
    p = piped(home, ["run"])
    check("HAZYNC  prover" not in p.stdout + p.stderr and not ANSI.search(p.stdout + p.stderr),
          "piped `run`: no header in the log")

    if not CONTROL:
        # 3. in a terminal: header, status line, every menu item; q quits with 0
        t = ANSI.sub("", in_terminal(home, ["q"]))
        check("HAZYNC  prover" in t and "by Defenwycke" in t, "terminal: the header and the credit line")
        check("the board did not answer" in t, "terminal: the status line says when the board does not answer")
        for item in ("Prove blocks", "Fold", "Self-test", "Board", "Settings", "Help", "Quit"):
            check(item in t, f"terminal: the menu offers {item}")

        # 4. HAZYNC_PLAIN=1 in a terminal: no menu
        t = in_terminal(home, [], HAZYNC_PLAIN="1")
        check("choose:" not in ANSI.sub("", t) and "Proof Party contributor CLI" in t, "HAZYNC_PLAIN=1: no menu even at a terminal")

        # 5. NO_COLOR: the menu without colour codes
        t = in_terminal(home, ["q"], NO_COLOR="1")
        check("choose:" in t and not ANSI.search(t), "NO_COLOR: the menu, no colour codes")

        # 6. help from the menu prints every command
        t = ANSI.sub("", in_terminal(home, ["h", "", "q"]))
        check("hazync selftest" in t and "hazync spine" in t, "Help: lists the commands")

        # 7. settings: a bad name is refused, a good one is saved (the identity is made then), the alert topic is never shown
        open(os.path.join(home, "ntfy"), "w").write("https://ntfy.sh/hz-SECRET-TOPIC-123")
        t = ANSI.sub("", in_terminal(home, ["5", "n", "bad name!", "n", "test-prover_1", "b", "q"]))
        check("not changed" in t, "Settings: a name with spaces or punctuation is refused")
        hf = os.path.join(home, "handle")
        check(os.path.exists(hf) and open(hf).read().strip() == "test-prover_1", "Settings: a valid name is saved")
        check("SECRET-TOPIC" not in t and "HAZYNC_NTFY" in t and " on " in t.replace("on   ", " on "),
              "Settings: phone alerts shown as on, the topic itself never printed")
        check("COORD_URL" in t and "HAZYNC_HOME" in t and "HAZYNC_HOST" in t, "Settings: lists the environment settings")
finally:
    shutil.rmtree(work, ignore_errors=True)

if CONTROL:
    if fails:
        print(f"CONTROL: {len(fails)} check(s) failed, as they must")
        sys.exit(0)
    print("CONTROL: every check passed: this test cannot tell a pipe from a terminal")
    sys.exit(1)
print(f"{len(fails)} failure(s)")
sys.exit(1 if fails else 0)
