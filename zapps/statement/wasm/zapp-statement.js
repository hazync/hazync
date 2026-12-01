// Glue for the balance statement zyncAPP's WASM module (zapp-statement.wasm; docs/libzync/STATEMENT_ZAPP.md).
// Hand-written and short on purpose, as ../../../swiftsync-verify-wasm/swiftsync-verify.js; nothing here touches the network.
//
//   import { loadStatementVerifier } from './zapp-statement.js';
//   const v = await loadStatementVerifier(fetch('./zapp-statement.wasm'));
//   const s = v.verifyStatement({ network: 'mainnet', receipt, statement, expect: '<height>:<hash>', purpose, nonce,
//                                 maxAge: 6, tipHeight });   // tipHeight: the network's tip, fetched by the page
//   s.verdict  // 'current' | 'behind' (s.behind blocks: the balances are as of block H) | 'tip-unchecked' |
//              // 'not-on-your-chain' | 'from-genesis' (.proven_to: the chain proven from genesis to that block, below Core's minimum work or the checkpoint) | 'demo' | 'fail' (engine/VERIFIER.md "Verdicts"; no 'ok' since 28.11.2026)
//   s.statement = {ok, what, holds_at, behind, total, scripts};  s.demo_because = [...]
//   (ok ONLY when it holds and s.verdict is 'current'; under any other verdict a statement that holds is ok: false,
//   holds_at: H, behind: n | null; engine/VERIFIER.md "Facts under a verdict")
// expect: '<height>:<hash>@<tip height>' your block at H and your tip's height, '@<tip height>'; a bare
// '<height>:<hash>' names a block of your chain, not your tip height: at most 'tip-unchecked'.
// expect, purpose, nonce, maxAge and tipHeight are YOURS (the block you trust, the challenge you gave the holder, your
// recency policy, the tip you fetched), never the sender's. s.age_checked is false until maxAge and tipHeight are given.

function readString(memory, ptr) {
  const len = new DataView(memory.buffer).getUint32(ptr, true);
  return new TextDecoder().decode(new Uint8Array(memory.buffer, ptr + 4, len));
}

// Engine proofs only (27.11.2026). With no imageHex, vk or pin: the network's published core image, its key built into
// the module (since the Stage 4 freeze, 01.12.2026). For a core image you rebuilt: imageHex, vk (its key file) and pin
// (its 32-byte SHA-256, your own build's vk.sha256).
// ownImage: true when you built the core image imageHex names yourself. Without it an image you name that is not a
// published one caps the verdict at 'demo' (s.demo_because says why; 'fail' and 'not-on-your-chain' stay), 29.11.2026.
function frame({ network, now, receipt, imageHex, vk, pin, statement, expect, purpose, nonce, maxAge, tipHeight, ownImage }) {
  const enc = new TextEncoder();
  const parts = [receipt, enc.encode(imageHex || ''), vk || new Uint8Array(0), pin || new Uint8Array(0),
    enc.encode(typeof statement === 'string' ? statement : JSON.stringify(statement)),
    enc.encode(expect || ''), enc.encode(purpose || ''), enc.encode(nonce || ''),
    enc.encode(maxAge == null ? '' : String(maxAge)), enc.encode(tipHeight == null ? '' : String(tipHeight))];
  if (ownImageFlag(ownImage)) parts.push(Uint8Array.of(1)); // the own-image chunk, last
  const out = new Uint8Array(1 + 8 + parts.reduce((n, p) => n + 4 + p.length, 0));
  const view = new DataView(out.buffer);
  out[0] = network === 'signet' ? 1 : network === 'mainnet' ? 0 : 255;
  view.setBigUint64(1, BigInt(Math.floor(now ?? Date.now() / 1000)), true);
  let o = 9;
  for (const p of parts) { view.setUint32(o, p.length, true); out.set(p, o + 4); o += 4 + p.length; }
  return out;
}

// ownImage is true, or absent (undefined, null, false): any other value ("false", "0", 1, an object) is refused, never
// read as true by truthiness, so a query parameter or data attribute cannot lift the DEMO cap (Fable f2 #10).
function ownImageFlag(v) {
  if (v === undefined || v === null || v === false) return false;
  if (v === true) return true;
  throw new TypeError(`ownImage: want true or false, not ${typeof v} ${String(v)}`);
}

export async function loadStatementVerifier(source) {
  const resolved = await source;
  const { instance } =
    typeof Response !== 'undefined' && resolved instanceof Response
      ? await WebAssembly.instantiateStreaming(resolved, {})
      : await WebAssembly.instantiate(resolved instanceof Uint8Array ? resolved : new Uint8Array(resolved), {});
  const { alloc, verify_statement, memory } = instance.exports;
  return {
    /** Check a balance statement against its core receipt. `now` defaults to this device's clock. */
    verifyStatement(args) {
      const bytes = frame(args);
      const ptr = alloc(bytes.length);
      new Uint8Array(memory.buffer, ptr, bytes.length).set(bytes); // re-read buffer after alloc (it may grow)
      return JSON.parse(readString(memory, verify_statement(ptr, bytes.length)));
    },
  };
}
