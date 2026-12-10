extern crate alloc;
use sha2::Digest;
pub fn sha256(b:&[u8])->[u8;32]{ let mut h=sha2::Sha256::new(); h.update(b); h.finalize().into() }
#[path="../../../../sphincs-guest/src/shrincs.rs"] mod shrincs;
#[path="../../../../sphincs-guest/src/shrincs_sl.rs"] mod shrincs_sl;
fn hx(s:&str)->Vec<u8>{ (0..s.len()).step_by(2).map(|i| u8::from_str_radix(&s[i..i+2],16).unwrap()).collect() }
fn main(){
  // stdin: one line per vector: "pk msg ctx sig" (hex; '-' = empty)
  use std::io::BufRead;
  for l in std::io::stdin().lock().lines(){
    let l=l.unwrap(); let f:Vec<Vec<u8>>=l.split(' ').map(|x| if x=="-" {vec![]} else {hx(x)}).collect();
    let (pk,msg,ctx,sig)=(&f[0],&f[1],&f[2],&f[3]);
    let ok = if !sig.is_empty() && sig[0]==255 { shrincs_sl::verify_stateless(pk,msg,ctx,sig) } else { shrincs::verify_stateful(pk,msg,ctx,sig) };
    println!("{}", ok as u8);
  }
}
