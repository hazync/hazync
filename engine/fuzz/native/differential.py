#!/usr/bin/env python3
"""differential.py <libengine_native.so> [--cases N] [--seed S] [--control NAME]: the engine guest's C exports
(build.sh plain: the engine's own C/C++, its SHA-256 through core-0201 and the zkvm_sha256_impl stand-in) against
INDEPENDENT Python references written from the protocol rules, not from Core's source (ported and widened from
history/fuzz-native/differential.cpp, which made 27 fixed checks).

Numeric exports, in process: block_subsidy, calc_next_bits (the retarget, its clamps, SetCompact / GetCompact on any
nBits), add_work (GetBlockProof), merkle_root (+ the CVE-2012-2459 mutation flag; Core's SHA256D64 runs the engine's
HAZYNC_D64_STREAM path), hz_median_time_past, check_pow (real headers re-targeted, nonce-flipped, edge nBits),
hz_header_rules_c (bad-diffbits / time-too-old / bad-version).
Transactions, in forked children (a refused parse aborts, as in the guest): random transactions and mutations of
them through tx_vin_count, tx_total_out, coinbase_value, is_coinbase_tx, tx_wtxid_info, hz_weight_c, tx_wu_sigops,
is_final_tx, tx_input_prevout_txid, tx_out_leaves_mv's txid, check_bip34, hz_indicated_height; bytes the reference
parser refuses must kill the child (MiniReader's trap or Core's throw), bytes it accepts must not.
--control NAME runs one reference with a deliberate bug (no-clamp, subsidy-off-by-one, no-mutation, mtp-mean,
bip34-any, superfluous-witness-ok): the run must FAIL.
Prints DIFFERENTIAL_OK only if every comparison agreed."""
import ctypes as C, hashlib, os, random, struct, sys, time, json, signal

args = sys.argv[1:]
LIB = C.CDLL(os.path.abspath(args[0]))
LIBC = C.CDLL(None)
def opt(k, d): return type(d)(args[args.index(k) + 1]) if k in args else d
CASES = opt("--cases", 20000)
SEED = int(opt("--seed", "48415a594e430006"), 16)
CONTROL = opt("--control", "")
FIX = [a for a in args[1:] if a.endswith(".json")]   # block fixtures: real headers for check_pow
rng = random.Random(SEED)

u8p, u32, i64, i32 = C.c_char_p, C.c_uint32, C.c_int64, C.c_int32
def sig(name, res, *a):
    f = getattr(LIB, name); f.restype = res; f.argtypes = list(a); return f
block_subsidy = sig("block_subsidy", i64, u32)
calc_next_bits = sig("calc_next_bits", u32, u32, i64, i64)
add_work = sig("add_work", None, C.c_void_p, u32)
merkle_root = sig("merkle_root", None, u8p, u32, C.c_void_p, C.c_void_p)
mtp_fn = sig("hz_median_time_past", u32, C.POINTER(u32), u32)
check_pow = sig("check_pow", C.c_int, u8p)
header_rules = sig("hz_header_rules_c", C.c_int, u8p, u32, u32, u32, u32, u32)
tx_vin_count = sig("tx_vin_count", u32, u8p, C.c_uint)
tx_total_out = sig("tx_total_out", i64, u8p, C.c_uint)
coinbase_value = sig("coinbase_value", i64, u8p, C.c_uint)
is_coinbase_tx = sig("is_coinbase_tx", C.c_int, u8p, C.c_uint)
tx_wtxid_info = sig("tx_wtxid_info", u32, u8p, C.c_uint, C.c_void_p)
hz_weight_c = sig("hz_weight_c", i64, u8p, C.c_uint)
tx_wu_sigops = sig("tx_wu_sigops", None, u8p, C.c_uint, C.POINTER(i64), C.POINTER(i64))
is_final_tx = sig("is_final_tx", C.c_int, u8p, C.c_uint, i64, i64)
prevout_txid = sig("tx_input_prevout_txid", C.c_int, u8p, C.c_uint, u32, C.c_void_p)
out_leaves = sig("tx_out_leaves_mv", u32, u8p, C.c_uint, u32, u32, u32, C.c_void_p, C.c_void_p, C.c_void_p, C.c_void_p)
check_bip34 = sig("check_bip34", C.c_int, u8p, C.c_uint, u32)
indicated = sig("hz_indicated_height", u32, u8p, C.c_uint)
cache_reset = sig("hz_cache_reset", None)

fails, checks, by = 0, 0, {}
def check(ok, what, detail=""):
    global fails, checks
    checks += 1; by.setdefault(what, [0, 0]); by[what][0] += 1
    if not ok:
        fails += 1; by[what][1] += 1
        if by[what][1] <= 5: print(f"  MISMATCH {what}: {detail}", flush=True)

# ---------------- references (from the protocol rules) ----------------
def dsha(b): return hashlib.sha256(hashlib.sha256(b).digest()).digest()
M256 = (1 << 256) - 1
T = 14 * 24 * 3600
POW_LIMIT = (1 << 224) - 1                     # mainnet powLimit, 00000000ffff..ff
def set_compact(c):
    size, word = c >> 24, c & 0x007fffff
    v = word >> (8 * (3 - size)) if size <= 3 else (word << (8 * (size - 3))) & M256
    neg = word != 0 and (c & 0x00800000) != 0
    over = word != 0 and (size > 34 or (word > 0xff and size > 33) or (word > 0xffff and size > 32))
    return v, neg, over
def get_compact(v):
    size = (v.bit_length() + 7) // 8
    c = (v << (8 * (3 - size))) if size <= 3 else (v >> (8 * (size - 3)))
    c &= 0xffffffff
    if c & 0x00800000: c >>= 8; size += 1
    return (c | (size << 24)) & 0xffffffff
def ref_next_bits(prev, first, last):
    span = (last & 0xffffffff) - first                          # the last block's nTime is a uint32
    if CONTROL != "no-clamp": span = min(max(span, T // 4), T * 4)
    v = (set_compact(prev)[0] * (span & 0xffffffff)) & M256      # base_uint *= uint32: mod 2^256
    v //= T
    return get_compact(min(v, POW_LIMIT))
def ref_subsidy(h):
    n = (h + (1 if CONTROL == "subsidy-off-by-one" else 0)) // 210000
    return 0 if n >= 64 else (50 * 10**8) >> n
def ref_work(bits):
    t, neg, over = set_compact(bits)
    return 0 if (neg or over or t == 0) else ((M256 - t) // (t + 1)) + 1
def ref_merkle(ids):
    if not ids: return b"\0" * 32, False
    lvl, mut = list(ids), False
    while len(lvl) > 1:
        if CONTROL != "no-mutation":
            for i in range(0, len(lvl) - 1, 2):
                if lvl[i] == lvl[i + 1]: mut = True
        if len(lvl) % 2: lvl.append(lvl[-1])
        lvl = [dsha(lvl[i] + lvl[i + 1]) for i in range(0, len(lvl), 2)]
    return lvl[0], mut
def ref_mtp(ts):
    w = sorted(ts[-11:])
    return sum(w) // len(w) if CONTROL == "mtp-mean" else w[len(w) // 2]
def ref_pow(hdr):
    t, neg, over = set_compact(struct.unpack_from("<I", hdr, 72)[0])
    if neg or over or t == 0 or t > POW_LIMIT: return False
    return int.from_bytes(dsha(hdr), "little") <= t
BIP34, BIP66, BIP65 = 227931, 363725, 388381
def ref_header(hdr, height, prev_bits, prev_time, prev_mtp, first):
    if height < 1 or height > 0x7fffffff: return False
    want = prev_bits if height % 2016 else ref_next_bits(prev_bits, first, prev_time)
    ver, tm, bits = struct.unpack_from("<i", hdr, 0)[0], struct.unpack_from("<I", hdr, 68)[0], struct.unpack_from("<I", hdr, 72)[0]
    if bits != want or tm <= prev_mtp: return False
    if (ver < 2 and height >= BIP34) or (ver < 3 and height >= BIP66) or (ver < 4 and height >= BIP65): return False
    return True

# ---------------- transactions: a builder and a parser written from the serialization rules ----------------
MAX_SIZE = 0x02000000
def cs(n):
    if n < 253: return bytes([n])
    if n <= 0xffff: return b"\xfd" + struct.pack("<H", n)
    if n <= 0xffffffff: return b"\xfe" + struct.pack("<I", n)
    return b"\xff" + struct.pack("<Q", n)
def ser(tx, wit):
    v, ins, outs, lt = tx["version"], tx["vin"], tx["vout"], tx["locktime"]
    b = struct.pack("<i", v) + (b"\x00\x01" if wit else b"") + cs(len(ins))
    for i in ins: b += i["hash"] + struct.pack("<I", i["n"]) + cs(len(i["ss"])) + i["ss"] + struct.pack("<I", i["seq"])
    b += cs(len(outs))
    for o in outs: b += struct.pack("<q", o["value"]) + cs(len(o["spk"])) + o["spk"]
    if wit:
        for i in ins: b += cs(len(i["wit"])) + b"".join(cs(len(x)) + x for x in i["wit"])
    return b + struct.pack("<I", lt)
class Trap(Exception): pass       # MiniReader past the end: __builtin_trap (SIGILL)
class Throw(Exception): pass      # Core's deserialiser refusing: an uncaught exception (SIGABRT)
def parse(b):
    p = [0]
    def rd(n):
        if n > len(b) - p[0]: raise Trap()
        x = b[p[0]:p[0] + n]; p[0] += n; return x
    def rcs():
        c = rd(1)[0]
        if c < 253: n = c
        elif c == 253:
            n = struct.unpack("<H", rd(2))[0]
            if n < 253: raise Throw("non-canonical")
        elif c == 254:
            n = struct.unpack("<I", rd(4))[0]
            if n < 0x10000: raise Throw("non-canonical")
        else:
            n = struct.unpack("<Q", rd(8))[0]
            if n < 0x100000000: raise Throw("non-canonical")
        if n > MAX_SIZE: raise Throw("size too large")
        return n
    def vin():
        return [{"hash": rd(32), "n": struct.unpack("<I", rd(4))[0], "ss": rd(rcs()), "seq": struct.unpack("<I", rd(4))[0], "wit": []} for _ in range(rcs())]
    def vout():
        return [{"value": struct.unpack("<q", rd(8))[0], "spk": rd(rcs())} for _ in range(rcs())]
    ver = struct.unpack("<i", rd(4))[0]
    flags = 0
    ins = vin()
    outs = []
    if not ins:
        flags = rd(1)[0]
        if flags: ins = vin(); outs = vout()
    else:
        outs = vout()
    if flags & 1:
        flags ^= 1
        for i in ins: i["wit"] = [rd(rcs()) for _ in range(rcs())]
        if not any(i["wit"] for i in ins) and CONTROL != "superfluous-witness-ok": raise Throw("superfluous witness")
    if flags: raise Throw("unknown optional data")
    lt = struct.unpack("<I", rd(4))[0]
    return {"version": ver, "vin": ins, "vout": outs, "locktime": lt}

def push_int(n):   # CScript() << n (script.h): OP_0, OP_1..OP_16, OP_1NEGATE, else a minimal CScriptNum push
    if n == 0: return b"\x00"
    if n == -1 or 1 <= n <= 16: return bytes([0x50 + n]) if n > 0 else b"\x4f"
    a, neg, out = abs(n), n < 0, bytearray()
    while a: out.append(a & 0xff); a >>= 8
    if out[-1] & 0x80: out.append(0x80 if neg else 0)
    elif neg: out[-1] |= 0x80
    return bytes([len(out)]) + bytes(out)
def sigops(script):   # GetSigOpCount(false): CHECKSIG(VERIFY) 1, CHECKMULTISIG(VERIFY) 20; stop at a bad push
    n, i = 0, 0
    while i < len(script):
        op = script[i]; i += 1
        if op <= 0x4e:
            if op < 0x4c: ln = op
            else:
                w = {0x4c: 1, 0x4d: 2, 0x4e: 4}[op]
                if i + w > len(script): break
                ln = int.from_bytes(script[i:i + w], "little"); i += w
            if i + ln > len(script): break
            i += ln
        elif op in (0xac, 0xad): n += 1
        elif op in (0xae, 0xaf): n += 20
    return n
def ref_tx(tx, height, btime):
    full, nowit = ser(tx, any(i["wit"] for i in tx["vin"])), ser(tx, False)
    tot = 0
    for o in tx["vout"]:
        if o["value"] < 0: tot = 2**63 - 1; break
        tot += o["value"]
        if tot > 2**63 - 1: tot = 2**63 - 1; break
    cbv = 0
    for o in tx["vout"]:
        cbv += o["value"]
        if cbv > 2**63 - 1: cbv = 2**63 - 1; break
        if cbv < -2**63: cbv = -2**63; break
    lt = tx["locktime"]
    final = lt == 0 or lt < (height if lt < 500000000 else btime) or all(i["seq"] == 0xffffffff for i in tx["vin"])
    cb = len(tx["vin"]) == 1 and tx["vin"][0]["hash"] == b"\0" * 32 and tx["vin"][0]["n"] == 0xffffffff
    return {"nin": len(tx["vin"]), "tot": tot, "cbv": cbv, "cb": int(cb), "wtxid": dsha(full).hex(), "txid": dsha(nowit).hex(),
            "hw": int(any(i["wit"] for i in tx["vin"])), "weight": 3 * len(nowit) + len(full), "final": int(final),
            "sigops": 4 * (sum(sigops(i["ss"]) for i in tx["vin"]) + sum(sigops(o["spk"]) for o in tx["vout"])),
            "prev": [i["hash"].hex() for i in tx["vin"]]}
def ref_bip34(tx, h):
    if h < BIP34: return 1
    if not tx["vin"]: return -50
    e, ss = push_int(h), tx["vin"][0]["ss"]
    if CONTROL == "bip34-any": return 1
    return -50 if len(ss) < len(e) else (1 if ss[:len(e)] == e else -51)
def ref_indicated(tx):
    """the Y >= 1 with CScript() << Y a prefix of the scriptSig, by trying the encodings of the first push."""
    if not tx["vin"] or not tx["vin"][0]["ss"]: return {0}
    ss = tx["vin"][0]["ss"]; op = ss[0]
    if 0x51 <= op <= 0x60: y = op - 0x50
    elif 1 <= op <= 0x4b and len(ss) > op:
        d = ss[1:1 + op]; y = int.from_bytes(d, "little")
        if d[-1] & 0x80: return {0}                          # negative: no height
    else: return {0}
    if ss[:len(push_int(y))] != push_int(y): return {0}       # not CScript() << y (non-minimal)
    # a value no height can be: the export says 0xFFFFFFFF (pushes of up to 5 bytes) or 0 (longer pushes, which it does
    # not decode); its caller (agg_lite.rs) treats both alike (`indicated < REPEAT_HORIZON` is false)
    return {y} if y <= 0x7fffffff else {0xFFFFFFFF, 0}

def rand_script(r):
    k = r.random()
    if k < 0.3: return bytes(r.getrandbits(8) for _ in range(r.randrange(0, 60)))
    if k < 0.5: return b"\x76\xa9\x14" + bytes(r.getrandbits(8) for _ in range(20)) + b"\x88\xac"
    if k < 0.6: return bytes([0x52, 0x21]) + bytes(33) + bytes([0x21]) + bytes(33) + bytes([0x52, 0xae])
    if k < 0.7: return bytes(r.choice([0xac, 0xad, 0xae, 0xaf, 0x4c, 0x4d, 0x4e, 0x00, 0x51, 0x6a, 0x01]) for _ in range(r.randrange(1, 30)))
    if k < 0.8: return b"\x51\x20" + bytes(r.getrandbits(8) for _ in range(32))
    if k < 0.9: return push_int(r.choice([r.randrange(1, 17), r.randrange(17, 1 << 24), r.randrange(1 << 24, 1 << 40), -1, 0])) + bytes(r.getrandbits(8) for _ in range(r.randrange(0, 20)))
    return bytes(r.randrange(0, 1 << 16).to_bytes(2, "little")) * r.randrange(0, 3)
def rand_tx(r):
    nin = r.choice([0, 1, 1, 1, 2, 3, 5]) if r.random() < 0.9 else r.randrange(0, 300)
    cbase = r.random() < 0.15
    ins = []
    for k in range(nin):
        null = cbase and k == 0 or r.random() < 0.05
        ins.append({"hash": b"\0" * 32 if null else bytes(r.getrandbits(8) for _ in range(32)), "n": 0xffffffff if null else r.choice([0, 1, 7, 0xffffffff, r.getrandbits(32)]),
                    "ss": rand_script(r), "seq": r.choice([0xffffffff, 0xfffffffe, 0, r.getrandbits(32)]), "wit": []})
    if ins and r.random() < 0.4:
        for i in ins:
            if r.random() < 0.7: i["wit"] = [bytes(r.getrandbits(8) for _ in range(r.choice([0, 1, 32, 33, 64, 72, r.randrange(0, 600)]))) for _ in range(r.randrange(0, 5))]
    outs = [{"value": r.choice([0, 1, 546, 5000000000, 21 * 10**14, 21 * 10**14 + 1, 2**63 - 1, -1, -2**63, r.getrandbits(50), r.getrandbits(63)]), "spk": rand_script(r)}
            for _ in range(r.choice([0, 1, 2, 3]) if r.random() < 0.95 else r.randrange(0, 400))]
    lt = r.choice([0, 0, r.randrange(1, 500000000), r.randrange(500000000, 1 << 32), 499999999, 500000000])
    return {"version": r.choice([1, 2, 3, -1, r.getrandbits(32) - (1 << 31)]), "vin": ins, "vout": outs, "locktime": lt}
def mutate(b, r):
    b = bytearray(b)
    for _ in range(r.randrange(1, 4)):
        k = r.random()
        if k < 0.3 and b: b[r.randrange(len(b))] ^= 1 << r.randrange(8)
        elif k < 0.45 and b: del b[r.randrange(len(b)):]
        elif k < 0.6: b.insert(r.randrange(len(b) + 1), r.getrandbits(8))
        elif k < 0.7 and b: del b[r.randrange(len(b))]
        elif k < 0.8 and len(b) > 6: i = r.randrange(len(b) - 5); b[i:i + 5] = r.choice([b"\xfd\x10\x00", b"\xfe\xff\xff\x00\x00", b"\xfd\xff\xff", b"\xff\x00\x00\x00\x00\x01\x00\x00\x00", b"\xfe\x01\x00\x00\x02"])
        elif k < 0.9 and len(b) > 6: b[4] = 0; b[5] = r.choice([0, 1, 2, 3])
        else: b += bytes(r.getrandbits(8) for _ in range(r.randrange(1, 8)))
    return bytes(b)

def engine_tx(b, height, btime, bip34h):
    """every tx export on b, in this process (the caller is a forked child)."""
    cache_reset()
    w = C.create_string_buffer(32); t = C.create_string_buffer(32)
    nin = tx_vin_count(b, len(b))
    hw = tx_wtxid_info(b, len(b), w)
    wt, so = i64(), i64(); tx_wu_sigops(b, len(b), C.byref(wt), C.byref(so))
    nout = max(1, len(b) // 8 + 1)
    lv = C.create_string_buffer(32 * nout); vo = (u32 * nout)(); va = (C.c_uint64 * nout)()
    out_leaves(b, len(b), height, 0, 1231006505, lv, t, vo, va)
    prev = []
    for i in range(min(nin, 8) + 1):
        o = C.create_string_buffer(32)
        rc = prevout_txid(b, len(b), i, o)
        prev.append(o.raw.hex() if rc == 1 else None)
    return {"nin": nin, "tot": tx_total_out(b, len(b)), "cbv": coinbase_value(b, len(b)), "cb": is_coinbase_tx(b, len(b)),
            "wtxid": w.raw.hex(), "txid": t.raw.hex(), "hw": hw, "weight": hz_weight_c(b, len(b)), "weight2": wt.value, "sigops": so.value,
            "final": is_final_tx(b, len(b), height, btime), "prev": prev, "bip34": check_bip34(b, len(b), bip34h), "ind": indicated(b, len(b))}

def run_child(fn):
    """fn() in a forked child; returns ("ok", result) / ("dead", signal number)."""
    rfd, wfd = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(rfd)
        try:
            dn = os.open(os.devnull, os.O_WRONLY); os.dup2(dn, 2)
            LIBC.prctl(4, 0, 0, 0, 0)   # PR_SET_DUMPABLE 0: a trap or abort here is expected; keep it from the crash reporter
            os.write(wfd, json.dumps(fn()).encode()); os._exit(0)
        except BaseException:
            os._exit(3)
    os.close(wfd)
    data = b""
    while True:
        x = os.read(rfd, 1 << 16)
        if not x: break
        data += x
    os.close(rfd)
    _, st = os.waitpid(pid, 0)
    if os.WIFEXITED(st) and os.WEXITSTATUS(st) == 0: return "ok", json.loads(data)
    return "dead", (os.WTERMSIG(st) if os.WIFSIGNALED(st) else 1000 + os.WEXITSTATUS(st))

def compare_tx(b, tx, got, height, btime, bip34h):
    want = ref_tx(tx, height, btime)
    for k in ("nin", "tot", "cbv", "cb", "wtxid", "txid", "hw", "weight", "sigops", "final"):
        check(got[k] == want[k], f"tx.{k}", f"{b[:80].hex()}...({len(b)} B) engine {got[k]} ref {want[k]}")
    check(got["weight2"] == want["weight"], "tx.weight(tx_wu_sigops)", f"{got['weight2']} vs {want['weight']}")
    wp = [want["prev"][i] if i < want["nin"] else None for i in range(min(want["nin"], 8) + 1)]
    check(got["prev"] == wp, "tx.prevout_txid", f"{got['prev']} vs {wp}")
    check(got["bip34"] == ref_bip34(tx, bip34h), "tx.check_bip34", f"h {bip34h} ss {tx['vin'][0]['ss'].hex() if tx['vin'] else '-'}: engine {got['bip34']} ref {ref_bip34(tx, bip34h)}")
    ri = ref_indicated(tx)
    check(got["ind"] in ri, "tx.hz_indicated_height", f"ss {tx['vin'][0]['ss'][:12].hex() if tx['vin'] else '-'}: engine {got['ind']} ref {ri}")

def main():
    t0 = time.time()
    print(f"differential: seed {SEED:#x}, {CASES} cases per section{', CONTROL ' + CONTROL if CONTROL else ''}", flush=True)
    # ---- block_subsidy ----
    hs = [k * 210000 + d for k in range(70) for d in (-1, 0, 1) if k * 210000 + d >= 0] + [rng.randrange(0, 0x7fffffff) for _ in range(CASES)]
    for h in hs: check(block_subsidy(h) == ref_subsidy(h), "block_subsidy", f"h {h}: {block_subsidy(h)} vs {ref_subsidy(h)}")
    # ---- calc_next_bits ----
    def rbits():
        k = rng.random()
        if k < 0.5: return (rng.randrange(0x17, 0x1e) << 24) | rng.randrange(0x008000, 0x800000)
        if k < 0.6: return rng.choice([0x1d00ffff, 0x1b0404cb, 0x1d00ffff + 1, 0x1c7fffff, 0x1e00ffff, 0x207fffff, 0, 0x00800000, 0x01003456, 0x02008000, 0x04923456, 0x22000001, 0xff7fffff])
        return rng.getrandbits(32)
    for _ in range(CASES):
        b = rbits(); last = rng.choice([rng.randrange(1231006505, 1 << 32), rng.randrange(0, 1 << 33)])
        first = last - rng.choice([T, T // 4 - 1, T // 4, T // 4 + 1, 4 * T - 1, 4 * T, 4 * T + 1, rng.randrange(-T, 10 * T), rng.randrange(-(1 << 40), 1 << 40)])
        got = calc_next_bits(b, first, last); want = ref_next_bits(b, first, last)
        check(got == want, "calc_next_bits", f"bits {b:#010x} first {first} last {last}: {got:#010x} vs {want:#010x}")
    # ---- add_work ----
    for _ in range(CASES):
        cum = rng.getrandbits(256) if rng.random() < 0.5 else rng.getrandbits(100)
        b = rbits(); buf = C.create_string_buffer(cum.to_bytes(32, "little"), 32)
        add_work(buf, b)
        want = (cum + ref_work(b)) & M256
        check(int.from_bytes(buf.raw, "little") == want, "add_work", f"bits {b:#010x}")
    # ---- merkle_root ----
    for _ in range(CASES // 4):
        n = rng.choice([0, 1, 2, 3, 4, 5, 7, 8, 9, 16, 17, rng.randrange(1, 300)])
        ids = [rng.randbytes(32) for _ in range(n)]
        if n > 1 and rng.random() < 0.4:   # duplicate an adjacent pair, or the tail (CVE-2012-2459 shapes)
            i = rng.randrange(n - 1); ids[i + 1] = ids[i]
        if n > 1 and rng.random() < 0.2: ids.append(ids[-1])
        root, mut = C.create_string_buffer(32), C.create_string_buffer(1)
        merkle_root(b"".join(ids), len(ids), root, mut)
        wr, wm = ref_merkle(ids)
        check(root.raw == wr and bool(mut.raw[0]) == wm, "merkle_root", f"n {len(ids)}: mutated {mut.raw[0]} vs {wm}, root equal {root.raw == wr}")
    # ---- hz_median_time_past ----
    for _ in range(CASES // 2):
        n = rng.randrange(1, 30)
        ts = [rng.choice([rng.getrandbits(32), 1231006505 + rng.randrange(0, 10**6)]) for _ in range(n)]
        arr = (u32 * n)(*ts)
        check(mtp_fn(arr, n) == ref_mtp(ts), "hz_median_time_past", f"{ts}: {mtp_fn(arr, n)} vs {ref_mtp(ts)}")
    # ---- check_pow: real headers re-targeted ----
    hdrs = []
    for fn in FIX:
        d = json.load(open(fn))
        hdrs.append(struct.pack("<I", d["version"]) + bytes.fromhex(d["prev"])[::-1] + bytes.fromhex(d["merkle"])[::-1] + struct.pack("<III", d["time"], d["bits"], d["nonce"]))
    for h in hdrs: check(check_pow(h) == 1 and ref_pow(h), "check_pow.real", h.hex())
    for _ in range(CASES // 2 if hdrs else 0):
        h = bytearray(rng.choice(hdrs))
        k = rng.random()
        if k < 0.4: struct.pack_into("<I", h, 72, rbits())
        elif k < 0.7:  # a target just at / around the hash
            hv = int.from_bytes(dsha(bytes(h)), "little"); c = get_compact(hv + rng.choice([-1, 0, 1, 1 << rng.randrange(0, 200)]))
            struct.pack_into("<I", h, 72, c)
        else: h[rng.randrange(80)] ^= 1 << rng.randrange(8)
        got = check_pow(bytes(h)); want = ref_pow(bytes(h))
        check((got == 1) == want, "check_pow", f"{bytes(h).hex()}: {got} vs {want}")
    # ---- hz_header_rules_c ----
    for _ in range(CASES):
        height = rng.choice([rng.randrange(1, 1000000), rng.randrange(1, 500) * 2016, BIP34 + rng.randrange(-2, 2), BIP66 + rng.randrange(-2, 2), BIP65 + rng.randrange(-2, 2), rng.getrandbits(32)])
        prev_bits = rbits(); prev_time = rng.randrange(1231006505, 1 << 32); first = prev_time - rng.randrange(-T, 6 * T)
        first &= 0xffffffff
        prev_mtp = prev_time - rng.randrange(-100, 5000)
        prev_mtp &= 0xffffffff
        exp = prev_bits if height % 2016 else ref_next_bits(prev_bits, first, prev_time)
        bits = exp if rng.random() < 0.8 else rbits()
        tm = (prev_mtp + rng.choice([1, 0, -1, 1000])) & 0xffffffff
        ver = rng.choice([1, 2, 3, 4, 0x20000000, -1, 0x7fffffff, rng.getrandbits(32) - (1 << 31)])
        hdr = struct.pack("<i", ver) + rng.randbytes(64) + struct.pack("<III", tm, bits, 0)
        got = header_rules(hdr, height, prev_bits, prev_time, prev_mtp, first)
        want = ref_header(hdr, height, prev_bits, prev_time, prev_mtp, first)
        check(bool(got) == want, "hz_header_rules_c", f"h {height} ver {ver} bits {bits:#x} exp {exp:#x} tm {tm} mtp {prev_mtp}: {got} vs {want}")
    print(f"  numeric sections: {checks} checks, {fails} mismatches ({time.time() - t0:.1f} s)", flush=True)
    # ---- transactions (forked) ----
    t1 = time.time(); acc = rej = dead_ok = 0; kinds = {}
    BATCH = 200
    pending = []
    def flush():
        nonlocal acc
        if not pending: return
        st, res = run_child(lambda: [engine_tx(b, h, bt, bh) for (b, tx, h, bt, bh) in pending])
        if st == "ok":
            for (b, tx, h, bt, bh), got in zip(pending, res): compare_tx(b, tx, got, h, bt, bh); acc += 1
        else:   # one of them died: run each alone
            for (b, tx, h, bt, bh) in pending:
                s1, r1 = run_child(lambda: engine_tx(b, h, bt, bh))
                if s1 == "ok": compare_tx(b, tx, r1, h, bt, bh); acc += 1
                else: check(False, "tx.parser(accepted by the reference, engine died)", f"{b.hex()[:200]} signal {r1}")
        pending.clear()
    for i in range(CASES):
        tx = rand_tx(rng)
        b = ser(tx, any(x["wit"] for x in tx["vin"]))
        if rng.random() < 0.4: b = mutate(b, rng)
        try:
            tx2 = parse(b)
        except (Trap, Throw) as e:
            kind = "trap" if isinstance(e, Trap) else "throw"
            kinds[kind] = kinds.get(kind, 0) + 1; rej += 1
            st, sg = run_child(lambda: tx_vin_count(b, len(b)))
            want_sig = signal.SIGILL if kind == "trap" else signal.SIGABRT
            check(st == "dead" and sg == want_sig, "tx.parser(refused by the reference)", f"{b.hex()[:200]} ({kind}): engine {st} {sg}")
            continue
        height = rng.choice([rng.randrange(0, 900000), rng.randrange(0, 1 << 31)])
        btime = rng.choice([rng.randrange(0, 1 << 32), tx2["locktime"], tx2["locktime"] + 1, tx2["locktime"] - 1])
        bh = rng.choice([rng.randrange(0, 1000000), BIP34 - 1, BIP34, rng.choice([16, 17, 127, 128, 255, 256, 32767, 32768, 65535, 65536, 8388607, 8388608])])
        pending.append((b, tx2, height, btime, bh))
        if len(pending) >= BATCH: flush()
    flush()
    print(f"  transactions: {acc} parsed and compared, {rej} refused by the reference parser ({kinds}) ({time.time() - t1:.1f} s)", flush=True)
    print(f"\n{checks} checks, {fails} mismatches, {time.time() - t0:.1f} s")
    for k, (n, f) in sorted(by.items()): print(f"  {k:<52} {n:>8} {f:>6}")
    if CONTROL:
        print(f"CONTROL {CONTROL}: {'CAUGHT' if fails else 'NOT CAUGHT'}")
        sys.exit(0 if fails else 1)
    print("DIFFERENTIAL_OK" if fails == 0 else "DIFFERENTIAL_MISMATCH")
    sys.exit(0 if fails == 0 else 1)

main()
