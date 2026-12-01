// Glue for the Utreexo roots zyncAPP checker in WebAssembly. Hand-written and short on purpose (no wasm-bindgen,
// nothing here touches the network), as ../../../swiftsync-verify-wasm/swiftsync-verify.js.
//
//   import { loadUtreexo } from './zapp-utreexo.js';
//   const u = await loadUtreexo(fetch('./zapp_utreexo_wasm.wasm'));
//   const r = u.verify({ receipt, network: 'mainnet', expectAt: '<H>:<hash>', expectTip: '<T>:<hash>@<tip height>' });
//   (expectAt: block H from YOUR header chain; expectTip: your tip source for the core tip T, '<T>:<hash>@<tip height>'
//    your block T and your tip's height, '@<tip height>' a chain ending below T, a bare '<T>:<hash>' your block T with no
//    tip height: at most 'tip-unchecked'; with T = H and no expectTip, expectAt is the tip claim: bare, block H placed
//    and the tip 'tip-unchecked'; '<H>:<hash>@<tip height>' for 'current' or 'behind')
//   r.verdict ('current' | 'behind' (r.behind blocks) | 'tip-unchecked' | 'not-on-your-chain' | 'from-genesis' (.proven_to: the chain proven from genesis to that block, below Core's minimum work or the checkpoint) | 'demo' | 'fail';
//   engine/VERIFIER.md "Verdicts", no 'ok' since 28.11.2026), r.network, r.height, r.block_hash, r.leaves, r.roots, r.image_pinned
//   r.statement: { ok, what, holds_at, behind }: ok ONLY when the roots are proven and r.verdict is 'current'; under
//   any other verdict proven roots are ok: false, holds_at: H, behind: n | null (engine/VERIFIER.md "Facts under a verdict")
//   (network: the one the proof must be for, 'mainnet' (the default) or 'signet'; a proof of another network is 'fail')
//   a TIP receipt (UTREEXO_ZAPP.md §10) is recognised by its journal: r.mode === 'tip', r.steps, r.from, r.base_height;
//   baseImageHex names a base image other than the published one (tip receipts only)
//   The published images (reproduce/engine-release.tsv, 01.12.2026) are built in: with no imageHex, vk, pin or
//   coreImageHex the proof is checked against them. imageHex + vk + pin (+ coreImageHex): an image you rebuilt.
//   ownImage: true when you built the images you name yourself. Without it an id you name that is not a published one
//   caps the verdict at 'demo' (r.image_capped; 'fail' and 'not-on-your-chain' stay), 29.11.2026.
//   (a root "empty" is rustreexo's Empty: load it as BitcoinNodeHash::Empty, never as the hash of 32 zero bytes)

function readString(memory, ptr) {
  const len = new DataView(memory.buffer).getUint32(ptr, true);
  return new TextDecoder().decode(new Uint8Array(memory.buffer, ptr + 4, len));
}

// ownImage is true, or absent (undefined, null, false): any other value ("false", "0", 1, an object) is refused, never
// read as true by truthiness, so a query parameter or data attribute cannot lift the DEMO cap (Fable f2 #10).
function ownImageFlag(v) {
  if (v === undefined || v === null || v === false) return false;
  if (v === true) return true;
  throw new TypeError(`ownImage: want true or false, not ${typeof v} ${String(v)}`);
}

export async function loadUtreexo(source) {
  const resolved = await source;
  const { instance } =
    typeof Response !== 'undefined' && resolved instanceof Response
      ? await WebAssembly.instantiateStreaming(resolved, {})
      : await WebAssembly.instantiate(resolved instanceof Uint8Array ? resolved : new Uint8Array(resolved), {});
  const { alloc, verify_utreexo, image_id, tip_image_id, memory } = instance.exports;
  return {
    /** Verify the final run's engine proof for `network` (default 'mainnet'). Engine proofs only (27.11.2026). With no
     *  imageHex, vk or pin: the published image of the proof's kind, its key built in; with no coreImageHex or
     *  baseImageHex: the published core and base images. For an image you rebuilt: imageHex, vk (its key file) and pin
     *  (its 32-byte SHA-256, from your own build). `now` defaults to this device's clock. */
    verify({ receipt, now, imageHex, expectAt, expectTip, network, coreImageHex, vk, pin, baseImageHex, ownImage }) {
      const enc = new TextEncoder();
      const parts = [receipt, enc.encode(imageHex || ''), enc.encode(expectAt || ''), enc.encode(expectTip || ''),
                     enc.encode(network || 'mainnet'), enc.encode(coreImageHex || ''), vk || new Uint8Array(0), pin || new Uint8Array(0)];
      if (baseImageHex || ownImageFlag(ownImage)) parts.push(enc.encode(baseImageHex || ''));
      if (ownImageFlag(ownImage)) parts.push(Uint8Array.of(1)); // the own-image chunk, after the (possibly empty) base image id
      const bytes = new Uint8Array(8 + parts.reduce((n, p) => n + 4 + p.length, 0));
      const view = new DataView(bytes.buffer);
      view.setBigUint64(0, BigInt(Math.floor(now ?? Date.now() / 1000)), true);
      let o = 8;
      for (const p of parts) { view.setUint32(o, p.length, true); bytes.set(p, o + 4); o += 4 + p.length; }
      const ptr = alloc(bytes.length);
      new Uint8Array(memory.buffer, ptr, bytes.length).set(bytes); // re-read buffer after alloc (it may grow)
      return JSON.parse(readString(memory, verify_utreexo(ptr, bytes.length)));
    },
    /** The built-in (published) utreexo image id. */
    imageId() { return readString(memory, image_id()); },
    /** The built-in (published) utreexo tip image id. */
    tipImageId() { return readString(memory, tip_image_id()); },
  };
}
