#!/usr/bin/env python3
"""The era benchmark's block picks, from the archive node (read-only RPC through bitcoin-cli). Run with python3 -I.

    pick.py eras                                   # the first height of each era window (by median time past)
    pick.py stats --cache stats.tsv --stride 144   # sample every era window, one row per block (resumable)
    pick.py pick --cache stats.tsv --fixed blocks.txt --seed 30112026 --tip 978200 --out picks.tsv
    pick.py fix-block block_2016.json              # add the retarget context mkblock.py leaves out
    pick.py selftest                               # the sigop counter and the draw, no node

What "heaviest" means here (README.md): the largest of the SAMPLED blocks (every --stride-th height of the window), by
  ins     non-coinbase inputs,
  weight  the block's weight (getblock: header included),
  sigops  the block's signature-operation cost as consensus counts it (BIP141 GetTransactionSigOpCost: legacy
          CHECKSIG/CHECKMULTISIG in every scriptSig and scriptPubKey x4, P2SH redeem scripts x4, witness v0 programs x1;
          taproot counts nothing), computed here from getblock verbosity 3 (the prevouts).
The random heights: one uniform draw in each of 10 equal slices of [1, tip], from random.Random(seed): the seed and the
tip are written beside every pick, so the draw can be repeated.
"""
import calendar
import json
import os
import random
import subprocess
import sys
import time

CLI = os.environ.get("BITCOIN_CLI", "bitcoin-cli")
# Era windows (calendar years, UTC, by median time past): PLAN.md's "the heaviest" row.
ERAS = (("2015-2017", "2015-01-01", "2018-01-01"), ("2021-2023", "2021-01-01", "2024-01-01"),
        ("2024-2026", "2024-01-01", "2027-01-01"))
METRICS = ("ins", "weight", "sigops")
COLS = ("height", "era", "time", "txs", "ins", "weight", "sigops")


def cli(*a):
    return subprocess.run([CLI, *map(str, a)], capture_output=True, text=True, check=True).stdout


def epoch(day):
    return calendar.timegm(time.strptime(day, "%Y-%m-%d"))


def header(h):
    return json.loads(cli("getblockheader", cli("getblockhash", h).strip()))


def first_height_at(t, tip):
    """The first height whose median time past is >= t (MTP never decreases), or tip + 1."""
    lo, hi = 0, tip + 1
    while lo < hi:
        mid = (lo + hi) // 2
        if header(mid)["mediantime"] >= t:
            hi = mid
        else:
            lo = mid + 1
    return lo


def era_windows(tip):
    """[(name, first height, last height)] clipped to the tip."""
    out = []
    for name, a, b in ERAS:
        lo, hi = first_height_at(epoch(a), tip), first_height_at(epoch(b), tip) - 1
        if lo <= min(hi, tip):
            out.append((name, lo, min(hi, tip)))
    return out


# ---------- sigop cost (Bitcoin Core: script.cpp GetSigOpCount, tx_verify.cpp GetTransactionSigOpCost) ----------

OP_0, OP_PUSHDATA1, OP_PUSHDATA2, OP_PUSHDATA4, OP_1, OP_16 = 0x00, 0x4c, 0x4d, 0x4e, 0x51, 0x60
OP_CHECKSIG, OP_CHECKSIGVERIFY, OP_CHECKMULTISIG, OP_CHECKMULTISIGVERIFY = 0xac, 0xad, 0xae, 0xaf
MAX_PUBKEYS_PER_MULTISIG = 20
WITNESS_SCALE = 4


def ops(script):
    """(opcode, push data or None) for each op; stops at a truncated push, as GetOp does."""
    i, n = 0, len(script)
    while i < n:
        op = script[i]
        i += 1
        if op <= OP_PUSHDATA4:
            if op < OP_PUSHDATA1:
                size = op
            else:
                w = {OP_PUSHDATA1: 1, OP_PUSHDATA2: 2, OP_PUSHDATA4: 4}[op]
                if i + w > n:
                    return
                size = int.from_bytes(script[i:i + w], "little")
                i += w
            if i + size > n:
                return
            yield op, script[i:i + size]
            i += size
        else:
            yield op, None


def sigop_count(script, accurate):
    n, last = 0, 0xff
    for op, _ in ops(script):
        if op in (OP_CHECKSIG, OP_CHECKSIGVERIFY):
            n += 1
        elif op in (OP_CHECKMULTISIG, OP_CHECKMULTISIGVERIFY):
            n += (last - OP_1 + 1) if accurate and OP_1 <= last <= OP_16 else MAX_PUBKEYS_PER_MULTISIG
        last = op
    return n


def push_only_last(script):
    """The last push of a push-only script (P2SH's redeem script), or None when it is not push-only."""
    last = None
    for op, data in ops(script):
        if op > OP_16:
            return None
        last = data if data is not None else b""
    return last


def is_p2sh(spk):
    return len(spk) == 23 and spk[0] == 0xa9 and spk[1] == 0x14 and spk[22] == 0x87


def witness_program(spk):
    """(version, program) when spk is a witness program, else None."""
    if not 4 <= len(spk) <= 42 or spk[1] + 2 != len(spk):
        return None
    if spk[0] == OP_0:
        return 0, spk[2:]
    if OP_1 <= spk[0] <= OP_16:
        return spk[0] - OP_1 + 1, spk[2:]
    return None


def witness_sigops(version, program, witness):
    if version == 0:
        if len(program) == 20:
            return 1
        if len(program) == 32 and witness:
            return sigop_count(bytes.fromhex(witness[-1]), True)
    return 0


def tx_sigop_cost(tx):
    """GetTransactionSigOpCost(tx, coins, STANDARD flags with P2SH + WITNESS) from a getblock-3 transaction."""
    legacy = 0
    for vin in tx["vin"]:
        sig = bytes.fromhex(vin["coinbase"]) if "coinbase" in vin else bytes.fromhex(vin["scriptSig"]["hex"])
        legacy += sigop_count(sig, False)
    for vout in tx["vout"]:
        legacy += sigop_count(bytes.fromhex(vout["scriptPubKey"]["hex"]), False)
    cost = legacy * WITNESS_SCALE
    if "coinbase" in tx["vin"][0]:
        return cost
    for vin in tx["vin"]:
        spk = bytes.fromhex(vin["prevout"]["scriptPubKey"]["hex"])
        sig = bytes.fromhex(vin["scriptSig"]["hex"])
        wit = vin.get("txinwitness") or []
        prog = spk
        if is_p2sh(spk):
            redeem = push_only_last(sig)
            if redeem is not None:
                cost += sigop_count(redeem, True) * WITNESS_SCALE
                prog = redeem
            else:
                prog = b""
        wp = witness_program(prog)
        if wp is not None:
            cost += witness_sigops(wp[0], wp[1], wit)
    return cost


def block_row(h, era):
    b = json.loads(cli("getblock", cli("getblockhash", h).strip(), 3))
    ins = sum(len(t["vin"]) for t in b["tx"][1:])
    return {"height": h, "era": era, "time": b["time"], "txs": len(b["tx"]), "ins": ins, "weight": b["weight"],
            "sigops": sum(tx_sigop_cost(t) for t in b["tx"])}


def read_tsv(path):
    try:
        with open(path) as f:
            lines = [ln.rstrip("\n").split("\t") for ln in f if ln.strip()]
    except FileNotFoundError:
        return []
    if not lines:
        return []
    head = lines[0]
    return [dict(zip(head, r)) for r in lines[1:]]


def cmd_stats(a):
    tip = int(cli("getblockcount"))
    have = {int(r["height"]) for r in read_tsv(a.cache)}
    new = not os.path.exists(a.cache) or os.path.getsize(a.cache) == 0
    with open(a.cache, "a") as f:
        if new:
            f.write("\t".join(COLS) + "\n")
        for name, lo, hi in era_windows(tip):
            todo = [h for h in range(lo, hi + 1, a.stride) if h not in have]
            print(f"{name}: heights {lo}..{hi}, stride {a.stride}: {len(todo)} to read", flush=True)
            for i, h in enumerate(todo):
                r = block_row(h, name)
                f.write("\t".join(str(r[c]) for c in COLS) + "\n")
                f.flush()
                if i % 100 == 0:
                    print(f"  {name} {i}/{len(todo)} (height {h})", flush=True)
    print("STATS_DONE")
    return 0


def read_fixed(path):
    out = []
    with open(path) as f:
        for ln in f:
            if ln.strip() and not ln.startswith("#"):
                h, g, why = ln.rstrip("\n").split("\t", 2)
                out.append((int(h), g, why))
    return out


def heaviest(rows):
    """{height: [reasons]}: the largest block by each metric in each era (ties: the lower height)."""
    out = {}
    for era in dict.fromkeys(r["era"] for r in rows):
        er = [r for r in rows if r["era"] == era]
        for m in METRICS:
            best = max(er, key=lambda r: (int(r[m]), -int(r["height"])))
            out.setdefault(int(best["height"]), []).append(
                f"heaviest by {m} of {len(er)} sampled blocks in {era} ({m} {best[m]})")
    return out


def random_heights(seed, tip, n=10, avoid=()):
    """One uniform height in each of n equal slices of [1, tip]; a draw that hits `avoid` is drawn again."""
    rng, out = random.Random(seed), []
    for i in range(n):
        lo, hi = 1 + i * tip // n, (i + 1) * tip // n
        while True:
            h = rng.randint(lo, hi)
            if h not in avoid and h not in out:
                break
        out.append(h)
    return out


def cmd_pick(a):
    rows = read_tsv(a.cache)
    if not rows:
        raise SystemExit(f"pick: no rows in {a.cache} (run `pick.py stats` first)")
    fixed = {h for h, _, _ in read_fixed(a.fixed)}
    heavy = heaviest(rows)
    taken = fixed | set(heavy)
    rnd = random_heights(a.seed, a.tip, a.n, avoid=taken)
    with open(a.out, "w") as f:
        f.write(f"# picked {time.strftime('%d.%m.%Y %H:%M UTC', time.gmtime())} from {a.cache} ({len(rows)} sampled "
                f"blocks); random: seed {a.seed}, tip {a.tip}, {a.n} slices\n")
        for h, why in sorted(heavy.items()):
            note = "; ".join(why) + ("; also in the fixed list" if h in fixed else "")
            if h not in fixed:
                f.write(f"{h}\theaviest\t{note}\n")
            else:
                print(f"  {h} is already in the fixed list: {note}")
        for i, h in enumerate(rnd):
            f.write(f"{h}\trandom\tslice {i + 1} of {a.n} of [1, {a.tip}], seed {a.seed}\n")
    print(open(a.out).read(), end="")
    return 0


def cmd_eras(_a):
    tip = int(cli("getblockcount"))
    for name, lo, hi in era_windows(tip):
        print(f"{name}\t{lo}\t{hi}")
    return 0


def cmd_fix_block(a):
    """The retarget context mkblock.py leaves out (engine/results/edge_blocks: 419,328 and 481,824 failed without it):
    epoch_start = time of the first block of the epoch holding h-1, prev_time / prev_bits = block h-1's. Correct at
    every height; the host needs them at a retarget height."""
    with open(a.json) as f:
        j = json.load(f)
    h = int(j["height"])
    prev = header(h - 1)
    j["prev_time"], j["prev_bits"] = int(prev["time"]), int(prev["bits"], 16)
    j["epoch_start"] = int(header(((h - 1) // 2016) * 2016)["time"])
    with open(a.json + ".tmp", "w") as f:
        json.dump(j, f)
    os.replace(a.json + ".tmp", a.json)
    print(f"block {h}: epoch_start {j['epoch_start']} prev_time {j['prev_time']} prev_bits {j['prev_bits']:#x}")
    return 0


def selftest():
    fails = []

    def check(ok, what):
        print(("  ok   " if ok else "  FAIL ") + what)
        if not ok:
            fails.append(what)

    p2pkh = bytes.fromhex("76a914" + "11" * 20 + "88ac")
    check(sigop_count(p2pkh, False) == 1, "P2PKH output: 1 sigop")
    ms = bytes([0x52]) + (bytes([33]) + b"\x02" * 33) * 3 + bytes([0x53, OP_CHECKMULTISIG])
    check(sigop_count(ms, False) == 20 and sigop_count(ms, True) == 3, "2-of-3 CHECKMULTISIG: 20 legacy, 3 accurate")
    check(sigop_count(bytes([0x4c, 0x05, 1, 2]), False) == 0, "a truncated push stops the count (GetOp fails)")
    check(sigop_count(bytes([0x02, 0xac, 0xac, 0xac]), False) == 1, "pushed data is not an opcode")
    p2sh_spk = bytes.fromhex("a914" + "22" * 20 + "87")
    sig = bytes([0x00, 0x47]) + b"\x30" * 71 + bytes([OP_PUSHDATA1, len(ms)]) + ms     # 105-byte redeem script
    tx = {"vin": [{"scriptSig": {"hex": sig.hex()}, "prevout": {"scriptPubKey": {"hex": p2sh_spk.hex()}}}],
          "vout": [{"scriptPubKey": {"hex": p2pkh.hex()}}]}
    check(tx_sigop_cost(tx) == (1 + 3) * 4, "P2SH 2-of-3 spend + P2PKH output: (1 + 3) x 4 = 16")
    wpkh = bytes.fromhex("0014" + "33" * 20)
    tx = {"vin": [{"scriptSig": {"hex": ""}, "txinwitness": ["30" * 71, "02" * 33],
                   "prevout": {"scriptPubKey": {"hex": wpkh.hex()}}}], "vout": [{"scriptPubKey": {"hex": wpkh.hex()}}]}
    check(tx_sigop_cost(tx) == 1, "P2WPKH spend: 1 (witness, not scaled); its P2WPKH output: 0")
    wsh = bytes.fromhex("0020" + "44" * 32)
    tx = {"vin": [{"scriptSig": {"hex": ""}, "txinwitness": ["", "30" * 71, "30" * 71, ms.hex()],
                   "prevout": {"scriptPubKey": {"hex": wsh.hex()}}}], "vout": []}
    check(tx_sigop_cost(tx) == 3, "P2WSH 2-of-3: 3 (accurate, witness)")
    nested = bytes.fromhex("0014" + "55" * 20)
    tx = {"vin": [{"scriptSig": {"hex": (bytes([len(nested)]) + nested).hex()}, "txinwitness": ["30" * 71, "02" * 33],
                   "prevout": {"scriptPubKey": {"hex": p2sh_spk.hex()}}}], "vout": []}
    check(tx_sigop_cost(tx) == 1, "P2SH-P2WPKH: 1 (the redeem script has no CHECKSIG; its witness program counts 1)")
    tr = bytes.fromhex("5120" + "66" * 32)
    tx = {"vin": [{"scriptSig": {"hex": ""}, "txinwitness": ["30" * 64], "prevout": {"scriptPubKey": {"hex": tr.hex()}}}],
          "vout": [{"scriptPubKey": {"hex": tr.hex()}}]}
    check(tx_sigop_cost(tx) == 0, "taproot: 0")
    cb = {"vin": [{"coinbase": "03" + "aa" * 3}], "vout": [{"scriptPubKey": {"hex": p2pkh.hex()}}]}
    check(tx_sigop_cost(cb) == 4, "coinbase: legacy only (its P2PKH output 1 x 4)")
    a, b = random_heights(7, 978200), random_heights(7, 978200)
    check(a == b and len(set(a)) == 10, "the draw repeats from its seed, 10 distinct heights")
    check(all(1 + i * 978200 // 10 <= h <= (i + 1) * 978200 // 10 for i, h in enumerate(a)), "one height per slice")
    c = random_heights(7, 978200, avoid={a[0]})
    check(a[0] not in c, "a draw that hits a fixed block is drawn again")
    rows = [{"height": "10", "era": "x", "ins": "5", "weight": "9", "sigops": "1"},
            {"height": "20", "era": "x", "ins": "7", "weight": "3", "sigops": "1"}]
    hv = heaviest(rows)
    check(set(hv) == {10, 20} and len(hv[10]) == 2 and len(hv[20]) == 1, "heaviest: by each metric, a tie to the lower")
    print(f"{len(fails)} failure(s)")
    return 1 if fails else 0


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("stats")
    s.add_argument("--cache", required=True)
    s.add_argument("--stride", type=int, default=144)
    p = sub.add_parser("pick")
    p.add_argument("--cache", required=True)
    p.add_argument("--fixed", required=True)
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--tip", type=int, required=True)
    p.add_argument("--n", type=int, default=10)
    p.add_argument("--out", required=True)
    sub.add_parser("eras")
    fb = sub.add_parser("fix-block")
    fb.add_argument("json")
    sub.add_parser("selftest")
    a = ap.parse_args(argv)
    return {"stats": cmd_stats, "pick": cmd_pick, "eras": cmd_eras, "fix-block": cmd_fix_block,
            "selftest": lambda _a: selftest()}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
