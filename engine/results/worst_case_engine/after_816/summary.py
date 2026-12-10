import glob, re, os
X="/root/hz832/e2e/x"
ins=sorted(glob.glob(X+"/chunk_*.in")); ok=0; heaps=[]; costs=[]; av={}; bad=[]
for i in ins:
    o=open(i+".out",errors="replace").read() if os.path.exists(i+".out") else ""
    if "EXECUTE_OK" not in o: bad.append(os.path.basename(i)); continue
    ok+=1
    m=re.search(r"cost (\d+)",o); costs.append(int(m.group(1))) if m else None
    g=open(i+".log",errors="replace").read() if os.path.exists(i+".log") else ""
    h=re.search(r"HZHEAP: (\d+) bytes allocated \(input (\d+) bytes\)",g); heaps.append((int(h.group(1)),int(h.group(2)),os.path.basename(i))) if h else None
    j=open(i+".j","rb").read() if os.path.exists(i+".j") else b""
    a=int.from_bytes(j[4:8],"little") if len(j)>=8 else None; av[a]=av.get(a,0)+1
print(f"chunks {len(ins)}, EXECUTE_OK {ok}, not ok {len(bad)} {bad[:10]}")
print(f"all_valid words: {av}")
if heaps: print(f"heap max {max(heaps)} min {min(heaps)} (bytes, input bytes, chunk)")
if costs: print(f"cost per chunk min {min(costs):,} max {max(costs):,} total {sum(costs):,}")
