//! secp256k1 BIP340 Schnorr VERIFICATION, no_std, SOFTWARE (no curve precompile), for OpenVM.
//!
//! Deliberately the same software Jacobian style as p521.rs, so a secp-vs-P-521 comparison isolates
//! the pure curve-size effect (256-bit vs 521-bit field) rather than one curve having an accelerator.
//! This is NOT how the production engine proves mainnet secp (that uses a batched, SHA-precompiled
//! libsecp path); it is a like-for-like control for the quantum study. Verify only.
use alloc::vec::Vec;

// field mod p = 2^256 - 2^32 - 977, 4 x u64 little-endian limbs
type Fe = [u64; 4];
const C: u128 = 0x1000003D1; // 2^32 + 977 ; 2^256 ≡ C (mod p)
fn p() -> Fe { [0xfffffffefffffc2f,0xffffffffffffffff,0xffffffffffffffff,0xffffffffffffffff] }
fn order() -> Fe { [0xbfd25e8cd0364141,0xbaaedce6af48a03b,0xfffffffffffffffe,0xffffffffffffffff] }
fn gx() -> Fe { [0x59f2815b16f81798,0x029bfcdb2dce28d9,0x55a06295ce870b07,0x79be667ef9dcbbac] }
fn gy() -> Fe { [0x9c47d08ffb10d4b8,0xfd17b448a6855419,0x5da4fbfc0e1108a8,0x483ada7726a3c465] }

fn zero() -> Fe { [0;4] }
fn one() -> Fe { [1,0,0,0] }
fn is_zero(a:&Fe)->bool{ a[0]|a[1]|a[2]|a[3]==0 }
fn cmp(a:&Fe,b:&Fe)->core::cmp::Ordering{
    for i in (0..4).rev(){ if a[i]!=b[i]{ return a[i].cmp(&b[i]); } }
    core::cmp::Ordering::Equal
}
fn sub_raw(a:&Fe,b:&Fe)->(Fe,u64){ // a-b, returns borrow
    let mut r=[0u64;4]; let mut br=0i128;
    for i in 0..4{ let t=a[i] as i128 - b[i] as i128 - br;
        if t<0 { r[i]=(t+(1i128<<64)) as u64; br=1; } else { r[i]=t as u64; br=0; } }
    (r,br as u64)
}
fn add_raw(a:&Fe,b:&Fe)->(Fe,u64){
    let mut r=[0u64;4]; let mut c=0u128;
    for i in 0..4{ let t=a[i] as u128 + b[i] as u128 + c; r[i]=t as u64; c=t>>64; }
    (r,c as u64)
}
fn cond_sub_p(a:&mut Fe){
    while cmp(a,&p())!=core::cmp::Ordering::Less { let (r,_)=sub_raw(a,&p()); *a=r; }
}
fn fe_add(a:&Fe,b:&Fe)->Fe{
    let (mut r,carry)=add_raw(a,b);
    if carry!=0 { // value = r + 2^256 ≡ r + C
        let mut c=C; for i in 0..4{ let t=r[i] as u128 + c; r[i]=t as u64; c=t>>64; if c==0{break;} }
    }
    cond_sub_p(&mut r); r
}
fn fe_sub(a:&Fe,b:&Fe)->Fe{
    let (mut r,borrow)=sub_raw(a,b);
    if borrow!=0 { // add p
        let (s,_)=add_raw(&r,&p()); r=s;
    }
    r
}
fn reduce8(w:&mut [u64;8])->Fe{
    // fold limbs 4..8 into 0..4 via 2^256 ≡ C, until top is zero
    loop{
        let hi=[w[4],w[5],w[6],w[7]];
        if hi[0]|hi[1]|hi[2]|hi[3]==0 { break; }
        w[4]=0;w[5]=0;w[6]=0;w[7]=0;
        let mut carry=0u128;
        for i in 0..4{ let t=w[i] as u128 + (hi[i] as u128)*C + carry; w[i]=t as u64; carry=t>>64; }
        let mut i=4; while carry>0 { let t=w[i] as u128 + carry; w[i]=t as u64; carry=t>>64; i+=1; }
    }
    let mut r=[w[0],w[1],w[2],w[3]];
    cond_sub_p(&mut r); r
}
fn fe_mul(a:&Fe,b:&Fe)->Fe{
    let mut prod=[0u128;8];
    for i in 0..4{
        let mut carry=0u128;
        for j in 0..4{ let t=prod[i+j] + (a[i] as u128)*(b[j] as u128) + carry; prod[i+j]=t&0xFFFFFFFFFFFFFFFF; carry=t>>64; }
        prod[i+4]+=carry;
    }
    let mut w=[0u64;8]; for i in 0..8{ w[i]=prod[i] as u64; }
    reduce8(&mut w)
}
fn fe_sqr(a:&Fe)->Fe{ fe_mul(a,a) }
fn fe_pow(a:&Fe,e:&Fe)->Fe{
    let mut r=one(); let mut started=false;
    for i in (0..4).rev(){ for b in (0..64).rev(){
        if started { r=fe_sqr(&r); }
        if (e[i]>>b)&1==1 { if !started { started=true; r=*a; } else { r=fe_mul(&r,a); } }
    }}
    r
}
fn fe_inv(a:&Fe)->Fe{ fe_pow(a,&[0xfffffffefffffc2d,0xffffffffffffffff,0xffffffffffffffff,0xffffffffffffffff]) }

// ---------- scalars mod n ----------
fn sc_cmp(a:&Fe,b:&Fe)->core::cmp::Ordering{ cmp(a,b) }
fn sc_sub(a:&Fe,b:&Fe)->Fe{ let (r,_)=sub_raw(a,b); r } // assumes a>=b
fn bitlen(k:&Fe)->usize{ for i in (0..4).rev(){ if k[i]!=0 { return i*64+(64-k[i].leading_zeros() as usize); } } 0 }
fn bit(k:&Fe,b:usize)->u64{ (k[b/64]>>(b%64))&1 }

// ---------- Jacobian curve, a = 0, b = 7 ----------
#[derive(Clone)]
struct JPt{ x:Fe, y:Fe, z:Fe }
fn jinf()->JPt{ JPt{x:one(),y:one(),z:zero()} }
fn two(a:&Fe)->Fe{ fe_add(a,a) }
// dbl-2009-l (a=0)
fn jdbl(pt:&JPt)->JPt{
    if is_zero(&pt.z){ return jinf(); }
    let a=fe_sqr(&pt.x);
    let b=fe_sqr(&pt.y);
    let c=fe_sqr(&b);
    let xb=fe_add(&pt.x,&b);
    let d=two(&fe_sub(&fe_sub(&fe_sqr(&xb),&a),&c));
    let e=fe_add(&fe_add(&a,&a),&a);        // 3A
    let f=fe_sqr(&e);
    let x3=fe_sub(&f,&two(&d));
    let y3=fe_sub(&fe_mul(&e,&fe_sub(&d,&x3)),&two(&two(&two(&c)))); // E(D-X3) - 8C
    let z3=two(&fe_mul(&pt.y,&pt.z));
    JPt{x:x3,y:y3,z:z3}
}
// add-2007-bl
fn jadd(a:&JPt,b:&JPt)->JPt{
    if is_zero(&a.z){ return b.clone(); }
    if is_zero(&b.z){ return a.clone(); }
    let z1z1=fe_sqr(&a.z);
    let z2z2=fe_sqr(&b.z);
    let u1=fe_mul(&a.x,&z2z2);
    let u2=fe_mul(&b.x,&z1z1);
    let s1=fe_mul(&fe_mul(&a.y,&b.z),&z2z2);
    let s2=fe_mul(&fe_mul(&b.y,&a.z),&z1z1);
    let h=fe_sub(&u2,&u1);
    if is_zero(&h){ if cmp(&s1,&s2)==core::cmp::Ordering::Equal { return jdbl(a); } return jinf(); }
    let i=fe_sqr(&two(&h));
    let j=fe_mul(&h,&i);
    let r=two(&fe_sub(&s2,&s1));
    let v=fe_mul(&u1,&i);
    let x3=fe_sub(&fe_sub(&fe_sqr(&r),&j),&two(&v));
    let y3=fe_sub(&fe_mul(&r,&fe_sub(&v,&x3)),&two(&fe_mul(&s1,&j)));
    let z3=fe_mul(&fe_sub(&fe_sub(&fe_sqr(&fe_add(&a.z,&b.z)),&z1z1),&z2z2),&h);
    JPt{x:x3,y:y3,z:z3}
}
fn jmul(k:&Fe,a:&JPt)->JPt{
    let mut r=jinf(); let n=bitlen(k);
    for i in (0..n).rev(){ r=jdbl(&r); if bit(k,i)==1 { r=jadd(&r,a); } }
    r
}
fn to_affine(pt:&JPt)->Option<(Fe,Fe)>{
    if is_zero(&pt.z){ return None; }
    let zi=fe_inv(&pt.z); let zi2=fe_sqr(&zi);
    Some((fe_mul(&pt.x,&zi2), fe_mul(&pt.y,&fe_mul(&zi2,&zi))))
}
fn lift_x(x:&Fe)->Option<(Fe,Fe)>{
    if cmp(x,&p())!=core::cmp::Ordering::Less { return None; }
    let mut seven=zero(); seven[0]=7;
    let c=fe_add(&fe_mul(&fe_sqr(x),x),&seven); // x^3 + 7
    let y=fe_pow(&c,&[0xffffffffbfffff0c,0xffffffffffffffff,0xffffffffffffffff,0x3fffffffffffffff]); // c^((p+1)/4)
    if cmp(&fe_sqr(&y),&c)!=core::cmp::Ordering::Equal { return None; }
    if y[0]&1==0 { Some((*x,y)) } else { Some((*x,fe_sub(&p(),&y))) }
}

fn be32(b:&[u8])->Fe{ let mut r=[0u64;4]; for k in 0..32{ r[k/8]|=(b[31-k] as u64)<<((k%8)*8); } r }

// ---------- software SHA-256 (BIP340 challenge; tiny vs the EC work, kept software for the control) ----------
const K:[u32;64]=[
0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,
0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,
0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,
0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,
0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,
0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2];
fn sha256(msg:&[u8])->[u8;32]{
    let mut h:[u32;8]=[0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19];
    let ml=(msg.len() as u64)*8;
    let mut d=msg.to_vec(); d.push(0x80);
    while d.len()%64!=56 { d.push(0); }
    d.extend_from_slice(&ml.to_be_bytes());
    for ch in d.chunks(64){
        let mut w=[0u32;64];
        for i in 0..16{ w[i]=u32::from_be_bytes([ch[i*4],ch[i*4+1],ch[i*4+2],ch[i*4+3]]); }
        for i in 16..64{
            let s0=w[i-15].rotate_right(7)^w[i-15].rotate_right(18)^(w[i-15]>>3);
            let s1=w[i-2].rotate_right(17)^w[i-2].rotate_right(19)^(w[i-2]>>10);
            w[i]=w[i-16].wrapping_add(s0).wrapping_add(w[i-7]).wrapping_add(s1);
        }
        let mut a=h[0];let mut b=h[1];let mut c=h[2];let mut dd=h[3];let mut e=h[4];let mut f=h[5];let mut g=h[6];let mut hh=h[7];
        for i in 0..64{
            let s1=e.rotate_right(6)^e.rotate_right(11)^e.rotate_right(25);
            let ch2=(e&f)^((!e)&g);
            let t1=hh.wrapping_add(s1).wrapping_add(ch2).wrapping_add(K[i]).wrapping_add(w[i]);
            let s0=a.rotate_right(2)^a.rotate_right(13)^a.rotate_right(22);
            let maj=(a&b)^(a&c)^(b&c);
            let t2=s0.wrapping_add(maj);
            hh=g;g=f;f=e;e=dd.wrapping_add(t1);dd=c;c=b;b=a;a=t1.wrapping_add(t2);
        }
        h[0]=h[0].wrapping_add(a);h[1]=h[1].wrapping_add(b);h[2]=h[2].wrapping_add(c);h[3]=h[3].wrapping_add(dd);
        h[4]=h[4].wrapping_add(e);h[5]=h[5].wrapping_add(f);h[6]=h[6].wrapping_add(g);h[7]=h[7].wrapping_add(hh);
    }
    let mut o=[0u8;32]; for i in 0..8{ o[i*4..i*4+4].copy_from_slice(&h[i].to_be_bytes()); } o
}
fn tagged(tag:&[u8],data:&[u8])->[u8;32]{
    let t=sha256(tag);
    let mut buf=Vec::with_capacity(64+data.len());
    buf.extend_from_slice(&t); buf.extend_from_slice(&t); buf.extend_from_slice(data);
    sha256(&buf)
}

/// BIP340 Schnorr verify. px = 32 B x-only pubkey, sig = 64 B (r||s), msg arbitrary.
pub fn verify_bip340(px:&[u8], sig:&[u8], msg:&[u8])->bool{
    if px.len()!=32 || sig.len()!=64 { return false; }
    let (ppx,ppy)=match lift_x(&be32(px)){ Some(p)=>p, None=>return false };
    let r=be32(&sig[0..32]);
    let s=be32(&sig[32..64]);
    if cmp(&r,&p())!=core::cmp::Ordering::Less { return false; }
    if sc_cmp(&s,&order())!=core::cmp::Ordering::Less { return false; }
    // e = int(tagged("BIP0340/challenge", r||px||msg)) mod n
    let mut data=Vec::with_capacity(32+32+msg.len());
    data.extend_from_slice(&sig[0..32]); data.extend_from_slice(px); data.extend_from_slice(msg);
    let mut e=be32(&tagged(b"BIP0340/challenge",&data));
    if sc_cmp(&e,&order())!=core::cmp::Ordering::Less { e=sc_sub(&e,&order()); } // e_full < 2^256 < 2n
    let neg_e=sc_sub(&order(),&e);
    let g_j=JPt{x:gx(),y:gy(),z:one()};
    let p_j=JPt{x:ppx,y:ppy,z:one()};
    let rj=jadd(&jmul(&s,&g_j),&jmul(&neg_e,&p_j));
    match to_affine(&rj){
        None=>false,
        Some((rx,ry))=>{ if ry[0]&1!=0 { false } else { cmp(&rx,&r)==core::cmp::Ordering::Equal } }
    }
}
