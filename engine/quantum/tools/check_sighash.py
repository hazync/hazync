#!/usr/bin/env python3
"""Validate our BIP341/342 P2MR sighash against SHRINCSnet's own test vector."""
import sys, json, hashlib, struct, os
import os; SP=os.path.join(os.path.dirname(__file__),"..","testdata")

def sha256(b): return hashlib.sha256(b).digest()
def tagged(tag,msg): t=sha256(tag.encode()); return sha256(t+t+msg)
def cs(n):
    if n<0xfd: return bytes([n])
    if n<=0xffff: return b"\xfd"+struct.pack("<H",n)
    if n<=0xffffffff: return b"\xfe"+struct.pack("<I",n)
    return b"\xff"+struct.pack("<Q",n)
def ser_string(b): return cs(len(b))+b

class R:
    def __init__(s,b): s.b=b; s.i=0
    def take(s,n): r=s.b[s.i:s.i+n]; s.i+=n; return r
    def u8(s): return s.take(1)[0]
    def u32(s): return struct.unpack("<I",s.take(4))[0]
    def i32(s): return struct.unpack("<i",s.take(4))[0]
    def u64(s): return struct.unpack("<q",s.take(8))[0]
    def cs(s):
        v=s.u8()
        if v<0xfd: return v
        if v==0xfd: return struct.unpack("<H",s.take(2))[0]
        if v==0xfe: return struct.unpack("<I",s.take(4))[0]
        return struct.unpack("<Q",s.take(8))[0]

def parse_tx(hexstr):
    r=R(bytes.fromhex(hexstr))
    version=r.i32()
    nin=r.cs(); vin=[]
    for _ in range(nin):
        txid=r.take(32)[::-1].hex(); vout=r.u32(); sl=r.cs(); r.take(sl); seq=r.u32()
        vin.append({"txid":txid,"vout":vout,"sequence":seq})
    nout=r.cs(); vout=[]
    for _ in range(nout):
        val=r.u64(); sl=r.cs(); spk=r.take(sl)
        vout.append({"value":val,"scriptpubkey":spk.hex()})
    locktime=r.u32()
    return {"version":version,"vin":vin,"vout":vout,"locktime":locktime}

def parse_txout(hexstr):
    r=R(bytes.fromhex(hexstr)); val=r.u64(); sl=r.cs(); spk=r.take(sl)
    return {"value":val,"scriptpubkey":spk.hex()}

def sighash(tx, spent, idx, leaf_script, leaf_ver, hash_type, key_version):
    out_type=1 if hash_type==0 else hash_type&3
    acp=hash_type&0x80
    ss=bytes([0,hash_type])
    ss+=struct.pack("<i",tx["version"]); ss+=struct.pack("<I",tx["locktime"])
    if not acp:
        po=b"".join(bytes.fromhex(v["txid"])[::-1]+struct.pack("<I",v["vout"]) for v in tx["vin"])
        am=b"".join(struct.pack("<q",s["value"]) for s in spent)
        sp=b"".join(ser_string(bytes.fromhex(s["scriptpubkey"])) for s in spent)
        sq=b"".join(struct.pack("<I",v["sequence"]) for v in tx["vin"])
        ss+=sha256(po)+sha256(am)+sha256(sp)+sha256(sq)
    if out_type==1:
        outs=b"".join(struct.pack("<q",o["value"])+ser_string(bytes.fromhex(o["scriptpubkey"])) for o in tx["vout"])
        ss+=sha256(outs)
    ss+=bytes([2])                      # spend_type scriptpath
    ss+=struct.pack("<I",idx)
    ss+=tagged("TapLeaf",bytes([leaf_ver])+ser_string(leaf_script))
    ss+=bytes([key_version])
    ss+=struct.pack("<I",0xffffffff)
    return tagged("TapSighash",ss)

d=json.load(open(f"{SP}/p2mr_hybrid_secp256k1_vectors.json"))
vecs=d["vectors"]
ok=0
for v in vecs:
    tx=parse_tx(v["unsigned_tx"])
    spent=[parse_txout(h) for h in v["prevouts"]]
    got=sighash(tx,spent,v["input_index"],bytes.fromhex(v["leaf_script"]),v["leaf_version"],v["hash_type"],v["key_version"]).hex()
    match = got==v["sighash"]
    ok+=match
    print(f"  {'OK ' if match else 'XX '} {v['comment'][:34]:34} kv={v['key_version']} ht={v['hash_type']} got={got[:16]} want={v['sighash'][:16]}")
print(f"\n{ok}/{len(vecs)} sighashes match")
