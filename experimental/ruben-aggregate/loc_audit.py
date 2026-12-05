#!/usr/bin/env python3
"""loc_audit.py <assembled engine guest root>: audit-size counts for the coin log, the counting trie and the live ECMH in
the ENGINE core guest as assembled (engine/guest/assemble.sh). EXPERIMENT ONLY (branch exp/ruben-aggregate).

A counted line: not blank, not a comment-only line (// or ///, after stripping), not inside a #[cfg(test)] module.
1. Shared libzync files (coinlog.rs, coinlog_forest.rs, ttree.rs): top-level items REACHABLE from the guest: roots are
   the identifiers the guest's own sources name as <module>::<ident>, closed over identifiers used inside reached items
   of the same file. Items gated #[cfg(not(target_os = "zkvm"))] (host only) are skipped.
2. Guest sources (main.rs, agg_lite.rs, swiftsync.rs): items / statements gated #[cfg(feature = "<f>")] counted per
   feature (the attribute line plus the statement or block it gates), plus named line ranges given below."""
import re, sys, os
R = sys.argv[1]; G = f"{R}/prover/methods/guest/src"; L = f"{R}/libzync/src"
def code(l):
    t = l.strip()
    return bool(t) and not t.startswith("//")
def depth_delta(l):
    l = re.sub(r'"(\\.|[^"\\])*"', '""', l); l = re.sub(r"'(\\.|[^'\\])'", "''", l); l = l.split("//")[0]
    return l.count("{") - l.count("}") + l.count("(") - l.count(")") + l.count("[") - l.count("]")
def take(lines, i):
    """the statement/item starting at line i (after attributes): through balanced brackets to a terminator"""
    j, d = i, 0
    while j < len(lines):
        d += depth_delta(lines[j])
        t = lines[j].split("//")[0].rstrip()
        if d <= 0 and (t.endswith(";") or t.endswith("}") or t.endswith(",") or (d < 0)):
            return j
        j += 1
    return j - 1
def strip_tests(lines):
    out = []; i = 0
    while i < len(lines):
        if lines[i].strip() == "#[cfg(test)]":
            k = i + 1
            while not code(lines[k]) or lines[k].strip().startswith("#["): k += 1
            i = take(lines, k) + 1; continue
        out.append(lines[i]); i += 1
    return out
def items(lines):
    """top-level items: (name, first line, last line, attrs)"""
    res = []; i = 0
    while i < len(lines):
        l = lines[i]
        if not code(l) or l.startswith((" ", "\t")): i += 1; continue
        a0 = i; attrs = []
        while lines[i].startswith("#["): attrs.append(lines[i].strip()); i += 1
        while not code(lines[i]): i += 1
        m = re.match(r'\s*(?:pub(?:\([^)]*\))?\s+)?(?:const fn|unsafe fn|fn|const|static mut|static|type|struct|enum|trait|mod|use|impl(?:<[^>]*>)?)\s+([A-Za-z_][A-Za-z0-9_]*)', lines[i])
        name = m.group(1) if m else None
        if lines[i].lstrip().startswith("impl"):
            m2 = re.search(r'\bfor\s+([A-Za-z_][A-Za-z0-9_]*)', lines[i]) or re.search(r'impl(?:<[^>]*>)?\s+([A-Za-z_][A-Za-z0-9_]*)', lines[i])
            name = "impl:" + (m2.group(1) if m2 else "?")
        e = take(lines, i)
        res.append((name, a0, e, attrs)); i = e + 1
    return res
def n_code(ls): return sum(code(l) for l in ls)
def reachable(path, mod, roots_src):
    lines = strip_tests(open(path).read().split("\n"))
    its = [it for it in items(lines) if not any('not(target_os = "zkvm")' in a for a in it[3])]
    roots = set()
    for s in roots_src:
        roots |= set(re.findall(rf'\b{mod}::([A-Za-z_][A-Za-z0-9_]*)', s))
        for grp in re.findall(rf'use crate::{mod}::\{{([^}}]*)\}}', s): roots |= {x.strip() for x in grp.split(",") if x.strip()}
    byname = {}
    for it in its: byname.setdefault(it[0], []).append(it)
    want, seen = set(roots), set()
    while want:
        n = want.pop()
        if n in seen: continue
        seen.add(n)
        for it in byname.get(n, []) + byname.get("impl:" + n, []):
            body = "\n".join(lines[it[1]:it[2] + 1])
            for t in set(re.findall(r'[A-Za-z_][A-Za-z0-9_]*', body)):
                if (t in byname or "impl:" + t in byname) and t not in seen: want.add(t)
    got = [it for it in its if it[0] in seen or (it[0] or "").removeprefix("impl:") in seen]
    return sum(n_code(lines[a:e + 1]) for _, a, e, _ in got), sorted({(it[0]) for it in got}), n_code(lines)
def gated(path, pat):
    lines = open(path).read().split("\n"); tot = 0; i = 0; hits = 0
    while i < len(lines):
        if re.search(pat, lines[i]) and lines[i].strip().startswith("#[cfg("):
            k = i + 1
            while k < len(lines) and (not code(lines[k]) or lines[k].strip().startswith("#[")): k += 1
            e = take(lines, k); tot += n_code(lines[i:e + 1]); hits += 1; i = e + 1; continue
        i += 1
    return tot, hits
guest = [open(f"{G}/{f}").read() for f in ("main.rs", "agg_lite.rs", "swiftsync.rs")]
print("== shared libzync files: lines reachable from the guest (all code lines in the file, tests excluded) ==")
for f, mod in (("coinlog.rs", "coinlog"), ("coinlog_forest.rs", "coinlog_forest"), ("ttree.rs", "ttree")):
    # coinlog.rs is reached from the guest AND from coinlog_forest / ttree (coinlog::W etc.)
    src = guest + ([open(f"{L}/coinlog_forest.rs").read(), open(f"{L}/ttree.rs").read()] if mod == "coinlog" else [])
    n, names, all_ = reachable(f"{L}/{f}", mod, src)
    print(f"{f}: {n} reachable of {all_} (non-test) ; items: {', '.join(x for x in names if x)}")
    if mod == "coinlog":
        n3, names3, _ = reachable(f"{L}/{f}", mod, guest + [open(f"{L}/ttree.rs").read()])
        print(f"   coinlog.rs still reached WITHOUT coinlog_forest (guest + ttree): {n3}; items: {', '.join(x for x in names3 if x)}")
        n4, names4, _ = reachable(f"{L}/{f}", mod, [open(f"{L}/coinlog_forest.rs").read()])
        print(f"   coinlog.rs reached from coinlog_forest alone: {n4}; items: {', '.join(x for x in names4 if x)}")
print("== guest sources: lines under #[cfg(feature = ...)] ==")
for f in ("main.rs", "agg_lite.rs", "swiftsync.rs"):
    for feat in ("coinlog", "trie", "utxohash", "exp-ruben"):
        t, h = gated(f"{G}/{f}", rf'feature = "{feat}"')
        if h: print(f"{f}: feature {feat}: {t} lines in {h} gated items/statements")
    print(f"{f}: total code lines {n_code(open(f'{G}/{f}').read().split(chr(10)))}")
