import importlib.util,json,sys,hashlib
spec=importlib.util.spec_from_file_location("ref",sys.argv[1]); m=importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
out=[]; H=lambda *a: hashlib.sha256(b"|".join(a)).digest()
def ok(r):
    assert not isinstance(r,m.Err),r; return r
def add(pk,msg,ctx,sig,comment,expect=None):
    v=bool(m.shrincs_verify(msg,sig,ctx,pk))
    if expect is not None: assert v==expect,(comment,v)
    out.append(dict(pubkey=pk.hex(),msg=msg.hex(),ctx=ctx.hex(),sig=sig.hex(),valid=v,comment=comment))
def flip(b,i): b=bytearray(b); b[i]^=1; return bytes(b)
U,B=m.FXMSS_SHAPE_UNBALANCED,m.FXMSS_SHAPE_BALANCED
shapes=[(U,1),(U,4),(U,70),(B,1),(B,3),(B,6)]
msgs=[b"",H(b"m32"),bytes(range(200))]; ctxs=[b"",b"\x01",bytes(255*[0xab])]
for si,(shape,depth) in enumerate(shapes):
    name=("unbalanced" if shape==U else "balanced")+f" depth {depth}"
    seed=H(b"seed",bytes([si]))+H(b"seed2",bytes([si]))[:16]
    sk,pk=ok(m.shrincs_keygen(seed,bytes([shape,depth])))
    leaves=depth+1 if shape==U else 2**depth
    ctrs=sorted({0,1,leaves//2,leaves-1,leaves} & set(range(0,leaves+1)))
    for ctr in ctrs+[None]:
        for mi,msg in enumerate(msgs):
            for ci,ctx in enumerate(ctxs):
                if ctr not in (0,None) and (mi,ci)!=(1,0): continue
                sig=ok(m.shrincs_sign(msg,ctx,sk,ctr,None))
                path="stateless" if sig[0]==255 else "stateful"
                c=f"{name}, ctr {ctr}, {path}, msg {len(msg)}B, ctx {len(ctx)}B, sig {len(sig)}B"
                add(pk,msg,ctx,sig,c,True)
                if (mi,ci)==(1,0):
                    for pos in sorted({0,1,16,17,len(sig)//2,len(sig)-1}):
                        add(pk,msg,ctx,flip(sig,pos),c+f" | sig bit flip @{pos}",False)
                    add(pk,msg,ctx,sig[:-1],c+" | truncated 1",False)
                    add(pk,msg,ctx,sig+b"\x00",c+" | extended 1",False)
                    add(flip(pk,0),msg,ctx,sig,c+" | pubkey pk_seed flip",False)
                    add(flip(pk,20),msg,ctx,sig,c+" | pubkey sl_root flip",False)
                    add(flip(pk,40),msg,ctx,sig,c+" | pubkey sf_root flip",False)
                    add(pk,flip(msg,0) if msg else b"\x00",ctx,sig,c+" | wrong msg",False)
                    add(pk,msg,b"\x02",sig,c+" | wrong ctx",False)
    # crafted ctx-length-256 case: valid sig over ctx="" and m'=X||sf_root||msg;
    # present (msg, ctx=sf_root||X) with len 256. Spec: reject (ctx > 255).
    sf_root=pk[32:48]; X=bytes(240*[0x5a]); msg=H(b"wrap")
    for ctr in (0,None):
        sig=ok(m.shrincs_sign(X+sf_root+msg,b"",sk,ctr,None))
        path="stateless" if sig[0]==255 else "stateful"
        add(pk,msg,sf_root+X,sig,f"{name}, {path} | ctx length 256 crafted so (len mod 256) aliases a valid ctx-empty signature",False)
add(pk,H(b"x"),b"",b"",  "empty signature",False)
add(pk[:47],H(b"x"),b"",sig,"47-byte pubkey",False)
json.dump(out,open(sys.argv[2],"w"),indent=0)
print("vectors:",len(out),"valid:",sum(v["valid"] for v in out),"invalid:",sum(not v["valid"] for v in out))
