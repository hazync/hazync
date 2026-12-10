import importlib.util,json,sys
spec=importlib.util.spec_from_file_location("shrincs_ref",sys.argv[1]); m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
d=json.load(open(sys.argv[2])); ok=0; bad=[]
for i,v in enumerate(d):
    got=m.shrincs_verify(bytes.fromhex(v["msg"]),bytes.fromhex(v["sig"]),bytes.fromhex(v["ctx"]),bytes.fromhex(v["pubkey"]))
    exp=(v["valid"] is True or v["valid"]=="True")
    if bool(got)==exp: ok+=1
    else: bad.append((i,exp,got,v["comment"][:80]))
print(f"BIP-2407 reference vs vendored SHRINCSnet vectors: {ok}/{len(d)} agree")
for b in bad: print("  MISMATCH",b)
