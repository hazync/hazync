#!/usr/bin/env python3
"""mkcorpus.py [--txs] <block.json>...: flatten block fixtures (prover/fetch_block_rpc.py's format) for the native
harnesses (ported from history/fuzz-native/mkcorpus.py).

Default (realvector): per block "#B <height> <header hex> <block hash hex, internal order>", then one line per
spending transaction: rawhex \\t ninputs \\t value,spkhex,coin_height,coin_is_coinbase,coin_mtp \\t ... (the coinbase
has no prevouts: skipped). --txs (memsafety's seeds): one raw transaction hex per line, the coinbase included."""
import hashlib, json, struct, sys
args = sys.argv[1:]
txs_only = "--txs" in args
files = [a for a in args if a != "--txs"]
ntx = 0
for fn in files:
    d = json.load(open(fn))
    if txs_only:
        if d.get("coinbase_hex"): print(d["coinbase_hex"])
        for t in d["txs"]: print(t["raw"]); ntx += 1
        continue
    hdr = (struct.pack("<I", d["version"]) + bytes.fromhex(d["prev"])[::-1] + bytes.fromhex(d["merkle"])[::-1]
           + struct.pack("<III", d["time"], int(d["bits"], 16) if isinstance(d["bits"], str) else d["bits"], d["nonce"]))
    h = hashlib.sha256(hashlib.sha256(hdr).digest()).digest()
    print(f"#B {d['height']} {hdr.hex()} {h.hex()}")
    for t in d["txs"]:
        ps = t.get("prevouts") or []
        if not ps: continue
        cols = [t["raw"], str(len(ps))]
        for p in ps:
            cols.append(f'{p["value"]},{p["spk"]},{p["coin_height"]},{p["coin_is_coinbase"]},{p["coin_mtp"]}')
        print("\t".join(cols)); ntx += 1
print(f"  {ntx} transactions from {len(files)} blocks", file=sys.stderr)
