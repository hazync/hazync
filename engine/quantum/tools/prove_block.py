#!/usr/bin/env python3
"""Reproduce the BIP341/342 P2MR sighash for a real SHRINCSnet signet block and verify
its real SHRINCS signatures with our stateless verifier. If they ACCEPT, our sighash is
bit-correct and we can prove the block's signature workload. Run with -I.
Fetches from mempool.shrincsnet.com (read-only). hashlib + urllib only."""
import sys, json, hashlib, urllib.request, struct, os
sys.path.insert(0, os.path.dirname(__file__))
import shrincs_sl_verify as SL  # our validated stateless verifier

API = "https://mempool.shrincsnet.com/api"
def get(path, raw=False):
    with urllib.request.urlopen(API+path, timeout=30) as r:
        b = r.read()
    return b if raw else json.loads(b)

def sha256(b): return hashlib.sha256(b).digest()
def tagged(tag, msg):
    t = sha256(tag.encode()); return sha256(t+t+msg)
def cs(n):  # compact size
    if n < 0xfd: return bytes([n])
    if n <= 0xffff: return b"\xfd"+struct.pack("<H", n)
    if n <= 0xffffffff: return b"\xfe"+struct.pack("<I", n)
    return b"\xff"+struct.pack("<Q", n)
def ser_string(b): return cs(len(b))+b

LEAF_PQC = 0xc2

def sighash(tx, spent, idx, leaf_script, hash_type):
    out_type = 1 if hash_type == 0 else hash_type & 3   # SIGHASH_ALL=1
    anyonecanpay = hash_type & 0x80
    ss  = bytes([0, hash_type])
    ss += struct.pack("<i", tx["version"])
    ss += struct.pack("<I", tx["locktime"])
    if not anyonecanpay:
        prevouts = b"".join(bytes.fromhex(v["txid"])[::-1] + struct.pack("<I", v["vout"]) for v in tx["vin"])
        amounts  = b"".join(struct.pack("<q", v["prevout"]["value"]) for v in tx["vin"])
        spks     = b"".join(ser_string(bytes.fromhex(v["prevout"]["scriptpubkey"])) for v in tx["vin"])
        seqs     = b"".join(struct.pack("<I", v["sequence"]) for v in tx["vin"])
        ss += sha256(prevouts)+sha256(amounts)+sha256(spks)+sha256(seqs)
    if out_type == 1:
        outs = b"".join(struct.pack("<q", o["value"]) + ser_string(bytes.fromhex(o["scriptpubkey"])) for o in tx["vout"])
        ss += sha256(outs)
    spend_type = 2  # scriptpath, no annex
    ss += bytes([spend_type])
    ss += struct.pack("<I", idx)
    ss += tagged("TapLeaf", bytes([LEAF_PQC]) + ser_string(leaf_script))
    ss += bytes([leaf_script[1]]) # key_version = key-type byte (0x01 pure SHRINCS)
    ss += struct.pack("<I", 0xffffffff)  # codeseparator_pos
    return tagged("TapSighash", ss)

def main():
    tiphash = get("/block-height/700", raw=True).decode()
    txids = get(f"/block/{tiphash}/txids")
    print(f"block 700 {tiphash[:16]}… {len(txids)} txs")
    acc = rej = 0; other = 0; samples = []; out = []
    for ti, txid in enumerate(txids):
        tx = get(f"/tx/{txid}")
        for idx, vin in enumerate(tx["vin"]):
            if (vin.get("prevout") or {}).get("scriptpubkey_type") != "v2_p2mr":
                continue
            w = vin.get("witness") or []
            wb = [bytes.fromhex(x) for x in w]
            if len(wb) != 3: other += 1; continue
            sig_full, leaf_script, control = wb
            if len(leaf_script) != 51 or leaf_script[0] != 0x31 or leaf_script[1] != 0x01 or leaf_script[50] != 0xac:
                other += 1; continue   # not a pure-SHRINCS PQC leaf
            pubkey = leaf_script[2:50]
            hash_type = sig_full[-1]
            sig = sig_full[:-1]
            if len(sig) != 5777:       # stateless only in this pass
                other += 1; continue
            sh = sighash(tx, tx["vin"], idx, leaf_script, hash_type)
            ok = SL.shrincs_verify(sh, sig, b"", pubkey)
            if ok: acc += 1; out.append({"pk":pubkey.hex(),"sh":sh.hex(),"sig":sig.hex(),"ht":hash_type})
            else:  rej += 1; samples.append((txid[:16], idx, hash_type))
    print(f"\nSHRINCS stateless P2MR inputs: {acc} VERIFIED, {rej} failed, {other} other/skipped")
    if samples: print("  first failures:", samples[:3])
    json.dump(out, open("/tmp/claude-1000/s/614933217413/scratchpad/blk700_sigs.json","w"))
    print(f"  wrote {len(out)} (pubkey,sighash,sig) tuples for the guest run")

if __name__ == "__main__": main()
