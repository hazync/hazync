#!/usr/bin/env python3
"""ecmh_bench_input.py <n> <kind> <out>: the input stream of the exp-ruben image's mode 77 (main.rs exp_ecmh_bench):
[77, n, kind, nw, hint words]. kind 0 = position records ("RUBENPOS" || i u64 LE || zeros), 1 = SHA-256(i u32 LE).
Hints as libzync/src/host.rs ecmh_hint: ctr u32 LE | y 32 B BE (even root) | w 32 B BE per skipped ctr.
EXPERIMENT ONLY (branch exp/ruben-aggregate)."""
import hashlib, struct, sys
P = 2**256 - 2**32 - 977
E = (P + 1) // 4
def rec(i, kind):
    if kind == 0: return b"RUBENPOS" + struct.pack("<Q", i) + bytes(16)
    return hashlib.sha256(struct.pack("<I", i)).digest()
def sqrt(a):
    r = pow(a, E, P)
    return r if r * r % P == a else None
def hint(leaf):
    skipped = []
    for ctr in range(1 << 32):
        x = int.from_bytes(hashlib.sha256(leaf + struct.pack("<I", ctr)).digest(), "big")
        assert x < P
        rhs = (x * x * x + 7) % P
        y = sqrt(rhs)
        if y is not None:
            if y & 1: y = P - y
            return struct.pack("<I", ctr) + y.to_bytes(32, "big") + b"".join(w.to_bytes(32, "big") for w in skipped)
        w = sqrt((P - rhs) % P); assert w is not None
        skipped.append(w)
n, kind, out = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
blob = b"".join(hint(rec(i, kind)) for i in range(n))
assert len(blob) % 4 == 0
ctrs = 0
with open(out, "wb") as f:
    f.write(struct.pack("<IIII", 77, n, kind, len(blob) // 4)); f.write(blob)
print(f"{out}: n {n} kind {kind}, hint bytes {len(blob)}")
