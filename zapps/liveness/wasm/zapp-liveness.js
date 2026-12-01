// Glue for the coin-liveness zyncAPP's WASM module (docs/libzync/LIVENESS_ZAPP.md), a zAPP module of its own
// (docs/libzync/ZYNCAPPS.md §9), not the core verifier's hazync-verify.js. Hand-written and short on purpose, as the
// core's: no wasm-bindgen, nothing here touches the network.
//
//   import { loadLiveness } from './zapp-liveness.js';
//   const z = await loadLiveness(fetch('./zapp-liveness.wasm'));
//   const r = z.verifyLiveness({ network: 'mainnet', image: 'product', receipt,
//     liveness: [{ proof, ask: '<txid>:<vout>@<h|tip>=unspent' }], expect: '<height>:<hash>@<tip height>' });
//   (ask: YOUR question, claiming its answer; expect: your tip from a source YOU trust, never from the fact server:
//   '<height>:<hash>@<tip height>' your block at the proof's height and your tip's height, '@<tip height>' a chain
//   ending below it; a bare '<height>:<hash>' names a block of your chain, not your tip: at most 'tip-unchecked')
//   r.verdict  // 'current' | 'behind' (r.behind blocks: an 'unspent' is as of the proof's tip) | 'tip-unchecked' |
//              // 'not-on-your-chain' | 'from-genesis' (.proven_to: the chain proven from genesis to that block, below Core's minimum work or the checkpoint) | 'demo' | 'fail' (engine/VERIFIER.md "Verdicts"; no 'ok' since 28.11.2026)
//   r.facts: one {ok, what, holds_at, behind} per liveness proof: ok ONLY when it holds and r.verdict is 'current';
//   one that holds under another verdict is ok: false, holds_at: the proof's height, behind: n | null; an ask about
//   block at below the proof's tip H is ok: false under every verdict, holds_at: at, behind: (H - at) + n | null: it
//   held at that block, not necessarily now
//   ownImage: true when you built the core image imageHex names yourself. Without it an image you name that is not a
//   published one caps the verdict at 'demo' (r.image_capped; 'fail' and 'not-on-your-chain' stay), 29.11.2026.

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

export async function loadLiveness(source) {
  const resolved = await source;
  const { instance } =
    typeof Response !== 'undefined' && resolved instanceof Response
      ? await WebAssembly.instantiateStreaming(resolved, {})
      : await WebAssembly.instantiate(resolved instanceof Uint8Array ? resolved : new Uint8Array(resolved), {});
  const { alloc, verify_liveness, memory } = instance.exports;
  return {
    /** Verify a core engine proof (or .sspf bundle) and each liveness proof against it. Engine proofs only (27.11.2026):
     *  with no imageHex, vk or pin, the network's published core image, its key built into the module (since the Stage
     *  4 freeze, 01.12.2026); for a core image you rebuilt, imageHex, vk (its key file) and pin (its 32-byte SHA-256,
     *  your own build's vk.sha256). `image`: 'product', 'coinlog' or
     *  the built-in profile; `now` defaults to this device's clock. */
    verifyLiveness({ network, image, now, receipt, anchorJson, imageHex, vk, pin, liveness, expect, ownImage }) {
      const enc = new TextEncoder();
      const parts = [receipt, enc.encode(anchorJson || ''), enc.encode(imageHex || ''),
        enc.encode(JSON.stringify({ liveness: liveness || [] })), enc.encode(expect || ''), vk || new Uint8Array(0), pin || new Uint8Array(0)];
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
      return JSON.parse(readString(memory, verify_liveness(ptr, out.length)));
    },
  };
}
