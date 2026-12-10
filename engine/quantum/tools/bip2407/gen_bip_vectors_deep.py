import importlib.util,json,sys,hashlib
spec=importlib.util.spec_from_file_location("ref",sys.argv[1]); m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
out=json.load(open(sys.argv[2])); H=lambda *a: hashlib.sha256(b"|".join(a)).digest()
def flip(b,i): b=bytearray(b); b[i]^=1; return bytes(b)
def add(pk,msg,ctx,sig,c,exp):
    v=bool(m.shrincs_verify(msg,sig,ctx,pk)); assert v==exp,(c,v)
    out.append(dict(pubkey=pk.hex(),msg=msg.hex(),ctx=ctx.hex(),sig=sig.hex(),valid=v,comment=c))
si=2; seed=H(b"seed",bytes([si]))+H(b"seed2",bytes([si]))[:16]   # same key as 'unbalanced depth 70' above
sk,pk=m.shrincs_keygen(seed,bytes([m.FXMSS_SHAPE_UNBALANCED,70])); n=0
for ctr in range(62,70):
    msg=H(b"deep",bytes([ctr])); sig=m.shrincs_sign(msg,b"",sk,ctr,None); assert sig[0]!=255
    c=f"unbalanced depth 70, ctr {ctr}, stateful, leaf depth {255-sig[0]}, sig {len(sig)}B (exercises x>>n with n>=64)"
    add(pk,msg,b"",sig,c,True); add(pk,msg,b"",flip(sig,len(sig)-1),c+" | last-byte flip",False); n+=2
json.dump(out,open(sys.argv[2],"w"),indent=0); print("added",n,"total",len(out))
