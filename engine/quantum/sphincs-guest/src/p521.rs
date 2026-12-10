//! P-521 Schnorr (BIP340-over-P-521) signature VERIFICATION, no_std, for OpenVM.
//!
//! The 0xc4/ECC and hybrid P2MR leaves use this. P-521 has NO zkVM precompile, so the field
//! (mod 2^521-1, a Mersenne prime) and curve arithmetic are software, and the challenge hash is
//! software SHA-512. Affine coordinates, mirroring SHRINCSnet's reference so it validates against
//! their vectors. Verify only.
use alloc::vec::Vec;

// ---------- field: 9 x u64 limbs, little-endian, value < P = 2^521 - 1 ----------
type Fe = [u64; 9];
const MASK9: u64 = 0x1FF;

fn p() -> Fe { [0xFFFFFFFFFFFFFFFF,0xFFFFFFFFFFFFFFFF,0xFFFFFFFFFFFFFFFF,0xFFFFFFFFFFFFFFFF,0xFFFFFFFFFFFFFFFF,0xFFFFFFFFFFFFFFFF,0xFFFFFFFFFFFFFFFF,0xFFFFFFFFFFFFFFFF,0x1FF] }

fn fe_zero() -> Fe { [0;9] }
fn is_zero(a:&Fe)->bool{ a.iter().all(|&x|x==0) }
fn fe_cmp(a:&Fe,b:&Fe)->core::cmp::Ordering{
    for i in (0..9).rev(){ if a[i]!=b[i]{ return a[i].cmp(&b[i]); } }
    core::cmp::Ordering::Equal
}
fn cond_sub_p(a:&mut Fe){
    let pp=p();
    if fe_cmp(a,&pp)!=core::cmp::Ordering::Less {
        let mut borrow=0u128;
        for i in 0..9{
            let t=(a[i] as u128).wrapping_sub(pp[i] as u128).wrapping_sub(borrow);
            a[i]=t as u64;
            borrow=(t>>127)&1;
        }
    }
}
fn add9(a:&Fe,b:&Fe)->( [u64;9], u64){
    let mut r=[0u64;9]; let mut c=0u128;
    for i in 0..9{ let t=a[i] as u128 + b[i] as u128 + c; r[i]=t as u64; c=t>>64; }
    (r,c as u64)
}
fn fe_add(a:&Fe,b:&Fe)->Fe{
    let (mut r,carry)=add9(a,b);
    // fold carry (bit 576) and bits >=521 of r
    // r may be up to 2^522; split at 521
    reduce_two_limb(&mut r, carry);
    r
}
fn fe_sub(a:&Fe,b:&Fe)->Fe{
    // a - b mod P
    let mut r=[0u64;9]; let mut borrow=0i128;
    for i in 0..9{
        let t=a[i] as i128 - b[i] as i128 - borrow;
        if t<0 { r[i]=(t + (1i128<<64)) as u64; borrow=1; } else { r[i]=t as u64; borrow=0; }
    }
    if borrow!=0 { // negative: add P
        let pp=p(); let (s,_)=add9(&r,&pp); r=s;
    }
    r
}
// reduce a 9-limb value with an extra high word `hi` (bits 576..) that is small (0/1 from add carry)
fn reduce_two_limb(r:&mut [u64;9], hi_carry:u64){
    // value = r + hi_carry*2^576. 2^576 = 2^(521+55) => 2^576 mod P = 2^55 (since 2^521=1).
    // fold bits >=521 of r plus hi_carry contribution.
    let top = r[8] >> 9;                 // bits 521..575 within r
    r[8] &= MASK9;
    let fold = top | (hi_carry << 55);   // these are the >=521 bits, times 2^521 == *1
    // add fold at bit 0
    let mut c=fold as u128;
    for i in 0..9{ let t=r[i] as u128 + c; r[i]=t as u64; c=t>>64; if c==0 {break;} }
    // possible one more tiny overflow into bit521
    let top2=r[8]>>9; r[8]&=MASK9;
    if top2!=0 { let mut c=top2 as u128; for i in 0..9{ let t=r[i] as u128 + c; r[i]=t as u64; c=t>>64; if c==0{break;} } }
    cond_sub_p(r);
}
fn fe_mul(a:&Fe,b:&Fe)->Fe{
    let mut prod=[0u128;18];
    for i in 0..9{
        let mut carry=0u128;
        for j in 0..9{
            let t=prod[i+j] + (a[i] as u128)*(b[j] as u128) + carry;
            prod[i+j]=t & 0xFFFFFFFFFFFFFFFF;
            carry=t>>64;
        }
        prod[i+9]+=carry;
    }
    let mut w=[0u64;18];
    for i in 0..18{ w[i]=prod[i] as u64; }
    reduce_wide(&w)
}
fn reduce_wide(w:&[u64;18])->Fe{
    // lo = w & (2^521-1): limbs 0..7 full, limb8 low 9 bits
    let mut lo=[0u64;9];
    for i in 0..8{ lo[i]=w[i]; }
    lo[8]=w[8]&MASK9;
    // hi = w >> 521 : hi[i] = (w[8+i]>>9) | (w[9+i]<<55)
    let mut hi=[0u64;9];
    for i in 0..9{
        let a=w[8+i];
        let b=if 9+i<18 { w[9+i] } else {0};
        hi[i]=(a>>9) | (b<<55);
    }
    // r1 = lo + hi
    let (mut r,carry)=add9(&lo,&hi);
    reduce_two_limb(&mut r,carry);
    r
}
fn fe_sqr(a:&Fe)->Fe{ fe_mul(a,a) }
fn fe_pow(a:&Fe, exp:&[u64;9])->Fe{
    // square-and-multiply, MSB first, exp up to 521 bits
    let mut r=[0u64;9]; r[0]=1;
    let mut started=false;
    for i in (0..9).rev(){
        for b in (0..64).rev(){
            if started { r=fe_sqr(&r); }
            if (exp[i]>>b)&1==1 {
                if !started { started=true; r=*a; }
                else { r=fe_mul(&r,a); }
            }
        }
    }
    r
}
fn fe_inv(a:&Fe)->Fe{
    // a^(P-2) mod P ; P-2 = p() with limb0 -= 2
    let mut e=p(); e[0]=e[0].wrapping_sub(2);
    fe_pow(a,&e)
}

// ---------- scalars: 9 x u64, plain integers (not reduced mod P) ----------
fn scalar_bitlen(k:&[u64;9])->usize{
    for i in (0..9).rev(){ if k[i]!=0 { return i*64 + (64 - k[i].leading_zeros() as usize); } }
    0
}
fn scalar_bit(k:&[u64;9], b:usize)->u64{ (k[b/64] >> (b%64)) & 1 }
fn scalar_sub(a:&[u64;9], b:&[u64;9])->[u64;9]{
    let mut r=[0u64;9]; let mut borrow=0i128;
    for i in 0..9{ let t=a[i] as i128 - b[i] as i128 - borrow;
        if t<0 { r[i]=(t+(1i128<<64)) as u64; borrow=1;} else { r[i]=t as u64; borrow=0;} }
    r
}
fn scalar_cmp(a:&[u64;9],b:&[u64;9])->core::cmp::Ordering{ fe_cmp(a,b) }

fn order()->[u64;9]{
    // ORDER (big-endian hex in spec) -> little-endian u64 limbs
    [0xbb6fb71e91386409,0x3bb5c9b8899c47ae,0x7fcc0148f709a5d0,0x51868783bf2f966b,
     0xfffffffffffffffa,0xffffffffffffffff,0xffffffffffffffff,0xffffffffffffffff,0x00000000000001ff]
}
fn gx()->Fe{ be_to_limbs(&hexc(&[0x00,0xc6,0x85,0x8e,0x06,0xb7,0x04,0x04,0xe9,0xcd,0x9e,0x3e,0xcb,0x66,0x23,0x95,0xb4,0x42,0x9c,0x64,0x81,0x39,0x05,0x3f,0xb5,0x21,0xf8,0x28,0xaf,0x60,0x6b,0x4d,0x3d,0xba,0xa1,0x4b,0x5e,0x77,0xef,0xe7,0x59,0x28,0xfe,0x1d,0xc1,0x27,0xa2,0xff,0xa8,0xde,0x33,0x48,0xb3,0xc1,0x85,0x6a,0x42,0x9b,0xf9,0x7e,0x7e,0x31,0xc2,0xe5,0xbd,0x66])) }
fn gy()->Fe{ be_to_limbs(&hexc(&[0x01,0x18,0x39,0x29,0x6a,0x78,0x9a,0x3b,0xc0,0x04,0x5c,0x8a,0x5f,0xb4,0x2c,0x7d,0x1b,0xd9,0x98,0xf5,0x44,0x49,0x57,0x9b,0x44,0x68,0x17,0xaf,0xbd,0x17,0x27,0x3e,0x66,0x2c,0x97,0xee,0x72,0x99,0x5e,0xf4,0x26,0x40,0xc5,0x50,0xb9,0x01,0x3f,0xad,0x07,0x61,0x35,0x3c,0x70,0x86,0xa2,0x72,0xc2,0x40,0x88,0xbe,0x94,0x76,0x9f,0xd1,0x66,0x50])) }
fn b_coef()->Fe{ be_to_limbs(&hexc(&[0x00,0x51,0x95,0x3e,0xb9,0x61,0x8e,0x1c,0x9a,0x1f,0x92,0x9a,0x21,0xa0,0xb6,0x85,0x40,0xee,0xa2,0xda,0x72,0x5b,0x99,0xb3,0x15,0xf3,0xb8,0xb4,0x89,0x91,0x8e,0xf1,0x09,0xe1,0x56,0x19,0x39,0x51,0xec,0x7e,0x93,0x7b,0x16,0x52,0xc0,0xbd,0x3b,0xb1,0xbf,0x07,0x35,0x73,0xdf,0x88,0x3d,0x2c,0x34,0xf1,0xef,0x45,0x1f,0xd4,0x6b,0x50,0x3f,0x00])) }

fn hexc(b:&[u8])->Vec<u8>{ b.to_vec() }
fn be_to_limbs(bytes:&[u8])->Fe{
    // big-endian bytes -> little-endian u64 limbs (value < 2^576)
    let mut r=[0u64;9];
    for (k,&byte) in bytes.iter().rev().enumerate(){
        r[k/8] |= (byte as u64) << ((k%8)*8);
    }
    r
}

// ---------- curve, Jacobian projective (one inverse per verify, not per add) ----------
// y^2 = x^3 - 3x + B over F_p. Point (X,Y,Z) = affine (X/Z^2, Y/Z^3); Z==0 is infinity.
fn three()->Fe{ let mut t=fe_zero(); t[0]=3; t }
fn four()->Fe{ let mut t=fe_zero(); t[0]=4; t }
fn eight()->Fe{ let mut t=fe_zero(); t[0]=8; t }
fn one()->Fe{ let mut t=fe_zero(); t[0]=1; t }

#[derive(Clone)]
struct JPt{ x:Fe, y:Fe, z:Fe }
fn jinf()->JPt{ JPt{x:one(),y:one(),z:fe_zero()} }

// dbl-2001-b (a = -3)
fn jdbl(p:&JPt)->JPt{
    if is_zero(&p.z){ return jinf(); }
    let delta=fe_sqr(&p.z);
    let gamma=fe_sqr(&p.y);
    let beta=fe_mul(&p.x,&gamma);
    let alpha=fe_mul(&three(),&fe_mul(&fe_sub(&p.x,&delta),&fe_add(&p.x,&delta)));
    let x3=fe_sub(&fe_sqr(&alpha),&fe_mul(&eight(),&beta));
    let z3=fe_sub(&fe_sub(&fe_sqr(&fe_add(&p.y,&p.z)),&gamma),&delta);
    let y3=fe_sub(&fe_mul(&alpha,&fe_sub(&fe_mul(&four(),&beta),&x3)),&fe_mul(&eight(),&fe_sqr(&gamma)));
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
    if is_zero(&h){
        if fe_cmp(&s1,&s2)==core::cmp::Ordering::Equal { return jdbl(a); }
        return jinf();
    }
    let i=fe_sqr(&fe_add(&h,&h));
    let j=fe_mul(&h,&i);
    let s2s1=fe_sub(&s2,&s1);
    let r=fe_add(&s2s1,&s2s1);
    let v=fe_mul(&u1,&i);
    let x3=fe_sub(&fe_sub(&fe_sqr(&r),&j),&fe_add(&v,&v));
    let y3=fe_sub(&fe_mul(&r,&fe_sub(&v,&x3)),&fe_mul(&fe_add(&s1,&s1),&j));
    let z3=fe_mul(&fe_sub(&fe_sub(&fe_sqr(&fe_add(&a.z,&b.z)),&z1z1),&z2z2),&h);
    JPt{x:x3,y:y3,z:z3}
}
fn jmul(k:&[u64;9], a:&JPt)->JPt{
    let mut r=jinf();
    let n=scalar_bitlen(k);
    for i in (0..n).rev(){
        r=jdbl(&r);
        if scalar_bit(k,i)==1 { r=jadd(&r,a); }
    }
    r
}
fn to_affine(p:&JPt)->Option<(Fe,Fe)>{
    if is_zero(&p.z){ return None; }
    let zinv=fe_inv(&p.z);
    let zinv2=fe_sqr(&zinv);
    Some((fe_mul(&p.x,&zinv2), fe_mul(&p.y,&fe_mul(&zinv2,&zinv))))
}
fn lift_x(x:&Fe)->Option<(Fe,Fe)>{
    let pp=p();
    if fe_cmp(x,&pp)!=core::cmp::Ordering::Less { return None; }
    // c = x^3 - 3x + B
    let x3=fe_mul(&fe_sqr(x),x);
    let c=fe_add(&fe_sub(&x3,&fe_mul(&three(),x)),&b_coef());
    // y = c^((P+1)/4) = c^(2^519) = square c 519 times
    let mut y=c;
    for _ in 0..519 { y=fe_sqr(&y); }
    if fe_cmp(&fe_sqr(&y),&c)!=core::cmp::Ordering::Equal { return None; }
    if y[0]&1==0 { Some((*x,y)) } else { Some((*x,fe_sub(&pp,&y))) }
}

// ---------- SHA-512 (software) ----------
const K512:[u64;80]=[
0x428a2f98d728ae22,0x7137449123ef65cd,0xb5c0fbcfec4d3b2f,0xe9b5dba58189dbbc,0x3956c25bf348b538,0x59f111f1b605d019,0x923f82a4af194f9b,0xab1c5ed5da6d8118,
0xd807aa98a3030242,0x12835b0145706fbe,0x243185be4ee4b28c,0x550c7dc3d5ffb4e2,0x72be5d74f27b896f,0x80deb1fe3b1696b1,0x9bdc06a725c71235,0xc19bf174cf692694,
0xe49b69c19ef14ad2,0xefbe4786384f25e3,0x0fc19dc68b8cd5b5,0x240ca1cc77ac9c65,0x2de92c6f592b0275,0x4a7484aa6ea6e483,0x5cb0a9dcbd41fbd4,0x76f988da831153b5,
0x983e5152ee66dfab,0xa831c66d2db43210,0xb00327c898fb213f,0xbf597fc7beef0ee4,0xc6e00bf33da88fc2,0xd5a79147930aa725,0x06ca6351e003826f,0x142929670a0e6e70,
0x27b70a8546d22ffc,0x2e1b21385c26c926,0x4d2c6dfc5ac42aed,0x53380d139d95b3df,0x650a73548baf63de,0x766a0abb3c77b2a8,0x81c2c92e47edaee6,0x92722c851482353b,
0xa2bfe8a14cf10364,0xa81a664bbc423001,0xc24b8b70d0f89791,0xc76c51a30654be30,0xd192e819d6ef5218,0xd69906245565a910,0xf40e35855771202a,0x106aa07032bbd1b8,
0x19a4c116b8d2d0c8,0x1e376c085141ab53,0x2748774cdf8eeb99,0x34b0bcb5e19b48a8,0x391c0cb3c5c95a63,0x4ed8aa4ae3418acb,0x5b9cca4f7763e373,0x682e6ff3d6b2b8a3,
0x748f82ee5defb2fc,0x78a5636f43172f60,0x84c87814a1f0ab72,0x8cc702081a6439ec,0x90befffa23631e28,0xa4506cebde82bde9,0xbef9a3f7b2c67915,0xc67178f2e372532b,
0xca273eceea26619c,0xd186b8c721c0c207,0xeada7dd6cde0eb1e,0xf57d4f7fee6ed178,0x06f067aa72176fba,0x0a637dc5a2c898a6,0x113f9804bef90dae,0x1b710b35131c471b,
0x28db77f523047d84,0x32caab7b40c72493,0x3c9ebe0a15c9bebc,0x431d67c49c100d4c,0x4cc5d4becb3e42b6,0x597f299cfc657e2a,0x5fcb6fab3ad6faec,0x6c44198c4a475817];
fn sha512(msg:&[u8])->[u8;64]{
    let mut h:[u64;8]=[0x6a09e667f3bcc908,0xbb67ae8584caa73b,0x3c6ef372fe94f82b,0xa54ff53a5f1d36f1,0x510e527fade682d1,0x9b05688c2b3e6c1f,0x1f83d9abfb41bd6b,0x5be0cd19137e2179];
    let ml=(msg.len() as u128)*8;
    let mut data=msg.to_vec();
    data.push(0x80);
    while data.len()%128!=112 { data.push(0); }
    data.extend_from_slice(&ml.to_be_bytes());
    for chunk in data.chunks(128){
        let mut w=[0u64;80];
        for i in 0..16{ let mut v=0u64; for j in 0..8{ v=(v<<8)|chunk[i*8+j] as u64; } w[i]=v; }
        for i in 16..80{
            let s0=w[i-15].rotate_right(1)^w[i-15].rotate_right(8)^(w[i-15]>>7);
            let s1=w[i-2].rotate_right(19)^w[i-2].rotate_right(61)^(w[i-2]>>6);
            w[i]=w[i-16].wrapping_add(s0).wrapping_add(w[i-7]).wrapping_add(s1);
        }
        let mut a=h[0];let mut b=h[1];let mut c=h[2];let mut d=h[3];
        let mut e=h[4];let mut f=h[5];let mut g=h[6];let mut hh=h[7];
        for i in 0..80{
            let s1=e.rotate_right(14)^e.rotate_right(18)^e.rotate_right(41);
            let ch=(e&f)^((!e)&g);
            let t1=hh.wrapping_add(s1).wrapping_add(ch).wrapping_add(K512[i]).wrapping_add(w[i]);
            let s0=a.rotate_right(28)^a.rotate_right(34)^a.rotate_right(39);
            let maj=(a&b)^(a&c)^(b&c);
            let t2=s0.wrapping_add(maj);
            hh=g;g=f;f=e;e=d.wrapping_add(t1);d=c;c=b;b=a;a=t1.wrapping_add(t2);
        }
        h[0]=h[0].wrapping_add(a);h[1]=h[1].wrapping_add(b);h[2]=h[2].wrapping_add(c);h[3]=h[3].wrapping_add(d);
        h[4]=h[4].wrapping_add(e);h[5]=h[5].wrapping_add(f);h[6]=h[6].wrapping_add(g);h[7]=h[7].wrapping_add(hh);
    }
    let mut out=[0u8;64];
    for i in 0..8{ out[i*8..i*8+8].copy_from_slice(&h[i].to_be_bytes()); }
    out
}
fn tagged(tag:&[u8], data:&[u8])->[u8;64]{
    let th=sha512(tag);
    let mut buf=Vec::with_capacity(128+data.len());
    buf.extend_from_slice(&th); buf.extend_from_slice(&th); buf.extend_from_slice(data);
    sha512(&buf)
}

/// Verify a P-521 Schnorr signature. pubkey=66 B x-only, sig=132 B (r||s), msg arbitrary.
pub fn verify_schnorr(pubkey:&[u8], sig:&[u8], msg:&[u8])->bool{
    if pubkey.len()!=66 || sig.len()!=132 { return false; }
    let px=be_to_limbs(pubkey);
    let (ppx,ppy)=match lift_x(&px){ Some(p)=>p, None=>return false };
    let r=be_to_limbs(&sig[0..66]);
    let s=be_to_limbs(&sig[66..132]);
    let pp=p();
    if fe_cmp(&r,&pp)!=core::cmp::Ordering::Less { return false; }
    if scalar_cmp(&s,&order())!=core::cmp::Ordering::Less { return false; }
    // e = tagged("P521Schnorr/challenge", r || pubkey || msg), full 512-bit (no reduction)
    let mut data=Vec::with_capacity(66+66+msg.len());
    data.extend_from_slice(&sig[0..66]);
    data.extend_from_slice(pubkey);
    data.extend_from_slice(msg);
    let e_bytes=tagged(b"P521Schnorr/challenge",&data);
    let e=be_to_limbs(&e_bytes);           // 64 bytes -> 512-bit scalar
    let neg_e=scalar_sub(&order(),&e);     // ORDER - e  (positive, < 2^521)
    let g_j=JPt{x:gx(),y:gy(),z:one()};
    let p_j=JPt{x:ppx,y:ppy,z:one()};
    let r_j=jadd(&jmul(&s,&g_j),&jmul(&neg_e,&p_j));
    match to_affine(&r_j){
        None=>false,
        Some((rx,ry))=>{ if ry[0]&1!=0 { false } else { fe_cmp(&rx,&r)==core::cmp::Ordering::Equal } }
    }
}
