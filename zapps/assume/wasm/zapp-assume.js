// Glue for the assumevalid and assumeutxo zyncAPPs' WASM module (docs/libzync/ASSUME_ZAPPS.md), a zAPP module of its
// own (docs/libzync/ZYNCAPPS.md §9), not the core verifier's hazync-verify.js (until 15.11.2026 verifyAssume was there).
// Hand-written and short on purpose, as the core's: no wasm-bindgen, nothing here touches the network.
//
//   import { loadAssume } from './zapp-assume.js';
//   const z = await loadAssume(fetch('./zapp-assume.wasm'));
//   const a = z.verifyAssume({ network: 'mainnet', receipt, imageHex, vk, pin, assumevalid: 'tip', headers, snapshot, tracked, expect });
// Engine proofs only (27.11.2026). With no imageHex, vk or pin: the network's published core image, its key built into
// the module (since the Stage 4 freeze, 01.12.2026). For a core image you rebuilt: imageHex, vk (its key file) and pin
// (its 32-byte SHA-256, your own build's vk.sha256).
//   a.verdict  // 'current' | 'behind' (a.behind blocks: the checks are about the chain to the proof's tip) |
//              // 'tip-unchecked' | 'not-on-your-chain' | 'from-genesis' (.proven_to: the chain proven from genesis to that block, below Core's minimum work or the checkpoint) | 'demo' | 'fail' (engine/VERIFIER.md "Verdicts"; no 'ok' since 28.11.2026)
//   a.assume.assumeutxo.hash_serialized_3
// ownImage: true when you built the core image imageHex names yourself. Without it an image you name that is not a
// published one caps the verdict at 'demo' (a.image_capped; 'fail' and 'not-on-your-chain' stay), 29.11.2026.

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

export async function loadAssume(source) {
  const resolved = await source;
  const { instance } =
    typeof Response !== 'undefined' && resolved instanceof Response
      ? await WebAssembly.instantiateStreaming(resolved, {})
      : await WebAssembly.instantiate(resolved instanceof Uint8Array ? resolved : new Uint8Array(resolved), {});
  const { alloc, verify_assume, memory } = instance.exports;
  return {
    /** assumevalid = 'tip' or a block hash (display order); headers = raw 80-byte headers ending at the proven tip (from
     *  genesis for a snapshot); snapshot = a Core dumptxoutset file (Uint8Array); tracked = the BIP30-tracked list text;
     *  expect: your tip from a source you trust ('<height>:<hash>@<tip height>' your block at the
     *  proof's height and your tip's height, CURRENT needs it; '@<tip height>'; a bare '<height>:<hash>' names a block,
     *  not your tip height: at most 'tip-unchecked'). `image`: 'product', 'coinlog' or the
     *  built-in profile; `now` defaults to this device's clock. A snapshot or headers given empty (zero bytes, '') is
     *  refused: the frame cannot tell it from none, and it read as "no snapshot check" (the C ABI fails it). */
    verifyAssume({ network, image, now, receipt, imageHex, vk, pin, expect, assumevalid, headers, snapshot, tracked, ownImage }) {
      // Fable f2 #12: given means checked, so an empty snapshot is an error here, not a verdict without the check
      for (const [k, b] of [['snapshot', snapshot], ['headers', headers]]) {
        if (b !== undefined && b !== null && !(b.length > 0)) throw new TypeError(`${k}: given but empty: leave it out for no ${k} check`);
      }
      const enc = new TextEncoder();
      const parts = [receipt, enc.encode(imageHex || ''), vk || new Uint8Array(0), pin || new Uint8Array(0), enc.encode(expect || ''), enc.encode(assumevalid || ''),
        headers || new Uint8Array(0), snapshot || new Uint8Array(0), enc.encode(tracked || '')];
      if (ownImageFlag(ownImage)) parts.push(Uint8Array.of(1)); // the own-image chunk, last
      const out = new Uint8Array(1 + 8 + parts.reduce((n, p) => n + 4 + p.length, 0));
      const view = new DataView(out.buffer);
      out[0] = (network === 'signet' ? 1 : network === 'mainnet' ? 0 : 255)
        | (image === 'product' ? 0x20 : image === 'coinlog' ? 0x10 : 0);
      view.setBigUint64(1, BigInt(Math.floor(now ?? Date.now() / 1000)), true);
      let o = 9;
      for (const p of parts) { view.setUint32(o, p.length, true); out.set(p, o + 4); o += 4 + p.length; }
      const ptr = alloc(out.length);
      new Uint8Array(memory.buffer, ptr, out.length).set(out); // re-read buffer after alloc (it may grow)
      return JSON.parse(readString(memory, verify_assume(ptr, out.length)));
    },
  };
}
