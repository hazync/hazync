// Glue for the SwiftSync hints zyncAPP's WASM module (docs/libzync/HINTS_ZAPP.md), a zAPP module of its own
// (docs/libzync/ZYNCAPPS.md §9), not the core verifier's hazync-verify.js. Hand-written and short on purpose, as the
// core's: no wasm-bindgen, nothing here touches the network.
//
//   import { loadHints } from './zapp-hints.js';
//   const z = await loadHints(fetch('./zapp-hints.wasm'));
//   const s = z.verifyHints({ receipt, file, undo, imageHex, coreImageHex, vk, pin, expect: '<H>:<hash from YOUR header chain>@<your tip height>',
//                             network: 'mainnet', format: 'bip' });
// `network` (default 'mainnet') is YOUR node's, compared with the proof's; `format` ('bip' or 'crate') the hints format
// your node reads, compared with the file's: without it the verdict is at most demo.
// Engine proofs only (27.11.2026). With no imageHex, coreImageHex, vk or pin, the proof is checked against the PUBLISHED
// hints image, its key built in, over the network's published core image (since the Stage 4 freeze, 01.12.2026). For
// an image you rebuilt: imageHex, coreImageHex, vk (its key file) and pin (its 32-byte SHA-256, your own build's).
// `expectTip`: your tip source for the core tip T ('<T>:<hash>@<tip height>' your block T and your tip's height,
// '@<tip height>' a chain ending below T, a bare '<T>:<hash>' your block T with no tip height: at most 'tip-unchecked');
// with T = H and no expectTip, `expect` is the tip claim (bare: block H placed, the tip 'tip-unchecked').
//   s.verdict ('current' | 'behind' (s.behind blocks) | 'tip-unchecked' | 'not-on-your-chain' | 'from-genesis' (.proven_to: the chain proven from genesis to that block, below Core's minimum work or the checkpoint) | 'demo' | 'fail';
//   engine/VERIFIER.md "Verdicts", no 'ok' since 28.11.2026), s.height, s.hash, s.format, s.unspent
//   s.statement: { ok, what, holds_at, behind }: ok ONLY when the file is proven and s.verdict is 'current'; under any
//   other verdict a proven file is ok: false, holds_at: H, behind: n | null (engine/VERIFIER.md "Facts under a verdict")
//   ownImage: true when you built the images you name yourself. Without it an image you name that is not a published
//   one caps the verdict at 'demo' (s.image_capped; 'fail' and 'not-on-your-chain' stay), 29.11.2026; a published image
//   is never capped.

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

export async function loadHints(source) {
  const resolved = await source;
  const { instance } =
    typeof Response !== 'undefined' && resolved instanceof Response
      ? await WebAssembly.instantiateStreaming(resolved, {})
      : await WebAssembly.instantiate(resolved instanceof Uint8Array ? resolved : new Uint8Array(resolved), {});
  const { alloc, verify_hints, hints_image_id, memory } = instance.exports;
  return {
    /** `file` is the hints file the receipt proves for block H; `undo` (optional) the undo-hash file; `expect`
     *  ('<H>:<hash>') block H from YOUR node's header chain; `expectTip` your tip source for the core tip T. The file is
     *  checked here, on the device. `now` defaults to this device's clock. */
    verifyHints({ receipt, file, undo, now, imageHex, coreImageHex, expect, expectTip, vk, pin, network, format, ownImage }) {
      const enc = new TextEncoder();
      const parts = [receipt, file, undo || new Uint8Array(0), enc.encode(imageHex || ''), enc.encode(coreImageHex || ''),
        enc.encode(expect || ''), enc.encode(expectTip || ''), vk || new Uint8Array(0), pin || new Uint8Array(0),
        enc.encode(network || ''), enc.encode(format === undefined || format === null ? '' : String(format))];
      if (ownImageFlag(ownImage)) parts.push(Uint8Array.of(1)); // the own-image chunk, last
      const bytes = new Uint8Array(8 + parts.reduce((n, p) => n + 4 + p.length, 0));
      const view = new DataView(bytes.buffer);
      view.setBigUint64(0, BigInt(Math.floor(now ?? Date.now() / 1000)), true);
      let o = 8;
      for (const p of parts) { view.setUint32(o, p.length, true); bytes.set(p, o + 4); o += 4 + p.length; }
      const ptr = alloc(bytes.length);
      new Uint8Array(memory.buffer, ptr, bytes.length).set(bytes); // re-read buffer after alloc (it may grow)
      return JSON.parse(readString(memory, verify_hints(ptr, bytes.length)));
    },
    /** The built-in hints image id. */
    hintsImageId() { return readString(memory, hints_image_id()); },
  };
}
