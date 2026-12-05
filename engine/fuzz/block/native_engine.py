#!/usr/bin/env python3
"""native_engine.py: a stand-in for `hzengine` (serve / gpu-share) that runs the NATIVE build of the engine guest
(build.sh) instead of OpenVM, for the product host in engine DEV MODE (HAZYNC_ENGINE=<this> HAZYNC_ENGINE_DEV=1
HAZYNC_ENGINE_KEYS=<native keys dir>). Everything else the host does (blocks, hints, prep, the coin log and trie
stores, the streams) is the product host's own code; every guest execution it asks for runs the guest natively.

Native keys dir (mkkeys): NATIVE_GUEST (the guest binary's path), BENCH_NOVERIFY (dev mode refuses any other image) and
the metering image's image.json (so the self id the host's streams carry, and so every journal, is byte for byte the
engine's).

TEE mode (HZ_TEE_ENGINE=<real hzengine>, HZ_TEE_KEYS=<its metering keys>, HZ_TEE_LOG=<jsonl>): every request also goes
to a real `hzengine serve`; the host gets the REAL reply, and each execution's outcome is compared: ok / exit code,
the journal bytes, the panic site, and the guest's log lines (minus engine-only ones). One JSON line per execution.

  native_engine.py serve --dir <keys>      native_engine.py gpu-share      native_engine.py mkkeys <dir> <guest> <meter keys>
"""
import hashlib, json, os, re, shutil, subprocess, sys, tempfile, time

SELF_ID_AT = 4
GUEST_TIMEOUT = int(os.environ.get("HZ_NATIVE_TIMEOUT", "1800"))


def image_id(keys):
    img = json.load(open(os.path.join(keys, "image.json")))
    return hashlib.sha256(bytes.fromhex(img["exe"]) + bytes.fromhex(img["vm"])).digest()


def run_native(keys, req, journal, log):
    """One execution, natively: (reply dict, log text)."""
    guest = open(os.path.join(keys, "NATIVE_GUEST")).read().strip()
    stream = bytearray(open(req["input"], "rb").read())
    if req.get("self_id"):
        assert len(stream) >= SELF_ID_AT + 32, "no room for a self id"
        stream[SELF_ID_AT:SELF_ID_AT + 32] = image_id(keys)
    if req.get("children"):
        raise RuntimeError("native: dev mode gives no child proofs")
    fd, tmp = tempfile.mkstemp(prefix="hzn_", suffix=".in", dir=os.path.dirname(req["input"]) or ".")
    os.write(fd, bytes(stream)); os.close(fd)
    env = dict(os.environ, HZ_NATIVE_IN=tmp, HZ_NATIVE_FLAGS=str(1 | (2 if req.get("dry") else 0)), HZ_NATIVE_JOURNAL=journal)
    if os.path.exists(journal):
        os.remove(journal)
    t = time.time()
    try:
        r = subprocess.run([guest], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=GUEST_TIMEOUT)
        out, rc = r.stdout.decode(errors="replace"), r.returncode
    except subprocess.TimeoutExpired as e:
        out, rc = (e.stdout or b"").decode(errors="replace") + f"\nnative: guest timed out after {GUEST_TIMEOUT} s\n", -9
    finally:
        os.remove(tmp)
    if log:
        open(log, "w").write(out)
    secs = time.time() - t
    if rc == 0 and os.path.exists(journal):
        return {"ok": True, "exit": None, "cost": 0, "instret": 0, "secs": secs}, out
    m = re.search(r"^HZEXIT:(\d+)", out, re.M)
    if rc == 3 and m:
        return {"ok": True, "exit": m.group(1), "cost": 0, "instret": 0, "secs": secs}, out
    return {"ok": False, "error": f"program exit code {rc}"}, out


# engine-only lines: its tracing output, the metering image's heap line, the exit code (compared on its own), and the
# engine platform's env::exit, which ends in a panic of its own (hz-platform lib.rs, "guest exit(n)")
ENGINE_ONLY = re.compile(r"HZHEAP|HZVERIFY|HZEXIT|execute_metered_cost|^liftx:|TXCYC|TXFIN|^\s*$|^\s*(INFO|WARN|DEBUG|TRACE)\s|[\u251c\u251d\u2515\u2501\u2502]"
                         r"|^guest exit\(\d+\)$|panicked at hz-platform/risc0-zkvm/src/lib\.rs")


def norm_log(text):
    out = []
    for l in text.splitlines():
        l = re.sub(r"\x1b\[[0-9;]*m", "", l)
        if ENGINE_ONLY.search(l):
            continue
        l = re.sub(r"thread 'main' \(\d+\) panicked", "thread 'main' panicked", l)
        out.append(l.rstrip())
    return out


def panic_site(text):
    m = re.search(r"panicked at ((?!hz-platform/)[^\s:]+:\d+:\d+)", text)
    return m.group(1) if m else None


class Real:
    def __init__(self, exe, keys):
        self.p = subprocess.Popen([exe, "serve", "--dir", keys], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        l = self.p.stdout.readline()
        assert '"ready":true' in l, f"tee engine did not start: {l!r}"

    def req(self, r):
        self.p.stdin.write(json.dumps(r) + "\n"); self.p.stdin.flush()
        l = self.p.stdout.readline()
        if not l:
            raise RuntimeError("tee engine ended")
        return json.loads(l)


def serve(keys):
    tee = None
    if os.environ.get("HZ_TEE_ENGINE"):
        tee = Real(os.environ["HZ_TEE_ENGINE"], os.environ["HZ_TEE_KEYS"])
        tlog = open(os.environ["HZ_TEE_LOG"], "a")
    print(json.dumps({"ok": True, "ready": True}, separators=(",", ":")), flush=True)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            op = req.get("op")
            if op == "execute":
                if tee is None:
                    rep, _ = run_native(keys, req, req.get("journal") or req["input"] + ".journal", req.get("log"))
                else:
                    rep = tee.req(req)
                    jn = (req.get("journal") or req["input"] + ".journal") + ".native"
                    ln = (req.get("log") or req["input"] + ".log") + ".native"
                    nrep, ntext = run_native(keys, req, jn, ln)
                    rtext = open(req["log"]).read() if req.get("log") and os.path.exists(req["log"]) else ""
                    rj = open(req["journal"], "rb").read() if rep.get("ok") and rep.get("exit") is None and req.get("journal") else None
                    nj = open(jn, "rb").read() if nrep.get("ok") and nrep.get("exit") is None else None
                    a, b = norm_log(rtext), norm_log(ntext)
                    rec = {"input": os.path.basename(req["input"]), "dry": bool(req.get("dry")),
                           "real_ok": rep.get("ok"), "native_ok": nrep.get("ok"), "real_exit": rep.get("exit"), "native_exit": nrep.get("exit"),
                           "journal_equal": rj == nj, "journal_sha": hashlib.sha256(rj).hexdigest() if rj is not None else None,
                           "panic_real": panic_site(rtext), "panic_native": panic_site(ntext), "log_lines": len(a),
                           "log_equal": a == b, "real_secs": rep.get("secs"), "native_secs": nrep.get("secs")}
                    if a != b:
                        import difflib
                        rec["log_diff"] = list(difflib.unified_diff(a, b, "real", "native", n=0, lineterm=""))[:40]
                    rec["MATCH"] = (rec["real_ok"] == rec["native_ok"] and rec["real_exit"] == rec["native_exit"] and rec["journal_equal"]
                                    and rec["panic_real"] == rec["panic_native"] and rec["log_equal"])
                    tlog.write(json.dumps(rec) + "\n"); tlog.flush()
                    os.remove(jn) if os.path.exists(jn) else None
            elif op == "image":
                rep = {"ok": True, "image_id": image_id(keys).hex()}
            else:
                rep = {"ok": False, "error": f"native engine: op {op} is not available (dev mode executes only)"}
        except Exception as e:  # noqa: BLE001 -- the host reads the error
            rep = {"ok": False, "error": f"native engine: {e!r}"}
        print(json.dumps(rep, separators=(",", ":")), flush=True)


def mkkeys(d, guest, meter):
    os.makedirs(d, exist_ok=True)
    assert os.path.exists(os.path.join(meter, "BENCH_NOVERIFY")), f"{meter} is not a metering image"
    shutil.copy(os.path.join(meter, "image.json"), d)
    open(os.path.join(d, "BENCH_NOVERIFY"), "w").write("native build of the metering image (engine/fuzz/block): never a reader's image\n")
    open(os.path.join(d, "NATIVE_GUEST"), "w").write(os.path.abspath(guest) + "\n")
    print(f"native keys {d}: guest {guest}, image id {image_id(d).hex()} (the metering image's)")


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["gpu-share"]:
        print(1)
    elif a[:1] == ["serve"] and a[1:2] == ["--dir"]:
        serve(a[2])
    elif a[:1] == ["mkkeys"]:
        mkkeys(*a[1:4])
    else:
        sys.exit(__doc__)
