#!/usr/bin/env python3
"""Standalone SHRINCS STATELESS verifier (SLH-DSA with SHRINCS params + H_msg_sl).
Validates against the vendored shrincs_vectors.json. hashlib only. Run with -I.
Reference: shrincs-src/impl/shrincs.py (read, not executed)."""
import sys, json, hashlib

def sha256(b): return hashlib.sha256(b).digest()
Z48 = b"\x00"*48

# params
LOGW=4; W=16; C1=32; C2=3; CC=35; CHSUM_MAX=C1*(W-1)  # 480
XH=9; LAYERS=5; A=13; K=10
FORS_DIGEST=17; TREE_IDX_SZ=5; LEAF_IDX_SZ=2; PREFIX=24
TREE_IDX_BITS=XH*(LAYERS-1)  # 36
CHAINS_SIZE=CC*16           # 560
XMSS_SIG=CHAINS_SIZE+16*XH  # 704
HT_SIG=LAYERS*XMSS_SIG      # 3520
FORS_SIG=16*K*(A+1)         # 2240
SPHX_SIG=16+FORS_SIG+HT_SIG # 5776
# adrs types
SL_WOTS_TW_HASH=0; SL_WOTS_TW_PK=1; SL_XMSS_TREE=2; SL_FORS_TREE=3; SL_FORS_ROOTS=4

def pack(height,index,ty,w1=0,w2=0,w3=0):
    return (bytes([height])+index.to_bytes(8,'big')+bytes([ty])
            +w1.to_bytes(4,'big')+w2.to_bytes(4,'big')+w3.to_bytes(4,'big'))

def F(pks,adrs,m):  return sha256(pks+Z48+adrs+m)[:16]
def H(pks,adrs,m):  return sha256(pks+Z48+adrs+m)[:16]
def Tsl(pks,layer,ta,kp,m): return sha256(pks+Z48+pack(layer,ta,SL_WOTS_TW_PK,kp)+m)[:16]
def Tk(pks,layer,ta,kp,m):  return sha256(pks+Z48+pack(layer,ta,SL_FORS_ROOTS,kp)+m)[:16]

def base_2b(x,b,out_len):
    out=[0]*out_len; j=0; bits=0; total=0
    for o in range(out_len):
        need=((b-bits)+7)//8 if b>bits else 0
        for _ in range(need):
            total=(total<<8)+(x[j] if j<len(x) else 0); j+=1; bits+=8
        bits-=b; out[o]=total>>bits; total%= (1<<bits) if bits>0 else 1
    return out

def H_msg_sl(R,pks,sl_root,M):
    return sha256(R+pks+sha256(R+pks+sl_root+M)+b"\x00\x00\x00\x00")

def wots_tw_indexes(msg):
    mi=base_2b(msg,LOGW,C1)
    checksum=CHSUM_MAX-sum(mi)
    ci=[0]*C2
    for i in range(C2):
        ci[C2-1-i]=(checksum>>(LOGW*i))%W
    return mi+ci

def wots_tw_chain(node,start,stop,pks,layer,ta,kp,ci):
    for j in range(start,stop):
        node=F(pks,pack(layer,ta,SL_WOTS_TW_HASH,kp,ci,j),node)
    return node

def wots_tw_pk_from_sig(sig,msg,pks,layer,ta,kp):
    idx=wots_tw_indexes(msg); tips=b""
    for i in range(CC):
        tips+=wots_tw_chain(sig[i*16:(i+1)*16],idx[i],W-1,pks,layer,ta,kp,i)
    return Tsl(pks,layer,ta,kp,tips)

def xmss_pk_from_sig(kp,sig,msg,pks,layer,ta):
    node=wots_tw_pk_from_sig(sig[0:CHAINS_SIZE],msg,pks,layer,ta,kp)
    auth=sig[CHAINS_SIZE:XMSS_SIG]
    for k in range(XH):
        parent=pack(layer,ta,SL_XMSS_TREE,0,k+1,kp>>(k+1))
        sib=auth[k*16:(k+1)*16]
        node=H(pks,parent,(sib+node) if (kp>>k)&1 else (node+sib))
    return node

def hypertree_verify(msg,sig,pks,tree_index,leaf_index,sl_root):
    for j in range(LAYERS):
        ls=sig[j*XMSS_SIG:(j+1)*XMSS_SIG]
        msg=xmss_pk_from_sig(leaf_index,ls,msg,pks,j,tree_index)
        leaf_index=tree_index%(1<<XH); tree_index>>=XH
    return msg==sl_root

def fors_pk_from_sig(sig,md,pks,layer,ta,kp):
    idxset=base_2b(md,A,K); roots=b""
    for i in range(K):
        off=i*16*(A+1)
        pre=sig[off:off+16]
        node_idx=i*(1<<A)+idxset[i]
        node=F(pks,pack(layer,ta,SL_FORS_TREE,kp,0,node_idx),pre)
        for j in range(A):
            parent=pack(layer,ta,SL_FORS_TREE,kp,j+1,node_idx>>(j+1))
            sib=sig[off+16*(j+1):off+16*(j+2)]
            node=H(pks,parent,(sib+node) if (node_idx>>j)&1 else (node+sib))
        roots+=node
    return Tk(pks,layer,ta,kp,roots)

def slh_dsa_verify(message,sig,ctx,pks,sl_root):
    if len(sig)!=SPHX_SIG: return False
    cm=b"\x00"+bytes([len(ctx)])+ctx+message
    R=sig[0:16]; fs=sig[16:16+FORS_SIG]; hs=sig[16+FORS_SIG:SPHX_SIG]
    digest=H_msg_sl(R,pks,sl_root,cm)
    fors_digest=digest[:FORS_DIGEST]
    tree_index=int.from_bytes(digest[FORS_DIGEST:FORS_DIGEST+TREE_IDX_SZ],'big')%(1<<TREE_IDX_BITS)
    leaf_index=int.from_bytes(digest[FORS_DIGEST+TREE_IDX_SZ:PREFIX],'big')%(1<<XH)
    fors_pk=fors_pk_from_sig(fs,fors_digest,pks,0,tree_index,leaf_index)
    return hypertree_verify(fors_pk,hs,pks,tree_index,leaf_index,sl_root)

def shrincs_verify(message,sig,ctx,pk):
    if len(pk)!=48 or len(sig)==0: return False
    pks=pk[0:16]; sl_root=pk[16:32]; sf_root=pk[32:48]
    if sig[0]!=255: return False  # stateless indicator
    return slh_dsa_verify(sf_root+message,sig[1:],ctx,pks,sl_root)

def main():
    vecs=json.load(open(sys.argv[1]))
    npass=nfail=0; comps=None
    for v in vecs:
        sig=bytes.fromhex(v['sig'])
        if len(sig)!=5777: continue  # stateless only
        got=shrincs_verify(bytes.fromhex(v['msg']),sig,bytes.fromhex(v['ctx']),bytes.fromhex(v['pubkey']))
        ok = (got==v['valid'])
        print(f"  {'OK ' if ok else 'XX '} valid={v['valid']!s:5} got={got!s:5} {v.get('comment','')[:50]}")
        if ok: npass+=1
        else: nfail+=1
    print(f"\nstateless: {npass} pass, {nfail} fail")
    sys.exit(1 if nfail else 0)

if __name__=="__main__": main()
