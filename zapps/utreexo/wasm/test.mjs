// node test.mjs [<tests/data/engine>]: the utreexo zAPP's engine proofs (../tests/data/engine: the base, roots after block
// 100, and a tip step 100 -> 150, both on the engine chain's core proof of mainnet 1..200) through the WASM, the same
// cases as ../test.sh's CLI. Engine proofs only since the cutover (27.11.2026). The fixture's images are the PUBLISHED
// ones (01.12.2026): the calls below name them with their keys, and the published-image cases name nothing.
import { readFileSync } from 'node:fs';
import { loadUtreexo } from './zapp-utreexo.js';
const dir = process.argv[2] ?? new URL('../tests/data/engine', import.meta.url).pathname;
const W = new URL('./target/wasm32-unknown-unknown/release/zapp_utreexo_wasm.wasm', import.meta.url);
const u = await loadUtreexo(readFileSync(W));
const rd = (f) => new Uint8Array(readFileSync(`${dir}/${f}`));
const ids = Object.fromEntries(readFileSync(`${dir}/ids.txt`, 'utf8').trim().split('\n').filter((l) => l.includes(' ')).map((l) => l.split(' ')));
const [, , , PIN_BASE, PIN_TIP] = readFileSync(`${dir}/ids.txt`, 'utf8').trim().split('\n');
const hexb = (h) => new Uint8Array(Buffer.from(h, 'hex'));
const BASE = ids['keys-z-utreexo'], TIPI = ids['keys-z-utreexo-tip'], CORE = ids['keys-ch'];
const H100 = '000000007bc154e0fa7ea32218a72fe2c1bb9f86cf8c9ebf9a715ed27fdb229a';
const H150 = '000000009ca75733b4cf527fe193b919201a2ed38c9e147a5665fdfade551f4d';
const H200 = '000000008f1a7008320c16b8402b7f11e82951f44ca2663caf6860ab2eeef320';
const AB = 'ab'.repeat(32);
const P = rd('base100.hze'), R = rd('step150.hze');
const B = { receipt: P, imageHex: BASE, coreImageHex: CORE, vk: rd('base100.vk'), pin: hexb(PIN_BASE) };
const TK = { receipt: R, imageHex: TIPI, coreImageHex: CORE, vk: rd('step150.vk'), pin: hexb(PIN_TIP), baseImageHex: BASE };
let pass = 0, fail = 0;
const t = (name, r, want) => { if (r.verdict === want) pass++; else { fail++; console.log('FAIL', name, r.verdict, JSON.stringify(r.checks.filter(c => !c.ok)).slice(0, 300)); } };
t('base: block 100 and the core tip named', u.verify({ ...B, expectAt: `100:${H100}`, expectTip: `200:${H200}` }), 'from-genesis');
t('base: another block 100', u.verify({ ...B, expectAt: `100:${H150}`, expectTip: `200:${H200}` }), 'fail');
t('base: another core tip', u.verify({ ...B, expectAt: `100:${H100}`, expectTip: `200:${H150}` }), 'fail');
// a bare h:hash names a block of your chain, not your tip (29.11.2026): block 100 as the tip source cannot place the
// core tip 200 (demo, its tip line TIP UNCHECKED); the roots under demo are ok: false, holds_at 100
{
  const r = u.verify({ ...B, expectAt: `100:${H100}`, expectTip: `100:${H100}` });
  t('base: T = 200 given as block 100\'s hash (bare: cannot place T)', r, 'from-genesis');
  if (r.checks.some((c) => c.ok && /the core tip: TIP UNCHECKED/.test(c.what))) pass++; else { fail++; console.log('FAIL bare-below line', JSON.stringify(r.checks).slice(0, 400)); }
  const s = r.statement;
  if (s && s.ok === false && s.holds_at === 100 && s.behind === null && /^NOT CURRENT: holds at block 100/.test(s.what)) pass++;
  else { fail++; console.log('FAIL statement under demo', JSON.stringify(s)); }
}
t('base: the core tip named bare (demo)', u.verify({ ...B, expectAt: `100:${H100}`, expectTip: `200:${H200}@200` }), 'from-genesis');
// the tip source's grammar (28.11.2026): under DEMO (low work) a core tip in your chain leaves demo, one ending below
// it and a malformed one are fail
{
  const r = u.verify({ ...B, expectAt: `100:${H100}`, expectTip: `200:${H200}@212` });
  t('base: the core tip 12 behind your tip (demo)', r, 'from-genesis');
  if (r.behind === null && r.checks.some((c) => c.ok && /BEHIND 12/.test(c.what))) pass++; else { fail++; console.log('FAIL behind line', JSON.stringify(r.checks).slice(0, 400)); }
}
t('base: a chain ending below the core tip', u.verify({ ...B, expectAt: `100:${H100}`, expectTip: '@150' }), 'fail');
t('base: a malformed tip source', u.verify({ ...B, expectAt: `100:${H100}`, expectTip: '200' }), 'fail');
t('base: a malformed block H', u.verify({ ...B, expectAt: '100', expectTip: `200:${H200}` }), 'fail');
t('base: another image id', u.verify({ ...B, imageHex: AB, expectAt: `100:${H100}` }), 'fail');
t('base: another core image', u.verify({ ...B, coreImageHex: AB, expectAt: `100:${H100}` }), 'fail');
t('base: the tip\'s key', u.verify({ ...B, vk: TK.vk, pin: TK.pin, expectAt: `100:${H100}` }), 'fail');
t('base: another pin', u.verify({ ...B, pin: TK.pin, expectAt: `100:${H100}` }), 'fail');
// the published images, built in: the published id with no key takes its built-in key; nothing named at all = the
// published utreexo and core images; an id that is not a published one needs its key
t('base: the published id, no key (its built-in key)', u.verify({ ...B, vk: undefined, pin: undefined, expectAt: `100:${H100}` }), 'from-genesis');
t('base: nothing named (the published images)', u.verify({ receipt: P, expectAt: `100:${H100}` }), 'from-genesis');
t('base: another id, no key', u.verify({ ...B, imageHex: AB, vk: undefined, pin: undefined, expectAt: `100:${H100}` }), 'fail');
t('base: no core image named (the published core)', u.verify({ ...B, coreImageHex: undefined, expectAt: `100:${H100}` }), 'from-genesis');
t('base: checked as signet', u.verify({ ...B, network: 'signet', expectAt: `100:${H100}` }), 'fail');
t('base: an unknown network', u.verify({ ...B, network: 'regtest', expectAt: `100:${H100}` }), 'fail');
t('base: a base image id on a base proof', u.verify({ ...B, baseImageHex: AB, expectAt: `100:${H100}` }), 'fail');
t('base: a trailing byte', u.verify({ ...B, receipt: new Uint8Array([...P, 0]), expectAt: `100:${H100}` }), 'fail');
{
  const r = u.verify({ ...B, expectAt: `100:${H100}` });
  if (r.network === 'mainnet' && r.image_source === 'builtin-pinned' && r.image_capped === false
      && r.checks.some((c) => c.ok && c.what.includes('is the published one'))) pass++;
  else { fail++; console.log('FAIL network / image_source fields', r.network, r.image_source, r.image_label); }
}
{
  const r = u.verify({ ...TK, expectAt: `150:${H150}`, expectTip: `200:${H200}` });
  t('tip 150 demo', r, 'from-genesis');
  if (r.mode === 'tip' && r.steps === 1 && r.from === 100 && r.base_height === 100 && r.height === 150 && r.core_height === 200) pass++;
  else { fail++; console.log('FAIL tip fields', JSON.stringify(r).slice(0, 400)); }
}
t('tip 150: wrong block', u.verify({ ...TK, expectAt: `150:${H100}` }), 'fail');
t('tip 150: wrong core tip', u.verify({ ...TK, expectAt: `150:${H150}`, expectTip: `200:${H150}` }), 'fail');
t('tip 150: another tip image', u.verify({ ...TK, imageHex: AB, expectAt: `150:${H150}` }), 'fail');
t('tip 150: another base image', u.verify({ ...TK, baseImageHex: AB, expectAt: `150:${H150}` }), 'fail');
t('tip 150: no base image (the published base)', u.verify({ ...TK, baseImageHex: undefined, expectAt: `150:${H150}` }), 'from-genesis');
t('tip 150: nothing named (the published tip, base and core images)', u.verify({ receipt: R, expectAt: `150:${H150}`, expectTip: `200:${H200}` }), 'from-genesis');
t('tip 150: checked as signet', u.verify({ ...TK, network: 'signet', expectAt: `150:${H150}` }), 'fail');
{
  // the frame before the key (no core image, key or pin): refused as truncated, not read as a published image
  const { alloc, verify_utreexo, memory } = (await WebAssembly.instantiate(readFileSync(W), {})).instance.exports;
  const enc = new TextEncoder();
  const parts = [P, enc.encode(BASE), enc.encode(`100:${H100}`), enc.encode(''), enc.encode('mainnet')];
  const bytes = new Uint8Array(8 + parts.reduce((n, p) => n + 4 + p.length, 0));
  const view = new DataView(bytes.buffer);
  view.setBigUint64(0, BigInt(Math.floor(Date.now() / 1000)), true);
  let o = 8;
  for (const p of parts) { view.setUint32(o, p.length, true); bytes.set(p, o + 4); o += 4 + p.length; }
  const ptr = alloc(bytes.length);
  new Uint8Array(memory.buffer, ptr, bytes.length).set(bytes);
  const p = verify_utreexo(ptr, bytes.length);
  const len = new DataView(memory.buffer).getUint32(p, true);
  t('the frame without the key', JSON.parse(new TextDecoder().decode(new Uint8Array(memory.buffer, p + 4, len))), 'fail');
}
// Fable f2 #10: ownImage is true or absent; "false", "0", 1 or an object is refused by the glue (by truthiness it
// lifted the DEMO cap); true, false and null are taken
for (const own of ['false', '0', 1, {}, true, false, null]) {
  let threw = null;
  try { u.verify({ ...B, ownImage: own }); } catch (e) { threw = e; }
  const refuse = typeof own !== 'boolean' && own !== null;
  const ok = refuse ? threw instanceof TypeError && /ownImage/.test(threw.message) : threw === null;
  fail += !ok;
  console.log(`${ok ? 'PASS' : 'WRONG'}  ownImage ${JSON.stringify(own)} ${refuse ? 'refused' : 'taken'}${threw && !refuse ? ': ' + threw.message : ''}`);
}
console.log(`ZAPP_UTREEXO_WASM ${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
