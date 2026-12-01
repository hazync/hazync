// Glue for the header-chain zyncAPP's WASM module (ROADMAP K1, N3), a zAPP module of its own (docs/libzync/ZYNCAPPS.md
// §9), not the core verifier's hazync-verify.js (until 15.11.2026 verifyHeaders was there). Hand-written and short on
// purpose, as the core's: no wasm-bindgen, nothing here touches the network.
//
//   import { loadHeaders } from './zapp-headers.js';
//   const v = await loadHeaders(fetch('./zapp-headers.wasm'));
//   const h = v.verifyHeaders({ receipts: [proof], imageHex, vk, pin, expect: '<height>:<hash>' });
// Engine proofs only (27.11.2026). With no imageHex, vk or pin: the PUBLISHED headers image, its key built into the module
// (since the Stage 4 freeze, 01.12.2026); its id alone does the same. For an image you rebuilt: imageHex, vk (its key
// file) and pin (32 bytes: your own build's vk.sha256, never computed from the key).
//   h.verdict ('current' | 'behind' (h.behind blocks) | 'tip-unchecked' | 'not-on-your-chain' | 'from-genesis' (.proven_to: the chain proven from genesis to that block, below Core's minimum work or the checkpoint) | 'demo' | 'fail';
//   engine/VERIFIER.md "Verdicts"), h.height, h.hash, h.chainwork, h.mmr_root
//   expect: '<height>:<hash>@<tip height>' your block at the proof's height and your tip's height, '@<tip height>' a
//   chain that ends below it; a bare '<height>:<hash>' names a block of your chain, not your tip height: at most
//   'tip-unchecked'
//   v.verifyHeaders({ receipts, include: { height, hash, path } })   // and block <hash> is at <height> on that chain
//   (path: the lines `zyncapp headers-mmr-path` prints, or the path service's /path answer)
//   v.verifyHeaders({ receipts, include: { height, hash, path, txid, tx } })   // and transaction <txid> is in it
//   (txid: the transaction YOU ask about, never taken from the answer; tx: the path service's /tx answer
//   { pos, header, raw, branch, coinbase, coinbase_branch }: the raw transaction must hash to txid, the raw coinbase
//   and its branch pin the tree's depth. The answer's own txid is not read: an answer about another transaction fails.)
//   READ included WITH THE VERDICT:
//   h.included       true only when h.verdict is 'current' or 'behind' (under 'behind' the block is that many blocks
//                    deeper in your chain) and the block (and transaction) is on the chain; null if not asked
//   h.included_demo  true under 'demo' (a valid chain BELOW Core's minimum work, which anyone can mine on a cheap
//                    difficulty-1 fork), 'tip-unchecked' (no source placed the tip) or 'not-on-your-chain': shown, not a
//                    claim about your chain, and the checks passed
//   'current' needs BOTH Core's minimum work and expect naming the tip (h.identity_checked): without an expect, even
//   the whole mainnet header chain is 'tip-unchecked' (give the tip from a source you trust, e.g. an explorer)
//   h.inclusion      { height, hash, txid } of what was shown, or null (non-null under every verdict but 'fail')
//   ASKING ABOUT A TRANSACTION, also check h.inclusion.txid === the txid you asked about (and height / hash): included
//   says something was shown, inclusion says WHAT. Leave txid and tx out (not null: refused) to ask about the block alone.
//   ownImage: true when you built the headers image imageHex names yourself. An id that is not the published one caps
//   the verdict at 'demo' without it (h.image_capped; 'fail' and 'not-on-your-chain' stay), 29.11.2026.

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

export async function loadHeaders(source) {
  const resolved = await source;
  const { instance } =
    typeof Response !== 'undefined' && resolved instanceof Response
      ? await WebAssembly.instantiateStreaming(resolved, {})
      : await WebAssembly.instantiate(resolved instanceof Uint8Array ? resolved : new Uint8Array(resolved), {});
  const { alloc, verify_headers, headers_image_id, memory } = instance.exports;
  return {
    /** The header-chain zyncAPP: receipts = [first from genesis, then each run chained to the one before];
     *  expect ('<height>:<hash>') is the tip from a source you trust. `now` defaults to this device's clock.
     *  include ({ height, hash, path, txid?, tx? }): also check that this block (and transaction txid, the one asked
     *  about, by the /tx answer tx) is on the proven chain. included is true only for verdict 'current' or 'behind';
     *  included_demo for 'demo', 'tip-unchecked' and 'not-on-your-chain'; inclusion names what was shown: asking about a transaction, check inclusion.txid is the txid asked
     *  about. txid / tx null or undefined are refused (leave both out for the block alone). */
    verifyHeaders({ receipts, now, imageHex, vk, pin, expect, include, ownImage }) {
      refuseUndefined(include, 'include');
      const enc = new TextEncoder();
      const parts = [...receipts, enc.encode(imageHex || ''), enc.encode(expect || ''), vk || new Uint8Array(0),
                     pin || new Uint8Array(0), enc.encode(include ? JSON.stringify(include) : '')];
      if (ownImageFlag(ownImage)) parts.push(Uint8Array.of(1)); // the own-image chunk, after the (possibly empty) include chunk
      const bytes = new Uint8Array(12 + parts.reduce((n, p) => n + 4 + p.length, 0));
      const view = new DataView(bytes.buffer);
      view.setBigUint64(0, BigInt(Math.floor(now ?? Date.now() / 1000)), true);
      view.setUint32(8, receipts.length, true);
      let o = 12;
      for (const p of parts) { view.setUint32(o, p.length, true); bytes.set(p, o + 4); o += 4 + p.length; }
      const ptr = alloc(bytes.length);
      new Uint8Array(memory.buffer, ptr, bytes.length).set(bytes);
      return JSON.parse(readString(memory, verify_headers(ptr, bytes.length)));
    },
    /** The built-in header-chain image id. */
    headersImageId() { return readString(memory, headers_image_id()); },
  };
}
