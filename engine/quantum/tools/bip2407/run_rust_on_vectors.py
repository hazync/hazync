import json,subprocess,sys
d=json.load(open(sys.argv[2])); e=lambda h: h if h else "-"
inp="".join(f'{e(v["pubkey"])} {e(v["msg"])} {e(v["ctx"])} {e(v["sig"])}\n' for v in d)
res=subprocess.run([sys.argv[1]],input=inp,capture_output=True,text=True,check=True).stdout.split()
agree=0
for v,r in zip(d,res):
    exp=v["valid"] is True or v["valid"]=="True"
    if (r=="1")==exp: agree+=1
    else: print("  DIVERGE ref=%s rust=%s | %s"%(exp,r=="1",v["comment"]))
print(f"Rust verifier vs {sys.argv[2].split('/')[-1]}: {agree}/{len(d)} agree")
