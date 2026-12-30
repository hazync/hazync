// node test-engine-frame.mjs <swiftsync_verify_wasm.wasm> <swiftsync-verify/tests/data/engine200>: the engine
// proof of block 200 through verify_frame (network bit 0x40), and four refusals (engine/VERIFIER.md step 5)
import fs from 'fs';
const [wasm, dir] = process.argv.slice(2);
const { instance } = await WebAssembly.instantiate(fs.readFileSync(wasm), {});
const x = instance.exports;
const rd = (f) => fs.readFileSync(`${dir}/${f}`);
const u32 = (n) => { const b = Buffer.alloc(4); b.writeUInt32LE(n); return b; };
const chunk = (b) => Buffer.concat([u32(b.length), b]);
function frame(code, proof, vk, pin, image) {
  const now = Buffer.alloc(8); now.writeBigUInt64LE(1790000000n);
  return Buffer.concat([Buffer.from([code]), now, chunk(proof), chunk(Buffer.alloc(0)), chunk(Buffer.from(image)), chunk(vk), chunk(pin)]);
}
function call(f) {
  const p = x.alloc(f.length); new Uint8Array(x.memory.buffer, p, f.length).set(f);
  const r = x.verify_frame(p, f.length); const n = new DataView(x.memory.buffer).getUint32(r, true);
  return JSON.parse(Buffer.from(new Uint8Array(x.memory.buffer, r + 4, n)).toString());
}
const proof = rd('proof.hze'), vk = rd('vk.bin'), image = rd('image_id').toString().trim();
const pin = Buffer.from(rd('vk.sha256').toString().trim(), 'hex');
const flip = (b, i) => { const c = Buffer.from(b); c[i] ^= 1; return c; };
let ok = true;
const t = performance.now(); const r = call(frame(0x40, proof, vk, pin, image)); const ms = (performance.now() - t).toFixed(0);
console.log(`valid: verdict ${r.verdict} in ${ms} ms; failed checks ${r.checks.filter(c => !c.ok).length}; height ${r.height ?? r.state?.height}`);
ok = ok && r.verdict === 'from-genesis' && r.proven_to === 200 && r.checks.every(c => c.ok);
// blocks 1..200 each created 50 BTC and paid no fees, and block 170's payment to Hal moved value without changing it
console.log(`supply: utxo_value ${r.utxo_value} (want 1000000000000)`);
ok = ok && r.utxo_value === 1000000000000;
for (const [name, f, want] of [
  ['journal bit flipped', frame(0x40, flip(proof, proof.length - 40), vk, pin, image), 'public values'],
  ['key not the pinned one', frame(0x40, proof, flip(vk, vk.length - 1), pin, image), 'pinned key'],
  ['other pin', frame(0x40, proof, vk, flip(pin, 0), image), 'pinned key'],
  // without bit 0x40 (no key in the frame) an id that is not a published one has no key to check against
  ['another id without bit 0x40', Buffer.concat([Buffer.from([0]), Buffer.alloc(8), chunk(proof), chunk(Buffer.alloc(0)), chunk(Buffer.from('ab'.repeat(32)))]), 'no built-in key'],
]) {
  const q = call(f); const why = q.checks.filter(c => !c.ok).map(c => c.what).join(' | ');
  const good = q.verdict === 'fail' && why.includes(want); ok = ok && good;
  console.log(`${good ? 'ok  ' : 'BAD '} ${name}: ${q.verdict}: ${why.slice(0, 140)}`);
}
// the published image (01.12.2026): no key in the frame, its built-in key: the real proof is PROVEN FROM GENESIS TO 200
// (low work; DEMO before 01.12.2026)
{
  const now = Buffer.alloc(8); now.writeBigUInt64LE(BigInt(Math.floor(Date.now() / 1000)));
  const q = call(Buffer.concat([Buffer.from([0]), now, chunk(proof), chunk(Buffer.alloc(0)), chunk(Buffer.from(image))]));
  const good = q.verdict === 'from-genesis' && q.proven_to === 200 && q.checks.every(c => c.ok) && q.checks.some(c => c.what.includes('is the published one'));
  ok = ok && good;
  console.log(`${good ? 'ok  ' : 'BAD '} the published image without bit 0x40 (its key built in): ${q.verdict}`);
}
console.log(ok ? 'ENGINE_FRAME_OK' : 'ENGINE_FRAME_MISMATCH'); process.exit(ok ? 0 : 1);
