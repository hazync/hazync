// node test-assume.mjs: the assumevalid / assumeutxo checks in the assume zAPP's own WASM module (zapp-assume.js;
// docs/libzync/ASSUME_ZAPPS.md), on the engine chain's proof of mainnet 1..200 (swiftsync-verify/tests/data/engine200,
// engine proofs only since 27.11.2026) and Core v31.1.0's dumptxoutset files (../vectors). Exit 1 on any unexpected
// verdict. A proof at 200 is below minimum work: a passing check is "demo" whatever the tip source says, never "current".
import fs from 'node:fs';
import { loadAssume } from './zapp-assume.js';
const d = new URL('../../../swiftsync-verify/tests/data/engine200/', import.meta.url).pathname;
const own = new URL('../vectors/', import.meta.url).pathname;
const v = await loadAssume(fs.readFileSync(new URL('./target/wasm32-unknown-unknown/release/zapp_assume_wasm.wasm', import.meta.url)));
const rd = (f) => new Uint8Array(fs.readFileSync(f.startsWith('assume/') ? own + f.slice(7) : d + f));
const receipt = rd('proof.hze');
const flipped = new Uint8Array(fs.readFileSync(new URL('../../../swiftsync-verify/vectors/mainnet_1_200_engine_journal_flipped.hze', import.meta.url)));
const imageHex = fs.readFileSync(d + 'image_id', 'utf8').trim(), vk = rd('vk.bin');
const pin = new Uint8Array(Buffer.from(fs.readFileSync(d + 'vk.sha256', 'utf8').trim(), 'hex'));
const K = { imageHex, vk, pin };
const headers = rd('assume/headers_0_200.bin'), snap = rd('assume/utxo_200.dat');
const TIP = '000000008f1a7008320c16b8402b7f11e82951f44ca2663caf6860ab2eeef320';
const B170 = '00000000d1145790a8694403d4063f323d499e655c83426834d4ce2f8dd4a2ee';
const H3 = 'a51f51aea7cf42fc9f1ab491532de766675e983fde7166fa6273a6d6a6439d67';
const tampered = snap.slice(); tampered[51] ^= 1;
const otherKey = vk.slice(); otherKey[100] ^= 1;
const cases = [
  ['assumeutxo_200', { ...K, receipt, headers, snapshot: snap, expect: `200:${TIP}` }, 'from-genesis', (r) => r.assume.assumeutxo.hash_serialized_3 === H3 && r.assume.assumeutxo.coins === 204],
  ['assumevalid_tip', { ...K, receipt, assumevalid: 'tip' }, 'from-genesis', (r) => r.assume.assumevalid.block === TIP],
  ['assumevalid_170', { ...K, receipt, assumevalid: B170, headers }, 'from-genesis', (r) => r.assume.assumevalid.height === 170],
  ['tampered_snapshot', { ...K, receipt, headers, snapshot: tampered }, 'fail'],
  ['snapshot_199', { ...K, receipt, headers, snapshot: rd('assume/utxo_199.dat') }, 'fail'],
  ['snapshot_1003', { ...K, receipt, headers, snapshot: rd('assume/utxo_1003.dat') }, 'fail', (r) => r.assume.checks.some((c) => c.what.includes('not the proven tip'))],
  ['no_headers', { ...K, receipt, snapshot: snap }, 'fail'],
  ['wrong_expect', { ...K, receipt, headers, snapshot: snap, expect: `200:${B170}` }, 'fail'],
  // the tip source's grammar (28.11.2026): a tip in the source's chain leaves demo, a chain ending below it is fail
  ['expect_behind', { ...K, receipt, headers, snapshot: snap, expect: `200:${TIP}@209` }, 'from-genesis', (r) => r.assume.assumeutxo.coins === 204],
  ['expect_ends_below', { ...K, receipt, headers, snapshot: snap, expect: '@199' }, 'fail'],
  ['flipped_journal', { ...K, receipt: flipped, headers, snapshot: snap }, 'fail'],
  ['tracked_false', { ...K, receipt, headers, snapshot: snap, tracked: '0e3e2357e806b6cdb1f70b54c3a3a17b6714ee1f0e68bebb44a74b1efd512098:0' }, 'fail'],
  ['nothing_asked', { ...K, receipt }, 'fail'],
  ['another_image', { ...K, receipt, assumevalid: 'tip', imageHex: 'ab'.repeat(32) }, 'fail'],
  ['key_not_pinned', { ...K, receipt, assumevalid: 'tip', vk: otherKey }, 'fail'],
  // the published core image (since the freeze, 01.12.2026): no id or key, or its id alone, takes the built-in key;
  // another id with no key of its own is refused
  ['published_default', { receipt, assumevalid: 'tip' }, 'from-genesis'],
  ['published_id_only', { receipt, assumevalid: 'tip', imageHex }, 'from-genesis'],
  ['other_id_no_key', { receipt, assumevalid: 'tip', imageHex: 'ab'.repeat(32) }, 'fail'],
  ['image_reported', { ...K, receipt, assumevalid: 'tip' }, 'from-genesis', (r) => r.image === imageHex],
];

let bad = 0;
for (const [name, args, want, extra] of cases) {
  const r = v.verifyAssume({ network: 'mainnet', ...args });
  const ok = r.verdict === want && (!extra || extra(r));
  bad += !ok;
  const why = (r.assume?.checks || []).concat(r.checks).filter((c) => !c.ok).map((c) => c.what)[0] || '';
  console.log(`${ok ? 'PASS' : 'WRONG'}  ${name.padEnd(18)} ${r.verdict} (want ${want})  ${why.slice(0, 140)}`);
}
// The frame itself, by hand (the raw exports, not the glue): the glue's bytes pass, a byte past the end and a frame
// cut short are refused before anything is verified.
const ex = (await WebAssembly.instantiate(fs.readFileSync(new URL('./target/wasm32-unknown-unknown/release/zapp_assume_wasm.wasm', import.meta.url)), {})).instance.exports;
const raw = (bytes) => {
  const p = ex.alloc(bytes.length);
  new Uint8Array(ex.memory.buffer, p, bytes.length).set(bytes);
  const r = ex.verify_assume(p, bytes.length);
  const n = new DataView(ex.memory.buffer).getUint32(r, true);
  return JSON.parse(new TextDecoder().decode(new Uint8Array(ex.memory.buffer, r + 4, n)));
};
const enc = new TextEncoder();
const parts = [receipt, enc.encode(imageHex), vk, pin, enc.encode(`200:${TIP}`), enc.encode('tip'), headers, new Uint8Array(0), enc.encode('')];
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
  console.log(`${ok ? 'PASS' : 'WRONG'}  ${name.padEnd(18)} ${r.verdict} (want ${want})`);
}
// Fable f2 #10: ownImage is true or absent; "false", "0", 1 or an object is refused by the glue (by truthiness it
// lifted the DEMO cap); true, false and null are taken
for (const own of ['false', '0', 1, {}, true, false, null]) {
  let threw = null;
  try { v.verifyAssume({ network: 'mainnet', ...K, receipt, assumevalid: 'tip', ownImage: own }); } catch (e) { threw = e; }
  const refuse = typeof own !== 'boolean' && own !== null;
  const ok = refuse ? threw instanceof TypeError && /ownImage/.test(threw.message) : threw === null;
  bad += !ok;
  console.log(`${ok ? 'PASS' : 'WRONG'}  ownImage ${JSON.stringify(own)} ${refuse ? 'refused' : 'taken'}${threw && !refuse ? ': ' + threw.message : ''}`);
}
// Fable f2 #12: a snapshot or headers given empty is refused by the glue (it read as no snapshot check: 'current' with
// assume.assumeutxo null; the C ABI fails the same bytes)
for (const [name, args] of [['snapshot', { snapshot: new Uint8Array(0) }], ['headers', { headers: new Uint8Array(0) }], ['snapshot', { snapshot: '' }]]) {
  let threw = null;
  try { v.verifyAssume({ network: 'mainnet', ...K, receipt, assumevalid: 'tip', ...args }); } catch (e) { threw = e; }
  const ok = threw instanceof TypeError && threw.message.startsWith(`${name}: given but empty`);
  bad += !ok;
  console.log(`${ok ? 'PASS' : 'WRONG'}  an empty ${name} is refused${threw ? '' : ' (not refused)'}`);
}
console.log(`${cases.length + nraw - bad}/${cases.length + nraw} cases as expected (wasm, assume)`);
process.exit(bad ? 1 : 0);
