// node test-statement.mjs <zapp-statement.wasm> <statement.json> <purpose> <nonce>: the balance
// statement through the zAPP's WASM module, against the engine chain's proof of mainnet 1..200 (swiftsync-verify/vectors,
// engine proofs only since 27.11.2026), with the right and wrong challenge.
// The statement comes from ../test_statement.sh's flow (zync-statement draft + sign). Exit 1 on any
// unexpected verdict. 1..200 is below the minimum work, so the best verdict is demo.
import fs from 'node:fs';
import { loadStatementVerifier } from './zapp-statement.js';
const [wasm, stFile, purpose, nonce] = process.argv.slice(2);
const v = await loadStatementVerifier(fs.readFileSync(wasm));
const dir = new URL('../../../swiftsync-verify/vectors/', import.meta.url).pathname;
const receipt = fs.readFileSync(dir + 'mainnet_1_200_engine.hze');
const statement = JSON.parse(fs.readFileSync(stFile, 'utf8'));
const expect = '200:000000008f1a7008320c16b8402b7f11e82951f44ca2663caf6860ab2eeef320';
const E = new URL('../../../swiftsync-verify/tests/data/engine200/', import.meta.url).pathname;
const vk = new Uint8Array(fs.readFileSync(dir + 'mainnet_1_200_engine.vk'));
const pin = new Uint8Array(Buffer.from(fs.readFileSync(E + 'vk.sha256', 'utf8').trim(), 'hex'));
const base = { network: 'mainnet', imageHex: fs.readFileSync(dir + 'mainnet_1_200_engine.image_id', 'utf8').trim(), vk, pin, receipt, expect };
const cases = [
  // a statement that holds under a verdict other than CURRENT says so first (29.11.2026: ok only under CURRENT)
  ['holds (from-genesis: below minimum work)', { statement, purpose, nonce }, 'from-genesis', /^NOT CURRENT: holds at block 200 [^]*statement: .* script\(s\).*age is NOT checked/],
  ['another purpose', { statement, purpose: 'other', nonce }, 'fail', /purpose .* is not the one asked for/],
  ['another nonce', { statement, purpose, nonce: 'other' }, 'fail', /nonce .* is not the one asked for/],
  ['tampered total', { statement: { ...statement, total: statement.total + 1 }, purpose, nonce }, 'fail', /facts sum to/],
  ['wrong height', { statement: { ...statement, height: 199 }, purpose, nonce }, 'fail', /about block 199/],
  ['another tip expected', { statement, purpose, nonce, expect: '200:' + '0'.repeat(64) }, 'fail', /core check failed/],
  // the tip source's grammar (28.11.2026): under DEMO a tip in the source's chain leaves demo, a chain ending below is fail
  ['the tip 12 blocks behind yours', { statement, purpose, nonce, expect: expect + '@212' }, 'from-genesis', /^NOT CURRENT: holds at block 200 [^]*statement: .* script\(s\)/],
  ['a chain ending at 199', { statement, purpose, nonce, expect: '@199' }, 'fail', /core check failed/],
  ['age checked (6 behind, 6 allowed)', { statement, purpose, nonce, maxAge: 6, tipHeight: 206 }, 'from-genesis', /6 block\(s\) behind the network's tip 206/],
  ['too old (7 behind, 6 allowed)', { statement, purpose, nonce, maxAge: 6, tipHeight: 207 }, 'fail', /7 blocks behind/],
  ['max age without a tip', { statement, purpose, nonce, maxAge: 6 }, 'fail', /without the network's tip/],
  // the age from the tip expect states (review round 5): @206 alone bounds it; a tipHeight that disagrees is refused
  ['age from expect (@206, 6 allowed)', { statement, purpose, nonce, expect: expect + '@206', maxAge: 6 }, 'from-genesis', /6 block\(s\) behind the network's tip 206/],
  ['too old by expect (@207, 6 allowed)', { statement, purpose, nonce, expect: expect + '@207', maxAge: 6 }, 'fail', /7 blocks behind/],
  ['tipHeight disagrees with expect', { statement, purpose, nonce, expect: expect + '@300', maxAge: 6, tipHeight: 205 }, 'fail', /disagrees with expect's tip 300/],
  ['a purpose with a trailing space', { statement: { ...statement, purpose: statement.purpose + ' ' }, purpose: purpose + ' ', nonce }, 'fail', /leading or trailing/],
  ['another image id', { statement, purpose, nonce, imageHex: 'ab'.repeat(32) }, 'fail', /core check failed/],
  ['a key not the pinned one', { statement, purpose, nonce, vk: new Uint8Array(fs.readFileSync(dir + 'mainnet_1_200_engine_key_flipped.vk')) }, 'fail', /pinned key/],
  // the published core image (since the freeze, 01.12.2026): no id or key, or its id alone, takes the built-in key;
  // another id with no key of its own is refused
  ['the published image, nothing given', { statement, purpose, nonce, imageHex: undefined, vk: undefined, pin: undefined }, 'from-genesis', /^NOT CURRENT: holds at block 200 /],
  ['the published id alone', { statement, purpose, nonce, vk: undefined, pin: undefined }, 'from-genesis', /^NOT CURRENT: holds at block 200 /],
  ['another id, no key', { statement, purpose, nonce, imageHex: 'ab'.repeat(32), vk: undefined, pin: undefined }, 'fail', /not a published one/],
  ['swapped signatures', { statement: { ...statement, entries: statement.entries.map((e, i, a) => ({ ...e, signature: a[(i + 1) % a.length].signature })) }, purpose, nonce }, 'fail', /BIP-322|P2PK/],
];
let bad = 0;
for (const [name, args, want, why] of cases) {
  const r = v.verifyStatement({ ...base, ...args });
  // a statement's ok is true only under CURRENT: none of these is CURRENT (the 1..200 chain is below minimum work)
  const ok = r.verdict === want && why.test(r.statement?.what ?? '') && r.statement?.ok !== true;
  bad += !ok;
  console.log(`${ok ? 'PASS' : 'WRONG'}  ${name.padEnd(34)} ${r.verdict} (want ${want}): ${r.statement?.what ?? r.checks?.[0]?.what}`);
}
const flipped = v.verifyStatement({ ...base, receipt: fs.readFileSync(dir + 'mainnet_1_200_engine_proof_flipped.hze'), statement, purpose, nonce });
bad += flipped.verdict !== 'fail';
console.log(`${flipped.verdict === 'fail' ? 'PASS' : 'WRONG'}  ${'a proof with a bit flipped'.padEnd(34)} ${flipped.verdict} (want fail)`);
const used = v.verifyStatement({ ...base, statement, purpose, nonce });
const usedOk = used.image === base.imageHex;
bad += !usedOk;
console.log(`${usedOk ? 'PASS' : 'WRONG'}  ${'reports the image it verified'.padEnd(34)} ${used.image}`);
// The frame itself, by hand (the raw exports, not the glue): the glue's bytes pass, a byte past the end and a frame
// cut short are refused before anything is verified.
const ex = (await WebAssembly.instantiate(fs.readFileSync(wasm), {})).instance.exports;
const raw = (bytes) => {
  const p = ex.alloc(bytes.length);
  new Uint8Array(ex.memory.buffer, p, bytes.length).set(bytes);
  const r = ex.verify_statement(p, bytes.length);
  const n = new DataView(ex.memory.buffer).getUint32(r, true);
  return JSON.parse(new TextDecoder().decode(new Uint8Array(ex.memory.buffer, r + 4, n)));
};
const enc = new TextEncoder();
const parts = [receipt, enc.encode(base.imageHex), vk, pin, enc.encode(JSON.stringify(statement)), enc.encode(expect), enc.encode(purpose),
  enc.encode(nonce), enc.encode(''), enc.encode('')];
const fr = new Uint8Array(1 + 8 + parts.reduce((n, p) => n + 4 + p.length, 0));
const dv = new DataView(fr.buffer);
dv.setBigUint64(1, BigInt(Math.floor(Date.now() / 1000)), true);
let o = 9;
for (const p of parts) { dv.setUint32(o, p.length, true); fr.set(p, o + 4); o += 4 + p.length; }
const trailing = new Uint8Array(fr.length + 1); trailing.set(fr);
let nraw = 0;
for (const [name, bytes, want, why] of [['frame: the glue\'s bytes', fr, 'from-genesis', ''], ['frame: a byte past the end', trailing, 'fail', 'truncated'],
                                        ['frame: cut short', fr.slice(0, fr.length - 1), 'fail', 'truncated']]) {
  const r = raw(bytes);
  const ok = r.verdict === want && (!why || JSON.stringify(r).includes(why));
  bad += !ok; nraw++;
  console.log(`${ok ? 'PASS' : 'WRONG'}  ${name.padEnd(34)} ${r.verdict} (want ${want})`);
}
// Fable f2 #10: ownImage is true or absent; "false", "0", 1 or an object is refused by the glue (by truthiness it
// lifted the DEMO cap); true, false and null are taken
for (const own of ['false', '0', 1, {}, true, false, null]) {
  let threw = null;
  try { v.verifyStatement({ ...base, statement, purpose, nonce, ownImage: own }); } catch (e) { threw = e; }
  const refuse = typeof own !== 'boolean' && own !== null;
  const ok = refuse ? threw instanceof TypeError && /ownImage/.test(threw.message) : threw === null;
  bad += !ok;
  console.log(`${ok ? 'PASS' : 'WRONG'}  ownImage ${JSON.stringify(own)} ${refuse ? 'refused' : 'taken'}${threw && !refuse ? ': ' + threw.message : ''}`);
}
console.log(`${cases.length + 2 + nraw - bad}/${cases.length + 2 + nraw} as expected (zapp-statement.wasm)`);
process.exit(bad ? 1 : 0);
