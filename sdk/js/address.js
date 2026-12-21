// Bitcoin addresses to output scripts (scriptPubKey), for the Hazync library: the facts are about scripts, people
// paste addresses. Mainnet only. No dependencies; SHA-256 from Web Crypto (browsers, Node 20+).
//
//   import { toScript } from './address.js';
//   await toScript('bc1qar0srrr7xfkvy5l643lydnw9re59gtzzwf5mdq')   // '0014e8df018c7e326cc253faac7e46cdc51e68542c42'
//   await toScript('76a914…88ac')                                  // hex is taken as a script, as is (even length)
//
// P2PKH (1…), P2SH (3…), segwit v0 (bc1q…, BIP 173 bech32) and v1+ (bc1p…, BIP 350 bech32m). A wrong checksum, another
// network, or a malformed program throws: an address is never "corrected" into another script.

const B58 = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz';
const B32 = 'qpzry9x8gf2tvdw0s3jn54khce6mua7l';
const hex = (b) => Array.from(b, (x) => x.toString(16).padStart(2, '0')).join('');

async function sha256(b) { return new Uint8Array(await globalThis.crypto.subtle.digest('SHA-256', b)); }

async function base58check(s) {
  let n = 0n;
  for (const c of s) {
    const i = B58.indexOf(c);
    if (i < 0) throw new Error(`not a base58 character: ${c}`);
    n = n * 58n + BigInt(i);
  }
  const body = [];
  while (n > 0n) { body.unshift(Number(n & 0xffn)); n >>= 8n; }
  for (const c of s) { if (c !== '1') break; body.unshift(0); }   // each leading '1' is a leading zero byte
  const b = Uint8Array.from(body);
  if (b.length < 5) throw new Error('too short for a base58check address');
  const data = b.slice(0, -4);
  const sum = (await sha256(await sha256(data))).slice(0, 4);
  if (hex(sum) !== hex(b.slice(-4))) throw new Error('the address checksum is wrong');
  return data;
}

function polymod(values) {
  const G = [0x3b6a57b2, 0x26508e6d, 0x1ea119fa, 0x3d4233dd, 0x2a1462b3];
  let chk = 1;
  for (const v of values) {
    const top = chk >>> 25;
    chk = ((chk & 0x1ffffff) << 5) ^ v;
    for (let i = 0; i < 5; i++) if ((top >>> i) & 1) chk ^= G[i];
  }
  return chk >>> 0;
}

function bech32Decode(s) {
  if (s !== s.toLowerCase() && s !== s.toUpperCase()) throw new Error('an address in mixed case');
  s = s.toLowerCase();
  const pos = s.lastIndexOf('1');
  if (pos < 1 || pos + 7 > s.length || s.length > 90) throw new Error('not a bech32 address');
  const hrp = s.slice(0, pos);
  const data = [];
  for (const c of s.slice(pos + 1)) {
    const i = B32.indexOf(c);
    if (i < 0) throw new Error(`not a bech32 character: ${c}`);
    data.push(i);
  }
  const exp = [...[...hrp].map((c) => c.charCodeAt(0) >> 5), 0, ...[...hrp].map((c) => c.charCodeAt(0) & 31)];
  const c = polymod([...exp, ...data]);
  const variant = c === 1 ? 'bech32' : c === 0x2bc830a3 ? 'bech32m' : null;
  if (!variant) throw new Error('the address checksum is wrong');
  return { hrp, data: data.slice(0, -6), variant };
}

function from5(data) {          // 5-bit groups to bytes, no padding allowed beyond 4 zero bits (BIP 173)
  let acc = 0, bits = 0; const out = [];
  for (const v of data) {
    acc = (acc << 5) | v; bits += 5;
    while (bits >= 8) { bits -= 8; out.push((acc >> bits) & 0xff); }
  }
  if (bits >= 5 || ((acc << (8 - bits)) & 0xff)) throw new Error('the address has bad padding');
  return Uint8Array.from(out);
}

/** The output script (lowercase hex) an address pays to, or a hex script given as is. Throws on anything else. */
export async function toScript(input) {
  const s = String(input).trim();
  if (/^([0-9a-fA-F]{2})+$/.test(s) && !/^(bc1|1|3)/i.test(s)) return s.toLowerCase();   // a script in hex
  if (/^bc1/i.test(s)) {
    const { hrp, data, variant } = bech32Decode(s);
    if (hrp !== 'bc') throw new Error(`not a mainnet address (${hrp})`);
    const ver = data[0];
    const prog = from5(data.slice(1));
    if (ver > 16 || prog.length < 2 || prog.length > 40) throw new Error('not a valid witness program');
    if (ver === 0 && variant !== 'bech32') throw new Error('a version 0 address must use bech32, not bech32m');
    if (ver !== 0 && variant !== 'bech32m') throw new Error('a version 1+ address must use bech32m (BIP 350)');
    if (ver === 0 && prog.length !== 20 && prog.length !== 32) throw new Error('a version 0 program is 20 or 32 bytes');
    const op = ver === 0 ? 0 : 0x50 + ver;
    return hex([op, prog.length]) + hex(prog);
  }
  if (/^[13]/.test(s)) {
    const d = await base58check(s);
    if (d.length !== 21) throw new Error('not a 20-byte hash address');
    if (d[0] === 0x00) return `76a914${hex(d.slice(1))}88ac`;    // P2PKH
    if (d[0] === 0x05) return `a914${hex(d.slice(1))}87`;        // P2SH
    throw new Error('not a mainnet address');
  }
  throw new Error('not a Bitcoin mainnet address or a hex script');
}
