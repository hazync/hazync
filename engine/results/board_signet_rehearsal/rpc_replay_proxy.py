#!/usr/bin/env python3
"""The signet node as it was before a reorg, for the board-side reorg replay (docs/ENGINE_BOARD_INSTALL.md, "Reorg
rehearsal"). fetch_block_rpc.py calls it as HAZYNC_RPC_CLI="python3 rpc_replay_proxy.py <world.json>" and appends the
method and params. Everything goes to the real signet node (bitcoin-cli), except while <world.json> says
{"mode": "old", "cap": H, "old": {"<height>": "<hash>"}}: then the node's chain ends at H and the listed heights are the
OLD branch's blocks (stale blocks the real node still holds and serves by hash). {"mode": "real"}: the node as it is.
Switching the file from old to real is the reorg the fetcher sees."""
import json, subprocess, sys

CLI = ["bitcoin-cli", "-datadir=/root/signet-live"]

def real(*a):
    r = subprocess.run(CLI + list(a), capture_output=True, text=True)
    if r.returncode != 0:
        sys.stderr.write(r.stderr); sys.exit(r.returncode)
    return r.stdout.strip()

def main():
    w = json.load(open(sys.argv[1]))
    m, a = sys.argv[2], sys.argv[3:]
    if w.get("mode") != "old":
        print(real(m, *a)); return
    cap, old = int(w["cap"]), {int(k): v for k, v in w.get("old", {}).items()}
    def hash_at(h):
        return old.get(h) or real("getblockhash", str(h))
    if m == "getblockchaininfo":
        i = json.loads(real(m)); i["blocks"] = cap; i["headers"] = cap; i["bestblockhash"] = hash_at(cap)
        print(json.dumps(i)); return
    if m == "getbestblockhash":
        print(hash_at(cap)); return
    if m == "getblockcount":
        print(cap); return
    if m == "getblockhash":
        h = int(a[0])
        if h > cap:
            sys.stderr.write("error code: -8\nBlock height out of range\n"); sys.exit(8)
        print(hash_at(h)); return
    print(real(m, *a))

main()
