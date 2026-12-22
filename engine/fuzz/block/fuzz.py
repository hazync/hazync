#!/usr/bin/env python3
"""fuzz.py: the block-level differential (README.md). Random regtest blocks, valid and mutated, extend one base chain;
Bitcoin Core 28.0 (submitblock) is the referee, the engine guest (natively: native_engine.py + the product regtest
host, engine dev mode) decides the same blocks, and every block where they disagree on accept / reject, or on the
coins it creates and spends, is kept as a reproducible case.

  fuzz.py run --host <host_reg> --keys <native regtest keys> --bitcoind <bitcoind 28.0> --core-src <Core 28.0 tree>
              --out <dir> [--worker K] [--hours H] [--cases N] [--seed S]
  fuzz.py replay <case dir> --host ... --keys ... --bitcoind ... --core-src ...   (re-decide one kept case)

Each worker has its own bitcoind (ports from --worker), base chain and anchor (the guest's own state at the base tip,
from genesis), all derived from --seed (test_framework's keys come from Python's `random`, seeded here).
"""
import argparse, copy, hashlib, json, os, random, re, shutil, signal, struct, subprocess, sys, time

ap = argparse.ArgumentParser()
ap.add_argument("cmd", choices=["run", "replay"])
ap.add_argument("case", nargs="?")
ap.add_argument("--host", required=True)
ap.add_argument("--keys", required=True)
ap.add_argument("--bitcoind", required=True)
ap.add_argument("--core-src", required=True)
ap.add_argument("--out")
ap.add_argument("--worker", type=int, default=0)
ap.add_argument("--hours", type=float, default=0)
ap.add_argument("--cases", type=int, default=0)
ap.add_argument("--seed", type=int, default=1)
ap.add_argument("--keep-all", action="store_true", help="keep every case, not only disagreements")
ap.add_argument("--act-heights", default="", help="dersig@H,cltv@H,csv@H,segwit@H: late regtest activations, for bitcoind (-testactivationheight) and the native guest (built with the same HZ_ACT_HEIGHTS, build.sh)")
A = ap.parse_args()

sys.path.insert(0, os.path.join(A.core_src, "test/functional"))
from test_framework.blocktools import add_witness_commitment, create_block, create_coinbase, get_witness_script  # noqa: E402
from test_framework.messages import (COIN, MAX_MONEY, COutPoint, CTransaction, CTxIn, CTxInWitness, CTxOut, hash256,  # noqa: E402
                                     ser_uint256, uint256_from_str, CBlock, from_hex)
from test_framework.key import ECKey, compute_xonly_pubkey, generate_privkey, sign_schnorr, tweak_add_privkey  # noqa: E402
from test_framework.script import (CScript, CScriptOp, LegacySignatureHash, OP_0, OP_1, OP_2, OP_3, OP_CHECKMULTISIG, OP_CHECKSIG,  # noqa: E402
                                   OP_CHECKLOCKTIMEVERIFY, OP_CHECKSEQUENCEVERIFY, OP_DROP, OP_DUP, OP_ENDIF, OP_EQUAL,
                                   OP_EQUALVERIFY, OP_HASH160, OP_IF, OP_RETURN, OP_TRUE, SIGHASH_ALL, SIGHASH_DEFAULT,
                                   SegwitV0SignatureHash, TaprootSignatureHash, hash160, sha256, taproot_construct)

ANYONE = CScript([OP_TRUE])
BASE = 232
# --act-heights: Core gets each as -testactivationheight; the generator reads SEGWIT_H (no witness data below it unless a
# case means to test unexpected-witness). Default: regtest's own (dersig/cltv/csv 1, segwit 0).
ACT = dict(x.split("@") for x in A.act_heights.split(",")) if A.act_heights else {}
SEGWIT_H = int(ACT.get("segwit", 0))
HEAVY = CScript([OP_0, OP_IF] + [OP_CHECKMULTISIG] * 197 + [OP_ENDIF, OP_1])   # 197 x 20 sigops, never executed
SEQ_FINAL = 0xffffffff


def subsidy(h):
    return (50 * COIN) >> (h // 150)


def rev_hex(n):
    return ser_uint256(n)[::-1].hex()


def bhash(b):
    return rev_hex(int.from_bytes(hash256(b.serialize()[:80]), "little"))


# ---- Core ----------------------------------------------------------------------------------------------------------
class Core:
    def __init__(self, datadir, worker):
        self.d, self.port = datadir, 19100 + 10 * worker   # not the rig's 18990
        self.cli_bin = os.path.join(os.path.dirname(A.bitcoind), "bitcoin-cli")
        shutil.rmtree(datadir, ignore_errors=True); os.makedirs(datadir)
        self.p = subprocess.Popen([A.bitcoind, "-regtest", f"-datadir={datadir}", f"-rpcport={self.port}", f"-port={self.port + 1}",
                                   "-listen=0", "-txindex=0", "-maxmempool=5", "-testactivationheight=bip34@110"]
                                  + [f"-testactivationheight={k}@{v}" for k, v in ACT.items()],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(200):
            try:
                self.cli("getblockcount"); break
            except RuntimeError:
                time.sleep(0.2)
        self.version = self.cli("getnetworkinfo")

    def cli(self, *a):
        r = subprocess.run([self.cli_bin, "-regtest", f"-datadir={self.d}", f"-rpcport={self.port}", "-stdin", str(a[0])],
                           input="".join(f"{x}\n" for x in a[1:]), capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(r.stderr.strip())
        return r.stdout.strip()

    def submit(self, b):
        # submitblock REPAIRS a block before validating it (rpc/mining.cpp -> UpdateUncommittedBlockStructures): a
        # coinbase with a witness commitment and an empty witness is given the default 32-byte nonce. Core would then be
        # judging other bytes than the guest gets, so such a block is judged in proposal mode (TestBlockValidity on
        # these bytes, no repair; it skips PoW, so PoW is checked here first) and is never connected.
        cb = b.vtx[0] if b.vtx else None
        if cb is not None and commit_index(cb) is not None and not (cb.wit.vtxinwit and cb.wit.vtxinwit[0].scriptWitness.stack):
            b.rehash()
            if b.sha256 > (0x7fffff << (8 * 29)):
                return "high-hash (proposal)"
            r = self.cli("getblocktemplate", json.dumps({"mode": "proposal", "data": b.serialize().hex()}))
            return "proposal-accepted" if r in ("", "null") else f"{r.strip(chr(34))} (proposal)"
        try:
            got = self.cli("submitblock", b.serialize().hex())
        except RuntimeError as e:
            m = str(e)
            if "Block decode failed" in m or "does not start with a coinbase" in m:
                return "decode-failed"
            raise
        return "accept" if got in ("", "null") else got

    def coin(self, txid_hex, n):
        r = self.cli("gettxout", txid_hex, str(n), "false")
        return json.loads(r) if r else None

    def stop(self):
        try:
            self.cli("stop")
            self.p.wait(30)
        except Exception:  # noqa: BLE001
            self.p.kill()


# ---- the chain model -----------------------------------------------------------------------------------------------
class Coin:
    __slots__ = ("value", "spk", "height", "flags", "mtp", "kind", "sec")

    def __init__(self, value, spk, height, flags, mtp, kind="anyone", sec=None):
        self.value, self.spk, self.height, self.flags, self.mtp, self.kind, self.sec = value, bytes(spk), height, flags, mtp, kind, sec

    def tup(self):
        return (self.value, self.spk, self.height, self.flags, self.mtp)


class Chain:
    def __init__(self, tip):
        self.times, self.gen_time, self.tip, self.height = [], 1296688602, tip, 0
        self.utxo, self.tracked, self.stage, self.spent = {}, set(), {}, {}

    def mtp(self, h):
        ts = ([self.gen_time] + self.times)[max(0, h - 10):h + 1]
        return sorted(ts)[len(ts) // 2]

    def recent(self):
        return list(reversed(([self.gen_time] + self.times)[-11:]))

    def prev_time(self):
        return ([self.gen_time] + self.times)[-1]

    def cb_flags(self, b, h):
        t = b.vtx[0]; t.rehash()
        s = bytes(t.vin[0].scriptSig) if t.vin else b""
        if not s:
            return 1
        y = s[0] - 0x50 if 0x51 <= s[0] <= 0x60 else (int.from_bytes(s[1:1 + s[0]], "little") if 1 <= s[0] <= 5 else 0)
        return 1 | (2 if (h < 110 and h < y < 100_000_000) or t.sha256 in self.tracked else 0)

    def tx_flags(self, t, made=None):
        fl = []
        for x in t.vin:
            c = self.utxo.get((x.prevout.hash, x.prevout.n)) or (made or {}).get((x.prevout.hash, x.prevout.n))
            fl.append(c.flags if c else 0)
        return 2 if fl and all(f & 2 for f in fl) else 0

    def accept(self, b, kinds=None):
        """Core accepted b: apply it to the model. kinds: (txid, n) -> (kind, secret) for outputs we can spend."""
        h = self.height + 1
        for i, t in enumerate(b.vtx):
            t.rehash()
            fl = self.cb_flags(b, h) if i == 0 else self.tx_flags(t)
            if i == 0 and fl & 2:
                self.tracked.add(t.sha256)
            if i:
                for x in t.vin:
                    u = self.utxo.pop((x.prevout.hash, x.prevout.n), None)
                    if u is not None:
                        self.spent[(x.prevout.hash, x.prevout.n)] = u
            for n, o in enumerate(t.vout):
                if not unspendable(o.scriptPubKey):
                    k, s = (kinds or {}).get((t.sha256, n), (kind_of(o.scriptPubKey), None))
                    self.utxo[(t.sha256, n)] = Coin(o.nValue, o.scriptPubKey, h, fl, self.mtp(h - 1), k, s)
        self.times.append(b.nTime)
        self.tip, self.height = b.sha256, h


def commit_index(cb):
    """Core's GetWitnessCommitmentIndex: the LAST output that is OP_RETURN 0x24 aa21a9ed..., or None."""
    r = None
    for i, o in enumerate(cb.vout):
        s = bytes(o.scriptPubKey)
        if len(s) >= 38 and s[:6] == b"\x6a\x24\xaa\x21\xa9\xed":
            r = i
    return r


def unspendable(spk):
    spk = bytes(spk)
    return (len(spk) > 0 and spk[0] == OP_RETURN) or len(spk) > 10000


def kind_of(spk):
    return "anyone" if bytes(spk) == bytes(ANYONE) else "unknown"


def to_json(c, blk, h, lie=None):
    """The block as the regtest host reads it (rig.py's format): every input's coin from the model, an absent coin
    given a plausible one (a prover can claim anything; the coin log must refuse it). lie: (tx index, input, field, new)."""
    made = {}
    for t in blk.vtx[1:]:
        t.rehash()
        fl = c.tx_flags(t, made)
        for n, o in enumerate(t.vout):
            made[(t.sha256, n)] = Coin(o.nValue, o.scriptPubKey, h, fl, c.mtp(h - 1))
    txs = []
    for ti, t in enumerate(blk.vtx[1:], 1):
        pv = []
        for ii, x in enumerate(t.vin):
            k = (x.prevout.hash, x.prevout.n)
            u = c.utxo.get(k) or made.get(k) or c.spent.get(k)
            u = u.tup() if u else (0, bytes(ANYONE), 1, 0, 0)
            d = {"value": u[0], "spk": u[1].hex(), "coin_height": u[2], "coin_is_coinbase": int(u[3]), "coin_mtp": u[4]}
            if lie and lie[0] == ti and lie[1] == ii:
                d[lie[2]] = lie[3]
            pv.append(d)
        txs.append({"raw": t.serialize().hex(), "prevouts": pv})
    return {"height": h, "bits": blk.nBits, "time": blk.nTime, "nonce": blk.nNonce, "version": blk.nVersion,
            "prev": rev_hex(blk.hashPrevBlock), "merkle": rev_hex(blk.hashMerkleRoot),
            "coinbase_hex": blk.vtx[0].serialize().hex(), "coinbase_flags": c.cb_flags(blk, h), "txs": txs,
            "recent_times": c.recent()}


# ---- spending ------------------------------------------------------------------------------------------------------
def new_key():
    k = ECKey(); k.generate(); return k, k.get_pubkey().get_bytes()


def make_output(kind, value):
    """(CTxOut, (kind, secret)) for a fresh coin of that kind."""
    if kind == "anyone":
        return CTxOut(value, ANYONE), ("anyone", None)
    if kind == "p2sh_true":
        return CTxOut(value, CScript([OP_HASH160, hash160(bytes(ANYONE)), OP_EQUAL])), (kind, None)
    if kind == "p2wsh_true":
        return CTxOut(value, CScript([OP_0, sha256(bytes(ANYONE))])), (kind, None)
    if kind in ("p2pkh", "p2wpkh"):
        k, pub = new_key()
        spk = CScript([OP_DUP, OP_HASH160, hash160(pub), OP_EQUALVERIFY, OP_CHECKSIG]) if kind == "p2pkh" else CScript([OP_0, hash160(pub)])
        return CTxOut(value, spk), (kind, (k.get_bytes().hex(), pub.hex()))
    if kind == "p2tr":
        p = generate_privkey(); x, _ = compute_xonly_pubkey(p); info = taproot_construct(x)
        return CTxOut(value, info.scriptPubKey), (kind, (tweak_add_privkey(p, info.tweak).hex(),))
    if kind == "tap_script":   # a one-leaf tree, leaf <key> OP_CHECKSIG, spent by its script path
        p = generate_privkey(); x, _ = compute_xonly_pubkey(p); lk = generate_privkey()
        return CTxOut(value, tap_leaf_info(x, lk).scriptPubKey), (kind, (lk.hex(), x.hex()))
    if kind in ("multisig", "p2wsh_multi"):   # 2-of-3, bare or in P2WSH
        ks = [new_key() for _ in range(3)]
        ms = CScript([OP_2] + [pub for _, pub in ks] + [OP_3, OP_CHECKMULTISIG])
        spk = ms if kind == "multisig" else CScript([OP_0, sha256(bytes(ms))])
        return CTxOut(value, spk), (kind, tuple(k.get_bytes().hex() + ":" + pub.hex() for k, pub in ks))
    if kind == "heavy_p2sh":
        return CTxOut(value, CScript([OP_HASH160, hash160(bytes(HEAVY)), OP_EQUAL])), (kind, None)
    if kind == "heavy_p2wsh":
        return CTxOut(value, CScript([OP_0, sha256(bytes(HEAVY))])), (kind, None)
    if kind.startswith("cltv:"):
        return CTxOut(value, CScript([int(kind[5:]), OP_CHECKLOCKTIMEVERIFY, OP_DROP, OP_TRUE])), (kind, None)
    if kind.startswith("csv:"):
        return CTxOut(value, CScript([int(kind[4:]), OP_CHECKSEQUENCEVERIFY, OP_DROP, OP_TRUE])), (kind, None)
    if kind == "op_return":
        return CTxOut(value, CScript([OP_RETURN, random.randbytes(random.randint(0, 40))])), ("op_return", None)
    if kind == "bigscript":   # > 10,000 bytes: unspendable for Core
        return CTxOut(value, bytes([OP_TRUE]) + bytes([0x61]) * 10_001), ("bigscript", None)
    raise ValueError(kind)


SPENDABLE = ["anyone", "p2sh_true", "p2wsh_true", "p2pkh", "p2wpkh", "p2tr", "tap_script", "multisig", "p2wsh_multi"]
LEGACY = ["anyone", "p2sh_true", "p2pkh", "multisig"]


def tap_leaf_info(x, lk):
    lx, _ = compute_xonly_pubkey(lk)
    return taproot_construct(x, [("l", CScript([lx, OP_CHECKSIG]))])


def ms_keys(sec):
    out = []
    for e in sec:
        kh, pub = e.split(":")
        k = ECKey(); k.set(bytes.fromhex(kh), True); out.append((k, bytes.fromhex(pub)))
    return out


def sign_tx(t, coins):
    """Fill scriptSig / witness for every input from its coin's kind (coins: one Coin per input, the truth)."""
    t.wit.vtxinwit = [CTxInWitness() for _ in t.vin]
    spent = [CTxOut(c.value, c.spk) for c in coins]
    for i, c in enumerate(coins):
        k = c.kind
        if k == "p2sh_true":
            t.vin[i].scriptSig = CScript([bytes(ANYONE)])
        elif k == "p2wsh_true":
            t.wit.vtxinwit[i].scriptWitness.stack = [bytes(ANYONE)]
        elif k == "heavy_p2sh":
            t.vin[i].scriptSig = CScript([bytes(HEAVY)])
        elif k == "heavy_p2wsh":
            t.wit.vtxinwit[i].scriptWitness.stack = [bytes(HEAVY)]
    for i, c in enumerate(coins):   # signatures last: they commit to every scriptSig-free field
        k = c.kind
        if k == "p2pkh":
            key = ECKey(); key.set(bytes.fromhex(c.sec[0]), True)
            h, _ = LegacySignatureHash(CScript(c.spk), t, i, SIGHASH_ALL)
            t.vin[i].scriptSig = CScript([key.sign_ecdsa(h) + bytes([SIGHASH_ALL]), bytes.fromhex(c.sec[1])])
        elif k == "multisig":
            ks = ms_keys(c.sec); h, _ = LegacySignatureHash(CScript(c.spk), t, i, SIGHASH_ALL)
            t.vin[i].scriptSig = CScript([OP_0] + [ks[j][0].sign_ecdsa(h) + bytes([SIGHASH_ALL]) for j in (0, 2)])
    for i, c in enumerate(coins):
        k = c.kind
        if k == "p2wpkh":
            key = ECKey(); key.set(bytes.fromhex(c.sec[0]), True); pub = bytes.fromhex(c.sec[1])
            code = CScript([OP_DUP, OP_HASH160, hash160(pub), OP_EQUALVERIFY, OP_CHECKSIG])
            t.wit.vtxinwit[i].scriptWitness.stack = [key.sign_ecdsa(SegwitV0SignatureHash(code, t, i, SIGHASH_ALL, c.value)) + bytes([SIGHASH_ALL]), pub]
        elif k == "p2tr":
            m = TaprootSignatureHash(t, spent, SIGHASH_DEFAULT, i)
            t.wit.vtxinwit[i].scriptWitness.stack = [sign_schnorr(bytes.fromhex(c.sec[0]), m)]
        elif k == "tap_script":
            lk, x = bytes.fromhex(c.sec[0]), bytes.fromhex(c.sec[1]); info = tap_leaf_info(x, lk); leaf = info.leaves["l"]
            m = TaprootSignatureHash(t, spent, SIGHASH_DEFAULT, i, scriptpath=True, leaf_script=leaf.script, leaf_ver=leaf.version)
            cbk = bytes([leaf.version + info.negflag]) + info.internal_pubkey + leaf.merklebranch
            t.wit.vtxinwit[i].scriptWitness.stack = [sign_schnorr(lk, m), bytes(leaf.script), cbk]
        elif k == "p2wsh_multi":
            ks = ms_keys(c.sec); ms = CScript([OP_2] + [pub for _, pub in ks] + [OP_3, OP_CHECKMULTISIG])
            hsh = SegwitV0SignatureHash(ms, t, i, SIGHASH_ALL, c.value)
            t.wit.vtxinwit[i].scriptWitness.stack = [b""] + [ks[j][0].sign_ecdsa(hsh) + bytes([SIGHASH_ALL]) for j in (0, 2)] + [bytes(ms)]
    if not any(w.scriptWitness.stack for w in t.wit.vtxinwit):
        t.wit.vtxinwit = []
    t.rehash()


# ---- the generator -------------------------------------------------------------------------------------------------
class Gen:
    """One case: 1-3 blocks on the base tip, each a random valid body, then mutations (most on the last block)."""

    def __init__(self, base, rng, tag):
        self.c = copy.deepcopy(base)
        self.r, self.tag, self.muts, self.env = rng, tag, [], {}

    def pick(self, coins, n, pred=lambda k, c: True):
        ks = [k for k, c in coins.items() if pred(k, c)]
        self.r.shuffle(ks)
        return ks[:n]

    def mature_ok(self, h):
        return lambda k, c: c.kind in SPENDABLE and not (c.flags & 1 and c.height + 100 > h) and not c.flags & 2

    def body(self, h, n_tx):
        """Random valid transactions for height h: (txs, coins per tx, kinds of new outputs, fee total)."""
        r, c = self.r, self.c
        pool = {k: v for k, v in c.utxo.items()}
        txs, tcoins, kinds, fees = [], [], {}, 0
        for _ in range(n_tx):
            big = r.random() < 0.08
            n_in = r.randint(40, 400) if big else (1 if r.random() < 0.55 else r.randint(2, 6))
            pred = (lambda k, v: v.kind == "anyone" and v.value < 10 * COIN and not v.flags & 1) if big else self.mature_ok(h)
            if h < SEGWIT_H and r.random() < 0.95:   # pre-segwit: a witness spend makes the block invalid (unexpected-witness)
                p0 = pred; pred = lambda k, v, p0=p0: p0(k, v) and v.kind in LEGACY
            ins = self.pick(pool, n_in, pred)
            if not ins:
                ins = self.pick(pool, 1, self.mature_ok(h))
            if not ins:
                break
            coins = [pool.pop(k) for k in ins]
            total = sum(x.value for x in coins)
            fee = r.choice([0, 1, 1000, r.randint(0, max(0, total // 50))])
            fee = min(fee, total)
            n_out = r.choice([1, 1, 2, 3, 5])
            outs, left = [], total - fee
            for j in range(n_out):
                v = left if j == n_out - 1 else r.randint(0, left)
                left -= v
                kind = r.choice(SPENDABLE + ["op_return"] * (1 if r.random() < 0.1 else 0) + ["anyone"] * 2)
                outs.append(make_output(kind, v))
            t = CTransaction()
            t.version = r.choice([1, 2, 2, 2])
            t.nLockTime = 0
            t.vin = [CTxIn(COutPoint(a, b), b"", SEQ_FINAL) for a, b in ins]
            t.vout = [o for o, _ in outs]
            sign_tx(t, coins)
            for n, (_, kd) in enumerate(outs):
                kinds[(t.sha256, n)] = kd
                if kd[0] in SPENDABLE and r.random() < 0.5:   # later transactions of this block may spend it
                    pool[(t.sha256, n)] = Coin(t.vout[n].nValue, t.vout[n].scriptPubKey, h, 0, c.mtp(h - 1), kd[0], kd[1])
            txs.append(t); tcoins.append(coins); fees += fee
        return txs, tcoins, kinds, fees

    def coinbase(self, h, fees, delta=0):
        cb = create_coinbase(h, script_pubkey=ANYONE, fees=fees)
        cb.vout[0].nValue += delta
        s = bytes(cb.vin[0].scriptSig)
        cb.vin[0].scriptSig = CScript(s + bytes(CScript([self.tag + struct.pack("<I", h)])))
        cb.rehash()
        return cb

    def block(self, h, txs, fees, cb_delta=0, ntime=None, version=4, commit=True):
        cb = self.coinbase(h, fees, cb_delta)
        b = create_block(self.c.tip, cb, ntime or self.c.prev_time() + 1, version=version, txlist=list(txs))
        if commit:
            add_witness_commitment(b)
        b.solve()
        return b


# Mutations: each takes (g, h, txs, tcoins, fees) before the block is assembled and returns (txs, tcoins, fees,
# block-hook or None). A block-hook runs on the assembled, unsolved block; solve happens after it unless it says not to.
def m_dup_input(g, h, txs, tc, fees):
    if not txs: return None
    i = g.r.randrange(len(txs)); t = txs[i]; t.vin.append(CTxIn(t.vin[0].prevout, b"", SEQ_FINAL)); sign_tx(t, tc[i] + [tc[i][0]]); tc[i] = tc[i] + [tc[i][0]]
    return txs, tc, fees, None


def m_double_spend(g, h, txs, tc, fees):
    if len(txs) < 1: return None
    i = g.r.randrange(len(txs)); x = txs[i].vin[0].prevout; co = tc[i][0]
    t = CTransaction(); t.version = 2; t.vin = [CTxIn(x, b"", SEQ_FINAL)]; t.vout = [CTxOut(max(0, co.value - 7), ANYONE)]; sign_tx(t, [co])
    j = g.r.randint(0, len(txs)); txs.insert(j, t); tc.insert(j, [co])
    return txs, tc, fees + min(7, co.value), None


def m_spend_missing(g, h, txs, tc, fees):
    t = CTransaction(); t.version = 2
    if txs and g.r.random() < 0.5:   # an index past the end of a real transaction
        p = COutPoint(txs[0].sha256, len(txs[0].vout) + g.r.randint(0, 2))
    else:
        p = COutPoint(g.r.getrandbits(256), g.r.randint(0, 3))
    t.vin = [CTxIn(p, b"", SEQ_FINAL)]; t.vout = [CTxOut(0, ANYONE)]; t.rehash()
    txs.append(t); tc.append([Coin(0, ANYONE, 1, 0, 0)])
    return txs, tc, fees, None


def m_spend_spent(g, h, txs, tc, fees):
    if not g.c.spent: return None
    k = g.r.choice(sorted(g.c.spent)); co = g.c.spent[k]
    t = CTransaction(); t.version = 2; t.vin = [CTxIn(COutPoint(*k), b"", SEQ_FINAL)]; t.vout = [CTxOut(co.value, ANYONE)]
    sign_tx(t, [Coin(co.value, co.spk, co.height, co.flags, co.mtp, kind_of(co.spk) if co.kind not in SPENDABLE else co.kind, co.sec)])
    txs.append(t); tc.append([co])
    return txs, tc, fees, None


def m_spend_immature(g, h, txs, tc, fees):
    d = g.r.choice([98, 99, 100, 101])   # coin age: 100 is exactly mature
    ks = [k for k, c in g.c.utxo.items() if c.flags & 1 and c.height == h - d and c.kind == "anyone"]
    if not ks: return None
    co = g.c.utxo[ks[0]]
    t = CTransaction(); t.version = 2; t.vin = [CTxIn(COutPoint(*ks[0]), b"", SEQ_FINAL)]; t.vout = [CTxOut(co.value, ANYONE)]; t.rehash()
    txs.append(t); tc.append([co])
    return txs, tc, fees, None


def m_spend_own_coinbase(g, h, txs, tc, fees):
    def hook(b):
        cb = b.vtx[0]; cb.rehash()
        t = CTransaction(); t.version = 2; t.vin = [CTxIn(COutPoint(cb.sha256, 0), b"", SEQ_FINAL)]; t.vout = [CTxOut(1, ANYONE)]; t.rehash()
        b.vtx.append(t)
    return txs, tc, fees, hook


def m_spend_later(g, h, txs, tc, fees):
    # a chain a -> b with b placed first
    ks = g.pick(g.c.utxo, 1, g.mature_ok(h))
    if not ks: return None
    co = g.c.utxo[ks[0]]
    a = CTransaction(); a.version = 2; a.vin = [CTxIn(COutPoint(*ks[0]), b"", SEQ_FINAL)]; a.vout = [CTxOut(co.value, ANYONE)]; sign_tx(a, [co])
    b = CTransaction(); b.version = 2; b.vin = [CTxIn(COutPoint(a.sha256, 0), b"", SEQ_FINAL)]; b.vout = [CTxOut(co.value, ANYONE)]; b.rehash()
    order = [b, a] if g.r.random() < 0.7 else [a, b]
    txs += order; tc += [[Coin(co.value, ANYONE, h, 0, 0)], [co]] if order[0] is b else [[co], [Coin(co.value, ANYONE, h, 0, 0)]]
    return txs, tc, fees, None


def m_value(g, h, txs, tc, fees):
    if not txs: return None
    i = g.r.randrange(len(txs)); t = txs[i]
    w = g.r.choice(["over1", "over", "max", "max1", "neg", "sum_over", "zero_out"])
    tot = sum(c.value for c in tc[i])
    if not t.vout:   # an earlier mutation removed them
        t.vout = [CTxOut(0, ANYONE)]
    if w == "over1": t.vout[0].nValue = tot - sum(o.nValue for o in t.vout[1:]) + 1
    elif w == "over": t.vout[0].nValue += g.r.randint(1, 10 ** 9)
    elif w == "max": t.vout[0].nValue = MAX_MONEY
    elif w == "max1": t.vout[0].nValue = MAX_MONEY + 1
    elif w == "neg": t.vout[0].nValue = -g.r.choice([1, COIN])
    elif w == "sum_over": t.vout = [CTxOut(MAX_MONEY // 2 + 1, ANYONE), CTxOut(MAX_MONEY // 2 + 1, ANYONE)]
    elif w == "zero_out": t.vout = []
    sign_tx(t, tc[i])
    g.muts[-1] += ":" + w
    return txs, tc, fees, None


def m_coinbase_value(g, h, txs, tc, fees):
    g.cb_delta = g.r.choice([1, -1, 1000, -subsidy(h)])
    g.muts[-1] += f":{g.cb_delta}"
    return txs, tc, fees, None


def m_locktime(g, h, txs, tc, fees):
    if not txs: return None
    i = g.r.randrange(len(txs)); t = txs[i]
    mtp = g.c.mtp(h - 1)
    t.nLockTime = g.r.choice([h - 1, h, h + 1, mtp - 1, mtp, mtp + 1, 499_999_999, 500_000_000])
    j = g.r.randrange(len(t.vin)); t.vin[j].nSequence = g.r.choice([0, 0xfffffffe, SEQ_FINAL])
    sign_tx(t, tc[i]); g.muts[-1] += f":lt={t.nLockTime},seq={t.vin[j].nSequence:x}"
    return txs, tc, fees, None


def m_bip68(g, h, txs, tc, fees):
    if not txs: return None
    i = g.r.randrange(len(txs)); t = txs[i]; j = g.r.randrange(len(t.vin)); co = tc[i][j]
    t.version = g.r.choice([1, 2, 2, 2, 0xffffffff, 0x80000000])
    if g.r.random() < 0.5:
        age = h - co.height
        t.vin[j].nSequence = max(0, age + g.r.choice([-1, 0, 1]))
    else:
        e = g.c.mtp(h - 1) - co.mtp
        t.vin[j].nSequence = (1 << 22) | max(0, (e >> 9) + g.r.choice([-1, 0, 1]))
    if g.r.random() < 0.1:
        t.vin[j].nSequence |= 1 << 31
    sign_tx(t, tc[i]); g.muts[-1] += f":v={t.version},seq={t.vin[j].nSequence:x}"
    return txs, tc, fees, None


def m_scripts(g, h, txs, tc, fees):
    """cltv / csv coins with their conditions just met or not."""
    ks = [k for k, c in g.c.utxo.items() if c.kind.startswith(("cltv:", "csv:"))]
    if not ks: return None
    k = g.r.choice(ks); co = g.c.utxo[k]; n = int(co.kind.split(":")[1])
    t = CTransaction(); t.version = 2; t.vin = [CTxIn(COutPoint(*k), b"", SEQ_FINAL)]; t.vout = [CTxOut(co.value, ANYONE)]
    if co.kind.startswith("cltv:"):
        t.nLockTime = n + g.r.choice([-1, 0, 1]); t.vin[0].nSequence = g.r.choice([0xfffffffe, 0, SEQ_FINAL])
    else:
        t.vin[0].nSequence = n + g.r.choice([-1, 0, 1]); t.version = g.r.choice([1, 2, 2])
    t.rehash(); txs.append(t); tc.append([co]); g.muts[-1] += f":{co.kind}:lt={t.nLockTime},seq={t.vin[0].nSequence:x},v={t.version}"
    return txs, tc, fees, None


def m_sig(g, h, txs, tc, fees):
    """A signature or witness made wrong after signing."""
    cand = [(i, j) for i, t in enumerate(txs) for j, c in enumerate(tc[i]) if c.kind in ("p2pkh", "p2wpkh", "p2tr")]
    if not cand: return None
    i, j = g.r.choice(cand); t = txs[i]; k = tc[i][j].kind; w = g.r.choice(["flip", "drop", "trunc", "extra"])
    if k == "p2pkh":
        s = bytearray(t.vin[j].scriptSig)
        if w == "flip": s[g.r.randrange(len(s))] ^= 1 << g.r.randrange(8)
        elif w == "drop": s = bytearray()
        elif w == "trunc": s = s[:-1]
        else: s += bytes([OP_TRUE])
        t.vin[j].scriptSig = bytes(s)
    else:
        st = t.wit.vtxinwit[j].scriptWitness.stack if j < len(t.wit.vtxinwit) else []
        if not st:   # an earlier mutation already emptied it
            return None
        if w == "flip":
            e = bytearray(st[0]); e[g.r.randrange(len(e))] ^= 1 << g.r.randrange(8); st[0] = bytes(e)
        elif w == "drop": st.clear()
        elif w == "trunc": st[0] = st[0][:-1]
        else: st.append(b"\x01")
    t.rehash(); g.muts[-1] += f":{k}:{w}"
    return txs, tc, fees, None


def m_tapms(g, h, txs, tc, fees):
    """A taproot script-path or 2-of-3 multisig spend (bare or P2WSH), signed, then valid or broken one way."""
    ks = [k for k, c in g.c.utxo.items() if c.kind in ("tap_script", "multisig", "p2wsh_multi")]
    if not ks: return None
    k = g.r.choice(ks); co = g.c.utxo[k]
    t = CTransaction(); t.version = 2; t.vin = [CTxIn(COutPoint(*k), b"", SEQ_FINAL)]; t.vout = [CTxOut(co.value - 100, ANYONE)]
    sign_tx(t, [co])
    w = g.r.choice(["valid", "valid", "sig_flip", "parity", "leaf", "cb_short", "order", "dummy", "one_sig", "extra"])
    if co.kind == "tap_script":
        st = t.wit.vtxinwit[0].scriptWitness.stack
        if w == "sig_flip": e = bytearray(st[0]); e[g.r.randrange(64)] ^= 1; st[0] = bytes(e)
        elif w == "parity": st[2] = bytes([st[2][0] ^ 1]) + st[2][1:]
        elif w == "leaf": st[1] = bytes(st[1][:-1]) + bytes([0xad])   # OP_CHECKSIGVERIFY: the tree no longer commits to it
        elif w == "cb_short": st[2] = st[2][:-1]
        elif w == "extra": st.insert(0, b"\x01")
        else: w = "valid" if w not in ("valid",) else w
    else:
        bare = co.kind == "multisig"
        items = list(CScript(t.vin[0].scriptSig)) if bare else list(t.wit.vtxinwit[0].scriptWitness.stack)
        sigs = items[1:3]
        if w == "sig_flip": e = bytearray(sigs[0]); e[g.r.randrange(8, len(e) - 1)] ^= 1; sigs[0] = bytes(e)
        elif w == "order": sigs = sigs[::-1]
        elif w == "one_sig": sigs = sigs[:1]
        elif w == "dummy": items[0] = b"\x01" if not bare else 1
        elif w == "extra": sigs = sigs + [sigs[0]]
        else: w = "valid"
        items = [items[0]] + sigs + items[3:]
        if bare:
            t.vin[0].scriptSig = CScript([OP_0 if x == 0 or x == b"" else (OP_1 if x == 1 else x) for x in items])
        else:
            t.wit.vtxinwit[0].scriptWitness.stack = [x if isinstance(x, bytes) else b"" for x in items]
    t.rehash(); txs.append(t); tc.append([co]); g.muts[-1] += f":{co.kind}:{w}"
    return txs, tc, fees + 100, None


def lax_der(sig, w):
    """A valid DER ECDSA signature (+ hashtype) re-encoded so BIP66's strict DER refuses it and the lax parser
    (ecdsa_signature_parse_der_lax, Core before BIP66) still reads the same r, s."""
    d, ht = sig[:-1], sig[-1:]
    lr = d[3]; r = d[4:4 + lr]; ls = d[5 + lr]; s_ = d[6 + lr:6 + lr + ls]
    if w == "pad_r": r = b"\0" + r
    elif w == "pad_s": s_ = b"\0" + s_
    body = bytes([2, len(r)]) + r + bytes([2, len(s_)]) + s_
    if w == "long_len": return bytes([0x30, 0x81, len(body)]) + body + ht
    if w == "trailing": return bytes([0x30, len(body)]) + body + b"\0" + ht   # garbage after the sequence
    return bytes([0x30, len(body)]) + body + ht


def m_laxder(g, h, txs, tc, fees):
    """pre-BIP66: a legacy signature in non-strict DER (valid before DERSIG, invalid from it)."""
    cand = [(i, j) for i, t in enumerate(txs) for j, c in enumerate(tc[i]) if c.kind in ("p2pkh", "multisig")]
    if not cand: return None
    i, j = g.r.choice(cand); t = txs[i]; k = tc[i][j].kind; w = g.r.choice(["pad_r", "pad_s", "long_len", "trailing"])
    try:
        items = list(CScript(t.vin[j].scriptSig))
    except Exception:  # noqa: BLE001 -- an earlier m_sig left a scriptSig that does not parse
        return None
    at = 0 if k == "p2pkh" else g.r.choice([1, 2])
    if at >= len(items) or not isinstance(items[at], bytes) or len(items[at]) < 9 or items[at][0] != 0x30: return None
    items[at] = lax_der(items[at], w)
    t.vin[j].scriptSig = CScript([OP_0 if x == 0 or x == b"" else x for x in items])
    t.rehash(); g.muts[-1] += f":{k}:{w}"
    return txs, tc, fees, None


def m_64byte(g, h, txs, tc, fees):
    ks = g.pick(g.c.utxo, 1, lambda k, c: c.kind == "anyone" and not (c.flags & 1 and c.height + 100 > h) and not c.flags & 2)
    if not ks: return None
    co = g.c.utxo[ks[0]]
    t = CTransaction(); t.version = 2; t.vin = [CTxIn(COutPoint(*ks[0]), b"", SEQ_FINAL)]; t.vout = [CTxOut(co.value, b"\x51\x51\x51\x51")]; t.rehash()
    assert len(t.serialize()) == 64
    txs.append(t); tc.append([co])
    return txs, tc, fees, None


def m_split(g, h, txs, tc, fees):
    """Many inputs, and chunks cut by input count, so the chunker splits transactions across chunks."""
    ks = g.pick(g.c.utxo, g.r.randint(20, 300), lambda k, c: c.kind == "anyone" and c.value < 10 * COIN and not c.flags & 1)
    if not ks: return None
    co = [g.c.utxo[k] for k in ks]
    t = CTransaction(); t.version = 2; t.vin = [CTxIn(COutPoint(*k), b"", SEQ_FINAL) for k in ks]; t.vout = [CTxOut(sum(c.value for c in co), ANYONE)]
    if g.r.random() < 0.3:   # one input's relative lock just unmet, somewhere in the transaction
        j = g.r.randrange(len(ks)); t.vin[j].nSequence = h - co[j].height + 1
    t.rehash(); txs.append(t); tc.append(co)
    g.env["HAZYNC_CHUNKS"] = str(g.r.randint(2, 5)); g.env["HAZYNC_CHUNK_PACK"] = "count"
    g.muts[-1] += f":{len(ks)}in,chunks={g.env['HAZYNC_CHUNKS']}"
    return txs, tc, fees, None


def m_bip30(g, h, txs, tc, fees):
    w = g.r.choice(["t1", "t2", "child"])
    if w == "child":
        k = (g.c.stage["c1"].sha256, 0); co = g.c.utxo.get(k)
        if not co: return None
        t = CTransaction(); t.version = 1; t.vin = [CTxIn(COutPoint(*k), b"", SEQ_FINAL)]; t.vout = [CTxOut(co.value, ANYONE)]; t.rehash()
        txs.append(t); tc.append([co])
    else:
        t = copy.deepcopy(g.c.stage[w]); t.rehash(); txs.append(t); tc.append([Coin(0, ANYONE, 1, 0, 0)])
    g.muts[-1] += ":" + w
    return txs, tc, fees, None


def m_sigops(g, h, txs, tc, fees):
    """Sigop cost near 80,000: heavy P2SH / P2WSH spends, then the coinbase padded with OP_CHECKSIGs."""
    for kind in ("heavy_p2sh", "heavy_p2wsh"):
        ks = [k for k, c in g.c.utxo.items() if c.kind == kind]
        n = g.r.randint(0, min(len(ks), 6 if kind == "heavy_p2sh" else 22))
        if n:
            co = [g.c.utxo[k] for k in ks[:n]]
            t = CTransaction(); t.version = 2; t.vin = [CTxIn(COutPoint(*k), b"", SEQ_FINAL) for k in ks[:n]]; t.vout = [CTxOut(sum(c.value for c in co), ANYONE)]
            sign_tx(t, co); txs.append(t); tc.append(co)
    d = g.r.randint(-6, 6)
    def hook(b):
        cost = sigop_cost(b, g)
        k = (80_000 + d - cost) // 4
        if k > 0:
            b.vtx[0].vout.insert(0 if g.r.random() < 0.5 else len(b.vtx[0].vout), CTxOut(0, CScript([OP_CHECKSIG] * k)))
            b.vtx[0].rehash()
        g.muts[g.cur] += f":target={80_000 + d},cost_after={sigop_cost(b, g)}"
    return txs, tc, fees, hook


def m_weight(g, h, txs, tc, fees):
    d = g.r.choice([-8, -4, -1, 0, 1, 4, 8, 400])
    def hook(b):
        pad = CTxOut(0, b"")
        b.vtx[0].vout.append(pad)
        for _ in range(4):
            w = b.get_weight()
            pad.scriptPubKey = bytes([OP_RETURN]) + b"\0" * max(0, len(pad.scriptPubKey) - 1 + (4_000_000 + d - w) // 4)
            b.vtx[0].rehash()
        g.muts[g.cur] += f":target={4_000_000 + d},weight={b.get_weight()}"
    return txs, tc, fees, hook


def m_merkle(g, h, txs, tc, fees):
    w = g.r.choice(["dup_last", "dup_last2", "bad_root"])
    def hook(b):
        if w == "dup_last" and len(b.vtx) > 1: b.vtx.append(b.vtx[-1])
        elif w == "dup_last2" and len(b.vtx) > 3 and len(b.vtx) % 2 == 0: b.vtx += b.vtx[-2:]
        g.bad_root = (w == "bad_root")
    g.muts[-1] += ":" + w
    return txs, tc, fees, hook


def m_commitment(g, h, txs, tc, fees):
    w = g.r.choice(["remove", "corrupt", "nonce_size", "twice", "no_nonce", "nonce_value"])
    def hook(b):
        cb = b.vtx[0]
        if w == "remove":
            cb.vout = [o for o in cb.vout if not bytes(o.scriptPubKey).startswith(b"\x6a\x24\xaa\x21\xa9\xed")]; cb.wit.vtxinwit = []
        elif w == "corrupt" and cb.vout and bytes(cb.vout[-1].scriptPubKey):
            o = cb.vout[-1]; s = bytearray(o.scriptPubKey); s[-1] ^= 1; o.scriptPubKey = bytes(s)
        elif w == "nonce_size" and cb.wit.vtxinwit:
            cb.wit.vtxinwit[0].scriptWitness.stack = [b"\0" * g.r.choice([31, 33])]
        elif w == "twice" and cb.vout:
            cb.vout.append(cb.vout[-1] if g.r.random() < 0.5 else CTxOut(0, get_witness_script(g.r.getrandbits(256), 0)))
        elif w == "no_nonce":
            cb.wit.vtxinwit = []
        elif w == "nonce_value" and cb.wit.vtxinwit:
            cb.wit.vtxinwit[0].scriptWitness.stack = [b"\x01" * 32]
        cb.rehash()
    g.muts[-1] += ":" + w; g.recommit = False
    return txs, tc, fees, hook


def m_coinbase_shape(g, h, txs, tc, fees):
    w = g.r.choice(["missing", "multiple", "len1", "len101", "wrong_height", "height_minus", "no_outputs"])
    def hook(b):
        cb = b.vtx[0]
        if not cb.vin:   # an earlier mutation removed the coinbase
            return
        if w == "missing": b.vtx = b.vtx[1:] or [CTransaction()]
        elif w == "multiple":
            x = create_coinbase(h, script_pubkey=ANYONE); x.vin[0].scriptSig = CScript([b"xx", g.tag]); x.rehash(); b.vtx.insert(g.r.randint(1, len(b.vtx)), x)
        elif w == "len1": cb.vin[0].scriptSig = b"\x51"
        elif w == "len101": cb.vin[0].scriptSig = bytes(cb.vin[0].scriptSig) + b"\0" * (101 - len(cb.vin[0].scriptSig))
        elif w == "wrong_height": cb.vin[0].scriptSig = CScript([h + 1, g.tag])
        elif w == "height_minus": cb.vin[0].scriptSig = CScript([h - 1, g.tag])
        elif w == "no_outputs": cb.vout = []
        cb.rehash()
    g.muts[-1] += ":" + w
    return txs, tc, fees, hook


def m_header(g, h, txs, tc, fees):
    w = g.r.choice(["v1", "v2", "v3", "v4", "vbits", "t_mtp", "t_mtp1", "t_mtp_m1", "bits", "high_hash", "prev"])
    mtp = g.c.mtp(h - 1)
    def hook(b):
        if w[0] == "v": b.nVersion = {"v1": 1, "v2": 2, "v3": 3, "v4": 4, "vbits": 0x20000000 | g.r.getrandbits(29)}[w]
        elif w == "t_mtp": b.nTime = mtp
        elif w == "t_mtp1": b.nTime = mtp + 1
        elif w == "t_mtp_m1": b.nTime = mtp - 1
        elif w == "bits": b.nBits = g.r.choice([0x207ffffe, 0x1d00ffff, 0x217fffff])
        elif w == "high_hash": g.no_solve = True
        elif w == "prev": b.hashPrevBlock ^= 1 << g.r.randrange(256)
    g.muts[-1] += ":" + w
    return txs, tc, fees, hook


def m_shuffle(g, h, txs, tc, fees):
    z = list(zip(txs, tc)); g.r.shuffle(z)
    return [a for a, _ in z], [b for _, b in z], fees, None


def m_duplicate_tx(g, h, txs, tc, fees):
    if not txs: return None
    i = g.r.randrange(len(txs)); j = g.r.randint(0, len(txs))
    txs.insert(j, txs[i]); tc.insert(j, tc[i])
    return txs, tc, fees, None


def m_empty(g, h, txs, tc, fees):
    return [], [], 0, None


MUTATORS = [m_tapms, m_dup_input, m_double_spend, m_spend_missing, m_spend_spent, m_spend_immature, m_spend_own_coinbase, m_spend_later,
            m_value, m_coinbase_value, m_locktime, m_bip68, m_scripts, m_sig, m_64byte, m_split, m_bip30, m_sigops, m_weight,
            m_merkle, m_commitment, m_coinbase_shape, m_header, m_shuffle, m_duplicate_tx, m_empty, m_laxder]
if os.environ.get("FUZZ_ONLY"):   # self-tests: only these mutators (comma-separated names without m_)
    MUTATORS = [m for m in MUTATORS if m.__name__[2:] in os.environ["FUZZ_ONLY"].split(",")]
    assert MUTATORS, "FUZZ_ONLY names no mutator"
LIE_FIELDS = ["value", "coin_height", "coin_is_coinbase", "coin_mtp", "spk"]


def sigop_cost(b, g):
    """Core's GetTransactionSigOpCost over the block, from the model's coins (P2SH and witness counted accurately)."""
    from test_framework.script import CScript as S
    coins = {**{k: v for k, v in g.c.utxo.items()}}
    made = {}
    for t in b.vtx:
        t.rehash()
        for n, o in enumerate(t.vout):
            made[(t.sha256, n)] = o
    cost = 0
    for ti, t in enumerate(b.vtx):
        def cnt(x, acc=False):   # a script that does not parse (a mangled scriptSig): 0 here, this only aims the padding
            try:
                return S(x).GetSigOpCount(acc)
            except Exception:  # noqa: BLE001
                return 0
        leg = sum(cnt(o.scriptPubKey) for o in t.vout) + sum(cnt(x.scriptSig) for x in t.vin)
        cost += 4 * leg
        if ti == 0:
            continue
        for i, x in enumerate(t.vin):
            k = (x.prevout.hash, x.prevout.n)
            spk = coins[k].spk if k in coins else (bytes(made[k].scriptPubKey) if k in made else b"")
            if len(spk) == 23 and spk[0] == OP_HASH160 and spk[-1] == OP_EQUAL:
                try:
                    items = list(S(x.scriptSig))
                except Exception:  # noqa: BLE001
                    items = []
                if items and isinstance(items[-1], bytes):
                    cost += 4 * cnt(items[-1], True)
                    spk = items[-1]
            if len(spk) == 22 and spk[0] == 0 and spk[1] == 20:
                cost += 1
            elif len(spk) == 34 and spk[0] == 0 and spk[1] == 32:
                st = t.wit.vtxinwit[i].scriptWitness.stack if i < len(t.wit.vtxinwit) else []
                if st:
                    cost += cnt(st[-1], True)
    return cost


def gen_case(base, rng, tag):
    g = Gen(base, rng, tag)
    nblk = rng.choice([1] * 8 + [2, 2, 3])
    blocks, kinds_all = [], []
    lie = None
    for bi in range(nblk):
        h = g.c.height + 1
        last = bi == nblk - 1
        txs, tc, kinds, fees = g.body(h, rng.choice([0, 1, 1, 2, 3, 5, 8]))
        g.cb_delta, g.bad_root, g.no_solve, g.recommit = 0, False, False, True
        hooks = []
        nm = (rng.choice([0, 1, 1, 1, 2, 2, 3]) if last else (1 if rng.random() < 0.15 else 0))
        for _ in range(nm):
            m = rng.choice(MUTATORS)
            g.muts.append(f"b{bi}:{m.__name__[2:]}")
            r = m(g, h, txs, tc, fees)
            if r is None:
                g.muts[-1] += ":n/a"
                continue
            txs, tc, fees, hook = r
            if hook:
                hooks.append((hook, len(g.muts) - 1))
        cb = g.coinbase(h, max(0, fees), g.cb_delta)
        b = create_block(g.c.tip, cb, g.c.prev_time() + 1, version=4, txlist=list(txs))
        pre = h < SEGWIT_H and rng.choice(["none"] * 6 + ["full"] * 2 + ["output_only"] * 2)
        if pre:
            g.muts.append(f"b{bi}:presegwit:{pre}")
        if not pre or pre != "none":
            add_witness_commitment(b)
            if pre == "output_only":
                b.vtx[0].wit.vtxinwit = []; b.vtx[0].rehash()
        for hk, g.cur in hooks:
            hk(b)
        b.hashMerkleRoot = b.calc_merkle_root() ^ (1 if g.bad_root else 0)
        b.rehash()
        if not g.no_solve:   # ground against regtest's target whatever nBits says (a bits mutation must not hang here)
            while int.from_bytes(hash256(b.serialize()[:80])[::-1], "big") > (0x7fffff << (8 * 29)):
                b.nNonce += 1
            b.rehash()
        else:
            while int.from_bytes(hash256(b.serialize()[:80])[::-1], "big") <= (0x7fffff << (8 * 29)):
                b.nNonce += 1
            b.rehash()
        if last and rng.random() < 0.08 and len(b.vtx) > 1:
            ti = rng.randrange(1, len(b.vtx)); ii = rng.randrange(len(b.vtx[ti].vin)) if b.vtx[ti].vin else 0
            f = rng.choice(LIE_FIELDS)
            v = {"value": rng.choice([1, -1, COIN]), "coin_height": rng.choice([1, -1, 100]), "coin_is_coinbase": None,
                 "coin_mtp": rng.choice([1, -1, 600]), "spk": None}[f]
            lie = (ti, ii, f, v)
            g.muts.append(f"b{bi}:lie:{f}")
        blocks.append((b, g.c.height + 1, kinds, lie if last else None))
        if not last:
            g.c.accept(b, kinds)   # the model follows the block as built (Core decides it; the case stops at a rejection)
    return blocks, g


# ---- the guest -----------------------------------------------------------------------------------------------------
def apply_lie(d, lie):
    ti, ii, f, v = lie
    p = d["txs"][ti - 1]["prevouts"][ii]
    if f == "value": p["value"] = max(0, p["value"] + v)
    elif f == "coin_height": p["coin_height"] = max(0, p["coin_height"] + v)
    elif f == "coin_is_coinbase": p["coin_is_coinbase"] ^= 1
    elif f == "coin_mtp": p["coin_mtp"] = max(0, p["coin_mtp"] + v)
    elif f == "spk": p["spk"] = "51" if p["spk"] != "51" else "52"


def run_guest(root, name, jsons, env_extra):
    d = f"{root}/cases/{name}/blocks"
    shutil.rmtree(d, ignore_errors=True); os.makedirs(d)
    for h in range(1, BASE + 1):
        os.symlink(f"{root}/base/block_{h}.json", f"{d}/block_{h}.json")
    for h, j in jsons:
        json.dump(j, open(f"{d}/block_{h}.json", "w"))
    o = f"{root}/cases/{name}/out"
    shutil.rmtree(o, ignore_errors=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("HAZYNC_")}
    env.update(HAZYNC_ENGINE=os.path.join(os.path.dirname(os.path.abspath(__file__)), "native_engine.py"),
               HAZYNC_ENGINE_KEYS=A.keys, HAZYNC_ENGINE_DEV="1", HAZYNC_ENGINE_PER_GPU="1", HAZYNC_RIG="1",
               HAZYNC_PROFILE_LAYOUT="cost", HAZYNC_CHUNKS="1")
    env.update(env_extra)
    lo, hi = jsons[0][0], jsons[-1][0]
    t0 = time.time()
    try:
        r = subprocess.run([A.host, "libzync-prove-range", str(lo), str(hi), d, f"{root}/base/anchor.json", o],
                           env=env, capture_output=True, text=True, errors="replace", timeout=1800)
        t, rc = r.stdout + r.stderr, r.returncode
    except subprocess.TimeoutExpired as e:
        t, rc = (e.stdout or "") + "\nFUZZ: host timed out\n", -9
    open(f"{root}/cases/{name}/host.log", "w").write(t)
    res = []
    for h, _ in jsons:
        st = f"{o}/state_{h}.json"
        res.append(json.load(open(st)) if os.path.exists(st) else None)
    return rc, t, res, time.time() - t0


TRIE = re.compile(r"^trie: (R|I) ([0-9a-f]{128}) (\S+)(?: (\S+) (\d+))?$")


def guest_coins(root, name, h):
    """The coin list the guest computed for block h (its aggregate collect run's log): R = earlier coins it spends,
    I = coins it creates (key -> (spent in this block, value))."""
    logs = []
    for dp, _, fs in os.walk(f"{root}/cases/{name}/out"):
        logs += [os.path.join(dp, f) for f in fs if re.search(rf"_b{h}_agg_collect\.log$", f)]
    if not logs:
        return None
    R, I = set(), {}
    for l in open(sorted(logs)[-1]):
        m = TRIE.match(l.strip())
        if m:
            if m.group(1) == "R": R.add(m.group(2))
            else: I[m.group(2)] = (int(m.group(3)), int(m.group(5)))
    return R, I


def ckey(spk, txid_int, n):
    t = bytearray(ser_uint256(txid_int))
    for i, v in enumerate(struct.pack("<I", n)):
        t[i] ^= v
    return (hashlib.sha256(bytes(spk)).digest() + bytes(t)).hex()


def core_coins(core, c, b, h):
    """What Core's UTXO set says about block b just after accepting it: R = the earlier coins it spent (each checked
    gone), I = the coins it created that Core keeps (each checked present with its value, or spent within the block).
    The model's expectation is checked against Core, so a mismatch is reported as MODEL, not blamed on the guest."""
    made, spent_in = {}, set()
    for t in b.vtx:
        t.rehash()
    for t in b.vtx[1:]:
        for x in t.vin:
            spent_in.add((x.prevout.hash, x.prevout.n))
    R, I, bad = set(), {}, []
    for ti, t in enumerate(b.vtx):
        for n, o in enumerate(t.vout):
            if unspendable(o.scriptPubKey):
                continue
            k = (t.sha256, n)
            sp = k in spent_in
            got = core.coin(rev_hex(t.sha256), n)
            if (got is None) != sp or (got and round(got["value"] * COIN) != o.nValue):
                bad.append(f"created {rev_hex(t.sha256)}:{n} core={got and got['value']} model_spent={sp}")
            I[ckey(o.scriptPubKey, t.sha256, n)] = (int(sp), o.nValue)
            made[k] = o
    for t in b.vtx[1:]:
        for x in t.vin:
            k = (x.prevout.hash, x.prevout.n)
            if k in made:
                continue
            co = c.utxo.get(k)
            if co is None:
                bad.append(f"spent coin {rev_hex(k[0])}:{k[1]} not in the model")
                continue
            if core.coin(rev_hex(k[0]), k[1]) is not None:
                bad.append(f"spent {rev_hex(k[0])}:{k[1]} still in Core's set")
            R.add(ckey(co.spk, k[0], k[1]))
    return R, I, bad


# ---- one case ------------------------------------------------------------------------------------------------------
def classify_guest(t):
    m = re.findall(r"core-reject: \S+", t)
    w = " ".join(t[t.find("block INVALID"):][:200].split()) if "block INVALID" in t else ""
    rej = [l for l in t.splitlines() if "REJECT" in l or "panicked at src/" in l or "trie update:" in l]
    in_guest = ("engine: execute of" in t) or ("block INVALID" in t) or bool(m) or ("Guest panicked" in t)
    why = (m[0] + " | " if m else "") + (w or (rej[-1][:200] if rej else ""))
    if not why:
        p = [l for l in t.splitlines() if "panicked" in l or "rror" in l]
        why = p[-1][:240] if p else t.strip().splitlines()[-1][:240] if t.strip() else ""
    return in_guest, why


def run_case(root, core, base, tipj, idx, rng, stats):
    tag = struct.pack("<I", idx) + bytes([A.worker])
    name = f"w{A.worker}_{idx:06d}"
    blocks, g = gen_case(base, rng, tag)
    c = copy.deepcopy(base)
    verdicts, jsons, coins = [], [], []
    first_hash = None
    for b, h, kinds, lie in blocks:
        j = to_json(c, b, h)
        if lie:
            apply_lie(j, lie)
        jsons.append((h, j))
        v = core.submit(b)
        verdicts.append(v)
        if v == "proposal-accepted":   # valid, judged unconnected: accept, no coin comparison, the case ends here
            coins.append("unconnected")
            break
        if v != "accept":
            coins.append(None)
            break
        first_hash = first_hash or bhash(b)
        R, I, bad = core_coins(core, c, b, h)
        info = json.loads(core.cli("gettxoutsetinfo", "none"))
        coins.append((R, I, bad, round(float(info["total_amount"]) * COIN), info["txouts"]))
        c.accept(b, kinds)
    if first_hash:
        core.cli("invalidateblock", first_hash)
        assert core.cli("getbestblockhash") == tipj, "Core did not return to the base tip"
    rc, text, states, secs = run_guest(root, name, jsons, g.env)
    in_guest, why = classify_guest(text)
    findings = []
    lied = any(x[3] for x in blocks[:len(verdicts)])
    for i, ((h, _), v) in enumerate(zip(jsons, verdicts)):
        g_ok = states[i] is not None
        c_ok = v in ("accept", "proposal-accepted")
        if os.environ.get("FUZZ_CONTROL") == "verdict" and i == 0:   # comparator control: Core's first verdict inverted
            c_ok = not c_ok
        if c_ok and not g_ok:
            if lied and i == len(verdicts) - 1:
                stats["lie_refused"] += 1
            elif not in_guest:
                findings.append(("HOST-REFUSED", h, f"core accepts; the host refused before the guest: {why}"))
            else:
                findings.append(("CORE-ACCEPT-GUEST-REJECT", h, why))
            break
        if not c_ok and g_ok:
            findings.append(("CORE-REJECT-GUEST-ACCEPT", h, f"core={v}"))
            break
        if not c_ok and not g_ok:
            if not in_guest:
                stats["host_refused_both_reject"] += 1
            break
        # both accept: the coins
        if coins[i] == "unconnected":
            break
        R, I, bad, total, txouts = coins[i]
        if os.environ.get("FUZZ_CONTROL") == "coins" and I:   # comparator control: Core's list loses one coin
            I = dict(list(I.items())[1:])
        gc = guest_coins(root, name, h)
        if states[i].get("utxo_value") != total:
            findings.append(("VALUE-DIFFERS", h, f"guest utxo_value {states[i].get('utxo_value')} core total_amount {total} (txouts {txouts})"))
        if bad:
            findings.append(("MODEL", h, "; ".join(bad[:3])))
        if gc is None:
            findings.append(("NO-GUEST-COINS", h, "no aggregate collect log"))
        elif (gc[0], gc[1]) != (R, I):
            dR = (sorted(R - gc[0])[:2], sorted(gc[0] - R)[:2])
            dI = sorted(set(I.items()) ^ set(gc[1].items()))[:4]
            findings.append(("COINS-DIFFER", h, f"spent core-only/guest-only {dR}; created sym-diff {dI}"))
    stats["cases"] += 1; stats["blocks"] += len(verdicts)
    for v in verdicts:
        stats["core_accept" if v in ("accept", "proposal-accepted") else "core_reject"] += 1
        if "proposal" in v:
            stats["judged_by_proposal"] = stats.get("judged_by_proposal", 0) + 1
    stats["secs_guest"] += secs
    rec = {"name": name, "seed": A.seed, "worker": A.worker, "muts": g.muts, "env": g.env, "core": verdicts,
           "guest_rc": rc, "guest_accepted": [s is not None for s in states], "why": why, "in_guest": in_guest,
           "findings": findings, "secs": round(secs, 1),
           "blocks_hex": [b.serialize().hex() for b, *_ in blocks[:len(verdicts)]]}
    with open(f"{root}/cases.jsonl", "a") as f:
        f.write(json.dumps({k: v for k, v in rec.items() if k != "blocks_hex"}) + "\n")
    cd = f"{root}/cases/{name}"
    if findings or A.keep_all:
        json.dump(rec, open(f"{cd}/case.json", "w"), indent=1)
        with open(f"{root}/findings.jsonl", "a") as f:
            for fi in findings:
                f.write(json.dumps({"case": name, "kind": fi[0], "height": fi[1], "detail": fi[2], "muts": g.muts}) + "\n")
                stats["finding_" + fi[0]] = stats.get("finding_" + fi[0], 0) + 1
    else:
        shutil.rmtree(cd, ignore_errors=True)
    return rec


# ---- the base chain ------------------------------------------------------------------------------------------------
def build_base(root, core):
    """rig.py's staged chain (a BIP30 repeat at 130/131, T2's outputs spent, a spent coinbase coin) plus pools: many
    small anyone-can-spend coins (for many-input transactions) and coins of every spend kind, with keys."""
    os.makedirs(f"{root}/base", exist_ok=True)
    c = Chain(int(core.cli("getbestblockhash"), 16))
    hexes = []

    def mk(h, txs=(), coinbase=None, fees=0):
        cb = coinbase or create_coinbase(h, script_pubkey=ANYONE, fees=fees)
        b = create_block(c.tip, cb, c.prev_time() + 1, version=4, txlist=list(txs))
        if h >= SEGWIT_H:
            add_witness_commitment(b)
        b.solve(); return b

    def mature(k=1):
        r = [o for o, u in sorted(c.utxo.items(), key=lambda kv: kv[1].height) if u.height + 100 <= c.height + 1 and u.kind == "anyone" and not u.flags & 2]
        return r[:k]

    for _ in range(BASE):
        h = c.height + 1; kinds = {}
        if h in (20, 21):
            cb = create_coinbase(h, script_pubkey=ANYONE); cb.vin[0].scriptSig = CScript([h + 110, b"stage"]); cb.rehash()
            b = mk(h, coinbase=cb); c.stage["c1" if h == 20 else "c2"] = b.vtx[0]
        elif h in (121, 122):
            k = "c1" if h == 121 else "c2"; o = (c.stage[k].sha256, 0)
            t = CTransaction(); t.version = 2; t.vin = [CTxIn(COutPoint(*o), b"", SEQ_FINAL)]; t.vout = [CTxOut(c.utxo[o].value, ANYONE)]; t.rehash()
            c.stage["t1" if h == 121 else "t2"] = t; b = mk(h, [t])
        elif h in (130, 131):
            cb = c.stage["c1" if h == 130 else "c2"]; b = create_block(c.tip, cb, c.prev_time() + 1, version=4); b.solve()
        elif h == 200:
            o = (c.stage["t2"].sha256, 0)
            t = CTransaction(); t.version = 2; t.vin = [CTxIn(COutPoint(*o), b"", SEQ_FINAL)]; t.vout = [CTxOut(c.utxo[o].value, ANYONE)]; t.rehash(); b = mk(h, [t])
        elif h == 201:
            o = mature()[0]; c.stage["spent_cb"] = o
            t = CTransaction(); t.version = 2; t.vin = [CTxIn(COutPoint(*o), b"", SEQ_FINAL)]; t.vout = [CTxOut(c.utxo[o].value, ANYONE)]; t.rehash(); b = mk(h, [t])
        elif h in (202, 203):   # 2 x 600 small anyone-can-spend coins
            xs = mature(2); v = sum(c.utxo[o].value for o in xs)
            t = CTransaction(); t.version = 2; t.vin = [CTxIn(COutPoint(*o), b"", SEQ_FINAL) for o in xs]; t.vout = [CTxOut(v // 600, ANYONE)] * 600; t.rehash(); b = mk(h, [t])
        elif 204 <= h <= 209:   # coins of every kind
            txs = []
            plan = (["tap_script", "multisig", "p2wsh_multi"] * 4 + ["p2pkh", "p2wpkh", "p2tr"] * 8 + ["p2sh_true", "p2wsh_true"] * 4 + [f"cltv:{random.randint(200, 240)}" for _ in range(6)]
                    + [f"csv:{random.randint(1, 40)}" for _ in range(6)] + ["heavy_p2sh"] * 3 + ["heavy_p2wsh"] * 11)
            for o in mature(4):
                v = c.utxo[o].value // len(plan)
                outs = [make_output(k, v) for k in plan]
                t = CTransaction(); t.version = 2; t.vin = [CTxIn(COutPoint(*o), b"", SEQ_FINAL)]; t.vout = [x for x, _ in outs]; t.rehash()
                for n, (_, kd) in enumerate(outs):
                    kinds[(t.sha256, n)] = kd
                txs.append(t)
            b = mk(h, txs)
        else:
            b = mk(h)
        got = core.submit(b)
        assert got == "accept", f"base chain block {h}: {got}"
        json.dump(to_json(c, b, h), open(f"{root}/base/block_{h}.json", "w"))
        hexes.append(b.serialize().hex())
        c.accept(b, kinds)
    open(f"{root}/base/blocks.hex", "w").write("\n".join(hexes) + "\n")
    return c


def anchor(root, tip):
    """The guest's own state at the base tip, from genesis; kept with the tip it belongs to."""
    a, tf = f"{root}/base/anchor.json", f"{root}/base/anchor.tip"
    if os.path.exists(a) and os.path.exists(tf) and open(tf).read().strip() == tip:
        return
    for f in (a, tf):
        if os.path.exists(f):
            os.remove(f)
    o = f"{root}/base/genesis_run"
    env = {k: v for k, v in os.environ.items() if not k.startswith("HAZYNC_")}
    env.update(HAZYNC_ENGINE=os.path.join(os.path.dirname(os.path.abspath(__file__)), "native_engine.py"), HAZYNC_ENGINE_KEYS=A.keys,
               HAZYNC_ENGINE_DEV="1", HAZYNC_ENGINE_PER_GPU="1", HAZYNC_RIG="1", HAZYNC_PROFILE_LAYOUT="cost", HAZYNC_CHUNKS="1")
    r = subprocess.run([A.host, "libzync-prove-range", "1", str(BASE), f"{root}/base", "genesis", o], env=env, capture_output=True, text=True, errors="replace")
    open(f"{root}/base/genesis_run.log", "w").write(r.stdout + r.stderr)
    assert r.returncode == 0, (r.stdout + r.stderr)[-1500:]
    shutil.copy(f"{o}/state_{BASE}.json", a)
    for ext in ("coinlog", "trie"):
        if os.path.exists(f"{o}/state_{BASE}.{ext}"):
            shutil.copy(f"{o}/state_{BASE}.{ext}", f"{root}/base/anchor.{ext}")
    shutil.rmtree(o, ignore_errors=True)
    open(tf, "w").write(tip + "\n")


def check_act():
    """The native guest the keys name must have been built with the heights Core is given (build.sh HZ_ACT_HEIGHTS)."""
    g = open(os.path.join(A.keys, "NATIVE_GUEST")).read().strip()
    got = open(g + ".act").read().strip() if os.path.exists(g + ".act") else ""
    assert got == A.act_heights, f"native guest {g} was built with activation heights {got!r}, Core is given {A.act_heights!r}"


def main():
    root = os.path.abspath(A.out)
    check_act()
    os.makedirs(root, exist_ok=True)
    random.seed(A.seed * 1000 + A.worker)
    core = Core(f"{root}/node", A.worker)
    stop = {"now": False}
    signal.signal(signal.SIGTERM, lambda *_: stop.__setitem__("now", True))
    try:
        print("core:", json.loads(core.version)["subversion"], flush=True)
        base = build_base(root, core)
        tipj = core.cli("getbestblockhash")
        anchor(root, tipj)
        rng = random.Random(A.seed * 7919 + A.worker)
        stats = {"cases": 0, "blocks": 0, "core_accept": 0, "core_reject": 0, "lie_refused": 0, "host_refused_both_reject": 0, "secs_guest": 0.0}
        t0, i = time.time(), 0
        while not stop["now"]:
            if A.hours and time.time() - t0 > A.hours * 3600: break
            if A.cases and i >= A.cases: break
            if shutil.disk_usage("/mnt/c").free < 25 << 30 if os.path.exists("/mnt/c") else False:
                print("C: below 25 GB: stop", flush=True); break
            random.seed(A.seed * 1_000_003 + A.worker * 100_003 + i)   # test_framework's keys, per case
            try:
                rec = run_case(root, core, base, tipj, i, random.Random(A.seed * 1_000_003 + A.worker * 100_003 + i), stats)
            except Exception as e:  # noqa: BLE001 -- a harness error is recorded, Core put back on the base tip
                import traceback
                with open(f"{root}/harness_errors.txt", "a") as f:
                    f.write(f"case {i}: {e!r}\n{traceback.format_exc()}\n")
                stats["harness_errors"] = stats.get("harness_errors", 0) + 1
                try:
                    if core.cli("getbestblockhash") != tipj:
                        core.cli("invalidateblock", core.cli("getblockhash", str(BASE + 1)))
                except Exception:  # noqa: BLE001
                    pass
                assert core.cli("getbestblockhash") == tipj, "Core could not be put back on the base tip"
                i += 1
                continue
            print(f"{rec['name']} core={','.join(rec['core'])[:60]:60} guest={rec['guest_accepted']} {rec['secs']:6.1f}s "
                  f"{'FINDING ' + str([f[0] for f in rec['findings']]) if rec['findings'] else ''} {' '.join(rec['muts'])[:120]}", flush=True)
            i += 1
            if i % 25 == 0:
                json.dump(stats, open(f"{root}/stats.json", "w"), indent=1)
        json.dump(stats, open(f"{root}/stats.json", "w"), indent=1)
        print("STATS", json.dumps(stats), flush=True)
    finally:
        core.stop()


def replay():
    """Re-decide one kept case from its files alone: a fresh bitcoind gets the base chain (base/blocks.hex) and the
    case's blocks; the guest gets the case's block files (blocks/, lies included) on the run's anchor."""
    cd = os.path.abspath(A.case); root = os.path.dirname(os.path.dirname(cd))
    rec = json.load(open(f"{cd}/case.json"))
    core = Core(f"{cd}/replay_node", 9)
    try:
        for i, hx in enumerate(open(f"{root}/base/blocks.hex").read().split()):
            got = core.cli("submitblock", hx)
            assert got in ("", "null"), f"base block {i + 1}: {got}"
        verdicts = []
        for hx in rec["blocks_hex"]:
            b = from_hex(CBlock(), hx)
            v = core.submit(b)
            verdicts.append(v)
            if v != "accept":
                break
    finally:
        core.stop()
        shutil.rmtree(f"{cd}/replay_node", ignore_errors=True)
    jsons = sorted((int(re.search(r"block_(\d+)", f).group(1)), json.load(open(f"{cd}/blocks/{f}")))
                   for f in os.listdir(f"{cd}/blocks") if not os.path.islink(f"{cd}/blocks/{f}"))
    rc, text, states, secs = run_guest(root, os.path.basename(cd) + "_replay", jsons, rec["env"])
    print(f"core:  {verdicts} (recorded {rec['core']})")
    print(f"guest: {[s is not None for s in states]} (recorded {rec['guest_accepted']}); {classify_guest(text)[1]}")
    shutil.rmtree(f"{root}/cases/{os.path.basename(cd)}_replay", ignore_errors=True)


if __name__ == "__main__":
    if A.cmd == "run":
        main()
    else:
        replay()
