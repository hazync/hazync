// Glue for the libzync chain-proof verifier in WebAssembly. Hand-written and short on purpose, as
// ../history/verifier-wasm/hazync-verify.js: no wasm-bindgen, nothing here touches the network.
//
//   import { loadVerifier } from './swiftsync-verify.js';
//   const v = await loadVerifier(fetch('./swiftsync_verify_wasm.wasm'));
//   const r = v.verify({ network: 'mainnet', image: 'product', receipt, imageHex, vk, pin });   // Uint8Arrays; optional anchorJson
//   (ownImage: true if you built imageHex's image yourself: else an image you name caps the verdict at 'demo')
//   const f = v.verifyFacts({ ...same, facts: { tries: [trieFact] }, expect: '<height>:<hash>@<tip height>' });
//   (expect: your tip from a source YOU trust, never from the fact server: '<height>:<hash>@<tip height>' your block at
//    the proof's height and your tip's height, '@<tip height>' a chain ending below it; a bare '<height>:<hash>' names a
//    block of your chain but not your tip height, so it gives at most 'tip-unchecked', never 'current')
//   f.facts    // [{ ok, what, holds_at, behind }]: ok is true ONLY when the fact holds AND f.verdict is 'current'; a
//              // fact that holds under another verdict is ok: false, holds_at: the proof's height, behind: n | null; a
//              // coin fact or journey about block at below the proof's tip H is ok: false under every verdict,
//              // holds_at: at, behind: (H - at) + n | null (it held at that block, not necessarily now). CURRENT says
//              // the facts hold, not that they answer your question: compare a fact's script, txid, vout with yours
//   r.verdict  // 'current' | 'behind' (r.behind blocks) | 'tip-unchecked' | 'not-on-your-chain' | 'from-genesis' (.proven_to: the chain proven from genesis to that block, below Core's minimum work or the checkpoint) | 'demo' | 'fail'
//   (engine/VERIFIER.md "Verdicts": without expect a valid chain is 'tip-unchecked'; there is no 'ok' since 28.11.2026)
//   (the header-chain zyncAPP's verifyHeaders is its own module since 15.11.2026: ../zapps/headers/wasm/zapp-headers.js)

function readString(memory, ptr) {
  const view = new DataView(memory.buffer);
  const len = view.getUint32(ptr, true);
  return new TextDecoder().decode(new Uint8Array(memory.buffer, ptr + 4, len));
}

// image: 'product' (coin log + counting trie + live-coin hash), 'coinlog', or the built-in profile.
// Engine proofs (the only kind since 27.11.2026). With no imageHex and no vk, the network's PUBLISHED image, its key built
// into the module (since the Stage 4 freeze, 01.12.2026). For an image you rebuilt: imageHex, vk (the key file's bytes)
// and pin (32 bytes: your own build's vk.sha256, never computed from the fetched key).
// ownImage: true when you built the image imageHex names yourself. Without it an image id you name that is not a
// published one caps the verdict at 'demo' (r.image_capped says so; 'fail' and 'not-on-your-chain' stay): the frame's
// own-image chunk, after an empty lineage chunk (decided 29.11.2026).
function frame({ network, image, now, receipt, anchorJson, imageHex, vk, pin, facts, expect, ownImage }) {
  const enc = new TextEncoder();
  const parts = [receipt, enc.encode(anchorJson || ''), enc.encode(imageHex || '')];
  if (vk !== undefined) parts.push(vk, pin);
  if (facts !== undefined) parts.push(enc.encode(JSON.stringify(facts)), enc.encode(expect || ''));
  if (ownImageFlag(ownImage)) parts.push(new Uint8Array(0), Uint8Array.of(1));
  const out = new Uint8Array(1 + 8 + parts.reduce((n, p) => n + 4 + p.length, 0));
  const view = new DataView(out.buffer);
  out[0] = (network === 'signet' ? 1 : network === 'mainnet' ? 0 : 255)
    | (image === 'product' ? 0x20 : image === 'coinlog' ? 0x10 : 0) | (vk !== undefined ? 0x40 : 0);
  view.setBigUint64(1, BigInt(Math.floor(now ?? Date.now() / 1000)), true);
  let o = 9;
  for (const p of parts) {
    view.setUint32(o, p.length, true);
    out.set(p, o + 4);
    o += 4 + p.length;
  }
  return out;
}

// ownImage is true, or absent (undefined, null, false): any other value ("false", "0", 1, an object) is refused, never
// read as true by truthiness, so a query parameter or data attribute cannot lift the DEMO cap (Fable f2 #10).
function ownImageFlag(v) {
  if (v === undefined || v === null || v === false) return false;
  if (v === true) return true;
  throw new TypeError(`ownImage: want true or false, not ${typeof v} ${String(v)}`);
}

export async function loadVerifier(source) {
  const resolved = await source;
  const { instance } =
    typeof Response !== 'undefined' && resolved instanceof Response
      ? await WebAssembly.instantiateStreaming(resolved, {})
      : await WebAssembly.instantiate(resolved instanceof Uint8Array ? resolved : new Uint8Array(resolved), {});
  const { alloc, verify_frame, verify_facts, image_id, memory } = instance.exports;
  const call = (fn, args) => {
    const bytes = frame(args);
    const ptr = alloc(bytes.length);
    new Uint8Array(memory.buffer, ptr, bytes.length).set(bytes); // re-read buffer after alloc (it may grow)
    return JSON.parse(readString(memory, fn(ptr, bytes.length)));
  };
  return {
    /** Verify a receipt (or .sspf bundle). `now` defaults to this device's clock. */
    verify(args) {
      // an expected tip is a check, never dropped: with one, verify through the facts path with no facts (round 9)
      return args.expect ? call(verify_facts, { ...args, facts: {} }) : call(verify_frame, { ...args, facts: undefined });
    },
    /** As verify, plus facts ({coins, journeys, tries}) checked against the verified state; `expect` ('<height>:<hash>@<tip height>',
     *  '@<tip height>', or a bare '<height>:<hash>': a block of your chain, at most 'tip-unchecked') is the tip from a source you trust, passed beside the facts,
     *  never inside them. */
    verifyFacts(args) { return call(verify_facts, { ...args, facts: args.facts ?? {} }); },
    /** The published engine image id for 'mainnet' or 'signet': empty until one is (Stage 4). */
    imageId(network) {
      return readString(memory, image_id(network === 'signet' ? 1 : 0));
    },
  };
}
