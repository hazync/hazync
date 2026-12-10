import glob,re,os
print("chunk\tinputs\tengine_cost\tinstructions\texecute_s\theap_bytes\tguest_input_bytes\tall_valid")
key=lambda p:int(re.search(r"(\d+)\.in$",p).group(1))
for i in sorted(glob.glob("x/chunk_*.in"), key=key):
    o=open(i+".out",errors="replace").read(); g=open(i+".log",errors="replace").read(); j=open(i+".j","rb").read()
    m=re.search(r"execute: ([\d.]+) s, cost (\d+), instructions (\d+)",o); h=re.search(r"HZHEAP: (\d+) bytes allocated \(input (\d+) bytes\)",g)
    n=key(i); lo=n*12; hi=min(lo+12,24377); av=int.from_bytes(j[4:8],"little")
    print("\t".join(map(str,[n,f"{lo}..{hi}",m.group(2),m.group(3),m.group(1),h.group(1),h.group(2),av])))
