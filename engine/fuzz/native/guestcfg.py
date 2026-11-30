#!/usr/bin/env python3
"""guestcfg.py <engine/guest/build.rs> <core src dir> <out dir>: what the engine guest compiles, READ FROM ITS build.rs
(no second list to drift): the Core translation units, the HAZYNC_* lever defines, and Core's functions it lifts
verbatim from validation.cpp / pow.cpp into core_extract.inc (same signatures, same "\\n}\\n" end rule as build.rs).
Writes <out>/core_extract.inc and prints two shell lines: TUS=(...) and DEFS=(...)."""
import re, sys
if sys.flags.optimize: sys.exit("guestcfg.py: refuses to run under python -O (its checks must run)")
br, core, out = sys.argv[1:4]
s = open(br).read()

def strings(block):
    return re.findall(r'"((?:[^"\\]|\\.)*)"', block)

m = re.search(r'let tus = \[(.*?)\];', s, re.S)
assert m, "build.rs: the `let tus = [...]` list moved"
tus = strings(m.group(1))
m = re.search(r'for d in \[(.*?)\] \{ b\.define\(d, "1"\); \}', s, re.S)
assert m, "build.rs: the lever list `for d in [...] { b.define(d, \"1\"); }` moved"
levers = strings(m.group(1))
# the defines build.rs sets unconditionally on the C++ build (mainnet, no noscripts): b.define("X", "1") outside a branch
extra = [d for d in re.findall(r'^\s*b\.define\("([A-Z0-9_]+)", "1"\);', s, re.M)]
assert "HAZYNC_C_HEAP_RECYCLE" in extra, "build.rs: HAZYNC_C_HEAP_RECYCLE is no longer an unconditional define"

def unescape(x):
    return x.encode().decode("unicode_escape")

pow_sig = re.search(r'lift\(&pow, "((?:[^"\\]|\\.)*)", &mut inc\);', s)
assert pow_sig, "build.rs: the pow.cpp lift moved"
m = re.search(r'for sig in \[(.*?)\] \{\s*lift\(&validation, sig, &mut inc\);', s, re.S)
assert m, "build.rs: the validation.cpp lift list moved"
val_sigs = strings(m.group(1))
pow_src = open(f"{core}/pow.cpp").read()
val_src = open(f"{core}/validation.cpp").read()
inc = ""
for src, sig in [(pow_src, unescape(pow_sig.group(1)))] + [(val_src, unescape(x)) for x in val_sigs]:
    i = src.find(sig)
    assert i >= 0, f"not found: {sig[:60]}"
    body = src[i:]
    e = body.find("\n}\n")
    inc += body[:e + 3] + "\n"
open(f"{out}/core_extract.inc", "w").write(inc)
print("TUS=(" + " ".join(tus) + ")")
print("DEFS=(" + " ".join(f"-D{d}=1" for d in levers + [x for x in extra if x not in levers]) + ")")
print(f"# {len(tus)} Core TUs, {len(levers)} levers + {len(extra)} unconditional defines, {1 + len(val_sigs)} lifted functions",
      file=sys.stderr)
