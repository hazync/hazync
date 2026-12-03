"""parse.py <case log> <case out dir>: one row per engine execution, in order: name (the engine work-dir log's name),
wall s, cost, instructions, guest heap allocated (HZHEAP) and the guest's input bytes. The host's stdout carries one
`execute:` line per execution in the engine's sequence order; the work dir carries one NNNNN_<name>.log per execution."""
import glob, os, re, sys
log, out = sys.argv[1], sys.argv[2]
ex = [l for l in open(log, errors="replace") if l.startswith("execute:")]
logs = sorted(glob.glob(f"{out}/engine/s*/*.log"), key=lambda p: (os.path.dirname(p), os.path.basename(p)))
print(f"# {len(ex)} execute lines, {len(logs)} engine logs")
assert len(ex) == len(logs), "execute lines != engine logs"
tot = {}
for e, p in zip(ex, logs):
    name = re.sub(r"^\d+_", "", os.path.basename(p)[:-4])
    m = re.match(r"execute: ([\d.]+) s, (?:cost (\d+), instructions (\d+)|guest exit (\d+))", e)
    t = open(p, errors="replace").read()
    h = re.search(r"HZHEAP: (\d+) bytes allocated \(input (\d+) bytes\)", t)
    print(f"{name}\t{m.group(1)}\t{m.group(2) or 'exit ' + str(m.group(4))}\t{m.group(3) or '-'}\t{h.group(1) if h else '-'}\t{h.group(2) if h else '-'}")
    kind = "collect" if "collect" in name else "exec(hints)" if "_exec_" in name else "chunk" if re.search(r"_c\d+$", name) else name.split("_", 1)[-1]
    if m.group(2):
        k = tot.setdefault(kind, [0, 0, 0, 0]); k[0] += 1; k[1] += int(m.group(2)); k[2] += int(m.group(3)); k[3] = max(k[3], int(m.group(2)))
for k, v in tot.items():
    print(f"# {k}: n={v[0]} cost={v[1]:,} instructions={v[2]:,} max_cost={v[3]:,}")
