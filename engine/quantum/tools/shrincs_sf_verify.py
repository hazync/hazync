#!/usr/bin/env python3
# My own SHRINCS stateful verifier, from the spec (hashlib only; NOT the untrusted repo).
# Validate against the vendored shrincs_vectors.json before porting to the OpenVM guest.
import hashlib, json, sys

N=16; W_BITS=4; W=16; CHAINS=32; CHAINS_SIZE=512; CONST_SUM=240
FXMSS_HEIGHT=255; INDEX_BITS=64
SF_MIN=548; SF_MAX=4619
# address type bytes
T_WOTS_C_HASH=16; T_WOTS_C_PK=17; T_FXMSS_TREE=18; T_WOTS_C_GRIND=22

def sha256(b): return hashlib.sha256(b).digest()
def ceildiv(a,b): return -(-a//b)

def adrs(height, index, typ, w1=0, w2=0, w3=0):
    return bytes([height]) + index.to_bytes(8,'big') + bytes([typ]) \
         + w1.to_bytes(4,'big') + w2.to_bytes(4,'big') + w3.to_bytes(4,'big')  # 22 bytes

def th(pk_seed, a, m):  # tweakable hash: sha256(pk_seed || zeros48 || ADRS || M)[:16]
    return sha256(pk_seed + b'\x00'*48 + a + m)[:16]

def F(pk_seed, height, index, chain_i, hash_j, m16):
    return th(pk_seed, adrs(height,index,T_WOTS_C_HASH,0,chain_i,hash_j), m16)

def H(pk_seed, height, index, m32):
    return th(pk_seed, adrs(height,index,T_FXMSS_TREE), m32)

def T_sf(pk_seed, height, index, m512):
    return th(pk_seed, adrs(height,index,T_WOTS_C_PK), m512)

def H_grind(pk_seed, height, index, digest32, counter):
    a10 = adrs(height,index,T_WOTS_C_GRIND)[:10]
    return sha256(pk_seed + b'\x00'*48 + a10 + digest32 + b'\x00'*8 + counter.to_bytes(2,'big'))[:16]

def H_msg_sf(R, pk_seed, sf_root, leaf_height, leaf_index, M):
    leaf = bytes([leaf_height]) + leaf_index.to_bytes(8,'big')
    inner = sha256(R + pk_seed + sf_root + leaf + M)
    return sha256(R + pk_seed + inner + leaf)

def base_2b_nibbles(hashed16):  # 32 nibbles, MSB-first
    out=[]
    for byte in hashed16:
        out.append(byte>>4); out.append(byte&0xf)
    return out

def wots_c_map_digest(pk_seed, digest, height, index, counter):
    hashed = H_grind(pk_seed, height, index, digest, counter)
    idx = base_2b_nibbles(hashed)
    return idx if sum(idx)==CONST_SUM else None

def wots_c_pubkey_from_sig(wots_sig, digest, pk_seed, leaf_height, leaf_index):
    counter = int.from_bytes(wots_sig[0:2],'big')
    idx = wots_c_map_digest(pk_seed, digest, leaf_height, leaf_index, counter)
    if idx is None: return None
    pk=b''
    for i in range(CHAINS):
        node = wots_sig[2+i*16:2+(i+1)*16]
        for j in range(idx[i], W-1):  # start..15
            node = F(pk_seed, leaf_height, leaf_index, i, j, node)
        pk += node
    return T_sf(pk_seed, leaf_height, leaf_index, pk)

def fxmss_pubkey_from_sig(leaf_index, leaf_height, fxmss_sig, digest, pk_seed):
    wots_sig = fxmss_sig[0:2+CHAINS_SIZE]
    xmss_auth = fxmss_sig[2+CHAINS_SIZE:]
    leaf_depth = FXMSS_HEIGHT - leaf_height
    if len(xmss_auth) != leaf_depth*16: return None
    node = wots_c_pubkey_from_sig(wots_sig, digest, pk_seed, leaf_height, leaf_index)
    if node is None: return None
    for level in range(leaf_depth):
        ancestor = leaf_index >> level
        ph = (leaf_height + level + 1) & 0xff
        sibling = xmss_auth[level*16:(level+1)*16]
        m = (node+sibling) if ancestor%2==0 else (sibling+node)
        node = H(pk_seed, ph, ancestor>>1, m)
    return node

def shrincs_verify(message, signature, ctx, pubkey):
    if len(pubkey)!=48: return False
    pk_seed, sl_root, sf_root = pubkey[0:16], pubkey[16:32], pubkey[32:48]
    if len(signature)==0: return False
    indicator = signature[0]
    if indicator==FXMSS_HEIGHT:
        return None  # stateless: not implemented here (ported separately)
    if not (0 <= indicator < FXMSS_HEIGHT): return False
    if not (SF_MIN <= len(signature) <= SF_MAX): return False
    R = signature[1:17]
    leaf_height = indicator
    leaf_depth = FXMSS_HEIGHT - leaf_height
    lis = ceildiv(min(leaf_depth, INDEX_BITS), 8)
    leaf_index = int.from_bytes(signature[17:17+lis],'big')
    if leaf_depth < INDEX_BITS and leaf_index >= (1<<leaf_depth): return False
    fxmss_sig = signature[17+lis:]
    if len(fxmss_sig) != 2+CHAINS_SIZE+leaf_depth*16: return False
    bound = bytes([0]) + bytes([len(ctx)]) + ctx + sl_root + message
    digest = H_msg_sf(R, pk_seed, sf_root, leaf_height, leaf_index, bound)
    root = fxmss_pubkey_from_sig(leaf_index, leaf_height, fxmss_sig, digest, pk_seed)
    if root is None: return False
    return root == sf_root

def main():
    vecs = json.load(open(sys.argv[1]))
    npass=nfail=nskip=0
    for i,v in enumerate(vecs):
        sig = bytes.fromhex(v['sig'])
        if sig[0]==FXMSS_HEIGHT:  # stateless, skip here
            nskip+=1; continue
        got = shrincs_verify(bytes.fromhex(v['msg']), sig, bytes.fromhex(v['ctx']), bytes.fromhex(v['pubkey']))
        exp = v['valid']
        ok = (got==exp)
        if ok: npass+=1
        else:
            nfail+=1
            print(f"  MISMATCH #{i}: got={got} exp={exp}  {v['comment']}")
    print(f"stateful: {npass} pass, {nfail} fail, {nskip} stateless-skipped (of {len(vecs)})")
    sys.exit(1 if nfail else 0)

if __name__=='__main__': main()
