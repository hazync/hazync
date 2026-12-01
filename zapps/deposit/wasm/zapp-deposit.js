// Glue for the deposit-proof zyncAPP's WASM module (docs/libzync/DEPOSIT_ZAPP.md), a zAPP module of its own
// (docs/libzync/ZYNCAPPS.md §9), not the core verifier's hazync-verify.js (until 15.11.2026 verifyDeposit was there).
// Hand-written and short on purpose, as the core's: no wasm-bindgen, nothing here touches the network.
//
//   import { loadDeposit } from './zapp-deposit.js';
//   const z = await loadDeposit(fetch('./zapp-deposit.wasm'));
//   const r = z.verifyDeposit({ bundle, ask: { txid, vout, amount, min_depth, expect }, coreImageHex, coreVk, corePin,
//                               headersImageHex, headersVk, headersPin });   // the header ones for a bundle with header runs
// Engine proofs only (27.11.2026). With no image id, key file or pin, the PUBLISHED core and header-chain images, their
// keys built into the module (since the Stage 4 freeze, 01.12.2026); a published id alone does the same. For an image
// you rebuilt: its id, its key file and pin (32 bytes: your own build's vk.sha256, never computed from the key).
//   r.accepted // THE field to gate on: verdict 'current' or 'behind' (the tip placed by expect; require_identity, on by
//              // default: off, 'tip-unchecked' is accepted too)
//   r.verdict  // 'current' | 'behind' (r.behind blocks: the deposit that much deeper in your chain) | 'tip-unchecked' |
//              // 'not-on-your-chain' | 'from-genesis' (.proven_to: the chain proven from genesis to that block, below Core's minimum work or the checkpoint) | 'demo' | 'fail' (engine/VERIFIER.md "Verdicts"); r.statement (null unless
//              // accepted, or under any other verdict but 'fail' with ask.allow_demo)
//   expect     // '<height>:<hash>@<tip height>' your block at the proof's tip height and your tip's height,
//              // '@<tip height>' a chain that ends below it; a bare '<height>:<hash>' names a block of your chain,
//              // not your tip height: at most 'tip-unchecked', not accepted
//   ownImage   // true when you built the images you name (core and header-chain) yourself. Without it an image you
//              // name that is not a published one caps the verdict at 'demo' (r.image_capped; not accepted; 'fail' and
//              // 'not-on-your-chain' stay), 29.11.2026

function readString(memory, ptr) {
  const view = new DataView(memory.buffer);
  const len = view.getUint32(ptr, true);
  return new TextDecoder().decode(new Uint8Array(memory.buffer, ptr + 4, len));
}

// ownImage is true, or absent (undefined, null, false): any other value ("false", "0", 1, an object) is refused, never
// read as true by truthiness, so a query parameter or data attribute cannot lift the DEMO cap (Fable f2 #10).
function ownImageFlag(v) {
  if (v === undefined || v === null || v === false) return false;
  if (v === true) return true;
  throw new TypeError(`ownImage: want true or false, not ${typeof v} ${String(v)}`);
}

// JSON.stringify drops a key whose value is undefined, so { amount: undefined } would reach the module as no such
// constraint at all (no amount check; a transaction asked about read as the block alone): refused here instead (Fable f2
// #11). Leave an option out to take its default.
function refuseUndefined(v, path) {
  if (v === null || typeof v !== 'object') return;
  for (const [k, x] of Object.entries(v)) {
    if (x === undefined) throw new TypeError(`${path}.${k} is undefined: give a value, or leave the key out`);
    refuseUndefined(x, `${path}.${k}`);
  }
}

export async function loadDeposit(source) {
  const resolved = await source;
  const { instance } =
    typeof Response !== 'undefined' && resolved instanceof Response
      ? await WebAssembly.instantiateStreaming(resolved, {})
      : await WebAssembly.instantiate(resolved instanceof Uint8Array ? resolved : new Uint8Array(resolved), {});
  const { alloc, verify_deposit, memory } = instance.exports;
  return {
    /** The deposit-proof zyncAPP (docs/libzync/DEPOSIT_ZAPP.md): bundle = the JSON zapp-deposit build writes (string or
     *  object); ask = { txid (the one YOU ask about), vout?, amount?, script?, op_return?, min_depth?,
     *  min_validated_depth? (default 1), allow_pow_only_block? (needs min_validated_depth 0), expect?, max_tip_age?, require_identity? (default true),
     *  allow_demo? (default false), network? }. Gate on `accepted` only. statement is null unless accepted,
     *  or under any other verdict but 'fail' with allow_demo (a DEMO chain is cheap to forge). Leave an option out for its default: an unknown key,
     *  or one that is null (as NaN and Infinity become in JSON) or undefined (by this glue), is refused. `now` defaults to this device's clock. */
    verifyDeposit({ bundle, ask, now, coreImageHex, coreVk, corePin, headersImageHex, headersVk, headersPin, ownImage }) {
      refuseUndefined(ask, 'ask');
      const enc = new TextEncoder();
      const z = new Uint8Array(0);
      const parts = [enc.encode(typeof bundle === 'string' ? bundle : JSON.stringify(bundle)), enc.encode(JSON.stringify(ask)),
        enc.encode(coreImageHex || ''), coreVk || z, corePin || z, enc.encode(headersImageHex || ''), headersVk || z, headersPin || z];
      if (ownImageFlag(ownImage)) parts.push(Uint8Array.of(1)); // the own-image chunk, last
      const bytes = new Uint8Array(8 + parts.reduce((n, p) => n + 4 + p.length, 0));
      const view = new DataView(bytes.buffer);
      view.setBigUint64(0, BigInt(Math.floor(now ?? Date.now() / 1000)), true);
      let o = 8;
      for (const p of parts) { view.setUint32(o, p.length, true); bytes.set(p, o + 4); o += 4 + p.length; }
      const ptr = alloc(bytes.length);
      new Uint8Array(memory.buffer, ptr, bytes.length).set(bytes);
      return JSON.parse(readString(memory, verify_deposit(ptr, bytes.length)));
    },
  };
}
