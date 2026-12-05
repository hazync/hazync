#!/usr/bin/env python3
"""inputs_multi.py <scripts/libzync dir> <datadir> <rpcport> <outdir> H1 H2 ...

scripts/libzync/assume_inputs.py in ONE pass for many heights: the same headers (raw 80-byte headers 0..H) and the same
BIP30-tracked list (`Tracked` from utreexo_ref.py, the same per-block loop, copied from assume_inputs.py main()), written
as <outdir>/headers_0_<H>.bin and <outdir>/tracked_<H>.txt for every listed H. Checked against assume_inputs.py itself
at 100,000 and 174,000 (byte-identical outputs, RESULTS.md).
"""
import os, sys

sys.path.insert(0, sys.argv[1])
from assume_inputs import Rpc, tx_len  # noqa: E402
from utreexo_ref import Tracked, parse_tx, varint, spendable, BIP30_UNSPENDABLE  # noqa: E402


def main():
    datadir, port, out = sys.argv[2], int(sys.argv[3]), sys.argv[4]
    Hs = sorted(int(x) for x in sys.argv[5:])
    top = Hs[-1]
    rpc = Rpc(datadir, port)
    hashes, hdrs = [], []
    for lo in range(0, top + 1, 2000):
        hs = rpc.batch("getblockhash", [[h] for h in range(lo, min(lo + 2000, top + 1))])
        hashes += hs
        hdrs += [bytes.fromhex(x) for x in rpc.batch("getblockheader", [[h, False] for h in hs])]
    for H in Hs:
        with open(f"{out}/headers_0_{H}.bin", "wb") as f:
            f.write(b"".join(hdrs[:H + 1]))
    trk = Tracked(hashes[0])
    live = set()
    want = set(Hs)
    for lo in range(1, top + 1, 200):
        hi = min(lo + 200, top + 1)
        for h, bx in zip(range(lo, hi), rpc.batch("getblock", [[hashes[h], 0] for h in range(lo, hi)])):
            b = bytes.fromhex(bx)
            n, i = varint(b, 80)
            for k in range(n):
                L = tx_len(b[i:])
                raw = b[i:i + L]
                i += L
                txid, ins, outs = parse_tx(raw)
                if k > 0:
                    live.difference_update(ins)
                t = trk.tx(h, k, raw, txid, ins if k > 0 else [])
                if k == 0 and BIP30_UNSPENDABLE.get(h) == hashes[h]:
                    continue
                if t:
                    for v, (_, spk) in enumerate(outs):
                        trk.created((txid, v))
                        if spendable(spk):
                            live.add((txid, v))
            assert i == len(b), f"block {h}: {len(b) - i} bytes after {n} transactions"
            if h in want:
                with open(f"{out}/tracked_{h}.txt", "w") as f:
                    f.write(f"# BIP30-tracked coins unspent at height {h} (scripts/libzync/assume_inputs.py)\n")
                    for (txid, v) in sorted(live):
                        f.write(f"{txid[::-1].hex()}:{v}\n")
                print(f"height {h}: {len(live)} tracked coins live", flush=True)


if __name__ == "__main__":
    main()
