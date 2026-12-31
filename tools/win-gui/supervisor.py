"""The logic behind the Windows GUI, with no tkinter in it — so it can be TESTED.

⛔ WHY THE SPLIT. A supervisor whose only entry point is a window cannot be tested on a build box,
and this project's standing lesson is that a check which cannot run is a check that does not exist.
Everything here is importable and headless; `hazync_gui.py` is a thin shell over it.

## What this replaces

A contributor on Linux runs three things: the `host` binary, the `hazync-worker` Python CLI, and
`run-workers.sh`, which is a supervisor loop — start N workers, restart them on transient failure,
stop them on a configuration failure. The GUI replaces the THIRD of those. The host binary and the
worker are used exactly as they ship, which matters because `hazync-worker` is a release asset whose
source is not in this repository: a forked worker would drift from the one the fleet runs.

## The four Windows gaps, and which are fixable from out here

    import fcntl              ⛔ module-level, so the worker dies at startup   -> winshim/fcntl.py
    /tmp/hazync-gpu.lock      POSIX path                                      -> HAZYNC_GPU_LOCK
    hazync-host-x86_64-...    hardcoded Linux binary names                    -> HAZYNC_HOST
    os.killpg(..., SIGKILL)   no process groups on Windows                    -> NOT fixable here

⚠ The last one is honest residual risk: it sits on the stall/timeout path, so a worker that hangs
will raise AttributeError instead of killing its child cleanly. That needs the worker's source. It
is recorded in the README rather than papered over.

## ⛔ One worker by default on Windows, and the reason is not caution

`gpu_lock()` serialises GPU work across workers on a box. With the shim it is a REAL lock, so N
workers are safe — but if the shim is ever absent or fails, the worker's own fallback is "proceed
rather than refuse to work", and N workers would then share one GPU with no serialisation at all. On
a 4 GB card that converts "slow" into "out of memory". ⇒ Default 1, and only raise it once a run has
shown the lock working.
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import winconsole as _wc  # noqa: E402
_wc.fix()   # ⛔ BEFORE anything prints: a ✅ on a cp1252 console raises, not degrades

import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import time
import threading
import sys
import tempfile
from pathlib import Path

import cards  # noqa: E402

IS_WINDOWS = os.name == "nt"

# The canonical guest image id. A binary printing anything else produces proofs the coordinator
# rejects with EX_CONFIG, so this is the first thing checked and the only one that is fatal.
# The published libzync mainnet image (reproduce/LIBZYNC_IDS): the board verifies against it from the switch on.
CANONICAL_METHOD_ID = "46666b6f7e3d1c1c3fa599a9bcf12209e0730d6a2fb747b8bf30fac667e43c1c"

# ⭐ The guest is embedded VERBATIM in the host binary, so "is this canonical" can be answered from
# the FILE — which matters because a CUDA build on a machine with no NVIDIA driver cannot start at
# all, and "it would not run" says nothing about whether it is genuine.
# ⛔ THE GUEST IS NOT AN ELF. It is risc0's R0BF container, despite being named *.elf everywhere.
# Searching for \x7fELF finds 51 coincidental hits in this binary and none of them is the guest.
# ⛔ And it is not the FIRST R0BF hit either — measured, it was the second.
GUEST_MAGIC = b"R0BF"
GUEST_SIZE = 70_199_652
GUEST_SHA256 = "f7b87bf118050f60c45d605e2cc953668221dff95ed43072d4fd717380c08a27"   # reproduce/LIBZYNC_IDS, mainnet GUEST_ELF_SHA256

# ⭐ WHAT THE CPU PROVER COSTS, MEASURED, said to anyone who uses it (owner, 16.11: "slower — the app must say so
# honestly"). windows-prove run 42540389071 (2026-11-09, a 4-vCPU windows-latest runner, the libzync CPU host.exe):
# mainnet block 1 — the smallest block there is, one coinbase — `LZ_PROVE_RANGE_DONE 1..=1 in 1433 s`. Nothing
# bigger has been measured on a CPU, so nothing bigger is claimed.
CPU_BLOCK1_S = 1433
CPU_SENTENCE = ("Proving on the processor works on any PC, but it is much slower than on a graphics card. Measured: "
                "the smallest block there is (mainnet block 1) took about 24 minutes on a 4-core Windows machine; "
                "most blocks are bigger and take longer. A supported NVIDIA card (compute 7.0 or newer) is far faster.")

EX_CONFIG = 78      # the worker established it can never land anything — STOP, do not retry
EX_TEMPFAIL = 75    # nothing to claim right now — a busy board, not a fault

HEX64 = re.compile(r"\b[0-9a-f]{64}\b")

# ── the engine (OpenVM) prover beside the product host ───────────────────────────────────────────────────────────
#
# ⭐ ON THE ENGINE THE PROVING IS hzengine.exe's, AND host.exe ONLY DRIVES IT (engine/RELEASE_TOOLING.md). The worker
# runs `host prove-range-bridge` / `fold-range` / `seg-po2` exactly as before; with HAZYNC_ENGINE (hzengine) and
# HAZYNC_ENGINE_KEYS (the image's key folder) in its environment the host hands every proof to the engine and
# `host method-id` prints the ENGINE image id, read from <keys>/image.json (prover/host/src/engine_backend.rs).
# So the app's model stays "one prover path, host.exe": the engine's two parts are found BESIDE it, in the layout the
# installer writes (prover\host.exe, prover\hzengine.exe + cudart64_12.dll, prover\keys\ = the release's
# hazync-keys-core.tar.gz unpacked). The person's own HAZYNC_ENGINE / HAZYNC_ENGINE_KEYS win over that layout.
# ⚠ A host.exe with no hzengine.exe beside it and no such environment is a RISC Zero host, handled as it always was.
ENGINE_EXE_NAMES = ("hzengine.exe", "hzengine")
ENGINE_KEYS_DIR = "keys"
# What the key tarball holds (scripts/package-release.sh KEYFILES). The host reads image.json; hzengine the rest.
ENGINE_KEY_FILES = ("sdk.pk", "agg.vk", "openvm.toml", "guest.vmexe", "baseline.json", "image.json", "vk.bin")
# The core image this app is built for, on the engine: the PUBLISHED core image, reproduce/engine-release.tsv's core
# mainnet record (set at the Stage 4 freeze, 01.12.2026; moved for v1.0.0-beta.3, 07.12.2026; test_engine.py checks
# the two constants against it). The board's own answer, board_image, always wins over it.
CANONICAL_ENGINE_IMAGE_ID = "f59101e1cd98679ece7a9a46b04de150fb7d5e891855b6fa9986869fb8b66ecb"
# The core image's key pin (SHA-256 of keys\vk.bin), from the same record: a key folder whose vk.bin is not this key is
# refused (review R3-6 #9).
CANONICAL_ENGINE_VK_PIN = "69ed5f10c30eb46991ef7179c808e0bb2f8c4146ea6b8420dde5c4240dd2a3ea"


def engine_sidecar(host_path, base_env=None):
    """{"engine", "keys", "source"} when `host_path` drives the engine prover, else None.

    `source` is "environment" (the person's HAZYNC_ENGINE + HAZYNC_ENGINE_KEYS, both set) or "beside" (hzengine.exe in
    the host's own folder, keys\ beside it). The keys folder is NOT required to exist here: check_engine says what is
    missing, which is more use to a person than silently falling back to a RISC Zero reading of the same host."""
    env = base_env if base_env is not None else os.environ
    e, k = env.get("HAZYNC_ENGINE", ""), env.get("HAZYNC_ENGINE_KEYS", "")
    if e and k:
        return {"engine": e, "keys": k, "source": "environment"}
    if not host_path:
        return None
    try:
        d = Path(host_path).resolve().parent
    except OSError:
        return None
    for n in ENGINE_EXE_NAMES:
        if (d / n).is_file():
            return {"engine": str(d / n), "keys": str(d / ENGINE_KEYS_DIR), "source": "beside"}
    return None


def engine_env(host_path, base_env=None):
    """`base_env` (default os.environ) plus HAZYNC_ENGINE / HAZYNC_ENGINE_KEYS when the host drives the engine."""
    env = dict(base_env if base_env is not None else os.environ)
    side = engine_sidecar(host_path, env)
    if side:
        env["HAZYNC_ENGINE"], env["HAZYNC_ENGINE_KEYS"] = side["engine"], side["keys"]
        # the host verifies with the key only when told where it is AND what it must hash to (verify-any: "set
        # HAZYNC_ENGINE_VK and HAZYNC_ENGINE_VK_PIN"); without them the worker's selftest failed on every install
        # (v1.0.1 on Xesktop, 19.12.2026). ⛔ The pin is the release's PUBLISHED key, never a hash of the file on
        # disk: a self-hash would make any swapped vk.bin "pinned" (an OpenVM key is not self-certifying).
        vk = Path(side["keys"]) / "vk.bin"
        # Both or neither: a person's own HAZYNC_ENGINE_VK or _PIN is left as theirs, never paired with the other half
        # from here (a stale pin beside this key would make the host refuse, and say nothing about why).
        if vk.is_file() and CANONICAL_ENGINE_VK_PIN and not (env.get("HAZYNC_ENGINE_VK") or env.get("HAZYNC_ENGINE_VK_PIN")):
            env["HAZYNC_ENGINE_VK"], env["HAZYNC_ENGINE_VK_PIN"] = str(vk), CANONICAL_ENGINE_VK_PIN
    return env


def classify_prover(host_path, base_env=None):
    """classify_host() of the binary that does the PROVING: hzengine.exe when `host_path` drives the engine, else the
    host itself. ⛔ On the engine host.exe is the CPU build of the driver whatever the engine is, so reading host.exe
    called every install "the processor": no card was given to a worker, the app said it was proving on the CPU, and
    the GPU sat idle in the app's own panel (Xesktop, 20.12.2026)."""
    side = engine_sidecar(host_path, base_env)
    return classify_host(side["engine"] if side else host_path)


def missing_engine_keys(keys_dir):
    """The key files the engine needs that are not in `keys_dir` (all of them when the folder is absent)."""
    d = Path(keys_dir)
    return [f for f in ENGINE_KEY_FILES if not (d / f).is_file()]


def check_engine(side):
    """(ok, sentence, fatal) for the engine's two parts: hzengine.exe can start here, and the key folder is whole.

    ⛔ The CUDA hzengine.exe imports nvcuda.dll, exactly like the CUDA host did (exit 127 on a GPU-less CI runner,
    engine-windows run 45655298948), so "it would not start" is said as a driver fact, never as a bad download."""
    exe = Path(side["engine"])
    if not exe.is_file():
        return False, f"the engine prover {exe} is not there", True
    gone = missing_engine_keys(side["keys"])
    if gone:
        return False, (f"the engine's key folder {side['keys']} is missing {', '.join(gone)}: unpack the release's "
                       "hazync-keys-core.tar.gz there (or reinstall Hazync)"), True
    info = classify_host(exe)
    if info["kind"] == "cuda" and not info["driver_present"]:
        return False, (f"{exe} is the CUDA build of the engine prover and no NVIDIA driver was found, so Windows "
                       "cannot load it here. That is not a bad download: install the NVIDIA driver, or use the "
                       "engine prover's CPU build on this machine."), True
    kind = {"cuda": "the CUDA build of hzengine", "cpu": "the CPU build of hzengine"}.get(info["kind"], "hzengine")
    return True, f"{kind} ({exe}) with the key folder {side['keys']}", False


class CheckResult:
    """One named check with a verdict, its evidence, and whether it blocks starting."""

    def __init__(self, name, ok, detail, fatal=False):
        self.name, self.ok, self.detail, self.fatal = name, ok, detail, fatal

    def __repr__(self):
        return f"<{'ok' if self.ok else 'FAIL'} {self.name}: {self.detail}>"


def run_stream(cmd, env=None, timeout=60, on_line=None):
    """Run a command, delivering each output line to `on_line` AS IT ARRIVES. (rc, full output)

    ⛔⛔ WHY THIS EXISTS. _run uses subprocess.run(capture_output=True), which hands back everything
    only when the process EXITS. For a 2,875 s prove that means forty minutes of a window saying
    "running…" and nothing else — reported from a real machine as "there isn't any form of progress
    being shown". The prover is not silent at all; it prints

        execution 10.1 s   3 segments, 0.9 MB (streamed)
          0/2 segments  10s elapsed, ~0s left
          1/2 segments  16s elapsed, ~16s left

    and every line of that was being buffered away. A long job that shows nothing is
    indistinguishable from a hung one, and the honest reading of a frozen window is "it broke".

    ⚠ THE TIMEOUT IS A WATCHDOG THREAD, NOT A CHECK IN THE LOOP. Checking the clock as each line
    arrives cannot fire when the process goes SILENT, which is exactly the case a timeout is for.
    """
    buf = []
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, encoding="utf-8", errors="replace", env=env, bufsize=1)
    except FileNotFoundError:
        return 127, f"not found: {cmd[0]}"
    except OSError as e:
        return -1, f"could not run {cmd[0]}: {e}"

    killer = threading.Timer(timeout, p.kill)
    killer.daemon = True
    killer.start()
    try:
        for raw in p.stdout:
            buf.append(raw)
            if on_line:
                # ⚠ A progress line may be rewritten in place with \r rather than ended with \n,
                # so one read can carry several updates. Split them out instead of showing one
                # very long line that only ever grows.
                for part in raw.replace("\r\n", "\n").rstrip("\n").split("\r"):
                    if part.strip():
                        on_line(part.rstrip())
    except Exception as e:          # noqa: BLE001 - reporting a run must not raise
        buf.append(f"\n(reading output failed: {e})\n")
    finally:
        killer.cancel()
        try:
            p.stdout.close()
        except Exception:           # noqa: BLE001
            pass
    rc = p.wait()
    out = "".join(buf)
    if rc != 0 and not out.strip():
        out = f"(no output; exited {rc})"
    return rc, out


def _run(cmd, env=None, timeout=60):
    """(rc, combined output). Never raises — a missing binary is a result, not a crash."""
    try:
        # ⛔ encoding= MUST match what the child is told to emit. worker_env sets
        # PYTHONIOENCODING=utf-8; `text=True` alone decodes with the LOCALE encoding, which on
        # Windows is cp1252 -- so the pair would turn every non-ASCII character into mojibake and
        # make the fix look like a different bug. errors="replace" stays: a diagnostic must never
        # fail while reporting a failure.
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           env=env, encoding="utf-8", errors="replace")
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except FileNotFoundError:
        return 127, f"not found: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return -1, f"timed out after {timeout}s: {' '.join(map(str, cmd))}"
    except OSError as e:
        return -1, f"could not run {cmd[0]}: {e}"


# ── what KIND of host binary is this? ────────────────────────────────────────────────────────────
#
# ⛔⛔ WHY THIS MATTERS MORE THAN IT LOOKS. A CUDA-linked host imports `nvcuda.dll`, the CUDA DRIVER
# api, which ships with the NVIDIA driver and NOT with the CUDA redist. On a machine with no NVIDIA
# driver, Windows cannot LOAD the image at all — so the exe does not run, and the failure says
# "command not found" or raises a module error, which reads as a missing or corrupt download.
#
# 📏 Measured 2026-10-04: the Windows CUDA host imports exactly 21 DLLs and `nvcuda.dll` is the only
# CUDA one — `cudart` is statically linked and does not appear. So the import table is the reliable
# way to tell the builds apart, and it can be read WITHOUT running anything.
#
# ⇒ Telling someone "this is the CUDA build and this machine has no NVIDIA driver" is a different
# and far more useful message than "the binary did not start".


def imported_dlls(path):
    """The DLLs a PE64 imports, read from the file. [] if it is not a PE64 or cannot be parsed."""
    try:
        data = Path(path).read_bytes()
    except OSError:
        return []
    if data[:2] != b"MZ":
        return []
    try:
        pe = struct.unpack_from("<I", data, 0x3C)[0]
        if data[pe:pe + 4] != b"PE\0\0":
            return []
        coff = pe + 4
        nsec, = struct.unpack_from("<H", data, coff + 2)
        opt_size, = struct.unpack_from("<H", data, coff + 16)
        opt = coff + 20
        if struct.unpack_from("<H", data, opt)[0] != 0x20B:      # PE32+ only
            return []
        imp_rva = struct.unpack_from("<I", data, opt + 112 + 8)[0]
        secs = []
        st = opt + opt_size
        for i in range(nsec):
            o = st + i * 40
            vsize, vaddr, rawsize, rawptr = struct.unpack_from("<IIII", data, o + 8)
            secs.append((vaddr, vsize, rawptr, rawsize))

        def off(rva):
            for vaddr, vsize, rawptr, rawsize in secs:
                if vaddr <= rva < vaddr + max(vsize, rawsize):
                    return rawptr + (rva - vaddr)
            return None

        base, out, i = off(imp_rva), [], 0
        if base is None:
            return []
        while True:
            f = struct.unpack_from("<IIIII", data, base + i * 20)
            if not any(f):
                break
            no = off(f[3])
            if no is None:
                break
            out.append(data[no:data.index(b"\0", no)].decode("latin1"))
            i += 1
        return out
    except (struct.error, ValueError, IndexError):
        return []


# ⛔ DLLs every supported Windows (10 1809+/11) has, so a prover importing only these starts on a fresh office PC
# (review of a04038ce, M1). The Universal CRT ships with Windows 10 (`api-ms-win-crt-*` resolve to ucrtbase.dll); the
# Visual C++ runtime (VCRUNTIME140*.dll, MSVCP140.dll, VCOMP140.dll) does NOT, and is what a dynamically linked MSVC
# build needs — present on CI runners, absent on plenty of real machines.
SYSTEM_DLLS = frozenset(d.lower() for d in (
    "kernel32.dll", "ntdll.dll", "advapi32.dll", "bcrypt.dll", "bcryptprimitives.dll", "ws2_32.dll", "mswsock.dll",
    "user32.dll", "gdi32.dll", "shell32.dll", "shlwapi.dll", "ole32.dll", "oleaut32.dll", "combase.dll", "rpcrt4.dll",
    "userenv.dll", "secur32.dll", "crypt32.dll", "ncrypt.dll", "dbghelp.dll", "psapi.dll", "iphlpapi.dll",
    "powrprof.dll", "version.dll", "setupapi.dll", "cfgmgr32.dll", "winmm.dll", "ucrtbase.dll", "synchronization.dll"))
# The CUDA host may also import the driver's DLL (it comes with the NVIDIA driver) and the CUDA runtime shipped beside it.
CUDA_DLLS = ("nvcuda.dll", "cudart64_")


def foreign_imports(dlls, cuda=False):
    """The imported DLLs that are NOT part of Windows (nor, for the CUDA host, the driver's and the shipped cudart)."""
    out = []
    for d in dlls:
        low = d.lower()
        if low in SYSTEM_DLLS or low.startswith("api-ms-win-") or low.startswith("ext-ms-win-"):
            continue
        if cuda and (low == CUDA_DLLS[0] or low.startswith(CUDA_DLLS[1])):
            continue
        out.append(d)
    return sorted(set(out), key=str.lower)


def classify_host(path):
    """What kind of prover is this, and can it start here? A dict, never an exception.

    Keys: kind ("cuda"/"cpu"/"unknown"), needs_driver, driver_present, dlls, size, startable.
    """
    dlls = [d.lower() for d in imported_dlls(path)]
    cuda = "nvcuda.dll" in dlls
    driver = driver_present()
    try:
        size = Path(path).stat().st_size
    except OSError:
        size = 0
    return {
        "kind": "cuda" if cuda else ("cpu" if dlls else "unknown"),
        "needs_driver": cuda,
        "driver_present": driver,
        "dlls": dlls,
        "size": size,
        # ⚠ "startable" is about LOADING the image, not about proving. A CPU build is startable
        # everywhere; a CUDA build needs the driver's nvcuda.dll present.
        "startable": (driver or not cuda) if dlls else None,
    }


def driver_present():
    """Is an NVIDIA driver installed? ⚠ Not 'is there a GPU' — nvcuda.dll is what loading needs."""
    if IS_WINDOWS:
        root = os.environ.get("SystemRoot", r"C:\Windows")
        if (Path(root) / "System32" / "nvcuda.dll").is_file():
            return True
    rc, _ = _run(["nvidia-smi", "-L"], timeout=20)
    return rc == 0


def host_kind_sentence(info):
    """One sentence a person can act on, from classify_host()."""
    if info["kind"] == "unknown":
        return "not a Windows executable this can read — is it the right file?"
    if info["kind"] == "cpu":
        return f"the CPU build ({info['size'] / 1e6:.0f} MB) — runs anywhere, slower, no GPU needed"
    if info["driver_present"]:
        return f"the CUDA build ({info['size'] / 1e6:.0f} MB) and an NVIDIA driver is present"
    return (f"the CUDA build ({info['size'] / 1e6:.0f} MB), but NO NVIDIA driver was found. It "
            f"imports nvcuda.dll, so Windows cannot even load it on this machine — that is not a "
            f"bad download. Use the CPU build here, or install the NVIDIA driver.")


def verify_embedded_guest(path):
    """(ok, detail) — is the canonical guest embedded in this binary? Reads the file, runs nothing.

    ⚠ This establishes the GUEST, not the image id. The id is computed from the guest, and no
    MSVC-linked build can recompute it (risc0-zkvm-platform's sys_alloc_aligned is an unresolved
    external under link.exe), which is exactly why the project carries a second pin for the guest's
    own sha256.
    """
    try:
        data = Path(path).read_bytes()
    except OSError as e:
        return False, f"cannot read it: {e}"
    start = 0
    hits = 0
    while True:
        i = data.find(GUEST_MAGIC, start)
        if i < 0:
            break
        start, hits = i + 1, hits + 1
        if i + GUEST_SIZE <= len(data):
            if hashlib.sha256(data[i:i + GUEST_SIZE]).hexdigest() == GUEST_SHA256:
                return True, f"canonical guest embedded at offset {i:,} ({GUEST_SIZE:,} bytes)"
    return False, (f"no embedded {GUEST_SIZE:,}-byte guest matched the pin "
                   f"({hits} R0BF marker(s) checked)")


# ⛔ A HARD WALL-CLOCK DEADLINE and a size cap for the one board question asked before Start (review of c881d582, M2):
# nethttp's timeout is per socket operation, its body read is unbounded, and its certificate ladder ends in a pip
# install (up to 180 s; in the frozen app `Hazync.exe -m pip` is not pip at all). None of that belongs in front of Start.
BOARD_DEADLINE_S = 8
BOARD_BODY_CAP = 64 * 1024


def board_address_problem(coord):
    """None if `coord` is an address the app may ask, else why not (review L2): http(s) only, and plain http
    only to this machine itself."""
    from urllib.parse import urlparse
    try:
        u = urlparse(coord or "")
    except ValueError:
        return "not a web address"
    if u.scheme not in ("http", "https") or not u.hostname:
        return f"{coord!r} is not an http(s) address"
    if u.scheme == "http" and u.hostname not in ("localhost", "127.0.0.1", "::1"):
        return f"{coord} is plain http, not HTTPS: anyone on the way can change what it says"
    return None


def board_image(coord, deadline=BOARD_DEADLINE_S):
    """(image id, why) — the image the board checks proofs against right now (its /api/meta `method_id`).

    ⭐ THE BOARD, NOT THIS FILE, DECIDES WHICH PROOFS LAND. CANONICAL_METHOD_ID is the image this app was built for,
    and a re-baseline moves the board without moving any installed app: the window then said "canonical" about a
    prover whose every proof the board would reject (the worker finds out only on its first SUBMIT, an hour of GPU
    later), or refused a prover that matched the board because the app was older than it. So Start asks the board
    first, and the pin is only the answer when the board cannot be asked.
    ⚠ (None, why) on ANY failure, `why` saying which (review M3): an unreachable board must not stop a box that is
    otherwise fine, but "could not ask" and "asked, and it said nothing usable" are different facts.
    ⚠ The answer is only ever COMPARED: nothing is downloaded or run because of it.
    """
    if not coord:
        return None, "no board address set"
    bad = board_address_problem(coord)
    if bad and "plain http" not in bad:
        return None, bad
    import ssl
    import urllib.error
    import urllib.request
    url = coord.rstrip("/") + "/api/meta"
    box = {}

    def ask():
        try:
            import nethttp   # noqa: E402 - for its shipped intermediates and CA-bundle context; no pip, no curl
            ctxs = [None, nethttp._with_extra(ssl.create_default_context())]
            alt = nethttp._certifi_context()
            if alt is not None:
                ctxs.append(alt)
        except Exception:    # noqa: BLE001
            ctxs = [None]
        last = None
        for ctx in ctxs:
            try:
                req = urllib.request.Request(url, headers={"Accept": "application/json",
                                                           "User-Agent": "hazync-win-gui"})
                with urllib.request.urlopen(req, timeout=deadline, context=ctx) as r:
                    box["raw"] = r.read(BOARD_BODY_CAP + 1)
                return
            except urllib.error.HTTPError as e:
                box["err"] = f"the board answered HTTP {e.code}"
                return
            except Exception as e:   # noqa: BLE001
                last = e
                if not ("CERTIFICATE" in str(e).upper() or isinstance(getattr(e, "reason", None), ssl.SSLError)):
                    break
        box["err"] = f"could not reach {url}: {last}"

    t = threading.Thread(target=ask, daemon=True)
    t.start()
    t.join(deadline + 1)
    if t.is_alive():
        return None, f"the board did not answer within {deadline} s"
    if "err" in box:
        return None, box["err"]
    raw = box.get("raw") or b""
    if len(raw) > BOARD_BODY_CAP:
        return None, f"the board's answer was over {BOARD_BODY_CAP // 1024} KB, so it was not read"
    try:
        t_id = json.loads(raw.decode("utf-8", "replace")).get("method_id")
    except (ValueError, AttributeError):
        return None, "the board answered, but not with JSON"
    t_id = t_id.lower() if isinstance(t_id, str) else ""
    if not HEX64.fullmatch(t_id):
        return None, "the board answered without a valid method_id"
    return t_id, ""


def board_method_id(coord, timeout=BOARD_DEADLINE_S):
    """The board's image id, or None (board_image without the reason)."""
    return board_image(coord, timeout)[0]


def installed_provers():
    """{kind: path} of the provers installed WITH this app (the installer's prover\ and prover-cpu\), {} from
    source. Named in a mismatch, because a chosen path is sticky and an upgrade replaces only these (review M4)."""
    if not getattr(sys, "frozen", False):
        return {}
    base = Path(sys.executable).resolve().parent
    out = {}
    for kind, sub in (("cuda", "prover"), ("cpu", "prover-cpu")):
        p = base / sub / "host.exe"
        if p.is_file():
            out[kind] = str(p)
    return out


def check_host_binary(host_path, board_id=None, board_why=""):
    """⛔ THE CHECK THAT MATTERS: does this binary carry the METHOD_ID the board accepts?

    `board_id` is the board's own answer (board_image). When it is known it is the one compared
    against; when it is None (board unreachable, or no coordinator given) the image this app was
    built for (CANONICAL_METHOD_ID) stands in for it, as it always did, and `board_why` says why.

    ⚠ Parsed as "the first 64-hex token in the output", because `host method-id` prints the digest
    AND a `u32x8` decomposition, and a looser match would pick up the words. Measured output:

        METHOD_ID 46666b6f7e3d1c1c3fa599a9bcf12209e0730d6a2fb747b8bf30fac667e43c1c
          u32x8   [3818667142, ...]
    """
    host = Path(host_path)
    if not host.is_file():
        return CheckResult("host binary", False, f"no such file: {host}", fatal=True)
    info = classify_host(host)
    side = engine_sidecar(host)
    if side:
        return _check_engine_host(host, info, side, board_id, board_why)
    rc, out = _run([str(host), "method-id"], timeout=120)
    if rc != 0:
        # ⛔⛔ A BINARY THAT WILL NOT START IS NOT THE SAME AS A BAD BINARY, and conflating them sent
        # a real user looking for a corrupt download. A CUDA build imports nvcuda.dll from the
        # NVIDIA driver; with no driver, Windows cannot load the image at all.
        # ⇒ Fall back to reading the guest out of the FILE, and report the two facts separately.
        ok, detail = verify_embedded_guest(host)
        # ⚠ (review L4) "genuine" here means "carries the image THIS APP was built for"; whether the BOARD accepts it
        # needs the prover to run, so the sentence says which of the two it knows.
        known = ("it carries the image this app was built for (" + detail + ")"
                 + (", which is not the board's current one" if board_id and board_id != CANONICAL_METHOD_ID else ""))
        if info["kind"] == "cuda" and not info["driver_present"]:
            msg = (f"{host} is the CUDA build and no NVIDIA driver was found, so Windows cannot load "
                   "it here. " + ("The file itself is intact: " + known + ". Use the CPU build "
                                  "on this machine, or install the NVIDIA driver."
                                  if ok else "And " + detail + "."))
            return CheckResult("host binary", False, msg, fatal=True)
        if ok:
            return CheckResult("host binary", False,
                               f"`method-id` exited {rc} so the id could not be read, but {known}. "
                               f"Output: {out.strip()[:120]}", fatal=True)
        return CheckResult("host binary", False,
                           f"`method-id` exited {rc} and {detail}. Output: {out.strip()[:140]}",
                           fatal=True)
    m = HEX64.search(out)
    if not m:
        return CheckResult("host binary", False, f"no image id in output: {out.strip()[:160]}",
                           fatal=True)
    got = m.group(0)
    if board_id:
        if got != board_id:
            # ⚠ Which side moved decides what the person should do, so say which.
            if got == CANONICAL_METHOD_ID:
                fix = ("The board has moved to a new image since this copy of Hazync was made: "
                       "install the latest Hazync from https://github.com/hazync/hazync/releases/latest "
                       "(it carries the matching prover).")
            else:
                fix = ("Use the prover from the latest release "
                       "(https://github.com/hazync/hazync/releases/latest), or install the latest Hazync.")
            # ⚠ (review M4) the prover in use is a remembered path; an upgrade replaces only the installed ones. Name
            # both, or "install the latest Hazync" loops: installed, and the old path is checked again.
            other = [p for p in installed_provers().values()
                     if Path(p).resolve() != host.resolve()]
            if other:
                fix += f" The prover installed with Hazync is {other[0]}: choose it under Advanced → Options."
            return CheckResult("host binary", False,
                               f"the prover {host} makes image {got[:16]}…, but the board checks proofs "
                               f"against {board_id[:16]}…, so every proof would be rejected "
                               f"(exit {EX_CONFIG}). {fix}", fatal=True)
        note = ("" if got == CANONICAL_METHOD_ID else
                f" (not the {CANONICAL_METHOD_ID[:8]}… this app was built for: the board's is the one that counts)")
        return CheckResult("host binary", True,
                           f"METHOD_ID {got[:16]}… matches the board{note} — {host_kind_sentence(info)}")
    unasked = f" (the board's image is unknown: {board_why}; checked against the image this app was built for)" \
        if board_why else ""
    if got != CANONICAL_METHOD_ID:
        return CheckResult("host binary", False,
                           f"the prover {host}: METHOD_ID is {got}, NOT the canonical {CANONICAL_METHOD_ID}. "
                           f"Proofs from this binary would be rejected (exit {EX_CONFIG}).{unasked}",
                           fatal=True)
    return CheckResult("host binary", True,
                       f"canonical METHOD_ID {got[:16]}…{unasked} — {host_kind_sentence(info)}")


def _check_engine_host(host, info, side, board_id, board_why):
    """check_host_binary for a host that drives the engine: hzengine and its keys first, then the image id the host
    reads from the keys (image.json), compared with the board's (or, unknown, with CANONICAL_ENGINE_IMAGE_ID).
    ⚠ No embedded-guest fallback: an engine image is not inside host.exe, it is the key folder."""
    ok, why, fatal = check_engine(side)
    if not ok:
        return CheckResult("host binary", False, why, fatal=fatal)
    # review R3-6 #9 (28.11.2026): image.json is only a label; the key is vk.bin. Ask the host for the image the KEY
    # itself commits to (HAZYNC_ENGINE_VK + _PIN: the host decodes vk.bin and derives the id, engine_backend.rs
    # board_key), require image.json to name the same image, and, once the release publishes it, the key to be the
    # published one. The id compared with the board below is the key's.
    vk_path = Path(side["keys"]) / "vk.bin"
    try:
        pin = hashlib.sha256(vk_path.read_bytes()).hexdigest()
    except OSError as e:
        return CheckResult("host binary", False, f"cannot read {vk_path}: {e}", fatal=True)
    if CANONICAL_ENGINE_VK_PIN and pin != CANONICAL_ENGINE_VK_PIN:
        return CheckResult("host binary", False,
                           f"the engine key in {side['keys']} ({pin[:16]}…) is not this release's published key "
                           f"({CANONICAL_ENGINE_VK_PIN[:16]}…): reinstall Hazync to get the matching keys "
                           "(https://github.com/hazync/hazync/releases/latest)", fatal=True)
    ids = []
    for extra in (None, {"HAZYNC_ENGINE_VK": str(vk_path), "HAZYNC_ENGINE_VK_PIN": pin}):
        # the first run must have NO key, so the host reads image.json; engine_env() now sets the key for the worker,
        # so it is taken out here (else both runs read the key and a mixed key folder could never be caught)
        e = engine_env(host)
        if extra is None:
            e.pop("HAZYNC_ENGINE_VK", None); e.pop("HAZYNC_ENGINE_VK_PIN", None)
        else:
            e.update(extra)
        rc, out = _run([str(host), "method-id"], env=e, timeout=120)
        m = HEX64.search(out or "") if rc == 0 else None
        if not m:
            return CheckResult("host binary", False,
                               f"`method-id` with the engine prover exited {rc} and printed no image id: "
                               f"{(out or '').strip()[:160]}", fatal=True)
        ids.append(m.group(0))
    if ids[0] != ids[1]:
        return CheckResult("host binary", False,
                           f"the engine keys in {side['keys']} disagree: image.json names {ids[0][:16]}…, the key "
                           f"(vk.bin) is image {ids[1][:16]}…. Reinstall Hazync to get one release's keys.", fatal=True)
    got = ids[1]
    want = board_id or CANONICAL_ENGINE_IMAGE_ID
    if got != want:
        whose = "the board checks proofs against" if board_id else "this app was built for"
        unasked = f" (the board's image is unknown: {board_why})" if (board_why and not board_id) else ""
        return CheckResult("host binary", False,
                           f"the engine keys in {side['keys']} are for image {got[:16]}…, but {whose} "
                           f"{want[:16]}…, so every proof would be rejected (exit {EX_CONFIG}){unasked}. "
                           "Install the latest Hazync (https://github.com/hazync/hazync/releases/latest): it "
                           "carries the matching keys.", fatal=True)
    return CheckResult("host binary", True,
                       f"engine image {got[:16]}… " + ("matches the board" if board_id else "is the one this app was built for")
                       + f" — {why}")


def prover_image(host_path, timeout=120):
    """The image id `host method-id` prints, or None (not there, will not run, or printed none). With the engine beside
    the host (engine_sidecar) the host is asked in the engine's environment, so this is the ENGINE image id."""
    if not host_path or not Path(host_path).is_file():
        return None
    rc, out = _run([str(host_path), "method-id"], env=engine_env(host_path), timeout=timeout)
    m = HEX64.search(out or "") if rc == 0 else None
    return m.group(0) if m else None


def installed_worker():
    """The hazync-worker installed WITH this app (beside Hazync.exe, firstrun.install_dir), or "" from source."""
    if not getattr(sys, "frozen", False):
        return ""
    p = Path(sys.executable).resolve().parent / "hazync-worker"
    return str(p) if p.is_file() else ""


_WORKER_VERSION_RE = re.compile(rb'^VERSION = "([^"\r\n]*)"', re.M)


def worker_facts(worker_path):
    """What the worker FILE says about itself, read without running it: {"version": stamped version ("dev" from a
    checkout, "" when unreadable), "lzleaf": True when it reads the board's leaf bundles}.

    ⭐ THE CHEAPEST RELIABLE SIGNAL (11-18). A worker from before libzync cannot read the board's LZLEAF input files,
    falls back to replaying from block 1 and fails every claim with a 404 at block 2. Every worker that can read them
    names the magic in its source (bundle_name, fetch_bundles), so its absence is decisive; package-release.sh stamps
    VERSION, which says how old it is."""
    try:
        data = Path(worker_path).read_bytes()
    except OSError:
        return {"version": "", "lzleaf": False}
    m = _WORKER_VERSION_RE.search(data)
    return {"version": m.group(1).decode("ascii", "replace") if m else "", "lzleaf": b"LZLEAF" in data}


def _version_tuple(v):
    m = re.match(r"^v?(\d+)\.(\d+)\.(\d+)", v or "")
    return tuple(int(x) for x in m.groups()) if m else None


def worker_is_older(facts, than):
    """True when `facts` (worker_facts) is a worker that cannot read the board's files, or is stamped older than `than`."""
    if not facts.get("lzleaf"):
        return True
    a, b = _version_tuple(facts.get("version")), _version_tuple(than.get("version")) if than else None
    return bool(a and b and a < b)


def stale_worker_advice(worker, installed=None, facts=worker_facts):
    """What to say about a remembered worker that is an old copy, and the fix (as stale_prover_advice). None if fine.

    `installed` defaults to installed_worker(). Stale = cannot read the board's LZLEAF files, or stamped older than the
    installed one."""
    installed = installed_worker() if installed is None else installed
    if not worker or not Path(worker).is_file():
        return None
    f = facts(worker)
    other = installed if installed and not _same_file(installed, worker) else ""
    fi = facts(other) if other else None
    if not worker_is_older(f, fi):
        return None
    ver = f" (version {f['version']})" if f.get("version") else ""
    said = (f"The Hazync client Hazync is set to use, {worker}{ver}, is an old copy"
            + (": it cannot read the board's input files, so every block it claimed would fail."
               if not f.get("lzleaf") else ", older than the one installed with Hazync."))
    if fi and fi.get("lzleaf"):
        return {"head": "Stopped — the Hazync client in use is an old copy",
                "text": said + f" The client installed with Hazync, {other}, can: use that one.",
                "action": "switch", "kind": None, "path": "", "worker": other}
    return {"head": "Stopped — this needs a look",
            "text": said + " Install the latest Hazync, which carries a current client.",
            "action": "update", "kind": None, "path": ""}


def merge_advice(prover, worker):
    """One fix for the card when both the prover and the worker are old copies (either may be None)."""
    if not (prover and worker):
        return prover or worker
    both = prover.get("action") == "switch" and worker.get("action") == "switch"
    return {"head": ("Stopped \u2014 the prover and the Hazync client in use are old copies" if both
                     else prover["head"]),
            "text": prover["text"] + " " + worker["text"],
            "action": "switch" if both else "update",
            "kind": prover.get("kind"), "path": prover.get("path", "") if both else "",
            "worker": worker.get("worker", "") if both else ""}


def check_worker_current(worker_path):
    """Fatal when the worker cannot read the board's input files (worker_facts): it would fail every claim."""
    f = worker_facts(worker_path)
    if not f["lzleaf"]:
        return CheckResult("worker version", False,
                           f"{worker_path} is an old Hazync client{' (version ' + f['version'] + ')' if f['version'] else ''}"
                           ": it cannot read the board's input files, so every block it claimed would fail. "
                           "Use the client installed with the latest Hazync.", fatal=True)
    return CheckResult("worker version", True,
                       f"reads the board's input files (version {f['version'] or 'unknown'})")


def _same_file(a, b):
    try:
        return Path(a).resolve() == Path(b).resolve()
    except OSError:
        return str(a) == str(b)


def stale_prover_advice(host, got, board_id, kind="cuda", installed=None, image_of=None):
    """What to tell a person whose prover makes the wrong image, and the one fix to offer. None when it matches.

    ⛔ (11-18, v0.26.1 on a real laptop) the startup check said "Download the prover again", which changes nothing: the
    prover path is REMEMBERED across upgrades (installed_provers, review M4) and still pointed at an old host.exe making
    the v1 image 37987b85. So this names the remembered path and its image, and offers what actually fixes it:
      * "switch": an installed prover (prover\\ or prover-cpu\\ beside the app) that is a different file and makes the
        board's image -- one click, the same switch as the Start flow's "Use the installed prover?";
      * "update": the remembered prover IS the installed one (or none installed matches) -- install the latest Hazync.
        When the board's image is not the one this app was built for, the board has moved on and the headline says
        "Update Hazync to keep proving": that is not a fault on this PC.
    Returns {"head", "text", "action" ("switch" | "update" | None), "kind", "path"}. `installed` defaults to
    installed_provers(); `image_of` to prover_image (runs the installed prover, so call it off the Tk thread)."""
    canonical = CANONICAL_ENGINE_IMAGE_ID if engine_sidecar(host) else CANONICAL_METHOD_ID
    want = board_id or canonical
    if not got or got == want:
        return None
    installed = installed_provers() if installed is None else installed
    image_of = image_of or prover_image
    inst = installed.get(kind) or ""
    others = [(k, p) for k, p in ([(kind, inst)] if inst else []) + [(k, p) for k, p in installed.items() if k != kind]
              if p and not _same_file(p, host)]
    said = (f"The prover Hazync is set to use, {host}, makes image {got[:8]}..., "
            f"but the board only accepts proofs of image {want[:8]}..., so every proof it made would be rejected.")
    for k, p in others:
        if image_of(p) == want:
            return {"head": "Stopped \u2014 the prover in use is an old copy",
                    "text": said + f" The prover installed with Hazync, {p}, makes the board's image: use that one.",
                    "action": "switch", "kind": k, "path": p}
    moved = bool(board_id) and board_id != canonical
    if moved:
        return {"head": "Update Hazync to keep proving",
                "text": said + " The board has moved to a new image since this copy of Hazync was made; "
                               "the latest Hazync carries the matching prover.",
                "action": "update", "kind": kind, "path": ""}
    if installed and any(_same_file(p, host) for p in installed.values()):
        return {"head": "Stopped \u2014 this needs a look",
                "text": said + " That is the prover installed with Hazync, so install the latest Hazync to replace it.",
                "action": "update", "kind": kind, "path": ""}
    if installed:
        return {"head": "Stopped \u2014 this needs a look",
                "text": said + " The prover installed with Hazync does not make it either: install the latest Hazync.",
                "action": "update", "kind": kind, "path": ""}
    return {"head": "Stopped \u2014 this needs a look",
            "text": said + " Choose a prover from the latest release under Advanced > Options "
                           "(https://github.com/hazync/hazync/releases/latest).",
            "action": None, "kind": kind, "path": ""}


# ⛔⛔ nvidia-smi IS NOT ALWAYS ON PATH, AND "NOT ON PATH" IS NOT "NO GPU". The driver normally
# drops it in System32, but older and some OEM installs leave it only under
# C:\Program Files\NVIDIA Corporation\NVSMI, which is not on PATH. Before this, that machine was
# told "No NVIDIA driver was found" and sent to the CPU build -- so somebody with a perfectly good
# card would quietly take the ~13x slowdown measured on 2026-10-07, and never know why.
# ⚠ The fallbacks are tried only after PATH, so a normal install is unaffected.
_NVSMI_FALLBACKS = (
    r"C:\Windows\System32\nvidia-smi.exe",
    r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe",
)


def nvidia_smi():
    """Where nvidia-smi is, or "nvidia-smi" to let PATH try. Never None: the caller still runs it."""
    found = shutil.which("nvidia-smi")
    if found:
        return found
    for cand in _NVSMI_FALLBACKS:
        expanded = os.path.expandvars(cand)
        if os.path.isfile(expanded):
            return expanded
    return "nvidia-smi"


def gpu_cards():
    """Every NVIDIA card in this machine, as numbers: see cards.parse. [] when it cannot ask.

    ⚠ A SEPARATE QUESTION FROM gpu_facts, which answers "which ONE card is this advice about".
    This one is for giving each card its own worker, so it needs the card's index as well.
    """
    rc, out = _run([nvidia_smi(), f"--query-gpu={cards.QUERY}", "--format=csv,noheader"],
                   timeout=30)
    return cards.parse(out) if rc == 0 else []


def gpu_facts():
    """What card is this, in numbers. (name, vram_mb, driver, cc_major, cc_minor) or None.

    ⭐ SEPARATED FROM check_gpu BECAUSE A DECISION NEEDS THE NUMBERS, NOT A SENTENCE. Choosing a
    prover and a segment size from a human-readable string means parsing prose, and that is how a
    setting ends up wrong on the one machine nobody tested.
    """
    rc, out = _run([nvidia_smi(), "--query-gpu=name,memory.total,driver_version,compute_cap",
                    "--format=csv,noheader"], timeout=30)
    if rc != 0 or not out.strip():
        return None
    # ⛔⛔ THE FIRST CARD nvidia-smi LISTS IS NOT NECESSARILY THE ONE THAT WILL PROVE. sppark keeps
    # every card that clears its floor and uses those, so on a machine with an old card and a new
    # one -- a GTX 1060 beside an RTX 3080, which is an ordinary upgrade path -- judging by line one
    # could recommend the CPU build while the prover would have happily used the 3080. Reading one
    # line meant the advice depended on enumeration order, which nobody controls.
    cards = []
    for line in out.strip().splitlines():
        parts = [x.strip() for x in line.split(",")]
        if len(parts) < 4:
            continue
        mb = re.search(r"(\d+)", parts[1])
        cc = re.match(r"(\d+)\.(\d+)", parts[3])
        if not (mb and cc):
            continue
        cards.append({"name": parts[0], "vram_mb": int(mb.group(1)), "driver": parts[2],
                      "cc_major": int(cc.group(1)), "cc_minor": int(cc.group(2))})
    if not cards:
        return None
    # ⚠ Compute capability first, THEN memory: a card below the floor cannot prove at all, however
    # much VRAM it has, so more memory must never outrank being usable.
    best = max(cards, key=lambda c: (c["cc_major"], c["cc_minor"], c["vram_mb"]))
    best["gpu_count"] = len(cards)
    return best


# ⛔⛔ EVERY NUMBER HERE WAS MEASURED, NOT CHOSEN. The segment size decides peak VRAM, and the only
# hard data this project has is: one prove at HAZYNC_SEG_PO2=21 peaked near 22 GB. Each step down
# roughly halves the working set, so the table below is that one measurement walked down — which is
# honest extrapolation, and is labelled as such rather than presented as a measurement.
#
# ⚠ A CARD BELOW 8 GB HAS NEVER PROVED ANYTHING ON THIS PROJECT. The smallest that has is 24 GB.
# So for small cards this returns a STARTING POINT and says so; it does not promise it will work.
# 📏 19.11.2026: block 4401 PROVED at 18 on a 4 GB GTX 1050 Ti (the board's MSI prover; 21 ran out of memory). So 18
# starts at 4,000 MB (a "4 GB" card reports 4,096 MiB); 17 stays for anything smaller, unmeasured.
_SEG_PO2_FOR_VRAM = [(40000, 21), (20000, 20), (10000, 19), (4000, 18), (0, 17)]


def recommend(gpu=None):
    """What this machine should actually be set to. (dict) — the whole point of the Setup tab.

    ⛔ THE POINT IS THAT NOBODY SHOULD HAVE TO KNOW ANY OF THIS. Before this, a person had to learn
    that sppark rejects cards below compute 7.0, that there are two host binaries, that one of them
    cannot start without an NVIDIA driver, and that a segment size exists at all — by hitting each
    one as a failure. All four are answerable from `nvidia-smi` in under a second.
    """
    g = gpu if gpu is not None else gpu_facts()
    if not g:
        # ⚠ TWO DIFFERENT FACTS, AND ONLY ONE OF THEM IS "YOU HAVE NO GPU". If nvidia-smi cannot
        # be found at all, the honest statement is that we could not ASK -- and a person with a
        # working card can act on that, whereas "no driver was found" tells them to give up.
        if not (shutil.which("nvidia-smi") or any(os.path.isfile(os.path.expandvars(c))
                                                  for c in _NVSMI_FALLBACKS)):
            return {"build": "cpu", "seg_po2": None, "gpu": None,
                    "why": "nvidia-smi could not be found, so this could not check whether you "
                           "have a usable GPU — that is NOT the same as not having one. If you do "
                           "have an NVIDIA card, add nvidia-smi to PATH (it is usually in "
                           "C:\\Windows\\System32) and press Refresh. The CPU build works anywhere "
                           "in the meantime, so you can start contributing now either way."}
        return {"build": "cpu", "seg_po2": None, "gpu": None,
                "why": "nvidia-smi ran but reported no usable NVIDIA GPU, so a CUDA build could "
                       "not even start. The CPU build works anywhere, much more slowly: " + CPU_SENTENCE}
    seg = next(po2 for floor, po2 in _SEG_PO2_FOR_VRAM if g["vram_mb"] >= floor)
    if g["cc_major"] < 7:
        return {"build": "cpu", "seg_po2": None, "gpu": g,
                "why": f"{g['name']} is compute {g['cc_major']}.{g['cc_minor']}, and sppark keeps "
                       f"only cards at 7.0 or newer, so CUDA proving fails with \"no CUDA-capable "
                       f"device is detected\". The CPU build is the one that works here (much slower). "
                       f"(For compute 6.x, the Setup tab's \"Try my GPU even if it is below the "
                       f"supported floor\" lifts that floor — proved on one GTX 1050 Ti; other "
                       f"older cards unproven, hazync#727.)"}
    note = ""
    if g["vram_mb"] < 8000:
        note = (f" ⚠ {g['vram_mb']:,} MiB is below anything this project has proved with — the "
                f"smallest measured is 24 GB — so {seg} is a starting point, not a promise.")
    several = ""
    if g.get("gpu_count", 1) > 1:
        several = (f" ⚠ {g['gpu_count']} GPUs found; this advice is for the most capable one. "
                   f"Each card that can prove gets a worker of its own.")
    return {"build": "cuda", "seg_po2": seg, "gpu": g,
            "why": f"{g['name']}, compute {g['cc_major']}.{g['cc_minor']}, {g['vram_mb']:,} MiB.{several} "
                   f"Suggested HAZYNC_SEG_PO2={seg}, extrapolated from one measured prove that "
                   f"peaked near 22 GB at 21.{note}"}


def check_gpu():
    """GPU name, VRAM and the DRIVER's CUDA version — all three matter, and not just for display.

    📏 Measured 2026-10-04: a GTX 1050 Ti with 4 GB and driver CUDA 12.7 ran `method-id` and
    `regress` fine and then aborted on the first GPU proving call. VRAM and the driver's CUDA version
    are the two numbers that make that diagnosable, so they are surfaced rather than hidden.
    """
    rc, out = _run([nvidia_smi(), "--query-gpu=name,memory.total,driver_version,compute_cap",
                    "--format=csv,noheader"], timeout=30)
    if rc != 0:
        rc2, out2 = _run(["nvidia-smi"], timeout=30)
        if rc2 != 0:
            return CheckResult("GPU", False,
                               "nvidia-smi did not run. Without an NVIDIA driver a CUDA build "
                               "cannot start at all; the CPU build still works.")
        return CheckResult("GPU", True, out2.strip().splitlines()[0][:120])
    line = out.strip().splitlines()[0] if out.strip() else ""
    note = ""

    # ⛔⛔ COMPUTE CAPABILITY IS A HARD FLOOR, AND IT IS THE ANSWER TO hazync#631.
    #
    # 📏 Measured 2026-10-05 on a GTX 1050 Ti, with the build that finally prints the GPU's own
    # error: `cudaErrorNoDevice@sppark/util/all_gpus.cpp:43 — "no CUDA-capable device is detected"`,
    # on a machine where nvidia-smi lists the card and the driver is current.
    #
    # It is not a failing CUDA call. all_gpus.cpp enumerates devices and KEEPS ONLY THOSE WITH
    # `prop.major >= PROP_MAJOR_MIN`, and sppark sets that to 7 — "Volta and forward". A 1050 Ti is
    # Pascal, compute capability 6.1, so it is filtered out, the list comes back EMPTY, and
    # select_gpu raises a synthetic cudaErrorNoDevice. The card is fine; it is below sppark's floor.
    #
    # ⭐⭐ WHICH MEANS THIS WAS NEVER A WINDOWS BUG. The same card on Linux fails the same way. What
    # Windows added was only that the error was destroyed on its way out (#631's foreign-exception
    # abort), so a card-support question looked like a platform question for weeks.
    # ⚠ THE FLOOR CAN BE LOWERED, so this must not keep declaring failure once someone has done it.
    # A build with hazync#727 honours HAZYNC_SPPARK_MIN_MAJOR (6..99); reporting "use the CPU
    # build" to a person who has already overridden it would be telling them to undo the thing they
    # just did, which is how a check gets ignored.
    floor = 7
    override = os.environ.get("HAZYNC_SPPARK_MIN_MAJOR", "").strip()
    if override.isdigit() and 6 <= int(override) <= 99:   # sppark refuses below 6 (hazync#727)
        floor = int(override)

    cc = re.search(r"(\d+)\.(\d+)\s*$", line)
    if cc and int(cc.group(1)) >= floor and floor < 7:
        return CheckResult(
            "GPU", True,
            line + f"  ⚠ accepted only because HAZYNC_SPPARK_MIN_MAJOR={floor} lowers sppark's "
                   "floor from 7. Proved on one GTX 1050 Ti (hazync#727); other older cards are "
                   "unproven — the receipt is checked before anything is submitted, so a wrong "
                   "result fails rather than reaching the board.")
    if cc and int(cc.group(1)) < 7:
        return CheckResult(
            "GPU", False,
            line + f"  ⛔ compute capability {cc.group(1)}.{cc.group(2)} — sppark keeps only "
                   "cards with major >= 7 (Volta or newer), so this one is filtered out and CUDA "
                   "proving fails with 'no CUDA-capable device is detected' however much VRAM it "
                   "has. Use the CPU build on this machine — or, for compute 6.x, tick \"Try my GPU "
                   "even if it is below the supported floor\" on the Setup tab, which lowers "
                   "sppark's floor (proved on one GTX 1050 Ti; hazync#727).",
            fatal=False)

    mb = re.search(r"(\d+)\s*MiB", line)
    if mb and int(mb.group(1)) < 8000:
        # ⚠ Not presented as a failure: it has never been measured either way below 24 GB.
        note = ("  ⚠ under 8 GB. The smallest card measured to prove has 24 GB, and one prove at "
                "HAZYNC_SEG_PO2=21 peaked near 22 GB, so expect to lower HAZYNC_SEG_PO2.")
    return CheckResult("GPU", True, line + note)


def check_worker(worker_path, python_exe=None):
    """The worker must be present AND importable — on Windows that means the fcntl shim works."""
    w = Path(worker_path)
    if not w.is_file():
        return CheckResult("worker", False, f"no such file: {w}", fatal=True)
    py = python_exe or sys.executable
    # ⛔⛔ CHECK THE CONTENT FIRST. `rc in (0, 1)` was treated as "it ran", and a 14 KB HTML error
    # page run as Python exits 1 — so a failed download PASSED this check. A GitHub error page is a
    # perfectly valid file; only its contents say otherwise. Caught by a test that fed one in.
    try:
        head = w.read_bytes()[:4096]
    except OSError as e:
        return CheckResult("worker", False, f"cannot read {w}: {e}", fatal=True)
    if not head.startswith(b"#!") or b"import" not in head:
        return CheckResult("worker", False,
                           f"{w.name} is not the worker — it does not begin like a Python program "
                           f"({len(head)} bytes read, starts {head[:28]!r}). A failed download "
                           f"often leaves an HTML error page with a perfectly ordinary size.",
                           fatal=True)
    env = worker_env(host_path=None, worker_path=w, identity_dir=None, bundle_dir=None)
    rc, out = _run([py, str(w), "--help"], env=env, timeout=60)
    if rc != 0 and "No module named 'fcntl'" in out:
        return CheckResult("worker", False,
                           "the worker cannot import `fcntl` — the Windows shim is not on "
                           "PYTHONPATH. That is a module-level import, so the worker dies at "
                           "startup rather than degrading.", fatal=True)
    # ⚠ `--help` exits 0 and must PRINT its own commands. Checking the exit code alone is what let
    # the error page through; the output has to look like the worker's help.
    low = (out or "").lower()
    named = [c for c in ("run", "fold", "prove", "submit", "id") if c in low]
    if rc != 0 or len(named) < 3:
        # ⛔⛔ THE LAST LINES, NOT THE FIRST. A Python traceback puts the EXCEPTION at the END;
        # its first 160 characters are "Traceback (most recent call last)" and a file path. That is
        # exactly what was shown on Windows 2026-10-05 -- a person saw the header of the error and
        # not the error, and the one line that named the cause was cut off.
        tail = "\n".join((out or "").strip().splitlines()[-6:])
        return CheckResult("worker", False,
                           f"`--help` exited {rc} and did not print the worker's commands "
                           f"(recognised {named}). How it ended:\n{tail}", fatal=True)
    return CheckResult("worker", True, f"{w.name} starts and its CLI lists {len(named)} commands")


def check_signing_library(python_exe=None):
    """The worker signs its claims; without `cryptography` it exits before doing any work."""
    py = python_exe or sys.executable
    rc, out = _run([py, "-c", "import cryptography; print(cryptography.__version__)"], timeout=60)
    if rc != 0:
        return CheckResult("signing library", False,
                           "`cryptography` is not installed for this Python. The worker signs "
                           "every claim, so it cannot run without it:  pip install cryptography",
                           fatal=True)
    return CheckResult("signing library", True, f"cryptography {out.strip()}")


def gpu_lock_path(card=None):
    """Where the cross-worker GPU lock lives. ⚠ The worker's default is a POSIX /tmp path.

    ⚠ ONE LOCK PER CARD when a worker is pinned to one (see cards.py): two cards must not wait on
    each other, and two workers on the same card still must.
    """
    return str(Path(tempfile.gettempdir()) / cards.lock_name(card))


def shim_dir():
    return str(Path(__file__).resolve().parent / "winshim")


def worker_env(host_path, worker_path, identity_dir, bundle_dir, coord_url=None,
               seg_po2=None, base_env=None, force_shim=None, spark_min_major=None, card=None):
    """The environment one worker runs with.

    ⚠ THE SHIM GOES ON PYTHONPATH ON WINDOWS ONLY — as cheap defence, not because shadowing is
    proven. MEASURED on the dev box: `fcntl` is a BUILT-IN module there (`fcntl.__file__` is
    `<built-in>`), so `BuiltinImporter` resolves it from sys.meta_path before the path finder and the
    shim cannot shadow it. ⚠ But that is a property of the Python BUILD: where `fcntl` ships as a
    shared extension in lib-dynload it is found via sys.path and the shim WOULD win, replacing real
    `flock` with one that refuses and silently ending the fleet's GPU serialisation. The gate costs
    nothing and removes the question; the shim also raises on POSIX rather than pretending, so even
    if it did load the mistake would be loud.
    """
    env = dict(base_env if base_env is not None else os.environ)
    use_shim = IS_WINDOWS if force_shim is None else force_shim
    if use_shim:
        existing = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = shim_dir() + (os.pathsep + existing if existing else "")
    # ⚠ OPT-IN ONLY, AND NEVER GUESSED. sppark keeps cards at compute 7.0 and newer, so everything
    # older is refused before proving is attempted. We have exactly ONE measurement of what happens
    # when that floor is lowered -- a GTX 1050 Ti (6.1), which gets accepted and then cannot be
    # driven (hazync#631) -- and NOTHING about any other older card. Left alone, nobody can ever
    # find out whether theirs would work, because the env var is invisible to anyone who has not
    # read sppark's source.
    if spark_min_major:
        env["HAZYNC_SPPARK_MIN_MAJOR"] = str(spark_min_major)
    if host_path:
        env["HAZYNC_HOST"] = str(host_path)
        # ⭐ the engine's parts beside the host (engine_env: hzengine, its keys, and the pinned verifying key): the
        # worker's host then proves AND verifies with the engine
        env = engine_env(host_path, env)
    # the worker reads the prover's output as text: UTF-8 everywhere, not Windows' cp1252 (a byte it could not decode
    # killed the reader thread and stalled the prover mid-block, v1.0.1 on Xesktop, 19.12.2026)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env.setdefault("PYTHONUTF8", "1")
    if identity_dir:
        env["HAZYNC_HOME"] = str(identity_dir)
    if bundle_dir:
        env["BUNDLE_DIR"] = str(bundle_dir)
    if coord_url:
        env["COORD_URL"] = coord_url
    if seg_po2:
        env["HAZYNC_SEG_PO2"] = str(seg_po2)
    # ⛔⛔ THE WORKER CANNOT PRINT ITS OWN HELP ON WINDOWS WITHOUT THIS. Its docstring contains `⛔`
    # (U+26D4), Windows stdio defaults to cp1252, and cp1252 CANNOT ENCODE IT. So `hazync-worker
    # --help` dies with
    #
    #     UnicodeEncodeError: 'charmap' codec can't encode character '\u26d4' ... position 1295
    #
    # before doing anything. Measured on Windows 2026-10-05: the client downloaded correctly and was
    # then rejected as "it does not run", because the first thing check_worker asks it to do is
    # print that help. Reproduced on Linux with PYTHONIOENCODING=cp1252 -- rc=1 -- and fixed by this
    # line -- rc=0.
    #
    # ⚠ The worker is a RELEASE ASSET and is used exactly as it ships, so this has to be fixed from
    # the outside. It is set on every platform: on Linux the value is already utf-8, so it changes
    # nothing there and cannot drift into a Windows-only code path nobody exercises.
    env["PYTHONIOENCODING"] = "utf-8"
    # ⚠ Always set, because the worker's default is /tmp and Windows has no /tmp.
    env["HAZYNC_GPU_LOCK"] = gpu_lock_path(card)
    # ⭐ One card for this worker, on a machine with several. Nothing is set when `card` is None,
    # so a one-card machine runs exactly as it did before. ⚠ Whatever the person's own environment
    # says about CUDA_VISIBLE_DEVICES is left alone in that case too.
    env.update(cards.pin_env(card))
    # Unbuffered, or the GUI's log pane shows nothing until a worker exits.
    env["PYTHONUNBUFFERED"] = "1"
    return env


def classify_exit(rc, saw_cuda_error=False):
    """(kind, human sentence) for a worker exit. The cases are NOT interchangeable.

    ⛔ `run-workers.sh` learned this the hard way: retrying EX_CONFIG meant three GPUs proving for a
    day into guaranteed rejection, looking busy the whole time. A supervisor that treats every
    non-zero exit as transient reproduces exactly that.
    """
    if rc == 0:
        return "done", "finished cleanly"
    if rc == EX_CONFIG:
        return "config", ("misconfigured — retrying CANNOT help. Usually the guest id does not "
                          "match the coordinator, so nothing this worker proves would be accepted. "
                          "The supervisor stops rather than burning the GPU.")
    if rc == EX_TEMPFAIL:
        return "idle", "nothing to claim right now — a busy board, not a fault. Waiting."
    if saw_cuda_error:
        # ⛔ A HARD GPU ERROR IS NOT TRANSIENT, AND SAYING SO INVITES THE ONE USELESS ACTION.
        # Measured 2026-10-07: a GTX 1050 Ti printed `CUDA ERROR: ... "operation not supported"`
        # and exited 1, which fell through to "transient" -- so the window invited a retry into a
        # wall the card will hit every single time. The output is right there; if it contained a
        # CUDA error, say that pressing Start again changes nothing.
        return "gpu", (f"exited {rc} after the GPU reported an error — pressing Start again will "
                       f"hit the same wall. Switch to the CPU build on the Setup tab.")
    # ⚠ "retried" was never true: nothing here retries. The worker exits and Start comes back, so
    # the honest sentence is what actually happened.
    return "transient", f"exited {rc} — no GPU error was printed, so this may be worth one retry"


def interesting_line(line):
    """Should this worker output line be surfaced prominently? (kind or None)

    ⭐ `CUDA ERROR:` exists because of #631: sppark's throw is a foreign exception on MSVC, so the
    process aborts before any Rust handler runs and the real CUDA error used to be destroyed. It is
    now printed just before the throw, and it is the single most useful line a Windows user can see.
    """
    s = line.strip()
    low = s.lower()
    if s.startswith("CUDA ERROR:"):
        return "cuda-error"
    if "fatal runtime error" in low and "foreign exception" in low:
        return "abort"
    if "out of memory" in low and not is_worker_hint(s):
        return "oom"
    if "proved" in low and "verified" in low:
        return "proved"
    if low.startswith("✓") or "the coordinator re-verified" in low:
        return "accepted"
    if "claimed block" in low:
        return "claimed"
    return None


# ── translating the failures we already know about ───────────────────────────────────────────────
#
# ⛔ WHY THIS IS NOT COSMETIC. Every one of these cost real time to diagnose, and a newcomer hitting
# the same string has none of that context. "fatal runtime error: Rust cannot catch foreign
# exceptions" tells a person nothing; "the GPU reported an error and the old build threw it away"
# tells them what to do next.
#
# ⚠ Each entry is a string that was actually OBSERVED, not one that seemed likely.
# The engine has no HAZYNC_SEG_PO2 (that was RISC Zero's, gone with CUTOVER C8), so the old advice to lower it sent a
# person to a setting that does nothing. 📏 era benchmark 12.12.2026, RTX PRO 6000: the heaviest recent blocks peaked at
# 65-75 GB of GPU memory, early blocks at about 7 GB. ⚠ Xesktop 20.12.2026: a 4 KB allocation failed with 1.3 GB of a
# 96 GB card in use, so "out of memory" can also mean the card is held by something else.
ENGINE_OOM = ("The graphics card could not give the prover the memory it asked for. The heaviest recent blocks need up to "
              "about 75 GB of GPU memory (measured on an RTX PRO 6000); early blocks need far less. If this card shows "
              "plenty free, something else may be holding it: close other programs that use the card, then press "
              "Stop and Start again.")


_EXPLANATIONS = [
    ("rust cannot catch foreign exceptions",
     "The GPU reported an error and this build discarded it. sppark throws a C++ exception, which "
     "on Windows aborts before any Rust handler runs. A build from 2026-10-04 or later prints a "
     "CUDA ERROR line just above this one — if there is none, you are on an older binary."),
    # ⚠ FALLBACK ONLY. explain() parses the CUDA line directly and quotes it, so this is reached
    # only if the line is formatted in a way _CUDA_ERROR_RE does not match. Kept so an unexpected
    # format still says something useful rather than falling through to the abort message.
    ("cuda error:",
     "This is the real GPU error, printed just before the abort. Read the text after the colon: "
     "'out of memory' is the card's memory (see that message); anything else is the cause itself."),
    ("out of memory",
     ENGINE_OOM),
    ("no cuda-capable device is detected",
     "sppark keeps only GPUs with compute capability 7.0 or newer (Volta and forward), so an older "
     "card is filtered out and the device list comes back empty — this error is raised by sppark "
     "itself, not by the driver. nvidia-smi will still list the card. Use the CPU build. "
     "(hazync#631: a GTX 1050 Ti, compute 6.1, measured 2026-10-05.)"),
    ("no kernel image is available",
     "The binary has no code for this GPU. It is built for sm_61 plus forward PTX, so this usually "
     "means the driver is too old to compile the PTX rather than the card being wrong."),
    ("no module named 'fcntl'",
     "The worker could not start: fcntl is POSIX-only and the Windows stand-in was not on its "
     "path. That is a bug in this program, not in your setup — please report it."),
    ("could not find `protoc`",
     "A build-time dependency is missing. This should never appear in a released binary; it means "
     "the prover was built without protoc."),
    # ⚠ not "download the prover again" (11-18): the prover path is remembered across upgrades, so a fresh download
    # changes nothing while the remembered path still points at the old file. The Home card names it (stale_prover_advice).
    # ⛔ (31.12.2026, a real Windows PC after 60 good anchoring steps) this was matched on the bare word "method_id", so
    # any output line carrying it got "the prover makes a different image", whatever had really happened, while the board
    # was accepting that PC's work. Only the worker's own mismatch line means a mismatch.
    ("guest id mismatch", "The prover in use makes a different image from the one the board accepts, so every proof it made "
                  "would be rejected. Use the prover installed with the latest Hazync: Advanced > Options names the "
                  "one in use."),
    ("0xc000007b",
     "Windows could not load the executable — usually a missing DLL. A CUDA build needs the NVIDIA "
     "driver and cudart64_*.dll beside it."),
    ("claimed block",
     "A block is now yours for 60 minutes. If this machine cannot finish it, stop rather than "
     "retrying: abandoned claims hold up everyone else."),
]


# ⛔⛔ A REAL `CUDA ERROR:` LINE OUTRANKS EVERYTHING ELSE IN THE OUTPUT.
# The 2026-10-04 build prints the GPU's own error AND THEN still aborts, so both strings are present
# in the same output. First-match ordering explained the abort -- "if there is none, you are on an
# older binary" -- which is exactly backwards when the line IS there: it would have told the one
# person running the new build that they were running the old one, and thrown away the only
# evidence #631 has ever produced. Caught minutes before that run.
_CUDA_ERROR_RE = re.compile(r"^\s*CUDA ERROR:\s*(.+?)\s*$", re.M | re.I)


# ⛔⛔ THE WORKER'S OWN ADVICE CONTAINS THE WORDS WE MATCH ON. Every CUDA failure prints
#
#     (the abort that follows is this error crossing C++ -> Rust on MSVC;
#      if it mentions out of memory, retry with a lower HAZYNC_SEG_PO2)
#
# so a plain substring search for "out of memory" fires on EVERY failure, whatever caused it.
# ⚠ MEASURED 2026-10-07 on a real GTX 1050 Ti: a card failing with cudaErrorNotSupported was told
# "The GPU ran out of memory", and that sent an afternoon after VRAM on a 4 GB card when the error
# had nothing to do with memory. A newcomer would lower HAZYNC_SEG_PO2, fail again identically, and
# conclude the app is broken -- which is the single most expensive wrong answer this program can
# give, because it is confident and it is actionable.
_WORKER_HINT_MARKERS = ("if it mentions", "retry with a lower")


def is_worker_hint(line):
    """True for the worker's own boilerplate advice, which must never be read as EVIDENCE."""
    low = (line or "").lower()
    return all(m in low for m in _WORKER_HINT_MARKERS)


def without_worker_hints(text):
    """The output with the worker's advisory lines removed, for matching against."""
    return "\n".join(l for l in (text or "").splitlines() if not is_worker_hint(l))


def cuda_error_text(text):
    """The GPU's own error message, if this build printed one. (hazync#631)"""
    m = _CUDA_ERROR_RE.search(text or "")
    return m.group(1).strip() if m else None


def explain(text):
    """Plain language for a known failure, or None.

    ⚠ The CUDA line is checked FIRST and QUOTED, because it is the cause and everything after it is
    a consequence. Everything else matches in order and takes the first hit.
    """
    err = cuda_error_text(text)
    if err:
        low_err = err.lower()
        if "out of memory" in low_err:
            advice = ENGINE_OOM
        elif "no cuda-capable device" in low_err:
            # ⛔ The card is present and the driver is fine; sppark filtered it out. Saying "no
            # device" without that is how this looked like a broken driver for weeks.
            advice = ("sppark keeps only cards with compute capability 7.0 or newer (Volta and "
                      "forward) — all_gpus.cpp — so an older GPU is filtered out and the device "
                      "list comes back EMPTY. nvidia-smi will still list your card and the driver "
                      "is not at fault. Use the CPU build on the Setup tab — measured 2026-10-07, "
                      "folding on CPU runs about 13x slower than a modern GPU, which is slower but "
                      "still a real contribution. (hazync#631)")
        elif "operation not supported" in low_err:
            # ⛔ THE ERROR A PASCAL CARD GOT ONCE THE FLOOR WAS LOWERED. Cause found (hazync#727):
            # rv32im used SYSTEM-scope atomics, and the Windows driver refuses to load such a
            # module (801, "operation not supported") on a card without host-native atomics. Fixed
            # in the build; a GTX 1050 Ti then proved. Seeing it now means an older build, or a card
            # or driver nobody has measured.
            advice = ("Your card was accepted but the prover could not drive it. On Pascal "
                      "(compute 6.x) this was hazync#727, fixed in builds that include it — a GTX "
                      "1050 Ti proves with one. If your host is older, update it; if it is current, "
                      "your card or driver has not been measured: please report it on hazync#727. "
                      "The CPU build works meanwhile — folding measures about 13x slower than a "
                      "modern GPU, which still contributes.")
        elif "no kernel image" in low_err:
            advice = ("The binary has no code this GPU can run. Built for sm_61 plus forward PTX, "
                      "so this usually means the driver cannot compile the PTX.")
        else:
            advice = ("That is the cause. Everything printed after it is the abort that follows, "
                      "not a separate problem.")
        return f"the GPU reported: {err}\n  {advice}"
    # ⚠ Stripped FIRST: the worker's hint would otherwise match "out of memory" on every failure.
    low = without_worker_hints(text).lower()
    for needle, said in _EXPLANATIONS:
        if needle in low:
            return said
    return None


# ── the diagnostics a person would otherwise type by hand ────────────────────────────────────────
# (name, title, note, timeout, run_automatically)
#
# ⭐ THE LAST FIELD IS A COST DECISION, NOT A PREFERENCE. The first two answer in seconds and touch
# nothing outside this machine, so making a person find and press them is pure friction -- they ran
# them, in order, every time. The third takes 2,875 s on four CPU cores. Running that at startup
# would mean the window pins a machine for the better part of an hour before anyone asked it to,
# which is how a tool gets uninstalled.
#
# ⚠ So "should this be automatic" is answered per check, by what it costs, and the window says which
# is which rather than leaving someone to guess which button is safe to press.
DIAGNOSTICS = [
    ("method-id", "Will the board accept this prover's proofs?",
     "Prints the guest id. Must be the canonical one or every proof is rejected.", 120, True),
    # ⚠ libzync: the CORE host's offline `regress` and `prove-block` (block 170 from built-in fixtures) do not
    # exist in a libzync host. The worker's own `selftest` is the libzync check: it asks the board for its image id,
    # verifies a real board proof, then PROVES mainnet block 1 for real from the board's leaf bundle. It needs the
    # network and minutes of proving, so it is not run at startup.
    ("selftest", "Can it actually prove?",
     "Runs the client's selftest: checks this prover against the board, verifies a real board proof, then "
     "proves mainnet block 1 for real. Minutes on a CPU, less on a GPU.", 3600, False),
]

AUTO_DIAGNOSTICS = [d[0] for d in DIAGNOSTICS if d[4]]


def diagnostic_command(host, name, worker=None, python_exe=None):
    """The argv for one diagnostic: a host command, or the client's `selftest` (needs the client)."""
    if name == "selftest":
        return worker_command(python_exe or _sys.executable, worker, "selftest")
    return [str(host), name]


def canonical_image(host):
    """The image this app was built for, for the prover at `host`: the engine image for an engine prover (one with
    its sidecar), else the RISC Zero one. What stands in for the board's answer when the board cannot be asked."""
    return CANONICAL_ENGINE_IMAGE_ID if host and engine_sidecar(host) else CANONICAL_METHOD_ID


def diagnostic_verdict(name, rc, out, board_id=None, board_why="", canonical=None):
    """(ok, sentence) for a finished diagnostic. Reads the OUTPUT, not just the exit code.
    `board_id`: the board's image when known (board_image), which then decides method-id; else `board_why`
    says why the app's own image stood in. `canonical`: that image, for the prover checked (canonical_image).

    ⛔ (31.12.2026) with the board slow to answer, the engine prover's id was compared with the RISC Zero image and
    reported as wrong: the stand-in must be the one for the prover being checked."""
    low = (out or "").lower()
    why = explain(out)
    if name == "method-id":
        m = HEX64.search(out or "")
        want = board_id or canonical or CANONICAL_METHOD_ID
        if m and m.group(0) == want:
            return True, (f"matches the board: {want[:16]}…" if board_id else
                          f"canonical: {want[:16]}…" + (f" (board's image unknown: {board_why})" if board_why else ""))
        if m:
            return False, (f"{m.group(0)[:16]}… is NOT the board's {want[:16]}… — proofs would be rejected"
                           if board_id else f"NOT canonical: {m.group(0)[:16]}… — proofs would be rejected"
                           + (f" (board's image unknown: {board_why})" if board_why else ""))
        return False, (why or f"no id printed (exit {rc})")
    if name == "selftest":
        # ⛔ Both lines, not the exit code: "ALL GOOD" is printed only after every step, and the prove line only
        # when a real receipt came out. A selftest that passes on silence is not a check.
        if rc == 0 and "all good" in low and "proved a real block end to end" in low:
            return True, "proved mainnet block 1 and verified a board proof"
        return False, (why or f"did not prove and pass (exit {rc})")
    # ⛔ An unknown check FAILS: passing on exit 0 alone is the silence-passes shape this list exists to refuse.
    return False, (why or f"no verdict for an unknown check {name!r} (exit {rc})")


def preflight(host_path, worker_path, identity_dir=None, python_exe=None, coord=None, board_id=None):
    """Every check, in the order a person should read them. Fatal ones block starting.

    `coord`: ask that board which image it accepts (board_method_id) and check the prover against it;
    `board_id` gives the answer directly (tests, or a caller that already asked)."""
    why = ""
    if board_id is None and coord:
        board_id, why = board_image(coord)
    checks = [
        check_host_binary(host_path, board_id=board_id, board_why=why),
        check_worker(worker_path, python_exe=python_exe),
    ]
    # only a worker that is there and starts is worth asking how old it is
    if checks[-1].ok:
        checks.append(check_worker_current(worker_path))
    checks += [
        check_signing_library(python_exe=python_exe),
        check_gpu(),
    ]
    # ⚠ never silent (review M3, L2): the board could not be asked, or its address is not HTTPS — a warning row, not fatal
    if coord and (why or board_address_problem(coord)):
        checks.append(CheckResult("board", False,
                                  "; ".join(x for x in (board_address_problem(coord), why) if x)
                                  + ". The prover was checked against the image this app was built for."
                                  if why else board_address_problem(coord)))
    return checks, [c for c in checks if c.fatal and not c.ok]


def worker_command(python_exe, worker_path, job="run", extra=()):
    """The exact argv for one worker. `job` is one of the worker's own subcommands."""
    return [python_exe or sys.executable, str(worker_path), job, *extra]


def stop_command(pid):
    """How to stop a worker and its children WITHOUT os.killpg, which Windows lacks.

    ⚠ The worker spawns the prover as a child, and killing only the parent orphans a prove that goes
    on holding the GPU — `run-workers.sh` has that exact scar: "the ones already running were
    orphaned, not stopped". `taskkill /T` takes the tree.
    """
    if IS_WINDOWS:
        return ["taskkill", "/PID", str(pid), "/T", "/F"]
    return ["kill", "-TERM", str(pid)]


# ── stopping a worker AND everything under it, and saying what survived (review of a04038ce, M3) ───────────────
def process_table():
    """[(pid, ppid, name)] for every live process, or [] when it cannot be read. Zombies are left out."""
    if IS_WINDOWS:
        rc, out = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                        "Get-CimInstance Win32_Process | ForEach-Object { \"$($_.ProcessId),$($_.ParentProcessId),$($_.Name)\" }"],
                       timeout=30)
        rows = []
        for line in (out or "").splitlines() if rc == 0 else []:
            parts = line.strip().split(",", 2)
            if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
                rows.append((int(parts[0]), int(parts[1]), parts[2]))
        return rows
    rc, out = _run(["ps", "-eo", "pid=,ppid=,stat=,comm="], timeout=30)
    rows = []
    for line in (out or "").splitlines() if rc == 0 else []:
        parts = line.split(None, 3)
        if len(parts) == 4 and parts[0].isdigit() and parts[1].isdigit() and not parts[2].startswith("Z"):
            rows.append((int(parts[0]), int(parts[1]), parts[3]))
    return rows


def descendants(pid, table):
    """[(pid, name)] of everything `pid` started, at any depth, from a process_table()."""
    kids = {}
    for p, pp, name in table:
        kids.setdefault(pp, []).append((p, name))
    out, todo, seen = [], [pid], {pid}
    while todo:
        for p, name in kids.get(todo.pop(), []):
            if p not in seen:
                seen.add(p)
                out.append((p, name))
                todo.append(p)
    return out


def stop_tree(popen, wait_s=10):
    """Stop a worker and its children (the prover); return (survivors [(pid, name)], error text or "").

    ⛔ The prover is the worker's CHILD, and a stop that only reaches the worker leaves host.exe holding the card behind
    a closed window. So the tree is listed BEFORE stopping, and whatever of it is still alive afterwards is returned by
    PID and name, for the window to name — whether or not taskkill said it succeeded."""
    pid = popen.pid
    before = descendants(pid, process_table())
    err = ""
    try:
        r = subprocess.run(stop_command(pid), capture_output=True, text=True, timeout=30)
        if r.returncode != 0 and popen.poll() is None:
            err = f"exit {r.returncode}: {(r.stdout + r.stderr).strip()[:200]}"
    except Exception as e:     # noqa: BLE001
        err = str(e)
    if popen.poll() is None and err:
        try:
            popen.kill()
        except Exception:      # noqa: BLE001
            pass
    try:
        popen.wait(timeout=wait_s)
    except Exception:          # noqa: BLE001
        pass
    if not before and popen.poll() is not None:
        return [], err
    # ⛔ A second pass, one PID at a time, for what the tree stop missed. Xesktop 20.12.2026: twice, Stop left
    # hzengine.exe running after `taskkill /T` (by then it was no longer under the worker's tree, so /T could not
    # reach it), holding the card until it was ended in Task Manager. Only a process that is STILL the one listed
    # before the stop (same PID, same name) is ended, so a PID Windows has since handed to something else is left alone.
    named = {p: n for p, _, n in process_table()}
    for p, n in before:
        if named.get(p) == n:
            try:
                subprocess.run(["taskkill", "/PID", str(p), "/F"] if IS_WINDOWS else ["kill", "-KILL", str(p)],
                               capture_output=True, text=True, timeout=30)
            except Exception:  # noqa: BLE001
                pass
    if any(named.get(p) == n for p, n in before):
        time.sleep(1)
    live = {p: n for p, _, n in process_table()}
    survivors = [(p, n) for p, n in before if live.get(p) == n]
    if popen.poll() is None:
        survivors.insert(0, (pid, "worker"))
    return survivors, err


def release_command(python_exe, worker_path, block, claim):
    """How to hand a claimed block back after its worker was stopped (#725), or None when it cannot be done safely.

    ⚠ On Windows the worker is ended with `taskkill /F`, which no signal handler sees, so the worker cannot release
    its own claim the way it does on SIGTERM. The app knows the block and the claim's id from the worker's
    "claimed block N (claim <id>; ...)" line and asks the worker CLI to release THAT claim, signed with the same key.
    Naming the claim is what keeps a release that lands late from freeing a block the same key has claimed again
    since. A worker too old to print the id gets no release (None): its block reopens by itself, as before #725."""
    if not claim:
        return None
    return worker_command(python_exe, worker_path, "release", (str(block), str(claim)))


def release_verdict(rc, out):
    """(released, sentence for the feed) from `hazync-worker release`'s exit code and output."""
    text = (out or "").strip()
    if rc == 0:
        return True, text.splitlines()[-1] if text else "handed the block back"
    if "unknown command" in text:
        return False, ("this worker is too old to hand a block back; the block reopens by itself within the hour "
                       "(update Hazync to fix this)")
    last = text.splitlines()[-1] if text else f"exit code {rc}"
    return False, last[:240]


def summarise(checks):
    """A one-line verdict, for a status bar or a CLI run."""
    bad = [c for c in checks if not c.ok]
    fatal = [c for c in bad if c.fatal]
    if fatal:
        return f"cannot start: {fatal[0].name} — {fatal[0].detail}"
    if bad:
        return f"ready, with {len(bad)} warning(s): " + "; ".join(c.name for c in bad)
    return "ready"


def main(argv=None):
    """Headless preflight, so the checks can be run without a display or a GUI at all."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help"):
        print("usage: python supervisor.py <host-binary> <hazync-worker> [identity-dir] [--coord <board url>]")
        print("  Runs the same preflight the GUI runs, and prints it. No window needed.")
        return 0 if argv else 2
    coord = None
    if "--coord" in argv:
        k = argv.index("--coord")
        coord = argv[k + 1] if k + 1 < len(argv) else None
        del argv[k:k + 2]
    host = argv[0]
    worker = argv[1] if len(argv) > 1 else ""
    ident = argv[2] if len(argv) > 2 else None
    checks, fatal = preflight(host, worker, identity_dir=ident, coord=coord)
    for c in checks:
        print(f"  {'ok  ' if c.ok else 'FAIL'} {c.name}: {c.detail}")
    print()
    print(summarise(checks))
    return 1 if fatal else 0


if __name__ == "__main__":
    sys.exit(main())
